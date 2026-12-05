"""ip.preprocess_audio 任务主体。

流程：取源文件 → ffprobe 校验 → 转码 16k/单声道/16bit → EBU R128 归一 -16 LUFS
→ 能量阈值静音检测 → 切块（静音点优先，切不动则 10 分钟硬切 + 2 秒重叠）
→ 每块落存储并 ffprobe 复检 → 写 chunks.json。

临时文件全部落在 work_root/tasks/{task_id}/ 的隔离子目录，成功与失败都会删除。
失败统一转成 FFMPEG_TIMEOUT / DECODE_ERROR / STORAGE_ERROR 并带 retryable 标记。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .chunking import ChunkPlan, plan_chunks
from .config import PreprocessConfig
from .errors import DecodeError, PreprocessError, StorageError
from .ffmpeg import ProbeInfo, extract_segment, probe_audio, read_pcm_16le_mono, run_ffmpeg, wav_duration_ms
from .loudness import LoudnessReport, normalize_loudness
from .silence import SilenceInterval, detect_silences
from .storage import LocalStorage, chunk_key, default_source_key, ensure_dir, manifest_key, remove_tree


@dataclass(frozen=True)
class ChunkRecord:
    chunk_no: int
    start_ms: int
    end_ms: int
    storage_key: str
    is_hard_cut: bool

    def as_dict(self) -> dict:
        return {
            "chunk_no": self.chunk_no,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "storage_key": self.storage_key,
            "is_hard_cut": self.is_hard_cut,
        }


@dataclass
class PreprocessResult:
    audio_file_id: str
    task_id: str
    status: str
    chunks: list[ChunkRecord] = field(default_factory=list)
    manifest_key: str | None = None
    duration_ms: int = 0
    source: dict | None = None
    loudness: dict | None = None
    silence_count: int = 0
    error: dict | None = None
    workdir: str | None = None
    workdir_cleaned: bool = True
    attempts: int = 1

    @property
    def ok(self) -> bool:
        return self.status == "succeeded"

    def as_dict(self) -> dict:
        return {
            "audio_file_id": self.audio_file_id,
            "task_id": self.task_id,
            "status": self.status,
            "chunk_count": len(self.chunks),
            "chunks": [c.as_dict() for c in self.chunks],
            "manifest_key": self.manifest_key,
            "duration_ms": self.duration_ms,
            "source": self.source,
            "loudness": self.loudness,
            "silence_count": self.silence_count,
            "error": self.error,
            "workdir": self.workdir,
            "workdir_cleaned": self.workdir_cleaned,
            "attempts": self.attempts,
        }


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _fail(result: PreprocessResult, exc: PreprocessError) -> PreprocessResult:
    result.status = "failed"
    result.error = exc.as_dict()
    result.chunks = []
    result.manifest_key = None
    return result


def preprocess_audio(
    audio_file_id: str,
    storage: LocalStorage | None = None,
    config: PreprocessConfig | None = None,
    *,
    source_key: str | None = None,
    task_id: str | None = None,
    on_failure: str = "cleanup",
) -> PreprocessResult:
    """处理一个音频文件，返回块清单与状态；任何失败都带错误码与 retryable。

    on_failure 仅用于测试：cleanup（默认，删隔离目录）、keep（保留便于排查）。
    """
    cfg = config or PreprocessConfig.from_env()
    store = storage or LocalStorage(cfg.output_root)
    tid = task_id or f"ipa-{uuid.uuid4().hex[:16]}"
    key = source_key or default_source_key(audio_file_id)
    result = PreprocessResult(
        audio_file_id=audio_file_id,
        task_id=tid,
        status="running",
        workdir=str(Path(cfg.work_root) / "tasks" / tid),
    )
    workdir = Path(result.workdir)
    if ".." in Path(tid).parts or Path(tid).is_absolute():
        raise ValueError("task_id 必须是单段目录名")
    try:
        return _run(audio_file_id, key, store, cfg, tid, workdir, result)
    except PreprocessError as exc:
        return _fail(result, exc)
    finally:
        if on_failure == "cleanup" or result.status == "succeeded":
            result.workdir_cleaned = remove_tree(workdir)
        else:
            result.workdir_cleaned = not workdir.exists()


def _run(
    audio_file_id: str,
    key: str,
    store: LocalStorage,
    cfg: PreprocessConfig,
    tid: str,
    workdir: Path,
    result: PreprocessResult,
) -> PreprocessResult:
    try:
        ensure_dir(workdir)
        ensure_dir(workdir / "chunks")
    except StorageError:
        raise
    raw = workdir / ("source" + _guess_suffix(store, key))
    store.get_file(key, raw)
    if not raw.exists() or raw.stat().st_size == 0:
        raise DecodeError("源文件为空", f"key={key}")

    info: ProbeInfo = probe_audio(raw, cfg)
    result.source = info.as_dict()
    result.duration_ms = info.duration_ms

    # 1) 转码：统一 16kHz / 单声道 / 16bit PCM WAV
    transcoded = workdir / "transcoded.wav"
    run_ffmpeg(
        [
            cfg.ffmpeg_bin,
            "-hide_banner", "-nostdin", "-y",
            "-i", str(raw),
            "-vn",
            "-ac", str(cfg.channels),
            "-ar", str(cfg.sample_rate),
            "-c:a", "pcm_s16le",
            str(transcoded),
        ],
        cfg,
    )

    # 2) EBU R128 响度归一 -16 LUFS（两遍 loudnorm）
    normalized = workdir / "normalized.wav"
    report: LoudnessReport = normalize_loudness(transcoded, normalized, cfg)
    result.loudness = report.as_dict()

    # 3) 能量阈值静音检测（-40dB / 0.5s，可配置）
    pcm = read_pcm_16le_mono(normalized, cfg)
    total_ms = wav_duration_ms(normalized)
    result.duration_ms = total_ms
    silences: list[SilenceInterval] = detect_silences(pcm, cfg)
    result.silence_count = len(silences)

    # 4) 切块 + 每块落存储并复检
    plans: list[ChunkPlan] = plan_chunks(total_ms, silences, cfg)
    records: list[ChunkRecord] = []
    for plan in plans:
        part = workdir / "chunks" / f"chunk_{plan.chunk_no:03d}.wav"
        extract_segment(normalized, part, plan.start_ms, plan.duration_ms, cfg)
        verify = probe_audio(part, cfg)
        if verify.sample_rate != cfg.sample_rate or verify.channels != cfg.channels:
            raise DecodeError(
                f"块 {plan.chunk_no} 格式不符：{verify.sample_rate}Hz/{verify.channels}ch",
                json.dumps(verify.as_dict()),
            )
        if abs(verify.duration_ms - plan.duration_ms) > 200:
            raise DecodeError(
                f"块 {plan.chunk_no} 实际时长 {verify.duration_ms}ms 偏离计划 {plan.duration_ms}ms",
                json.dumps(verify.as_dict()),
            )
        storage_key = chunk_key(audio_file_id, plan.chunk_no)
        store.put_file(storage_key, part)
        records.append(
            ChunkRecord(
                chunk_no=plan.chunk_no,
                start_ms=plan.start_ms,
                end_ms=plan.end_ms,
                storage_key=storage_key,
                is_hard_cut=plan.is_hard_cut,
            )
        )

    manifest = {
        "audio_file_id": audio_file_id,
        "task_id": tid,
        "created_at": _utc_now(),
        "sample_rate": cfg.sample_rate,
        "channels": cfg.channels,
        "sample_fmt": cfg.sample_fmt,
        "total_ms": total_ms,
        "chunk_count": len(records),
        "target_lufs": cfg.target_lufs,
        "loudness": result.loudness,
        "chunks": [r.as_dict() for r in records],
    }
    mkey = manifest_key(audio_file_id)
    store.write_bytes(mkey, json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))

    result.chunks = records
    result.manifest_key = mkey
    result.status = "succeeded"
    return result


_SUFFIXES = (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".amr", ".mp4", ".webm")


def _guess_suffix(store: LocalStorage, key: str) -> str:
    """源文件常带 .bin 后缀，靠 ffprobe 自行识别容器；有真实后缀则保留便于排查。"""
    suffix = Path(key).suffix.lower()
    return suffix if suffix in _SUFFIXES else ".bin"
