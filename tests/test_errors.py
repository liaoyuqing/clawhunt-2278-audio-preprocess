"""AC3：ffmpeg 失败时隔离目录被清理、错误码写入正确。

用 tests/fake/fake_ffmpeg.py 冒充 ffmpeg（通过 config.ffmpeg_bin 注入），
不依赖真实 ffmpeg 的行为；真实链路另有 test_pipeline.py 覆盖。
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

from ip_audio.config import PreprocessConfig
from ip_audio.errors import DECODE_ERROR, FFMPEG_TIMEOUT, STORAGE_ERROR
from ip_audio.storage import LocalStorage, chunk_key, default_source_key
from ip_audio.task import preprocess_audio

FAKE = Path(__file__).resolve().parent / "fake" / "fake_ffmpeg.py"


def stub_bin() -> str:
    return f'"{sys.executable}" "{FAKE}"'


@pytest.fixture()
def seeded(tmp_path: Path):
    cfg = replace(PreprocessConfig(), work_root=tmp_path / "work", output_root=tmp_path / "out")
    store = LocalStorage(cfg.output_root)
    key = default_source_key("audio-fixed-001")
    store.write_bytes(key, b"not-a-real-audio-payload")
    return cfg, store, key


def _task_dirs(cfg: PreprocessConfig) -> list[Path]:
    root = Path(cfg.work_root) / "tasks"
    return [p for p in root.iterdir() if p.is_dir()] if root.exists() else []


def test_decode_error_code_and_cleanup(seeded) -> None:
    cfg, store, key = seeded
    cfg = replace(cfg, ffmpeg_bin=stub_bin(), ffprobe_bin=stub_bin())
    result = preprocess_audio("audio-fixed-001", store, cfg, source_key=key, task_id="fixed-decode")
    assert result.status == "failed"
    assert result.error is not None
    assert result.error["error_code"] == DECODE_ERROR
    assert result.error["retryable"] is False
    assert result.chunks == []
    assert result.workdir_cleaned is True
    assert not (Path(cfg.work_root) / "tasks" / "fixed-decode").exists()
    assert _task_dirs(cfg) == []


def test_timeout_code_is_retryable(seeded) -> None:
    cfg, store, key = seeded
    cfg = replace(cfg, ffmpeg_bin=stub_bin(), ffprobe_bin=stub_bin(), ffmpeg_timeout_s=0.3)
    import os

    os.environ["FAKE_FFMPEG_MODE"] = "timeout"
    os.environ["FAKE_FFMPEG_SLEEP"] = "5"
    try:
        result = preprocess_audio("audio-fixed-001", store, cfg, source_key=key, task_id="fixed-timeout")
    finally:
        os.environ.pop("FAKE_FFMPEG_MODE", None)
        os.environ.pop("FAKE_FFMPEG_SLEEP", None)
    assert result.status == "failed"
    assert result.error is not None
    assert result.error["error_code"] == FFMPEG_TIMEOUT
    assert result.error["retryable"] is True
    assert result.workdir_cleaned is True
    assert not (Path(cfg.work_root) / "tasks" / "fixed-timeout").exists()


def test_storage_error_when_source_missing(tmp_path: Path) -> None:
    cfg = replace(PreprocessConfig(), work_root=tmp_path / "work", output_root=tmp_path / "out")
    store = LocalStorage(cfg.output_root)
    result = preprocess_audio("audio-missing-002", store, cfg, source_key=default_source_key("audio-missing-002"))
    assert result.status == "failed"
    assert result.error is not None
    assert result.error["error_code"] == STORAGE_ERROR
    assert result.error["retryable"] is True
    assert result.workdir_cleaned is True


def test_illegal_storage_key_rejected(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path / "out")
    result = preprocess_audio("audio-path-003", store, replace(PreprocessConfig(), work_root=tmp_path / "work"),
                              source_key="../escape.wav")
    assert result.status == "failed"
    assert result.error is not None
    assert result.error["error_code"] == STORAGE_ERROR


def test_failure_keeps_workdir_only_when_asked(tmp_path: Path) -> None:
    cfg = replace(PreprocessConfig(), work_root=tmp_path / "work", output_root=tmp_path / "out",
                  ffmpeg_bin=stub_bin(), ffprobe_bin=stub_bin())
    store = LocalStorage(cfg.output_root)
    key = default_source_key("audio-keep-004")
    store.write_bytes(key, b"payload")
    result = preprocess_audio("audio-keep-004", store, cfg, source_key=key, task_id="fixed-keep",
                              on_failure="keep")
    assert result.status == "failed"
    assert result.workdir_cleaned is False
    assert (Path(cfg.work_root) / "tasks" / "fixed-keep").exists()
