"""任务的入队、取消、重试与进度事件。领取和续租见 ``lease``，处理函数的登记见 ``registry``。

任务既是业务事实，也是队列：与业务数据同一个事务写入，不会出现“看板建好了但任务丢了”。
"""

from typing import Any
from uuid import UUID

from django.db import IntegrityError

from tao.common.db import CHANNEL_CANCEL, CHANNEL_TASK, atomic, execute, lock, notify, rows
from tao.common.errors import Problem
from tao.tasks.lease import (
    TaskStopped,
    append_event_locked,
    current_lease,
    finalize_cancelled_side_effects,
)
from tao.tasks.models import Task
from tao.tasks.registry import Kind

#: 任务优先级：对话任务高于模型检测，模型检测高于文件解析与结构读取
_PRIORITY_BY_KIND: dict[str, int] = {
    "business_turn": 10,
    "admin_turn": 10,
    "model_probe": 5,
    "introspect": 0,
    "file_parse": 0,
}

_CONVERSATION_KINDS = frozenset({"business_turn", "admin_turn"})
_ACTIVE_STATUSES = ("queued", "running", "waiting_user", "waiting_admin")


def _is_active_task_conflict(exc: IntegrityError) -> bool:
    diag = getattr(exc.__cause__, "diag", None)
    return diag is not None and diag.constraint_name == "task_ix28"


def enqueue(
    kind: Kind,
    *,
    created_by: UUID,
    conversation_id: UUID | None = None,
    source_id: UUID | None = None,
    input: dict[str, Any] | None = None,
) -> Task:
    """在当前事务里新增任务，提交后通知 Worker。对话任务的优先级高于解析。

    ``introspect`` 的 ``input.action`` 为 ``structure`` 或 ``identify``；
    ``model_probe`` 为 ``fetch_models`` 或 ``check``；``file_parse`` 带 ``file_version_id``。
    """
    if kind not in _PRIORITY_BY_KIND:
        raise Problem("VALIDATION_FAILED", f"不支持的任务类型：{kind}")
    is_conv = kind in _CONVERSATION_KINDS
    if is_conv and conversation_id is None:
        raise Problem("VALIDATION_FAILED", "对话任务必须关联会话")
    if not is_conv and conversation_id is not None:
        raise Problem("VALIDATION_FAILED", "非对话任务不能关联会话")

    priority = _PRIORITY_BY_KIND[kind]
    with atomic():
        try:
            with atomic():
                task = Task.objects.create(
                    kind=kind,
                    created_id=created_by,
                    conversation_id=conversation_id,
                    source_id=source_id,
                    input=dict(input or {}),
                    priority=priority,
                    status="queued",
                )
        except IntegrityError as exc:
            if _is_active_task_conflict(exc):
                raise Problem("STATE_CONFLICT", "当前会话已有正在进行的任务") from None
            raise
        # pg_notify 在最外层事务提交后才送达，回滚时自动取消
        notify(CHANNEL_TASK, str(task.id))
        return Task.objects.get(id=task.id)


def wake(task_id: UUID) -> bool:
    """把等待中的任务转为排队。已经结束或正在执行的不变，返回是否有变化。"""
    with atomic():
        updated = execute(
            "UPDATE task"
            " SET status = 'queued', attempt = 0, run_after = now(),"
            "     lease_owner = NULL, lease_expires_at = NULL"
            " WHERE id = %s AND status IN ('waiting_user', 'waiting_admin')",
            [task_id],
        )
        if updated > 0:
            notify(CHANNEL_TASK, str(task_id))
            return True
        return False


def cancel(task_id: UUID) -> Task:
    """取消。排队和等待中的直接结束，执行中的先记下时间并通知 Worker。

    Raises:
        Problem: 任务已结束 ``TASK_ALREADY_FINISHED``，``details.status`` 为终态。
    """
    meta = rows(
        "SELECT t.conversation_id, c.board_id"
        " FROM task t"
        " LEFT JOIN conversation c ON c.id = t.conversation_id"
        " WHERE t.id = %s",
        [task_id],
    )
    if not meta:
        raise Problem("NOT_FOUND")
    conversation_id = meta[0]["conversation_id"]
    board_id = meta[0]["board_id"]

    with atomic():
        # 严格按 board_draft → conversation → task 顺序加锁，防止与草稿/归档事务死锁
        if board_id is not None:
            execute("SELECT 1 FROM board_draft WHERE board_id = %s FOR UPDATE", [board_id])
        if conversation_id is not None:
            execute("SELECT 1 FROM conversation WHERE id = %s FOR UPDATE", [conversation_id])
        task = lock(Task, task_id)

        if task.status == "cancelled":
            return task
        if task.status in ("finished", "failed"):
            raise Problem("TASK_ALREADY_FINISHED", details={"status": task.status})

        if task.status == "running":
            if task.cancel_requested_at is None:
                execute(
                    "UPDATE task SET cancel_requested_at = now() WHERE id = %s AND status = 'running'",
                    [task_id],
                )
            notify(CHANNEL_CANCEL, str(task_id))
            return Task.objects.get(id=task_id)

        # queued / waiting_user / waiting_admin 直接落终态并同步作废待办与追问
        execute(
            "UPDATE task"
            " SET status = 'cancelled', stage = NULL,"
            "     cancel_requested_at = coalesce(cancel_requested_at, now()),"
            "     finished_at = now(), lease_owner = NULL, lease_expires_at = NULL"
            " WHERE id = %s",
            [task_id],
        )
        finalize_cancelled_side_effects(task_id, conversation_id, board_id)
        return Task.objects.get(id=task_id)


def retry(task_id: UUID) -> Task:
    """从断点重试失败的任务，失败次数清零。会话已有其他活动任务时返回 ``STATE_CONFLICT``。"""
    meta = rows("SELECT conversation_id FROM task WHERE id = %s", [task_id])
    if not meta:
        raise Problem("NOT_FOUND")
    conversation_id = meta[0]["conversation_id"]

    with atomic():
        if conversation_id is not None:
            execute("SELECT 1 FROM conversation WHERE id = %s FOR UPDATE", [conversation_id])
        task = lock(Task, task_id)
        if task.status != "failed":
            raise Problem("STATE_CONFLICT", "只有失败的任务才能重试")
        if (
            task.conversation_id is not None
            and Task.objects.filter(
                conversation_id=task.conversation_id, status__in=_ACTIVE_STATUSES
            )
            .exclude(id=task.id)
            .exists()
        ):
            raise Problem("STATE_CONFLICT", "当前会话已有正在进行的任务")
        try:
            with atomic():
                execute(
                    "UPDATE task"
                    " SET status = 'queued', stage = NULL, error_code = NULL,"
                    "     attempt = 0, run_after = now(),"
                    "     lease_owner = NULL, lease_expires_at = NULL,"
                    "     cancel_requested_at = NULL, finished_at = NULL"
                    " WHERE id = %s AND status = 'failed'",
                    [task_id],
                )
        except IntegrityError as exc:
            if _is_active_task_conflict(exc):
                raise Problem("STATE_CONFLICT", "当前会话已有正在进行的任务") from None
            raise
        notify(CHANNEL_TASK, str(task_id))
        return Task.objects.get(id=task_id)


def append_event(task_id: UUID, message_id: UUID, chunk: dict[str, Any]) -> int:
    """追加一个可重放的流片段并通知 Web，返回序号。片段必须是已过滤的内容。

    必须在带租约校验的事务里调用，被接管的旧进程因此写不进来。
    """
    lease = current_lease()
    with atomic():
        if lease is not None and lease.task_id == task_id:
            lease.assert_lease_in_tx()
        return append_event_locked(task_id, message_id, chunk)


__all__ = [
    "TaskStopped",
    "append_event",
    "cancel",
    "enqueue",
    "retry",
    "wake",
]
