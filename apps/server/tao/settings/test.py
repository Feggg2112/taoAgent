"""单元测试。每次运行使用独立的测试库名，多个测试进程可以同时跑。"""

import base64
import json
import os
import tempfile
from pathlib import Path

os.environ.setdefault("TAO_ALLOW_NO_SECRETS", "1")

from tao.settings.base import *  # noqa: E402, F403

_dir = Path(tempfile.mkdtemp(prefix="tao-test-"))
_keys = _dir / "master_keys.json"
_keys.write_text(
    json.dumps(
        {
            "current": "k2",
            "keys": {
                "k1": base64.b64encode(b"1" * 32).decode(),
                "k2": base64.b64encode(b"2" * 32).decode(),
            },
        }
    )
)

SECRET_KEY = "test-only"
ALLOWED_HOSTS = ["*"]
TAO_MASTER_KEYS_FILE = str(_keys)
TAO_STAGING_DIR = str(_dir / "staging")
TAO_FILES_DIR = str(_dir / "files")
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = False

DATABASES["default"].update(  # noqa: F405
    HOST=os.environ.get("TAO_TEST_DB_HOST", "testdb"),
    USER="postgres",
    PASSWORD="test-only",
    NAME="postgres",
    OPTIONS={},
    TEST={"NAME": os.environ.get("TAO_TEST_DB", "test_tao")},
)
LOGGING["root"]["level"] = "WARNING"  # noqa: F405
