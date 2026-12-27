"""看板、草稿、版本、保存门禁、计划生成与访问检查单元测试。

覆盖：
- ``tao/query/planner.py``：字段汇总/口径复用/明细模式/路径搜索/多路径冲突/换绑字段与数据源
- 看板管理：创建、搜索、归档筛选、``data_held``、游标分页、改名、两步归档 + ``BoardArchived`` 事件、恢复
- 草稿并发与口径：``If-Match`` 428/412、多线程并发保存、``confirm_caliber`` 与改动失效、``validate``、``remap``
- 保存门禁与版本：全部 13 类阻断代码、10 分钟核对复用、幂等重放、事务内复检、历史版本读取/404/恢复、文件绑定解除与重绑
- ``common.access.verify`` 的 ``board`` 访问检查钩子
"""

from __future__ import annotations

import copy
import os
import time
from dataclasses import replace
from datetime import timedelta
from unittest import mock
from uuid import UUID

from django.test import Client, SimpleTestCase
from django.utils import timezone

from tao.accounts.models import UserAccount
from tao.audit.models import AuditLog, QueryExecution, VerificationResult
from tao.boards import service as boards_service
from tao.boards.gate import plan_hash
from tao.boards.models import (
    Board,
    BoardDraft,
    BoardVersion,
    CaliberConfirmation,
    VersionDataBinding,
    VersionDependency,
)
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
from tao.common import access, events
from tao.common.access import AccessContext, Granted
from tao.common.db import execute
from tao.common.errors import Problem
from tao.common.ids import decode_id, encode_id, new_uuid
from tao.common.passwords import hash_password
from tao.definitions.analysis import ANALYSIS_SCHEMA, Analysis
from tao.definitions.interaction import INTERACTION_SCHEMA, Interaction
from tao.definitions.page import PAGE_SCHEMA, PageDoc
from tao.query import calibers as caliber_mod
from tao.query import planner
from tao.query.types import ColumnInfo, QueryResult
from tao.sharing.models import ShareLink
from tao.sources.models import (
    DataSource,
    SourceFileContent,
    SourceFileVersion,
    StructureRevision,
)
from tests.samples import (
    sales_analysis,
    sales_catalog,
    without_relation,
)
from tests.support import RealDbTestCase, in_threads

API = "/api/v1"
PASSWORD = "Harbor2026x"
DIGEST = hash_password(PASSWORD)


def _user(
    login_name: str,
    *,
    role: str = "member",
    display_name: str | None = None,
    is_active: bool = True,
) -> UserAccount:
    time.sleep(0.002)
    return UserAccount.objects.create(
        login_name=login_name,
        display_name=display_name or login_name,
        password_hash=DIGEST,
        role=role,
        is_active=is_active,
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


def _seed_db_source(
    admin: UserAccount,
    grantee: UserAccount,
    *,
    name: str = "销售中心主库",
    kind: str = "postgresql",
    with_twin_path: bool = True,
    confirm_region_rel: bool = True,
    reject_region_rel: bool = False,
) -> dict:
    """在真实库里构建一个已授权、有完整目录快照与业务键/关系的数据源。"""
    source = DataSource.objects.create(
        name=name,
        kind=kind,
        scope="platform",
        owner_id=None,
        status="draft",
        timezone="Asia/Shanghai",
        created_id=admin.id,
    )
    t_orders = CatalogTable.objects.create(
        source_id=source.id,
        physical_schema="public",
        physical_name="orders",
        display_name="订单",
        row_meaning="一张订单",
        is_open=True,
        allow_detail=True,
        allow_sampling=True,
        ai_visible=True,
    )
    t_stores = CatalogTable.objects.create(
        source_id=source.id,
        physical_schema="public",
        physical_name="stores",
        display_name="门店",
        row_meaning="一家门店",
        is_open=True,
        allow_detail=True,
        allow_sampling=True,
        ai_visible=True,
    )
    t_customers = CatalogTable.objects.create(
        source_id=source.id,
        physical_schema="public",
        physical_name="customers",
        display_name="客户",
        row_meaning="一位客户",
        is_open=True,
        allow_detail=True,
        allow_sampling=True,
        ai_visible=True,
    )
    t_regions = CatalogTable.objects.create(
        source_id=source.id,
        physical_schema="public",
        physical_name="regions",
        display_name="区域",
        row_meaning="一个区域",
        is_open=True,
        allow_detail=True,
        allow_sampling=True,
        ai_visible=True,
    )

    def add_field(tbl, col, label, dtype, pos, *, unit_code=None, unit_exp=None, is_open=True):
        return CatalogField.objects.create(
            table_id=tbl.id,
            physical_name=col,
            display_name=label,
            position=pos,
            data_type=dtype,
            physical_type=dtype,
            is_nullable=False,
            is_open=is_open,
            ai_visible=is_open,
            time_basis="business" if dtype == "datetime" else None,
            unit_code=unit_code,
            unit_exponent=unit_exp,
        )

    f_o_id = add_field(t_orders, "id", "订单号", "integer", 1)
    f_o_store = add_field(t_orders, "store_id", "门店", "integer", 2)
    f_o_customer = add_field(t_orders, "customer_id", "客户", "integer", 3)
    f_o_at = add_field(t_orders, "ordered_at", "下单时间", "datetime", 4)
    f_o_status = add_field(t_orders, "status", "状态", "text", 5)
    f_o_due = add_field(
        t_orders, "due_cents", "应收金额", "integer", 6, unit_code="CNY", unit_exp=-2
    )
    f_o_paid = add_field(
        t_orders, "paid_cents", "实付金额", "integer", 7, unit_code="CNY", unit_exp=-2
    )

    f_s_id = add_field(t_stores, "id", "门店号", "integer", 1)
    f_s_region = add_field(t_stores, "region_id", "区域号", "integer", 2)
    f_s_name = add_field(t_stores, "name", "门店名称", "text", 3)

    f_u_id = add_field(t_customers, "id", "客户号", "integer", 1)
    f_u_region = add_field(t_customers, "region_id", "区域号", "integer", 2)

    f_g_id = add_field(t_regions, "id", "区域号", "integer", 1)
    f_g_name = add_field(t_regions, "name", "区域", "text", 2)

    def snap_table(tbl, flds):
        return {
            "id": encode_id("table", tbl.id),
            "schema": tbl.physical_schema,
            "name": tbl.physical_name,
            "comment": None,
            "fields": [
                {
                    "id": encode_id("field", f.id),
                    "name": f.physical_name,
                    "data_type": f.data_type,
                    "physical_type": f.physical_type,
                    "precision": None,
                    "scale": None,
                    "nullable": f.is_nullable,
                    "position": f.position,
                    "comment": None,
                }
                for f in flds
            ],
        }

    snap = {
        "tables": [
            snap_table(
                t_orders, [f_o_id, f_o_store, f_o_customer, f_o_at, f_o_status, f_o_due, f_o_paid]
            ),
            snap_table(t_stores, [f_s_id, f_s_region, f_s_name]),
            snap_table(t_customers, [f_u_id, f_u_region]),
            snap_table(t_regions, [f_g_id, f_g_name]),
        ],
        "keys": [],
    }
    struct = StructureRevision.objects.create(
        source_id=source.id,
        revision_no=1,
        snapshot=snap,
        fingerprint=f"fp-{source.id}",
        status="published",
        published_id=admin.id,
        published_at=timezone.now(),
    )
    DataSource.objects.filter(id=source.id).update(status="active", current_structure_id=struct.id)

    def add_identity(tbl, fld):
        bk = BusinessKey.objects.create(table_id=tbl.id, kind="identity", origin="declared")
        BusinessKeyField.objects.create(business_key_id=bk.id, position=1, field_id=fld.id)
        BusinessKeyConfirmation.objects.create(
            business_key_id=bk.id,
            structure_id=struct.id,
            table_id=tbl.id,
            kind="identity",
            status="confirmed",
            basis="declared",
        )
        return bk

    add_identity(t_orders, f_o_id)
    add_identity(t_stores, f_s_id)
    add_identity(t_customers, f_u_id)
    add_identity(t_regions, f_g_id)

    def add_rel(ft, ff, tt, tf, *, decision="confirmed"):
        rel = Relation.objects.create(
            source_id=source.id,
            from_table_id=ft.id,
            to_table_id=tt.id,
            cardinality="many_to_one",
            origin="declared",
        )
        RelationKeyPair.objects.create(
            relation_id=rel.id, position=1, from_field_id=ff.id, to_field_id=tf.id
        )
        if decision != "pending":
            RelationConfirmation.objects.create(
                relation_id=rel.id,
                structure_id=struct.id,
                status=decision,
                basis="manual",
                decided_id=admin.id,
            )
        return rel

    r_os = add_rel(t_orders, f_o_store, t_stores, f_s_id, decision="confirmed")
    reg_decision = (
        "rejected" if reject_region_rel else ("confirmed" if confirm_region_rel else "pending")
    )
    r_sr = add_rel(t_stores, f_s_region, t_regions, f_g_id, decision=reg_decision)
    r_oc = r_cr = None
    if with_twin_path:
        r_oc = add_rel(t_orders, f_o_customer, t_customers, f_u_id, decision="confirmed")
        r_cr = add_rel(t_customers, f_u_region, t_regions, f_g_id, decision="confirmed")

    SourceGrant.objects.create(source_id=source.id, user_id=grantee.id, granted_id=admin.id)

    return {
        "source": DataSource.objects.get(id=source.id),
        "structure": struct,
        "tables": {
            "orders": t_orders,
            "stores": t_stores,
            "customers": t_customers,
            "regions": t_regions,
        },
        "fields": {
            "o_id": f_o_id,
            "o_store": f_o_store,
            "o_customer": f_o_customer,
            "o_at": f_o_at,
            "o_status": f_o_status,
            "o_due": f_o_due,
            "o_paid": f_o_paid,
            "s_id": f_s_id,
            "s_region": f_s_region,
            "s_name": f_s_name,
            "u_id": f_u_id,
            "u_region": f_u_region,
            "g_id": f_g_id,
            "g_name": f_g_name,
        },
        "relations": {"os": r_os, "sr": r_sr, "oc": r_oc, "cr": r_cr},
    }


def _seed_file_source(owner: UserAccount, *, name: str = "销售台账.csv") -> dict:
    """在真实库里构建一个个人 CSV 文件来源（含 F1 内容与结构）。"""
    source = DataSource.objects.create(
        name=name,
        kind="csv",
        scope="personal",
        owner_id=owner.id,
        status="draft",
        timezone="Asia/Shanghai",
        created_id=owner.id,
    )
    tbl = CatalogTable.objects.create(
        source_id=source.id,
        physical_schema="",
        physical_name="data",
        display_name="订单台账",
        row_meaning="一张订单",
        is_open=True,
        allow_detail=True,
        allow_sampling=True,
        ai_visible=True,
    )
    f_no = CatalogField.objects.create(
        table_id=tbl.id,
        physical_name="order_no",
        display_name="订单号",
        position=1,
        data_type="text",
        physical_type="text",
        is_nullable=False,
        is_open=True,
        ai_visible=True,
    )
    f_amt = CatalogField.objects.create(
        table_id=tbl.id,
        physical_name="amount",
        display_name="实付金额",
        position=2,
        data_type="decimal",
        physical_type="decimal",
        is_nullable=False,
        is_open=True,
        ai_visible=True,
        unit_code="CNY",
        unit_exponent=0,
    )
    f_reg = CatalogField.objects.create(
        table_id=tbl.id,
        physical_name="region",
        display_name="区域",
        position=3,
        data_type="text",
        physical_type="text",
        is_nullable=False,
        is_open=True,
        ai_visible=True,
    )
    snap = {
        "tables": [
            {
                "id": encode_id("table", tbl.id),
                "schema": "",
                "name": "data",
                "comment": None,
                "fields": [
                    {
                        "id": encode_id("field", f.id),
                        "name": f.physical_name,
                        "data_type": f.data_type,
                        "physical_type": f.physical_type,
                        "precision": 18 if f.data_type == "decimal" else None,
                        "scale": 2 if f.data_type == "decimal" else None,
                        "nullable": False,
                        "position": f.position,
                        "comment": None,
                    }
                    for f in (f_no, f_amt, f_reg)
                ],
            }
        ],
        "keys": [],
    }
    struct = StructureRevision.objects.create(
        source_id=source.id,
        revision_no=1,
        snapshot=snap,
        fingerprint=f"fp-file-{source.id}",
        status="published",
        published_id=owner.id,
        published_at=timezone.now(),
    )
    bk = BusinessKey.objects.create(table_id=tbl.id, kind="identity", origin="manual")
    BusinessKeyField.objects.create(business_key_id=bk.id, position=1, field_id=f_no.id)
    BusinessKeyConfirmation.objects.create(
        business_key_id=bk.id,
        structure_id=struct.id,
        table_id=tbl.id,
        kind="identity",
        status="confirmed",
        basis="manual",
        decided_id=owner.id,
    )
    fv = SourceFileVersion.objects.create(
        source_id=source.id,
        version_no=1,
        original_name=name,
        format="csv",
        size_bytes=1024,
        sha256="a" * 64,
        structure_id=struct.id,
        status="ready",
        uploaded_id=owner.id,
    )
    SourceFileContent.objects.create(
        file_version_id=fv.id,
        storage_key=f"raw/{fv.id}.csv",
        parsed_key=f"parquet/{fv.id}.parquet",
    )
    DataSource.objects.filter(id=source.id).update(
        status="active",
        current_structure_id=struct.id,
        current_file_version_id=fv.id,
    )
    return {
        "source": DataSource.objects.get(id=source.id),
        "structure": struct,
        "fv": fv,
        "table": tbl,
        "fields": {"no": f_no, "amt": f_amt, "reg": f_reg},
    }


def _create_conversation(board: Board) -> UUID:
    cid = new_uuid()
    execute(
        "INSERT INTO conversation (id, kind, board_id, source_id, owner_id)"
        " VALUES (%s, 'business', %s, %s, %s)",
        [cid, board.id, board.source_id, board.owner_id],
    )
    return cid


def _simple_page_for_plan(plan_id: str, metric_output_id: str) -> PageDoc:
    return PageDoc.model_validate(
        {
            "schema": PAGE_SCHEMA,
            "pages": [
                {
                    "id": "pg_1",
                    "title": "概览",
                    "widgets": [
                        {
                            "id": "wg_1",
                            "type": "kpi",
                            "v": 1,
                            "span": 6,
                            "props": {"title": "指标"},
                            "binding": {
                                "plan_id": plan_id,
                                "rows": "total",
                                "value": metric_output_id,
                            },
                        }
                    ],
                }
            ],
            "panels": [],
        }
    )


def _empty_interaction() -> Interaction:
    return Interaction.model_validate({"schema": INTERACTION_SCHEMA, "variables": [], "rules": []})


def _record_execution(
    *,
    board: Board,
    user: UserAccount,
    analysis: Analysis,
    plan_id: str,
    structure_id: UUID,
    grant_epoch: int,
    file_version_id: UUID | None = None,
    status: str = "succeeded",
    verification_status: str | None = "passed",
    error_code: str | None = None,
    minutes_ago: int = 1,
    started_at=None,
) -> QueryExecution:
    plan = analysis.plan(plan_id)
    assert plan is not None
    ts = started_at or (timezone.now() - timedelta(minutes=minutes_ago))
    ex = QueryExecution.objects.create(
        purpose="preview",
        actor_kind="user",
        user_id=user.id,
        board_id=board.id,
        plan_id=plan.id,
        plan_hash=plan_hash(analysis, plan),
        source_id=board.source_id,
        structure_id=structure_id,
        file_version_id=file_version_id,
        grant_epoch=grant_epoch,
        params={},
        status=status,
        error_code=error_code,
        process="web",
        queued_at=ts,
        started_at=ts,
        finished_at=ts,
    )
    if verification_status is not None:
        VerificationResult.objects.create(
            execution_id=ex.id,
            status=verification_status,
            checks=[],
        )
    return ex


def _fake_query_result(req, _ctx=None) -> QueryResult:
    return QueryResult(
        execution_id=new_uuid(),
        plan_id=req.plan_id,
        read_at="2026-12-26T12:00:00+08:00",
        read_mode="snapshot",
        rounds=1,
        window=None,
        coverage=None,
        columns=(ColumnInfo("ou_1", "decimal", "值"),),
        rows=[["100.00"]],
        totals=["100.00"],
        truncated=False,
        next_cursor=None,
    )


# ==============================================================================
# 1. Planner 纯函数测试
# ==============================================================================
class PlannerTests(SimpleTestCase):
    """核对 ``planner.build_plan``、``plan_outputs`` 与 ``remap``。"""

    def test_build_plan_field_metric_auto_confirms_and_reuses(self):
        catalog = sales_catalog()
        empty = Analysis.model_validate(
            {"schema": ANALYSIS_SCHEMA, "timezone": "Asia/Shanghai", "calibers": [], "plans": []}
        )
        selection = {
            "base_table": "tb_orders",
            "dimension": {"field": "fd_s_name", "bucket": None},
            "metric": {"kind": "field", "field": "fd_o_due", "agg": "sum"},
            "time": {
                "field": "fd_o_at",
                "window": {"unit": "month", "offset": 0, "length": 1},
            },
            "filters": [{"field": "fd_o_channel", "type": "member"}],
            "chart_only": False,
        }
        a1, p1 = planner.build_plan(empty, catalog, selection)
        self.assertEqual(len(a1.plans), 1)
        self.assertEqual(len(a1.calibers), 1)
        self.assertIsNotNone(a1.calibers[0].confirmed)
        self.assertEqual(caliber_mod.caliber_issues(a1, catalog), [])
        # 应收金额按分存储，输出自动带 CNY/-2 单位且类型为 decimal
        metric_out = next(o for o in p1.outputs if o.role == "metric")
        self.assertEqual(metric_out.type, "decimal")
        self.assertEqual(metric_out.unit.code, "CNY")
        self.assertEqual(metric_out.unit.stored_exponent, -2)

        cat, vals = planner.plan_outputs(a1, p1, catalog, selection)
        self.assertIsNotNone(cat)
        self.assertEqual(vals, [metric_out.id])

        # 相同语义再次提交直接复用已有计划
        a2, p2 = planner.build_plan(a1, catalog, selection)
        self.assertEqual(p2.id, p1.id)
        self.assertEqual(len(a2.plans), 1)

    def test_build_plan_caliber_reuse_and_multipath_and_missing(self):
        catalog = sales_catalog()
        analysis = sales_analysis()

        # 多路径（门店区域 vs 客户区域）未指定路径时抛 409 STATE_CONFLICT 并列出选项
        ambiguous = {
            "base_table": "tb_orders",
            "dimension": {"field": "fd_g_name", "bucket": None},
            "metric": {"kind": "caliber", "caliber_id": "cb_net"},
            "time": {"field": "fd_o_at", "window": {"unit": "month", "offset": 0, "length": 1}},
            "chart_only": False,
        }
        with self.assertRaises(Problem) as caught:
            planner.build_plan(analysis, catalog, ambiguous)
        self.assertEqual(caught.exception.code, "STATE_CONFLICT")
        paths = caught.exception.details["paths"]
        self.assertEqual(len(paths), 2)
        self.assertTrue(
            all(item["field"] == "fd_g_name" and item["relation_ids"] for item in paths)
        )

        # 指定门店路径后，复用已有的 pl_sales
        chosen = {
            **ambiguous,
            "paths": [
                {
                    "field": "fd_g_name",
                    "relation_ids": ["rl_order_store", "rl_store_city", "rl_city_region"],
                }
            ],
        }
        a_reused, p_reused = planner.build_plan(analysis, catalog, chosen)
        self.assertEqual(p_reused.id, "pl_sales")
        self.assertEqual(len(a_reused.plans), len(analysis.plans))
        self.assertEqual(
            planner.plan_outputs(a_reused, p_reused, catalog, chosen),
            ("ou_region", ["ou_net"]),
        )

        # 缺少已确认关系时抛 409 RELATION_UNCONFIRMED
        no_rel = without_relation(catalog, "rl_order_store")
        with self.assertRaises(Problem) as caught_rel:
            planner.build_plan(
                analysis,
                no_rel,
                {
                    "base_table": "tb_orders",
                    "dimension": {"field": "fd_s_name", "bucket": None},
                    "metric": {"kind": "field", "field": "fd_o_due", "agg": "sum"},
                },
            )
        self.assertEqual(caught_rel.exception.code, "RELATION_UNCONFIRMED")

        # 对文本字段求和或平均抛 422 PLAN_INVALID
        for agg in ("sum", "avg"):
            with self.assertRaises(Problem) as caught_bad:
                planner.build_plan(
                    analysis,
                    catalog,
                    {
                        "base_table": "tb_orders",
                        "metric": {"kind": "field", "field": "fd_o_status", "agg": agg},
                    },
                )
            self.assertEqual(caught_bad.exception.code, "PLAN_INVALID")

        # 口径所需字段未开放时抛 409 CALIBER_INPUT_MISSING
        closed_pay = replace(catalog.tables["tb_payments"].fields["fd_p_amount"], is_open=False)
        restricted = replace(
            catalog,
            tables={
                **catalog.tables,
                "tb_payments": replace(
                    catalog.tables["tb_payments"],
                    fields={**catalog.tables["tb_payments"].fields, "fd_p_amount": closed_pay},
                ),
            },
        )
        with self.assertRaises(Problem) as caught_miss:
            planner.build_plan(analysis, restricted, chosen)
        self.assertEqual(caught_miss.exception.code, "CALIBER_INPUT_MISSING")

    def test_build_plan_rollup_and_detail_mode(self):
        catalog = sales_catalog()
        empty = Analysis.model_validate(
            {"schema": ANALYSIS_SCHEMA, "timezone": "Asia/Shanghai", "calibers": [], "plans": []}
        )
        # 一对多子表字段求和自动生成 Rollup
        a_ru, p_ru = planner.build_plan(
            empty,
            catalog,
            {
                "base_table": "tb_orders",
                "metric": {"kind": "field", "field": "fd_p_amount", "agg": "sum"},
            },
        )
        self.assertEqual(len(p_ru.rollups), 1)
        self.assertEqual(p_ru.rollups[0].table, "tb_payments")
        self.assertEqual(p_ru.rollups[0].path, ["rl_payment_order"])
        self.assertEqual(caliber_mod.caliber_issues(a_ru, catalog), [])

        # 明细模式：未选粒度列时自动补入排序，满足唯一排序约束
        sel_detail = {
            "base_table": "tb_orders",
            "columns": ["fd_o_channel", "fd_o_due"],
        }
        a_det, p_det = planner.build_plan(empty, catalog, sel_detail)
        self.assertEqual(p_det.mode, "detail")
        self.assertFalse(p_det.totals)
        cat, vals = planner.plan_outputs(a_det, p_det, catalog, sel_detail)
        self.assertIsNone(cat)
        self.assertEqual(len(vals), 2)

    def test_remap_clears_affected_confirmation_and_flags_incompatibility(self):
        catalog = sales_catalog()
        analysis = sales_analysis()
        for exp in caliber_mod.explain(analysis, catalog):
            analysis = caliber_mod.confirm(analysis, exp, f"cc_{exp.caliber_id}")

        # 只替换订单的 due -> due（替换为同表同类型另一个字段）
        raw = analysis.to_json()
        # 给 cb_net 的一个计划改成直接引用 fd_o_due，然后 remap 到 fd_o_due 的替代列
        raw["plans"] = [raw["plans"][0], raw["plans"][2]]
        raw["plans"][0]["calibers"][0]["inputs"]["in_paid"] = {"at": "base", "field": "fd_o_due"}
        a_before = Analysis.model_validate(raw)
        for exp in caliber_mod.explain(a_before, catalog):
            a_before = caliber_mod.confirm(a_before, exp, f"cc_{exp.caliber_id}")

        # 把 fd_o_due 换成非数字列 fd_o_status 应抛 STRUCTURE_CHANGED
        with self.assertRaises(Problem) as caught_bad:
            planner.remap(a_before, catalog, tables={}, fields={"fd_o_due": "fd_o_status"})
        self.assertEqual(caught_bad.exception.code, "STRUCTURE_CHANGED")
        self.assertTrue(caught_bad.exception.details["issues"])

        # 把 fd_o_channel 换绑为 fd_o_status（仅影响用到它的计划，且清掉受影响口径确认）
        remapped = planner.remap(
            a_before, catalog, tables={}, fields={"fd_o_status": "fd_o_channel"}
        )
        # cb_net 的计划用到了 fd_o_status -> 确认被清掉；cb_refund_orders 未用到 -> 保留确认
        self.assertIsNone(remapped.caliber("cb_net").confirmed)
        self.assertIsNotNone(remapped.caliber("cb_refund_orders").confirmed)


# ==============================================================================
# 2. 看板管理（创建、列表、搜索、改名、两步归档+事件、恢复）
# ==============================================================================
class BoardLifecycleTests(RealDbTestCase):
    """看板全生命周期接口与业务规则。"""

    def setUp(self):
        self.admin = _user("boss", role="admin", display_name="周岩")
        self.owner = _user("linxia", display_name="林夏")
        self.other = _user("zhouning", display_name="周宁")
        self.seeded = _seed_db_source(self.admin, self.owner)
        self.src = self.seeded["source"]
        self.client = Client()
        _login(self.client, "linxia")

    def test_create_list_search_paginate_rename_and_isolation(self):
        # 未授权用户建看板返回 404
        with self.assertRaises(Problem) as caught:
            boards_service.create_board(self.other.id, self.src.id, "越权看板")
        self.assertEqual(caught.exception.code, "NOT_FOUND")

        boards_service.create_board(self.owner.id, self.src.id, "华东销售看板")
        time.sleep(0.01)
        b2 = boards_service.create_board(self.owner.id, self.src.id, "华北销售看板")
        time.sleep(0.01)
        b3 = boards_service.create_board(self.owner.id, self.src.id, "退单分析")
        conv_id = _create_conversation(b3)

        # data_held 标记：给 b2 的草稿写入 data_issues
        BoardDraft.objects.filter(board_id=b2.id).update(
            data_issues=[
                {
                    "code": "FIELD_MISSING",
                    "field": "x",
                    "plan_ids": [],
                    "widget_ids": [],
                    "handled_by": "owner",
                }
            ]
        )

        # 分页按 updated_at DESC, id DESC
        p1 = _send(self.client, "get", "/boards?limit=2")
        self.assertEqual(p1.status_code, 200, p1.content)
        body1 = p1.json()
        self.assertEqual([x["title"] for x in body1["items"]], ["退单分析", "华北销售看板"])
        self.assertTrue(body1["items"][1]["data_held"])
        self.assertFalse(body1["items"][0]["data_held"])
        self.assertIsNotNone(body1["next_cursor"])

        p2 = _send(self.client, "get", f"/boards?limit=2&cursor={body1['next_cursor']}")
        self.assertEqual(p2.status_code, 200)
        self.assertEqual([x["title"] for x in p2.json()["items"]], ["华东销售看板"])
        self.assertIsNone(p2.json()["next_cursor"])

        # 条件变化后复用旧游标返回 422
        bad_cur = _send(self.client, "get", f"/boards?q=销售&cursor={body1['next_cursor']}")
        self.assertEqual(bad_cur.status_code, 422)

        # 搜索支持中文且转义通配符
        search = _send(self.client, "get", "/boards?q=销售")
        self.assertEqual(
            [x["title"] for x in search.json()["items"]], ["华北销售看板", "华东销售看板"]
        )
        self.assertEqual(_send(self.client, "get", "/boards?q=%25").json()["items"], [])

        # 详情带 conversation_id
        detail = _send(self.client, "get", f"/boards/{encode_id('board', b3.id)}")
        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual(detail.json()["conversation_id"], encode_id("conversation", conv_id))

        # 改名并写审计
        renamed = _send(
            self.client, "patch", f"/boards/{encode_id('board', b3.id)}", {"title": "退单复盘"}
        )
        self.assertEqual(renamed.status_code, 200, renamed.content)
        self.assertEqual(renamed.json()["title"], "退单复盘")
        self.assertTrue(AuditLog.objects.filter(action="board.rename", target_id=b3.id).exists())

        # 非所有者（哪怕管理员）查看或修改都返回 404
        admin_client = Client()
        _login(admin_client, "boss")
        self.assertEqual(
            _send(admin_client, "get", f"/boards/{encode_id('board', b3.id)}").status_code, 404
        )
        self.assertEqual(
            _send(
                admin_client, "patch", f"/boards/{encode_id('board', b3.id)}", {"title": "篡改"}
            ).status_code,
            404,
        )

    def test_archive_two_step_emits_event_and_restore_keeps_shares_ended(self):
        board = boards_service.create_board(self.owner.id, self.src.id, "分享看板")
        _create_conversation(board)
        ver = BoardVersion.objects.create(
            board_id=board.id,
            version_no=1,
            source_id=self.src.id,
            structure_id=self.seeded["structure"].id,
            analysis=BoardDraft.objects.get(board_id=board.id).analysis,
            page=BoardDraft.objects.get(board_id=board.id).page,
            interaction=BoardDraft.objects.get(board_id=board.id).interaction,
            content_hash="h1",
            created_id=self.owner.id,
        )
        share = ShareLink.objects.create(
            board_id=board.id,
            version_id=ver.id,
            created_id=self.owner.id,
            secret_hash=os.urandom(32),
            secret_ciphertext=b"c",
            secret_nonce=b"n",
            key_version="k1",
            theme_accent="violet",
            theme_mode="light",
        )
        b_ref = encode_id("board", board.id)

        # 第一步：confirmed=False 只返回将失效分享数，不归档
        preview = _send(self.client, "post", f"/boards/{b_ref}/archive", {"confirmed": False})
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertEqual(preview.json(), {"archived": False, "shares_ending": 1})
        board.refresh_from_db()
        self.assertIsNone(board.archived_at)

        # 注册同事务 BoardArchived 处理函数：模拟 sharing 吊销链接、conversations 记录事件
        received: list[UUID] = []

        def on_sharing(evt: events.BoardArchived) -> None:
            received.append(evt.board_id)
            ShareLink.objects.filter(board_id=evt.board_id, revoked_at__isnull=True).update(
                revoked_at=timezone.now(), revoke_reason="archived"
            )

        def on_conv(evt: events.BoardArchived) -> None:
            received.append(evt.board_id)

        prev_handlers = dict(events._handlers[events.BoardArchived])
        try:
            events.register(events.BoardArchived, "sharing", on_sharing)
            events.register(events.BoardArchived, "conversations", on_conv)

            # 第二步：confirmed=True 执行归档并同事务触发事件
            done = _send(self.client, "post", f"/boards/{b_ref}/archive", {"confirmed": True})
            self.assertEqual(done.status_code, 200, done.content)
            self.assertEqual(done.json(), {"archived": True, "shares_ending": 1})
            self.assertEqual(received, [board.id, board.id])
            share.refresh_from_db()
            self.assertEqual(share.revoke_reason, "archived")
            self.assertTrue(
                AuditLog.objects.filter(action="board.archive", target_id=board.id).exists()
            )

            # 归档后移到 archived=true 列表，且编辑接口返回 409 BOARD_ARCHIVED
            self.assertEqual(
                len(_send(self.client, "get", "/boards?archived=false").json()["items"]), 0
            )
            self.assertEqual(
                len(_send(self.client, "get", "/boards?archived=true").json()["items"]), 1
            )
            self.assertEqual(_send(self.client, "get", f"/boards/{b_ref}").status_code, 200)
            self.assertEqual(
                _send(self.client, "get", f"/boards/{b_ref}/draft").json()["code"], "BOARD_ARCHIVED"
            )
            self.assertEqual(
                _send(self.client, "patch", f"/boards/{b_ref}", {"title": "新名"}).json()["code"],
                "BOARD_ARCHIVED",
            )

            # 重复归档天然幂等，不重复发事件
            again = _send(self.client, "post", f"/boards/{b_ref}/archive", {"confirmed": True})
            self.assertEqual(again.status_code, 200)
            self.assertEqual(again.json(), {"archived": True, "shares_ending": 0})
            self.assertEqual(len(received), 2)

            # 恢复后清空 archived_at，原分享依然失效
            restored = _send(self.client, "post", f"/boards/{b_ref}/restore")
            self.assertEqual(restored.status_code, 200, restored.content)
            self.assertIsNone(restored.json()["archived_at"])
            share.refresh_from_db()
            self.assertIsNotNone(share.revoked_at)
            # 重复恢复天然幂等
            self.assertEqual(
                _send(self.client, "post", f"/boards/{b_ref}/restore").status_code, 200
            )
            # 事件处理器失败时，整个归档事务回滚，不留半成品
            b_fail = boards_service.create_board(self.owner.id, self.src.id, "回滚验证")

            def fail_conv(_evt: events.BoardArchived) -> None:
                raise RuntimeError("模拟取消任务失败")

            events.register(events.BoardArchived, "conversations", fail_conv)
            with self.assertRaises(RuntimeError):
                boards_service.archive_board(b_fail.id, self.owner.id, confirmed=True)
            b_fail.refresh_from_db()
            self.assertIsNone(b_fail.archived_at)
        finally:
            events._handlers[events.BoardArchived] = prev_handlers


# ==============================================================================
# 3. 草稿并发、计划生成、口径确认、校验与换绑
# ==============================================================================
class DraftConcurrencyAndCaliberTests(RealDbTestCase):
    """草稿乐观锁、多线程并发、生成计划、口径确认、校验与换绑。"""

    def setUp(self):
        self.admin = _user("boss", role="admin", display_name="周岩")
        self.owner = _user("linxia", display_name="林夏")
        self.seeded = _seed_db_source(self.admin, self.owner)
        self.src = self.seeded["source"]
        self.board = boards_service.create_board(self.owner.id, self.src.id, "分析看板")
        _create_conversation(self.board)
        self.b_ref = encode_id("board", self.board.id)
        self.client = Client()
        _login(self.client, "linxia")

    def test_draft_if_match_428_412_and_concurrent_writes(self):
        g = _send(self.client, "get", f"/boards/{self.b_ref}/draft")
        self.assertEqual(g.status_code, 200, g.content)
        self.assertEqual(g["ETag"], '"1"')
        self.assertNotIn("data", g.json())

        page = {
            "schema": PAGE_SCHEMA,
            "pages": [
                {
                    "id": "pg_1",
                    "title": "首页",
                    "widgets": [
                        {
                            "id": "wg_h",
                            "type": "heading",
                            "v": 1,
                            "span": 12,
                            "props": {"text": "标题"},
                        }
                    ],
                }
            ],
            "panels": [],
        }
        inter = {"schema": INTERACTION_SCHEMA, "variables": [], "rules": []}

        # 缺少 If-Match 返回 428
        r428 = _send(
            self.client, "put", f"/boards/{self.b_ref}/draft", {"page": page, "interaction": inter}
        )
        self.assertEqual(r428.status_code, 428)
        self.assertEqual(r428.json()["code"], "PRECONDITION_REQUIRED")

        # 正常保存返回 200 与新 ETag
        ok = _send(
            self.client,
            "put",
            f"/boards/{self.b_ref}/draft",
            {"page": page, "interaction": inter},
            **{"If-Match": '"1"'},
        )
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok["ETag"], '"2"')
        self.assertEqual(ok.json()["revision"], 2)

        # 助手改过一次后，旧修订号提交返回 412 且带 revision 和 updated_by="agent"
        boards_service.write_draft(
            self.board.id, expected_revision=2, by="agent", page=PageDoc.model_validate(page)
        )
        r412 = _send(
            self.client,
            "put",
            f"/boards/{self.b_ref}/draft",
            {"page": page, "interaction": inter},
            **{"If-Match": '"2"'},
        )
        self.assertEqual(r412.status_code, 412)
        self.assertEqual(r412.json()["details"]["revision"], 3)
        self.assertEqual(r412.json()["details"]["updated_by"], "agent")

        # 多线程并发写入同一修订号，恰好 1 个成功，其余全部 412
        page_doc = PageDoc.model_validate(page)

        def worker(_i: int) -> str:
            try:
                boards_service.write_draft(
                    self.board.id, expected_revision=3, by="user", page=page_doc
                )
                return "ok"
            except Problem as exc:
                return exc.code

        results = in_threads(4, worker)
        self.assertEqual(results.count("ok"), 1)
        self.assertEqual(results.count("REVISION_CONFLICT"), 3)

    def test_create_draft_plan_reuse_conflicts_and_validate(self):
        tb_orders = encode_id("table", self.seeded["tables"]["orders"].id)
        fd_s_name = encode_id("field", self.seeded["fields"]["s_name"].id)
        fd_g_name = encode_id("field", self.seeded["fields"]["g_name"].id)
        fd_o_due = encode_id("field", self.seeded["fields"]["o_due"].id)
        fd_o_status = encode_id("field", self.seeded["fields"]["o_status"].id)
        rl_os = encode_id("relation", self.seeded["relations"]["os"].id)
        rl_sr = encode_id("relation", self.seeded["relations"]["sr"].id)

        # 1. 新建字段汇总计划 -> 201，修订号递增并自动落口径确认记录
        req = {
            "base_table": tb_orders,
            "dimension": {"field": fd_s_name, "bucket": None},
            "metric": {"kind": "field", "field": fd_o_due, "agg": "sum"},
            "chart_only": False,
        }
        r1 = _send(
            self.client, "post", f"/boards/{self.b_ref}/draft/plans", req, **{"If-Match": '"1"'}
        )
        self.assertEqual(r1.status_code, 201, r1.content)
        self.assertEqual(r1["ETag"], '"2"')
        b1 = r1.json()
        self.assertEqual(b1["revision"], 2)
        self.assertIsNotNone(b1["category"])
        self.assertEqual(len(b1["values"]), 1)
        self.assertEqual(CaliberConfirmation.objects.filter(board_id=self.board.id).count(), 1)

        # 2. 相同选择再次提交 -> 200，复用同一计划，修订号不变
        r2 = _send(
            self.client, "post", f"/boards/{self.b_ref}/draft/plans", req, **{"If-Match": '"2"'}
        )
        self.assertEqual(r2.status_code, 200, r2.content)
        self.assertEqual(r2.json()["revision"], 2)
        self.assertEqual(r2.json()["plan"]["id"], b1["plan"]["id"])

        # 3. 多路径冲突（门店区域 vs 客户区域）-> 409 STATE_CONFLICT 带 paths
        multi = {
            "base_table": tb_orders,
            "dimension": {"field": fd_g_name, "bucket": None},
            "metric": {"kind": "field", "field": fd_o_due, "agg": "sum"},
        }
        r_multi = _send(
            self.client, "post", f"/boards/{self.b_ref}/draft/plans", multi, **{"If-Match": '"2"'}
        )
        self.assertEqual(r_multi.status_code, 409)
        self.assertEqual(r_multi.json()["code"], "STATE_CONFLICT")
        self.assertEqual(len(r_multi.json()["details"]["paths"]), 2)

        # 带回选定路径 -> 201
        r_picked = _send(
            self.client,
            "post",
            f"/boards/{self.b_ref}/draft/plans",
            {**multi, "paths": [{"field": fd_g_name, "relation_ids": [rl_os, rl_sr]}]},
            **{"If-Match": '"2"'},
        )
        self.assertEqual(r_picked.status_code, 201, r_picked.content)

        # 4. 非数字求和 -> 422 PLAN_INVALID
        r_bad = _send(
            self.client,
            "post",
            f"/boards/{self.b_ref}/draft/plans",
            {
                "base_table": tb_orders,
                "metric": {"kind": "field", "field": fd_o_status, "agg": "sum"},
            },
            **{"If-Match": '"3"'},
        )
        self.assertEqual(r_bad.status_code, 422)
        self.assertEqual(r_bad.json()["code"], "PLAN_INVALID")

        # 5. 无已确认关系 -> 409 RELATION_UNCONFIRMED
        RelationConfirmation.objects.filter(
            relation_id__in=[self.seeded["relations"]["sr"].id, self.seeded["relations"]["cr"].id]
        ).delete()
        r_norel = _send(
            self.client, "post", f"/boards/{self.b_ref}/draft/plans", multi, **{"If-Match": '"3"'}
        )
        self.assertEqual(r_norel.status_code, 409)
        self.assertEqual(r_norel.json()["code"], "RELATION_UNCONFIRMED")

        # 6. validate_draft 组合结构引用错误和目录错误，返回 200 且不改草稿
        bad_page = {
            "schema": PAGE_SCHEMA,
            "pages": [
                {
                    "id": "pg_1",
                    "title": "页",
                    "widgets": [
                        {
                            "id": "wg_bad",
                            "type": "kpi",
                            "v": 1,
                            "span": 6,
                            "props": {"title": "坏指标"},
                            "binding": {
                                "plan_id": b1["plan"]["id"],
                                "rows": "total",
                                "value": "ou_missing",
                            },
                        }
                    ],
                }
            ],
            "panels": [],
        }
        v = _send(self.client, "post", f"/boards/{self.b_ref}/draft/validate", {"page": bad_page})
        self.assertEqual(v.status_code, 200, v.content)
        rules = {e["rule"] for e in v.json()["errors"]}
        self.assertIn("OUTPUT_DANGLING", rules)
        self.assertIn("RELATION_UNCONFIRMED", rules)
        self.assertEqual(BoardDraft.objects.get(board_id=self.board.id).revision, 3)

    def test_confirm_caliber_and_invalidation_with_changed_from(self):
        tb_orders = encode_id("table", self.seeded["tables"]["orders"].id)
        fd_o_due = encode_id("field", self.seeded["fields"]["o_due"].id)
        fd_o_paid = encode_id("field", self.seeded["fields"]["o_paid"].id)

        # 生成一个计划，然后人工清除 confirmed 模拟待确认的口径
        _, created = boards_service.create_draft_plan(
            self.board.id,
            self.owner.id,
            expected_revision=1,
            selection={
                "base_table": tb_orders,
                "metric": {"kind": "field", "field": fd_o_due, "agg": "sum"},
            },
        )
        draft = BoardDraft.objects.get(board_id=self.board.id)
        raw_a = copy.deepcopy(draft.analysis)
        cal_id = raw_a["calibers"][0]["id"]
        raw_a["calibers"][0].pop("confirmed", None)
        boards_service.write_draft(
            self.board.id,
            expected_revision=draft.revision,
            by="agent",
            analysis=Analysis.model_validate(raw_a),
        )

        # 确认前：explanations.confirmed 为 False，blockers 含 CALIBER_UNCONFIRMED
        d_before = _send(self.client, "get", f"/boards/{self.b_ref}/draft").json()
        self.assertEqual(d_before["revision"], 3)
        exp = d_before["explanations"][0]
        self.assertFalse(exp["confirmed"])
        self.assertIn("CALIBER_UNCONFIRMED", {b["code"] for b in d_before["blockers"]})

        # 摘要不符返回 409 STATE_CONFLICT
        with self.assertRaises(Problem) as caught_stale:
            boards_service.confirm_caliber(
                self.board.id,
                self.owner.id,
                cal_id,
                basis_digest="wrongdigest",
                expected_revision=3,
            )
        self.assertEqual(caught_stale.exception.code, "STATE_CONFLICT")

        # 修订号不符返回 412
        with self.assertRaises(Problem) as caught_rev:
            boards_service.confirm_caliber(
                self.board.id,
                self.owner.id,
                cal_id,
                basis_digest=exp["basis_digest"],
                expected_revision=2,
            )
        self.assertEqual(caught_rev.exception.code, "REVISION_CONFLICT")

        # 正确确认 -> 追加 caliber_confirmation，写回草稿并递增修订号
        receipt = boards_service.confirm_caliber(
            self.board.id,
            self.owner.id,
            cal_id,
            basis_digest=exp["basis_digest"],
            expected_revision=3,
        )
        self.assertEqual(receipt.revision, 4)
        self.assertTrue(CaliberConfirmation.objects.filter(id=receipt.confirmation_id).exists())

        d_after = _send(self.client, "get", f"/boards/{self.b_ref}/draft").json()
        self.assertTrue(d_after["explanations"][0]["confirmed"])
        self.assertNotIn("CALIBER_UNCONFIRMED", {b["code"] for b in d_after["blockers"]})

        # 通过 remap 换绑到另一金额列（o_due -> o_paid）后，旧确认失效且出现 changed_from
        r_remap = _send(
            self.client,
            "post",
            f"/boards/{self.b_ref}/draft/remap",
            {
                "to_source_id": encode_id("source", self.src.id),
                "tables": [],
                "fields": [{"from": fd_o_due, "to": fd_o_paid}],
            },
            **{"If-Match": '"4"'},
        )
        self.assertEqual(r_remap.status_code, 200, r_remap.content)
        self.assertEqual(r_remap.json()["revision"], 5)
        self.assertTrue(
            AuditLog.objects.filter(action="board.remap", target_id=self.board.id).exists()
        )

        d_remapped = _send(self.client, "get", f"/boards/{self.b_ref}/draft").json()
        self.assertFalse(d_remapped["explanations"][0]["confirmed"])
        changed_lines = [
            line for line in d_remapped["explanations"][0]["lines"] if "changed_from" in line
        ]
        self.assertTrue(changed_lines)

        # 换绑到类型不兼容字段（o_paid -> o_status）返回 409 STRUCTURE_CHANGED 带 issues
        r_bad = _send(
            self.client,
            "post",
            f"/boards/{self.b_ref}/draft/remap",
            {
                "to_source_id": encode_id("source", self.src.id),
                "tables": [],
                "fields": [
                    {
                        "from": fd_o_paid,
                        "to": encode_id("field", self.seeded["fields"]["o_status"].id),
                    }
                ],
            },
            **{"If-Match": '"5"'},
        )
        self.assertEqual(r_bad.status_code, 409)
        self.assertEqual(r_bad.json()["code"], "STRUCTURE_CHANGED")
        self.assertTrue(r_bad.json()["details"]["issues"])

        # 缺输入时 confirm_caliber 返回 409 CALIBER_INPUT_MISSING
        draft5 = BoardDraft.objects.get(board_id=self.board.id)
        raw_miss = copy.deepcopy(draft5.analysis)
        raw_miss["plans"][0]["calibers"][0]["inputs"] = {}
        boards_service.write_draft(
            self.board.id,
            expected_revision=5,
            by="agent",
            analysis=Analysis.model_validate(raw_miss),
        )
        with self.assertRaises(Problem) as caught_miss:
            boards_service.confirm_caliber(
                self.board.id,
                self.owner.id,
                cal_id,
                basis_digest="any",
                expected_revision=6,
            )
        self.assertEqual(caught_miss.exception.code, "CALIBER_INPUT_MISSING")

    def test_remap_across_sources_preserves_old_version_source(self):
        tb_orders = encode_id("table", self.seeded["tables"]["orders"].id)
        fd_o_id = encode_id("field", self.seeded["fields"]["o_id"].id)
        fd_o_due = encode_id("field", self.seeded["fields"]["o_due"].id)

        _, made = boards_service.create_draft_plan(
            self.board.id,
            self.owner.id,
            expected_revision=1,
            selection={
                "base_table": tb_orders,
                "metric": {"kind": "field", "field": fd_o_due, "agg": "sum"},
            },
        )
        # 构造目标个人文件源
        file_seed = _seed_file_source(self.owner, name="月度台账.csv")
        f_src = file_seed["source"]
        tb_csv = encode_id("table", file_seed["table"].id)
        fd_csv_no = encode_id("field", file_seed["fields"]["no"].id)
        fd_csv_amt = encode_id("field", file_seed["fields"]["amt"].id)

        r = _send(
            self.client,
            "post",
            f"/boards/{self.b_ref}/draft/remap",
            {
                "to_source_id": encode_id("source", f_src.id),
                "to_file_version_id": encode_id("file_version", file_seed["fv"].id),
                "tables": [{"from": tb_orders, "to": tb_csv}],
                "fields": [
                    {"from": fd_o_id, "to": fd_csv_no},
                    {"from": fd_o_due, "to": fd_csv_amt},
                ],
            },
            **{"If-Match": '"2"'},
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.board.refresh_from_db()
        self.assertEqual(self.board.source_id, f_src.id)
        d = _send(self.client, "get", f"/boards/{self.b_ref}/draft").json()
        self.assertEqual(d["data"]["state"], "current")
        self.assertEqual(d["data"]["file_version_no"], 1)


# ==============================================================================
# 4. 保存门禁、全部 13 类阻断、10 分钟复用、幂等、版本与文件绑定
# ==============================================================================
class SaveGateAndVersionsTests(RealDbTestCase):
    """完整保存门禁（13 类阻断）、10 分钟复用、幂等、历史版本与文件解除/重绑。"""

    def setUp(self):
        self.admin = _user("boss", role="admin", display_name="周岩")
        self.owner = _user("linxia", display_name="林夏")
        self.other = _user("zhouning", display_name="周宁")
        self.seeded = _seed_db_source(self.admin, self.owner)
        self.src = self.seeded["source"]
        self.board = boards_service.create_board(self.owner.id, self.src.id, "经营看板")
        self.conv_id = _create_conversation(self.board)
        self.b_ref = encode_id("board", self.board.id)
        self.client = Client()
        _login(self.client, "linxia")

        tb_orders = encode_id("table", self.seeded["tables"]["orders"].id)
        fd_o_due = encode_id("field", self.seeded["fields"]["o_due"].id)
        _, created = boards_service.create_draft_plan(
            self.board.id,
            self.owner.id,
            expected_revision=1,
            selection={
                "base_table": tb_orders,
                "metric": {"kind": "field", "field": fd_o_due, "agg": "sum"},
            },
        )
        self.plan_id = created["plan"]["id"]
        self.metric_out = created["values"][0]
        boards_service.write_draft(
            self.board.id,
            expected_revision=2,
            by="user",
            page=_simple_page_for_plan(self.plan_id, self.metric_out),
            interaction=_empty_interaction(),
        )
        self.rev = 3

    def _save_api(self, *, rev=None, preview_confirmed=True, key="idem-save-0001"):
        return _send(
            self.client,
            "post",
            f"/boards/{self.b_ref}/versions",
            {
                "draft_revision": self.rev if rev is None else rev,
                "preview_confirmed": preview_confirmed,
            },
            **{"Idempotency-Key": key},
        )

    def test_gate_blocks_revision_preview_empty_schema_caliber_and_relations(self):
        # 1. draft_revision 不符 -> 412
        r412 = self._save_api(rev=999)
        self.assertEqual(r412.status_code, 412)
        self.assertEqual(r412.json()["code"], "REVISION_CONFLICT")

        # 2. PREVIEW_NOT_CONFIRMED
        r_prev = self._save_api(preview_confirmed=False)
        self.assertEqual(r_prev.status_code, 409)
        self.assertEqual(r_prev.json()["code"], "SAVE_BLOCKED")
        self.assertIn(
            "PREVIEW_NOT_CONFIRMED", {b["code"] for b in r_prev.json()["details"]["blockers"]}
        )

        # 3. EMPTY_PAGE + SCHEMA_INVALID (OUTPUT_DANGLING)
        bad_page = PageDoc.model_validate(
            {
                "schema": PAGE_SCHEMA,
                "pages": [
                    {"id": "pg_empty", "title": "空页", "widgets": []},
                    {
                        "id": "pg_bad",
                        "title": "坏页",
                        "widgets": [
                            {
                                "id": "wg_1",
                                "type": "kpi",
                                "v": 1,
                                "span": 6,
                                "props": {"title": "坏"},
                                "binding": {
                                    "plan_id": self.plan_id,
                                    "rows": "total",
                                    "value": "ou_nope",
                                },
                            }
                        ],
                    },
                ],
                "panels": [],
            }
        )
        boards_service.write_draft(
            self.board.id, expected_revision=self.rev, by="user", page=bad_page
        )
        self.rev += 1
        r_es = self._save_api()
        self.assertEqual(r_es.status_code, 409)
        codes = {b["code"] for b in r_es.json()["details"]["blockers"]}
        self.assertTrue({"EMPTY_PAGE", "SCHEMA_INVALID"} <= codes)

        # 恢复正常页面
        boards_service.write_draft(
            self.board.id,
            expected_revision=self.rev,
            by="user",
            page=_simple_page_for_plan(self.plan_id, self.metric_out),
        )
        self.rev += 1

        # 4. CALIBER_UNCONFIRMED 与 CALIBER_INPUT_MISSING
        draft = BoardDraft.objects.get(board_id=self.board.id)
        raw_unconf = copy.deepcopy(draft.analysis)
        raw_unconf["calibers"][0].pop("confirmed", None)
        boards_service.write_draft(
            self.board.id,
            expected_revision=self.rev,
            by="agent",
            analysis=Analysis.model_validate(raw_unconf),
        )
        self.rev += 1
        self.assertIn(
            "CALIBER_UNCONFIRMED",
            {b["code"] for b in self._save_api().json()["details"]["blockers"]},
        )

        raw_miss = copy.deepcopy(raw_unconf)
        raw_miss["plans"][0]["calibers"][0]["inputs"] = {}
        boards_service.write_draft(
            self.board.id,
            expected_revision=self.rev,
            by="agent",
            analysis=Analysis.model_validate(raw_miss),
        )
        self.rev += 1
        self.assertIn(
            "CALIBER_INPUT_MISSING",
            {b["code"] for b in self._save_api().json()["details"]["blockers"]},
        )

        # 5. RELATION_PENDING（带 ticket_no）与 RELATION_REJECTED
        tb_orders = encode_id("table", self.seeded["tables"]["orders"].id)
        fd_s_name = encode_id("field", self.seeded["fields"]["s_name"].id)
        fd_o_due = encode_id("field", self.seeded["fields"]["o_due"].id)
        boards_service.write_draft(
            self.board.id,
            expected_revision=self.rev,
            by="user",
            analysis=Analysis.model_validate(draft.analysis),
        )
        self.rev += 1
        _, rel_plan = boards_service.create_draft_plan(
            self.board.id,
            self.owner.id,
            expected_revision=self.rev,
            selection={
                "base_table": tb_orders,
                "dimension": {"field": fd_s_name, "bucket": None},
                "metric": {"kind": "field", "field": fd_o_due, "agg": "sum"},
            },
        )
        self.rev = rel_plan["revision"]
        # 把 orders→stores 关系改为待确认并创建一条 admin_request
        rel_os = self.seeded["relations"]["os"]
        RelationConfirmation.objects.filter(relation_id=rel_os.id).delete()
        tid = new_uuid()
        execute(
            "INSERT INTO task (id, kind, conversation_id, source_id, created_by, status)"
            " VALUES (%s, 'business_turn', %s, %s, %s, 'waiting_admin')",
            [tid, self.conv_id, self.src.id, self.owner.id],
        )
        execute(
            "INSERT INTO admin_request (kind, source_id, task_id, question_ids, from_table_id, to_table_id, reason, requested_by, status, relation_id)"
            " VALUES ('relation', %s, %s, '{}', %s, %s, '待确认订单到门店关系', %s, 'open', %s)",
            [self.src.id, tid, rel_os.from_table_id, rel_os.to_table_id, self.owner.id, rel_os.id],
        )
        b_pend = self._save_api().json()["details"]["blockers"]
        pend_items = [b for b in b_pend if b["code"] == "RELATION_PENDING"]
        self.assertTrue(pend_items)
        self.assertIsNotNone(pend_items[0].get("ticket_no"))

        # 改为 rejected -> RELATION_REJECTED
        RelationConfirmation.objects.create(
            relation_id=rel_os.id,
            structure_id=self.seeded["structure"].id,
            status="rejected",
            basis="manual",
            decided_id=self.admin.id,
        )
        b_rej = self._save_api().json()["details"]["blockers"]
        self.assertIn("RELATION_REJECTED", {b["code"] for b in b_rej})

    def test_gate_blocks_task_cancelled_and_verification_states_and_access_revoked(self):
        draft = BoardDraft.objects.get(board_id=self.board.id)
        analysis = Analysis.model_validate(draft.analysis)

        # 1. TASK_CANCELLED（插入 cancelled 任务，旧的 passed 执行不能放行）
        _record_execution(
            board=self.board,
            user=self.owner,
            analysis=analysis,
            plan_id=self.plan_id,
            structure_id=self.seeded["structure"].id,
            grant_epoch=self.src.grant_epoch,
            verification_status="passed",
            minutes_ago=5,
        )
        cancel_ts = timezone.now() - timedelta(minutes=2)
        execute(
            "INSERT INTO task (id, kind, conversation_id, source_id, created_by, status, finished_at)"
            " VALUES (%s, 'business_turn', %s, %s, %s, 'cancelled', %s)",
            [new_uuid(), self.conv_id, self.src.id, self.owner.id, cancel_ts],
        )
        r_cancel = self._save_api()
        self.assertEqual(r_cancel.status_code, 409)
        self.assertIn("TASK_CANCELLED", {b["code"] for b in r_cancel.json()["details"]["blockers"]})

        # 重新核对在取消之后通过 -> TASK_CANCELLED 解除！
        _record_execution(
            board=self.board,
            user=self.owner,
            analysis=analysis,
            plan_id=self.plan_id,
            structure_id=self.seeded["structure"].id,
            grant_epoch=self.src.grant_epoch,
            verification_status="passed",
            started_at=timezone.now() - timedelta(seconds=10),
        )
        self.assertEqual(boards_service.blockers(self.board.id, self.owner.id), [])

        # 2. VERIFICATION_FAILED / VERIFICATION_INCONCLUSIVE / VERIFICATION_INSUFFICIENT / EXECUTION_FAILED
        for status, vstatus, expected_code in (
            ("succeeded", "failed", "VERIFICATION_FAILED"),
            ("succeeded", "inconclusive", "VERIFICATION_INCONCLUSIVE"),
            ("succeeded", "insufficient", "VERIFICATION_INSUFFICIENT"),
            ("failed", None, "EXECUTION_FAILED"),
        ):
            _record_execution(
                board=self.board,
                user=self.owner,
                analysis=analysis,
                plan_id=self.plan_id,
                structure_id=self.seeded["structure"].id,
                grant_epoch=self.src.grant_epoch,
                status=status,
                verification_status=vstatus,
                started_at=timezone.now(),
            )
            time.sleep(0.005)
            codes = {b["code"] for b in boards_service.blockers(self.board.id, self.owner.id)}
            self.assertIn(expected_code, codes)

        # 3. ACCESS_REVOKED
        SourceGrant.objects.filter(source_id=self.src.id, user_id=self.owner.id).update(
            revoked_at=timezone.now(), end_reason="revoked"
        )
        self.assertIn(
            "ACCESS_REVOKED",
            {b["code"] for b in boards_service.blockers(self.board.id, self.owner.id)},
        )

    def test_save_version_reuses_10min_execution_idempotency_and_history_restore(self):
        draft = BoardDraft.objects.get(board_id=self.board.id)
        analysis = Analysis.model_validate(draft.analysis)

        # 放入一条 2 分钟内的 passed 记录，保存应直接复用而不调用 run_plan_sync
        reused_ex = _record_execution(
            board=self.board,
            user=self.owner,
            analysis=analysis,
            plan_id=self.plan_id,
            structure_id=self.seeded["structure"].id,
            grant_epoch=self.src.grant_epoch,
            verification_status="passed",
            minutes_ago=2,
        )
        with mock.patch("tao.query.service.run_plan_sync") as mocked_run:
            r1 = self._save_api(key="idem-save-v1-0001")
            self.assertEqual(r1.status_code, 201, r1.content)
            mocked_run.assert_not_called()

        v1_id = r1.json()["version_id"]
        self.assertEqual(r1.json()["version_no"], 1)
        v1 = BoardVersion.objects.get(id=decode_id("version", v1_id))
        self.assertEqual(
            v1.evidence["executions"][self.plan_id], encode_id("execution", reused_ex.id)
        )
        self.assertTrue(VersionDependency.objects.filter(version_id=v1.id, kind="table").exists())
        self.assertTrue(
            AuditLog.objects.filter(action="board.save_version", target_id=v1.id).exists()
        )

        # get_draft 显示 saved_version_no = 1
        d1 = _send(self.client, "get", f"/boards/{self.b_ref}/draft").json()
        self.assertEqual(d1["saved_version_no"], 1)

        # 幂等重放：相同键和相同正文直接返回 V1，不新建 V2
        with mock.patch("tao.query.service.run_plan_sync") as mocked_run:
            r_replay = self._save_api(key="idem-save-v1-0001")
            self.assertEqual(r_replay.status_code, 201)
            self.assertEqual(r_replay.json(), r1.json())
            mocked_run.assert_not_called()

        # 相同键不同正文 -> 422 IDEMPOTENCY_MISMATCH
        r_mismatch = self._save_api(rev=99, key="idem-save-v1-0001")
        self.assertEqual(r_mismatch.status_code, 422)
        self.assertEqual(r_mismatch.json()["code"], "IDEMPOTENCY_MISMATCH")

        # 记录超过 10 分钟后保存 V2：必须现场调用 run_plan_sync
        QueryExecution.objects.filter(id=reused_ex.id).update(
            started_at=timezone.now() - timedelta(minutes=15)
        )
        # 改一下草稿标题让草稿与 V1 不同（saved_version_no 变 None）
        p2 = _simple_page_for_plan(self.plan_id, self.metric_out)
        p2.pages[0].title = "第二版概览"
        boards_service.write_draft(self.board.id, expected_revision=self.rev, by="user", page=p2)
        self.rev += 1
        self.assertIsNone(
            _send(self.client, "get", f"/boards/{self.b_ref}/draft").json()["saved_version_no"]
        )

        with mock.patch(
            "tao.query.service.run_plan_sync", side_effect=_fake_query_result
        ) as mocked_run:
            r2 = self._save_api(key="idem-save-v2-0002")
            self.assertEqual(r2.status_code, 201, r2.content)
            self.assertEqual(r2.json()["version_no"], 2)
            mocked_run.assert_called_once()

        v2_id = r2.json()["version_id"]

        # 事务内 grant_epoch 变化时拒绝保存且不落新版本
        def bump_epoch_and_pass(req, _ctx):
            DataSource.objects.filter(id=self.src.id).update(grant_epoch=self.src.grant_epoch + 1)
            return _fake_query_result(req)

        with mock.patch("tao.query.service.run_plan_sync", side_effect=bump_epoch_and_pass):
            r_race = self._save_api(key="idem-save-v3-race")
            self.assertEqual(r_race.status_code, 409)
            self.assertEqual(r_race.json()["code"], "SAVE_BLOCKED")
            self.assertEqual(BoardVersion.objects.filter(board_id=self.board.id).count(), 2)

        # 版本列表（从新到旧）与单版本读取
        lv = _send(self.client, "get", f"/boards/{self.b_ref}/versions")
        self.assertEqual(lv.status_code, 200)
        self.assertEqual([x["version_no"] for x in lv.json()["items"]], [2, 1])

        gv1 = _send(self.client, "get", f"/versions/{v1_id}")
        self.assertEqual(gv1.status_code, 200, gv1.content)
        self.assertEqual(gv1.json()["page"]["pages"][0]["title"], "概览")

        # 不存在的版本返回 404，绝不改给最新版
        self.assertEqual(
            _send(self.client, "get", f"/versions/{encode_id('version', new_uuid())}").status_code,
            404,
        )

        # 恢复 V1 到草稿（带 If-Match），V1 和 V2 均保持不变
        restored = _send(
            self.client,
            "post",
            f"/versions/{v1_id}/restore",
            **{"If-Match": f'"{self.rev}"'},
        )
        self.assertEqual(restored.status_code, 200, restored.content)
        self.assertEqual(restored.json()["revision"], self.rev + 1)
        d_restored = _send(self.client, "get", f"/boards/{self.b_ref}/draft").json()
        self.assertEqual(d_restored["page"]["pages"][0]["title"], "概览")
        self.assertEqual(
            _send(self.client, "get", f"/versions/{v2_id}").json()["page"]["pages"][0]["title"],
            "第二版概览",
        )

    def test_save_version_timeout_returns_504(self):
        with mock.patch("tao.query.service.run_plan_sync", side_effect=Problem("QUERY_TIMEOUT")):
            resp = self._save_api(key="idem-timeout-0001")
        self.assertEqual(resp.status_code, 504)
        self.assertEqual(resp.json()["code"], "QUERY_TIMEOUT")

    def test_save_version_live_verification_failure_and_version_access_checks(self):
        # run_plan_sync 抛出 VERIFICATION_FAILED / INCONCLUSIVE / INSUFFICIENT 时转为 409 SAVE_BLOCKED
        ex_ref = encode_id("execution", new_uuid())
        for code in (
            "VERIFICATION_FAILED",
            "VERIFICATION_INCONCLUSIVE",
            "VERIFICATION_INSUFFICIENT",
        ):
            with mock.patch(
                "tao.query.service.run_plan_sync",
                side_effect=Problem(code, details={"execution_id": ex_ref}),
            ):
                r = self._save_api(key=f"idem-live-{code.lower()}")
            self.assertEqual(r.status_code, 409)
            self.assertEqual(r.json()["code"], "SAVE_BLOCKED")
            blocker = r.json()["details"]["blockers"][0]
            self.assertEqual(blocker["code"], code)
            self.assertEqual(blocker["execution_id"], ex_ref)

        # 正常保存 V1 后测试版本访问权限：非所有者 404、撤权 403、归档后 get_version 409 但 list_versions 200
        with mock.patch("tao.query.service.run_plan_sync", side_effect=_fake_query_result):
            r1 = self._save_api(key="idem-perm-v1-0001")
        self.assertEqual(r1.status_code, 201)
        v1_id = r1.json()["version_id"]

        # 核对 draft_definitions 与 version_definitions
        d_defs = boards_service.draft_definitions(self.board.id)
        v_defs = boards_service.version_definitions(decode_id("version", v1_id))
        self.assertEqual(d_defs.target.structure_id, self.seeded["structure"].id)
        self.assertIsNone(d_defs.binding_no)
        self.assertEqual(v_defs.target.structure_id, self.seeded["structure"].id)
        self.assertIsNone(v_defs.binding_no)

        other_client = Client()
        _login(other_client, "zhouning")
        self.assertEqual(_send(other_client, "get", f"/versions/{v1_id}").status_code, 404)

        # 撤权后打开历史版本返回 403 ACCESS_REVOKED
        SourceGrant.objects.filter(source_id=self.src.id, user_id=self.owner.id).update(
            revoked_at=timezone.now(), end_reason="revoked"
        )
        r403 = _send(self.client, "get", f"/versions/{v1_id}")
        self.assertEqual(r403.status_code, 403)
        self.assertEqual(r403.json()["code"], "ACCESS_REVOKED")
        SourceGrant.objects.filter(source_id=self.src.id, user_id=self.owner.id).update(
            revoked_at=None, end_reason=None
        )

        # 归档后 get_version 返回 409 BOARD_ARCHIVED，list_versions 仍返回 200
        boards_service.archive_board(self.board.id, self.owner.id, confirmed=True)
        self.assertEqual(
            _send(self.client, "get", f"/versions/{v1_id}").json()["code"], "BOARD_ARCHIVED"
        )
        self.assertEqual(
            _send(self.client, "get", f"/boards/{self.b_ref}/versions").status_code, 200
        )

        # 恢复看板后，如果版本是更高主版本协议，拒绝打开并返回 409 STATE_CONFLICT
        boards_service.restore_board(self.board.id, self.owner.id)
        v_future = BoardVersion.objects.create(
            board_id=self.board.id,
            version_no=2,
            source_id=self.src.id,
            structure_id=self.seeded["structure"].id,
            analysis={
                "schema": "tao.analysis/2.0",
                "timezone": "Asia/Shanghai",
                "calibers": [],
                "plans": [],
            },
            page={"schema": PAGE_SCHEMA, "pages": [], "panels": []},
            interaction={"schema": INTERACTION_SCHEMA, "variables": [], "rules": []},
            content_hash="future",
            created_id=self.owner.id,
        )
        r_future = _send(self.client, "get", f"/versions/{encode_id('version', v_future.id)}")
        self.assertEqual(r_future.status_code, 409)
        self.assertEqual(r_future.json()["code"], "STATE_CONFLICT")

    def test_file_board_binding_release_and_attach(self):
        fseed = _seed_file_source(self.owner)
        fboard = boards_service.create_board(self.owner.id, fseed["source"].id, "文件看板")
        tb_csv = encode_id("table", fseed["table"].id)
        fd_amt = encode_id("field", fseed["fields"]["amt"].id)
        _, made = boards_service.create_draft_plan(
            fboard.id,
            self.owner.id,
            expected_revision=1,
            selection={
                "base_table": tb_csv,
                "metric": {"kind": "field", "field": fd_amt, "agg": "sum"},
            },
        )
        boards_service.write_draft(
            fboard.id,
            expected_revision=2,
            by="user",
            page=_simple_page_for_plan(made["plan"]["id"], made["values"][0]),
            interaction=_empty_interaction(),
        )
        with mock.patch("tao.query.service.run_plan_sync", side_effect=_fake_query_result):
            ver = boards_service.save_version(
                fboard.id,
                self.owner.id,
                draft_revision=3,
                preview_confirmed=True,
                session_epoch=UserAccount.objects.get(id=self.owner.id).session_epoch,
                idempotency_key="idem-file-v1-0001",
            )
        binding = VersionDataBinding.objects.get(version_id=ver.id)
        self.assertEqual(binding.state, "current")
        self.assertEqual(binding.file_version_id, fseed["fv"].id)

        # 模拟停在旧版（held）时，list_versions 正确解码 jsonb issues
        held_issue = [
            {
                "code": "FIELD_MISSING",
                "field": "金额",
                "plan_ids": [made["plan"]["id"]],
                "widget_ids": ["wg_1"],
                "handled_by": "owner",
            }
        ]
        VersionDataBinding.objects.filter(version_id=ver.id).update(state="held", issues=held_issue)
        lv = _send(self.client, "get", f"/boards/{encode_id('board', fboard.id)}/versions")
        self.assertEqual(lv.status_code, 200, lv.content)
        self.assertEqual(lv.json()["items"][0]["data"]["state"], "held")
        self.assertEqual(
            lv.json()["items"][0]["data"]["newer"]["issues"][0]["code"], "FIELD_MISSING"
        )
        VersionDataBinding.objects.filter(version_id=ver.id).update(state="current", issues=[])

        # 解除版本与草稿的数据绑定
        boards_service.release_board_data(
            fboard.id, self.owner.id, version_ids=[ver.id], include_draft=True
        )
        with self.assertRaises(Problem) as caught_det:
            boards_service.version_definitions(ver.id)
        self.assertEqual(caught_det.exception.code, "DATA_DETACHED")

        # 解除后仍能查看版本定义，data.state 为 detached
        v_detail = _send(self.client, "get", f"/versions/{encode_id('version', ver.id)}")
        self.assertEqual(v_detail.status_code, 200, v_detail.content)
        self.assertEqual(v_detail.json()["data"]["state"], "detached")
        self.assertIsNone(v_detail.json()["data"]["file_version_no"])

        # 重新绑定：试算失败保持 detached 并列出 issues
        with mock.patch(
            "tao.query.service.run_plan_sync", side_effect=Problem("VERIFICATION_FAILED")
        ):
            failed_attach = boards_service.attach_version_data(ver.id, self.owner.id)
        self.assertEqual(failed_attach["state"], "detached")
        self.assertEqual(failed_attach["newer"]["issues"][0]["code"], "CHECK_FAILED")

        # 重新绑定：试算通过恢复为 current 且 binding_no 递增
        with mock.patch("tao.query.service.run_plan_sync", side_effect=_fake_query_result):
            ok_attach = boards_service.attach_version_data(ver.id, self.owner.id)
        self.assertEqual(ok_attach["state"], "current")
        self.assertEqual(ok_attach["file_version_no"], 1)
        self.assertEqual(ok_attach["binding_no"], 3)


# ==============================================================================
# 5. common.access.verify 的 board 钩子测试
# ==============================================================================
class AccessHookTests(RealDbTestCase):
    """核对 ``boards/hooks.py`` 登记到 ``tao.common.access`` 的 ``board`` 检查。"""

    def setUp(self):
        self.admin = _user("boss", role="admin")
        self.owner = _user("linxia")
        self.other = _user("zhouning")
        self.fseed = _seed_file_source(self.owner)
        self.board = boards_service.create_board(self.owner.id, self.fseed["source"].id, "文件看板")
        self.other_board = boards_service.create_board(
            self.owner.id, self.fseed["source"].id, "另一看板"
        )
        self.ver = BoardVersion.objects.create(
            board_id=self.board.id,
            version_no=1,
            source_id=self.fseed["source"].id,
            structure_id=self.fseed["structure"].id,
            file_version_id=self.fseed["fv"].id,
            analysis=BoardDraft.objects.get(board_id=self.board.id).analysis,
            page=BoardDraft.objects.get(board_id=self.board.id).page,
            interaction=BoardDraft.objects.get(board_id=self.board.id).interaction,
            content_hash="h1",
            created_id=self.owner.id,
        )
        VersionDataBinding.objects.create(
            version_id=self.ver.id,
            source_id=self.fseed["source"].id,
            file_version_id=self.fseed["fv"].id,
            structure_id=self.fseed["structure"].id,
            state="current",
            checked_file_version_id=self.fseed["fv"].id,
        )

    def test_verify_board_owner_non_owner_archived_detached_and_system(self):
        # 1. 所有者正常通过
        granted = access.verify(
            AccessContext(
                actor="user",
                process="web",
                user_id=self.owner.id,
                session_epoch=self.owner.session_epoch,
                board_id=self.board.id,
                version_id=self.ver.id,
            )
        )
        self.assertEqual(granted, Granted(owner_id=self.owner.id, allow_detail=True))

        # 2. 非所有者返回 404
        with self.assertRaises(Problem) as caught_other:
            access.verify(
                AccessContext(
                    actor="user",
                    process="web",
                    user_id=self.other.id,
                    session_epoch=self.other.session_epoch,
                    board_id=self.board.id,
                )
            )
        self.assertEqual(caught_other.exception.code, "NOT_FOUND")

        # 3. 版本不属于该看板返回 404
        with self.assertRaises(Problem) as caught_wrong_ver:
            access.verify(
                AccessContext(
                    actor="user",
                    process="web",
                    user_id=self.owner.id,
                    session_epoch=self.owner.session_epoch,
                    board_id=self.other_board.id,
                    version_id=self.ver.id,
                )
            )
        self.assertEqual(caught_wrong_ver.exception.code, "NOT_FOUND")

        # 4. 解除绑定后：普通用户返回 DATA_DETACHED，system 试算放行并按当前所有者授权
        boards_service.release_board_data(self.board.id, self.owner.id, version_ids=[self.ver.id])
        with self.assertRaises(Problem) as caught_det:
            access.verify(
                AccessContext(
                    actor="user",
                    process="web",
                    user_id=self.owner.id,
                    session_epoch=self.owner.session_epoch,
                    board_id=self.board.id,
                    version_id=self.ver.id,
                )
            )
        self.assertEqual(caught_det.exception.code, "DATA_DETACHED")

        sys_granted = access.verify(
            AccessContext(
                actor="system",
                process="web",
                board_id=self.board.id,
                version_id=self.ver.id,
            )
        )
        self.assertEqual(sys_granted, Granted(owner_id=self.owner.id, allow_detail=True))

        # 5. 归档后返回 BOARD_ARCHIVED（普通用户与 system 均拒绝）
        boards_service.archive_board(self.board.id, self.owner.id, confirmed=True)
        with self.assertRaises(Problem) as caught_arch:
            access.verify(
                AccessContext(
                    actor="user",
                    process="web",
                    user_id=self.owner.id,
                    session_epoch=self.owner.session_epoch,
                    board_id=self.board.id,
                )
            )
        self.assertEqual(caught_arch.exception.code, "BOARD_ARCHIVED")
        with self.assertRaises(Problem) as caught_sys_arch:
            access.verify(AccessContext(actor="system", process="web", board_id=self.board.id))
        self.assertEqual(caught_sys_arch.exception.code, "BOARD_ARCHIVED")
