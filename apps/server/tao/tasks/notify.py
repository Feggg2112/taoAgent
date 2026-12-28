"""PostgreSQL LISTEN/NOTIFY 订阅中心与 Worker 监听器。

Web 进程内所有 SSE 连接共用同一条 ``LISTEN`` 连接，避免每个流占用一条数据库连接；
当没有活跃订阅者时自动关闭连接，确保测试库清理与进程退出不残留连接。
Worker 进程则各自持有一条独立的 ``LISTEN`` 连接，配合轮询兜底保证通知丢失也不漏任务。
"""

from __future__ import annotations

import asyncio
import logging
import select
import socket
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import psycopg
from django.db import connections
from psycopg import sql

from tao.common.db import CHANNEL_AI_SCOPE, CHANNEL_CANCEL, CHANNEL_EVENT, CHANNEL_TASK

log = logging.getLogger("tao.tasks")


def _db_connect_kwargs() -> dict[str, Any]:
    """从当前 Django 默认数据库配置提取 libpq 连接参数（动态兼容测试库名）。"""
    cfg = connections["default"].settings_dict
    kwargs: dict[str, Any] = {
        "dbname": cfg.get("NAME"),
        "user": cfg.get("USER"),
        "password": cfg.get("PASSWORD"),
        "host": cfg.get("HOST"),
        "port": cfg.get("PORT"),
    }
    options = cfg.get("OPTIONS") or {}
    for key in ("sslmode", "connect_timeout", "application_name"):
        if key in options and options[key] is not None:
            kwargs[key] = options[key]
    return {k: v for k, v in kwargs.items() if v not in (None, "")}


def _open_listen_conn(channels: Sequence[str]) -> psycopg.Connection[Any]:
    """打开一条 autocommit 连接并订阅指定频道。"""
    conn = psycopg.connect(**_db_connect_kwargs(), autocommit=True)
    try:
        for ch in channels:
            conn.execute(sql.SQL("LISTEN {}").format(sql.Identifier(ch)))
    except Exception:
        conn.close()
        raise
    return conn


@dataclass(slots=True)
class _AsyncSubscriber:
    """单个异步订阅者，收到通知后通过所在事件循环推入队列。"""

    channels: frozenset[str]
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[tuple[str, str] | None]


class NotificationHub:
    """进程内共享的单连接 PostgreSQL ``LISTEN`` 分发器（供 Web SSE 使用）。

    第一个订阅者进入时惰性建立监听线程；最后一个订阅者离开后立即唤醒并关闭连接。
    """

    def __init__(self, channels: Iterable[str] = (CHANNEL_EVENT, CHANNEL_CANCEL)) -> None:
        self._channels = tuple(dict.fromkeys(channels))
        self._lock = threading.Lock()
        self._subscribers: dict[int, _AsyncSubscriber] = {}
        self._next_id = 1
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop_event = threading.Event()
        self._wake_r: socket.socket | None = None
        self._wake_w: socket.socket | None = None

    def _ensure_sockets(self) -> None:
        if self._wake_r is None:
            self._wake_r, self._wake_w = socket.socketpair()
            self._wake_r.setblocking(False)
            self._wake_w.setblocking(False)

    def _wake_thread(self) -> None:
        w = self._wake_w
        if w is not None:
            try:
                w.send(b"x")
            except OSError:
                pass

    def _drain_sockets(self) -> None:
        r = self._wake_r
        if r is None:
            return
        while True:
            try:
                if not r.recv(1024):
                    break
            except BlockingIOError:
                break
            except OSError:
                break

    def _close_sockets(self) -> None:
        for fd_attr in ("_wake_r", "_wake_w"):
            fd = getattr(self, fd_attr)
            if fd is not None:
                setattr(self, fd_attr, None)
                try:
                    fd.close()
                except OSError:
                    pass

    def subscribe(
        self,
        *,
        channels: Iterable[str] = (CHANNEL_EVENT, CHANNEL_CANCEL),
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> tuple[int, asyncio.Queue[tuple[str, str] | None]]:
        """登记一个异步订阅者并确保监听连接已就绪。

        Returns:
            ``(订阅编号, 异步队列)``；队列元素为 ``(channel, payload)``，
            重连唤醒时推送 ``None`` 提示订阅者主动补读数据库。
        """
        target_loop = loop or asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, str] | None] = asyncio.Queue(maxsize=256)
        wanted = frozenset(channels)

        with self._lock:
            sub_id = self._next_id
            self._next_id += 1
            self._subscribers[sub_id] = _AsyncSubscriber(
                channels=wanted, loop=target_loop, queue=queue
            )
            if self._thread is None or not self._thread.is_alive():
                self._stop_event.clear()
                self._ready.clear()
                self._ensure_sockets()
                self._thread = threading.Thread(
                    target=self._run_loop, name="tao-pg-listen-hub", daemon=True
                )
                self._thread.start()
            ready_ev = self._ready

        # 等待 LISTEN 生效后再返回，防止订阅与首次读库之间漏掉通知
        ready_ev.wait(timeout=2.0)
        return sub_id, queue

    def unsubscribe(self, sub_id: int) -> None:
        """注销订阅者；若已无活跃订阅者则关闭底层 ``LISTEN`` 连接。"""
        thread_to_join: threading.Thread | None = None
        with self._lock:
            self._subscribers.pop(sub_id, None)
            if not self._subscribers and self._thread is not None:
                self._stop_event.set()
                self._wake_thread()
                thread_to_join = self._thread
                self._thread = None
        if thread_to_join is not None and thread_to_join is not threading.current_thread():
            thread_to_join.join(timeout=2.0)

    def stop(self) -> None:
        """主动停止监听线程并清空所有订阅（用于进程关闭或测试清理）。"""
        with self._lock:
            self._subscribers.clear()
            self._stop_event.set()
            self._wake_thread()
            thread_to_join = self._thread
            self._thread = None
        if thread_to_join is not None and thread_to_join is not threading.current_thread():
            thread_to_join.join(timeout=2.0)

    def _broadcast(self, item: tuple[str, str] | None) -> None:
        with self._lock:
            subs = list(self._subscribers.items())
        stale: list[int] = []
        for sub_id, sub in subs:
            if item is not None and item[0] not in sub.channels:
                continue
            if sub.loop.is_closed():
                stale.append(sub_id)
                continue
            try:
                sub.loop.call_soon_threadsafe(_put_drop_oldest, sub.queue, item)
            except RuntimeError:
                stale.append(sub_id)
        if stale:
            with self._lock:
                for sub_id in stale:
                    self._subscribers.pop(sub_id, None)

    def _run_loop(self) -> None:
        reconnecting = False
        try:
            while not self._stop_event.is_set():
                conn: psycopg.Connection[Any] | None = None
                try:
                    conn = _open_listen_conn(self._channels)
                    self._ready.set()
                    if reconnecting:
                        # 断线重连后唤醒全部订阅者从数据库补读，防止丢事件
                        self._broadcast(None)
                        reconnecting = False
                    while not self._stop_event.is_set():
                        wake_r = self._wake_r
                        watch = [conn.fileno()] + ([wake_r] if wake_r is not None else [])
                        ready_fds, _, _ = select.select(watch, [], [], 1.0)
                        if wake_r is not None and wake_r in ready_fds:
                            self._drain_sockets()
                            if self._stop_event.is_set():
                                break
                        if conn.fileno() in ready_fds:
                            for note in conn.notifies(timeout=0):
                                self._broadcast((note.channel, note.payload))
                except Exception as exc:  # noqa: BLE001
                    self._ready.set()
                    if self._stop_event.is_set():
                        break
                    reconnecting = True
                    log.warning(
                        "pg_listen_hub_error",
                        extra={"error_type": type(exc).__name__},
                    )
                    self._stop_event.wait(timeout=1.0)
                finally:
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:  # noqa: BLE001
                            pass
        finally:
            self._ready.set()
            self._close_sockets()


def _put_drop_oldest(
    queue: asyncio.Queue[tuple[str, str] | None], item: tuple[str, str] | None
) -> None:
    """队列满时丢弃最旧唤醒信号（SSE 始终按数据库序号补读，不会漏事件）。"""
    if queue.full():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
    try:
        queue.put_nowait(item)
    except asyncio.QueueFull:
        pass


class WorkerListener:
    """Worker 主循环使用的同步 ``LISTEN`` 监听器，监听任务、取消与 AI 授权收紧频道。"""

    def __init__(
        self,
        channels: Iterable[str] = (CHANNEL_TASK, CHANNEL_CANCEL, CHANNEL_AI_SCOPE),
    ) -> None:
        self._channels = tuple(dict.fromkeys(channels))
        self._conn: psycopg.Connection[Any] | None = None
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)
        self._wake_w.setblocking(False)
        self._closed = False

    def _ensure_conn(self) -> psycopg.Connection[Any] | None:
        if self._closed:
            return None
        if self._conn is not None and not self._conn.closed:
            return self._conn
        try:
            self._conn = _open_listen_conn(self._channels)
            return self._conn
        except Exception as exc:  # noqa: BLE001
            log.warning("worker_listen_connect_failed", extra={"error_type": type(exc).__name__})
            self._conn = None
            return None

    def poll(self, timeout_s: float) -> list[tuple[str, str]]:
        """最多等待 ``timeout_s`` 秒，返回收到的全部 ``(channel, payload)``。"""
        if self._closed:
            return []
        conn = self._ensure_conn()
        if conn is None:
            select.select([self._wake_r], [], [], max(0.0, timeout_s))
            self._drain_wake()
            return []
        try:
            ready_fds, _, _ = select.select(
                [conn.fileno(), self._wake_r], [], [], max(0.0, timeout_s)
            )
            if self._wake_r in ready_fds:
                self._drain_wake()
            out: list[tuple[str, str]] = []
            if conn.fileno() in ready_fds:
                for note in conn.notifies(timeout=0):
                    out.append((note.channel, note.payload))
            return out
        except Exception as exc:  # noqa: BLE001
            log.warning("worker_listen_poll_failed", extra={"error_type": type(exc).__name__})
            self._drop_conn()
            return []

    def wake(self) -> None:
        """从其他线程或信号处理器立即唤醒正在阻塞的 ``poll``。"""
        if not self._closed:
            try:
                self._wake_w.send(b"x")
            except OSError:
                pass

    def _drain_wake(self) -> None:
        while True:
            try:
                if not self._wake_r.recv(1024):
                    break
            except BlockingIOError:
                break
            except OSError:
                break

    def _drop_conn(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass
            self._conn = None

    def close(self) -> None:
        """关闭数据库连接与唤醒套接字。"""
        if self._closed:
            return
        self._closed = True
        self._drop_conn()
        for fd in (self._wake_r, self._wake_w):
            try:
                fd.close()
            except OSError:
                pass


#: 进程内共用的 SSE 通知中心，所有 SSE 流共享同一条 LISTEN 连接
hub = NotificationHub()
