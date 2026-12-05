"""能量阈值静音检测。

把 PCM 切成固定帧（默认 20ms），逐帧算 RMS(dBFS)，连续低于阈值且不短于
min_silence_ms 的区间记为静音段。有 numpy 时走向量化路径（60 分钟素材毫秒级），
没有 numpy 时退回纯 Python 实现，语义完全一致。
"""

from __future__ import annotations

import array
import math
from dataclasses import dataclass

from .config import PreprocessConfig

FRAME_MS = 20
SILENCE_FLOOR_DB = -120.0

try:  # pragma: no cover - 取决于运行环境
    import numpy as _np
except Exception:  # pragma: no cover - 无 numpy 时用纯 Python
    _np = None

HAS_NUMPY = _np is not None


@dataclass(frozen=True)
class SilenceInterval:
    start_ms: int
    end_ms: int

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @property
    def mid_ms(self) -> int:
        return (self.start_ms + self.end_ms) // 2


def _db_from_rms(rms: float) -> float:
    return 20.0 * math.log10(rms) if rms > 0 else SILENCE_FLOOR_DB


def pcm16_rms_db(pcm: bytes, sample_rate: int, frame_ms: int = FRAME_MS) -> list[tuple[int, float]]:
    """返回 [(帧起点 ms, 该帧 RMS dBFS)]。"""
    if not pcm:
        return []
    samples_per_frame = max(1, int(sample_rate * frame_ms / 1000))
    frame_bytes = samples_per_frame * 2
    usable = len(pcm) - (len(pcm) % frame_bytes)
    if usable <= 0:
        return []
    if HAS_NUMPY:
        raw = _np.frombuffer(pcm[:usable], dtype="<i2").astype("float64")
        frames = raw.reshape(-1, samples_per_frame)
        rms = _np.sqrt((frames * frames).mean(axis=1)) / 32768.0
        with _np.errstate(divide="ignore"):
            db = _np.where(rms > 0, 20.0 * _np.log10(_np.maximum(rms, 1e-12)), SILENCE_FLOOR_DB)
        step_ms = frame_ms
        return [(i * step_ms, float(v)) for i, v in enumerate(db)]
    out: list[tuple[int, float]] = []
    samples_per_ms = sample_rate / 1000.0
    for offset in range(0, usable, frame_bytes):
        arr = array.array("h")
        arr.frombytes(pcm[offset:offset + frame_bytes])
        total = 0
        for value in arr:
            total += value * value
        out.append((int((offset // 2) / samples_per_ms), _db_from_rms(math.sqrt(total / samples_per_frame) / 32768.0)))
    return out


def detect_silences(
    pcm: bytes,
    config: PreprocessConfig,
    *,
    frame_ms: int = FRAME_MS,
) -> list[SilenceInterval]:
    """能量阈值静音检测（默认 -40dB / 0.5s，均可在 config 里改）。"""
    frames = pcm16_rms_db(pcm, config.sample_rate, frame_ms)
    if not frames:
        return []
    total_ms = len(pcm) // 2 * 1000 // config.sample_rate
    step = frame_ms if HAS_NUMPY else max(1, frame_ms)
    threshold = config.silence_threshold_db
    min_len = config.min_silence_ms
    intervals: list[SilenceInterval] = []
    run_start: int | None = None
    for index, (start_ms, db) in enumerate(frames):
        silent = db < threshold
        if silent and run_start is None:
            run_start = start_ms
        elif not silent and run_start is not None:
            if start_ms - run_start >= min_len:
                intervals.append(SilenceInterval(run_start, start_ms))
            run_start = None
    if run_start is not None:
        end_ms = min(len(frames) * step, total_ms)
        if end_ms - run_start >= min_len:
            intervals.append(SilenceInterval(run_start, end_ms))
    return intervals
