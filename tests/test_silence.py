"""静音检测单测：纯函数，不依赖 ffmpeg。"""

from __future__ import annotations

import math
import struct
from dataclasses import replace

from ip_audio.config import PreprocessConfig
from ip_audio.silence import detect_silences, pcm16_rms_db


def make_pcm(pattern: list[tuple[float, int]], sample_rate: int = 16000) -> bytes:
    """pattern = [(振幅比例, 毫秒)]，返回 16bit 单声道 PCM（440Hz 正弦）。"""
    out = bytearray()
    for amplitude, ms in pattern:
        count = int(sample_rate * ms / 1000)
        for i in range(count):
            value = int(amplitude * 32767 * math.sin(2 * math.pi * 440 * i / sample_rate))
            out += struct.pack("<h", value)
    return bytes(out)


def test_short_pause_below_min_silence_is_ignored() -> None:
    cfg = PreprocessConfig()
    pcm = make_pcm([(0.5, 1000), (0.0, 300), (0.5, 1000)])
    assert detect_silences(pcm, cfg) == []


def test_detects_silence_at_configured_threshold() -> None:
    cfg = PreprocessConfig()
    pcm = make_pcm([(0.5, 1000), (0.0, 800), (0.5, 1000)])
    found = detect_silences(pcm, cfg)
    assert len(found) == 1
    assert abs(found[0].start_ms - 1000) <= 20
    assert abs(found[0].end_ms - 1800) <= 20
    assert found[0].mid_ms == (found[0].start_ms + found[0].end_ms) // 2


def test_threshold_is_configurable() -> None:
    # 0.03 振幅约 -33 dBFS：默认 -40dB 阈值下不算静音，-30dB 阈值下算静音。
    quiet = make_pcm([(0.5, 1000), (0.03, 800), (0.5, 1000)])
    default_cfg = PreprocessConfig()
    assert detect_silences(quiet, default_cfg) == []
    strict = replace(default_cfg, silence_threshold_db=-30.0)
    assert len(detect_silences(quiet, strict)) == 1
    loose = replace(default_cfg, silence_threshold_db=-60.0)
    assert detect_silences(quiet, loose) == []


def test_min_silence_is_configurable() -> None:
    pcm = make_pcm([(0.5, 500), (0.0, 700), (0.5, 500)])
    cfg = PreprocessConfig()
    assert len(detect_silences(pcm, cfg)) == 1
    longer = replace(cfg, min_silence_ms=800)
    assert detect_silences(pcm, longer) == []


def test_trailing_silence_is_reported() -> None:
    cfg = PreprocessConfig()
    pcm = make_pcm([(0.5, 1000), (0.0, 900)])
    found = detect_silences(pcm, cfg)
    assert len(found) == 1
    assert found[0].end_ms == 1900


def test_rms_db_matches_known_level() -> None:
    cfg = PreprocessConfig()
    # 满幅正弦 RMS = 1/sqrt(2) → 约 -3.01 dBFS
    frames = pcm16_rms_db(make_pcm([(1.0, 200)], cfg.sample_rate), cfg.sample_rate)
    assert frames
    assert abs(frames[0][1] - (-3.01)) < 0.3
    silent = pcm16_rms_db(make_pcm([(0.0, 200)], cfg.sample_rate), cfg.sample_rate)
    assert silent[0][1] <= -120.0
