"""端到端链路（真实 ffmpeg）：转码、R128 归一、静音切块、chunks.json。"""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

from conftest import needs_ffmpeg

from ip_audio.config import PreprocessConfig
from ip_audio.storage import LocalStorage, default_source_key
from ip_audio.task import preprocess_audio


def _ffprobe(path: Path) -> dict:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=sample_rate,channels,codec_name", "-of", "json", str(path)],
        capture_output=True, check=True, stdin=subprocess.DEVNULL,
    )
    data = json.loads(proc.stdout.decode("utf-8", "replace"))
    return (data.get("streams") or [{}])[0]


@needs_ffmpeg
def test_full_pipeline_produces_manifest_and_chunks(tmp_path: Path, tone_wav: Path) -> None:
    cfg = replace(
        PreprocessConfig(),
        work_root=tmp_path / "work",
        output_root=tmp_path / "out",
        max_chunk_ms=20 * 1000,
        min_chunk_ms=8 * 1000,
        overlap_ms=2000,
    )
    store = LocalStorage(cfg.output_root)
    key = default_source_key("audio-e2e-100")
    store.put_file(key, tone_wav)

    result = preprocess_audio("audio-e2e-100", store, cfg, source_key=key)
    assert result.ok, result.error
    assert result.chunks
    assert result.loudness is not None
    assert result.loudness["target_lufs"] == -16.0
    assert result.loudness["output_lufs"] is not None
    assert abs(float(result.loudness["output_lufs"]) - (-16.0)) <= 1.0

    for chunk in result.chunks:
        path = store.resolve(chunk.storage_key)
        assert path.exists() and path.stat().st_size > 44
        info = _ffprobe(path)
        assert info["sample_rate"] == "16000"
        assert info["channels"] == 1
        assert info["codec_name"] == "pcm_s16le"
        assert chunk.end_ms - chunk.start_ms <= cfg.max_chunk_ms

    for prev, cur in zip(result.chunks, result.chunks[1:]):
        gap = cur.start_ms - prev.end_ms
        assert gap <= 0 and -gap <= cfg.overlap_ms

    manifest = json.loads(store.resolve(result.manifest_key or "").read_text(encoding="utf-8"))
    assert manifest["chunk_count"] == len(result.chunks)
    assert manifest["sample_rate"] == 16000 and manifest["channels"] == 1
    for item in manifest["chunks"]:
        assert set(item) >= {"chunk_no", "start_ms", "end_ms", "storage_key", "is_hard_cut"}
        assert item["storage_key"].startswith("ip/audio/audio-e2e-100/chunks/")

    assert result.workdir_cleaned is True
    assert not (Path(cfg.work_root) / "tasks" / result.task_id).exists()


@needs_ffmpeg
def test_hard_cut_path_on_silence_free_audio(tmp_path: Path) -> None:
    """整段正弦没有静音点 → 前面全部走硬切，相邻块必须重叠 2 秒。"""
    src = tmp_path / "continuous.wav"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-f", "lavfi",
         "-i", "sine=frequency=300:duration=45", "-ac", "1", "-ar", "16000",
         "-c:a", "pcm_s16le", str(src)],
        check=True, capture_output=True, stdin=subprocess.DEVNULL,
    )
    cfg = replace(PreprocessConfig(), work_root=tmp_path / "work", output_root=tmp_path / "out",
                  max_chunk_ms=20 * 1000, min_chunk_ms=5 * 1000)
    store = LocalStorage(cfg.output_root)
    key = default_source_key("audio-hard-101")
    store.put_file(key, src)
    result = preprocess_audio("audio-hard-101", store, cfg, source_key=key)
    assert result.ok, result.error
    assert len(result.chunks) >= 3
    assert all(c.is_hard_cut for c in result.chunks[:-1])
    for prev, cur in zip(result.chunks, result.chunks[1:]):
        assert cur.start_ms == prev.end_ms - cfg.overlap_ms
