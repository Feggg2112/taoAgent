"""任务队列、租约并发、会话首发、事件流、跨模块钩子与 Worker 主循环测试。

使用真实 PostgreSQL 数据库（``RealDbTestCase``），验证：
1. 200 任务 + 2 并发 Worker + 中途租约过期接管：无重复完成、无遗漏，旧租约写入被 ``lease_no`` 拒绝；
2. 优先级、重试退避、``RETRY_EXHAUSTED``、``file_parse`` 并发上限与优雅停机；
3. ``cancel``（含重复取消 200、终态 409 ``TASK_ALREADY_FINISHED``、执行中取消与草稿重核标记）、``retry``；
4. ``append_event`` 递增顺序与租约防污染、SSE 从头重放/204/心跳/单用户 5 连接上限/停用与改密断流；
5. ``POST /boards`` 并发首发去重、管理会话、模型设置、后续消息、追问回答、问题排除与口径确认路由；
6. ``conversations.hooks`` 三个同事务事件联动（``BoardArchived`` / ``CatalogDecided`` / ``SourceDataChanged``）；
7. ``worker.jobs.introspect`` 结构读取与业务标识/关系识别闭环。
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from unittest import mock
from uuid import UUID, uuid4

from asgiref.sync import sync_to_async
from django.db import connection
from django.db.models import F
from django.test import AsyncClient, Client
from django.utils import timezone

from tao.accounts.models import UserAccount
from tao.aiconfig.models import ModelEntry, ModelProvider
from tao.boards import service as boards_service
from tao.boards.models import Board, BoardDraft, CaliberConfirmation
from tao.catalog import structure as catalog_structure
from tao.catalog.models import (
    BusinessKey,
    BusinessKeyConfirmation,
    CatalogField,
    CatalogTable,
    Relation,
    SourceGrant,
)
from tao.common.db import atomic, execute
from tao.common.errors import Problem
from tao.common.events import BoardArchived, CatalogDecided, SourceDataChanged, emit
from tao.common.ids import decode_id, encode_id
from tao.common.passwords import hash_password
from tao.conversations import hooks as conv_hooks
from tao.conversations import stream as conv_stream
from tao.conversations.models import (
    AdminRequest,
    Clarification,
    Conversation,
    Message,
    QuestionItem,
)
from tao.query import service as query_service
from tao.query.types import KeyStats, MatchStats
from tao.sources.models import DataSource, StructureRevision
from tao.sources.structure import RawField, RawForeignKey, RawStructure, RawTable
from tao.tasks import lease as task_lease
from tao.tasks import notify as task_notify
from tao.tasks import registry as task_registry
from tao.tasks import service as tasks_service
from tao.tasks.lease import TaskLease, TaskStopped
from tao.tasks.models import Task, TaskEvent, WorkerHeartbeat
from tao.worker.jobs import introspect as introspect_job
from tao.worker.loop import Worker
from tests.support import RealDbTestCase, in_threads

API = "/api/v1"
PASSWORD = "Harbor2026x"
DIGEST = hash_password(PASSWORD)


def _make_user(login_name: str, *, role: str = "member", **extra) -> UserAccount:
    extra.setdefault("display_name", login_name)
    time.sleep(0.002)
    return UserAccount.objects.create(
        login_name=login_name, password_hash=DIGEST, role=role, **extra
    )


def _send(client: Client, method: str, path: str, body=None, **headers):
    return getattr(client, method)(
        API + path,
        **({"data": body} if body is not None else {}),
        content_type="application/json",
        headers={"X-Real-IP": "10.0.0.1", **headers},
    )


def _login(client: Client, login_name: str) -> None:
    resp = _send(client, "post", "/session", {"login_name": login_name, "password": PASSWORD})
    assert resp.status_code == 200, resp.content


async def _read_chunk(stream_it) -> str:
    """从 Django ``StreamingHttpResponse`` 异步迭代器读取一个文本片段。"""
    piece = await asyncio.wait_for(stream_it.__anext__(), timeout=3.0)
    return piece.decode("utf-8") if isinstance(piece, bytes) else piece


async def _close_async_db() -> None:
    """关闭 asgiref 线程里由 ``sync_to_async`` 打开的测试数据库连接，避免阻塞删库。"""
    await sync_to_async(lambda: connection.close())()


async def _alogin(client: AsyncClient, login_name: str) -> None:
    resp = await client.post(
        API + "/session",
        data=json.dumps({"login_name": login_name, "password": PASSWORD}),
        content_type="application/json",
        headers={"X-Real-IP": "10.0.0.1"},
    )
    assert resp.status_code == 200, resp.content


def _sales_raw(*, schema: str = "sales") -> RawStructure:
    """标准双表销售结构（orders + payments）。"""
    return RawStructure(
        tables=(
            RawTable(
                schema=schema,
                name="orders",
                display_name="订单",
                primary_key=("id",),
                fields=(
                    RawField("id", "integer", "bigint", nullable=False),
                    RawField("region", "text", "varchar(32)", nullable=False),
                    RawField("amount", "decimal", "numeric(12,2)", precision=12, scale=2),
                ),
            ),
            RawTable(
                schema=schema,
                name="payments",
                display_name="支付",
                primary_key=("id",),
                foreign_keys=(
                    RawForeignKey(
                        columns=("order_id",),
                        target_schema=schema,
                        target_table="orders",
                        target_columns=("id",),
                    ),
                ),
                fields=(
                    RawField("id", "integer", "bigint", nullable=False),
                    RawField("order_id", "integer", "bigint", nullable=False),
                    RawField("paid_amount", "decimal", "numeric(12,2)", precision=12, scale=2),
                ),
            ),
        )
    )


def _make_active_source(
    admin: UserAccount,
    name: str,
    *,
    grant_to: list[UserAccount] | None = None,
    ai_visible: bool = False,
    status: str = "active",
    scope: str = "platform",
    owner: UserAccount | None = None,
) -> DataSource:
    """创建带完整已发布结构的数据源，并按需授权与配置 AI 范围。"""
    source = DataSource.objects.create(
        name=name,
        kind="postgresql" if scope == "platform" else "csv",
        scope=scope,
        owner_id=owner.id if owner is not None else None,
        status="draft",
        created_id=admin.id,
    )
    catalog_structure.register(source.id, _sales_raw())
    DataSource.objects.filter(id=source.id).update(status=status)
    if ai_visible:
        CatalogTable.objects.filter(source_id=source.id).update(is_open=True, ai_visible=True)
        CatalogField.objects.filter(table__source_id=source.id).update(
            is_open=True, ai_visible=True
        )
    for user in grant_to or []:
        SourceGrant.objects.create(source_id=source.id, user_id=user.id, granted_id=admin.id)
    return DataSource.objects.get(id=source.id)


def _make_model(
    admin: UserAccount,
    *,
    name: str = "gpt-test",
    is_enabled: bool = True,
    is_default: bool = True,
    provider_enabled: bool = True,
    reasoning_levels: list[str] | None = None,
) -> ModelEntry:
    provider = ModelProvider.objects.create(
        name=f"prov-{name}-{uuid4().hex[:6]}",
        protocol="openai_compatible",
        base_url="https://api.example.com/v1",
        is_enabled=provider_enabled,
        created_id=admin.id,
    )
    return ModelEntry.objects.create(
        provider_id=provider.id,
        model_name=name,
        display_name=f"Model {name}",
        is_enabled=is_enabled,
        is_default=is_default,
        reasoning_levels=reasoning_levels
        if reasoning_levels is not None
        else ["off", "low", "high"],
        chat_check="passed",
        tools_check="passed",
        structured_check="passed",
    )


class TaskLeaseAndConcurrencyTests(RealDbTestCase):
    """任务队列优先级、200 任务并发压力 + 租约过期接管、退避重试与优雅停机测试。"""

    def setUp(self) -> None:
        super().setUp()
        self._saved_handlers = dict(task_registry._handlers)
        conv_hooks.register()

    def tearDown(self) -> None:
        task_registry._handlers.clear()
        task_registry._handlers.update(self._saved_handlers)
        task_notify.hub.stop()
        super().tearDown()

    def test_priority_order_conversation_before_parse(self):
        admin = _make_user("prio_admin", role="admin")
        member = _make_user("prio_member")
        source = _make_active_source(admin, "prio_src", grant_to=[member])
        board = Board.objects.create(owner_id=member.id, source_id=source.id, title="测试看板")
        conv = Conversation.objects.create(
            kind="business", board_id=board.id, source_id=source.id, owner_id=member.id
        )

        # 先入队低优先级解析，再入队模型检测，最后入队高优先级对话
        t_introspect = tasks_service.enqueue(
            "introspect", created_by=admin.id, source_id=source.id, input={"action": "structure"}
        )
        t_probe = tasks_service.enqueue(
            "model_probe", created_by=admin.id, input={"action": "check"}
        )
        t_conv = tasks_service.enqueue(
            "business_turn", created_by=member.id, conversation_id=conv.id, source_id=source.id
        )

        c1 = task_lease.claim("w-prio")
        c2 = task_lease.claim("w-prio")
        c3 = task_lease.claim("w-prio")
        self.assertIsNotNone(c1)
        self.assertIsNotNone(c2)
        self.assertIsNotNone(c3)
        assert c1 and c2 and c3
        self.assertEqual(
            [c1.task_id, c2.task_id, c3.task_id], [t_conv.id, t_probe.id, t_introspect.id]
        )

    def test_200_tasks_two_workers_with_midflight_lease_takeover(self):
        """200 个任务、2 个并发 Worker 线程并模拟中途租约过期接管：无重复完成、无遗漏、旧租约写入被拒。"""
        admin = _make_user("stress_admin", role="admin")
        total = 200
        # 挑选 6 个任务在第 1 次领取时模拟卡死并触发租约过期接管（2 Worker × 4 线程 = 8 槽，恒留 >= 2 槽接管）
        stall_seqs = frozenset({0, 35, 70, 105, 140, 175})

        lock = threading.Lock()
        stalled_events: dict[int, threading.Event] = {s: threading.Event() for s in stall_seqs}
        stale_rejected_count = 0
        finish_commits: dict[UUID, list[tuple[str, int]]] = {}
        handler_calls_per_task: dict[UUID, int] = {}

        def stress_handler(run: TaskLease):
            nonlocal stale_rejected_count
            seq = int(run.input["seq"])
            with lock:
                handler_calls_per_task[run.task_id] = handler_calls_per_task.get(run.task_id, 0) + 1

            if seq in stall_seqs and run.attempt == 1:
                # 模拟旧 Worker 卡死：强制令该租约在库中立即过期，等待另一 Worker 接管并完成
                execute(
                    "UPDATE task SET lease_expires_at = now() - interval '2 seconds'"
                    " WHERE id = %s AND lease_no = %s",
                    [run.task_id, run.lease_no],
                )
                # 等待接管者完成（最多 10 秒）
                taken_over = stalled_events[seq].wait(timeout=10.0)
                assert taken_over, f"任务 seq={seq} 未被另一 Worker 接管"

                # 旧租约（lease_no=1）尝试更新阶段与写入完成，必须全部被 lease_no 拒绝并抛 TaskStopped
                with self.assertRaises(TaskStopped):
                    run.stage("stale_stage")
                with self.assertRaises(TaskStopped):
                    run.finish({"seq": seq, "stale": True})
                with lock:
                    stale_rejected_count += 1
                raise TaskStopped("模拟旧租约已被接管")

            # 正常执行并在完成后记录唯一一次落库成功的 (worker_id, lease_no)
            run.stage("working")
            payload = {"seq": seq, "worker": run.lease_owner, "lease_no": run.lease_no}
            run.finish(payload)
            with lock:
                finish_commits.setdefault(run.task_id, []).append((run.lease_owner, run.lease_no))
            if seq in stall_seqs:
                stalled_events[seq].set()
            return payload

        task_registry.register("model_probe", stress_handler)

        task_ids: list[UUID] = []
        with atomic():
            for i in range(total):
                t = tasks_service.enqueue("model_probe", created_by=admin.id, input={"seq": i})
                task_ids.append(t.id)

        # 关闭自动续租过频（renew_interval_s 设大于测试时长），确保卡死任务的模拟过期不会被旧 Worker 续活
        w1 = Worker(
            worker_id="worker-stress-1",
            max_concurrency=4,
            lease_seconds=30,
            renew_interval_s=60.0,
            heartbeat_interval_s=0.5,
            poll_interval_s=0.05,
            shutdown_timeout_s=10.0,
            verify_bootstrap=False,
            register_jobs=False,
        )
        w2 = Worker(
            worker_id="worker-stress-2",
            max_concurrency=4,
            lease_seconds=30,
            renew_interval_s=60.0,
            heartbeat_interval_s=0.5,
            poll_interval_s=0.05,
            shutdown_timeout_s=10.0,
            verify_bootstrap=False,
            register_jobs=False,
        )

        t1 = threading.Thread(target=w1.run, name="test-w1")
        t2 = threading.Thread(target=w2.run, name="test-w2")
        t1.start()
        t2.start()

        try:
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline:
                done = Task.objects.filter(id__in=task_ids, status="finished").count()
                if done == total and stale_rejected_count == len(stall_seqs):
                    break
                time.sleep(0.05)
        finally:
            w1.request_stop()
            w2.request_stop()
            t1.join(timeout=15.0)
            t2.join(timeout=15.0)

        self.assertFalse(t1.is_alive())
        self.assertFalse(t2.is_alive())

        # 核对无遗漏、无重复完成、旧租约写入全部被拒
        all_tasks = list(Task.objects.filter(id__in=task_ids))
        self.assertEqual(len(all_tasks), total)
        self.assertEqual(sum(1 for t in all_tasks if t.status == "finished"), total)
        self.assertEqual(len(finish_commits), total)
        for tid, commits in finish_commits.items():
            self.assertEqual(len(commits), 1, f"任务 {tid} 被重复完成：{commits}")

        # 核对卡死任务确实经历了租约接管（lease_no >= 2）且未被旧租约污染
        self.assertEqual(stale_rejected_count, len(stall_seqs))
        for t in all_tasks:
            seq = int(t.input["seq"])
            assert t.result is not None
            self.assertNotIn("stale", t.result)
            if seq in stall_seqs:
                self.assertGreaterEqual(t.lease_no, 2)
                self.assertGreaterEqual(t.attempt, 2)
                self.assertEqual(t.result["lease_no"], t.lease_no)

        # 两个 Worker 均参与执行且写入心跳
        workers_used = {t.result["worker"] for t in all_tasks if t.result}
        self.assertEqual(workers_used, {"worker-stress-1", "worker-stress-2"})
        beats = set(WorkerHeartbeat.objects.values_list("worker_id", flat=True))
        self.assertTrue({"worker-stress-1", "worker-stress-2"} <= beats)

    def test_retry_backoff_and_exhausted_sweep(self):
        admin = _make_user("retry_admin", role="admin")
        task = tasks_service.enqueue("model_probe", created_by=admin.id, input={"action": "check"})

        # 模拟连续 3 次可重试错误
        for expected_attempt in (1, 2):
            claimed = task_lease.claim("w-backoff")
            self.assertIsNotNone(claimed)
            assert claimed
            self.assertEqual(claimed.attempt, expected_attempt)
            claimed.requeue(error_code="SOURCE_UNAVAILABLE")
            refreshed = Task.objects.get(id=task.id)
            self.assertEqual(refreshed.status, "queued")
            self.assertEqual(refreshed.error_code, "SOURCE_UNAVAILABLE")
            # 退避时间在未来，此时不能立即被领取
            self.assertIsNone(task_lease.claim("w-backoff"))
            # 推进 run_after 模拟退避结束
            execute(
                "UPDATE task SET run_after = now() - interval '1 second' WHERE id = %s", [task.id]
            )

        # 第 3 次领取后模拟崩溃（租约过期），此时 attempt == 3，不再被领取
        c3 = task_lease.claim("w-backoff")
        self.assertIsNotNone(c3)
        assert c3
        self.assertEqual(c3.attempt, 3)
        execute(
            "UPDATE task SET lease_expires_at = now() - interval '1 second' WHERE id = %s",
            [task.id],
        )
        self.assertIsNone(task_lease.claim("w-backoff"))

        # 定时检查把耗尽重试次数的任务标为 RETRY_EXHAUSTED
        exhausted = task_lease.fail_exhausted_tasks()
        self.assertEqual(exhausted, [task.id])
        final = Task.objects.get(id=task.id)
        self.assertEqual(final.status, "failed")
        self.assertEqual(final.error_code, "RETRY_EXHAUSTED")

    def test_file_parse_concurrency_limit_and_graceful_stop(self):
        admin = _make_user("fp_admin", role="admin")
        source = _make_active_source(admin, "fp_src")

        active_fp = 0
        max_seen_fp = 0
        fp_lock = threading.Lock()
        release_fp = threading.Event()
        first_entered = threading.Event()

        def fp_handler(run: TaskLease):
            nonlocal active_fp, max_seen_fp
            with fp_lock:
                active_fp += 1
                max_seen_fp = max(max_seen_fp, active_fp)
                if active_fp == 1:
                    first_entered.set()
            try:
                release_fp.wait(timeout=5.0)
                return {"ok": True}
            finally:
                with fp_lock:
                    active_fp -= 1

        task_registry.register("file_parse", fp_handler)
        t1 = tasks_service.enqueue("file_parse", created_by=admin.id, source_id=source.id)
        t2 = tasks_service.enqueue("file_parse", created_by=admin.id, source_id=source.id)

        worker = Worker(
            worker_id="w-fp",
            max_concurrency=4,
            max_file_parse=1,
            poll_interval_s=0.05,
            heartbeat_interval_s=1.0,
            shutdown_timeout_s=5.0,
            verify_bootstrap=False,
            register_jobs=False,
        )
        wt = threading.Thread(target=worker.run)
        wt.start()
        try:
            self.assertTrue(first_entered.wait(timeout=5.0))
            time.sleep(0.15)
            # 同时运行的 file_parse 严格不超过 1 个
            self.assertEqual(max_seen_fp, 1)
            # 请求优雅停机，再放行第一个任务：第一个完成，第二个不再领取
            worker.request_stop()
            release_fp.set()
        finally:
            release_fp.set()
            worker.request_stop()
            wt.join(timeout=10.0)

        statuses = {
            Task.objects.get(id=t1.id).status,
            Task.objects.get(id=t2.id).status,
        }
        self.assertEqual(max_seen_fp, 1)
        self.assertIn("finished", statuses)
        self.assertEqual(WorkerHeartbeat.objects.get(worker_id="w-fp").running_tasks, 0)

    def test_lease_renew_and_park_preserves_waiting_state(self):
        admin = _make_user("park_admin", role="admin")
        alice = _make_user("park_alice")
        source = _make_active_source(admin, "park_src", grant_to=[alice], ai_visible=True)
        board = Board.objects.create(owner_id=alice.id, source_id=source.id, title="挂起看板")
        conv = Conversation.objects.create(
            kind="business", board_id=board.id, source_id=source.id, owner_id=alice.id
        )
        task = tasks_service.enqueue(
            "business_turn", created_by=alice.id, conversation_id=conv.id, source_id=source.id
        )

        def park_handler(run: TaskLease):
            self.assertTrue(run.renew(lease_seconds=45))
            run.stage("clarifying")
            run.park("waiting_user", stage="clarifying")
            return None

        task_registry.register("business_turn", park_handler)
        worker = Worker(worker_id="w-park", verify_bootstrap=False, register_jobs=False)
        self.assertTrue(worker.run_once())

        refreshed = Task.objects.get(id=task.id)
        self.assertEqual(refreshed.status, "waiting_user")
        self.assertEqual(refreshed.stage, "clarifying")
        self.assertEqual(refreshed.attempt, 0)
        self.assertIsNone(refreshed.lease_owner)
        self.assertIsNone(refreshed.finished_at)


class TaskLifecycleApiTests(RealDbTestCase):
    """任务查询、取消（排队/等待/执行中/重复/终态）、重试、事件追加与越权隔离测试。"""

    def setUp(self) -> None:
        super().setUp()
        self._saved_handlers = dict(task_registry._handlers)
        conv_hooks.register()

    def tearDown(self) -> None:
        task_registry._handlers.clear()
        task_registry._handlers.update(self._saved_handlers)
        super().tearDown()

    def test_cancel_queued_waiting_idempotent_and_terminal_409(self):
        admin = _make_user("cancel_admin", role="admin")
        alice = _make_user("cancel_alice")
        _make_user("cancel_bob")
        source = _make_active_source(admin, "cancel_src", grant_to=[alice], ai_visible=True)
        table = CatalogTable.objects.filter(source_id=source.id).first()
        assert table is not None

        client_a = Client()
        _login(client_a, "cancel_alice")
        client_b = Client()
        _login(client_b, "cancel_bob")

        # 首发创建看板与 queued 任务
        resp = _send(
            client_a,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", source.id),
                "client_message_id": str(uuid4()),
                "text": "本月各区销售额是多少",
            },
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        created = resp.json()
        board_id = decode_id("board", created["board_id"])
        conv_id = decode_id("conversation", created["conversation_id"])
        msg_id = decode_id("message", created["message_id"])
        task_id = decode_id("task", created["task_id"])

        # 模拟任务已挂起，产生问题、追问、管理员待办和流式助手消息
        Task.objects.filter(id=task_id).update(status="waiting_user", stage="clarifying")
        q = QuestionItem.objects.create(
            conversation_id=conv_id,
            message_id=msg_id,
            position=1,
            original_text="本月各区销售额是多少",
            status="waiting_user",
        )
        clar = Clarification.objects.create(
            conversation_id=conv_id,
            task_id=task_id,
            tool_call_id="call_1",
            question_ids=[q.id],
            kind="choice",
            prompt="口径？",
            options=[{"id": "op_1", "label": "实收", "lines": []}],
        )
        req = AdminRequest.objects.create(
            kind="business_key",
            source_id=source.id,
            task_id=task_id,
            question_ids=[q.id],
            table_id=table.id,
            reason="缺少业务标识",
            requested_id=alice.id,
        )
        assistant_msg = Message.objects.create(
            conversation_id=conv_id,
            seq=2,
            role="assistant",
            task_id=task_id,
            status="streaming",
            parts=[],
        )
        Conversation.objects.filter(id=conv_id).update(next_seq=3)

        # 别人查/取消该任务一律 404
        self.assertEqual(_send(client_b, "get", f"/tasks/{created['task_id']}").status_code, 404)
        self.assertEqual(
            _send(client_b, "post", f"/tasks/{created['task_id']}/cancel").status_code, 404
        )

        # 取消等待中的任务 -> 直接落 cancelled 并同步作废关联对象
        c_resp = _send(client_a, "post", f"/tasks/{created['task_id']}/cancel")
        self.assertEqual(c_resp.status_code, 200, c_resp.content)
        self.assertEqual(c_resp.json()["status"], "cancelled")
        self.assertIsNotNone(c_resp.json()["finished_at"])

        self.assertEqual(QuestionItem.objects.get(id=q.id).status, "terminated")
        self.assertEqual(QuestionItem.objects.get(id=q.id).status_reason, "TASK_CANCELLED")
        self.assertEqual(Clarification.objects.get(id=clar.id).status, "cancelled")
        self.assertEqual(AdminRequest.objects.get(id=req.id).status, "withdrawn")
        self.assertIsNotNone(BoardDraft.objects.get(board_id=board_id).recheck_since)
        self.assertEqual(Message.objects.get(id=assistant_msg.id).status, "aborted")
        ev_types = list(
            TaskEvent.objects.filter(message_id=assistant_msg.id)
            .order_by("seq")
            .values_list("chunk__type", flat=True)
        )
        self.assertEqual(ev_types, ["data-task", "abort"])

        # 重复取消仍返回 200
        c_again = _send(client_a, "post", f"/tasks/{created['task_id']}/cancel")
        self.assertEqual(c_again.status_code, 200)
        self.assertEqual(c_again.json()["status"], "cancelled")

        # 已完成 / 已失败任务取消返回 409 TASK_ALREADY_FINISHED 且 details.status 为终态
        for terminal in ("finished", "failed"):
            t_done = tasks_service.enqueue(
                "business_turn", created_by=alice.id, conversation_id=conv_id, source_id=source.id
            )
            Task.objects.filter(id=t_done.id).update(status=terminal, finished_at=timezone.now())
            bad = _send(client_a, "post", f"/tasks/{encode_id('task', t_done.id)}/cancel")
            self.assertEqual(bad.status_code, 409)
            self.assertEqual(bad.json()["code"], "TASK_ALREADY_FINISHED")
            self.assertEqual(bad.json()["details"]["status"], terminal)

    def test_cancel_running_task_notifies_worker_and_finalizes(self):
        admin = _make_user("run_cancel_admin", role="admin")
        started = threading.Event()

        def slow_handler(run: TaskLease):
            started.set()
            for _ in range(100):
                run.check()
                time.sleep(0.02)
            return {"done": True}

        task_registry.register("model_probe", slow_handler)
        task = tasks_service.enqueue("model_probe", created_by=admin.id, input={"action": "check"})

        worker = Worker(
            worker_id="w-cancel",
            max_concurrency=2,
            poll_interval_s=0.05,
            renew_interval_s=0.2,
            heartbeat_interval_s=1.0,
            verify_bootstrap=False,
            register_jobs=False,
        )
        wt = threading.Thread(target=worker.run)
        wt.start()
        try:
            self.assertTrue(started.wait(timeout=5.0))
            client = Client()
            _login(client, "run_cancel_admin")
            resp = _send(client, "post", f"/tasks/{encode_id('task', task.id)}/cancel")
            self.assertEqual(resp.status_code, 200)
            self.assertIsNotNone(resp.json()["cancel_requested_at"])

            # 等待 Worker 收到通知并落 cancelled 终态
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if Task.objects.get(id=task.id).status == "cancelled":
                    break
                time.sleep(0.02)
            self.assertEqual(Task.objects.get(id=task.id).status, "cancelled")
        finally:
            worker.request_stop()
            wt.join(timeout=10.0)

    def test_retry_failed_task_and_state_conflict(self):
        admin = _make_user("rt_admin", role="admin")
        alice = _make_user("rt_alice")
        source = _make_active_source(admin, "rt_src", grant_to=[alice], ai_visible=True)

        client = Client()
        _login(client, "rt_alice")
        resp = _send(
            client,
            "post",
            "/boards",
            {
                "source_id": encode_id("source", source.id),
                "client_message_id": str(uuid4()),
                "text": "查一下销售额",
            },
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        conv_id = decode_id("conversation", data["conversation_id"])
        task_id = decode_id("task", data["task_id"])

        # 非 failed 状态不能重试
        r_bad = _send(client, "post", f"/tasks/{data['task_id']}/retry")
        self.assertEqual(r_bad.status_code, 409)
        self.assertEqual(r_bad.json()["code"], "STATE_CONFLICT")

        # 置为 failed(attempt=3) 后重试 -> 202, status=queued, attempt=0
        Task.objects.filter(id=task_id).update(
            status="failed", attempt=3, error_code="MODEL_UNAVAILABLE", finished_at=timezone.now()
        )
        r_ok = _send(client, "post", f"/tasks/{data['task_id']}/retry")
        self.assertEqual(r_ok.status_code, 202, r_ok.content)
        self.assertEqual(r_ok.json()["status"], "queued")
        self.assertIsNone(r_ok.json()["error_code"])
        self.assertEqual(Task.objects.get(id=task_id).attempt, 0)

        # 若会话已有另一个活动任务，再重试旧失败任务返回 409 STATE_CONFLICT
        t_failed = Task.objects.create(
            kind="business_turn",
            conversation_id=conv_id,
            source_id=source.id,
            created_id=alice.id,
            status="failed",
            attempt=3,
            error_code="MODEL_UNAVAILABLE",
            finished_at=timezone.now(),
        )
        r_conflict = _send(client, "post", f"/tasks/{encode_id('task', t_failed.id)}/retry")
        self.assertEqual(r_conflict.status_code, 409)
        self.assertEqual(r_conflict.json()["code"], "STATE_CONFLICT")

    def test_append_event_sequence_and_stale_lease_rejected(self):
        admin = _make_user("ev_admin", role="admin")
        alice = _make_user("ev_alice")
        source = _make_active_source(admin, "ev_src", grant_to=[alice], ai_visible=True)
        board = Board.objects.create(owner_id=alice.id, source_id=source.id, title="流测试")
        conv = Conversation.objects.create(
            kind="business", board_id=board.id, source_id=source.id, owner_id=alice.id
        )
        task = tasks_service.enqueue(
            "business_turn", created_by=alice.id, conversation_id=conv.id, source_id=source.id
        )
        msg = Message.objects.create(
            conversation_id=conv.id,
            seq=1,
            role="assistant",
            task_id=task.id,
            status="streaming",
            parts=[],
        )

        lease1 = task_lease.claim("w-ev-1")
        assert lease1 is not None
        with lease1.activate():
            s1 = tasks_service.append_event(
                task.id, msg.id, {"type": "start", "messageId": encode_id("message", msg.id)}
            )
            s2 = tasks_service.append_event(task.id, msg.id, {"type": "text-start", "id": "t1"})
        self.assertEqual((s1, s2), (1, 2))

        # 模拟租约过期并被 w-ev-2 接管
        execute(
            "UPDATE task SET lease_expires_at = now() - interval '2 seconds' WHERE id = %s",
            [task.id],
        )
        lease2 = task_lease.claim("w-ev-2")
        assert lease2 is not None
        self.assertEqual(lease2.lease_no, 2)

        # 旧租约写入事件必须被拒且不增加事件行
        with lease1.activate(), self.assertRaises(TaskStopped):
            tasks_service.append_event(
                task.id, msg.id, {"type": "text-delta", "id": "t1", "delta": "stale"}
            )
        self.assertEqual(TaskEvent.objects.filter(message_id=msg.id).count(), 2)

        # 新租约可以继续递增序号写入
        s3 = lease2.append_event(msg.id, {"type": "text-delta", "id": "t1", "delta": "ok"})
        self.assertEqual(s3, 3)


class ConversationStreamTests(RealDbTestCase):
    """SSE 事件流测试：204、从头重放+实时推送、心跳、5 连接上限与账号停用/改密断流。"""

    def setUp(self) -> None:
        super().setUp()
        conv_stream.reset_slots()
        conv_hooks.register()

    def tearDown(self) -> None:
        conv_stream.reset_slots()
        task_notify.hub.stop()
        super().tearDown()

    def _setup_streaming_conv(self, login_name: str):
        admin = _make_user(f"adm_{login_name}", role="admin")
        user = _make_user(login_name)
        source = _make_active_source(admin, f"src_{login_name}", grant_to=[user], ai_visible=True)
        board = Board.objects.create(owner_id=user.id, source_id=source.id, title="SSE 看板")
        conv = Conversation.objects.create(
            kind="business", board_id=board.id, source_id=source.id, owner_id=user.id, next_seq=2
        )
        task = tasks_service.enqueue(
            "business_turn", created_by=user.id, conversation_id=conv.id, source_id=source.id
        )
        Task.objects.filter(id=task.id).update(status="running", lease_no=1, lease_owner="w-sse")
        msg = Message.objects.create(
            conversation_id=conv.id,
            seq=1,
            role="assistant",
            task_id=task.id,
            status="streaming",
            parts=[],
        )
        return user, conv, task, msg

    def test_sse_204_when_no_active_reply(self):
        async def _run():
            try:
                admin = await sync_to_async(_make_user)("sse204_admin", role="admin")
                user = await sync_to_async(_make_user)("sse204_user")
                source = await sync_to_async(_make_active_source)(
                    admin, "sse204_src", grant_to=[user], ai_visible=True
                )
                board = await sync_to_async(Board.objects.create)(
                    owner_id=user.id, source_id=source.id, title="空闲看板"
                )
                conv = await sync_to_async(Conversation.objects.create)(
                    kind="business", board_id=board.id, source_id=source.id, owner_id=user.id
                )
                client = AsyncClient()
                await _alogin(client, "sse204_user")
                resp = await client.get(
                    f"{API}/conversations/{encode_id('conversation', conv.id)}/stream"
                )
                self.assertEqual(resp.status_code, 204)
            finally:
                await _close_async_db()

        asyncio.run(_run())

    def test_sse_replay_live_events_and_headers(self):
        async def _run():
            resp = None
            stream_it = None
            try:
                user, conv, task, msg = await sync_to_async(self._setup_streaming_conv)(
                    "sse_replay"
                )
                msg_ref = encode_id("message", msg.id)
                conv_ref = encode_id("conversation", conv.id)

                # 连接前先写入第 1、2 条事件，验证连接后从第 1 条重放
                await sync_to_async(tasks_service.append_event)(
                    task.id, msg.id, {"type": "start", "messageId": msg_ref}
                )
                await sync_to_async(tasks_service.append_event)(
                    task.id, msg.id, {"type": "text-start", "id": "t1"}
                )

                client = AsyncClient()
                await _alogin(client, "sse_replay")
                resp = await client.get(f"{API}/conversations/{conv_ref}/stream")
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp["Content-Type"], "text/event-stream")
                self.assertEqual(resp["Cache-Control"], "no-cache")
                self.assertEqual(resp["X-Accel-Buffering"], "no")
                self.assertEqual(resp["x-vercel-ai-ui-message-stream"], "v1")

                chunks: list[str] = []
                stream_it = resp.streaming_content.__aiter__()
                # 先读出重放的两条事件
                chunks.append(await _read_chunk(stream_it))
                chunks.append(await _read_chunk(stream_it))
                self.assertIn(f"id: {msg_ref}:1", chunks[0])
                self.assertIn(f"id: {msg_ref}:2", chunks[1])

                # 实时追加第 3、4 条事件，通过 PG NOTIFY 立即到达
                await sync_to_async(tasks_service.append_event)(
                    task.id, msg.id, {"type": "text-delta", "id": "t1", "delta": "你好"}
                )
                await sync_to_async(tasks_service.append_event)(task.id, msg.id, {"type": "finish"})

                while True:
                    try:
                        chunks.append(await _read_chunk(stream_it))
                    except StopAsyncIteration:
                        break
                resp.close()
                resp = None

                joined = "".join(chunks)
                self.assertIn(f"id: {msg_ref}:3", joined)
                self.assertIn('"delta":"你好"', joined)
                self.assertIn(f"id: {msg_ref}:4", joined)
                self.assertIn("data: [DONE]\n\n", joined)
                self.assertEqual(conv_stream.active_stream_count(user.id), 0)
            finally:
                if stream_it is not None:
                    await stream_it.aclose()
                if resp is not None:
                    resp.close()
                await _close_async_db()

        asyncio.run(_run())

    def test_sse_per_user_5_connection_limit(self):
        async def _run():
            opened = []
            try:
                user, conv, task, msg = await sync_to_async(self._setup_streaming_conv)("sse_limit")
                conv_ref = encode_id("conversation", conv.id)
                await sync_to_async(tasks_service.append_event)(
                    task.id, msg.id, {"type": "start", "messageId": encode_id("message", msg.id)}
                )

                client = AsyncClient()
                await _alogin(client, "sse_limit")
                for _ in range(5):
                    r = await client.get(f"{API}/conversations/{conv_ref}/stream")
                    self.assertEqual(r.status_code, 200)
                    opened.append(r)
                self.assertEqual(conv_stream.active_stream_count(user.id), 5)

                # 第 6 条并发连接被 429 拒绝
                sixth = await client.get(f"{API}/conversations/{conv_ref}/stream")
                self.assertEqual(sixth.status_code, 429)
                self.assertEqual(sixth.json()["code"], "RATE_LIMITED")

                # 关闭一条后名额释放，可再次建立
                opened.pop().close()
                self.assertEqual(conv_stream.active_stream_count(user.id), 4)
                retry_open = await client.get(f"{API}/conversations/{conv_ref}/stream")
                self.assertEqual(retry_open.status_code, 200)
                opened.append(retry_open)
            finally:
                for r in opened:
                    r.close()
                await _close_async_db()
            self.assertEqual(conv_stream.active_stream_count(user.id), 0)

        asyncio.run(_run())

    def test_sse_disconnects_on_disable_and_password_change_and_emits_ping(self):
        async def _run():
            resp = None
            resp2 = None
            it = None
            it2 = None
            try:
                user, conv, task, msg = await sync_to_async(self._setup_streaming_conv)(
                    "sse_revoke"
                )
                msg_ref = encode_id("message", msg.id)
                conv_ref = encode_id("conversation", conv.id)
                await sync_to_async(tasks_service.append_event)(
                    task.id, msg.id, {"type": "start", "messageId": msg_ref}
                )

                # 1. 心跳与改密断流：用较短 ping_s 验证 : ping 与 session_epoch 变化后立即断流
                client = AsyncClient()
                await _alogin(client, "sse_revoke")
                with mock.patch("tao.conversations.stream.limits.SSE_PING_S", 0.1):
                    resp = await client.get(f"{API}/conversations/{conv_ref}/stream")
                    self.assertEqual(resp.status_code, 200)
                    it = resp.streaming_content.__aiter__()
                    first = await _read_chunk(it)
                    self.assertIn(f"id: {msg_ref}:1", first)
                    ping = await _read_chunk(it)
                    self.assertEqual(ping, ": ping\n\n")

                    # 模拟改密（session_epoch + 1），随后推送新事件不应再送达，流应立即断开
                    await sync_to_async(
                        lambda: UserAccount.objects.filter(id=user.id).update(
                            session_epoch=F("session_epoch") + 1
                        )
                    )()
                    await sync_to_async(tasks_service.append_event)(
                        task.id, msg.id, {"type": "text-delta", "id": "t1", "delta": "不应收到"}
                    )
                    remaining: list[str] = []
                    while True:
                        try:
                            remaining.append(await _read_chunk(it))
                        except StopAsyncIteration:
                            break
                    resp.close()
                    resp = None
                    it = None
                    self.assertNotIn("不应收到", "".join(remaining))

                # 2. 停用账号断流
                await _alogin(client, "sse_revoke")
                resp2 = await client.get(f"{API}/conversations/{conv_ref}/stream")
                self.assertEqual(resp2.status_code, 200)
                it2 = resp2.streaming_content.__aiter__()
                _ = await _read_chunk(it2)
                _ = await _read_chunk(it2)
                await sync_to_async(
                    lambda: UserAccount.objects.filter(id=user.id).update(
                        is_active=False, session_epoch=F("session_epoch") + 1
                    )
                )()
                await sync_to_async(tasks_service.append_event)(
                    task.id, msg.id, {"type": "text-delta", "id": "t1", "delta": "停用后不应收到"}
                )
                tail: list[str] = []
                while True:
                    try:
                        tail.append(await _read_chunk(it2))
                    except StopAsyncIteration:
                        break
                resp2.close()
                resp2 = None
                it2 = None
                self.assertNotIn("停用后不应收到", "".join(tail))
            finally:
                if it is not None:
                    await it.aclose()
                if it2 is not None:
                    await it2.aclose()
                if resp is not None:
                    resp.close()
                if resp2 is not None:
                    resp2.close()
                await _close_async_db()

        asyncio.run(_run())


class ConversationFlowTests(RealDbTestCase):
    """首发并发去重、管理会话、模型设置、消息、追问、问题与口径确认路由测试。"""

    def setUp(self) -> None:
        super().setUp()
        conv_hooks.register()

    def test_first_send_concurrent_dedup_maintenance_unauth_and_no_ai_scope(self):
        admin = _make_user("fs_admin", role="admin")
        alice = _make_user("fs_alice")
        _make_user("fs_bob")
        # 故意不配置模型且不开启 ai_visible，验证首发仍成功创建
        source = _make_active_source(admin, "fs_src", grant_to=[alice], ai_visible=False)
        paused = _make_active_source(
            admin, "fs_paused", grant_to=[alice], ai_visible=True, status="maintenance"
        )
        source_ref = encode_id("source", source.id)
        paused_ref = encode_id("source", paused.id)

        # 未授权用户返回 404
        client_bob = Client()
        _login(client_bob, "fs_bob")
        unauth = _send(
            client_bob,
            "post",
            "/boards",
            {"source_id": source_ref, "client_message_id": str(uuid4()), "text": "查销售额"},
        )
        self.assertEqual(unauth.status_code, 404)

        # 维护中来源返回 503 SOURCE_PAUSED，不建任何记录
        client_alice = Client()
        _login(client_alice, "fs_alice")
        paused_cid = str(uuid4())
        r_paused = _send(
            client_alice,
            "post",
            "/boards",
            {"source_id": paused_ref, "client_message_id": paused_cid, "text": "查销售额"},
        )
        self.assertEqual(r_paused.status_code, 503)
        self.assertEqual(r_paused.json()["code"], "SOURCE_PAUSED")
        self.assertEqual(Board.objects.count(), 0)

        # 12 并发请求使用相同 client_message_id 首发：只建 1 个看板，首次 201、重放 200
        shared_cid = str(uuid4())
        session_cookie = client_alice.cookies["tao_session"].value

        def submit_one(_idx: int):
            c = Client()
            c.cookies["tao_session"] = session_cookie
            r = _send(
                c,
                "post",
                "/boards",
                {
                    "source_id": source_ref,
                    "client_message_id": shared_cid,
                    "text": "本月各区销售额是多少",
                },
            )
            return r.status_code, r.json()

        results = in_threads(12, submit_one)
        codes = [code for code, _ in results]
        payloads = [body for _, body in results]
        self.assertEqual(codes.count(201), 1, codes)
        self.assertEqual(codes.count(200), 11, codes)
        self.assertEqual(len({json.dumps(p, sort_keys=True) for p in payloads}), 1)
        self.assertEqual(Board.objects.count(), 1)
        self.assertEqual(BoardDraft.objects.count(), 1)
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(Message.objects.count(), 1)
        self.assertEqual(Task.objects.count(), 1)

        # 相同 client_message_id 但正文不同 -> 422 IDEMPOTENCY_MISMATCH
        mismatch = _send(
            client_alice,
            "post",
            "/boards",
            {"source_id": source_ref, "client_message_id": shared_cid, "text": "换个问题"},
        )
        self.assertEqual(mismatch.status_code, 422)
        self.assertEqual(mismatch.json()["code"], "IDEMPOTENCY_MISMATCH")

    def test_admin_conversation_model_settings_messages_clarification_questions_and_caliber(self):
        admin = _make_user("flow_admin", role="admin")
        alice = _make_user("flow_alice")
        source = _make_active_source(admin, "flow_src", grant_to=[alice], ai_visible=False)
        personal = _make_active_source(
            alice, "flow_my_file", scope="personal", owner=alice, ai_visible=True
        )
        m_default = _make_model(
            admin, name="m-def", is_default=True, reasoning_levels=["off", "high"]
        )
        m_other = _make_model(admin, name="m-alt", is_default=False, reasoning_levels=["low"])
        m_disabled = _make_model(admin, name="m-off", is_enabled=False, is_default=False)

        c_admin = Client()
        _login(c_admin, "flow_admin")
        c_alice = Client()
        _login(c_alice, "flow_alice")

        # 1. GET /admin/sources/{id}/conversation
        src_ref = encode_id("source", source.id)
        self.assertEqual(
            _send(c_alice, "get", f"/admin/sources/{src_ref}/conversation").status_code, 403
        )
        self.assertEqual(
            _send(
                c_admin, "get", f"/admin/sources/{encode_id('source', personal.id)}/conversation"
            ).status_code,
            404,
        )
        ac1 = _send(c_admin, "get", f"/admin/sources/{src_ref}/conversation")
        self.assertEqual(ac1.status_code, 200, ac1.content)
        self.assertEqual(ac1.json()["kind"], "admin")
        self.assertEqual(ac1.json()["assistant"], {"available": False, "reason": "AI_SCOPE_EMPTY"})
        ac2 = _send(c_admin, "get", f"/admin/sources/{src_ref}/conversation")
        self.assertEqual(ac2.json()["id"], ac1.json()["id"])

        # 来源无 AI 范围时发送后续消息返回 409 AI_SCOPE_EMPTY
        r_empty = _send(
            c_admin,
            "post",
            f"/conversations/{ac1.json()['id']}/messages",
            {"client_message_id": str(uuid4()), "text": "帮我看表结构"},
        )
        self.assertEqual(r_empty.status_code, 409)
        self.assertEqual(r_empty.json()["code"], "AI_SCOPE_EMPTY")

        # 开启 AI 范围后 assistant.available 变为 True
        CatalogTable.objects.filter(source_id=source.id).update(is_open=True, ai_visible=True)
        CatalogField.objects.filter(table__source_id=source.id).update(
            is_open=True, ai_visible=True
        )
        ac3 = _send(c_admin, "get", f"/admin/sources/{src_ref}/conversation")
        self.assertEqual(ac3.json()["assistant"], {"available": True, "reason": None})

        # 2. PATCH /conversations/{id} 校验模型与推理强度，null 恢复默认
        conv_admin_ref = ac1.json()["id"]
        # 禁用模型 -> 422
        self.assertEqual(
            _send(
                c_admin,
                "patch",
                f"/conversations/{conv_admin_ref}",
                {"model_id": encode_id("model", m_disabled.id)},
            ).status_code,
            422,
        )
        # 默认模型不支持 medium -> 422
        self.assertEqual(
            _send(
                c_admin,
                "patch",
                f"/conversations/{conv_admin_ref}",
                {"reasoning_effort": "medium"},
            ).status_code,
            422,
        )
        # 切换为 m_other + low -> 200
        patched = _send(
            c_admin,
            "patch",
            f"/conversations/{conv_admin_ref}",
            {"model_id": encode_id("model", m_other.id), "reasoning_effort": "low"},
        )
        self.assertEqual(patched.status_code, 200, patched.content)
        self.assertEqual(patched.json()["model_id"], encode_id("model", m_other.id))
        self.assertEqual(patched.json()["reasoning_effort"], "low")
        # 显式传 null 恢复默认
        reset_resp = _send(
            c_admin,
            "patch",
            f"/conversations/{conv_admin_ref}",
            {"model_id": None, "reasoning_effort": None},
        )
        self.assertEqual(reset_resp.status_code, 200)
        self.assertIsNone(reset_resp.json()["model_id"])
        self.assertIsNone(reset_resp.json()["reasoning_effort"])
        self.assertIsNotNone(m_default.id)

        # 3. 业务会话：首发、后续消息幂等、等待唤醒、执行中挂入待读、归档拦截
        first = _send(
            c_alice,
            "post",
            "/boards",
            {"source_id": src_ref, "client_message_id": str(uuid4()), "text": "Q1 销售额"},
        )
        self.assertEqual(first.status_code, 201)
        f_data = first.json()
        board_id = decode_id("board", f_data["board_id"])
        conv_id = decode_id("conversation", f_data["conversation_id"])
        task_id = decode_id("task", f_data["task_id"])
        msg1_id = decode_id("message", f_data["message_id"])

        # 把任务置为 waiting_user，发后续消息应唤醒任务
        Task.objects.filter(id=task_id).update(status="waiting_user")
        cid2 = str(uuid4())
        m2 = _send(
            c_alice,
            "post",
            f"/conversations/{f_data['conversation_id']}/messages",
            {"client_message_id": cid2, "text": "只看华东区"},
        )
        self.assertEqual(m2.status_code, 202, m2.content)
        self.assertEqual(m2.json()["task_id"], f_data["task_id"])
        self.assertEqual(Task.objects.get(id=task_id).status, "queued")

        # 相同 client_message_id 重放返回原消息；不同正文返回 422
        m2_dup = _send(
            c_alice,
            "post",
            f"/conversations/{f_data['conversation_id']}/messages",
            {"client_message_id": cid2, "text": "只看华东区"},
        )
        self.assertEqual(m2_dup.status_code, 202)
        self.assertEqual(m2_dup.json(), m2.json())
        m2_bad = _send(
            c_alice,
            "post",
            f"/conversations/{f_data['conversation_id']}/messages",
            {"client_message_id": cid2, "text": "改了正文"},
        )
        self.assertEqual(m2_bad.status_code, 422)
        self.assertEqual(m2_bad.json()["code"], "IDEMPOTENCY_MISMATCH")

        # 任务执行中发消息挂入当前任务待读（不新建任务）
        Task.objects.filter(id=task_id).update(status="running")
        m3 = _send(
            c_alice,
            "post",
            f"/conversations/{f_data['conversation_id']}/messages",
            {"client_message_id": str(uuid4()), "text": "顺便按月拆分"},
        )
        self.assertEqual(m3.status_code, 202)
        self.assertEqual(m3.json()["task_id"], f_data["task_id"])

        # 4. 追问回答（含口径确认、相同幂等、不同 409）
        Task.objects.filter(id=task_id).update(status="waiting_user")
        q1 = QuestionItem.objects.create(
            conversation_id=conv_id,
            message_id=msg1_id,
            position=1,
            original_text="Q1 销售额",
            conditions={"window": "2026-12"},
            status="waiting_user",
        )
        clar = Clarification.objects.create(
            conversation_id=conv_id,
            task_id=task_id,
            tool_call_id="tc_caliber",
            question_ids=[q1.id],
            kind="choice",
            prompt="销售额按哪种口径？",
            options=[
                {
                    "id": "op_net",
                    "label": "实收金额",
                    "lines": [{"item": "实付", "text": "支付表 paid_amount"}],
                    "caliber_id": "cb_net",
                    "plan_ids": ["pl_sales"],
                    "basis": {"formula": "abc123"},
                },
                {"id": "op_gross", "label": "下单金额", "lines": []},
            ],
        )
        clar_ref = encode_id("clarification", clar.id)
        ans_cid = str(uuid4())
        ans_ok = _send(
            c_alice,
            "post",
            f"/clarifications/{clar_ref}/answer",
            {"client_message_id": ans_cid, "option_id": "op_net", "text": None},
        )
        self.assertEqual(ans_ok.status_code, 200, ans_ok.content)
        self.assertEqual(ans_ok.json()["task_id"], f_data["task_id"])
        self.assertEqual(Task.objects.get(id=task_id).status, "queued")
        self.assertEqual(CaliberConfirmation.objects.filter(board_id=board_id).count(), 1)

        # 相同回答幂等返回 200，不同回答返回 409 STATE_CONFLICT
        ans_dup = _send(
            c_alice,
            "post",
            f"/clarifications/{clar_ref}/answer",
            {"client_message_id": ans_cid, "option_id": "op_net", "text": None},
        )
        self.assertEqual(ans_dup.status_code, 200)
        ans_diff = _send(
            c_alice,
            "post",
            f"/clarifications/{clar_ref}/answer",
            {"client_message_id": str(uuid4()), "option_id": "op_gross", "text": None},
        )
        self.assertEqual(ans_diff.status_code, 409)
        self.assertEqual(ans_diff.json()["code"], "STATE_CONFLICT")

        # 5. 分页读取历史消息（按时间正序）
        hist1 = _send(
            c_alice, "get", f"/conversations/{f_data['conversation_id']}/messages?limit=2"
        )
        self.assertEqual(hist1.status_code, 200, hist1.content)
        h1 = hist1.json()
        self.assertEqual(len(h1["items"]), 2)
        self.assertIsNotNone(h1["next_cursor"])
        self.assertEqual(len(h1["questions"]), 1)
        self.assertEqual(h1["clarifications"], [])
        hist2 = _send(
            c_alice,
            "get",
            f"/conversations/{f_data['conversation_id']}/messages?limit=2&before={h1['next_cursor']}",
        )
        self.assertEqual(hist2.status_code, 200)
        self.assertEqual(len(hist2.json()["items"]), 2)
        self.assertEqual(hist2.json()["items"][0]["parts"][0]["text"], "Q1 销售额")

        # 6. PATCH /questions/{id} 排除与恢复（恢复时无活动任务自动新建任务）
        Task.objects.filter(id=task_id).update(status="finished", finished_at=timezone.now())
        q_ref = encode_id("question", q1.id)
        ex_resp = _send(c_alice, "patch", f"/questions/{q_ref}", {"excluded": True})
        self.assertEqual(ex_resp.status_code, 200)
        self.assertEqual(ex_resp.json()["question"]["status"], "excluded")
        self.assertIsNone(ex_resp.json()["task_id"])

        re_resp = _send(c_alice, "patch", f"/questions/{q_ref}", {"excluded": False})
        self.assertEqual(re_resp.status_code, 200)
        self.assertEqual(re_resp.json()["question"]["status"], "pending")
        self.assertIsNotNone(re_resp.json()["task_id"])
        self.assertNotEqual(re_resp.json()["task_id"], f_data["task_id"])

        # 已完成问题不可修改 -> 409
        QuestionItem.objects.filter(id=q1.id).update(status="answered")
        self.assertEqual(
            _send(c_alice, "patch", f"/questions/{q_ref}", {"excluded": True}).status_code, 409
        )

        # 7. confirm_caliber 路由（缺 If-Match 返回 428，成功写 ETag）
        no_etag = _send(
            c_alice,
            "post",
            f"/boards/{f_data['board_id']}/draft/calibers/cb_net/confirm",
            {"basis_digest": "7f3a91c2"},
        )
        self.assertEqual(no_etag.status_code, 428)
        with mock.patch.object(
            boards_service,
            "confirm_caliber",
            create=True,
            return_value={"confirmation_id": "cc_01TEST", "revision": 3},
        ) as mocked_confirm:
            ok_cal = _send(
                c_alice,
                "post",
                f"/boards/{f_data['board_id']}/draft/calibers/cb_net/confirm",
                {"basis_digest": "7f3a91c2"},
                **{"If-Match": '"1"'},
            )
            self.assertEqual(ok_cal.status_code, 200, ok_cal.content)
            self.assertEqual(ok_cal["ETag"], '"3"')
            self.assertEqual(ok_cal.json(), {"confirmation_id": "cc_01TEST", "revision": 3})
            mocked_confirm.assert_called_once()

        # 8. 自由文本追问回答与已作废追问 409，以及跨用户会话 404 隔离
        _make_user("flow_bob")
        c_bob = Client()
        _login(c_bob, "flow_bob")
        self.assertEqual(
            _send(c_bob, "get", f"/conversations/{f_data['conversation_id']}/messages").status_code,
            404,
        )
        self.assertEqual(
            _send(
                c_bob,
                "patch",
                f"/conversations/{f_data['conversation_id']}",
                {"model_id": None},
            ).status_code,
            404,
        )
        clar_free = Clarification.objects.create(
            conversation_id=conv_id,
            task_id=task_id,
            tool_call_id="tc_free",
            question_ids=[q1.id],
            kind="choice",
            prompt="自定义口径？",
            options=[{"id": "op_a", "label": "A", "lines": []}],
        )
        free_cid = str(uuid4())
        r_free = _send(
            c_alice,
            "post",
            f"/clarifications/{encode_id('clarification', clar_free.id)}/answer",
            {"client_message_id": free_cid, "option_id": None, "text": "按净收入统计"},
        )
        self.assertEqual(r_free.status_code, 200, r_free.content)
        self.assertEqual(r_free.json()["message"]["parts"][0]["text"], "按净收入统计")

        clar_cancelled = Clarification.objects.create(
            conversation_id=conv_id,
            task_id=task_id,
            tool_call_id="tc_cancelled",
            question_ids=[q1.id],
            kind="choice",
            prompt="已作废追问",
            options=[{"id": "op_a", "label": "A", "lines": []}],
            status="cancelled",
        )
        r_can = _send(
            c_alice,
            "post",
            f"/clarifications/{encode_id('clarification', clar_cancelled.id)}/answer",
            {"client_message_id": str(uuid4()), "option_id": "op_a", "text": None},
        )
        self.assertEqual(r_can.status_code, 409)
        self.assertEqual(r_can.json()["code"], "STATE_CONFLICT")

        # 9. 看板归档后发送消息返回 409 BOARD_ARCHIVED
        Board.objects.filter(id=board_id).update(archived_at=timezone.now())
        r_arch = _send(
            c_alice,
            "post",
            f"/conversations/{f_data['conversation_id']}/messages",
            {"client_message_id": str(uuid4()), "text": "归档后发言"},
        )
        self.assertEqual(r_arch.status_code, 409)
        self.assertEqual(r_arch.json()["code"], "BOARD_ARCHIVED")


class ConversationHooksTests(RealDbTestCase):
    """三个跨模块同事务事件处理器联动测试。"""

    def setUp(self) -> None:
        super().setUp()
        conv_hooks.register()

    def _seed_conv(self, prefix: str):
        admin = _make_user(f"{prefix}_adm", role="admin")
        alice = _make_user(f"{prefix}_usr")
        source = _make_active_source(admin, f"{prefix}_src", grant_to=[alice], ai_visible=True)
        tables = list(CatalogTable.objects.filter(source_id=source.id).order_by("physical_name"))
        board = Board.objects.create(owner_id=alice.id, source_id=source.id, title=f"{prefix}看板")
        BoardDraft.objects.create(
            board_id=board.id,
            structure_id=source.current_structure_id,
            analysis={
                "schema": "tao.analysis/1.0",
                "timezone": "Asia/Shanghai",
                "calibers": [],
                "plans": [],
            },
            page={"schema": "tao.page/1.0", "pages": [], "panels": []},
            interaction={"schema": "tao.interaction/1.0", "variables": [], "rules": []},
        )
        conv = Conversation.objects.create(
            kind="business", board_id=board.id, source_id=source.id, owner_id=alice.id, next_seq=2
        )
        task = tasks_service.enqueue(
            "business_turn", created_by=alice.id, conversation_id=conv.id, source_id=source.id
        )
        msg = Message.objects.create(
            conversation_id=conv.id,
            seq=1,
            role="user",
            client_message_id=uuid4(),
            task_id=task.id,
            status="complete",
            parts=[{"type": "text", "text": "测试问题"}],
        )
        return admin, alice, source, tables, board, conv, task, msg

    def test_board_archived_hook_cancels_task_and_voids_pending_items(self):
        _, alice, source, tables, board, conv, task, msg = self._seed_conv("hk_arch")
        Task.objects.filter(id=task.id).update(status="waiting_admin")
        q = QuestionItem.objects.create(
            conversation_id=conv.id,
            message_id=msg.id,
            position=1,
            original_text="Q1",
            status="waiting_admin",
        )
        clar = Clarification.objects.create(
            conversation_id=conv.id,
            task_id=task.id,
            tool_call_id="c1",
            question_ids=[q.id],
            prompt="追问",
            options=[],
        )
        req = AdminRequest.objects.create(
            kind="business_key",
            source_id=source.id,
            task_id=task.id,
            question_ids=[q.id],
            table_id=tables[0].id,
            reason="缺主标识",
            requested_id=alice.id,
        )

        # 直接在事务内触发 BoardArchived（测试 conversations 钩子，隔离尚未注册的 sharing）
        with atomic():
            Board.objects.filter(id=board.id).update(archived_at=timezone.now())
            conv_hooks._on_board_archived(BoardArchived(board_id=board.id))

        self.assertEqual(Task.objects.get(id=task.id).status, "cancelled")
        self.assertEqual(QuestionItem.objects.get(id=q.id).status, "terminated")
        self.assertEqual(Clarification.objects.get(id=clar.id).status, "cancelled")
        self.assertEqual(AdminRequest.objects.get(id=req.id).status, "withdrawn")
        self.assertIsNotNone(BoardDraft.objects.get(board_id=board.id).recheck_since)

    def test_catalog_decided_confirm_defer_and_reject_hooks(self):
        admin, alice, source, tables, _board, conv, task, msg = self._seed_conv("hk_cat")
        t_orders, t_payments = tables[0], tables[1]
        rel = Relation.objects.create(
            source_id=source.id,
            from_table_id=t_payments.id,
            to_table_id=t_orders.id,
            cardinality="many_to_one",
            origin="inferred",
        )
        Task.objects.filter(id=task.id).update(status="waiting_admin")
        q1 = QuestionItem.objects.create(
            conversation_id=conv.id,
            message_id=msg.id,
            position=1,
            original_text="Q1",
            status="waiting_admin",
        )
        q2 = QuestionItem.objects.create(
            conversation_id=conv.id,
            message_id=msg.id,
            position=2,
            original_text="Q2",
            status="waiting_admin",
        )
        req_rel = AdminRequest.objects.create(
            kind="relation",
            source_id=source.id,
            task_id=task.id,
            question_ids=[q1.id],
            from_table_id=t_orders.id,
            to_table_id=t_payments.id,  # 故意反序，验证双向匹配
            reason="缺少订单与支付关系",
            requested_id=alice.id,
        )
        req_bk = AdminRequest.objects.create(
            kind="business_key",
            source_id=source.id,
            task_id=task.id,
            question_ids=[q2.id],
            table_id=t_orders.id,
            reason="订单表主标识未核实",
            requested_id=alice.id,
        )

        # 1. deferred：待办变 deferred，任务继续保持 waiting_admin
        with atomic():
            emit(
                CatalogDecided(
                    source_id=source.id,
                    object_kind="relation",
                    object_id=rel.id,
                    decision="deferred",
                    table_ids=(t_payments.id, t_orders.id),
                    decided_by=admin.id,
                )
            )
        self.assertEqual(AdminRequest.objects.get(id=req_rel.id).status, "deferred")
        self.assertEqual(Task.objects.get(id=task.id).status, "waiting_admin")

        # 2. 仅确认关系时，还有 req_bk 未解决 -> 任务仍保持 waiting_admin
        with atomic():
            emit(
                CatalogDecided(
                    source_id=source.id,
                    object_kind="relation",
                    object_id=rel.id,
                    decision="confirmed",
                    table_ids=(t_payments.id, t_orders.id),
                    decided_by=admin.id,
                )
            )
        refreshed_rel_req = AdminRequest.objects.get(id=req_rel.id)
        self.assertEqual(refreshed_rel_req.status, "resolved")
        self.assertEqual(refreshed_rel_req.relation_id, rel.id)
        self.assertEqual(Task.objects.get(id=task.id).status, "waiting_admin")

        # 3. 确认第二个待办 req_bk 后，所有等待项均已解决 -> 唤醒任务为 queued
        bk = BusinessKey.objects.create(table_id=t_orders.id, kind="identity", origin="manual")
        with atomic():
            emit(
                CatalogDecided(
                    source_id=source.id,
                    object_kind="business_key",
                    object_id=bk.id,
                    decision="confirmed",
                    table_ids=(t_orders.id,),
                    decided_by=admin.id,
                )
            )
        self.assertEqual(AdminRequest.objects.get(id=req_bk.id).status, "resolved")
        self.assertEqual(Task.objects.get(id=task.id).status, "queued")

        # 4. rejected：依赖问题标为 terminated，若有其余可继续问题则唤醒任务
        Task.objects.filter(id=task.id).update(status="waiting_admin")
        q3 = QuestionItem.objects.create(
            conversation_id=conv.id,
            message_id=msg.id,
            position=3,
            original_text="Q3",
            status="pending",
        )
        req_rej = AdminRequest.objects.create(
            kind="relation",
            source_id=source.id,
            task_id=task.id,
            question_ids=[q1.id],
            from_table_id=t_payments.id,
            to_table_id=t_orders.id,
            reason="缺关系",
            requested_id=alice.id,
        )
        with atomic():
            emit(
                CatalogDecided(
                    source_id=source.id,
                    object_kind="relation",
                    object_id=rel.id,
                    decision="rejected",
                    table_ids=(t_payments.id, t_orders.id),
                    decided_by=admin.id,
                )
            )
        self.assertEqual(AdminRequest.objects.get(id=req_rej.id).status, "rejected")
        self.assertEqual(QuestionItem.objects.get(id=q1.id).status, "terminated")
        self.assertEqual(QuestionItem.objects.get(id=q1.id).status_reason, "RELATION_REJECTED")
        self.assertEqual(QuestionItem.objects.get(id=q3.id).status, "pending")
        self.assertEqual(Task.objects.get(id=task.id).status, "queued")
        self.assertTrue(Message.objects.filter(conversation_id=conv.id, role="system").exists())

        # 5. rejected 且没有剩余可继续问题时：任务从 waiting_admin 直接结束为 finished
        QuestionItem.objects.filter(id=q2.id).update(status="answered")
        QuestionItem.objects.filter(id=q3.id).update(status="waiting_admin")
        Task.objects.filter(id=task.id).update(status="waiting_admin")
        req_last = AdminRequest.objects.create(
            kind="business_key",
            source_id=source.id,
            task_id=task.id,
            question_ids=[q3.id],
            table_id=t_payments.id,
            reason="支付表主标识未核实",
            requested_id=alice.id,
        )
        bk_pay = BusinessKey.objects.create(
            table_id=t_payments.id, kind="identity", origin="manual"
        )
        with atomic():
            emit(
                CatalogDecided(
                    source_id=source.id,
                    object_kind="business_key",
                    object_id=bk_pay.id,
                    decision="rejected",
                    table_ids=(t_payments.id,),
                    decided_by=admin.id,
                )
            )
        self.assertEqual(AdminRequest.objects.get(id=req_last.id).status, "rejected")
        self.assertEqual(QuestionItem.objects.get(id=q3.id).status, "terminated")
        self.assertEqual(Task.objects.get(id=task.id).status, "finished")

    def test_source_data_changed_wakes_missing_data_and_structure_tasks(self):
        _, alice, source, tables, _b1, conv1, task1, msg1 = self._seed_conv("hk_src1")
        # 场景 A：等待缺少数据的任务（missing_input 追问）
        Task.objects.filter(id=task1.id).update(status="waiting_user")
        q1 = QuestionItem.objects.create(
            conversation_id=conv1.id,
            message_id=msg1.id,
            position=1,
            original_text="实收销售额",
            status="waiting_user",
            status_reason="CALIBER_INPUT_MISSING",
        )
        Clarification.objects.create(
            conversation_id=conv1.id,
            task_id=task1.id,
            tool_call_id="c_miss",
            question_ids=[q1.id],
            kind="missing_input",
            prompt="缺少实付金额列",
            options=[],
        )

        # 场景 B：同一来源另一个看板在等普通口径选择（不应被 SourceDataChanged 误唤醒）
        board2 = Board.objects.create(owner_id=alice.id, source_id=source.id, title="口径等待看板")
        conv2 = Conversation.objects.create(
            kind="business", board_id=board2.id, source_id=source.id, owner_id=alice.id
        )
        task2 = tasks_service.enqueue(
            "business_turn", created_by=alice.id, conversation_id=conv2.id, source_id=source.id
        )
        Task.objects.filter(id=task2.id).update(status="waiting_user")
        Clarification.objects.create(
            conversation_id=conv2.id,
            task_id=task2.id,
            tool_call_id="c_choice",
            question_ids=[],
            kind="choice",
            prompt="选口径",
            options=[{"id": "a", "label": "A", "lines": []}],
        )

        # 场景 C：同一来源第三个看板在等结构变化（waiting_admin + structure 待办）
        board3 = Board.objects.create(owner_id=alice.id, source_id=source.id, title="结构等待看板")
        conv3 = Conversation.objects.create(
            kind="business", board_id=board3.id, source_id=source.id, owner_id=alice.id
        )
        task3 = tasks_service.enqueue(
            "business_turn", created_by=alice.id, conversation_id=conv3.id, source_id=source.id
        )
        Task.objects.filter(id=task3.id).update(status="waiting_admin")
        req_struct = AdminRequest.objects.create(
            kind="structure",
            source_id=source.id,
            task_id=task3.id,
            question_ids=[],
            table_id=tables[0].id,
            reason="表结构有变更待发布",
            requested_id=alice.id,
        )

        with atomic():
            emit(SourceDataChanged(source_id=source.id, reason="structure_published"))

        self.assertEqual(Task.objects.get(id=task1.id).status, "queued")
        self.assertEqual(Task.objects.get(id=task2.id).status, "waiting_user")
        self.assertEqual(Task.objects.get(id=task3.id).status, "queued")
        self.assertEqual(AdminRequest.objects.get(id=req_struct.id).status, "resolved")


class IntrospectJobTests(RealDbTestCase):
    """``worker/jobs/introspect.py`` 结构读取与业务标识/关系识别任务闭环测试。"""

    def setUp(self) -> None:
        super().setUp()
        self._saved_handlers = dict(task_registry._handlers)
        conv_hooks.register()

    def tearDown(self) -> None:
        task_registry._handlers.clear()
        task_registry._handlers.update(self._saved_handlers)
        super().tearDown()

    def test_structure_and_identify_end_to_end_via_worker(self):
        admin = _make_user("intro_admin", role="admin")
        source = DataSource.objects.create(
            name="intro_pg",
            kind="postgresql",
            scope="platform",
            status="draft",
            created_id=admin.id,
        )
        worker = Worker(
            worker_id="w-intro",
            verify_bootstrap=False,
            register_jobs=True,
        )

        # 1. structure 首次读取并注册结构
        t_struct = tasks_service.enqueue(
            "introspect",
            created_by=admin.id,
            source_id=source.id,
            input={"action": "structure"},
        )
        with mock.patch.object(introspect_job, "read_structure", return_value=_sales_raw()):
            ran = worker.run_once()
        self.assertTrue(ran)

        t_struct.refresh_from_db()
        self.assertEqual(t_struct.status, "finished")
        assert t_struct.result is not None
        self.assertEqual(t_struct.result["action"], "structure")
        self.assertEqual(t_struct.result["table_count"], 2)
        self.assertFalse(t_struct.result["needs_action"])

        source.refresh_from_db()
        self.assertIsNotNone(source.current_structure_id)
        tables = list(CatalogTable.objects.filter(source_id=source.id).order_by("physical_name"))
        self.assertEqual(len(tables), 2)

        # 2. identify 识别：允许采样后调用 key_stats 与 match_stats(samples=0)
        CatalogTable.objects.filter(source_id=source.id).update(allow_sampling=True)
        t_ident = tasks_service.enqueue(
            "introspect",
            created_by=admin.id,
            source_id=source.id,
            input={
                "action": "identify",
                "table_ids": [encode_id("table", t.id) for t in tables],
            },
        )

        def fake_key_stats(_target, _table_ref, groups):
            return [KeyStats(rows=100, distinct=100, null_rows=0) for _ in groups]

        def fake_match_stats(_target, _pairs, *, samples=0):
            self.assertEqual(samples, 0)
            return MatchStats(from_rows=100, matched_rows=100, null_keys=0, target_unique=True)

        with (
            mock.patch.object(query_service, "key_stats", side_effect=fake_key_stats) as mk_key,
            mock.patch.object(
                query_service, "match_stats", side_effect=fake_match_stats
            ) as mk_match,
        ):
            ran2 = worker.run_once()

        self.assertTrue(ran2)
        self.assertGreaterEqual(mk_key.call_count, 2)
        self.assertGreaterEqual(mk_match.call_count, 1)

        t_ident.refresh_from_db()
        self.assertEqual(t_ident.status, "finished")
        assert t_ident.result is not None
        self.assertEqual(t_ident.result["action"], "identify")
        self.assertEqual(t_ident.result["confirmed_keys"], 3)
        self.assertGreaterEqual(t_ident.result["relations"], 1)

        # 两个声明主键与一条声明外键引用键均已自动 confirmed(basis='declared')，外键已登记为候选关系
        self.assertEqual(
            BusinessKeyConfirmation.objects.filter(
                structure_id=source.current_structure_id, status="confirmed", basis="declared"
            ).count(),
            3,
        )
        self.assertGreaterEqual(Relation.objects.filter(source_id=source.id).count(), 1)

        # 3. 二次读取结构出现不兼容变更（删除列） -> needs_action=True，生成 pending 结构
        broken_raw = RawStructure(
            tables=(
                RawTable(
                    schema="sales",
                    name="orders",
                    display_name="订单",
                    primary_key=("id",),
                    fields=(RawField("id", "integer", "bigint", nullable=False),),
                ),
            )
        )
        t_struct2 = tasks_service.enqueue(
            "introspect",
            created_by=admin.id,
            source_id=source.id,
            input={"action": "structure"},
        )
        with mock.patch.object(introspect_job, "read_structure", return_value=broken_raw):
            self.assertTrue(worker.run_once())
        t_struct2.refresh_from_db()
        self.assertEqual(t_struct2.status, "finished")
        assert t_struct2.result is not None
        self.assertTrue(t_struct2.result["needs_action"])
        self.assertTrue(
            StructureRevision.objects.filter(source_id=source.id, status="pending").exists()
        )

    def test_identify_respects_sampling_gate_and_handles_query_timeout(self):
        admin = _make_user("intro_to_admin", role="admin")
        source = _make_active_source(admin, "intro_to_src")
        tables = list(CatalogTable.objects.filter(source_id=source.id).order_by("physical_name"))
        # 明确关闭 allow_sampling，验证 identify 绝不调用 match_stats，并在 key_stats 超时时平滑落 TIMEOUT
        CatalogTable.objects.filter(source_id=source.id).update(allow_sampling=False)

        task = tasks_service.enqueue(
            "introspect",
            created_by=admin.id,
            source_id=source.id,
            input={
                "action": "identify",
                "table_ids": [encode_id("table", t.id) for t in tables],
            },
        )
        worker = Worker(worker_id="w-intro-to", verify_bootstrap=False, register_jobs=True)
        with (
            mock.patch.object(
                query_service, "key_stats", side_effect=Problem("QUERY_TIMEOUT")
            ) as mk_key,
            mock.patch.object(query_service, "match_stats") as mk_match,
        ):
            self.assertTrue(worker.run_once())

        self.assertGreaterEqual(mk_key.call_count, 2)
        mk_match.assert_not_called()
        task.refresh_from_db()
        self.assertEqual(task.status, "finished")
        assert task.result is not None
        # 两个主键统计超时落入 pending_keys，一条未采样的声明外键引用键仍直接按声明成立
        self.assertEqual(task.result["confirmed_keys"], 1)
        self.assertEqual(task.result["pending_keys"], 2)
        self.assertGreaterEqual(task.result["relations"], 1)
