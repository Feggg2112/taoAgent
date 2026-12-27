"""“至少保留一名启用的管理员”。

停用、降级和资产交接都可能减少启用的管理员，而它们锁的是不同的账号行，只靠行锁会出现
两边都以为对方还在的情况。所以这几种操作先取同一把事务级的锁，逐个执行，改完再数一遍。
"""

from django.db import connection

from tao.accounts.models import UserAccount
from tao.common.db import execute
from tao.common.errors import Problem


def serialize_admin_changes() -> None:
    """让可能减少管理员的事务排队。必须在锁任何账号行之前调用，否则会互相等待。"""
    if not connection.in_atomic_block:
        raise RuntimeError("管理员变更必须在事务里执行")
    execute("SELECT pg_advisory_xact_lock(hashtextextended('tao.accounts.admins', 0))")


def has_active_admin(*, except_id=None) -> bool:
    """是否还有启用的管理员，可以排除一个账号。"""
    found = UserAccount.objects.filter(role="admin", is_active=True)
    if except_id is not None:
        found = found.exclude(id=except_id)
    return found.exists()


def ensure_admin_remains() -> None:
    """改完之后核对，没有启用的管理员就抛 409，由调用方的事务整体回退。"""
    if not has_active_admin():
        raise Problem("STATE_CONFLICT", "平台至少要保留一名启用的管理员，请先让另一人成为管理员")
