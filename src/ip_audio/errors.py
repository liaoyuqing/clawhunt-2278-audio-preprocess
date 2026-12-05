"""错误码与可重试语义。

对外只暴露三个错误码：FFMPEG_TIMEOUT / DECODE_ERROR / STORAGE_ERROR。
每个错误自带 retryable 标记，任务层把它原样写进结果与任务记录。
"""

from __future__ import annotations

FFMPEG_TIMEOUT = "FFMPEG_TIMEOUT"
DECODE_ERROR = "DECODE_ERROR"
STORAGE_ERROR = "STORAGE_ERROR"

_DEFAULT_RETRYABLE = {FFMPEG_TIMEOUT: True, DECODE_ERROR: False, STORAGE_ERROR: True}


class PreprocessError(Exception):
    """带错误码的预处理失败。"""

    def __init__(self, code: str, message: str, retryable: bool | None = None, detail: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail
        self.retryable = _DEFAULT_RETRYABLE.get(code, False) if retryable is None else retryable

    def as_dict(self) -> dict:
        return {
            "error_code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "detail": self.detail,
        }

    def __str__(self) -> str:  # pragma: no cover - 仅日志用
        return f"{self.code}: {self.message}"


class FfmpegTimeout(PreprocessError):
    def __init__(self, seconds: float, cmd: str):
        super().__init__(
            FFMPEG_TIMEOUT,
            f"ffmpeg/ffprobe 单次执行超过 {seconds:.0f} 秒被强制结束",
            retryable=True,
            detail=f"cmd={cmd}",
        )
        self.timeout_seconds = seconds


class DecodeError(PreprocessError):
    def __init__(self, message: str, stderr: str = ""):
        super().__init__(DECODE_ERROR, message, retryable=False, detail=stderr[-2000:])


class StorageError(PreprocessError):
    def __init__(self, message: str, detail: str = ""):
        super().__init__(STORAGE_ERROR, message, retryable=True, detail=detail)
