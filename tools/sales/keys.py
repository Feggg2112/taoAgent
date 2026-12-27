import os
import secrets
from pathlib import Path

os.chdir(Path(__file__).parent)
os.umask(0o077)
for name in ("my", "pg", "my_reader", "pg_reader"):
    path = Path(".env." + name)
    if not path.exists():
        with path.open("x") as file:
            file.write(secrets.token_hex(24))
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise PermissionError(path)
