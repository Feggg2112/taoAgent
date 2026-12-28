"""任务领取、租约续期、取消检测、状态流转与 Worker 心跳。

领取语句和带租约号写入语句严格遵循《共用任务机制 · 领取与写入》的原生 SQL：
使用 ``FOR UPDATE SKIP LOCKED`` 防止重复领取；每次领取使 ``lease_no`` 递增，
所有进度和终态写入均带 ``WHERE id = %s AND lease_no = %s AND lease_owner = %s``，
被接管的旧 Worker 写入影响 0 行并抛 ``TaskStopped``，整个事务随之回滚。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from django.db import connection

from tao.common.db import CHANNEL_CANCEL, CHANNEL_EVENT, atomic, execute, notify, rows
from tao.common.errors import Problem
from tao.common.ids import encode_id

#: 默认租约时长（秒），每 10 秒续一次
LEASE_SECONDS = 30
#: 连续无进展执行次数上限，达到后不再领取并由定时检查标为 RETRY_EXHAUSTED
MAX_ATTEMPTS = 3
#: 可重试失败的退避秒数：第 1、2、3 次依次退避 2、8、30 秒
BACKOFF_SECONDS = (2, 8, 30)

#: 绑定当前线程/协程正在执行的任务租约，供 ``tasks.service.append_event`` 自动核对租约
_active_lease: ContextVar[TaskLease | None] = ContextVar("tao_active_lease", default=None)

# 严格按《共用任务机制 · 领取任务》的原生 SQL，仅把租约秒数参数化（默认 30 秒）
_CLAIM_SQL = """
UPDATE task t
SET status = 'running', attempt = t.attempt + 1, lease_no = t.lease_no + 1,
    lease_owner = %s, lease_expires_at = now() + make_interval(secs => %s),
    started_at = coalesce(t.started_at, now())
FROM (
  SELECT id FROM task
  WHERE attempt < 3
    AND ((status = 'queued' AND run_after <= now())
      OR (status = 'running' AND lease_expires_at < now()))
  ORDER BY priority DESC, run_after
  LIMIT 1
  FOR UPDATE SKIP LOCKED
) c
WHERE t.id = c.id
RETURNING t.id, t.kind, t.lease_no, t.attempt, t.input, t.conversation_id, t.source_id, t.created_by;
"""

_CLAIM_EXCLUDE_SQL = """
UPDATE task t
SET status = 'running', attempt = t.attempt + 1, lease_no = t.lease_no + 1,
    lease_owner = %s, lease_expires_at = now() + make_interval(secs => %s),
    started_at = coalesce(t.started_at, now())
FROM (
  SELECT id FROM task
  WHERE attempt < 3
    AND NOT (kind = ANY(%s))
    AND ((status = 'queued' AND run_after <= now())
      OR (status = 'running' AND lease_expires_at < now()))
  ORDER BY priority DESC, run_after
  LIMIT 1
  FOR UPDATE SKIP LOCKED
) c
WHERE t.id = c.id
RETURNING t.id, t.kind, t.lease_no, t.attempt, t.input, t.conversation_id, t.source_id, t.created_by;
"""

_FINALIZE_TERMINAL_SQL = """
UPDATE task
SET status = %s,
    stage = NULL,
    result = %s::jsonb,
    error_code = %s,
    finished_at = now(),
    lease_owner = NULL,
    lease_expires_at = NULL
WHERE id = %s AND lease_no = %s AND lease_owner = %s AND status = 'running'
"""


class TaskStopped(Exception):
    """任务已被取消、接管或租约过期，处理函数应立即停止，不再写入任何内容。"""


def current_lease() -> TaskLease | None:
    """返回当前上下文绑定的活动租约，没有时返回 ``None``。"""
    return _active_lease.get()


def append_event_locked(task_id: UUID, message_id: UUID, chunk: dict[str, Any]) -> int:
    """在当前事务内锁定消息行、分配递增序号并写入 ``task_event``，提交后通知 SSE。

    调用方必须已在 ``atomic()`` 事务内完成必要的租约或状态校验。
    """
    if not connection.in_atomic_block:
        raise RuntimeError("写入进度事件必须在事务里执行")
    found = rows("SELECT conversation_id FROM message WHERE id = %s FOR UPDATE", [message_id])
    if not found:
        raise Problem("NOT_FOUND")
    conversation_id = found[0]["conversation_id"]
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO task_event (task_id, message_id, seq, chunk)"
            " VALUES ("
            "   %s, %s,"
            "   (SELECT coalesce(max(seq), 0) + 1 FROM task_event WHERE message_id = %s),"
            "   %s::jsonb"
            " )"
            " RETURNING seq",
            [task_id, message_id, message_id, json.dumps(chunk, ensure_ascii=False)],
        )
        seq = int(cur.fetchone()[0])
    notify(CHANNEL_EVENT, str(conversation_id))
    return seq


def _finish_processes(task_id: UUID, message_id: UUID, state: str) -> None:
    """异常终止没有正常的消息落盘步骤，按首次出现顺序保留已发出的公开进展。"""
    latest = {}
    texts: dict[str, list[str]] = {}
    for row in rows(
        "SELECT chunk::text AS body FROM task_event WHERE message_id=%s "
        "AND chunk->>'type' IN ('data-process','text-delta','text-end','data-result',"
        "'data-verification','data-draft','data-clarification','data-admin-request') ORDER BY seq",
        [message_id],
    ):
        part = json.loads(row["body"])
        key = part["id"]
        if part["type"] == "text-delta":
            texts.setdefault(key, []).append(part["delta"])
        elif part["type"] == "text-end":
            if key in texts:
                latest[("text", key)] = {"type": "text", "text": "".join(texts.pop(key))}
        else:
            latest[(part["type"], key)] = part
    if not latest:
        return
    latest[("data-task", task_id)] = {
        "type": "data-task",
        "id": encode_id("task", task_id),
        "data": {"status": "cancelled" if state == "stopped" else "failed"},
    }
    for part in latest.values():
        if part["type"] == "data-process" and part["data"]["state"] == "running":
            part["data"].update(
                state=state, summary="任务已停止。" if state == "stopped" else "本次请求未能完成。"
            )
            append_event_locked(task_id, message_id, part)
    execute(
        "UPDATE message SET parts=%s::jsonb WHERE id=%s AND parts='[]'::jsonb",
        [json.dumps(list(latest.values()), ensure_ascii=False), message_id],
    )


def finalize_cancelled_side_effects(
    task_id: UUID,
    conversation_id: UUID | None,
    board_id: UUID | None,
) -> None:
    """任务写入 ``cancelled`` 终态时的同事务收尾：终止问题、作废追问/待办、标记草稿重核。

    本模块位于 ``tao.tasks`` 层，不能反向导入 ``conversations`` 或 ``boards``，
    因此直接通过参数化原生 SQL 完成同事务写入。
    """
    if conversation_id is not None:
        execute(
            "UPDATE question_item"
            " SET status = 'terminated', status_reason = 'TASK_CANCELLED', updated_at = now()"
            " WHERE conversation_id = %s"
            "   AND status IN ('pending', 'active', 'waiting_user', 'waiting_admin')",
            [conversation_id],
        )
    execute(
        "UPDATE clarification SET status = 'cancelled' WHERE task_id = %s AND status = 'open'",
        [task_id],
    )
    execute(
        "UPDATE admin_request"
        " SET status = 'withdrawn', handled_at = now()"
        " WHERE task_id = %s AND status IN ('open', 'deferred')",
        [task_id],
    )
    if board_id is not None:
        execute(
            "UPDATE board_draft SET recheck_since = now(), updated_at = now() WHERE board_id = %s",
            [board_id],
        )
    if conversation_id is not None:
        streaming_msgs = rows(
            "SELECT id FROM message"
            " WHERE task_id = %s AND role = 'assistant' AND status = 'streaming'"
            " ORDER BY seq ASC FOR UPDATE",
            [task_id],
        )
        task_ref = encode_id("task", task_id)
        for row in streaming_msgs:
            msg_id = row["id"]
            _finish_processes(task_id, msg_id, "stopped")
            append_event_locked(
                task_id,
                msg_id,
                {"type": "data-task", "id": task_ref, "data": {"status": "cancelled"}},
            )
            append_event_locked(task_id, msg_id, {"type": "abort"})
            execute("UPDATE message SET status = 'aborted' WHERE id = %s", [msg_id])
        notify(CHANNEL_EVENT, str(conversation_id))
    notify(CHANNEL_CANCEL, str(task_id))


def _finalize_failed_streaming_messages(
    task_id: UUID, conversation_id: UUID | None, error_code: str
) -> None:
    """任务失败时同步结束仍处于 ``streaming`` 的助手消息，避免 SSE 悬挂。"""
    if conversation_id is None:
        return
    streaming_msgs = rows(
        "SELECT id FROM message"
        " WHERE task_id = %s AND role = 'assistant' AND status = 'streaming'"
        " ORDER BY seq ASC FOR UPDATE",
        [task_id],
    )
    task_ref = encode_id("task", task_id)
    for row in streaming_msgs:
        msg_id = row["id"]
        _finish_processes(task_id, msg_id, "failed")
        append_event_locked(
            task_id,
            msg_id,
            {"type": "data-task", "id": task_ref, "data": {"status": "failed"}},
        )
        append_event_locked(task_id, msg_id, {"type": "error", "code": error_code})
        execute("UPDATE message SET status = 'failed' WHERE id = %s", [msg_id])
    notify(CHANNEL_EVENT, str(conversation_id))


def _board_id_for_conversation(conversation_id: UUID | None) -> UUID | None:
    if conversation_id is None:
        return None
    found = rows("SELECT board_id FROM conversation WHERE id = %s", [conversation_id])
    return found[0]["board_id"] if found else None


@dataclass(slots=True)
class TaskLease:
    """已领取任务的租约句柄，实现 ``tao.tasks.registry.TaskRun`` 协议。

    所有写入方法都附带 ``(task_id, lease_no, lease_owner)`` 校验；
    一旦被接管或取消，影响 0 行并抛 ``TaskStopped``，保证旧 Worker 无法污染数据。
    """

    task_id: UUID
    kind: str
    lease_no: int
    attempt: int
    input: dict[str, Any]
    conversation_id: UUID | None
    source_id: UUID | None
    lease_owner: str
    created_by: UUID
    _stopped: threading.Event = field(default_factory=threading.Event, repr=False)
    _settled: bool = field(default=False, repr=False)

    @property
    def is_settled(self) -> bool:
        """任务是否已由处理函数显式写入终态、挂起或重新入队。"""
        return self._settled

    def request_stop(self) -> None:
        """从 Worker 主循环通知本任务应尽快停止（如收到取消信号或续租失败）。"""
        self._stopped.set()

    @contextmanager
    def activate(self) -> Iterator[TaskLease]:
        """将当前租约绑定到上下文，使 ``tasks.service.append_event`` 自动校对租约。"""
        token = _active_lease.set(self)
        try:
            yield self
        finally:
            _active_lease.reset(token)

    def assert_lease_in_tx(self, *, allow_cancel_requested: bool = False) -> None:
        """在当前事务中加共享锁核对租约仍属于本句柄，否则抛 ``TaskStopped``。"""
        if not connection.in_atomic_block:
            raise RuntimeError("租约校验必须在事务内调用")
        cancel_clause = "" if allow_cancel_requested else " AND cancel_requested_at IS NULL"
        found = rows(
            f"SELECT 1 AS ok FROM task"
            f" WHERE id = %s AND lease_no = %s AND lease_owner = %s"
            f"   AND status = 'running' AND lease_expires_at > now(){cancel_clause}"
            f" FOR SHARE",
            [self.task_id, self.lease_no, self.lease_owner],
        )
        if not found:
            self._stopped.set()
            raise TaskStopped("任务已被取消、接管或租约已过期")

    def check(self) -> None:
        """确认租约仍有效且没有被取消，否则抛 ``TaskStopped``。耗时步骤之间调用。"""
        if self._stopped.is_set():
            raise TaskStopped("任务已收到停止信号")
        found = rows(
            "SELECT status, lease_no, lease_owner,"
            "       lease_expires_at > now() AS alive,"
            "       cancel_requested_at IS NOT NULL AS cancel_requested"
            " FROM task WHERE id = %s",
            [self.task_id],
        )
        if not found:
            self._stopped.set()
            raise TaskStopped("任务不存在")
        row = found[0]
        if (
            row["status"] != "running"
            or row["lease_no"] != self.lease_no
            or row["lease_owner"] != self.lease_owner
            or not row["alive"]
            or row["cancel_requested"]
        ):
            self._stopped.set()
            raise TaskStopped("任务已被取消、接管或租约已过期")

    def renew(self, *, lease_seconds: int = LEASE_SECONDS) -> bool:
        """为执行中的任务续租。影响 0 行表示已被接管或请求取消，返回 ``False``。"""
        updated = execute(
            "UPDATE task"
            " SET lease_expires_at = now() + make_interval(secs => %s)"
            " WHERE id = %s AND lease_no = %s AND lease_owner = %s"
            "   AND status = 'running' AND cancel_requested_at IS NULL",
            [lease_seconds, self.task_id, self.lease_no, self.lease_owner],
        )
        if updated == 0:
            self._stopped.set()
            return False
        return True

    def stage(self, name: str) -> None:
        """更新进度步骤（仅用于界面显示）。租约失效或已取消时抛 ``TaskStopped``。"""
        if self._stopped.is_set():
            raise TaskStopped("任务已停止")
        updated = execute(
            "UPDATE task SET stage = %s"
            " WHERE id = %s AND lease_no = %s AND lease_owner = %s"
            "   AND status = 'running' AND cancel_requested_at IS NULL",
            [name, self.task_id, self.lease_no, self.lease_owner],
        )
        if updated == 0:
            self._stopped.set()
            raise TaskStopped("更新进度失败：任务已被取消或接管")

    def record_progress(self) -> None:
        """每完成一步实质进展时清零连续失败次数 ``attempt``。"""
        updated = execute(
            "UPDATE task SET attempt = 0"
            " WHERE id = %s AND lease_no = %s AND lease_owner = %s"
            "   AND status = 'running' AND cancel_requested_at IS NULL",
            [self.task_id, self.lease_no, self.lease_owner],
        )
        if updated == 0:
            self._stopped.set()
            raise TaskStopped("记录进展失败：任务已被取消或接管")
        self.attempt = 0

    def append_event(self, message_id: UUID, chunk: dict[str, Any]) -> int:
        """在带租约校验的同一事务里写入流片段并唤醒 SSE。"""
        with atomic():
            self.assert_lease_in_tx()
            return append_event_locked(self.task_id, message_id, chunk)

    def finish(self, result: dict[str, Any] | None = None) -> None:
        """带租约号写入 ``finished`` 终态。若期间被取消或接管，事务回滚并抛 ``TaskStopped``。"""
        result_json = json.dumps(result, ensure_ascii=False) if result is not None else None
        with atomic():
            updated = execute(
                _FINALIZE_TERMINAL_SQL + " AND cancel_requested_at IS NULL",
                ["finished", result_json, None, self.task_id, self.lease_no, self.lease_owner],
            )
            if updated == 0:
                self._stopped.set()
                raise TaskStopped("完成写入被拒绝：任务已被取消或接管")
            self._settled = True

    def park(
        self,
        status: Literal["waiting_user", "waiting_admin"],
        *,
        stage: str | None = None,
    ) -> None:
        """把任务挂起为等待用户或等待管理员，清零 ``attempt`` 并释放租约。"""
        if status not in ("waiting_user", "waiting_admin"):
            raise ValueError(f"不支持的等待状态：{status}")
        with atomic():
            updated = execute(
                "UPDATE task"
                " SET status = %s, stage = %s, attempt = 0,"
                "     lease_owner = NULL, lease_expires_at = NULL"
                " WHERE id = %s AND lease_no = %s AND lease_owner = %s"
                "   AND status = 'running' AND cancel_requested_at IS NULL",
                [status, stage, self.task_id, self.lease_no, self.lease_owner],
            )
            if updated == 0:
                self._stopped.set()
                raise TaskStopped("挂起写入被拒绝：任务已被取消或接管")
            self._settled = True

    def requeue(
        self,
        *,
        delay_seconds: int | None = None,
        error_code: str | None = None,
    ) -> None:
        """可重试错误时按退避时间放回队列，释放租约；重试次数用尽则直接标为失败。"""
        if self.attempt >= MAX_ATTEMPTS:
            self.fail(error_code or "RETRY_EXHAUSTED")
            return
        if delay_seconds is None:
            idx = min(max(self.attempt - 1, 0), len(BACKOFF_SECONDS) - 1)
            delay_seconds = BACKOFF_SECONDS[idx]
        with atomic():
            updated = execute(
                "UPDATE task"
                " SET status = 'queued', stage = NULL, error_code = %s,"
                "     run_after = now() + make_interval(secs => %s),"
                "     lease_owner = NULL, lease_expires_at = NULL"
                " WHERE id = %s AND lease_no = %s AND lease_owner = %s"
                "   AND status = 'running' AND cancel_requested_at IS NULL",
                [error_code, delay_seconds, self.task_id, self.lease_no, self.lease_owner],
            )
            if updated == 0:
                self._stopped.set()
                raise TaskStopped("重试入队被拒绝：任务已被取消或接管")
            self._settled = True

    def fail(self, error_code: str) -> None:
        """带租约号写入 ``failed`` 终态，保留断点供后续重试。"""
        with atomic():
            updated = execute(
                _FINALIZE_TERMINAL_SQL,
                ["failed", None, error_code, self.task_id, self.lease_no, self.lease_owner],
            )
            if updated == 0:
                self._stopped.set()
                raise TaskStopped("失败写入被拒绝：任务已被接管")
            _finalize_failed_streaming_messages(self.task_id, self.conversation_id, error_code)
            self._settled = True

    def finalize_cancelled(self) -> bool:
        """在收到取消请求后写入 ``cancelled`` 终态并同步作废未完成项。

        严格遵循 ``board_draft → conversation → task`` 加锁顺序。
        """
        board_id = _board_id_for_conversation(self.conversation_id)
        with atomic():
            if board_id is not None:
                execute("SELECT 1 FROM board_draft WHERE board_id = %s FOR UPDATE", [board_id])
            if self.conversation_id is not None:
                execute(
                    "SELECT 1 FROM conversation WHERE id = %s FOR UPDATE", [self.conversation_id]
                )
            updated = execute(
                "UPDATE task"
                " SET status = 'cancelled', stage = NULL, finished_at = now(),"
                "     lease_owner = NULL, lease_expires_at = NULL"
                " WHERE id = %s AND lease_no = %s AND lease_owner = %s"
                "   AND status = 'running' AND cancel_requested_at IS NOT NULL",
                [self.task_id, self.lease_no, self.lease_owner],
            )
            if updated == 0:
                return False
            finalize_cancelled_side_effects(self.task_id, self.conversation_id, board_id)
            self._settled = True
            return True


def claim(
    worker_id: str,
    *,
    lease_seconds: int = LEASE_SECONDS,
    exclude_kinds: Sequence[str] = (),
) -> TaskLease | None:
    """使用 ``FOR UPDATE SKIP LOCKED`` 原子领取一条可执行或租约过期的任务。

    高优先级（对话）先于低优先级（解析），同优先级按 ``run_after`` 升序。
    每次领取递增 ``attempt`` 与 ``lease_no``。
    """
    with atomic():
        if exclude_kinds:
            found = rows(_CLAIM_EXCLUDE_SQL, [worker_id, lease_seconds, list(exclude_kinds)])
        else:
            found = rows(_CLAIM_SQL, [worker_id, lease_seconds])
    if not found:
        return None
    row = found[0]
    raw_input = row["input"]
    if isinstance(raw_input, str):
        raw_input = json.loads(raw_input)
    return TaskLease(
        task_id=row["id"],
        kind=row["kind"],
        lease_no=int(row["lease_no"]),
        attempt=int(row["attempt"]),
        input=dict(raw_input or {}),
        conversation_id=row["conversation_id"],
        source_id=row["source_id"],
        lease_owner=worker_id,
        created_by=row["created_by"],
    )


def fail_exhausted_tasks() -> list[UUID]:
    """把已连续 3 次无进展且到达执行时间或租约过期的任务标为失败（``RETRY_EXHAUSTED``）。"""
    with atomic():
        failed = rows(
            "UPDATE task"
            " SET status = 'failed', stage = NULL, error_code = 'RETRY_EXHAUSTED',"
            "     finished_at = now(), lease_owner = NULL, lease_expires_at = NULL"
            " WHERE attempt >= %s"
            "   AND cancel_requested_at IS NULL"
            "   AND ((status = 'queued' AND run_after <= now())"
            "     OR (status = 'running' AND lease_expires_at < now()))"
            " RETURNING id, conversation_id",
            [MAX_ATTEMPTS],
        )
        for row in failed:
            _finalize_failed_streaming_messages(
                row["id"], row["conversation_id"], "RETRY_EXHAUSTED"
            )
    return [r["id"] for r in failed]


def cancel_expired_requested_tasks() -> list[UUID]:
    """清理持有者已崩溃且之前已请求取消的过期运行中任务，避免悬挂。"""
    candidates = rows(
        "SELECT t.id, t.conversation_id, c.board_id"
        " FROM task t"
        " LEFT JOIN conversation c ON c.id = t.conversation_id"
        " WHERE t.status = 'running'"
        "   AND t.cancel_requested_at IS NOT NULL"
        "   AND t.lease_expires_at < now()"
        " ORDER BY t.id ASC"
    )
    cancelled: list[UUID] = []
    for item in candidates:
        tid = item["id"]
        cid = item["conversation_id"]
        bid = item["board_id"]
        with atomic():
            if bid is not None:
                execute("SELECT 1 FROM board_draft WHERE board_id = %s FOR UPDATE", [bid])
            if cid is not None:
                execute("SELECT 1 FROM conversation WHERE id = %s FOR UPDATE", [cid])
            updated = execute(
                "UPDATE task"
                " SET status = 'cancelled', stage = NULL, finished_at = now(),"
                "     lease_owner = NULL, lease_expires_at = NULL"
                " WHERE id = %s AND status = 'running'"
                "   AND cancel_requested_at IS NOT NULL AND lease_expires_at < now()",
                [tid],
            )
            if updated == 1:
                finalize_cancelled_side_effects(tid, cid, bid)
                cancelled.append(tid)
    return cancelled


def beat(worker_id: str, version: str, running_tasks: int) -> None:
    """刷写 Worker 心跳。Web 据此判断 30 秒内是否有在线 Worker。"""
    execute(
        "INSERT INTO worker_heartbeat (worker_id, version, running_tasks, started_at, last_seen_at)"
        " VALUES (%s, %s, %s, now(), now())"
        " ON CONFLICT (worker_id) DO UPDATE"
        " SET version = EXCLUDED.version,"
        "     running_tasks = EXCLUDED.running_tasks,"
        "     last_seen_at = now()",
        [worker_id, version, running_tasks],
    )


def mark_idle(worker_id: str) -> None:
    """优雅停机时将本 Worker 运行中任务数归零，保留 ``last_seen_at`` 供状态展示。"""
    execute(
        "UPDATE worker_heartbeat SET running_tasks = 0 WHERE worker_id = %s",
        [worker_id],
    )
