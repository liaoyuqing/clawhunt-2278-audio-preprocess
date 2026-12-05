"""异步 worker 入口（基于标准库的进程内队列，便于集成测试）。

生产环境把 run_forever 换成 RQ/Celery/ARQ 的 consumer 即可；
任务函数本身 preprocess_audio 不依赖任何队列实现。
"""

from __future__ import annotations

import json
import logging
import queue
import threading
from dataclasses import dataclass
from pathlib import Path

from .config import PreprocessConfig
from .storage import LocalStorage
from .task import PreprocessResult, preprocess_audio

log = logging.getLogger("ip_audio.worker")


@dataclass(frozen=True)
class TaskEnvelope:
    """队列消息：audio_file_id + 可选重试次数。"""

    audio_file_id: str
    source_key: str | None = None
    task_id: str | None = None
    attempt: int = 1


class PreprocessWorker:
    """串行消费 preprocess 任务；自己的临时目录在每次任务后清空。"""

    def __init__(self, config: PreprocessConfig | None = None, storage: LocalStorage | None = None):
        self.config = config or PreprocessConfig.from_env()
        self.storage = storage or LocalStorage(self.config.output_root)
        self.queue: "queue.Queue[TaskEnvelope]" = queue.Queue()
        self.results: list[PreprocessResult] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def submit(self, envelope: TaskEnvelope) -> None:
        self.queue.put(envelope)

    def run_once(self) -> PreprocessResult:
        envelope = self.queue.get(timeout=5)
        try:
            result = preprocess_audio(
                envelope.audio_file_id,
                self.storage,
                self.config,
                source_key=envelope.source_key,
                task_id=envelope.task_id,
            )
        finally:
            self.queue.task_done()
        result.attempts = envelope.attempt
        self.results.append(result)
        if not result.ok:
            payload = json.dumps(result.error, ensure_ascii=False)
            log.warning("preprocess failed: %s retryable=%s", payload, (result.error or {}).get("retryable"))
        return result

    def run_forever(self) -> None:  # pragma: no cover - 常驻循环
        while not self._stop.is_set():
            try:
                self.run_once()
            except queue.Empty:
                continue

    def start(self) -> None:  # pragma: no cover - 常驻循环
        self._thread = threading.Thread(target=self.run_forever, name="ip-audio-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:  # pragma: no cover - 常驻循环
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def leftover_temp_dirs(self) -> list[str]:
        """列出仍在磁盘上的任务隔离目录（正常应恒为空）。"""
        root = Path(self.config.work_root) / "tasks"
        if not root.exists():
            return []
        return sorted(str(p) for p in root.iterdir() if p.is_dir())
