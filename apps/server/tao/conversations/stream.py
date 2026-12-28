"""对话 SSE 事件流：按消息序号从头重放并实时监听新事件。

要点：
- 响应头固定带 ``x-vercel-ai-ui-message-stream: v1``、``Cache-Control: no-cache`` 与
  ``X-Accel-Buffering: no``；
- 当前没有进行中的回复时返回 204；
- 单用户最多保持 ``SSE_PER_USER``（5）条并发 SSE 连接，超出返回 429；
- 进程内所有 SSE 流共用 ``tao.tasks.notify.hub`` 的单条 ``LISTEN`` 连接；
- 每 15 秒发送 ``: ping`` 心跳，单条流最长 10 分钟正常关闭；
- 推送期间反复调用 ``accounts.service.current_user(request)``，账号停用或改密后立即断开。
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

from asgiref.sync import sync_to_async
from django.db import close_old_connections, connection
from django.http import HttpRequest, HttpResponse, StreamingHttpResponse
from django.utils import timezone

from tao.accounts import service as accounts_service
from tao.accounts.service import CurrentUser
from tao.common import limits
from tao.common.db import CHANNEL_CANCEL, CHANNEL_EVENT
from tao.common.errors import Problem
from tao.common.ids import encode_id
from tao.conversations import service as conv_service
from tao.conversations.models import Conversation, Message
from tao.tasks import notify as task_notify
from tao.tasks.models import Task, TaskEvent

#: 进度事件仅保留 7 天，超时且无进行中任务时返回 204
_EVENT_RETENTION_DAYS = 7
_TERMINAL_CHUNK_TYPES = frozenset({"finish", "error", "abort"})
_RUNNING_TASK_STATUSES = ("queued", "running")

_slots_lock = threading.Lock()
_active_streams: dict[UUID, int] = {}


def active_stream_count(user_id: UUID) -> int:
    """返回指定用户在本进程内当前打开的 SSE 连接数。"""
    with _slots_lock:
        return _active_streams.get(user_id, 0)


def _acquire_slot(user_id: UUID) -> None:
    with _slots_lock:
        current = _active_streams.get(user_id, 0)
        if current >= limits.SSE_PER_USER:
            raise Problem(
                "RATE_LIMITED",
                "同时打开的对话连接过多，请关闭部分页面后重试",
                retry_after=5,
            )
        _active_streams[user_id] = current + 1


def _release_slot(user_id: UUID) -> None:
    with _slots_lock:
        current = _active_streams.get(user_id, 0)
        if current <= 1:
            _active_streams.pop(user_id, None)
        else:
            _active_streams[user_id] = current - 1


def reset_slots() -> None:
    """清空进程内 SSE 计数（仅供测试隔离使用）。"""
    with _slots_lock:
        _active_streams.clear()


def _run_db[T](fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """在独立工作线程执行一次短 DB 查询并及时归还/关闭连接，避免占用连接池或阻塞测试库清理。"""
    close_old_connections()
    try:
        return fn(*args, **kwargs)
    finally:
        if not connection.in_atomic_block:
            connection.close()


async def _db[T](fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    return await sync_to_async(_run_db, thread_sensitive=False)(fn, *args, **kwargs)


def _format_event(message_id: UUID, seq: int, chunk: dict[str, Any]) -> str:
    msg_ref = encode_id("message", message_id)
    payload = json.dumps(chunk, ensure_ascii=False, separators=(",", ":"))
    return f"id: {msg_ref}:{seq}\ndata: {payload}\n\n"


def _inspect_stream_entry(
    user: CurrentUser, conversation_id: UUID
) -> tuple[UUID | None, UUID | None, str] | None:
    """核对会话权限并定位当前进行中的回复。

    Returns:
        无进行中回复返回 ``None``（接口返回 204）；
        否则返回 ``(streaming_message_id, active_task_id, conversation_kind)``。
    """
    conv = conv_service.get_owned_conversation(user, conversation_id)
    cutoff = timezone.now() - timedelta(days=_EVENT_RETENTION_DAYS)

    streaming_msg = (
        Message.objects.filter(conversation_id=conv.id, role="assistant", status="streaming")
        .order_by("-seq")
        .first()
    )
    active_task = (
        Task.objects.filter(conversation_id=conv.id, status__in=_RUNNING_TASK_STATUSES)
        .order_by("-created_at", "-id")
        .first()
    )

    if streaming_msg is not None:
        # 超过 7 天且事件已清理、且无运行中任务时按 204 返回，由历史消息兜底
        if active_task is None and streaming_msg.created_at < cutoff:
            if not TaskEvent.objects.filter(message_id=streaming_msg.id).exists():
                return None
        return (
            streaming_msg.id,
            (streaming_msg.task_id or (active_task.id if active_task else None)),
            conv.kind,
        )

    if active_task is not None:
        return None, active_task.id, conv.kind

    return None


def _check_session_and_access(
    request: HttpRequest,
    *,
    expected_user_id: UUID,
    conversation_id: UUID,
    conv_kind: str,
) -> bool:
    """每次推送前复验登录会话与归属：账号停用、改密、失权或交接后立即返回 ``False``。"""
    user = accounts_service.current_user(request)
    if user is None or user.id != expected_user_id:
        return False
    if conv_kind == "admin" and not user.is_admin:
        return False
    return Conversation.objects.filter(id=conversation_id, owner_id=user.id).exists()


def _poll_events(
    conversation_id: UUID,
    *,
    message_id: UUID | None,
    task_id: UUID | None,
    last_seq: int,
) -> dict[str, Any]:
    """从平台库读取当前助手消息尚未发送的事件及任务最新状态。"""
    target_msg: Message | None = None
    if message_id is not None:
        target_msg = Message.objects.filter(id=message_id).first()
    else:
        if task_id is not None:
            target_msg = (
                Message.objects.filter(
                    conversation_id=conversation_id, role="assistant", task_id=task_id
                )
                .order_by("-seq")
                .first()
            )
        if target_msg is None:
            target_msg = (
                Message.objects.filter(
                    conversation_id=conversation_id, role="assistant", status="streaming"
                )
                .order_by("-seq")
                .first()
            )

    events_out: list[tuple[int, dict[str, Any]]] = []
    msg_status: str | None = None
    resolved_msg_id: UUID | None = None
    if target_msg is not None:
        resolved_msg_id = target_msg.id
        msg_status = target_msg.status
        events_out = list(
            TaskEvent.objects.filter(message_id=target_msg.id, seq__gt=last_seq)
            .order_by("seq")
            .values_list("seq", "chunk")
        )

    task_status: str | None = None
    resolved_task_id = target_msg.task_id if target_msg and target_msg.task_id else task_id
    if resolved_task_id is not None:
        task_status = (
            Task.objects.filter(id=resolved_task_id).values_list("status", flat=True).first()
        )

    return {
        "message_id": resolved_msg_id,
        "message_status": msg_status,
        "task_id": resolved_task_id,
        "task_status": task_status,
        "events": events_out,
    }


class _TrackedStreamingResponse(StreamingHttpResponse):
    """在流结束或被客户端提前关闭时兜底释放用户的 SSE 并发名额。"""

    def __init__(
        self, streaming_content: AsyncIterator[str], *, on_close: Callable[[], None], **kwargs: Any
    ) -> None:
        super().__init__(streaming_content, **kwargs)
        self._on_close = on_close

    def close(self) -> None:
        try:
            super().close()
        finally:
            self._on_close()


async def open_stream(
    request: HttpRequest,
    user: CurrentUser,
    conversation_id: UUID,
    *,
    ping_s: float | None = None,
    max_s: float | None = None,
    auth_check_s: float = 1.0,
) -> HttpResponse:
    """打开对话的 SSE 事件流；没有进行中的回复返回 204，超过并发上限返回 429。"""
    ping_interval = float(limits.SSE_PING_S if ping_s is None else ping_s)
    max_duration = float(limits.SSE_MAX_S if max_s is None else max_s)
    entry = await _db(_inspect_stream_entry, user, conversation_id)
    if entry is None:
        return HttpResponse(status=204)

    initial_msg_id, initial_task_id, conv_kind = entry
    _acquire_slot(user.id)

    release_lock = threading.Lock()
    released = False

    def release_once() -> None:
        nonlocal released
        with release_lock:
            if released:
                return
            released = True
        _release_slot(user.id)

    async def event_stream() -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        sub_id, queue = await sync_to_async(task_notify.hub.subscribe, thread_sensitive=False)(
            channels=(CHANNEL_EVENT, CHANNEL_CANCEL), loop=loop
        )

        started = time.monotonic()
        last_ping = started
        last_seq = 0
        message_id = initial_msg_id
        task_id = initial_task_id
        conv_str = str(conversation_id)

        try:
            while True:
                # 推送任何新事件前必须重查账号与会话状态，停用或改密后立即断流
                alive = await _db(
                    _check_session_and_access,
                    request,
                    expected_user_id=user.id,
                    conversation_id=conversation_id,
                    conv_kind=conv_kind,
                )
                if not alive:
                    return

                snap = await _db(
                    _poll_events,
                    conversation_id,
                    message_id=message_id,
                    task_id=task_id,
                    last_seq=last_seq,
                )
                if snap["message_id"] is not None:
                    message_id = snap["message_id"]
                if snap["task_id"] is not None:
                    task_id = snap["task_id"]

                for seq, chunk in snap["events"]:
                    last_seq = seq
                    assert message_id is not None
                    yield _format_event(message_id, seq, conv_service.public_chunk(chunk))
                    if isinstance(chunk, dict) and chunk.get("type") in _TERMINAL_CHUNK_TYPES:
                        yield "data: [DONE]\n\n"
                        return

                msg_status = snap["message_status"]
                task_status = snap["task_status"]

                if msg_status in ("complete", "aborted", "failed"):
                    yield "data: [DONE]\n\n"
                    return

                if (
                    message_id is None
                    and task_status is not None
                    and task_status not in _RUNNING_TASK_STATUSES
                ):
                    if task_status == "cancelled" and task_id is not None:
                        cancel_chunk = {
                            "type": "data-task",
                            "id": encode_id("task", task_id),
                            "data": {"status": "cancelled"},
                        }
                        yield f"data: {json.dumps(cancel_chunk, ensure_ascii=False, separators=(',', ':'))}\n\n"
                        yield 'data: {"type":"abort"}\n\n'
                        yield "data: [DONE]\n\n"
                    return

                now = time.monotonic()
                if now - started >= max_duration:
                    # 达到 10 分钟上限正常关闭，不发 abort/[DONE]，由浏览器按任务状态决定重连
                    return

                if now - last_ping >= ping_interval:
                    yield ": ping\n\n"
                    last_ping = now

                remaining_max = max(0.0, max_duration - (time.monotonic() - started))
                remaining_ping = max(0.0, ping_interval - (time.monotonic() - last_ping))
                wait_timeout = min(auth_check_s, remaining_max, remaining_ping)
                if wait_timeout <= 0:
                    continue

                try:
                    item = await asyncio.wait_for(queue.get(), timeout=wait_timeout)
                except TimeoutError:
                    continue

                # 合并突发通知，避免同一批事件触发多次重复查库
                relevant = item is None
                pending = [item]
                while not queue.empty():
                    try:
                        pending.append(queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break
                for note in pending:
                    if note is None:
                        relevant = True
                        break
                    ch, payload = note
                    if ch == CHANNEL_EVENT and payload == conv_str:
                        relevant = True
                        break
                    if ch == CHANNEL_CANCEL and (task_id is None or payload == str(task_id)):
                        relevant = True
                        break
                if not relevant:
                    continue
        finally:
            await sync_to_async(task_notify.hub.unsubscribe, thread_sensitive=False)(sub_id)
            release_once()

    response = _TrackedStreamingResponse(
        event_stream(),
        on_close=release_once,
        status=200,
        content_type="text/event-stream",
    )
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    response["x-vercel-ai-ui-message-stream"] = "v1"
    return response
