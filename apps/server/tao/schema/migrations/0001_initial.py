"""首个版本：41 张业务表、分享的状态视图与保护触发器、应用账号的权限。"""

from django.db import migrations

from tao.schema.sqlfile import run_sql


class Migration(migrations.Migration):
    """全新建库，没有旧数据要迁。"""

    initial = True
    dependencies = [("sessions", "0001_initial")]
    operations = [
        run_sql("0001_tables.sql"),
        run_sql("0001_share_guard.sql"),
        run_sql("0001_runtime_roles.sql"),
    ]
