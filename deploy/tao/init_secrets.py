"""生成本机部署需要的 secret 文件，已存在的不覆盖，也不打印内容。

用法：python3 deploy/tao/init_secrets.py
主密钥丢失后，已保存的源库密码、模型密钥和分享链接都无法解开，请与数据库备份分开保管。
"""

import base64
import json
import os
import secrets
from pathlib import Path

DIR = Path(__file__).resolve().parent / "secrets"


def write_once(name: str, text: str) -> None:
    """只在文件不存在时写入，权限仅本人可读写。"""
    path = DIR / name
    if path.exists():
        print("已存在", name)
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    print("已生成", name)


if __name__ == "__main__":
    DIR.mkdir(mode=0o700, exist_ok=True)
    for name in ("db_owner", "db_web", "db_worker", "secret_key"):
        write_once(name, secrets.token_urlsafe(36))
    key = base64.b64encode(secrets.token_bytes(32)).decode()
    write_once("master_keys", json.dumps({"current": "k1", "keys": {"k1": key}}))
