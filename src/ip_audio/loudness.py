"""EBU R128 响度归一（两遍 loudnorm，目标 -16 LUFS）。

第一遍只测量（print_format=json），第二遍用测得的 measured_* 做线性归一；
测量值缺失时退回单遍动态模式，保证任何可解码素材都能出结果。
输出始终是 16kHz / 单声道 / pcm_s16le。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import PreprocessConfig
from .errors import DecodeError
from .ffmpeg import parse_loudnorm_json, run_ffmpeg


@dataclass(frozen=True)
class LoudnessReport:
    input_lufs: float | None
    output_lufs: float | None
    mode: str
    target_lufs: float

    def as_dict(self) -> dict:
        return {
            "input_lufs": self.input_lufs,
            "output_lufs": self.output_lufs,
            "mode": self.mode,
            "target_lufs": self.target_lufs,
        }


def _base_filter(config: PreprocessConfig) -> str:
    return (
        f"loudnorm=I={config.target_lufs:g}"
        f":TP={config.true_peak_db:g}"
        f":LRA={config.loudness_range_lu:g}"
    )


def measure_loudness(path: Path, config: PreprocessConfig) -> dict:
    """第一遍：只测量，返回 loudnorm 的 JSON（失败时为空 dict）。"""
    stderr = run_ffmpeg(
        [
            config.ffmpeg_bin,
            "-hide_banner", "-nostdin",
            "-i", str(path),
            "-af", _base_filter(config) + ":print_format=json",
            "-f", "null",
            "-",
        ],
        config,
    )
    return parse_loudnorm_json(stderr) or {}


def _usable(value: object) -> bool:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return number == number and abs(number) < 1e6  # 排除 nan 与 -inf


def normalize_loudness(
    src: Path,
    dst: Path,
    config: PreprocessConfig,
    measurement: dict | None = None,
) -> LoudnessReport:
    """第二遍：按测量值做线性归一，写成 16k 单声道 16bit WAV。"""
    measured = measurement if measurement is not None else measure_loudness(src, config)
    keys = ("input_i", "input_tp", "input_lra", "input_thresh")
    linear = all(_usable(measured.get(k)) for k in keys)
    if linear:
        filt = (
            _base_filter(config)
            + f":measured_I={float(measured['input_i']):.2f}"
            + f":measured_TP={float(measured['input_tp']):.2f}"
            + f":measured_LRA={float(measured['input_lra']):.2f}"
            + f":measured_thresh={float(measured['input_thresh']):.2f}"
            + ":linear=true:print_format=json"
        )
        mode = "linear"
    else:
        filt = _base_filter(config) + ":print_format=json"
        mode = "dynamic"
    stderr = run_ffmpeg(
        [
            config.ffmpeg_bin,
            "-hide_banner", "-nostdin", "-y",
            "-i", str(src),
            "-af", filt,
            "-vn",
            "-ac", str(config.channels),
            "-ar", str(config.sample_rate),
            "-c:a", "pcm_s16le",
            str(dst),
        ],
        config,
    )
    if not dst.exists() or dst.stat().st_size <= 44:
        raise DecodeError("响度归一没有产出有效 WAV", stderr)
    applied = parse_loudnorm_json(stderr) or {}

    def _f(key: str) -> float | None:
        value = applied.get(key)
        return float(value) if _usable(value) else None

    return LoudnessReport(
        input_lufs=_f("input_i"),
        output_lufs=_f("output_i"),
        mode=mode,
        target_lufs=config.target_lufs,
    )
