"""把 SQL 文件包装成迁移操作。"""

from pathlib import Path

from django.db import migrations

_DIR = Path(__file__).parent / "sql"


def run_sql(name: str) -> migrations.RunSQL:
    """执行 ``sql`` 目录下的一个文件。整份交给数据库，不按分号拆开，函数体因此不会被截断。"""
    return migrations.RunSQL(
        [((_DIR / name).read_text(encoding="utf-8"), None)], migrations.RunSQL.noop
    )
