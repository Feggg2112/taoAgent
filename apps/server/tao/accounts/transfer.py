"""资产交接中属于账号的两步：锁账号，停用原账号并按需转交管理员身份。

只供 ``handover`` 在它的事务里调用。语句见《09 资产交接 · 执行语句》第 1 步和其后的管理员身份一条。
"""

from dataclasses import dataclass
from uuid import UUID

from tao.accounts.admins import ensure_admin_remains, has_active_admin, serialize_admin_changes
from tao.accounts.models import UserAccount
from tao.common.db import execute, lock_many
from tao.common.errors import Problem


@dataclass(frozen=True, slots=True)
class LockedAccounts:
    """已经锁住的原账号和接收人，内容是加锁那一刻的状态。"""

    source: UserAccount
    target: UserAccount


def lock_accounts(from_id: UUID, to_id: UUID, *, actor_id: UUID) -> LockedAccounts:
    """按编号顺序锁住原账号、接收人和操作的管理员，直到事务结束。

    必须是事务里第一次接触账号的语句，要早于登记幂等记录：那张表引用账号，先写它等于先锁了操作人，
    两个管理员互相交接时会死锁。等锁多久由调用方设置 ``lock_timeout``。

    Raises:
        Problem: 原账号不存在返回 404；接收人不存在、已停用或就是原账号返回 409；
            操作人已停用或不再是管理员返回 403。
    """
    serialize_admin_changes()
    found = {a.id: a for a in lock_many(UserAccount, (from_id, to_id, actor_id))}
    actor, source, target = found.get(actor_id), found.get(from_id), found.get(to_id)
    if actor is None or not actor.is_active or actor.role != "admin":
        raise Problem("FORBIDDEN")
    if source is None:
        raise Problem("NOT_FOUND")
    if from_id == to_id:
        raise Problem("STATE_CONFLICT", "接收人不能是原账号本人，请另选一人")
    if target is None or not target.is_active:
        raise Problem("STATE_CONFLICT", "接收人不存在或已停用，请另选一人")
    return LockedAccounts(source, target)


def leaves_no_admin(from_id: UUID, *, with_admin: bool) -> bool:
    """预览用：交接后平台会不会没有启用的管理员。只读，确认时仍会在锁内重新核对。"""
    return not with_admin and not has_active_admin(except_id=from_id)


def stop_source(accounts: LockedAccounts, *, with_admin: bool) -> None:
    """停用原账号，使它的登录会话失效；勾选时把管理员身份转给接收人。

    两件事放在一起，是因为“至少保留一名启用的管理员”要在两者都改完之后才能判断。
    不写审计，成功或失败由 ``handover`` 统一记录。

    Raises:
        Problem: 原账号不是管理员却要转交身份返回 422；会使平台没有启用的管理员返回 409。
    """
    source, target = accounts.source, accounts.target
    if with_admin and source.role != "admin":
        message = "原账号不是管理员，没有可以转交的管理员身份"
        raise Problem(
            "VALIDATION_FAILED",
            message,
            details={"errors": [{"field": "with_admin", "message": message}]},
        )
    execute(
        "UPDATE user_account SET is_active = false, session_epoch = session_epoch + 1,"
        " updated_at = now() WHERE id = %s",
        [source.id],
    )
    if with_admin:
        execute(
            "UPDATE user_account SET role = CASE WHEN id = %(to)s THEN 'admin' ELSE 'member' END,"
            " updated_at = now() WHERE id IN (%(from)s, %(to)s)",
            {"from": source.id, "to": target.id},
        )
    ensure_admin_remains()
