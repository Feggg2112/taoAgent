"""部署步骤：允许应用账号登录并设置密码。密码从 secret 文件读取，不出现在命令行和日志里。"""

from django.core.management.base import BaseCommand
from django.db import connection
from psycopg import sql

from tao.settings.base import secret


class Command(BaseCommand):
    """重复执行是安全的，换密码时改 secret 文件后重跑。"""

    help = "为 tao_web、tao_worker 设置登录密码"

    def handle(self, *args, **options) -> None:
        for role in ("tao_web", "tao_worker"):
            password = secret(f"{role.upper()}_PASSWORD")
            with connection.cursor() as cur:
                cur.execute(
                    sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}")
                    .format(sql.Identifier(role), sql.Literal(password))
                    .as_string(cur.connection)
                )
            self.stdout.write(f"{role} 已可登录")
