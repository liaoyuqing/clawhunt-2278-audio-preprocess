#!/usr/bin/env python3
"""AC 验收脚本：一条命令跑完 60 分钟样例，并逐条断言验收标准。

覆盖：
  AC1  60 分钟样例 → 6~7 块；相邻块首尾相接（gap=0）或重叠 <= 2 秒；
       is_hard_cut 为真时必须存在重叠。
  AC2  每块 <= 10 分钟；每个块 WAV 用 ffprobe 校验为 16kHz / 单声道 / 16bit PCM。
  AC3  模拟 ffmpeg 失败 → 隔离目录被清理、错误码写入正确（由 pytest 用例覆盖，
       本脚本只跑真实音频链路；pytest 结果另行落 docs/checks/）。

用法：
    python scripts/check_acceptance.py --sample var/samples/sample_60min.mp3
输出：stdout 打印逐条 PASS/FAIL 与实测值；退出码 0 全通过。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ip_audio.config import PreprocessConfig  # noqa: E402
from ip_audio.storage import LocalStorage  # noqa: E402
from ip_audio.task import preprocess_audio  # noqa: E402

MAX_CHUNK_MS = 10 * 60 * 1000
OVERLAP_LIMIT_MS = 2000
EXPECTED_MIN, EXPECTED_MAX = 6, 7


def ffprobe_stream(path: Path) -> dict:
    proc = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "a:0",
            "-show_entries", "stream=sample_rate,channels,codec_name,bits_per_sample",
            "-show_entries", "format=duration",
            "-of", "json", str(path),
        ],
        capture_output=True,
        check=True,
        stdin=subprocess.DEVNULL,
    )
    data = json.loads(proc.stdout.decode("utf-8", "replace"))
    stream = (data.get("streams") or [{}])[0]
    return {
        "sample_rate": int(stream.get("sample_rate") or 0),
        "channels": int(stream.get("channels") or 0),
        "codec_name": stream.get("codec_name"),
        "duration_s": float((data.get("format") or {}).get("duration") or 0),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="2278 验收脚本")
    parser.add_argument("--sample", required=True, help="60 分钟虚构样例 mp3")
    parser.add_argument("--work-root", default="var/acceptance-work")
    parser.add_argument("--output-root", default="var/acceptance-out")
    parser.add_argument("--audio-id", default="sample-60min")
    parser.add_argument("--json-out", default="docs/checks/ac-result.json")
    parser.add_argument("--log-out", default="docs/checks/acceptance.log")
    args = parser.parse_args(argv)

    sample = Path(args.sample)
    if not sample.exists():
        print(f"FAIL 样例不存在：{sample}（先跑 python scripts/make_sample_audio.py）")
        return 2

    # 每次从干净的工作根开始，避免上一次被中断的残留影响清理断言
    import shutil

    if Path(args.work_root).exists():
        shutil.rmtree(args.work_root, ignore_errors=True)

    config = PreprocessConfig.from_env()
    from dataclasses import replace

    config = replace(config, work_root=Path(args.work_root), output_root=Path(args.output_root))
    store = LocalStorage(config.output_root)
    key = "uploads/" + args.audio_id + "/source.bin"
    dst = store.ensure_parent(key)
    dst.write_bytes(sample.read_bytes())

    result = preprocess_audio(args.audio_id, store, config, source_key=key)
    failures: list[str] = []
    lines: list[str] = []

    def check(name: str, passed: bool, detail: str) -> None:
        lines.append(("[PASS] " if passed else "[FAIL] ") + name + " :: " + detail)
        if not passed:
            failures.append(name + " :: " + detail)

    if not result.ok:
        check("task_status", False, json.dumps(result.error, ensure_ascii=False))
        log_path = Path(args.log_out)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print("\n".join(lines))
        return 1
    check("task_status", True, f"status={result.status} chunks={len(result.chunks)} total_ms={result.duration_ms}")

    chunks = result.chunks
    check("AC1.chunk_count", EXPECTED_MIN <= len(chunks) <= EXPECTED_MAX, f"实测 {len(chunks)}，期望 {EXPECTED_MIN}-{EXPECTED_MAX}")

    bad_gap: list[str] = []
    for prev, cur in zip(chunks, chunks[1:]):
        gap = cur.start_ms - prev.end_ms
        if gap > 0:
            bad_gap.append(f"#{prev.chunk_no}->#{cur.chunk_no} gap={gap}ms 不相接")
        elif -gap > OVERLAP_LIMIT_MS:
            bad_gap.append(f"#{prev.chunk_no}->#{cur.chunk_no} overlap={-gap}ms 超过 {OVERLAP_LIMIT_MS}ms")
    check("AC1.adjacency", not bad_gap, "; ".join(bad_gap) if bad_gap else f"{len(chunks) - 1} 处衔接 gap 全部为 0")

    first_start = chunks[0].start_ms
    last_end = chunks[-1].end_ms
    check("AC1.cover_full", first_start == 0 and abs(last_end - result.duration_ms) <= 50,
          f"first_start={first_start} last_end={last_end} duration={result.duration_ms}")

    dup_no = [c.chunk_no for c in chunks] != list(range(len(chunks)))
    check("AC1.chunk_no", not dup_no, "chunk_no 从 0 连续递增")

    hard_overlap_ok = True
    hard_detail: list[str] = []
    for prev, cur in zip(chunks, chunks[1:]):
        if prev.is_hard_cut and cur.start_ms >= prev.end_ms:
            hard_overlap_ok = False
            hard_detail.append(f"#{prev.chunk_no} 硬切但下一块没有重叠")
    check("AC1.hard_cut_overlap", hard_overlap_ok, "; ".join(hard_detail) if hard_detail else "硬切块均有 2 秒重叠或本样例无需硬切")

    too_long = [c.chunk_no for c in chunks if c.end_ms - c.start_ms > MAX_CHUNK_MS]
    check("AC2.max_duration", not too_long, f"超限块={too_long}" if too_long else f"最长块={max(c.end_ms - c.start_ms for c in chunks)}ms")

    fmt_bad: list[str] = []
    durations: list[float] = []
    for chunk in chunks:
        path = store.resolve(chunk.storage_key)
        info = ffprobe_stream(path)
        durations.append(round(info["duration_s"], 3))
        if info["sample_rate"] != 16000 or info["channels"] != 1 or info["codec_name"] != "pcm_s16le":
            fmt_bad.append(f"#{chunk.chunk_no} {info}")
    check("AC2.format_16k_mono_16bit", not fmt_bad, "; ".join(fmt_bad) if fmt_bad else "全部 chunk 均为 pcm_s16le 16000Hz 单声道")

    manifest_path = store.resolve(result.manifest_key or "")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    required = {"chunk_no", "start_ms", "end_ms", "storage_key", "is_hard_cut"}
    missing = [k for k in required if any(k not in c for c in manifest["chunks"])]
    check("AC1.manifest_fields", not missing and len(manifest["chunks"]) == len(chunks),
          f"缺字段={missing} manifest_chunks={len(manifest['chunks'])}")

    leftover = [str(p) for p in (Path(config.work_root) / "tasks").glob("*") if p.is_dir()]
    check("cleanup.after_success", not leftover, f"遗留目录={leftover}" if leftover else "隔离目录已清空")

    payload = {
        "audio_file_id": args.audio_id,
        "chunk_count": len(chunks),
        "total_ms": result.duration_ms,
        "loudness": result.loudness,
        "silence_count": result.silence_count,
        "chunks": [
            {
                "chunk_no": c.chunk_no,
                "start_ms": c.start_ms,
                "end_ms": c.end_ms,
                "duration_s": round((c.end_ms - c.start_ms) / 1000.0, 3),
                "probed_duration_s": durations[i],
                "is_hard_cut": c.is_hard_cut,
                "storage_key": c.storage_key,
            }
            for i, c in enumerate(chunks)
        ],
        "checks": lines,
        "passed": not failures,
    }
    out = Path(args.json_out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log_path = Path(args.log_out)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    summary = [
        "sample: " + str(sample),
        "audio_file_id: " + args.audio_id,
        "chunks: " + str(len(chunks)),
        "total_ms: " + str(result.duration_ms),
        "loudness: " + json.dumps(result.loudness, ensure_ascii=False),
        "silence_intervals: " + str(result.silence_count),
        "chunk_table:",
        "  no | start_ms | end_ms | duration_ms | probed_s | is_hard_cut | storage_key",
    ]
    for i, c in enumerate(chunks):
        summary.append(
            "  " + str(c.chunk_no) + " | " + str(c.start_ms) + " | " + str(c.end_ms) + " | "
            + str(c.end_ms - c.start_ms) + " | " + f"{durations[i]:.3f}" + " | "
            + str(c.is_hard_cut).lower() + " | " + c.storage_key
        )
    summary += [""] + lines + ["", "RESULT: " + ("PASS" if not failures else "FAIL")]
    log_path.write_text("\n".join(summary) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print("RESULT:", "PASS" if not failures else "FAIL", "chunks=", len(chunks))
    print("log written:", log_path)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())