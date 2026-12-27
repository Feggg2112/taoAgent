"""来源并发排队、租约续期与复核名额接续。

一次真实取数（主查询加基准）占一个并发名额，全部状态记在平台库 ``query_execution`` 里，
Web 与 Worker 共用同一上限，不依赖 Redis。领取名额前按 ``user_account → data_source`` 顺序
获取事务级咨询锁，避免多进程同时看到空位，并同时满足单来源并发上限、单用户并发上限与先到先得。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from asgiref.sync import sync_to_async
from django.db import connection

from tao.common import limits
from tao.common.db import atomic, execute, notify, rows
from tao.common.errors import Problem
from tao.common.ids import new_uuid

log = logging.getLogger("tao.query")

#: 并发名额释放的数据库通知频道，payload 为 source_id
CHANNEL_QUERY_SLOT = "tao_query_slot"

#: 排队满或排队超时建议的客户端重试间隔（秒）
BUSY_RETRY_AFTER_S = 5

#: 轮询退避间隔（秒）：初值低以保证快速接续，上限避免无谓压力
_POLL_INITIAL_S = 0.05
_POLL_MAX_S = 0.25
#: 排队租约续期间隔（秒），远小于 ``QUEUE_LEASE_S``
_LEASE_RENEW_INTERVAL_S = 1.0

#: 进程内唤醒注册表，避免同进程等待线程/协程依赖轮询延迟
_WAKE_LOCK = threading.Lock()
_SOURCE_SYNC: dict[UUID, set[threading.Event]] = {}
_USER_SYNC: dict[UUID, set[threading.Event]] = {}
_SOURCE_ASYNC: dict[UUID, set[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}
_USER_ASYNC: dict[UUID, set[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}


@dataclass(frozen=True, slots=True)
class ExecutionSpec:
    """入队写入 ``query_execution`` 所需的元数据。"""

    purpose: str
    actor_kind: str
    user_id: UUID | None
    share_id: UUID | None
    task_id: UUID | None
    board_id: UUID | None
    version_id: UUID | None
    plan_id: str | None
    plan_hash: str | None
    source_id: UUID
    structure_id: UUID | None
    file_version_id: UUID | None
    grant_epoch: int | None
    params: dict[str, Any]
    resolved_window: dict[str, str] | None
    statement_hash: str | None
    consistency: str | None
    process: Literal["web", "worker"]
    request_id: str | None


@dataclass(frozen=True, slots=True)
class Slot:
    """已领取的执行名额。"""

    execution_id: UUID
    started_at: datetime
    round: int = 1


def _advisory_key(kind: str, obj_id: UUID) -> int:
    """把对象种类和 UUID 映射为稳定的 64 位有符号整数，供 PostgreSQL 事务级咨询锁使用。"""
    digest = hashlib.blake2b(f"tao.query.queue:{kind}:".encode() + obj_id.bytes, digest_size=8)
    return int.from_bytes(digest.digest(), "big", signed=True)


def _acquire_xact_locks(source_id: UUID, user_id: UUID | None) -> None:
    """按平台统一加锁顺序 ``user_account → data_source`` 取事务级咨询锁。"""
    with connection.cursor() as cur:
        if user_id is not None:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", [_advisory_key("user", user_id)])
        cur.execute("SELECT pg_advisory_xact_lock(%s)", [_advisory_key("source", source_id)])


def _jsonb(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, default=str)


def wake_waiters(source_id: UUID, user_id: UUID | None = None) -> None:
    """唤醒同进程内等待该来源或该用户名额的线程和协程。"""
    sync_targets: list[threading.Event] = []
    async_targets: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
    with _WAKE_LOCK:
        sync_targets.extend(_SOURCE_SYNC.get(source_id, ()))
        async_targets.extend(_SOURCE_ASYNC.get(source_id, ()))
        if user_id is not None:
            sync_targets.extend(_USER_SYNC.get(user_id, ()))
            async_targets.extend(_USER_ASYNC.get(user_id, ()))
    for ev in sync_targets:
        ev.set()
    for loop, event in async_targets:
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:
            pass


def _register_sync_waiter(source_id: UUID, user_id: UUID | None, event: threading.Event) -> None:
    with _WAKE_LOCK:
        _SOURCE_SYNC.setdefault(source_id, set()).add(event)
        if user_id is not None:
            _USER_SYNC.setdefault(user_id, set()).add(event)


def _unregister_sync_waiter(source_id: UUID, user_id: UUID | None, event: threading.Event) -> None:
    with _WAKE_LOCK:
        bucket = _SOURCE_SYNC.get(source_id)
        if bucket is not None:
            bucket.discard(event)
            if not bucket:
                _SOURCE_SYNC.pop(source_id, None)
        if user_id is not None:
            u_bucket = _USER_SYNC.get(user_id)
            if u_bucket is not None:
                u_bucket.discard(event)
                if not u_bucket:
                    _USER_SYNC.pop(user_id, None)


def _register_async_waiter(
    source_id: UUID, user_id: UUID | None, loop: asyncio.AbstractEventLoop, event: asyncio.Event
) -> None:
    entry = (loop, event)
    with _WAKE_LOCK:
        _SOURCE_ASYNC.setdefault(source_id, set()).add(entry)
        if user_id is not None:
            _USER_ASYNC.setdefault(user_id, set()).add(entry)


def _unregister_async_waiter(
    source_id: UUID, user_id: UUID | None, loop: asyncio.AbstractEventLoop, event: asyncio.Event
) -> None:
    entry = (loop, event)
    with _WAKE_LOCK:
        bucket = _SOURCE_ASYNC.get(source_id)
        if bucket is not None:
            bucket.discard(entry)
            if not bucket:
                _SOURCE_ASYNC.pop(source_id, None)
        if user_id is not None:
            u_bucket = _USER_ASYNC.get(user_id)
            if u_bucket is not None:
                u_bucket.discard(entry)
                if not u_bucket:
                    _USER_ASYNC.pop(user_id, None)


# 领取来源并发名额：与《06 查询与核对 · 领取来源并发名额》原文一致，并附带每用户并发上限检查
_CLAIM_SQL = """
UPDATE query_execution q
SET status = 'running',
    started_at = now(),
    lease_expires_at = now() + (%s * interval '1 millisecond')
WHERE q.id = %s
  AND q.status = 'queued'
  AND (SELECT count(*) FROM query_execution r
       WHERE r.source_id = q.source_id
         AND r.status = 'running'
         AND r.lease_expires_at > now())
      < (SELECT s.max_concurrency FROM data_source s WHERE s.id = q.source_id)
  AND (q.user_id IS NULL OR
       (SELECT count(*) FROM query_execution u
        WHERE u.user_id = q.user_id
          AND u.status = 'running'
          AND u.lease_expires_at > now())
       < %s)
  AND NOT EXISTS (
      SELECT 1 FROM query_execution e
      WHERE e.source_id = q.source_id
        AND e.status = 'queued'
        AND e.lease_expires_at > now()
        AND (e.queued_at, e.id) < (q.queued_at, q.id)
        AND (e.user_id IS NULL OR
             (SELECT count(*) FROM query_execution eu
              WHERE eu.user_id = e.user_id
                AND eu.status = 'running'
                AND eu.lease_expires_at > now())
             < %s)
  )
RETURNING q.id, q.started_at
"""

_INSERT_EXECUTION_SQL = """
INSERT INTO query_execution (
    id, purpose, actor_kind, user_id, share_id, task_id, board_id, version_id,
    plan_id, plan_hash, source_id, structure_id, file_version_id, grant_epoch,
    params, resolved_window, statement_hash, consistency, round, retry_of,
    status, error_code, process, request_id,
    queued_at, started_at, lease_expires_at, finished_at
) VALUES (
    %s, %s, %s, %s, %s, %s, %s, %s,
    %s, %s, %s, %s, %s, %s,
    %s::jsonb, %s::jsonb, %s, %s, %s, %s,
    %s, %s, %s, %s,
    now(),
    CASE WHEN %s THEN now() ELSE NULL END,
    CASE WHEN %s IS NULL THEN NULL ELSE now() + (%s * interval '1 millisecond') END,
    CASE WHEN %s THEN now() ELSE NULL END
)
RETURNING id, started_at
"""


def _insert_row(
    spec: ExecutionSpec,
    *,
    exec_id: UUID,
    status: str,
    round_no: int = 1,
    retry_of: UUID | None = None,
    error_code: str | None = None,
    set_started: bool = False,
    lease_ms: int | None = None,
    set_finished: bool = False,
) -> dict[str, Any]:
    found = rows(
        _INSERT_EXECUTION_SQL,
        [
            exec_id,
            spec.purpose,
            spec.actor_kind,
            spec.user_id,
            spec.share_id,
            spec.task_id,
            spec.board_id,
            spec.version_id,
            spec.plan_id,
            spec.plan_hash,
            spec.source_id,
            spec.structure_id,
            spec.file_version_id,
            spec.grant_epoch,
            _jsonb(spec.params) or "{}",
            _jsonb(spec.resolved_window),
            spec.statement_hash,
            spec.consistency,
            round_no,
            retry_of,
            status,
            error_code,
            spec.process,
            spec.request_id,
            set_started,
            lease_ms,
            lease_ms,
            set_finished,
        ],
    )
    return found[0]


def _enqueue_and_try_claim(
    spec: ExecutionSpec, *, running_lease_ms: int
) -> tuple[UUID, Slot | None]:
    """写入排队记录并立即尝试领取名额；队列已满时记录为 ``rejected`` 并抛 ``SOURCE_BUSY``。"""
    exec_id = new_uuid()
    queue_lease_ms = int(limits.QUEUE_LEASE_S * 1000)
    user_cap = limits.USER_CONCURRENT_QUERIES
    queue_cap = limits.QUEUE_MAX_PER_SOURCE

    queue_full = False
    with atomic():
        _acquire_xact_locks(spec.source_id, spec.user_id)
        queued_cnt = rows(
            """
            SELECT count(*) AS cnt
            FROM query_execution
            WHERE source_id = %s
              AND status = 'queued'
              AND lease_expires_at > now()
            """,
            [spec.source_id],
        )[0]["cnt"]
        if queued_cnt >= queue_cap:
            _insert_row(
                spec,
                exec_id=exec_id,
                status="rejected",
                error_code="SOURCE_BUSY",
                set_finished=True,
            )
            queue_full = True
        else:
            _insert_row(spec, exec_id=exec_id, status="queued", lease_ms=queue_lease_ms)
            claimed = rows(_CLAIM_SQL, [running_lease_ms, exec_id, user_cap, user_cap])
            if claimed:
                return exec_id, Slot(
                    execution_id=claimed[0]["id"], started_at=claimed[0]["started_at"]
                )
            return exec_id, None

    if queue_full:
        raise Problem(
            "SOURCE_BUSY",
            "数据源排队已满，请稍后再试",
            retry_after=BUSY_RETRY_AFTER_S,
        )
    return exec_id, None


def _try_claim_once(
    exec_id: UUID,
    source_id: UUID,
    user_id: UUID | None,
    *,
    running_lease_ms: int,
    renew_queue: bool,
) -> Slot | None:
    """在咨询锁下尝试领取已排队记录的名额，必要时顺带续期排队租约。"""
    user_cap = limits.USER_CONCURRENT_QUERIES
    queue_lease_ms = int(limits.QUEUE_LEASE_S * 1000)
    with atomic():
        _acquire_xact_locks(source_id, user_id)
        if renew_queue:
            execute(
                """
                UPDATE query_execution
                SET lease_expires_at = now() + (%s * interval '1 millisecond')
                WHERE id = %s AND status = 'queued'
                """,
                [queue_lease_ms, exec_id],
            )
        claimed = rows(_CLAIM_SQL, [running_lease_ms, exec_id, user_cap, user_cap])
        if claimed:
            return Slot(execution_id=claimed[0]["id"], started_at=claimed[0]["started_at"])
        return None


def _abandon_queued(
    exec_id: UUID,
    source_id: UUID,
    user_id: UUID | None,
    *,
    status: Literal["failed", "cancelled"],
    error_code: str | None,
) -> None:
    """排队超时或客户端取消时撤出队列，并通知后续等待者。"""
    with atomic():
        execute(
            """
            UPDATE query_execution
            SET status = %s,
                error_code = %s,
                lease_expires_at = NULL,
                finished_at = now()
            WHERE id = %s AND status = 'queued'
            """,
            [status, error_code, exec_id],
        )
        notify(CHANNEL_QUERY_SLOT, str(source_id))
    wake_waiters(source_id, user_id)


def _call_in_worker(fn, *args, **kwargs):
    """在线程池中执行同步数据库操作，退出时归还连接池连接避免泄漏。"""
    try:
        return fn(*args, **kwargs)
    finally:
        if not connection.in_atomic_block:
            connection.close()


def acquire_sync(spec: ExecutionSpec, *, running_lease_ms: int) -> Slot:
    """同步排队领取并发名额，供 ``run_plan_sync``、统计与 Worker 使用。

    Raises:
        Problem: 排队已满或超过等待上限（默认 30 秒），``SOURCE_BUSY`` 并附 ``retry_after``。
    """
    exec_id, slot = _enqueue_and_try_claim(spec, running_lease_ms=running_lease_ms)
    if slot is not None:
        return slot

    deadline = time.monotonic() + float(limits.QUEUE_WAIT_S)
    last_renew = time.monotonic()
    poll = _POLL_INITIAL_S
    event = threading.Event()
    _register_sync_waiter(spec.source_id, spec.user_id, event)

    try:
        while True:
            now_m = time.monotonic()
            remaining = deadline - now_m
            if remaining <= 0:
                _abandon_queued(
                    exec_id,
                    spec.source_id,
                    spec.user_id,
                    status="failed",
                    error_code="SOURCE_BUSY",
                )
                raise Problem(
                    "SOURCE_BUSY",
                    "数据源繁忙，排队等待超时，请稍后重试",
                    retry_after=BUSY_RETRY_AFTER_S,
                )

            event.clear()
            need_renew = (now_m - last_renew) >= _LEASE_RENEW_INTERVAL_S
            slot = _try_claim_once(
                exec_id,
                spec.source_id,
                spec.user_id,
                running_lease_ms=running_lease_ms,
                renew_queue=need_renew,
            )
            if slot is not None:
                return slot
            if need_renew:
                last_renew = time.monotonic()

            wait_s = min(poll, max(0.0, deadline - time.monotonic()))
            if wait_s > 0:
                event.wait(timeout=wait_s)
            poll = min(poll * 1.5, _POLL_MAX_S)
    except BaseException as exc:
        if not isinstance(exc, Problem):
            _abandon_queued(
                exec_id,
                spec.source_id,
                spec.user_id,
                status="cancelled",
                error_code=None,
            )
        raise
    finally:
        _unregister_sync_waiter(spec.source_id, spec.user_id, event)


async def acquire_async(spec: ExecutionSpec, *, running_lease_ms: int) -> Slot:
    """异步排队领取并发名额，等待期间不占用工作线程与数据库连接。

    Raises:
        Problem: 排队已满或超过等待上限（默认 30 秒），``SOURCE_BUSY`` 并附 ``retry_after``。
    """
    exec_id, slot = await sync_to_async(_call_in_worker, thread_sensitive=False)(
        _enqueue_and_try_claim, spec, running_lease_ms=running_lease_ms
    )
    if slot is not None:
        return slot

    deadline = time.monotonic() + float(limits.QUEUE_WAIT_S)
    last_renew = time.monotonic()
    poll = _POLL_INITIAL_S
    loop = asyncio.get_running_loop()
    event = asyncio.Event()
    _register_async_waiter(spec.source_id, spec.user_id, loop, event)

    try:
        while True:
            now_m = time.monotonic()
            if now_m >= deadline:
                await sync_to_async(_call_in_worker, thread_sensitive=False)(
                    _abandon_queued,
                    exec_id,
                    spec.source_id,
                    spec.user_id,
                    status="failed",
                    error_code="SOURCE_BUSY",
                )
                raise Problem(
                    "SOURCE_BUSY",
                    "数据源繁忙，排队等待超时，请稍后重试",
                    retry_after=BUSY_RETRY_AFTER_S,
                )

            event.clear()
            need_renew = (now_m - last_renew) >= _LEASE_RENEW_INTERVAL_S
            slot = await sync_to_async(_call_in_worker, thread_sensitive=False)(
                _try_claim_once,
                exec_id,
                spec.source_id,
                spec.user_id,
                running_lease_ms=running_lease_ms,
                renew_queue=need_renew,
            )
            if slot is not None:
                return slot
            if need_renew:
                last_renew = time.monotonic()

            wait_s = min(poll, max(0.0, deadline - time.monotonic()))
            if wait_s > 0:
                try:
                    await asyncio.wait_for(event.wait(), timeout=wait_s)
                except TimeoutError:
                    pass
            poll = min(poll * 1.5, _POLL_MAX_S)
    except asyncio.CancelledError:
        # 客户端断开或任务取消时尽快撤出队列，不把后面请求拖到租约过期
        await sync_to_async(_call_in_worker, thread_sensitive=False)(
            _abandon_queued,
            exec_id,
            spec.source_id,
            spec.user_id,
            status="cancelled",
            error_code=None,
        )
        raise
    finally:
        _unregister_async_waiter(spec.source_id, spec.user_id, loop, event)


def renew_running_lease(execution_id: UUID, *, running_lease_ms: int) -> None:
    """多语句执行间隙续期运行租约，避免长耗时多语句被误判过期。"""
    execute(
        """
        UPDATE query_execution
        SET lease_expires_at = now() + (%s * interval '1 millisecond')
        WHERE id = %s AND status = 'running'
        """,
        [running_lease_ms, execution_id],
    )


def update_running_meta(
    execution_id: UUID,
    *,
    grant_epoch: int,
    statement_hash: str | None = None,
    consistency: str | None = None,
) -> None:
    """排队后复验若检测到授权版本或编译变化，同步刷新当前执行记录的元数据。"""
    execute(
        """
        UPDATE query_execution
        SET grant_epoch = %s,
            statement_hash = COALESCE(%s, statement_hash),
            consistency = COALESCE(%s, consistency)
        WHERE id = %s AND status = 'running'
        """,
        [grant_epoch, statement_hash, consistency, execution_id],
    )


def _insert_verification(
    execution_id: UUID,
    *,
    status: str,
    reason_code: str | None,
    checks: Any,
    diff_sample: list[dict[str, Any]] | None,
    baseline_hash: str | None,
) -> None:
    execute(
        """
        INSERT INTO verification_result (
            execution_id, status, reason_code, checks, diff_sample, diff_expires_at, baseline_hash
        ) VALUES (
            %s, %s, %s, %s::jsonb, %s::jsonb,
            CASE WHEN %s THEN now() + interval '30 days' ELSE NULL END,
            %s
        )
        """,
        [
            execution_id,
            status,
            reason_code,
            _jsonb(checks) or "[]",
            _jsonb(diff_sample) if diff_sample else None,
            bool(diff_sample),
            baseline_hash,
        ],
    )


def start_recheck_round(
    round1_id: UUID,
    spec: ExecutionSpec,
    *,
    running_lease_ms: int,
    round1_consistency: str | None,
    round1_checks: list[dict[str, Any]],
    round1_diff: list[dict[str, Any]] | None,
    baseline_hash: str | None,
) -> Slot:
    """数据库来源第 1 轮不一致后，在同一事务内结束第 1 轮并把第 2 轮直接置为 ``running``。

    不释放并发名额、不重新排队，第 2 轮重新计时。
    """
    round2_id = new_uuid()
    with atomic():
        _acquire_xact_locks(spec.source_id, spec.user_id)
        _insert_verification(
            round1_id,
            status="inconclusive",
            reason_code="MISMATCH_FIRST",
            checks=round1_checks,
            diff_sample=round1_diff or None,
            baseline_hash=baseline_hash,
        )
        execute(
            """
            UPDATE query_execution
            SET status = 'failed',
                error_code = 'VERIFICATION_INCONCLUSIVE',
                consistency = COALESCE(%s, consistency),
                lease_expires_at = NULL,
                finished_at = now()
            WHERE id = %s
            """,
            [round1_consistency, round1_id],
        )
        inserted = _insert_row(
            spec,
            exec_id=round2_id,
            status="running",
            round_no=2,
            retry_of=round1_id,
            set_started=True,
            lease_ms=running_lease_ms,
        )
        return Slot(execution_id=inserted["id"], started_at=inserted["started_at"], round=2)


def reject_before_recheck(
    round1_id: UUID,
    spec: ExecutionSpec,
    *,
    round1_consistency: str | None,
    round1_checks: list[dict[str, Any]],
    round1_diff: list[dict[str, Any]] | None,
    baseline_hash: str | None,
    reject_error_code: str,
) -> UUID:
    """复核前权限复验不通过：结束第 1 轮，记下第 2 轮为 ``rejected`` 并立即释放并发名额。"""
    round2_id = new_uuid()
    with atomic():
        _acquire_xact_locks(spec.source_id, spec.user_id)
        _insert_verification(
            round1_id,
            status="inconclusive",
            reason_code="MISMATCH_FIRST",
            checks=round1_checks,
            diff_sample=round1_diff or None,
            baseline_hash=baseline_hash,
        )
        execute(
            """
            UPDATE query_execution
            SET status = 'failed',
                error_code = 'VERIFICATION_INCONCLUSIVE',
                consistency = COALESCE(%s, consistency),
                lease_expires_at = NULL,
                finished_at = now()
            WHERE id = %s
            """,
            [round1_consistency, round1_id],
        )
        _insert_row(
            spec,
            exec_id=round2_id,
            status="rejected",
            round_no=2,
            retry_of=round1_id,
            error_code=reject_error_code,
            set_started=True,
            set_finished=True,
        )
        notify(CHANNEL_QUERY_SLOT, str(spec.source_id))
    wake_waiters(spec.source_id, spec.user_id)
    return round2_id


def record_insufficient_without_slot(
    spec: ExecutionSpec,
    *,
    unverified: list[str],
    checks: list[dict[str, Any]] | None = None,
    baseline_hash: str | None = None,
) -> UUID:
    """编译期即发现缺少业务标识等依据时，直接落库 ``insufficient``，不占用源库名额。"""
    exec_id = new_uuid()
    with atomic():
        _insert_row(
            spec,
            exec_id=exec_id,
            status="failed",
            error_code="VERIFICATION_INSUFFICIENT",
            set_started=True,
            set_finished=True,
        )
        _insert_verification(
            exec_id,
            status="insufficient",
            reason_code=None,
            checks={"items": checks or [], "unverified": list(unverified)},
            diff_sample=None,
            baseline_hash=baseline_hash,
        )
    return exec_id


def finish_execution(
    execution_id: UUID,
    source_id: UUID,
    user_id: UUID | None,
    *,
    status: Literal["succeeded", "failed", "cancelled", "rejected"],
    error_code: str | None = None,
    consistency: str | None = None,
    grant_epoch: int | None = None,
    row_count: int | None = None,
    result_digest: str | None = None,
    verification: dict[str, Any] | None = None,
) -> None:
    """在同一事务内写核对结论（若有）、结束执行记录并释放并发名额。"""
    with atomic():
        if verification is not None:
            _insert_verification(
                execution_id,
                status=verification["status"],
                reason_code=verification.get("reason_code"),
                checks=verification["checks"],
                diff_sample=verification.get("diff_sample"),
                baseline_hash=verification.get("baseline_hash"),
            )
        execute(
            """
            UPDATE query_execution
            SET status = %s,
                error_code = %s,
                consistency = COALESCE(%s, consistency),
                grant_epoch = COALESCE(%s, grant_epoch),
                row_count = COALESCE(%s, row_count),
                result_digest = COALESCE(%s, result_digest),
                lease_expires_at = NULL,
                finished_at = now()
            WHERE id = %s
            """,
            [
                status,
                error_code,
                consistency,
                grant_epoch,
                row_count,
                result_digest,
                execution_id,
            ],
        )
        notify(CHANNEL_QUERY_SLOT, str(source_id))
    wake_waiters(source_id, user_id)
