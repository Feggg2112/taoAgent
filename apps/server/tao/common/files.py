"""文件存取。

原始文件和 Parquet 都用随机路径，与来源名称和所有者无关，交接时不用移动。
Web 只能写暂存目录，正式目录由 Worker 写入。没有任何接口返回原始文件。
将来换成对象存储，只需新增一个实现。
"""

import os
import secrets
import shutil
from pathlib import Path
from typing import BinaryIO

from django.conf import settings

from tao.common.errors import Problem


class FileStore:
    """本地卷实现。``key`` 是相对路径，形如 ``ab/<随机名>``。"""

    def __init__(self, staging: Path, final: Path) -> None:
        self._staging = staging.resolve()
        self._final = final.resolve()

    @staticmethod
    def new_key(suffix: str = "") -> str:
        """生成随机路径。``suffix`` 只能是平台给定的扩展名，不能来自用户文件名。"""
        name = secrets.token_hex(20)
        return f"{name[:2]}/{name}{suffix}"

    def _resolve(self, root: Path, key: str) -> Path:
        path = (root / key).resolve()
        if root not in path.parents:
            raise ValueError("文件路径越界")
        return path

    def save_staging(self, key: str, stream: BinaryIO, max_bytes: int) -> int:
        """把上传内容写进暂存目录，超过上限立即停止并删除，返回字节数。"""
        path = self._resolve(self._staging, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        try:
            with open(path, "xb") as out:
                while chunk := stream.read(1024 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        raise Problem(
                            "VALIDATION_FAILED", f"文件不能超过 {max_bytes // 1024 // 1024} MB"
                        )
                    out.write(chunk)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return size

    def staging_path(self, key: str) -> Path:
        """暂存文件的绝对路径。"""
        return self._resolve(self._staging, key)

    def final_path(self, key: str) -> Path:
        """正式文件的绝对路径。交给查询引擎前必须先确认版本和授权。"""
        return self._resolve(self._final, key)

    def exists(self, key: str) -> bool:
        """正式文件是否还在。"""
        return self.final_path(key).is_file()

    def promote(self, key: str) -> Path:
        """把暂存文件移入正式目录，仅 Worker 调用。已经移入时直接返回，可以安全重做。"""
        target = self.final_path(key)
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_suffix(target.suffix + ".part")
            shutil.copyfile(self.staging_path(key), partial)
            os.replace(partial, target)
        self.staging_path(key).unlink(missing_ok=True)
        return target

    def prepare_final(self, key: str) -> Path:
        """准备写入正式目录的新文件，返回路径，仅 Worker 调用。"""
        path = self.final_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def remove(self, key: str) -> None:
        """删除正式文件/目录与暂存文件。必须在数据库事务提交之后调用。"""
        for path in (self.final_path(key), self.staging_path(key)):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)


def store() -> FileStore:
    """按部署配置取得文件存储。"""
    return FileStore(Path(settings.TAO_STAGING_DIR), Path(settings.TAO_FILES_DIR))
