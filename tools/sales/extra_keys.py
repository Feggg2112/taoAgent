"""仅为新增销售样本库创建独立本地凭据，不覆盖已有凭据。"""

import os
import secrets
from pathlib import Path

os.umask(0o077)
for name in ("ms", "ms_reader", "doris", "doris_reader"):
    path = Path(__file__).resolve().with_name(".env." + name)
    if not path.exists():
        with path.open("x") as file:
            file.write("Aa9!" + secrets.token_hex(22))
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise PermissionError(path)
