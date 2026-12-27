"""用户管理：列表、添加、改角色、停用启用和重置密码。只供管理接口使用。

停用只阻止本人登录，这里不碰看板、文件、授权和分享，只读出数量供管理员判断是否交接。
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from django.db.models import F
from django.db.models.functions import Now

from tao.accounts import rules
from tao.accounts.admins import ensure_admin_remains, serialize_admin_changes
from tao.accounts.models import UserAccount
from tao.accounts.service import CurrentUser, insert_account
from tao.audit import service as audit
from tao.common import limits
from tao.common.db import atomic, rows
from tao.common.errors import Problem
from tao.common.pagination import decode_cursor, encode_cursor
from tao.common.passwords import hash_password

Role = Literal["admin", "member"]
Status = Literal["active", "disabled"]


@dataclass(frozen=True, slots=True)
class UserSummary:
    """一个账号和名下资产的数量。只有数量，不含看板和文件的内容。"""

    id: UUID
    login_name: str
    display_name: str
    role: Role
    registered_via: Literal["self", "admin"]
    is_active: bool
    created_at: datetime
    #: 全部看板，含已归档的，与资产交接转交的范围一致
    boards: int
    archived_boards: int
    personal_files: int
    source_grants: int
    #: 没有永久失效的链接，来源维护中和已解除数据绑定的也算
    active_shares: int
    #: 名下还有没有可以转交的内容，会话和已归档的看板也算
    handover_available: bool


# 先取出一页账号再统计，数量只算这一页，不随用户总数变慢。
# 分享是否有效用同一个视图判断，与访客访问时的结论一致。
_LIST_SQL = """
WITH page AS (
  SELECT id, login_name, display_name, role, registered_via, is_active, created_at
  FROM user_account
  WHERE (%(id)s::uuid IS NULL OR id = %(id)s)
    AND (%(before)s::uuid IS NULL OR id < %(before)s)
    AND (%(active)s::boolean IS NULL OR is_active = %(active)s)
    AND (%(q)s::text IS NULL OR position(%(q)s in lower(display_name)) > 0
         OR position(%(q)s in login_name) > 0)
  ORDER BY id DESC LIMIT %(limit)s
)
SELECT p.*, b.boards, b.archived_boards,
  (SELECT count(*) FROM data_source d
   WHERE d.scope = 'personal' AND d.owner_id = p.id AND d.deleted_at IS NULL) AS personal_files,
  (SELECT count(*) FROM source_grant g JOIN data_source d ON d.id = g.source_id
   WHERE g.user_id = p.id AND g.revoked_at IS NULL AND d.deleted_at IS NULL) AS source_grants,
  (SELECT count(*) FROM share_state s
   WHERE s.owner_id = p.id AND s.state IN ('ok', 'paused', 'detached')) AS active_shares,
  b.boards > 0
    OR EXISTS (SELECT 1 FROM conversation c WHERE c.owner_id = p.id)
    OR EXISTS (SELECT 1 FROM data_source d WHERE d.owner_id = p.id)
    OR EXISTS (SELECT 1 FROM source_grant g WHERE g.user_id = p.id AND g.revoked_at IS NULL)
    AS handover_available
FROM page p
CROSS JOIN LATERAL (
  SELECT count(*) AS boards, count(*) FILTER (WHERE archived_at IS NOT NULL) AS archived_boards
  FROM board WHERE owner_id = p.id
) b
ORDER BY p.id DESC
"""


def _query(
    *,
    account_id: UUID | None = None,
    before: UUID | None = None,
    active: bool | None = None,
    q: str | None = None,
    limit: int = 1,
) -> list[UserSummary]:
    params = {"id": account_id, "before": before, "active": active, "q": q, "limit": limit}
    return [UserSummary(**r) for r in rows(_LIST_SQL, params)]


def get_user(user_id: UUID) -> UserSummary:
    """读取一个账号，不存在返回 404。"""
    found = _query(account_id=user_id)
    if not found:
        raise Problem("NOT_FOUND")
    return found[0]


def list_users(
    viewer: CurrentUser,
    *,
    q: str | None = None,
    status: Status | None = None,
    cursor: str | None = None,
    limit: int = limits.PAGE_DEFAULT,
) -> tuple[list[UserSummary], str | None]:
    """按创建先后倒序列出账号，返回这一页和续读游标。

    Args:
        q: 按姓名或账号名的一部分搜索，不区分大小写，通配符按普通字符处理。
        status: ``active`` 启用中，``disabled`` 已停用，不传则全部。
    """
    # 数据库的文本不能含空字符，带空字符的检索词也不可能匹配到任何账号
    needle = (q or "").replace("\0", "").strip().lower() or None
    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "users", "user": viewer.id, "q": needle, "status": status}
    before = UUID(decode_cursor(cursor, bind=bind)) if cursor else None
    active = None if status is None else status == "active"
    found = _query(before=before, active=active, q=needle, limit=limit + 1)
    items = found[:limit]
    more = len(found) > limit
    return items, encode_cursor(str(items[-1].id), bind=bind) if more else None


def _lock_actor(actor: CurrentUser, target_id: UUID | None = None) -> dict[UUID, UserAccount]:
    """锁住操作人和目标账号，并在锁内重新确认操作人仍是启用的管理员。

    两行用一条语句按编号顺序加锁，两个管理员互相修改时不会死锁。锁的强度不影响别处引用这个账号，
    但与 ``assert_active`` 的共享锁互斥。
    """
    wanted = sorted({actor.id, target_id or actor.id})
    found = UserAccount.objects.raw(
        "SELECT * FROM user_account WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE", [wanted]
    )
    locked = {a.id: a for a in found}
    me = locked.get(actor.id)
    if me is None or not me.is_active or me.session_epoch != actor.session_epoch:
        raise Problem("UNAUTHENTICATED")
    if me.role != "admin":
        raise Problem("FORBIDDEN")
    return locked


def create_user(
    actor: CurrentUser, *, login_name: str, password: str, display_name: str, role: Role
) -> UserSummary:
    """管理员添加账号，对方可以直接用初始密码登录。没有任何平台数据源授权。"""
    login_name = rules.check_login_name(login_name)
    display_name = rules.check_display_name(display_name)
    rules.check_password(password)
    digest = hash_password(password)
    with atomic():
        _lock_actor(actor)
        account = insert_account(
            login_name=login_name,
            display_name=display_name,
            password_hash=digest,
            role=role,
            registered_via="admin",
        )
        audit.record(
            "account.create",
            target_kind="user",
            target_id=account.id,
            actor_id=actor.id,
            detail={"name": display_name, "login_name": login_name, "role": role},
        )
        return get_user(account.id)


def update_user(
    actor: CurrentUser,
    user_id: UUID,
    *,
    role: Role | None = None,
    is_active: bool | None = None,
    password: str | None = None,
) -> UserSummary:
    """改角色、停用或启用、重置密码。没有传的不变，几项一起提交时全部生效或全部不生效。

    返回的数量可直接用于停用后的提示。停用和重置密码都会使对方已有的登录会话立即失效，
    管理员重置自己的密码也一样，需要重新登录。重复停用或启用返回同样的结果，不重复记审计。

    Raises:
        Problem: 账号不存在返回 404，会使平台没有启用的管理员返回 409。
    """
    digest = None
    if password is not None:
        rules.check_password(password)
        # 摘要计算较慢，放在事务之外，不占着账号行
        digest = hash_password(password)
    with atomic():
        if role == "member" or is_active is False:
            serialize_admin_changes()
        target = _lock_actor(actor, user_id).get(user_id)
        if target is None:
            raise Problem("NOT_FOUND")

        changes: dict[str, Any] = {}
        events: list[tuple[str, dict[str, Any]]] = []
        if role is not None and role != target.role:
            changes["role"] = role
            events.append(("account.change_role", {"from": target.role, "to": role}))
        if digest is not None:
            changes["password_hash"] = digest
            events.append(("account.reset_password", {}))
        if is_active is not None and is_active != target.is_active:
            changes["is_active"] = is_active
            events.append(("account.enable" if is_active else "account.disable", {}))
        if changes:
            if digest is not None or changes.get("is_active") is False:
                changes["session_epoch"] = F("session_epoch") + 1
            UserAccount.objects.filter(id=user_id).update(updated_at=Now(), **changes)
        if target.role == "admin" and target.is_active:
            ensure_admin_remains()

        summary = get_user(user_id)
        for action, detail in events:
            if action == "account.disable":
                detail = {
                    "boards": summary.boards,
                    "personal_files": summary.personal_files,
                    "active_shares": summary.active_shares,
                }
            audit.record(
                action,
                target_kind="user",
                target_id=user_id,
                actor_id=actor.id,
                detail={"name": target.display_name, **detail},
            )
        return summary
