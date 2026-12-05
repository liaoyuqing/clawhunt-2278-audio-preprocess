#!/usr/bin/env python3
"""生成虚构样例音频（纯合成，不含任何真实录音或个人信息）。

60 分钟样例 = 若干段正弦音 + 若干段数字静音，用 ffmpeg lavfi 的 sine / aevalsrc
拼成 MP3（44.1kHz 立体声 128kbps），故意不是 16kHz 单声道，用来验证转码链路。

静音段位置即为期望切点：长静音（>= 0.6s）是合法切点，短停顿（0.3s）低于
min_silence_ms=500，应当被忽略——这正好检验静音阈值是否真的生效。

用法：
    python scripts/make_sample_audio.py --out var/samples/sample_60min.mp3
    python scripts/make_sample_audio.py --out var/samples/sample_short.mp3 --duration 30
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

SAMPLE_RATE = 44100
LONG_PAUSE_S = 2.0
SHORT_PAUSE_S = 0.3

# 60 分钟样例的 6 处长静音起点（秒）：每处 2 秒，切点取静音中点，
# 于是得到 7 块、每块约 514 秒（8.6 分钟），全部低于 10 分钟上限。
CUT_STARTS_S = (513.0, 1027.0, 1542.0, 2056.0, 2570.0, 3085.0)
# 额外的短停顿（0.3 秒，低于 min_silence_ms=500），不应成为切点。
SHORT_PAUSE_AT_S = (300.0, 900.0, 1500.0, 2100.0, 3000.0)

TONE_HZ = (320.0, 440.0, 523.25, 660.0)


def build_plan(
    total_s: float,
    cut_starts: tuple[float, ...] | None = None,
    short_pause_at: tuple[float, ...] | None = None,
) -> list[tuple[str, float, float]]:
    """返回 [(kind, duration_s, tone_hz)]，kind 为 tone 或 silence。"""
    long_at = CUT_STARTS_S if cut_starts is None else cut_starts
    short_at = SHORT_PAUSE_AT_S if short_pause_at is None else short_pause_at
    pauses = sorted([(at, LONG_PAUSE_S) for at in long_at] + [(at, SHORT_PAUSE_S) for at in short_at])
    pauses = [(at, dur) for at, dur in pauses if at + dur <= total_s - 1.0]
    plan: list[tuple[str, float, float]] = []
    cursor = 0.0
    tone_index = 0
    for at, dur in pauses:
        if at > cursor:
            plan.append(("tone", at - cursor, TONE_HZ[tone_index % len(TONE_HZ)]))
            tone_index += 1
            cursor = at
        plan.append(("silence", dur, 0.0))
        cursor += dur
    if total_s > cursor:
        plan.append(("tone", total_s - cursor, TONE_HZ[tone_index % len(TONE_HZ)]))
    return plan


def _tone_source(hz: float, seconds: float, gain: float = 0.25) -> str:
    fade = min(0.02, seconds / 4)
    return (
        f"sine=frequency={hz:.2f}:duration={seconds:.3f}:sample_rate={SAMPLE_RATE},"
        f"volume={gain:g},aformat=channel_layouts=stereo,"
        f"afade=t=in:st=0:d={fade:.3f},afade=t=out:st={max(0.0, seconds - fade):.3f}:d={fade:.3f}"
    )


def _silence_source(seconds: float) -> str:
    return f"aevalsrc=0:d={seconds:.3f}:s={SAMPLE_RATE}:c=stereo"


def build_command(plan: list[tuple[str, float, float]], out_path: Path) -> list[str]:
    inputs: list[str] = []
    labels: list[str] = []
    for index, (kind, duration, hz) in enumerate(plan):
        source = _tone_source(hz, duration) if kind == "tone" else _silence_source(duration)
        inputs += ["-f", "lavfi", "-i", source]
        labels.append(f"[{index}:a]")
    graph = "".join(labels) + f"concat=n={len(plan)}:v=0:a=1[out]"
    return [
        "ffmpeg", "-hide_banner", "-nostdin", "-y",
        *inputs,
        "-filter_complex", graph,
        "-map", "[out]",
        "-ac", "2", "-ar", str(SAMPLE_RATE),
        "-c:a", "libmp3lame", "-b:a", "128k",
        str(out_path),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成虚构样例音频（lavfi 合成）")
    parser.add_argument("--out", required=True, help="输出 mp3 路径")
    parser.add_argument("--duration", type=float, default=3600.0, help="总时长（秒），默认 3600")
    parser.add_argument("--plan-json", default=None, help="把合成计划写成 JSON，便于断言切点")
    parser.add_argument("--cut-starts", default=None, help="逗号分隔的长静音起点（秒），默认 60 分钟样例的布置")
    parser.add_argument("--short-pause-at", default=None, help="逗号分隔的短停顿位置（秒）")
    args = parser.parse_args(argv)

    def _floats(raw: str | None) -> tuple[float, ...] | None:
        if raw is None:
            return None
        return tuple(float(x) for x in raw.split(",") if x.strip())

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plan = build_plan(args.duration, _floats(args.cut_starts), _floats(args.short_pause_at))
    cmd = build_command(plan, out_path)
    print("segments:", len(plan), "total_s:", round(sum(p[1] for p in plan), 3))
    # ffmpeg 的构建日志留在内部，失败时只回显尾部，避免污染外层命令输出。
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        sys.stderr.write((proc.stderr or "")[-2000:])
        return proc.returncode
    print("ffmpeg segments written:", proc.stderr.count("Input #"), "inputs")
    print("written:", out_path, out_path.stat().st_size, "bytes")
    if args.plan_json:
        import json

        payload = {
            "sample_rate": SAMPLE_RATE,
            "channels": 2,
            "total_s": round(sum(p[1] for p in plan), 3),
            "segments": [{"kind": k, "duration_s": round(d, 3), "tone_hz": hz} for k, d, hz in plan],
            "cut_starts_s": list(CUT_STARTS_S),
            "long_pause_s": LONG_PAUSE_S,
            "short_pause_s": SHORT_PAUSE_S,
            "short_pause_at_s": list(SHORT_PAUSE_AT_S),
        }
        Path(args.plan_json).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("plan:", args.plan_json)
    return 0


if __name__ == "__main__":
    sys.exit(main())