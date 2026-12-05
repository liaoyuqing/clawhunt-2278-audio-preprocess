"""ffmpeg / ffprobe 子进程封装：统一超时、错误码与输出解析。

所有调用都是本地进程，单次执行受 config.ffmpeg_timeout_s 约束（默认 30 分钟）；
超时即强制结束进程并抛 FFMPEG_TIMEOUT，非零退出统一抛 DECODE_ERROR。
可执行文件路径来自环境变量（IP_AUDIO_FFMPEG / IP_AUDIO_FFPROBE），从不硬编码。
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

from .config import PreprocessConfig
from .errors import DecodeError, FfmpegTimeout


@dataclass
class ProbeInfo:
    duration_ms: int
    sample_rate: int
    channels: int
    codec_name: str
    format_name: str

    def as_dict(self) -> dict:
        return {
            "duration_ms": self.duration_ms,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "codec_name": self.codec_name,
            "format_name": self.format_name,
        }


def expand_bin(bin_setting: str, args: list[str]) -> list[str]:
    """把可执行文件设置展开成 argv。

    允许带参数，例如 "python C:/tools/stub.py" 或 "/usr/bin/env ffmpeg"；
    Windows 用 posix=False 保留反斜杠与盘符，再手工剥掉包裹引号。
    """
    if not bin_setting or not bin_setting.strip():
        raise DecodeError("ffmpeg/ffprobe 可执行文件未配置")
    posix = os.name != "nt"
    parts = shlex.split(bin_setting, posix=posix)
    if not posix:
        parts = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in parts]
    if not parts:
        raise DecodeError("ffmpeg/ffprobe 可执行文件未配置")
    return parts + args


def _cmd_str(cmd: list[str]) -> str:
    return " ".join(cmd)


def _run(argv: list[str], limit: float) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=limit,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise FfmpegTimeout(limit, _cmd_str(argv)) from exc
    except OSError as exc:
        raise DecodeError(f"无法启动外部进程：{exc}", str(exc)) from exc


def run_ffmpeg(cmd: list[str], config: PreprocessConfig, *, timeout_s: float | None = None) -> str:
    """执行一次 ffmpeg，返回 stderr 文本（ffmpeg 的日志都走 stderr）。"""
    limit = config.ffmpeg_timeout_s if timeout_s is None else timeout_s
    argv = expand_bin(cmd[0], cmd[1:])
    proc = _run(argv, limit)
    stderr = proc.stderr.decode("utf-8", "replace")
    if proc.returncode != 0:
        raise DecodeError(f"ffmpeg 退出码 {proc.returncode}", stderr)
    return stderr


def run_ffprobe_json(cmd: list[str], config: PreprocessConfig, *, timeout_s: float | None = None) -> dict:
    limit = config.ffmpeg_timeout_s if timeout_s is None else timeout_s
    argv = expand_bin(cmd[0], cmd[1:])
    proc = _run(argv, limit)
    stderr = proc.stderr.decode("utf-8", "replace")
    if proc.returncode != 0:
        raise DecodeError(f"ffprobe 退出码 {proc.returncode}", stderr)
    raw = proc.stdout.decode("utf-8", "replace")
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise DecodeError("ffprobe 输出不是合法 JSON", raw[:2000]) from exc


def probe_audio(path: Path, config: PreprocessConfig) -> ProbeInfo:
    data = run_ffprobe_json(
        [
            config.ffprobe_bin,
            "-v", "error",
            "-select_streams", "a:0",
            "-show_entries", "stream=sample_rate,channels,codec_name",
            "-show_entries", "format=duration,format_name",
            "-of", "json",
            str(path),
        ],
        config,
    )
    streams = data.get("streams") or []
    if not streams:
        raise DecodeError("源文件不含音轨", json.dumps(data)[:2000])
    stream = streams[0]
    fmt = data.get("format") or {}
    try:
        duration_s = float(fmt.get("duration", 0) or 0)
    except (TypeError, ValueError):
        duration_s = 0.0
    duration_ms = int(round(duration_s * 1000))
    if duration_ms <= 0:
        raise DecodeError("无法读取源文件时长（可能已损坏）", json.dumps(data)[:2000])
    return ProbeInfo(
        duration_ms=duration_ms,
        sample_rate=int(stream.get("sample_rate") or 0),
        channels=int(stream.get("channels") or 0),
        codec_name=str(stream.get("codec_name") or ""),
        format_name=str(fmt.get("format_name") or ""),
    )


_LOUDNORM_JSON = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.S)


def parse_loudnorm_json(stderr: str) -> dict | None:
    """从 loudnorm 的 stderr 抽 JSON 块（测量遍与归一遍各打印一份，取最后一份）。"""
    matches = _LOUDNORM_JSON.findall(stderr)
    if not matches:
        return None
    try:
        return json.loads(matches[-1])
    except json.JSONDecodeError:
        return None


def extract_segment(
    src: Path,
    dst: Path,
    start_ms: int,
    duration_ms: int,
    config: PreprocessConfig,
) -> None:
    """按毫秒从归一后的 WAV 截一段，强制 16k/单声道/16bit PCM。"""
    if duration_ms <= 0:
        raise DecodeError(f"切块时长非正数：{duration_ms}ms")
    run_ffmpeg(
        [
            config.ffmpeg_bin,
            "-hide_banner", "-nostdin", "-y",
            "-ss", f"{start_ms / 1000:.3f}",
            "-t", f"{duration_ms / 1000:.3f}",
            "-i", str(src),
            "-vn",
            "-ac", str(config.channels),
            "-ar", str(config.sample_rate),
            "-c:a", "pcm_s16le",
            str(dst),
        ],
        config,
    )


def read_pcm_16le_mono(path: Path, config: PreprocessConfig) -> bytes:
    """按 WAV 头读取 PCM 样本；格式不是 16k/单声道/16bit 时直接报错。"""
    try:
        with wave.open(str(path), "rb") as handle:
            if handle.getnchannels() != config.channels:
                raise DecodeError(f"归一产物声道数异常：{handle.getnchannels()}")
            if handle.getsampwidth() != config.bytes_per_sample:
                raise DecodeError(f"归一产物位深异常：{handle.getsampwidth() * 8}bit")
            if handle.getframerate() != config.sample_rate:
                raise DecodeError(f"归一产物采样率异常：{handle.getframerate()}")
            return handle.readframes(handle.getnframes())
    except (OSError, wave.Error) as exc:
        raise DecodeError(f"读取 WAV 失败：{exc}", str(exc)) from exc


def wav_duration_ms(path: Path) -> int:
    try:
        with wave.open(str(path), "rb") as handle:
            frames = handle.getnframes()
            rate = handle.getframerate() or 1
    except (OSError, wave.Error) as exc:
        raise DecodeError(f"读取 WAV 时长失败：{exc}", str(exc)) from exc
    return int(round(frames * 1000.0 / rate))