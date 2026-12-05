"""worker 队列包装：结果回收、失败重试标记、隔离目录清空。"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

from ip_audio.config import PreprocessConfig
from ip_audio.storage import LocalStorage, default_source_key
from ip_audio.worker import PreprocessWorker, TaskEnvelope

FAKE = Path(__file__).resolve().parent / "fake" / "fake_ffmpeg.py"


def test_worker_reports_retryable_failure_and_leaves_no_temp(tmp_path: Path) -> None:
    cfg = replace(
        PreprocessConfig(),
        work_root=tmp_path / "work",
        output_root=tmp_path / "out",
        ffmpeg_bin=f'"{sys.executable}" "{FAKE}"',
        ffprobe_bin=f'"{sys.executable}" "{FAKE}"',
    )
    store = LocalStorage(cfg.output_root)
    key = default_source_key("audio-worker-200")
    store.write_bytes(key, b"payload")

    worker = PreprocessWorker(cfg, store)
    worker.submit(TaskEnvelope(audio_file_id="audio-worker-200", source_key=key, task_id="w-200", attempt=2))
    result = worker.run_once()

    assert result.status == "failed"
    assert result.error is not None
    assert result.error["error_code"] == "DECODE_ERROR"
    assert result.error["retryable"] is False
    assert result.attempts == 2
    assert worker.leftover_temp_dirs() == []
