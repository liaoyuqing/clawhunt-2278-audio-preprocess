"""ip.preprocess_audio — 录音预处理 worker（转码 / 响度归一 / 静音切块）。

本包只做本地音频处理：ffmpeg/ffprobe 子进程 + 纯 Python 的切块规划，
不调用任何外部在线服务。
"""

from .chunking import ChunkPlan, plan_chunks
from .config import PreprocessConfig
from .errors import DECODE_ERROR, FFMPEG_TIMEOUT, STORAGE_ERROR, PreprocessError
from .storage import LocalStorage
from .task import ChunkRecord, PreprocessResult, preprocess_audio

__all__ = [
    "DECODE_ERROR",
    "FFMPEG_TIMEOUT",
    "STORAGE_ERROR",
    "ChunkPlan",
    "ChunkRecord",
    "LocalStorage",
    "PreprocessConfig",
    "PreprocessError",
    "PreprocessResult",
    "plan_chunks",
    "preprocess_audio",
]
