"""运行配置：默认值 + 环境变量覆盖（IP_AUDIO_ 前缀）。

配置与密钥只从环境变量读取，绝不硬编码；字段可被显式入参覆盖，便于单测固定行为。
ffmpeg / ffprobe 路径允许带参数（例如 python 脚本替身），便于注入测试实现。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path

ENV_PREFIX = "IP_AUDIO_"


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(ENV_PREFIX + name)
    return default if raw is None or raw.strip() == "" else float(raw)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(ENV_PREFIX + name)
    return default if raw is None or raw.strip() == "" else int(raw)


@dataclass(frozen=True)
class PreprocessConfig:
    """预处理参数。单位统一：毫秒 / dB / LUFS。"""

    sample_rate: int = 16000
    channels: int = 1
    sample_fmt: str = "s16le"
    target_lufs: float = -16.0
    true_peak_db: float = -1.5
    loudness_range_lu: float = 11.0
    silence_threshold_db: float = -40.0
    min_silence_ms: int = 500
    max_chunk_ms: int = 10 * 60 * 1000
    overlap_ms: int = 2000
    min_chunk_ms: int = 60 * 1000
    ffmpeg_timeout_s: float = 30 * 60.0
    work_root: Path = field(default_factory=lambda: Path(os.environ.get(ENV_PREFIX + "WORK_ROOT", "./var/ip-audio")))
    output_root: Path = field(
        default_factory=lambda: Path(os.environ.get(ENV_PREFIX + "OUTPUT_ROOT", "./var/ip-audio-out"))
    )
    ffmpeg_bin: str = field(default_factory=lambda: os.environ.get("IP_AUDIO_FFMPEG", "ffmpeg"))
    ffprobe_bin: str = field(default_factory=lambda: os.environ.get("IP_AUDIO_FFPROBE", "ffprobe"))
    verify_tolerance_lu: float = 1.0

    @classmethod
    def from_env(cls) -> "PreprocessConfig":
        base = cls()
        return replace(
            base,
            sample_rate=_env_int("SAMPLE_RATE", base.sample_rate),
            target_lufs=_env_float("TARGET_LUFS", base.target_lufs),
            silence_threshold_db=_env_float("SILENCE_THRESHOLD_DB", base.silence_threshold_db),
            min_silence_ms=_env_int("MIN_SILENCE_MS", base.min_silence_ms),
            max_chunk_ms=_env_int("MAX_CHUNK_MS", base.max_chunk_ms),
            overlap_ms=_env_int("OVERLAP_MS", base.overlap_ms),
            min_chunk_ms=_env_int("MIN_CHUNK_MS", base.min_chunk_ms),
            ffmpeg_timeout_s=_env_float("FFMPEG_TIMEOUT_S", base.ffmpeg_timeout_s),
            verify_tolerance_lu=_env_float("VERIFY_TOLERANCE_LU", base.verify_tolerance_lu),
            work_root=Path(os.environ.get(ENV_PREFIX + "WORK_ROOT", str(base.work_root))),
            output_root=Path(os.environ.get(ENV_PREFIX + "OUTPUT_ROOT", str(base.output_root))),
            ffmpeg_bin=os.environ.get("IP_AUDIO_FFMPEG", base.ffmpeg_bin),
            ffprobe_bin=os.environ.get("IP_AUDIO_FFPROBE", base.ffprobe_bin),
        )

    @property
    def bytes_per_sample(self) -> int:
        return 2

    @property
    def bytes_per_ms(self) -> int:
        return self.sample_rate * self.channels * self.bytes_per_sample // 1000
