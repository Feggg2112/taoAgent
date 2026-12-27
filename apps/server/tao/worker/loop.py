"""Worker 主循环：登记处理函数、刷写心跳、领取任务、定时续租与优雅停止。

并发上限默认为每个 Worker 同时执行 4 个任务，其中 ``file_parse`` 最多 1 个。
通过 PostgreSQL ``LISTEN``（``tao_task``、``tao_cancel``、``tao_ai_scope``）与每 2 秒轮询兜底，
确保通知丢失也不漏任务，收到 ``SIGTERM``/``SIGINT`` 时停止领取新任务并等待进行中任务收尾。
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from uuid import UUID

from django.conf import settings
from django.db import close_old_connections, connection

from tao import bootstrap
from tao.common.db import CHANNEL_AI_SCOPE, CHANNEL_CANCEL, CHANNEL_TASK
from tao.common.errors import Problem
from tao.tasks import lease, notify, registry
from tao.tasks.lease import TaskLease, TaskStopped
from tao.worker.jobs import agent_turn, file_parse, introspect, model_probe

log = logging.getLogger("tao.worker")

#: 每个 Worker 默认同时执行的任务数上限及文件解析任务并发上限
DEFAULT_MAX_CONCURRENCY = 4
DEFAULT_MAX_FILE_PARSE = 1
DEFAULT_RENEW_INTERVAL_S = 10.0
DEFAULT_HEARTBEAT_INTERVAL_S = 10.0
DEFAULT_POLL_INTERVAL_S = 2.0
DEFAULT_SHUTDOWN_TIMEOUT_S = 15.0


def default_worker_id() -> str:
    """生成本进程唯一的 Worker 标识（主机名 + 进程号）。"""
    return f"{socket.gethostname()}-{os.getpid()}"


def register_builtin_jobs() -> None:
    """登记全部 5 类后台任务处理函数。"""
    registry.register("introspect", introspect.handle)
    registry.register("file_parse", file_parse.handle)
    registry.register("model_probe", model_probe.handle)
    registry.register("business_turn", agent_turn.handle_business_turn)
    registry.register("admin_turn", agent_turn.handle_admin_turn)


class Worker:
    """后台任务执行器。既可作为生产常驻进程运行，也可在测试里以多线程方式并发启动。"""

    def __init__(
        self,
        *,
        worker_id: str | None = None,
        version: str | None = None,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        max_file_parse: int = DEFAULT_MAX_FILE_PARSE,
        lease_seconds: int = lease.LEASE_SECONDS,
        renew_interval_s: float = DEFAULT_RENEW_INTERVAL_S,
        heartbeat_interval_s: float = DEFAULT_HEARTBEAT_INTERVAL_S,
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
        shutdown_timeout_s: float = DEFAULT_SHUTDOWN_TIMEOUT_S,
        verify_bootstrap: bool = True,
        register_jobs: bool = True,
    ) -> None:
        self.worker_id = worker_id or default_worker_id()
        self.version = version or getattr(settings, "TAO_VERSION", "dev")
        self.max_concurrency = max(1, max_concurrency)
        self.max_file_parse = max(1, max_file_parse)
        self.lease_seconds = lease_seconds
        self.renew_interval_s = renew_interval_s
        self.heartbeat_interval_s = heartbeat_interval_s
        self.poll_interval_s = poll_interval_s
        self.shutdown_timeout_s = shutdown_timeout_s
        self.verify_bootstrap = verify_bootstrap
        self.register_jobs = register_jobs

        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        # 以 (task_id, lease_no) 为键，避免同一 Worker 接管过期任务时覆盖旧线程记录导致并发数失准
        self._active: dict[tuple[UUID, int], tuple[TaskLease, Future[None]]] = {}
        self._listener: notify.WorkerListener | None = None

    @property
    def running_count(self) -> int:
        """当前正在执行的任务数量。"""
        with self._lock:
            return len(self._active)

    def request_stop(self) -> None:
        """通知主循环停止领取新任务并进入优雅收尾。"""
        self._stop_event.set()
        listener = self._listener
        if listener is not None:
            listener.wake()

    def install_signal_handlers(self) -> None:
        """在主线程安装 ``SIGTERM`` / ``SIGINT`` 处理器以支持优雅停机。"""
        if threading.current_thread() is not threading.main_thread():
            return

        def _on_signal(signum: int, _frame: object) -> None:
            log.info("worker_signal", extra={"worker_id": self.worker_id, "signal": signum})
            self.request_stop()

        signal.signal(signal.SIGTERM, _on_signal)
        signal.signal(signal.SIGINT, _on_signal)

    def _active_file_parse_count(self) -> int:
        with self._lock:
            return sum(1 for item, _ in self._active.values() if item.kind == "file_parse")

    def _reap_done(self) -> None:
        with self._lock:
            done_keys = [key for key, (_, fut) in self._active.items() if fut.done()]
            for key in done_keys:
                self._active.pop(key, None)

    def _renew_all(self) -> None:
        with self._lock:
            leases = [item for item, _ in self._active.values()]
        for item in leases:
            try:
                ok = item.renew(lease_seconds=self.lease_seconds)
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "worker_renew_error",
                    extra={
                        "worker_id": self.worker_id,
                        "task_id": str(item.task_id),
                        "error_type": type(exc).__name__,
                    },
                )
                continue
            if not ok:
                log.info(
                    "worker_lease_lost_or_cancelled",
                    extra={
                        "worker_id": self.worker_id,
                        "task_id": str(item.task_id),
                        "lease_no": item.lease_no,
                    },
                )
                item.request_stop()

    def _handle_notifications(self, items: list[tuple[str, str]]) -> None:
        for channel, payload in items:
            if channel == CHANNEL_CANCEL:
                try:
                    tid = UUID(payload)
                except ValueError:
                    continue
                with self._lock:
                    targets = [
                        item
                        for (active_tid, _), (item, _) in self._active.items()
                        if active_tid == tid
                    ]
                for item in targets:
                    item.request_stop()
            elif channel == CHANNEL_AI_SCOPE:
                log.info(
                    "worker_ai_scope_changed",
                    extra={"worker_id": self.worker_id, "source_id": payload},
                )
            elif channel == CHANNEL_TASK:
                # 唤醒后主循环立即尝试领取
                pass

    def _execute_task(self, task_lease: TaskLease) -> None:
        """在工作线程里运行单个已领取的任务，严格按租约收尾并清理线程数据库连接。"""
        started = time.monotonic()
        close_old_connections()
        try:
            handler = registry.get(task_lease.kind)
            if handler is None:
                log.error(
                    "worker_unknown_task_kind",
                    extra={
                        "worker_id": self.worker_id,
                        "task_id": str(task_lease.task_id),
                        "kind": task_lease.kind,
                    },
                )
                try:
                    task_lease.fail("INTERNAL")
                except TaskStopped:
                    pass
                return

            with task_lease.activate():
                task_lease.check()
                result = handler(task_lease)
                if not task_lease.is_settled:
                    task_lease.finish(result)

            log.info(
                "worker_task_done",
                extra={
                    "worker_id": self.worker_id,
                    "task_id": str(task_lease.task_id),
                    "kind": task_lease.kind,
                    "lease_no": task_lease.lease_no,
                    "ms": round((time.monotonic() - started) * 1000),
                },
            )
        except TaskStopped:
            # 区分主动取消与租约被接管：仅当 cancel_requested_at 有值时才落 cancelled 终态
            try:
                finalized = task_lease.finalize_cancelled()
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "worker_finalize_cancel_failed",
                    extra={
                        "worker_id": self.worker_id,
                        "task_id": str(task_lease.task_id),
                        "error_type": type(exc).__name__,
                    },
                )
                finalized = False
            log.info(
                "worker_task_stopped",
                extra={
                    "worker_id": self.worker_id,
                    "task_id": str(task_lease.task_id),
                    "lease_no": task_lease.lease_no,
                    "cancelled": finalized,
                },
            )
        except Problem as exc:
            log.warning(
                "worker_task_problem",
                extra={
                    "worker_id": self.worker_id,
                    "task_id": str(task_lease.task_id),
                    "kind": task_lease.kind,
                    "code": exc.code,
                    "attempt": task_lease.attempt,
                    "retryable": exc.retryable,
                },
            )
            try:
                if exc.retryable and task_lease.attempt < lease.MAX_ATTEMPTS:
                    task_lease.requeue(error_code=exc.code)
                else:
                    task_lease.fail(exc.code)
            except TaskStopped:
                pass
        except Exception as exc:  # noqa: BLE001
            log.exception(
                "worker_task_error",
                extra={
                    "worker_id": self.worker_id,
                    "task_id": str(task_lease.task_id),
                    "kind": task_lease.kind,
                    "attempt": task_lease.attempt,
                    "error_type": type(exc).__name__,
                },
            )
            try:
                if task_lease.attempt < lease.MAX_ATTEMPTS:
                    task_lease.requeue(error_code="INTERNAL")
                else:
                    task_lease.fail("INTERNAL")
            except TaskStopped:
                pass
        finally:
            with self._lock:
                self._active.pop((task_lease.task_id, task_lease.lease_no), None)
            listener = self._listener
            if listener is not None:
                listener.wake()
            if not connection.in_atomic_block:
                connection.close()

    def _claim_until_full(self, pool: ThreadPoolExecutor) -> int:
        claimed_count = 0
        while not self._stop_event.is_set() and self.running_count < self.max_concurrency:
            exclude = (
                ("file_parse",) if self._active_file_parse_count() >= self.max_file_parse else ()
            )
            task_lease = lease.claim(
                self.worker_id,
                lease_seconds=self.lease_seconds,
                exclude_kinds=exclude,
            )
            if task_lease is None:
                break
            with self._lock:
                fut = pool.submit(self._execute_task, task_lease)
                self._active[(task_lease.task_id, task_lease.lease_no)] = (task_lease, fut)
            claimed_count += 1
        return claimed_count

    def _sweep(self) -> None:
        try:
            lease.cancel_expired_requested_tasks()
            lease.fail_exhausted_tasks()
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "worker_sweep_failed",
                extra={"worker_id": self.worker_id, "error_type": type(exc).__name__},
            )

    def _prepare(self) -> None:
        bootstrap.register_all()
        if self.verify_bootstrap:
            bootstrap.verify()
        if self.register_jobs:
            register_builtin_jobs()

    def run_once(self) -> bool:
        """单次同步领取并执行一个任务（用于定向测试），有领取返回 ``True``。"""
        self._prepare()
        self._sweep()
        task_lease = lease.claim(self.worker_id, lease_seconds=self.lease_seconds)
        if task_lease is None:
            return False
        self._execute_task(task_lease)
        return True

    def run(self) -> None:
        """启动主循环，直到收到停止信号并完成优雅收尾。"""
        self._prepare()
        self._stop_event.clear()
        listener = notify.WorkerListener()
        self._listener = listener
        pool = ThreadPoolExecutor(
            max_workers=self.max_concurrency,
            thread_name_prefix=f"tao-worker-{self.worker_id}",
        )

        now = time.monotonic()
        last_beat = 0.0
        last_renew = now
        last_sweep = 0.0

        log.info(
            "worker_started",
            extra={
                "worker_id": self.worker_id,
                "version": self.version,
                "max_concurrency": self.max_concurrency,
            },
        )
        try:
            while not self._stop_event.is_set():
                close_old_connections()
                self._reap_done()

                now = time.monotonic()
                if now - last_renew >= self.renew_interval_s:
                    self._renew_all()
                    last_renew = now

                if now - last_sweep >= self.poll_interval_s:
                    self._sweep()
                    last_sweep = now

                self._claim_until_full(pool)

                now = time.monotonic()
                if now - last_beat >= self.heartbeat_interval_s:
                    try:
                        lease.beat(self.worker_id, self.version, self.running_count)
                        last_beat = now
                    except Exception as exc:  # noqa: BLE001
                        log.warning(
                            "worker_heartbeat_failed",
                            extra={
                                "worker_id": self.worker_id,
                                "error_type": type(exc).__name__,
                            },
                        )

                if self._stop_event.is_set():
                    break

                next_renew = max(0.01, self.renew_interval_s - (time.monotonic() - last_renew))
                next_beat = max(0.01, self.heartbeat_interval_s - (time.monotonic() - last_beat))
                next_poll = max(0.01, self.poll_interval_s - (time.monotonic() - last_sweep))
                wait_s = min(self.poll_interval_s, next_renew, next_beat, next_poll)
                notes = listener.poll(wait_s)
                if notes:
                    self._handle_notifications(notes)

            # 优雅停机：不再领取新任务，继续为执行中的任务续租直到完成或超限
            deadline = time.monotonic() + self.shutdown_timeout_s
            while self.running_count > 0 and time.monotonic() < deadline:
                self._reap_done()
                if self.running_count == 0:
                    break
                if time.monotonic() - last_renew >= self.renew_interval_s:
                    self._renew_all()
                    last_renew = time.monotonic()
                notes = listener.poll(min(0.2, max(0.01, deadline - time.monotonic())))
                if notes:
                    self._handle_notifications(notes)

            with self._lock:
                remaining = [item for item, _ in self._active.values()]
            for item in remaining:
                item.request_stop()
        finally:
            pool.shutdown(wait=True, cancel_futures=False)
            listener.close()
            self._listener = None
            try:
                lease.mark_idle(self.worker_id)
            except Exception:  # noqa: BLE001
                pass
            if not connection.in_atomic_block:
                connection.close()
            log.info("worker_stopped", extra={"worker_id": self.worker_id})


def run_forever(*, verify_bootstrap: bool = True) -> None:
    """生产入口：安装信号处理器并运行 Worker 主循环。"""
    worker = Worker(verify_bootstrap=verify_bootstrap)
    worker.install_signal_handlers()
    worker.run()
