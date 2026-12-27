"""平台库的小工具：原生查询、行锁、通知。

加锁顺序固定为 user_account → data_source → board → board_draft → share_link →
conversation → task，同一张表的多行按编号顺序加锁。任何事务都不包含源库查询或模型调用。
"""

from collections.abc import Iterable, Sequence
from typing import Any
from uuid import UUID

from django.db import connection, models, transaction

from tao.common.errors import Problem

#: 数据库通知的频道。payload 只放编号
CHANNEL_TASK = "tao_task"
CHANNEL_EVENT = "tao_event"
CHANNEL_CANCEL = "tao_cancel"
CHANNEL_AI_SCOPE = "tao_ai_scope"


def rows(sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> list[dict[str, Any]]:
    """执行一条查询，按列名返回。"""
    with connection.cursor() as cur:
        cur.execute(sql, params)
        names = [c.name for c in cur.description]
        return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def execute(sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> int:
    """执行一条写语句，返回影响行数。"""
    with connection.cursor() as cur:
        cur.execute(sql, params)
        return cur.rowcount


def lock[M: models.Model](
    model: type[M], pk: Any, *, share: bool = False, missing: str = "NOT_FOUND"
) -> M:
    """锁住一行并返回。``share`` 为真时加共享锁，只防止别人改，不排斥同样的共享锁。"""
    if not connection.in_atomic_block:
        raise RuntimeError("行锁必须在事务里使用")
    name = model._meta.pk.column
    query = f'SELECT * FROM "{model._meta.db_table}" WHERE "{name}" = %s FOR '
    found = list(model.objects.raw(query + ("SHARE" if share else "UPDATE"), [pk]))
    if not found:
        raise Problem(missing)
    return found[0]


def lock_many[M: models.Model](
    model: type[M], pks: Iterable[UUID], *, share: bool = False
) -> list[M]:
    """按编号顺序锁住多行，避免两个事务互相等待。"""
    wanted = sorted(set(pks))
    if not wanted:
        return []
    name = model._meta.pk.column
    query = (
        f'SELECT * FROM "{model._meta.db_table}" WHERE "{name}" = ANY(%s) ORDER BY "{name}" FOR '
    )
    return list(model.objects.raw(query + ("SHARE" if share else "UPDATE"), [wanted]))


def notify(channel: str, payload: str) -> None:
    """发出通知。通知随事务提交才送达，回滚时自动取消。"""
    with connection.cursor() as cur:
        cur.execute("SELECT pg_notify(%s, %s)", [channel, payload])


atomic = transaction.atomic
