"""文件存储抽象层：逻辑 ``storage_key`` 与物理路径分离，默认落地本地持久卷并预留对象存储扩展。"""

from abc import ABC, abstractmethod
from pathlib import Path
from uuid import uuid4

from . import settings


class StorageBackend(ABC):
    """存储后端抽象接口（后续可平滑实现 S3 兼容适配器）。"""

    @abstractmethod
    def save_bytes(self, key: str, data: bytes) -> None:
        """按逻辑键写入二进制内容。"""

    @abstractmethod
    def read_bytes(self, key: str) -> bytes:
        """按逻辑键读取二进制内容。"""

    @abstractmethod
    def delete(self, key: str) -> None:
        """删除指定逻辑键对应对象（不存在时静默忽略）。"""

    @abstractmethod
    def local_path(self, key: str) -> Path:
        """返回供 DuckDB / PyArrow 读取的本地文件路径。"""


class LocalStorageBackend(StorageBackend):
    """基于本地持久卷目录的存储实现，内置路径穿越防护。"""

    def __init__(self, root: Path | None = None):
        self._root = (root or settings.get_storage_dir()).resolve()

    def _resolve(self, key: str) -> Path:
        """校验并解析逻辑键为绝对路径，拒绝 ``..`` 或绝对路径穿越。"""
        if not key or key.startswith("/") or ".." in Path(key).parts:
            raise ValueError("非法存储标识")
        target = (self._root / key).resolve()
        if not target.is_relative_to(self._root):
            raise ValueError("非法存储路径")
        return target

    def save_bytes(self, key: str, data: bytes) -> None:
        target = self._resolve(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)

    def read_bytes(self, key: str) -> bytes:
        return self._resolve(key).read_bytes()

    def delete(self, key: str) -> None:
        target = self._resolve(key)
        if target.exists():
            target.unlink()

    def local_path(self, key: str) -> Path:
        return self._resolve(key)


def make_storage_key(prefix: str, owner_id: str, ext: str) -> str:
    """生成与原始文件名解耦的唯一逻辑存储键。"""
    clean_ext = ext.lower().lstrip(".")
    return f"{prefix}/{owner_id}/{uuid4().hex}.{clean_ext}"


def get_storage() -> StorageBackend:
    """返回当前配置的存储后端实例。"""
    return LocalStorageBackend()
