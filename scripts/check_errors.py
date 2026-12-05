#!/usr/bin/env python3
"""AC3 证据脚本：模拟 ffmpeg 失败，验证隔离目录清理与错误码/可重试标记。

三个场景各跑一次真实任务调用（ffmpeg/ffprobe 换成 tests/fake/fake_ffmpeg.py）：
  1. ffmpeg 非零退出       → DECODE_ERROR，retryable=false，隔离目录已删
  2. ffmpeg 卡住超时       → FFMPEG_TIMEOUT，retryable=true，隔离目录已删
  3. 源文件不存在          → STORAGE_ERROR，retryable=true，隔离目录已删

输出 docs/checks/ac3-errors.log（UTF-8）并打印同一内容；退出码 0 全部符合预期。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ip_audio.config import PreprocessConfig  # noqa: E402
from ip_audio.errors import DECODE_ERROR, FFMPEG_TIMEOUT, STORAGE_ERROR  # noqa: E402
from ip_audio.storage import LocalStorage, default_source_key  # noqa: E402
from ip_audio.task import preprocess_audio  # noqa: E402

FAKE = ROOT / "tests" / "fake" / "fake_ffmpeg.py"


def stub_bin() -> str:
    return '"' + sys.executable + '" "' + str(FAKE) + '"'


def task_dirs(cfg: PreprocessConfig) -> list[str]:
    root = Path(cfg.work_root) / "tasks"
    return [p.name for p in root.iterdir() if p.is_dir()] if root.exists() else []


def main() -> int:
    base_cfg = PreprocessConfig()
    work = ROOT / "var" / "ac3-work"
    out = ROOT / "var" / "ac3-out"
    # 每次从干净的工作根开始：重复执行本脚本时，上一轮的残留目录会让"无遗留"断言假红。
    shutil.rmtree(work, ignore_errors=True)
    cfg = replace(base_cfg, work_root=work, output_root=out, ffmpeg_timeout_s=0.4,
                  ffmpeg_bin=stub_bin(), ffprobe_bin=stub_bin())
    store = LocalStorage(out)

    key = default_source_key("audio-ac3-decode")
    store.write_bytes(key, b"not-a-real-audio")

    lines: list[str] = ["AC3 证据：模拟 ffmpeg 失败的清理与错误码", ""]
    failures: list[str] = []

    def run(label: str, audio_id: str, source: str, task_id: str, expect_code: str,
            expect_retryable: bool, mode: str | None) -> None:
        if mode is None:
            os.environ.pop("FAKE_FFMPEG_MODE", None)
        else:
            os.environ["FAKE_FFMPEG_MODE"] = mode
            os.environ["FAKE_FFMPEG_SLEEP"] = "5"
        result = preprocess_audio(audio_id, store, cfg, source_key=source, task_id=task_id)
        leftover = task_dirs(cfg)
        got = (result.error or {}).get("error_code")
        retryable = (result.error or {}).get("retryable")
        workdir = Path(cfg.work_root) / "tasks" / task_id
        ok = (
            result.status == "failed"
            and got == expect_code
            and retryable is expect_retryable
            and result.workdir_cleaned is True
            and not workdir.exists()
            and leftover == []
        )
        lines.append("场景: " + label)
        lines.append("  status=" + str(result.status) + "  error_code=" + str(got)
                     + "  retryable=" + str(retryable).lower())
        lines.append("  workdir_cleaned=" + str(result.workdir_cleaned).lower()
                     + "  workdir_exists=" + str(workdir.exists()).lower()
                     + "  leftover_task_dirs=" + json.dumps(leftover))
        lines.append("  expected: error_code=" + expect_code + "  retryable=" + str(expect_retryable).lower()
                     + "  cleanup=true  leftover=[]")
        lines.append("  RESULT: " + ("PASS" if ok else "FAIL"))
        lines.append("")
        if not ok:
            failures.append(label)

    try:
        run("ffmpeg 非零退出", "audio-ac3-decode", key, "ac3-decode", DECODE_ERROR, False, "fail")
        run("ffmpeg 执行超时（0.4 秒上限）", "audio-ac3-timeout", key, "ac3-timeout", FFMPEG_TIMEOUT, True, "timeout")
        run("源文件不存在", "audio-ac3-missing", default_source_key("audio-ac3-missing"), "ac3-missing",
            STORAGE_ERROR, True, None)
    finally:
        os.environ.pop("FAKE_FFMPEG_MODE", None)
        os.environ.pop("FAKE_FFMPEG_SLEEP", None)

    lines.append("SUMMARY: " + ("PASS" if not failures else "FAIL " + ", ".join(failures)))
    text = "\n".join(lines) + "\n"
    log = ROOT / "docs" / "checks" / "ac3-errors.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(text, encoding="utf-8")
    print(text)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
