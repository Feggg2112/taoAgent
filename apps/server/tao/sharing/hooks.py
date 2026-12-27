"""分享模块的启动登记：访客访问检查，以及失权和归档时的同事务失效处理。

跨模块事件通过 ``tao.common.events`` 在触发方的同一事务里同步执行，避免下层模块反向导入
``tao.sharing``，同时保证收回授权或归档看板时不会留下可复活的有效分享。
"""

import logging
from uuid import UUID

from django.db import connection

from tao.boards.models import Board
from tao.common import access, events
from tao.common.access import AccessContext, Granted
from tao.common.db import atomic, execute, lock, rows
from tao.common.errors import Problem
from tao.common.events import BoardArchived, SourceAccessRevoked
from tao.sources.models import DataSource

log = logging.getLogger("tao.sharing")

# 一条语句同时读出链接、当前所有者与授权状态，避免跨过资产交接时误判失权
_CHECK_ACCESS_SQL = """
SELECT st.owner_id, st.board_id, st.version_id, st.state,
       s.scope_revision, s.allow_detail, v.source_id
FROM share_state st
JOIN share_link s ON s.id = st.share_id
JOIN board_version v ON v.id = st.version_id
WHERE st.share_id = %s
"""

# 与《08 只读分享 · 收回授权时使分享永久失效》原文一致，按看板当前所有者查找
_REVOKE_ON_ACCESS_LOST_SQL = """
WITH target AS (
  SELECT s.id
  FROM share_link s
  JOIN board b ON b.id = s.board_id
  JOIN board_version v ON v.id = s.version_id
  WHERE v.source_id = %s AND b.owner_id = ANY(%s) AND s.revoked_at IS NULL
  ORDER BY s.id
  FOR UPDATE OF s
)
UPDATE share_link s
SET revoked_at = now(), revoke_reason = 'access_lost',
    scope_revision = s.scope_revision + 1, updated_at = now()
FROM target t
WHERE s.id = t.id
RETURNING s.id
"""

_REVOKE_ON_BOARD_ARCHIVED_SQL = """
WITH target AS (
  SELECT s.id
  FROM share_link s
  WHERE s.board_id = %s AND s.revoked_at IS NULL
  ORDER BY s.id
  FOR UPDATE OF s
)
UPDATE share_link s
SET revoked_at = now(), revoke_reason = 'archived',
    scope_revision = s.scope_revision + 1, updated_at = now()
FROM target t
WHERE s.id = t.id
RETURNING s.id
"""


def reconcile_no_access(share_id: UUID, *, source_id: UUID, board_id: UUID) -> None:
    """遇到 ``no_access`` 时对来源和看板加共享锁复核，确认无误后写成永久失效。

    仅在无外层事务时提交，避免干扰或回滚调用方的业务事务；若并发已被其他动作写为失效，
    ``WHERE revoked_at IS NULL`` 会安全跳过。
    """
    if connection.in_atomic_block:
        return
    try:
        with atomic():
            # 严格遵循全局加锁顺序：data_source → board → share_link
            lock(DataSource, source_id, share=True)
            lock(Board, board_id, share=True)
            found = rows("SELECT state FROM share_state WHERE share_id = %s", [share_id])
            if not found or found[0]["state"] != "no_access":
                return
            execute(
                """
                UPDATE share_link
                SET revoked_at = now(), revoke_reason = 'access_lost',
                    scope_revision = scope_revision + 1, updated_at = now()
                WHERE id = %s AND revoked_at IS NULL
                """,
                [share_id],
            )
            log.info("share_no_access_reconciled", extra={"share_id": str(share_id)})
    except Exception:
        # 复核落库只做防漏补写，任何并发异常都不应掩盖向访客返回的 SHARE_ENDED
        log.warning("share_no_access_reconcile_skipped", extra={"share_id": str(share_id)})


def check_share_access(ctx: AccessContext) -> Granted:
    """访客取数与读页前的实时状态检查，登记为 ``common.access`` 的 ``share`` 检查。

    检查顺序保证永久失效（``ended`` / ``no_access``）优先于修订号变化，因此链接被取消、
    归档、到期或失权后，已打开页面的旧会话会直接收到 410 ``SHARE_ENDED``；仅更新绑定时
    因链接仍有效而收到 401 ``UNAUTHENTICATED``。
    """
    if ctx.share is None:
        raise Problem("UNAUTHENTICATED", "请重新打开分享链接")
    found = rows(_CHECK_ACCESS_SQL, [ctx.share.share_id])
    if not found:
        raise Problem("SHARE_ENDED", "链接已失效，请联系分享人重新分享")
    row = found[0]
    state = row["state"]

    if state == "no_access":
        reconcile_no_access(
            ctx.share.share_id, source_id=row["source_id"], board_id=row["board_id"]
        )
        raise Problem("SHARE_ENDED", "链接已失效，请联系分享人重新分享")
    if state == "ended":
        raise Problem("SHARE_ENDED", "链接已失效，请联系分享人重新分享")
    if row["scope_revision"] != ctx.share.scope_revision:
        raise Problem("UNAUTHENTICATED", "分享内容已更新，请重新打开链接")
    if ctx.board_id is not None and ctx.board_id != row["board_id"]:
        raise Problem("NOT_FOUND")
    if ctx.version_id is not None and ctx.version_id != row["version_id"]:
        raise Problem("UNAUTHENTICATED", "分享内容已更新，请重新打开链接")
    if state == "paused":
        raise Problem("SHARE_PAUSED", "数据源正在维护，请稍后再试")
    if state == "detached":
        raise Problem("SHARE_DETACHED", "暂时没有数据")

    return Granted(owner_id=row["owner_id"], allow_detail=bool(row["allow_detail"]))


def on_source_access_revoked(event: SourceAccessRevoked) -> None:
    """收回来源授权时，在同一事务内使被收回账号名下看板的相关有效分享永久失效。"""
    if not event.user_ids:
        return
    ended = rows(_REVOKE_ON_ACCESS_LOST_SQL, [event.source_id, list(event.user_ids)])
    if ended:
        log.info(
            "shares_ended_on_access_revoked",
            extra={"source_id": str(event.source_id), "count": len(ended)},
        )


def on_board_archived(event: BoardArchived) -> None:
    """归档看板时，在同一事务内使该看板未失效的分享永久失效。"""
    ended = rows(_REVOKE_ON_BOARD_ARCHIVED_SQL, [event.board_id])
    if ended:
        log.info(
            "shares_ended_on_board_archived",
            extra={"board_id": str(event.board_id), "count": len(ended)},
        )


def register() -> None:
    """进程启动时登记访客访问检查与同事务事件处理。"""
    access.register("share", check_share_access)
    events.register(SourceAccessRevoked, "sharing", on_source_access_revoked)
    events.register(BoardArchived, "sharing", on_board_archived)
