"""部署步骤：创建首个管理员。之后的管理员只能由管理员在页面上添加或授予。"""

import getpass
import os
import sys
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from tao.accounts import rules
from tao.accounts.admins import has_active_admin, serialize_admin_changes
from tao.accounts.service import insert_account
from tao.audit import service as audit
from tao.common.db import atomic
from tao.common.errors import Problem
from tao.common.passwords import hash_password

PASSWORD_FILE_ENV = "TAO_ADMIN_PASSWORD_FILE"


class Command(BaseCommand):
    """已有启用的管理员时不做任何改动，因此可以放进重复执行的部署步骤。"""

    help = (
        f"创建首个管理员。密码从 {PASSWORD_FILE_ENV} 指向的文件读取，没有设置时从标准输入读取，"
        "不接受命令行参数，避免留在进程列表和命令历史里"
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument("--login-name", required=True, help="账号名")
        parser.add_argument("--display-name", required=True, help="姓名")

    def handle(self, *args, **options) -> None:
        if has_active_admin():
            self.stdout.write("已有启用的管理员，没有改动")
            return
        try:
            login_name = rules.check_login_name(options["login_name"])
            display_name = rules.check_display_name(options["display_name"])
            password = self._read_password()
            rules.check_password(password)
            created = self._create(login_name, display_name, hash_password(password))
        except Problem as exc:
            # 同名的业务账号不会被悄悄提升为管理员，需要换一个账号名
            raise CommandError(exc.detail) from None
        self.stdout.write(f"已创建管理员 {login_name}" if created else "已有启用的管理员，没有改动")

    def _read_password(self) -> str:
        """只去掉结尾换行，密码中的空格保留。"""
        path = os.environ.get(PASSWORD_FILE_ENV)
        if path:
            try:
                return Path(path).read_text(encoding="utf-8").rstrip("\r\n")
            except (OSError, UnicodeDecodeError):
                raise CommandError(f"无法读取 {PASSWORD_FILE_ENV} 指向的文件") from None
        if sys.stdin.isatty():
            return getpass.getpass("管理员密码（不会显示）：")
        return sys.stdin.readline().rstrip("\r\n")

    def _create(self, login_name: str, display_name: str, digest: str) -> bool:
        """在锁内再确认一次，两个部署步骤同时执行时只创建一个。"""
        with atomic():
            serialize_admin_changes()
            if has_active_admin():
                return False
            account = insert_account(
                login_name=login_name,
                display_name=display_name,
                password_hash=digest,
                role="admin",
                registered_via="admin",
            )
            audit.record(
                "account.create",
                target_kind="user",
                target_id=account.id,
                actor_kind="system",
                detail={"name": display_name, "login_name": login_name, "role": "admin"},
            )
            return True
