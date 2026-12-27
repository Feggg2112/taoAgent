"""对话与任务的跨模块同事务钩子。

在进程启动时由 ``tao.bootstrap.register_all`` 调用 ``register()``，向 ``tao.common.events``
登记 ``BoardArchived``、``CatalogDecided`` 与 ``SourceDataChanged`` 三个处理器：
- 归档看板时取消该看板会话的活动任务并作废未处理追问和待办；
- 管理员确认/暂不确认/拒绝关系或业务标识时更新待办、按需终止问题并唤醒等待的任务；
- 启用新文件、发布结构或调整开放范围时唤醒因缺少数据/结构变化等待的任务。
"""

from __future__ import annotations

from uuid import UUID

from django.db.models import F, Q
from django.db.models.functions import Now

from tao.common import events
from tao.common.db import execute, lock_many
from tao.common.events import BoardArchived, CatalogDecided, SourceDataChanged
from tao.conversations.models import (
    AdminRequest,
    Clarification,
    Conversation,
    Message,
    QuestionItem,
)
from tao.tasks import service as tasks_service
from tao.tasks.models import Task

_ACTIVE_TASK_STATUSES = ("queued", "running", "waiting_user", "waiting_admin")
_CONTINUABLE_QUESTION_STATUSES = ("pending", "active", "waiting_user", "waiting_admin")


def _on_board_archived(event: object) -> None:
    """归档看板时在同一事务内取消该看板会话的所有活动任务并作废未处理追问与待办。"""
    assert isinstance(event, BoardArchived)
    conv = Conversation.objects.filter(board_id=event.board_id).first()
    if conv is None:
        return

    # 遵循 board → board_draft → conversation → task 的全局加锁顺序
    execute("SELECT 1 FROM board_draft WHERE board_id = %s FOR UPDATE", [event.board_id])
    execute("SELECT 1 FROM conversation WHERE id = %s FOR UPDATE", [conv.id])

    active_ids = list(
        Task.objects.filter(conversation_id=conv.id, status__in=_ACTIVE_TASK_STATUSES)
        .order_by("id")
        .values_list("id", flat=True)
    )
    for tid in active_ids:
        tasks_service.cancel(tid)

    # 执行中的任务此时仅打上取消标记，先把未回答追问与未处理待办一并作废
    Clarification.objects.filter(conversation_id=conv.id, status="open").update(status="cancelled")
    task_ids = list(Task.objects.filter(conversation_id=conv.id).values_list("id", flat=True))
    if task_ids:
        AdminRequest.objects.filter(task_id__in=task_ids, status__in=("open", "deferred")).update(
            status="withdrawn", handled_at=Now()
        )


def _append_system_notice(conv_id: UUID, task_id: UUID, text: str) -> None:
    """在已加锁的会话内追加一条服务端生成的系统说明消息（不依赖模型）。"""
    conv = Conversation.objects.get(id=conv_id)
    seq = conv.next_seq
    Conversation.objects.filter(id=conv_id).update(next_seq=F("next_seq") + 1, updated_at=Now())
    Message.objects.create(
        conversation_id=conv_id,
        seq=seq,
        role="system",
        client_message_id=None,
        task_id=task_id,
        status="complete",
        parts=[{"type": "text", "text": text}],
    )


def _on_catalog_decided(event: object) -> None:
    """关系或业务标识有结论时同步更新待办、按需终止问题并唤醒等待的任务。"""
    assert isinstance(event, CatalogDecided)
    qs = AdminRequest.objects.filter(source_id=event.source_id, status__in=("open", "deferred"))
    if event.object_kind == "relation":
        if len(event.table_ids) < 2:
            return
        t1, t2 = event.table_ids[0], event.table_ids[1]
        qs = qs.filter(kind="relation").filter(
            Q(from_table_id=t1, to_table_id=t2) | Q(from_table_id=t2, to_table_id=t1)
        )
    elif event.object_kind == "business_key":
        if not event.table_ids:
            return
        qs = qs.filter(kind="business_key", table_id=event.table_ids[0])
    else:
        return

    matched = list(qs.select_for_update().order_by("id"))
    if not matched:
        return

    status_map = {"confirmed": "resolved", "deferred": "deferred", "rejected": "rejected"}
    new_status = status_map.get(event.decision)
    if new_status is None:
        return

    req_ids = [r.id for r in matched]
    update_fields: dict[str, object] = {
        "status": new_status,
        "handled_id": event.decided_by,
        "handled_at": Now(),
    }
    if event.object_kind == "relation" and event.decision == "confirmed":
        update_fields["relation_id"] = event.object_id
    AdminRequest.objects.filter(id__in=req_ids).update(**update_fields)

    if event.decision == "deferred":
        # 暂不确认：任务与受阻问题继续保持等待，不占资源
        return

    reqs_by_task: dict[UUID, list[AdminRequest]] = {}
    for req in matched:
        reqs_by_task.setdefault(req.task_id, []).append(req)

    task_ids = sorted(reqs_by_task)
    # 遵循 conversation → task 加锁顺序
    conv_ids = sorted(
        {
            cid
            for cid in Task.objects.filter(id__in=task_ids).values_list(
                "conversation_id", flat=True
            )
            if cid is not None
        }
    )
    if conv_ids:
        lock_many(Conversation, conv_ids)
    tasks_by_id = {t.id: t for t in lock_many(Task, task_ids)}

    if event.decision == "confirmed":
        for tid in task_ids:
            task = tasks_by_id.get(tid)
            if task is None or task.status != "waiting_admin":
                continue
            still_waiting_admin = AdminRequest.objects.filter(
                task_id=tid, status__in=("open", "deferred")
            ).exists()
            still_waiting_user = Clarification.objects.filter(task_id=tid, status="open").exists()
            if not still_waiting_admin and not still_waiting_user:
                tasks_service.wake(tid)
        return

    # rejected：依赖该对象的问题标为 terminated，若仍有可继续问题则唤醒任务，否则由服务端结束本轮
    reason_code = (
        "RELATION_REJECTED" if event.object_kind == "relation" else "VERIFICATION_INSUFFICIENT"
    )
    notice_text = (
        "所需表关系已被管理员拒绝，相关问题已终止。"
        if event.object_kind == "relation"
        else "所需表的业务标识已被管理员拒绝，相关问题已终止。"
    )
    for tid in task_ids:
        task = tasks_by_id.get(tid)
        if task is None or task.conversation_id is None:
            continue
        affected_qids = sorted(
            {qid for req in reqs_by_task[tid] for qid in (req.question_ids or [])}
        )
        if affected_qids:
            QuestionItem.objects.filter(
                conversation_id=task.conversation_id, id__in=affected_qids
            ).exclude(status__in=("answered", "terminated")).update(
                status="terminated",
                status_reason=reason_code,
                updated_at=Now(),
            )
        _append_system_notice(task.conversation_id, tid, notice_text)

        still_waiting_admin = AdminRequest.objects.filter(
            task_id=tid, status__in=("open", "deferred")
        ).exists()
        still_waiting_user = Clarification.objects.filter(task_id=tid, status="open").exists()
        has_continuable = QuestionItem.objects.filter(
            conversation_id=task.conversation_id, status__in=_CONTINUABLE_QUESTION_STATUSES
        ).exists()

        if (
            has_continuable
            and not still_waiting_admin
            and task.status in ("waiting_admin", "waiting_user")
        ):
            tasks_service.wake(tid)
        elif (
            not has_continuable
            and not still_waiting_admin
            and not still_waiting_user
            and task.status == "waiting_admin"
        ):
            execute(
                "UPDATE task"
                " SET status = 'finished', stage = NULL, finished_at = now(),"
                "     lease_owner = NULL, lease_expires_at = NULL"
                " WHERE id = %s AND status = 'waiting_admin'",
                [tid],
            )


def _on_source_data_changed(event: object) -> None:
    """来源发布新结构、启用新文件或调整开放范围时，唤醒等待数据的相关任务。"""
    assert isinstance(event, SourceDataChanged)
    to_wake: set[UUID] = set()

    # 1. 结构发布后，把该来源上的 structure 类待办置为已解决，并唤醒已无阻塞项的 waiting_admin 任务
    if event.reason in ("structure_published", "file_activated"):
        struct_reqs = list(
            AdminRequest.objects.filter(
                source_id=event.source_id,
                kind="structure",
                status__in=("open", "deferred"),
            )
            .select_for_update()
            .order_by("id")
        )
        if struct_reqs:
            AdminRequest.objects.filter(id__in=[r.id for r in struct_reqs]).update(
                status="resolved", handled_at=Now()
            )
            for tid in sorted({r.task_id for r in struct_reqs}):
                has_other = AdminRequest.objects.filter(
                    task_id=tid, status__in=("open", "deferred")
                ).exists()
                if not has_other:
                    to_wake.add(tid)

    # 2. 唤醒因缺数据或开放范围停在 waiting_user 的对话任务（排除已关闭会话与已归档看板）
    waiting_user_tasks = list(
        Task.objects.filter(
            status="waiting_user",
            conversation__source_id=event.source_id,
            conversation__closed_at__isnull=True,
        )
        .filter(
            Q(conversation__board_id__isnull=True)
            | Q(conversation__board__archived_at__isnull=True)
        )
        .order_by("id")
    )
    for task in waiting_user_tasks:
        has_missing_clar = Clarification.objects.filter(
            task_id=task.id, status="open", kind="missing_input"
        ).exists()
        has_data_question = (
            task.conversation_id is not None
            and QuestionItem.objects.filter(
                conversation_id=task.conversation_id,
                status="waiting_user",
                status_reason__in=("CALIBER_INPUT_MISSING", "STRUCTURE_CHANGED", "AI_SCOPE_EMPTY"),
            ).exists()
        )
        has_choice_or_binding = Clarification.objects.filter(
            task_id=task.id, status="open", kind__in=("choice", "binding")
        ).exists()
        if has_missing_clar or has_data_question or not has_choice_or_binding:
            to_wake.add(task.id)

    for tid in sorted(to_wake):
        tasks_service.wake(tid)


def register() -> None:
    """向 ``tao.common.events`` 登记会话模块的全部同事务事件处理函数。"""
    events.register(BoardArchived, "conversations", _on_board_archived)
    events.register(CatalogDecided, "conversations", _on_catalog_decided)
    events.register(SourceDataChanged, "conversations", _on_source_data_changed)
