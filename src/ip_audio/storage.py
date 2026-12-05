"""本地对象存储 mock：storage_key 与磁盘路径的映射。

真实环境换 S3/OSS 时只替换本类；任务层只依赖 storage_key 语义，
任何读写失败统一转成 STORAGE_ERROR。
"""

from __future__ import annotations

import shutil
from pathlib import Path

from .errors import StorageError


class LocalStorage:
    """以 root 为桶根的本地存储。"""

    def __init__(self, root: Path):
        self.root = Path(root)

    def resolve(self, key: str) -> Path:
        if not key or key.startswith("/") or ".." in Path(key).parts:
            raise StorageError(f"非法 storage_key：{key}")
        return self.root / key

    def ensure_parent(self, key: str) -> Path:
        path = self.resolve(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError("无法创建存储目录", str(exc)) from exc
        return path

    def read_bytes(self, key: str) -> bytes:
        path = self.resolve(key)
        try:
            return path.read_bytes()
        except OSError as exc:
            raise StorageError(f"读取失败：{key}", str(exc)) from exc

    def write_bytes(self, key: str, data: bytes) -> str:
        path = self.ensure_parent(key)
        try:
            path.write_bytes(data)
        except OSError as exc:
            raise StorageError(f"写入失败：{key}", str(exc)) from exc
        return key

    def put_file(self, key: str, src: Path) -> str:
        dst = self.ensure_parent(key)
        try:
            shutil.copyfile(src, dst)
        except OSError as exc:
            raise StorageError(f"写入失败：{key}", str(exc)) from exc
        return key

    def get_file(self, key: str, dst: Path) -> Path:
        src = self.resolve(key)
        try:
            Path(dst).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        except OSError as exc:
            raise StorageError(f"读取失败：{key}", str(exc)) from exc
        return Path(dst)

    def exists(self, key: str) -> bool:
        try:
            return self.resolve(key).exists()
        except StorageError:
            return False

    def size(self, key: str) -> int:
        try:
            return self.resolve(key).stat().st_size
        except OSError as exc:
            raise StorageError(f"读取大小失败：{key}", str(exc)) from exc


def default_source_key(audio_file_id: str) -> str:
    """audio_file_id 到源文件 storage_key 的约定（上传表见 README 对接点）。"""
    return f"uploads/{audio_file_id}/source.bin"


def chunk_key(audio_file_id: str, chunk_no: int) -> str:
    return f"ip/audio/{audio_file_id}/chunks/chunk_{chunk_no:03d}.wav"


def manifest_key(audio_file_id: str) -> str:
    return f"ip/audio/{audio_file_id}/chunks.json"


def ensure_dir(path: Path) -> Path:
    try:
        Path(path).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StorageError("无法创建目录", f"path={path} {exc}") from exc
    return Path(path)


def remove_tree(path: Path) -> bool:
    """尽力删除隔离目录，返回是否已不存在。"""
    target = Path(path)
    if not target.exists():
        return True
    shutil.rmtree(target, ignore_errors=True)
    return not target.exists()


def is_within(child: Path, parent: Path) -> bool:
    try:
        Path(child).resolve().relative_to(Path(parent).resolve())
    except (ValueError, OSError):
        return False
    return True
