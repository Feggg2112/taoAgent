"""查询执行、来源并发排队、三次权限复验、独立核对与执行审计测试（R-07 / T-07 / T-19）。

默认运行全部平台库与模拟单测；设置 ``TAO_SAMPLES=pg,my`` 时自动追加在真实只读
PostgreSQL 16 与 MySQL 8.4 样本库上经 ``run_plan`` / ``run_plan_sync`` 跑完四份示例计划与
``members`` / ``key_stats`` / ``match_stats`` / ``column_totals`` 的端到端验证。
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock
from uuid import UUID

import sqlalchemy as sa
from django.test import Client

from tao.accounts.models import UserAccount
from tao.audit.models import QueryExecution, VerificationResult
from tao.boards.models import Board, BoardDraft, BoardVersion
from tao.boards.service import Definitions
from tao.catalog import resolve as catalog_resolve
from tao.catalog import structure as catalog_structure
from tao.catalog.models import (
    BusinessKey,
    BusinessKeyConfirmation,
    BusinessKeyField,
    CatalogField,
    CatalogTable,
    Relation,
    RelationConfirmation,
    RelationKeyPair,
    SourceGrant,
)
from tao.common import access, limits
from tao.common.access import AccessContext, Granted, ShareScope
from tao.common.db import execute
from tao.common.db import rows as db_rows
from tao.common.errors import Problem
from tao.common.ids import decode_id, encode_id, new_uuid
from tao.common.passwords import hash_password
from tao.definitions.analysis import Analysis
from tao.definitions.interaction import Interaction
from tao.definitions.page import PageDoc
from tao.query import audit_view
from tao.query import service as query_service
from tao.query.calibers import confirm, explain
from tao.query.compiled import Assembled, Statement, Verdict, compile_plan, resolve_params
from tao.query.types import ColumnInfo, RunRequest, Target
from tao.sharing.models import ShareLink
from tao.sources import drivers, engines
from tao.sources import structure as source_structure
from tao.sources.models import (
    DataSource,
    SourceConnection,
    SourceFileVersion,
)
from tao.sources.structure import RawField, RawForeignKey, RawStructure, RawTable
from tests.samples import (
    BUSINESS_NOW,
    DECEMBER,
    KINDS,
    enabled_samples,
    sales_analysis,
    sales_interaction,
    sales_page,
    sample_params,
)
from tests.support import RealDbTestCase, in_threads

API = "/api/v1"
PASSWORD = "Harbor2026x"
DIGEST = hash_password(PASSWORD)
FIXTURE_DECEMBER = Path(__file__).resolve().parent / "fixtures/sales_december.json"


def _make_user(login_name: str, role: str = "member", **extra) -> UserAccount:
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


def _login(login_name: str) -> Client:
    client = Client()
    resp = _send(client, "post", "/session", {"login_name": login_name, "password": PASSWORD})
    assert resp.status_code == 200, resp.content
    return client


def _simple_raw_structure() -> RawStructure:
    """两张轻量表（orders + refunds），用于不连外部源库的模拟执行测试。"""
    return RawStructure(
        tables=(
            RawTable(
                schema="public",
                name="orders",
                display_name="订单",
                primary_key=("id",),
                fields=(
                    RawField("id", "integer", "bigint", nullable=False),
                    RawField("region", "text", "text", nullable=False),
                    RawField("ordered_at", "datetime", "timestamp", nullable=False),
                    RawField("status", "text", "text", nullable=False),
                    RawField("paid_cents", "integer", "bigint", nullable=False),
                ),
            ),
            RawTable(
                schema="public",
                name="refunds",
                display_name="退款",
                primary_key=("id",),
                foreign_keys=(RawForeignKey(("order_id",), "public", "orders", ("id",)),),
                fields=(
                    RawField("id", "integer", "bigint", nullable=False),
                    RawField("order_id", "integer", "bigint", nullable=False),
                    RawField("amount_cents", "integer", "bigint", nullable=False),
                ),
            ),
        )
    )


def _setup_mock_source(
    admin: UserAccount,
    member: UserAccount,
    *,
    name: str = "模拟销售库",
    kind: str = "postgresql",
    max_concurrency: int = 4,
    read_consistency: str = "transaction",
    confirm_identity: bool = True,
    confirm_relation: bool = True,
    relation_status: str = "confirmed",
    allow_detail: bool = True,
    allow_sampling: bool = True,
) -> dict[str, Any]:
    """在平台库中创建完整的数据源、结构、目录、业务键、关系、授权、看板和已确认分析定义。"""
    source = DataSource.objects.create(
        name=name,
        kind=kind,
        scope="platform",
        status="draft",
        timezone="Asia/Shanghai",
        max_concurrency=max_concurrency,
        timeout_ms=15_000,
        created_id=admin.id,
    )
    if kind not in ("excel", "csv"):
        sealed = drivers.seal_password(source.id, "mock-only-password")
        SourceConnection.objects.create(
            source_id=source.id,
            host="127.0.0.1",
            port=5432,
            database_name="mock_db",
            schema_names=["public"],
            username="analyst",
            secret_ciphertext=sealed.ciphertext,
            secret_nonce=sealed.nonce,
            key_version=sealed.key_version,
            tls_mode="disable",
            read_consistency=read_consistency,
            is_read_only=True,
        )

    reg = catalog_structure.register(source.id, _simple_raw_structure())
    structure_id = reg.structure_id
    DataSource.objects.filter(id=source.id).update(status="active")
    source.refresh_from_db()

    file_version_id: UUID | None = None
    if kind in ("excel", "csv"):
        fv = SourceFileVersion.objects.create(
            source_id=source.id,
            version_no=1,
            original_name="sales.csv" if kind == "csv" else "sales.xlsx",
            format="csv" if kind == "csv" else "xlsx",
            size_bytes=1024,
            sha256="a" * 64,
            structure_id=structure_id,
            status="ready",
            uploaded_id=admin.id,
        )
        file_version_id = fv.id

    tables = {t.physical_name: t for t in CatalogTable.objects.filter(source_id=source.id)}
    CatalogTable.objects.filter(source_id=source.id).update(
        is_open=True, allow_detail=allow_detail, allow_sampling=allow_sampling
    )
    CatalogField.objects.filter(table__source_id=source.id).update(is_open=True)
    fields = {
        (f.table.physical_name, f.physical_name): f
        for f in CatalogField.objects.select_related("table").filter(table__source_id=source.id)
    }
    CatalogField.objects.filter(
        id__in=[fields[("orders", "paid_cents")].id, fields[("refunds", "amount_cents")].id]
    ).update(unit_code="CNY", unit_exponent=-2)
    CatalogField.objects.filter(id=fields[("orders", "ordered_at")].id).update(
        time_basis="business"
    )

    if confirm_identity:
        for tname in ("orders", "refunds"):
            tbl = tables[tname]
            bk = BusinessKey.objects.create(table_id=tbl.id, kind="identity", origin="declared")
            BusinessKeyField.objects.create(
                business_key_id=bk.id, field_id=fields[(tname, "id")].id, position=1
            )
            BusinessKeyConfirmation.objects.create(
                business_key_id=bk.id,
                table_id=tbl.id,
                kind="identity",
                structure_id=structure_id,
                status="confirmed",
                decided_id=admin.id,
            )

    ref_bk = BusinessKey.objects.create(
        table_id=tables["refunds"].id,
        kind="reference",
        target_table_id=tables["orders"].id,
        origin="declared",
    )
    BusinessKeyField.objects.create(
        business_key_id=ref_bk.id,
        field_id=fields[("refunds", "order_id")].id,
        target_field_id=fields[("orders", "id")].id,
        position=1,
    )
    BusinessKeyConfirmation.objects.create(
        business_key_id=ref_bk.id,
        table_id=tables["refunds"].id,
        kind="reference",
        target_table_id=tables["orders"].id,
        structure_id=structure_id,
        status="confirmed",
        decided_id=admin.id,
    )

    rel = Relation.objects.create(
        source_id=source.id,
        from_table_id=tables["refunds"].id,
        to_table_id=tables["orders"].id,
        cardinality="many_to_one",
        origin="declared",
    )
    RelationKeyPair.objects.create(
        relation_id=rel.id,
        from_field_id=fields[("refunds", "order_id")].id,
        to_field_id=fields[("orders", "id")].id,
        position=1,
    )
    if confirm_relation or relation_status != "pending":
        RelationConfirmation.objects.create(
            relation_id=rel.id,
            structure_id=structure_id,
            status=relation_status,
            decided_id=admin.id,
        )

    SourceGrant.objects.create(source_id=source.id, user_id=member.id, granted_id=admin.id)

    src_ref = encode_id("source", source.id)
    st_ref = encode_id("structure", structure_id)
    tb_orders = encode_id("table", tables["orders"].id)
    tb_refunds = encode_id("table", tables["refunds"].id)
    fd_o_id = encode_id("field", fields[("orders", "id")].id)
    fd_o_region = encode_id("field", fields[("orders", "region")].id)
    fd_o_at = encode_id("field", fields[("orders", "ordered_at")].id)
    fd_o_status = encode_id("field", fields[("orders", "status")].id)
    fd_o_paid = encode_id("field", fields[("orders", "paid_cents")].id)
    fd_r_amount = encode_id("field", fields[("refunds", "amount_cents")].id)
    rl_ref = encode_id("relation", rel.id)

    raw_analysis = {
        "schema": "tao.analysis/1.0",
        "timezone": "Asia/Shanghai",
        "calibers": [
            {
                "id": "cb_net",
                "term": "实收",
                "statement": "实收 = 实付金额 − 退款金额",
                "row": "一张订单",
                "inputs": [
                    {"id": "in_paid", "meaning": "实付金额"},
                    {"id": "in_refund", "meaning": "退款金额", "when_missing": "0"},
                ],
                "value": {"op": "sub", "args": [{"input": "in_paid"}, {"input": "in_refund"}]},
                "aggregate": "sum",
                "conditions": [{"id": "cn_valid", "meaning": "不含已取消订单"}],
                "period_by": "下单时间",
            }
        ],
        "plans": [
            {
                "id": "pl_net",
                "title": "各区实收",
                "mode": "aggregate",
                "calibers": [
                    {
                        "caliber_id": "cb_net",
                        "as": "rw_net",
                        "inputs": {
                            "in_paid": {"at": "base", "field": fd_o_paid},
                            "in_refund": {"ref": "ms_refund"},
                        },
                        "conditions": {"cn_valid": "ft_valid"},
                        "period": "ft_month",
                    }
                ],
                "source": {"source_id": src_ref, "structure_id": st_ref},
                "base": {"table": tb_orders, "grain": [fd_o_id]},
                "lookups": [],
                "rollups": [
                    {
                        "id": "ru_refund",
                        "table": tb_refunds,
                        "path": [rl_ref],
                        "filters": [],
                        "measures": [{"id": "ms_refund", "agg": "sum", "field": fd_r_amount}],
                    }
                ],
                "filters": [
                    {
                        "id": "ft_valid",
                        "at": "base",
                        "field": fd_o_status,
                        "op": "not_in",
                        "value": ["cancelled"],
                    },
                    {
                        "id": "ft_month",
                        "at": "base",
                        "field": fd_o_at,
                        "op": "in_window",
                        "param": "pa_month",
                    },
                    {
                        "id": "ft_region",
                        "at": "base",
                        "field": fd_o_region,
                        "op": "in",
                        "param": "pa_region",
                    },
                ],
                "dimensions": [{"id": "dm_region", "at": "base", "field": fd_o_region}],
                "metrics": [
                    {"id": "mt_net", "caliber_id": "cb_net"},
                    {"id": "mt_orders", "agg": "count_rows"},
                ],
                "params": [
                    {
                        "id": "pa_month",
                        "type": "time_window",
                        "required": True,
                        "default": {"unit": "month", "offset": 0, "length": 1},
                        "allow": {
                            "units": ["month"],
                            "min_offset": -36,
                            "max_offset": 0,
                            "max_length": 12,
                            "absolute": True,
                        },
                    },
                    {
                        "id": "pa_region",
                        "type": "member",
                        "required": False,
                        "default": None,
                        "allow": {"max_items": 50},
                    },
                ],
                "outputs": [
                    {
                        "id": "ou_region",
                        "from": "dm_region",
                        "role": "dimension",
                        "type": "text",
                        "label": "区域",
                    },
                    {
                        "id": "ou_net",
                        "from": "mt_net",
                        "role": "metric",
                        "type": "decimal",
                        "label": "实收",
                        "unit": {"code": "CNY", "stored_exponent": -2},
                        "digits": 2,
                    },
                    {
                        "id": "ou_orders",
                        "from": "mt_orders",
                        "role": "metric",
                        "type": "integer",
                        "label": "订单数",
                    },
                ],
                "totals": True,
                "sort": [{"by": "ou_region", "dir": "asc"}],
                "limit": 100,
            },
            {
                "id": "pl_detail",
                "title": "订单明细",
                "mode": "detail",
                "calibers": [],
                "source": {"source_id": src_ref, "structure_id": st_ref},
                "base": {"table": tb_orders, "grain": [fd_o_id]},
                "lookups": [],
                "rollups": [],
                "filters": [
                    {
                        "id": "ft_search",
                        "op": "search",
                        "param": "pa_kw",
                        "targets": [{"at": "base", "field": fd_o_region}],
                        "match": "contains",
                    }
                ],
                "columns": [
                    {"id": "co_id", "at": "base", "field": fd_o_id},
                    {"id": "co_region", "at": "base", "field": fd_o_region},
                    {"id": "co_paid", "at": "base", "field": fd_o_paid},
                ],
                "params": [
                    {
                        "id": "pa_kw",
                        "type": "search",
                        "required": False,
                        "default": None,
                        "allow": {"max_length": 50},
                    }
                ],
                "outputs": [
                    {
                        "id": "ou_id",
                        "from": "co_id",
                        "role": "key",
                        "type": "integer",
                        "label": "订单号",
                    },
                    {
                        "id": "ou_region",
                        "from": "co_region",
                        "role": "dimension",
                        "type": "text",
                        "label": "区域",
                    },
                    {
                        "id": "ou_paid",
                        "from": "co_paid",
                        "role": "metric",
                        "type": "decimal",
                        "label": "实付",
                        "unit": {"code": "CNY", "stored_exponent": -2},
                        "digits": 2,
                    },
                ],
                "totals": False,
                "sort": [{"by": "ou_id", "dir": "asc"}],
                "limit": 200,
            },
        ],
    }
    catalog = catalog_resolve.load(source.id, structure_id)
    analysis = Analysis.model_validate(raw_analysis)
    for idx, exp in enumerate(explain(analysis, catalog), 1):
        analysis = confirm(analysis, exp, f"cc_mock_{idx}")

    board = Board.objects.create(owner_id=member.id, source_id=source.id, title="经营总览")
    BoardDraft.objects.create(
        board_id=board.id,
        revision=3,
        structure_id=structure_id,
        analysis=analysis.to_json(),
        page={"schema": "tao.page/1.0", "pages": [], "panels": []},
        interaction={"schema": "tao.interaction/1.0", "variables": [], "rules": []},
    )
    target = Target(source_id=source.id, structure_id=structure_id, file_version_id=file_version_id)
    return {
        "source": source,
        "structure_id": structure_id,
        "file_version_id": file_version_id,
        "tables": tables,
        "fields": fields,
        "relation": rel,
        "analysis": analysis,
        "board": board,
        "target": target,
        "refs": {
            "tb_orders": tb_orders,
            "tb_refunds": tb_refunds,
            "fd_o_id": fd_o_id,
            "fd_o_region": fd_o_region,
            "fd_o_paid": fd_o_paid,
            "fd_r_amount": fd_r_amount,
            "fd_r_order": encode_id("field", fields[("refunds", "order_id")].id),
        },
    }


def _matching_net_results() -> dict[str, list[tuple[Any, ...]]]:
    """构造主查询与基准完全一致的 ``pl_net`` 模拟结果（甲 70.00、乙 100.00、合计 170.00）。"""
    return {
        # (dim_region, rows, distinct_keys, checksum, metric_net_cents, metric_orders, empty_rows)
        "main_groups": [
            ("甲", 1, 1, 1001, 7000, 1, 0),
            ("乙", 1, 1, 1002, 10000, 1, 0),
        ],
        "main_totals": [(2, 2, 2003, 17000, 2, 0)],
        # (dim_region, rows, distinct_keys, checksum, dup_flag, null_flag, paid_sum_cents)
        "base_groups": [
            ("甲", 1, 1, 1001, 0, 0, 10000),
            ("乙", 1, 1, 1002, 0, 0, 10000),
        ],
        "base_totals": [(2, 2, 2003, 0, 0, 20000)],
        # (dim_region, refund_sum_cents, matched_keys, dup_flag)
        "base_ru_ru_refund": [("甲", 3000, 1, 0)],
        "base_ru_ru_refund_orphan": [(0, None)],
        "coverage": [(datetime(2026, 12, 20, 21, 46, 0),)],
    }


def _mismatched_net_results() -> dict[str, list[tuple[Any, ...]]]:
    """构造两区退款错连（甲 100 对 70、乙 70 对 100、总额同为 170）的不一致模拟结果。"""
    res = _matching_net_results()
    res["main_groups"] = [
        ("甲", 1, 1, 1001, 10000, 1, 0),
        ("乙", 1, 1, 1002, 7000, 1, 0),
    ]
    return res


class _FakeSession:
    """按语句顺序回放预设结果集的模拟只读会话。"""

    def __init__(
        self,
        *,
        kind: str,
        mode: str,
        queue_of_rows: list[list[tuple[Any, ...]]],
        on_fetch=None,
    ) -> None:
        self.kind = kind
        self.mode = mode
        self._rows = list(queue_of_rows)
        self._idx = 0
        self._on_fetch = on_fetch
        self.cancelled = False

    def fetch(self, statement: Any, *, max_rows: int) -> list[tuple[Any, ...]]:
        if self._on_fetch is not None:
            self._on_fetch(self._idx)
        data = self._rows[self._idx] if self._idx < len(self._rows) else []
        self._idx += 1
        if len(data) > max_rows:
            raise Problem("RESULT_TOO_LARGE")
        return list(data)

    def cancel(self) -> None:
        self.cancelled = True


def _ordered_rows_for_compiled(
    compiled: Any, by_name: dict[str, list[tuple[Any, ...]]]
) -> list[list[tuple[Any, ...]]]:
    stmts = [*compiled.main, *compiled.baseline]
    if compiled.coverage is not None:
        stmts.append(compiled.coverage)
    return [by_name[s.name] for s in stmts]


class _AccessGuardMixin:
    """为测试临时登记 ``board`` / ``share`` 访问检查，退出时恢复原状。"""

    def _install_access_checks(self, *, allow_detail_share: bool = True) -> None:
        self._saved_checks = dict(access._checks)

        def _check_board(ctx: AccessContext) -> Granted:
            if ctx.board_id is not None:
                found = db_rows(
                    "SELECT owner_id, archived_at FROM board WHERE id = %s", [ctx.board_id]
                )
                if not found:
                    raise Problem("NOT_FOUND")
                if found[0]["archived_at"] is not None:
                    raise Problem("BOARD_ARCHIVED")
                if ctx.actor in ("user", "agent") and found[0]["owner_id"] != ctx.user_id:
                    raise Problem("NOT_FOUND")
                return Granted(owner_id=found[0]["owner_id"], allow_detail=True)
            assert ctx.user_id is not None
            return Granted(owner_id=ctx.user_id, allow_detail=True)

        def _check_share(ctx: AccessContext) -> Granted:
            assert ctx.share is not None and ctx.board_id is not None
            found = db_rows("SELECT owner_id, archived_at FROM board WHERE id = %s", [ctx.board_id])
            if not found or found[0]["archived_at"] is not None:
                raise Problem("SHARE_ENDED")
            return Granted(
                owner_id=found[0]["owner_id"],
                allow_detail=ctx.share.allow_detail and allow_detail_share,
            )

        access.register("board", _check_board)
        access.register("share", _check_share)

    def _restore_access_checks(self) -> None:
        access._checks.clear()
        access._checks.update(self._saved_checks)


# ---------------------------------------------------------------- 1. 并发、排队与租约测试
class QueueAndConcurrencyTests(_AccessGuardMixin, RealDbTestCase):
    """覆盖单来源并发上限、FIFO 排队超时、排队上限、租约过期让位、单用户上限与复核不让名额。"""

    def setUp(self) -> None:
        super().setUp()
        self._install_access_checks()
        self.admin = _make_user("boss", "admin", display_name="周岩")
        self.member = _make_user("linxia", "member", display_name="林夏")

    def tearDown(self) -> None:
        self._restore_access_checks()
        super().tearDown()

    def _user_ctx(self, board_id: UUID) -> AccessContext:
        return AccessContext(
            actor="user",
            process="web",
            user_id=self.member.id,
            session_epoch=self.member.session_epoch,
            board_id=board_id,
        )

    def test_source_concurrency_limit_two_with_six_threads(self) -> None:
        env = _setup_mock_source(self.admin, self.member, max_concurrency=2)
        compiled = compile_plan(
            env["analysis"],
            env["analysis"].plan("pl_net"),
            catalog_resolve.load(env["source"].id, env["structure_id"]),
            resolve_params(env["analysis"].plan("pl_net"), {}, timezone="Asia/Shanghai"),
        )
        seq_rows = _ordered_rows_for_compiled(compiled, _matching_net_results())

        lock = threading.Lock()
        active = 0
        max_active = 0
        max_db_running = 0

        @contextmanager
        def fake_open(source_id, *, mode, timeout_ms, file_version_id=None):
            nonlocal active, max_active, max_db_running
            with lock:
                active += 1
                max_active = max(max_active, active)
            db_running = db_rows(
                "SELECT count(*) AS cnt FROM query_execution "
                "WHERE source_id = %s AND status = 'running'",
                [source_id],
            )[0]["cnt"]
            with lock:
                max_db_running = max(max_db_running, db_running)
            time.sleep(0.12)
            try:
                yield _FakeSession(kind="postgresql", mode=mode, queue_of_rows=seq_rows)
            finally:
                with lock:
                    active -= 1

        req = RunRequest(
            analysis=env["analysis"],
            plan_id="pl_net",
            target=env["target"],
            purpose="render",
        )
        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(engines, "open_session", side_effect=fake_open),
        ):
            results = in_threads(
                6, lambda _: query_service.run_plan_sync(req, self._user_ctx(env["board"].id))
            )

        self.assertEqual(len(results), 6)
        self.assertTrue(all(r.rows == [["乙", "100.00", 1], ["甲", "70.00", 1]] for r in results))
        self.assertLessEqual(max_active, 2)
        self.assertEqual(max_active, 2)
        self.assertLessEqual(max_db_running, 2)
        self.assertEqual(
            QueryExecution.objects.filter(source_id=env["source"].id, status="succeeded").count(),
            6,
        )

    def test_queue_timeout_returns_source_busy_with_retry_after(self) -> None:
        env = _setup_mock_source(self.admin, self.member, max_concurrency=1)
        # 预占唯一的并发名额
        execute(
            """
            INSERT INTO query_execution (
                id, purpose, actor_kind, source_id, status, process,
                queued_at, started_at, lease_expires_at
            ) VALUES (
                %s, 'render', 'system', %s, 'running', 'web',
                now(), now(), now() + interval '5 minutes'
            )
            """,
            [new_uuid(), env["source"].id],
        )

        req = RunRequest(
            analysis=env["analysis"],
            plan_id="pl_net",
            target=env["target"],
            purpose="render",
        )
        ctx = self._user_ctx(env["board"].id)
        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(limits, "QUEUE_WAIT_S", 0.2),
        ):
            with self.assertRaises(Problem) as sync_err:
                query_service.run_plan_sync(req, ctx)
            self.assertEqual(sync_err.exception.code, "SOURCE_BUSY")
            self.assertEqual(sync_err.exception.status, 429)
            self.assertIsNotNone(sync_err.exception.retry_after)
            self.assertGreater(sync_err.exception.retry_after, 0)

            with self.assertRaises(Problem) as async_err:
                asyncio.run(query_service.run_plan(req, ctx))
            self.assertEqual(async_err.exception.code, "SOURCE_BUSY")
            self.assertIsNotNone(async_err.exception.retry_after)

        busy_rows = QueryExecution.objects.filter(
            source_id=env["source"].id, status="failed", error_code="SOURCE_BUSY"
        )
        self.assertEqual(busy_rows.count(), 2)

    def test_queue_cap_and_expired_lease_auto_yield(self) -> None:
        env = _setup_mock_source(self.admin, self.member, max_concurrency=1)
        # 1. 队列已满（设为 2）立即拒绝，不等待 30 秒
        for _ in range(2):
            execute(
                """
                INSERT INTO query_execution (
                    id, purpose, actor_kind, source_id, status, process,
                    queued_at, lease_expires_at
                ) VALUES (
                    %s, 'render', 'system', %s, 'queued', 'web',
                    now(), now() + interval '5 minutes'
                )
                """,
                [new_uuid(), env["source"].id],
            )
        req = RunRequest(
            analysis=env["analysis"],
            plan_id="pl_net",
            target=env["target"],
            purpose="render",
        )
        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(limits, "QUEUE_MAX_PER_SOURCE", 2),
            self.assertRaises(Problem) as cap_err,
        ):
            query_service.run_plan_sync(req, self._user_ctx(env["board"].id))
        self.assertEqual(cap_err.exception.code, "SOURCE_BUSY")
        self.assertIsNotNone(cap_err.exception.retry_after)
        self.assertEqual(
            QueryExecution.objects.filter(
                source_id=env["source"].id, status="rejected", error_code="SOURCE_BUSY"
            ).count(),
            1,
        )

        # 2. 让过期 running 与过期 queued 自动让位
        execute("DELETE FROM query_execution WHERE source_id = %s", [env["source"].id])
        execute(
            """
            INSERT INTO query_execution (
                id, purpose, actor_kind, source_id, status, process,
                queued_at, started_at, lease_expires_at
            ) VALUES (
                %s, 'render', 'system', %s, 'running', 'web',
                now() - interval '2 minutes', now() - interval '2 minutes', now() - interval '10 seconds'
            )
            """,
            [new_uuid(), env["source"].id],
        )
        execute(
            """
            INSERT INTO query_execution (
                id, purpose, actor_kind, source_id, status, process,
                queued_at, lease_expires_at
            ) VALUES (
                %s, 'render', 'system', %s, 'queued', 'web',
                now() - interval '1 minute', now() - interval '5 seconds'
            )
            """,
            [new_uuid(), env["source"].id],
        )

        compiled = compile_plan(
            env["analysis"],
            env["analysis"].plan("pl_net"),
            catalog_resolve.load(env["source"].id, env["structure_id"]),
            resolve_params(env["analysis"].plan("pl_net"), {}, timezone="Asia/Shanghai"),
        )
        seq_rows = _ordered_rows_for_compiled(compiled, _matching_net_results())

        @contextmanager
        def ok_open(source_id, *, mode, timeout_ms, file_version_id=None):
            yield _FakeSession(kind="postgresql", mode=mode, queue_of_rows=seq_rows)

        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(engines, "open_session", side_effect=ok_open),
        ):
            res = query_service.run_plan_sync(req, self._user_ctx(env["board"].id))
        self.assertEqual(res.rows, [["乙", "100.00", 1], ["甲", "70.00", 1]])

    def test_per_user_concurrency_limit_across_sources(self) -> None:
        env1 = _setup_mock_source(self.admin, self.member, name="来源一", max_concurrency=10)
        env2 = _setup_mock_source(self.admin, self.member, name="来源二", max_concurrency=10)
        rows_by_src = {}
        for env in (env1, env2):
            comp = compile_plan(
                env["analysis"],
                env["analysis"].plan("pl_net"),
                catalog_resolve.load(env["source"].id, env["structure_id"]),
                resolve_params(env["analysis"].plan("pl_net"), {}, timezone="Asia/Shanghai"),
            )
            rows_by_src[env["source"].id] = _ordered_rows_for_compiled(
                comp, _matching_net_results()
            )

        lock = threading.Lock()
        active = 0
        max_active = 0

        @contextmanager
        def fake_open(source_id, *, mode, timeout_ms, file_version_id=None):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.12)
            try:
                yield _FakeSession(
                    kind="postgresql", mode=mode, queue_of_rows=rows_by_src[source_id]
                )
            finally:
                with lock:
                    active -= 1

        def work(idx: int):
            env = env1 if idx % 2 == 0 else env2
            req = RunRequest(
                analysis=env["analysis"],
                plan_id="pl_net",
                target=env["target"],
                purpose="render",
            )
            return query_service.run_plan_sync(req, self._user_ctx(env["board"].id))

        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(limits, "USER_CONCURRENT_QUERIES", 2),
            mock.patch.object(engines, "open_session", side_effect=fake_open),
        ):
            results = in_threads(4, work)

        self.assertEqual(len(results), 4)
        self.assertLessEqual(max_active, 2)
        self.assertEqual(max_active, 2)

    def test_recheck_round2_keeps_slot_from_queued_waiter(self) -> None:
        env = _setup_mock_source(
            self.admin, self.member, max_concurrency=1, read_consistency="live"
        )
        comp = compile_plan(
            env["analysis"],
            env["analysis"].plan("pl_net"),
            catalog_resolve.load(env["source"].id, env["structure_id"]),
            resolve_params(env["analysis"].plan("pl_net"), {}, timezone="Asia/Shanghai"),
        )
        bad_rows = _ordered_rows_for_compiled(comp, _mismatched_net_results())
        ok_rows = _ordered_rows_for_compiled(comp, _matching_net_results())

        round1_started = threading.Event()
        waiter_queued = threading.Event()
        events_order: list[str] = []
        call_no = 0
        lock = threading.Lock()

        @contextmanager
        def fake_open(source_id, *, mode, timeout_ms, file_version_id=None):
            nonlocal call_no
            with lock:
                call_no += 1
                mine = call_no
            if mine == 1:
                events_order.append("A_round1")
                round1_started.set()
                waiter_queued.wait(5)
                yield _FakeSession(kind="postgresql", mode="live", queue_of_rows=bad_rows)
            elif mine == 2:
                events_order.append("A_round2")
                time.sleep(0.1)
                yield _FakeSession(kind="postgresql", mode="live", queue_of_rows=ok_rows)
            else:
                events_order.append("B_round1")
                yield _FakeSession(kind="postgresql", mode="live", queue_of_rows=ok_rows)

        req = RunRequest(
            analysis=env["analysis"],
            plan_id="pl_net",
            target=env["target"],
            purpose="render",
        )
        ctx = self._user_ctx(env["board"].id)

        def run_a():
            return query_service.run_plan_sync(req, ctx)

        def run_b():
            round1_started.wait(5)
            # 启动一个监控确认 B 已进入 queued 再放行 A 完成第 1 轮
            t = threading.Thread(
                target=lambda: (time.sleep(0.08), waiter_queued.set()), daemon=True
            )
            t.start()
            return query_service.run_plan_sync(req, ctx)

        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(engines, "open_session", side_effect=fake_open),
        ):
            out = in_threads(2, lambda i: run_a() if i == 0 else run_b())

        # 第 2 轮复核必须紧接第 1 轮拿到同一名额，排队中的 B 只能等 A 复核结束才执行
        self.assertEqual(events_order, ["A_round1", "A_round2", "B_round1"])
        self.assertEqual(out[0].rounds, 2)
        self.assertEqual(out[1].rounds, 1)

    def test_async_run_plan_concurrency_and_cancel_leaves_queue_cleanly(self) -> None:
        env = _setup_mock_source(self.admin, self.member, max_concurrency=1)
        blocker_id = new_uuid()
        execute(
            """
            INSERT INTO query_execution (
                id, purpose, actor_kind, source_id, status, process,
                queued_at, started_at, lease_expires_at
            ) VALUES (
                %s, 'render', 'system', %s, 'running', 'web',
                now(), now(), now() + interval '5 minutes'
            )
            """,
            [blocker_id, env["source"].id],
        )
        req = RunRequest(
            analysis=env["analysis"], plan_id="pl_net", target=env["target"], purpose="render"
        )
        ctx = self._user_ctx(env["board"].id)

        async def _cancel_while_queued() -> None:
            task = asyncio.create_task(query_service.run_plan(req, ctx))
            await asyncio.sleep(0.15)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            asyncio.run(_cancel_while_queued())

        self.assertEqual(
            QueryExecution.objects.filter(source_id=env["source"].id, status="cancelled").count(),
            1,
        )
        self.assertEqual(
            QueryExecution.objects.filter(source_id=env["source"].id, status="queued").count(),
            0,
        )


# ---------------------------------------------------------------- 2. 核对、复核与权限拦截测试
class VerificationAndSecurityTests(_AccessGuardMixin, RealDbTestCase):
    """覆盖数据库自动复核、文件直判失败、中途收回权限返回前拦截、依据不足与分享边界。"""

    def setUp(self) -> None:
        super().setUp()
        self._install_access_checks()
        self.admin = _make_user("boss", "admin", display_name="周岩")
        self.member = _make_user("linxia", "member", display_name="林夏")

    def tearDown(self) -> None:
        self._restore_access_checks()
        super().tearDown()

    def _user_ctx(self, board_id: UUID) -> AccessContext:
        return AccessContext(
            actor="user",
            process="web",
            user_id=self.member.id,
            session_epoch=self.member.session_epoch,
            board_id=board_id,
        )

    def _share_ctx(
        self, board_id: UUID, version_id: UUID, *, allow_detail: bool = True
    ) -> AccessContext:
        existing = ShareLink.objects.filter(board_id=board_id, revoked_at__isnull=True).first()
        if existing is None:
            existing = ShareLink.objects.create(
                board_id=board_id,
                version_id=version_id,
                secret_hash=os.urandom(32),
                secret_ciphertext=b"c" * 32,
                secret_nonce=b"n" * 12,
                key_version="k1",
                allow_detail=allow_detail,
                theme_accent="violet",
                theme_mode="light",
                created_id=self.member.id,
            )
        return AccessContext(
            actor="share",
            process="web",
            share=ShareScope(
                share_id=existing.id,
                scope_revision=1,
                row_scope=(),
                allow_detail=allow_detail,
            ),
            board_id=board_id,
            version_id=version_id,
        )

    def test_db_first_mismatch_auto_recheck_passes_with_rounds_two(self) -> None:
        env = _setup_mock_source(self.admin, self.member, read_consistency="live")
        comp = compile_plan(
            env["analysis"],
            env["analysis"].plan("pl_net"),
            catalog_resolve.load(env["source"].id, env["structure_id"]),
            resolve_params(env["analysis"].plan("pl_net"), {}, timezone="Asia/Shanghai"),
        )
        bad_rows = _ordered_rows_for_compiled(comp, _mismatched_net_results())
        ok_rows = _ordered_rows_for_compiled(comp, _matching_net_results())

        opens = 0

        @contextmanager
        def fake_open(source_id, *, mode, timeout_ms, file_version_id=None):
            nonlocal opens
            opens += 1
            yield _FakeSession(
                kind="postgresql",
                mode="live",
                queue_of_rows=bad_rows if opens == 1 else ok_rows,
            )

        req = RunRequest(
            analysis=env["analysis"], plan_id="pl_net", target=env["target"], purpose="preview"
        )
        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(engines, "open_session", side_effect=fake_open),
        ):
            result = query_service.run_plan_sync(req, self._user_ctx(env["board"].id))

        self.assertEqual(opens, 2)
        self.assertEqual(result.rounds, 2)
        self.assertEqual(result.read_mode, "live")
        self.assertEqual(result.rows, [["乙", "100.00", 1], ["甲", "70.00", 1]])
        self.assertEqual(result.totals, [None, "170.00", 2])
        self.assertEqual(result.coverage, {"state": "partial", "latest": "2026-12-20T21:46:00"})

        execs = list(QueryExecution.objects.filter(source_id=env["source"].id).order_by("round"))
        self.assertEqual(len(execs), 2)
        r1, r2 = execs
        self.assertEqual((r1.round, r1.retry_id, r1.status), (1, None, "failed"))
        self.assertEqual((r2.round, r2.retry_id, r2.status), (2, r1.id, "succeeded"))
        vr1 = VerificationResult.objects.get(execution_id=r1.id)
        vr2 = VerificationResult.objects.get(execution_id=r2.id)
        self.assertEqual((vr1.status, vr1.reason_code), ("inconclusive", "MISMATCH_FIRST"))
        self.assertTrue(vr1.diff_sample)
        self.assertIsNotNone(vr1.diff_expires_at)
        self.assertEqual((vr2.status, vr2.reason_code), ("passed", None))

    def test_db_persistent_mismatch_returns_inconclusive_without_round_three(self) -> None:
        env = _setup_mock_source(self.admin, self.member, read_consistency="live")
        comp = compile_plan(
            env["analysis"],
            env["analysis"].plan("pl_net"),
            catalog_resolve.load(env["source"].id, env["structure_id"]),
            resolve_params(env["analysis"].plan("pl_net"), {}, timezone="Asia/Shanghai"),
        )
        bad_rows = _ordered_rows_for_compiled(comp, _mismatched_net_results())
        opens = 0

        @contextmanager
        def fake_open(source_id, *, mode, timeout_ms, file_version_id=None):
            nonlocal opens
            opens += 1
            yield _FakeSession(kind="postgresql", mode="live", queue_of_rows=bad_rows)

        req = RunRequest(
            analysis=env["analysis"], plan_id="pl_net", target=env["target"], purpose="preview"
        )
        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(engines, "open_session", side_effect=fake_open),
            self.assertRaises(Problem) as caught,
        ):
            query_service.run_plan_sync(req, self._user_ctx(env["board"].id))

        self.assertEqual(opens, 2)
        exc = caught.exception
        self.assertEqual(exc.code, "VERIFICATION_INCONCLUSIVE")
        self.assertTrue(exc.details["same_diff"])
        self.assertIn("关系和口径", exc.detail)
        self.assertTrue(exc.details["diff"])
        self.assertNotIn("rows", exc.details)

        execs = list(QueryExecution.objects.filter(source_id=env["source"].id).order_by("round"))
        self.assertEqual(len(execs), 2)
        self.assertEqual(execs[1].id, decode_id("execution", exc.details["execution_id"]))
        vr1 = VerificationResult.objects.get(execution_id=execs[0].id)
        vr2 = VerificationResult.objects.get(execution_id=execs[1].id)
        self.assertEqual((vr1.status, vr1.reason_code), ("inconclusive", "MISMATCH_FIRST"))
        self.assertEqual((vr2.status, vr2.reason_code), ("inconclusive", "MISMATCH_AGAIN"))

        # 分享访客触发不一致时不返回 diff
        ver = BoardVersion.objects.create(
            board_id=env["board"].id,
            version_no=1,
            source_id=env["source"].id,
            structure_id=env["structure_id"],
            analysis=env["analysis"].to_json(),
            page={"schema": "tao.page/1.0", "pages": [], "panels": []},
            interaction={"schema": "tao.interaction/1.0", "variables": [], "rules": []},
            content_hash="h1",
            created_id=self.member.id,
        )
        opens = 0
        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(engines, "open_session", side_effect=fake_open),
            self.assertRaises(Problem) as share_err,
        ):
            query_service.run_plan_sync(
                replace(req, purpose="render"), self._share_ctx(env["board"].id, ver.id)
            )
        self.assertEqual(share_err.exception.code, "VERIFICATION_INCONCLUSIVE")
        self.assertNotIn("diff", share_err.exception.details)

    def test_file_source_mismatch_fails_directly_without_recheck(self) -> None:
        env = _setup_mock_source(self.admin, self.member, name="月度台账", kind="csv")
        plan = env["analysis"].plan("pl_net")
        assert plan is not None

        class _MockFileCompiled:
            def __init__(self) -> None:
                self.plan = plan
                self.columns = (
                    ColumnInfo("ou_region", "text", "区域"),
                    ColumnInfo("ou_net", "decimal", "实收", "CNY", 2),
                )
                self.main = (Statement("main", sa.select(sa.literal(1)), 100),)
                self.baseline = (Statement("base", sa.select(sa.literal(1)), 100),)
                self.coverage = None

            def combined(self) -> Statement:
                return self.main[0]

            def split(self, rows):
                return {"main": rows}

            def judge(self, results) -> Verdict:
                return Verdict(
                    status="mismatch",
                    checks=[
                        {
                            "code": "group_values",
                            "label": "各组指标值",
                            "result": "failed",
                            "baseline": "2 组",
                            "actual": "2 组",
                            "note": "不符",
                        }
                    ],
                    diff=[
                        {
                            "group": ["甲"],
                            "values": [
                                {
                                    "label": "实收",
                                    "baseline": "70.00",
                                    "actual": "100.00",
                                    "delta": "30.00",
                                }
                            ],
                        }
                    ],
                )

            def assemble(self, results) -> Assembled:
                raise AssertionError("核对失败绝不能调用 assemble")

        opens = 0

        @contextmanager
        def fake_open(source_id, *, mode, timeout_ms, file_version_id=None):
            nonlocal opens
            opens += 1
            self.assertEqual(mode, "file")
            self.assertEqual(file_version_id, env["file_version_id"])
            yield _FakeSession(kind="csv", mode="file", queue_of_rows=[[(1,)], [(1,)]])

        req = RunRequest(
            analysis=env["analysis"], plan_id="pl_net", target=env["target"], purpose="preview"
        )
        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch("tao.query.execute.compile_plan", return_value=_MockFileCompiled()),
            mock.patch.object(engines, "open_session", side_effect=fake_open),
            self.assertRaises(Problem) as caught,
        ):
            query_service.run_plan_sync(req, self._user_ctx(env["board"].id))

        self.assertEqual(opens, 1)
        self.assertEqual(caught.exception.code, "VERIFICATION_FAILED")
        self.assertEqual(len(caught.exception.details["diff"]), 1)

        execs = list(QueryExecution.objects.filter(source_id=env["source"].id))
        self.assertEqual(len(execs), 1)
        self.assertEqual(
            (execs[0].round, execs[0].consistency, execs[0].status), (1, "file", "failed")
        )
        vr = VerificationResult.objects.get(execution_id=execs[0].id)
        self.assertEqual(vr.status, "failed")
        self.assertEqual(len(vr.diff_sample), 1)

    def test_mid_flight_field_revocation_blocked_before_return(self) -> None:
        env = _setup_mock_source(self.admin, self.member)
        comp = compile_plan(
            env["analysis"],
            env["analysis"].plan("pl_net"),
            catalog_resolve.load(env["source"].id, env["structure_id"]),
            resolve_params(env["analysis"].plan("pl_net"), {}, timezone="Asia/Shanghai"),
        )
        ok_rows = _ordered_rows_for_compiled(comp, _matching_net_results())
        revoked = False

        def revoke_during_fetch(idx: int) -> None:
            nonlocal revoked
            if idx == 0 and not revoked:
                revoked = True
                # 查询中途管理员关闭 paid_cents 字段并递增 grant_epoch
                CatalogField.objects.filter(id=env["fields"][("orders", "paid_cents")].id).update(
                    is_open=False
                )
                execute(
                    "UPDATE data_source SET grant_epoch = grant_epoch + 1 WHERE id = %s",
                    [env["source"].id],
                )

        @contextmanager
        def fake_open(source_id, *, mode, timeout_ms, file_version_id=None):
            yield _FakeSession(
                kind="postgresql", mode=mode, queue_of_rows=ok_rows, on_fetch=revoke_during_fetch
            )

        req = RunRequest(
            analysis=env["analysis"], plan_id="pl_net", target=env["target"], purpose="render"
        )
        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(engines, "open_session", side_effect=fake_open),
            self.assertRaises(Problem) as caught,
        ):
            query_service.run_plan_sync(req, self._user_ctx(env["board"].id))

        self.assertEqual(caught.exception.code, "ACCESS_REVOKED")
        qe = QueryExecution.objects.get(source_id=env["source"].id)
        self.assertEqual(qe.status, "rejected")
        self.assertEqual(qe.error_code, "ACCESS_REVOKED")
        self.assertIsNone(qe.row_count)

    def test_revocation_before_round_two_stops_recheck(self) -> None:
        env = _setup_mock_source(self.admin, self.member, read_consistency="live")
        comp = compile_plan(
            env["analysis"],
            env["analysis"].plan("pl_net"),
            catalog_resolve.load(env["source"].id, env["structure_id"]),
            resolve_params(env["analysis"].plan("pl_net"), {}, timezone="Asia/Shanghai"),
        )
        bad_rows = _ordered_rows_for_compiled(comp, _mismatched_net_results())
        opens = 0

        def revoke_grant_after_first(idx: int) -> None:
            if idx == 0:
                execute(
                    "UPDATE source_grant SET revoked_at = now(), end_reason = 'revoked' "
                    "WHERE source_id = %s AND user_id = %s",
                    [env["source"].id, self.member.id],
                )
                execute(
                    "UPDATE data_source SET grant_epoch = grant_epoch + 1 WHERE id = %s",
                    [env["source"].id],
                )

        @contextmanager
        def fake_open(source_id, *, mode, timeout_ms, file_version_id=None):
            nonlocal opens
            opens += 1
            yield _FakeSession(
                kind="postgresql",
                mode="live",
                queue_of_rows=bad_rows,
                on_fetch=revoke_grant_after_first,
            )

        req = RunRequest(
            analysis=env["analysis"], plan_id="pl_net", target=env["target"], purpose="render"
        )
        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(engines, "open_session", side_effect=fake_open),
            self.assertRaises(Problem) as caught,
        ):
            query_service.run_plan_sync(req, self._user_ctx(env["board"].id))

        self.assertEqual(caught.exception.code, "ACCESS_REVOKED")
        self.assertEqual(opens, 1)
        execs = list(QueryExecution.objects.filter(source_id=env["source"].id).order_by("round"))
        self.assertEqual(len(execs), 2)
        self.assertEqual(execs[0].status, "failed")
        self.assertEqual(
            (execs[1].round, execs[1].status, execs[1].error_code),
            (2, "rejected", "ACCESS_REVOKED"),
        )

    def test_missing_business_identity_raises_verification_insufficient(self) -> None:
        env = _setup_mock_source(self.admin, self.member, confirm_identity=False)
        req = RunRequest(
            analysis=env["analysis"], plan_id="pl_net", target=env["target"], purpose="preview"
        )
        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            self.assertRaises(Problem) as caught,
        ):
            query_service.run_plan_sync(req, self._user_ctx(env["board"].id))

        self.assertEqual(caught.exception.code, "VERIFICATION_INSUFFICIENT")
        self.assertTrue(caught.exception.details["unverified"])
        exec_id = decode_id("execution", caught.exception.details["execution_id"])
        qe = QueryExecution.objects.get(id=exec_id)
        self.assertEqual((qe.status, qe.error_code), ("failed", "VERIFICATION_INSUFFICIENT"))
        vr = VerificationResult.objects.get(execution_id=exec_id)
        self.assertEqual(vr.status, "insufficient")

        detail = audit_view.get_execution(exec_id, owner_id=self.member.id)
        self.assertEqual(detail["verification"], "insufficient")
        self.assertTrue(detail["unverified"])

    def test_maintenance_share_detail_relation_rejected_and_statement_mode(self) -> None:
        env = _setup_mock_source(self.admin, self.member, read_consistency="statement")
        ver = BoardVersion.objects.create(
            board_id=env["board"].id,
            version_no=1,
            source_id=env["source"].id,
            structure_id=env["structure_id"],
            analysis=env["analysis"].to_json(),
            page={"schema": "tao.page/1.0", "pages": [], "panels": []},
            interaction={"schema": "tao.interaction/1.0", "variables": [], "rules": []},
            content_hash="h_stmt",
            created_id=self.member.id,
        )

        # 1. 分享 allow_detail=False 拦截明细计划
        detail_req = RunRequest(
            analysis=env["analysis"], plan_id="pl_detail", target=env["target"], purpose="render"
        )
        with self.assertRaises(Problem) as detail_err:
            query_service.run_plan_sync(
                detail_req, self._share_ctx(env["board"].id, ver.id, allow_detail=False)
            )
        self.assertEqual(detail_err.exception.code, "ACCESS_REVOKED")

        # 2. 维护中：登录用户报 SOURCE_PAUSED，分享访客报 SHARE_PAUSED
        DataSource.objects.filter(id=env["source"].id).update(status="maintenance")
        net_req = RunRequest(
            analysis=env["analysis"], plan_id="pl_net", target=env["target"], purpose="render"
        )
        with self.assertRaises(Problem) as u_paused:
            query_service.run_plan_sync(net_req, self._user_ctx(env["board"].id))
        self.assertEqual(u_paused.exception.code, "SOURCE_PAUSED")
        with self.assertRaises(Problem) as s_paused:
            query_service.run_plan_sync(net_req, self._share_ctx(env["board"].id, ver.id))
        self.assertEqual(s_paused.exception.code, "SHARE_PAUSED")
        DataSource.objects.filter(id=env["source"].id).update(status="active")

        # 3. 关系被拒绝报 RELATION_REJECTED
        RelationConfirmation.objects.filter(relation_id=env["relation"].id).update(
            status="rejected"
        )
        with self.assertRaises(Problem) as rej_err:
            query_service.run_plan_sync(net_req, self._user_ctx(env["board"].id))
        self.assertEqual(rej_err.exception.code, "RELATION_REJECTED")
        RelationConfirmation.objects.filter(relation_id=env["relation"].id).update(
            status="confirmed"
        )

        # 4. statement 模式走 combined() + split()，且 notices 仅 preview 可见
        res_with_orphan = _matching_net_results()
        res_with_orphan["base_ru_ru_refund_orphan"] = [(2, 500)]
        comp = compile_plan(
            env["analysis"],
            env["analysis"].plan("pl_net"),
            catalog_resolve.load(env["source"].id, env["structure_id"]),
            resolve_params(env["analysis"].plan("pl_net"), {}, timezone="Asia/Shanghai"),
        )
        # 构造合并行：(tag, c0, c1, ...)
        max_cols = max(len(spec.schema) for spec in comp._all_specs)
        combined_rows: list[tuple[Any, ...]] = []
        for spec in comp._all_specs:
            for r in res_with_orphan[spec.statement.name]:
                padded = [None if v is None else str(v) for v in r] + [None] * (max_cols - len(r))
                combined_rows.append((spec.statement.name, *padded))

        @contextmanager
        def stmt_open(source_id, *, mode, timeout_ms, file_version_id=None):
            self.assertEqual(mode, "live")
            yield _FakeSession(kind="postgresql", mode="live", queue_of_rows=[combined_rows])

        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(engines, "open_session", side_effect=stmt_open),
        ):
            preview_res = query_service.run_plan_sync(
                replace(net_req, purpose="preview"), self._user_ctx(env["board"].id)
            )
            render_res = query_service.run_plan_sync(
                replace(net_req, purpose="render"), self._user_ctx(env["board"].id)
            )
        self.assertEqual(preview_res.read_mode, "snapshot")
        self.assertEqual(len(preview_res.notices), 1)
        self.assertEqual(preview_res.notices[0]["kind"], "orphan_rows")
        self.assertEqual(render_res.notices, ())


# ---------------------------------------------------------------- 3. 统计工具、执行审计与 7 个路由测试
class HelpersAuditAndRoutesTests(_AccessGuardMixin, RealDbTestCase):
    """覆盖 members/key_stats/match_stats/column_totals/diff_for、执行审计分页与全部 7 个接口。"""

    def setUp(self) -> None:
        super().setUp()
        self._install_access_checks()
        self.admin = _make_user("boss", "admin", display_name="周岩")
        self.member = _make_user("linxia", "member", display_name="林夏")
        self.other = _make_user("other", "member", display_name="王五")
        self.client = _login("linxia")
        self.other_client = _login("other")

    def tearDown(self) -> None:
        self._restore_access_checks()
        super().tearDown()

    def _user_ctx(self, board_id: UUID) -> AccessContext:
        return AccessContext(
            actor="user",
            process="web",
            user_id=self.member.id,
            session_epoch=self.member.session_epoch,
            board_id=board_id,
        )

    def test_members_key_stats_match_stats_column_totals_and_diff_for(self) -> None:
        env = _setup_mock_source(self.admin, self.member, allow_sampling=False)
        req = RunRequest(
            analysis=env["analysis"], plan_id="pl_net", target=env["target"], purpose="members"
        )

        # 1. members 超过 200 条截断并标记 truncated=True，检索词存摘要不留原文
        @contextmanager
        def mem_open(source_id, *, mode, timeout_ms, file_version_id=None):
            yield _FakeSession(
                kind="postgresql",
                mode="live",
                queue_of_rows=[[(f"区_{i:03d}",) for i in range(201)]],
            )

        with mock.patch.object(engines, "open_session", side_effect=mem_open):
            items, truncated = query_service.members_page(
                req, "pa_region", "敏感关键词", self._user_ctx(env["board"].id)
            )
            plain_items = query_service.members(
                req, "pa_region", "敏感关键词", self._user_ctx(env["board"].id)
            )
        self.assertTrue(truncated)
        self.assertEqual(len(items), 200)
        self.assertEqual(plain_items, items)
        mem_exec = QueryExecution.objects.filter(purpose="members").first()
        assert mem_exec is not None
        self.assertNotIn("敏感关键词", json.dumps(mem_exec.params, ensure_ascii=False))

        # 2. key_stats
        @contextmanager
        def ks_open(source_id, *, mode, timeout_ms, file_version_id=None):
            yield _FakeSession(
                kind="postgresql", mode="live", queue_of_rows=[[(100, 100, 0)], [(100, 80, 5)]]
            )

        with mock.patch.object(engines, "open_session", side_effect=ks_open):
            ks = query_service.key_stats(
                env["target"],
                env["refs"]["tb_orders"],
                [[env["refs"]["fd_o_id"]], [env["refs"]["fd_o_region"]]],
            )
        self.assertEqual(len(ks), 2)
        self.assertTrue(ks[0].unique)
        self.assertFalse(ks[1].unique)
        self.assertEqual((ks[1].rows, ks[1].distinct, ks[1].null_rows), (100, 80, 5))

        # 3. match_stats：未允许采样时 samples>0 报 SAMPLING_NOT_ALLOWED，打开采样后最多 5 条
        pair = (env["refs"]["fd_r_order"], env["refs"]["fd_o_id"])
        with self.assertRaises(Problem) as no_sample:
            query_service.match_stats(env["target"], [pair], samples=5)
        self.assertEqual(no_sample.exception.code, "SAMPLING_NOT_ALLOWED")

        CatalogTable.objects.filter(source_id=env["source"].id).update(allow_sampling=True)

        @contextmanager
        def ms_open(source_id, *, mode, timeout_ms, file_version_id=None):
            yield _FakeSession(
                kind="postgresql",
                mode="live",
                queue_of_rows=[[(50, 48, 1)], [(100, 100, 0)], [("1", "1"), ("2", "2")]],
            )

        with mock.patch.object(engines, "open_session", side_effect=ms_open):
            ms = query_service.match_stats(env["target"], [pair], samples=5)
        self.assertEqual((ms.from_rows, ms.matched_rows, ms.null_keys), (50, 48, 1))
        self.assertTrue(ms.target_unique)
        self.assertEqual(ms.samples, (("1", "1"), ("2", "2")))

        # 4. column_totals：按存储指数换算成元
        @contextmanager
        def tot_open(source_id, *, mode, timeout_ms, file_version_id=None):
            yield _FakeSession(kind="postgresql", mode="live", queue_of_rows=[[(50203248,)]])

        with mock.patch.object(engines, "open_session", side_effect=tot_open):
            totals = query_service.column_totals(env["target"], [env["refs"]["fd_o_paid"]])
        self.assertEqual(totals, {env["refs"]["fd_o_paid"]: "502032.48"})

        # 5. diff_for：30 天内返回，过期后为空
        ex_id = new_uuid()
        QueryExecution.objects.create(
            id=ex_id,
            purpose="preview",
            actor_kind="user",
            user_id=self.member.id,
            board_id=env["board"].id,
            source_id=env["source"].id,
            status="failed",
            process="web",
        )
        execute(
            """
            INSERT INTO verification_result (execution_id, status, checks, diff_sample, diff_expires_at)
            VALUES (%s, 'failed', '[]'::jsonb, '[{"group":["甲"],"values":[]}]'::jsonb, now() + interval '1 day')
            """,
            [ex_id],
        )
        self.assertEqual(len(query_service.diff_for(ex_id)), 1)
        execute(
            "UPDATE verification_result SET diff_expires_at = now() - interval '1 minute' WHERE execution_id = %s",
            [ex_id],
        )
        self.assertEqual(query_service.diff_for(ex_id), [])

    def test_audit_view_detail_field_masking_and_cursor_pagination(self) -> None:
        env = _setup_mock_source(self.admin, self.member)
        comp = compile_plan(
            env["analysis"],
            env["analysis"].plan("pl_net"),
            catalog_resolve.load(env["source"].id, env["structure_id"]),
            resolve_params(env["analysis"].plan("pl_net"), {}, timezone="Asia/Shanghai"),
        )
        ok_rows = _ordered_rows_for_compiled(comp, _matching_net_results())

        @contextmanager
        def ok_open(source_id, *, mode, timeout_ms, file_version_id=None):
            yield _FakeSession(kind="postgresql", mode=mode, queue_of_rows=ok_rows)

        req = RunRequest(
            analysis=env["analysis"], plan_id="pl_net", target=env["target"], purpose="preview"
        )
        exec_ids: list[UUID] = []
        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch.object(engines, "open_session", side_effect=ok_open),
        ):
            for _ in range(3):
                time.sleep(0.005)
                res = query_service.run_plan_sync(req, self._user_ctx(env["board"].id))
                exec_ids.append(res.execution_id)

        # 关闭 region 字段后，get_execution 只列出当前仍开放的字段，且不含结果行
        CatalogField.objects.filter(id=env["fields"][("orders", "region")].id).update(is_open=False)
        detail = audit_view.get_execution(exec_ids[-1], owner_id=self.member.id)
        self.assertEqual(detail["plan_title"], "各区实收")
        self.assertEqual(len(detail["calibers"]), 1)
        self.assertEqual(detail["calibers"][0]["term"], "实收")
        phys_names = {f["physical_name"] for f in detail["fields"]}
        self.assertNotIn("region", phys_names)
        self.assertIn("paid_cents", phys_names)
        self.assertNotIn("rows", detail)

        # 非所有者访问 404
        with self.assertRaises(Problem) as denied:
            audit_view.get_execution(exec_ids[-1], owner_id=self.other.id)
        self.assertEqual(denied.exception.code, "NOT_FOUND")

        # 游标分页从新到旧
        page1, cursor1 = audit_view.list_executions(
            env["board"].id, viewer_id=self.member.id, limit=2
        )
        self.assertEqual(len(page1), 2)
        self.assertIsNotNone(cursor1)
        self.assertEqual(
            [decode_id("execution", x["id"]) for x in page1],
            [exec_ids[2], exec_ids[1]],
        )
        page2, cursor2 = audit_view.list_executions(
            env["board"].id, viewer_id=self.member.id, cursor=cursor1, limit=2
        )
        self.assertEqual(len(page2), 1)
        self.assertIsNone(cursor2)
        self.assertEqual(decode_id("execution", page2[0]["id"]), exec_ids[0])

        # 篡改游标报 422
        with self.assertRaises(Problem) as bad_cursor:
            audit_view.list_executions(
                env["board"].id, viewer_id=self.member.id, cursor="bad-cursor-token", limit=2
            )
        self.assertEqual(bad_cursor.exception.code, "VALIDATION_FAILED")

    def test_all_seven_http_routes(self) -> None:
        env = _setup_mock_source(self.admin, self.member, read_consistency="live")
        ver = BoardVersion.objects.create(
            board_id=env["board"].id,
            version_no=1,
            source_id=env["source"].id,
            structure_id=env["structure_id"],
            analysis=env["analysis"].to_json(),
            page={"schema": "tao.page/1.0", "pages": [], "panels": []},
            interaction={"schema": "tao.interaction/1.0", "variables": [], "rules": []},
            content_hash="v1_hash",
            created_id=self.member.id,
        )
        defs_draft = Definitions(
            analysis=env["analysis"],
            page=PageDoc.model_validate({"schema": "tao.page/1.0", "pages": [], "panels": []}),
            interaction=Interaction.model_validate(
                {"schema": "tao.interaction/1.0", "variables": [], "rules": []}
            ),
            target=env["target"],
            binding_no=None,
        )
        defs_version = replace(defs_draft, binding_no=7)

        comp = compile_plan(
            env["analysis"],
            env["analysis"].plan("pl_net"),
            catalog_resolve.load(env["source"].id, env["structure_id"]),
            resolve_params(env["analysis"].plan("pl_net"), {}, timezone="Asia/Shanghai"),
        )
        ok_rows = _ordered_rows_for_compiled(comp, _matching_net_results())
        bad_rows = _ordered_rows_for_compiled(comp, _mismatched_net_results())
        bid_str = encode_id("board", env["board"].id)
        vid_str = encode_id("version", ver.id)

        def owned_board_mock(uid: UUID, bid: UUID, *, allow_archived: bool = False):
            if uid != self.member.id or bid != env["board"].id:
                raise Problem("NOT_FOUND")
            return env["board"]

        def owned_version_mock(uid: UUID, vid: UUID):
            if uid != self.member.id or vid != ver.id:
                raise Problem("NOT_FOUND")
            return ver

        @contextmanager
        def ok_open(source_id, *, mode, timeout_ms, file_version_id=None):
            yield _FakeSession(kind="postgresql", mode=mode, queue_of_rows=ok_rows)

        with (
            mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}),
            mock.patch("tao.boards.service.owned_board", side_effect=owned_board_mock),
            mock.patch("tao.boards.service.owned_version", side_effect=owned_version_mock),
            mock.patch("tao.boards.service.draft_definitions", return_value=defs_draft),
            mock.patch("tao.boards.service.version_definitions", return_value=defs_version),
        ):
            # 1. query_draft_plan
            with mock.patch.object(engines, "open_session", side_effect=ok_open):
                r1 = _send(self.client, "post", f"/boards/{bid_str}/draft/plans/pl_net/data", {})
            self.assertEqual(r1.status_code, 200, r1.content)
            body1 = r1.json()
            self.assertEqual(body1["verification"], "passed")
            self.assertEqual(body1["rows"], [["乙", "100.00", 1], ["甲", "70.00", 1]])
            self.assertEqual(body1["window"]["from"], "2026-12-01T00:00:00")
            exec_id_str = body1["execution_id"]

            # 1b. 排队超时经 HTTP 接口返回 429 SOURCE_BUSY 并附 Retry-After 头
            DataSource.objects.filter(id=env["source"].id).update(max_concurrency=1)
            blocker_id = new_uuid()
            execute(
                """
                INSERT INTO query_execution (
                    id, purpose, actor_kind, source_id, status, process,
                    queued_at, started_at, lease_expires_at
                ) VALUES (
                    %s, 'render', 'system', %s, 'running', 'web',
                    now(), now(), now() + interval '5 minutes'
                )
                """,
                [blocker_id, env["source"].id],
            )
            with mock.patch.object(limits, "QUEUE_WAIT_S", 0.15):
                r_busy = _send(
                    self.client, "post", f"/boards/{bid_str}/draft/plans/pl_net/data", {}
                )
            self.assertEqual(r_busy.status_code, 429, r_busy.content)
            self.assertEqual(r_busy.json()["code"], "SOURCE_BUSY")
            self.assertTrue(r_busy.headers.get("Retry-After"))
            execute("DELETE FROM query_execution WHERE id = %s", [blocker_id])
            DataSource.objects.filter(id=env["source"].id).update(max_concurrency=4)

            # 2. query_version_plan：binding_no 不符返回 409 DATA_VERSION_CHANGED，匹配返回 200
            r2_bad = _send(
                self.client,
                "post",
                f"/versions/{vid_str}/plans/pl_net/data",
                {"binding_no": 6},
            )
            self.assertEqual(r2_bad.status_code, 409)
            self.assertEqual(r2_bad.json()["code"], "DATA_VERSION_CHANGED")

            with mock.patch.object(engines, "open_session", side_effect=ok_open):
                r2_ok = _send(
                    self.client,
                    "post",
                    f"/versions/{vid_str}/plans/pl_net/data",
                    {"binding_no": 7},
                )
            self.assertEqual(r2_ok.status_code, 200, r2_ok.content)
            self.assertEqual(r2_ok.json()["rows"], [["乙", "100.00", 1], ["甲", "70.00", 1]])

            # 3 & 4. list_draft_members / list_version_members
            @contextmanager
            def mem_open(source_id, *, mode, timeout_ms, file_version_id=None):
                yield _FakeSession(
                    kind="postgresql", mode="live", queue_of_rows=[[("甲",), ("乙",)]]
                )

            with mock.patch.object(engines, "open_session", side_effect=mem_open):
                r3 = _send(
                    self.client, "get", f"/boards/{bid_str}/draft/plans/pl_net/members/pa_region"
                )
                r4 = _send(
                    self.client, "get", f"/versions/{vid_str}/plans/pl_net/members/pa_region"
                )
            self.assertEqual(r3.status_code, 200, r3.content)
            self.assertEqual(r3.json(), {"items": ["甲", "乙"], "truncated": False})
            self.assertEqual(r4.status_code, 200, r4.content)
            self.assertEqual(r4.json(), {"items": ["甲", "乙"], "truncated": False})

            # 5. get_execution（本人 200，他人 404）
            r5 = _send(self.client, "get", f"/executions/{exec_id_str}")
            self.assertEqual(r5.status_code, 200, r5.content)
            self.assertEqual(r5.json()["id"], exec_id_str)
            self.assertEqual(r5.json()["verification"], "passed")
            self.assertEqual(
                _send(self.other_client, "get", f"/executions/{exec_id_str}").status_code, 404
            )

            # 6. list_executions 分页
            r6 = _send(self.client, "get", f"/boards/{bid_str}/executions?limit=2")
            self.assertEqual(r6.status_code, 200, r6.content)
            self.assertEqual(len(r6.json()["items"]), 2)
            self.assertIsNotNone(r6.json()["next_cursor"])

            # 7. recheck_draft：pl_net 不一致失败，pl_detail 通过 -> 仍返回 200 并逐份列出
            detail_rows = [
                [(1, 1001, 1, "甲", 10000, 1)],  # main_detail
                [(1, 1001, 0, 0, 1, "甲", 10000)],  # base_detail
            ]
            recheck_calls = 0

            @contextmanager
            def recheck_open(source_id, *, mode, timeout_ms, file_version_id=None):
                nonlocal recheck_calls
                recheck_calls += 1
                if recheck_calls <= 2:
                    yield _FakeSession(kind="postgresql", mode="live", queue_of_rows=bad_rows)
                else:
                    yield _FakeSession(kind="postgresql", mode="live", queue_of_rows=detail_rows)

            with mock.patch.object(engines, "open_session", side_effect=recheck_open):
                r7 = _send(self.client, "post", f"/boards/{bid_str}/draft/recheck")
            self.assertEqual(r7.status_code, 200, r7.content)
            body7 = r7.json()
            self.assertEqual(body7["revision"], 3)
            by_pid = {p["plan_id"]: p for p in body7["plans"]}
            self.assertEqual(by_pid["pl_net"]["verification"], "inconclusive")
            self.assertEqual(by_pid["pl_net"]["error_code"], "VERIFICATION_INCONCLUSIVE")
            self.assertTrue(by_pid["pl_net"]["execution_id"])
            self.assertEqual(by_pid["pl_detail"]["verification"], "passed")
            self.assertIsNone(by_pid["pl_detail"]["error_code"])


# ---------------------------------------------------------------- 4. 真实 PG 16 与 MySQL 8.4 双库实测
def _live_engines() -> list[str]:
    return [e for e in enabled_samples() if e in ("pg", "my")]


def _build_live_sales_env(admin: UserAccount, member: UserAccount, engine: str) -> dict[str, Any]:
    """把真实 PG 16 / MySQL 8.4 样本库登记进平台库，并将文档四份示例计划映射到真实目录 ID。"""
    params = sample_params(engine)
    kind = KINDS[engine]
    source = DataSource.objects.create(
        name=f"真实样本_{engine}",
        kind=kind,
        scope="platform",
        status="draft",
        timezone="Asia/Shanghai",
        max_concurrency=4,
        timeout_ms=15_000,
        created_id=admin.id,
    )
    sealed = drivers.seal_password(source.id, params["password"])
    SourceConnection.objects.create(
        source_id=source.id,
        host=params["host"],
        port=params["port"],
        database_name=params["database_name"],
        schema_names=params["schema_names"],
        username=params["username"],
        secret_ciphertext=sealed.ciphertext,
        secret_nonce=sealed.nonce,
        key_version=sealed.key_version,
        tls_mode=params["tls_mode"],
        read_consistency="transaction",
        is_read_only=True,
    )

    raw = source_structure.read_structure(source.id)
    reg = catalog_structure.register(source.id, raw)
    structure_id = reg.structure_id
    DataSource.objects.filter(id=source.id).update(status="active")
    source.refresh_from_db()

    needed_tables = {
        "orders",
        "payments",
        "refunds",
        "stores",
        "customers",
        "cities",
        "regions",
    }
    tables = {
        t.physical_name: t
        for t in CatalogTable.objects.filter(source_id=source.id, physical_name__in=needed_tables)
    }
    CatalogTable.objects.filter(id__in=[t.id for t in tables.values()]).update(
        is_open=True, allow_detail=True, allow_sampling=True
    )
    fields = {
        (f.table.physical_name, f.physical_name): f
        for f in CatalogField.objects.select_related("table").filter(
            table_id__in=[t.id for t in tables.values()]
        )
    }
    CatalogField.objects.filter(id__in=[f.id for f in fields.values()]).update(is_open=True)

    # 设置金额列单位（分 -> 元）与时间列含义
    cent_fields = [
        fields[("orders", "due_cents")].id,
        fields[("payments", "amount_cents")].id,
        fields[("refunds", "amount_cents")].id,
    ]
    CatalogField.objects.filter(id__in=cent_fields).update(unit_code="CNY", unit_exponent=-2)
    dt_fields = [
        fields[("orders", "ordered_at")].id,
        fields[("payments", "paid_at")].id,
        fields[("refunds", "refunded_at")].id,
    ]
    CatalogField.objects.filter(id__in=dt_fields).update(time_basis="business")

    # 确认 7 张表的业务标识
    for tname, tbl in tables.items():
        bk = BusinessKey.objects.create(table_id=tbl.id, kind="identity", origin="declared")
        BusinessKeyField.objects.create(
            business_key_id=bk.id, field_id=fields[(tname, "id")].id, position=1
        )
        BusinessKeyConfirmation.objects.create(
            business_key_id=bk.id,
            table_id=tbl.id,
            kind="identity",
            structure_id=structure_id,
            status="confirmed",
            decided_id=admin.id,
        )

    # 确认 7 条关系及对应的 7 条引用键
    rel_specs = {
        "rl_payment_order": ("payments", "order_id", "orders", "id"),
        "rl_refund_payment": ("refunds", "payment_id", "payments", "id"),
        "rl_order_store": ("orders", "store_id", "stores", "id"),
        "rl_order_customer": ("orders", "customer_id", "customers", "id"),
        "rl_store_city": ("stores", "city_id", "cities", "id"),
        "rl_customer_city": ("customers", "city_id", "cities", "id"),
        "rl_city_region": ("cities", "region_id", "regions", "id"),
    }
    rel_map: dict[str, str] = {}
    for old_rel_id, (ft, fc, tt, tc) in rel_specs.items():
        rel = Relation.objects.create(
            source_id=source.id,
            from_table_id=tables[ft].id,
            to_table_id=tables[tt].id,
            cardinality="many_to_one",
            origin="declared",
        )
        RelationKeyPair.objects.create(
            relation_id=rel.id,
            from_field_id=fields[(ft, fc)].id,
            to_field_id=fields[(tt, tc)].id,
            position=1,
        )
        RelationConfirmation.objects.create(
            relation_id=rel.id,
            structure_id=structure_id,
            status="confirmed",
            decided_id=admin.id,
        )
        rel_map[old_rel_id] = encode_id("relation", rel.id)

        ref_bk = BusinessKey.objects.create(
            table_id=tables[ft].id,
            kind="reference",
            target_table_id=tables[tt].id,
            origin="declared",
        )
        BusinessKeyField.objects.create(
            business_key_id=ref_bk.id,
            field_id=fields[(ft, fc)].id,
            target_field_id=fields[(tt, tc)].id,
            position=1,
        )
        BusinessKeyConfirmation.objects.create(
            business_key_id=ref_bk.id,
            table_id=tables[ft].id,
            kind="reference",
            target_table_id=tables[tt].id,
            structure_id=structure_id,
            status="confirmed",
            decided_id=admin.id,
        )

    SourceGrant.objects.create(source_id=source.id, user_id=member.id, granted_id=admin.id)

    # 把文档示例计划中的可读 ID 替换成平台库真实编码 ID
    id_map = {
        "src_sales": encode_id("source", source.id),
        "st_sales_3": encode_id("structure", structure_id),
        "tb_orders": encode_id("table", tables["orders"].id),
        "tb_payments": encode_id("table", tables["payments"].id),
        "tb_refunds": encode_id("table", tables["refunds"].id),
        "tb_stores": encode_id("table", tables["stores"].id),
        "tb_customers": encode_id("table", tables["customers"].id),
        "tb_cities": encode_id("table", tables["cities"].id),
        "tb_regions": encode_id("table", tables["regions"].id),
        "fd_o_id": encode_id("field", fields[("orders", "id")].id),
        "fd_o_store": encode_id("field", fields[("orders", "store_id")].id),
        "fd_o_customer": encode_id("field", fields[("orders", "customer_id")].id),
        "fd_o_channel": encode_id("field", fields[("orders", "channel")].id),
        "fd_o_at": encode_id("field", fields[("orders", "ordered_at")].id),
        "fd_o_status": encode_id("field", fields[("orders", "status")].id),
        "fd_o_due": encode_id("field", fields[("orders", "due_cents")].id),
        "fd_p_id": encode_id("field", fields[("payments", "id")].id),
        "fd_p_order": encode_id("field", fields[("payments", "order_id")].id),
        "fd_p_at": encode_id("field", fields[("payments", "paid_at")].id),
        "fd_p_method": encode_id("field", fields[("payments", "method")].id),
        "fd_p_status": encode_id("field", fields[("payments", "status")].id),
        "fd_p_amount": encode_id("field", fields[("payments", "amount_cents")].id),
        "fd_r_id": encode_id("field", fields[("refunds", "id")].id),
        "fd_r_item": encode_id("field", fields[("refunds", "item_id")].id),
        "fd_r_payment": encode_id("field", fields[("refunds", "payment_id")].id),
        "fd_r_at": encode_id("field", fields[("refunds", "refunded_at")].id),
        "fd_r_reason": encode_id("field", fields[("refunds", "reason")].id),
        "fd_r_amount": encode_id("field", fields[("refunds", "amount_cents")].id),
        "fd_s_id": encode_id("field", fields[("stores", "id")].id),
        "fd_s_city": encode_id("field", fields[("stores", "city_id")].id),
        "fd_s_name": encode_id("field", fields[("stores", "name")].id),
        "fd_u_id": encode_id("field", fields[("customers", "id")].id),
        "fd_u_city": encode_id("field", fields[("customers", "city_id")].id),
        "fd_u_tier": encode_id("field", fields[("customers", "tier")].id),
        "fd_c_id": encode_id("field", fields[("cities", "id")].id),
        "fd_c_region": encode_id("field", fields[("cities", "region_id")].id),
        "fd_c_name": encode_id("field", fields[("cities", "name")].id),
        "fd_g_id": encode_id("field", fields[("regions", "id")].id),
        "fd_g_name": encode_id("field", fields[("regions", "name")].id),
        **rel_map,
    }

    def remap_obj(obj: Any) -> Any:
        if isinstance(obj, str):
            return id_map.get(obj, obj)
        if isinstance(obj, list):
            return [remap_obj(x) for x in obj]
        if isinstance(obj, dict):
            return {k: remap_obj(v) for k, v in obj.items()}
        return obj

    remapped_json = remap_obj(sales_analysis().to_json())
    analysis = Analysis.model_validate(remapped_json)
    catalog = catalog_resolve.load(source.id, structure_id)
    for idx, exp in enumerate(explain(analysis, catalog), 1):
        analysis = confirm(analysis, exp, f"cc_live_{engine}_{idx}")

    board = Board.objects.create(
        owner_id=member.id, source_id=source.id, title=f"真实看板_{engine}"
    )
    BoardDraft.objects.create(
        board_id=board.id,
        revision=1,
        structure_id=structure_id,
        analysis=analysis.to_json(),
        page=sales_page().to_json(),
        interaction=sales_interaction().to_json(),
    )
    return {
        "source": source,
        "structure_id": structure_id,
        "analysis": analysis,
        "board": board,
        "target": Target(source_id=source.id, structure_id=structure_id),
        "id_map": id_map,
    }


@unittest.skipUnless(_live_engines(), "设置 TAO_SAMPLES=pg,my 后运行真实双库执行与核对验证")
class RealDualDbExecutionTests(_AccessGuardMixin, RealDbTestCase):
    """在真实只读 PostgreSQL 16 与 MySQL 8.4 样本库上端到端验证 run_plan/run_plan_sync 与统计接口。"""

    def setUp(self) -> None:
        super().setUp()
        self._install_access_checks()
        self.admin = _make_user("live_boss", "admin", display_name="周岩")
        self.member = _make_user("live_lin", "member", display_name="林夏")

    def tearDown(self) -> None:
        self._restore_access_checks()
        super().tearDown()

    def test_live_pg_and_mysql_four_plans_helpers_and_audit(self) -> None:
        fixture = json.loads(FIXTURE_DECEMBER.read_text(encoding="utf-8"))

        def ctx_base(bid: UUID) -> AccessContext:
            return AccessContext(
                actor="user",
                process="web",
                user_id=self.member.id,
                session_epoch=self.member.session_epoch,
                board_id=bid,
            )

        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            for engine in _live_engines():
                with self.subTest(engine=engine):
                    env = _build_live_sales_env(self.admin, self.member, engine)
                    try:
                        ctx = ctx_base(env["board"].id)

                        # 1. pl_sales（异步 run_plan）：核对通过、四区金额与订单数与 sales_december.json 一致
                        res_sales = asyncio.run(
                            query_service.run_plan(
                                RunRequest(
                                    analysis=env["analysis"],
                                    plan_id="pl_sales",
                                    target=env["target"],
                                    purpose="preview",
                                ),
                                ctx,
                            )
                        )
                        self.assertEqual(res_sales.rounds, 1)
                        self.assertEqual(res_sales.read_mode, "snapshot")
                        self.assertEqual(res_sales.coverage["state"], "partial")
                        by_region = {r[0]: (r[1], r[2]) for r in res_sales.rows}
                        self.assertEqual(set(by_region.keys()), set(fixture.keys()))
                        for region, (expected_net, expected_orders, _) in DECEMBER.items():
                            self.assertEqual(by_region[region], (expected_net, expected_orders))
                            self.assertEqual(by_region[region][1], fixture[region]["orders"])
                        self.assertEqual(res_sales.totals, [None, "2054115.87", 2310])

                        # 核实 query_execution 与 verification_result 完整落库
                        qe_sales = QueryExecution.objects.get(id=res_sales.execution_id)
                        self.assertEqual((qe_sales.status, qe_sales.row_count), ("succeeded", 4))
                        self.assertTrue(qe_sales.result_digest)
                        vr_sales = VerificationResult.objects.get(
                            execution_id=res_sales.execution_id
                        )
                        self.assertEqual(vr_sales.status, "passed")
                        # 键校验和总和必须等于四区固定校验和之和
                        checksum_check = next(
                            c for c in vr_sales.checks if c["code"] == "key_checksum"
                        )
                        expected_total_ck = sum(int(v["checksum"]) for v in fixture.values())
                        self.assertEqual(int(checksum_check["actual"]), expected_total_ck)
                        self.assertEqual(int(checksum_check["baseline"]), expected_total_ck)

                        # 2. pl_trend（同步 run_plan_sync）
                        res_trend = query_service.run_plan_sync(
                            RunRequest(
                                analysis=env["analysis"],
                                plan_id="pl_trend",
                                target=env["target"],
                                purpose="render",
                            ),
                            ctx,
                        )
                        self.assertEqual(
                            res_trend.rows,
                            [
                                ["2026-10", "3102132.63"],
                                ["2026-11", "5350752.43"],
                                ["2026-12", "2054115.87"],
                            ],
                        )
                        self.assertIsNone(res_trend.totals)

                        # 3. pl_refund_orders（同步 run_plan_sync）
                        res_ref = query_service.run_plan_sync(
                            RunRequest(
                                analysis=env["analysis"],
                                plan_id="pl_refund_orders",
                                target=env["target"],
                                purpose="render",
                            ),
                            ctx,
                        )
                        self.assertEqual(res_ref.rows, [[321, 396]])
                        self.assertEqual(res_ref.totals, [321, 396])
                        self.assertEqual(res_ref.coverage["state"], "full")

                        # 4. pl_order_detail（加密游标翻页 2 页 × 25 行不重不漏）
                        p1 = query_service.run_plan_sync(
                            RunRequest(
                                analysis=env["analysis"],
                                plan_id="pl_order_detail",
                                target=env["target"],
                                purpose="drill",
                                page_size=25,
                            ),
                            ctx,
                        )
                        self.assertEqual(len(p1.rows), 25)
                        self.assertTrue(p1.truncated)
                        self.assertIsNotNone(p1.next_cursor)

                        p2 = query_service.run_plan_sync(
                            RunRequest(
                                analysis=env["analysis"],
                                plan_id="pl_order_detail",
                                target=env["target"],
                                purpose="drill",
                                page_size=25,
                                cursor=p1.next_cursor,
                            ),
                            ctx,
                        )
                        self.assertEqual(len(p2.rows), 25)
                        ids_all = [r[0] for r in p1.rows] + [r[0] for r in p2.rows]
                        self.assertEqual(len(set(ids_all)), 50)

                        # 换参数后复用旧游标必须报 422 VALIDATION_FAILED
                        with self.assertRaises(Problem) as stale_cursor:
                            query_service.run_plan_sync(
                                RunRequest(
                                    analysis=env["analysis"],
                                    plan_id="pl_order_detail",
                                    target=env["target"],
                                    purpose="drill",
                                    params={"pa_region": ["华东"]},
                                    page_size=25,
                                    cursor=p1.next_cursor,
                                ),
                                ctx,
                            )
                        self.assertEqual(stale_cursor.exception.code, "VALIDATION_FAILED")

                        # 5. members / key_stats / match_stats / column_totals
                        mems = query_service.members(
                            RunRequest(
                                analysis=env["analysis"],
                                plan_id="pl_sales",
                                target=env["target"],
                                purpose="members",
                            ),
                            "pa_region",
                            "华",
                            ctx,
                        )
                        self.assertEqual(mems, ["华东", "华北", "华南"])

                        ks = query_service.key_stats(
                            env["target"],
                            env["id_map"]["tb_orders"],
                            [[env["id_map"]["fd_o_id"]]],
                        )
                        self.assertEqual(len(ks), 1)
                        self.assertTrue(ks[0].unique)
                        self.assertEqual(
                            (ks[0].rows, ks[0].distinct, ks[0].null_rows), (141010, 141010, 0)
                        )

                        ms = query_service.match_stats(
                            env["target"],
                            [(env["id_map"]["fd_p_order"], env["id_map"]["fd_o_id"])],
                            samples=3,
                        )
                        self.assertTrue(ms.target_unique)
                        self.assertEqual(ms.from_rows, ms.matched_rows)
                        self.assertEqual(ms.null_keys, 0)
                        self.assertEqual(len(ms.samples), 3)

                        col_tot = query_service.column_totals(
                            env["target"], [env["id_map"]["fd_o_due"]]
                        )
                        self.assertIn(env["id_map"]["fd_o_due"], col_tot)
                        self.assertGreater(float(col_tot[env["id_map"]["fd_o_due"]]), 0)

                        # 6. 执行依据与审计列表在真库记录上完整展开
                        detail = audit_view.get_execution(
                            res_sales.execution_id, owner_id=self.member.id
                        )
                        self.assertEqual(detail["verification"], "passed")
                        self.assertTrue(detail["calibers"])
                        self.assertTrue(detail["fields"])
                        items, _ = audit_view.list_executions(
                            env["board"].id, viewer_id=self.member.id, limit=20
                        )
                        self.assertGreaterEqual(len(items), 6)
                    finally:
                        engines.invalidate_engine(env["source"].id)
