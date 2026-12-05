#!/usr/bin/env python3
"""把每个 chunk 的 ffprobe 实测结果写成文本报告（AC2 的可读证据）。

    python scripts/ffprobe_report.py --output-root var/acceptance-out
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def probe(path: Path) -> dict:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=codec_name,sample_fmt,sample_rate,channels,bits_per_sample",
         "-show_entries", "format=duration,size", "-of", "json", str(path)],
        capture_output=True, check=True, stdin=subprocess.DEVNULL,
    )
    return json.loads(proc.stdout.decode("utf-8", "replace"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="chunk ffprobe 报告")
    parser.add_argument("--output-root", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    root = Path(args.output_root) / "ip" / "audio"
    targets = sorted(root.glob("*/chunks/chunk_*.wav"))
    if not targets:
        print("no chunks found under", root)
        return 1
    lines = [
        "ffprobe 实测（每个 chunk 一行，字段取自 ffprobe JSON）",
        "file | codec | sample_fmt | sample_rate | channels | duration_s | size_bytes",
    ]
    for path in targets:
        data = probe(path)
        stream = (data.get("streams") or [{}])[0]
        fmt = data.get("format") or {}
        lines.append(
            " | ".join(
                [
                    str(path.relative_to(Path(args.output_root))).replace("\\", "/"),
                    str(stream.get("codec_name")),
                    str(stream.get("sample_fmt")),
                    str(stream.get("sample_rate")),
                    str(stream.get("channels")),
                    f"{float(fmt.get('duration') or 0):.3f}",
                    str(fmt.get("size")),
                ]
            )
        )
    text = "\n".join(lines) + "\n"
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
