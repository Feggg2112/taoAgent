"""查询编译、计划业务校验、方言适配器与两侧核对的单元测试与真库验证。

纯单测不依赖外部数据库即可完整验证；设置 ``TAO_SAMPLES=pg,my`` 时追加在真实只读
PostgreSQL 16 和 MySQL 8.4 样本库上的四份示例计划执行、合并拆分、翻页、防错与对账验证。
"""

from __future__ import annotations

import json
import os
import unittest
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import sqlalchemy as sa
from django.test import SimpleTestCase

from tao.catalog.resolve import Catalog, FieldInfo, RelationInfo
from tao.common.errors import Problem
from tao.definitions.analysis import Analysis, Plan
from tao.query.adapters import get_adapter
from tao.query.calibers import confirm, explain
from tao.query.compiled import (
    MAX_SAFE_INT,
    RowLimit,
    compile_key_stats,
    compile_match_stats,
    compile_members,
    compile_plan,
    resolve_params,
)
from tao.query.plan_check import check_analysis
from tao.query.reconcile import GroupFact, reconcile
from tao.query.tree import build_tree
from tests.samples import (
    BUSINESS_NOW,
    DECEMBER,
    enabled_samples,
    make_catalog,
    make_table,
    raw_connection,
    sales_analysis,
    sales_catalog,
    uid,
)

FIXTURE_DECEMBER = Path(__file__).resolve().parent / "fixtures/sales_december.json"


def confirmed_sales_analysis(catalog: Catalog) -> Analysis:
    """用 ``calibers.explain`` + ``calibers.confirm`` 刷新示例分析定义的真实指纹。"""
    analysis = sales_analysis()
    for idx, exp in enumerate(explain(analysis, catalog), 1):
        analysis = confirm(analysis, exp, f"cc_confirmed_{idx}")
    return analysis


def compile_sql_text(stmt: sa.Select | sa.CompoundSelect, kind: str) -> str:
    """用对应方言编译 SQLAlchemy 语句（不内联用户参数），便于断言方言语法与参数化。"""
    dialect = get_adapter(kind).dialect()
    return str(stmt.compile(dialect=dialect))


def make_ratio_analysis(
    source_ref: str = "src_sales", structure_ref: str = "st_sales_3"
) -> Analysis:
    """构造含比值（``if`` + ``{"const": "0"}`` + ``{"each_row": 1}``）的退款率分析定义。"""
    raw = {
        "schema": "tao.analysis/1.0",
        "timezone": "Asia/Shanghai",
        "calibers": [
            {
                "id": "cb_refund_rate",
                "term": "退款率",
                "statement": "退款率 = 发生退款的订单数 ÷ 订单数",
                "row": "一张订单",
                "inputs": [
                    {"id": "in_refund", "meaning": "退款金额", "when_missing": "0"},
                    {"id": "in_orders", "meaning": "订单数"},
                ],
                "value": {
                    "op": "div",
                    "args": [
                        {
                            "op": "if",
                            "args": [
                                {"op": "gt", "args": [{"input": "in_refund"}, {"const": "0"}]},
                                {"const": "1"},
                                {"const": "0"},
                            ],
                        },
                        {"input": "in_orders"},
                    ],
                },
                "aggregate": "ratio",
                "conditions": [{"id": "cn_valid", "meaning": "不含已取消订单"}],
                "period_by": "下单时间",
            }
        ],
        "plans": [
            {
                "id": "pl_refund_rate",
                "title": "各区退款率",
                "mode": "aggregate",
                "calibers": [
                    {
                        "caliber_id": "cb_refund_rate",
                        "as": "rw_rate",
                        "inputs": {
                            "in_refund": {"ref": "ms_refund"},
                            "in_orders": {"each_row": 1},
                        },
                        "conditions": {"cn_valid": "ft_valid"},
                        "period": "ft_month",
                    }
                ],
                "source": {"source_id": source_ref, "structure_id": structure_ref},
                "base": {"table": "tb_orders", "grain": ["fd_o_id"]},
                "lookups": [
                    {
                        "id": "lk_region",
                        "table": "tb_regions",
                        "path": ["rl_order_store", "rl_store_city", "rl_city_region"],
                    }
                ],
                "rollups": [
                    {
                        "id": "ru_refund",
                        "table": "tb_refunds",
                        "path": ["rl_refund_payment", "rl_payment_order"],
                        "filters": [],
                        "measures": [{"id": "ms_refund", "agg": "sum", "field": "fd_r_amount"}],
                    }
                ],
                "filters": [
                    {
                        "id": "ft_valid",
                        "at": "base",
                        "field": "fd_o_status",
                        "op": "not_in",
                        "value": ["cancelled"],
                    },
                    {
                        "id": "ft_month",
                        "at": "base",
                        "field": "fd_o_at",
                        "op": "in_window",
                        "param": "pa_month",
                    },
                ],
                "dimensions": [{"id": "dm_region", "at": "lk_region", "field": "fd_g_name"}],
                "metrics": [{"id": "mt_rate", "caliber_id": "cb_refund_rate"}],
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
                    }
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
                        "id": "ou_rate",
                        "from": "mt_rate",
                        "role": "metric",
                        "type": "decimal",
                        "label": "退款率",
                        "digits": 4,
                    },
                ],
                "totals": True,
                "sort": [{"by": "ou_region", "dir": "asc"}],
                "limit": 50,
            }
        ],
    }
    return Analysis.model_validate(raw)


def execute_compiled(con: sa.Connection, compiled: Any) -> dict[str, list[tuple[Any, ...]]]:
    """逐条执行编译出的主查询、基准和覆盖语句并收集 ``Results``。"""
    results: dict[str, list[tuple[Any, ...]]] = {}
    stmts = [*compiled.main, *compiled.baseline]
    if compiled.coverage is not None:
        stmts.append(compiled.coverage)
    for stmt in stmts:
        rows = [tuple(r) for r in con.execute(stmt.select).fetchall()]
        assert len(rows) <= stmt.max_rows, (
            f"{stmt.name} 返回 {len(rows)} 行，超过上限 {stmt.max_rows}"
        )
        results[stmt.name] = rows
    return results


# ---------------------------------------------------------------- 1. 参数解析测试
class ResolveParamsTests(SimpleTestCase):
    """覆盖相对/绝对时间窗、``TAO_BUSINESS_NOW``、检索词摘要与非法参数拒绝。"""

    def setUp(self) -> None:
        self.analysis = sales_analysis()

    def test_relative_windows_with_fixed_business_now(self) -> None:
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            # 本月 = 2026 年 12 月
            sales = self.analysis.plan("pl_sales")
            assert sales is not None
            r_sales = resolve_params(sales, {}, timezone="Asia/Shanghai")
            self.assertEqual(
                r_sales.window,
                {"from": "2026-12-01T00:00:00", "to": "2027-01-01T00:00:00"},
            )
            self.assertEqual(
                r_sales.bound["pa_month"],
                (datetime(2026, 12, 1), datetime(2027, 1, 1)),
            )

            # 近三月 = 10、11、12 月（offset=0 向前数 3 个月）
            trend = self.analysis.plan("pl_trend")
            assert trend is not None
            r_trend = resolve_params(trend, {}, timezone="Asia/Shanghai")
            self.assertEqual(
                r_trend.window,
                {"from": "2026-10-01T00:00:00", "to": "2027-01-01T00:00:00"},
            )

            # 上上月 = 2026 年 10 月（offset=-2, length=1）
            refund = self.analysis.plan("pl_refund_orders")
            assert refund is not None
            r_refund = resolve_params(refund, {}, timezone="Asia/Shanghai")
            self.assertEqual(
                r_refund.window,
                {"from": "2026-10-01T00:00:00", "to": "2026-11-01T00:00:00"},
            )

            # 绝对时间：固定 2026-10
            r_abs = resolve_params(
                sales,
                {"pa_month": {"unit": "month", "at": "2026-10", "length": 1}},
                timezone="Asia/Shanghai",
            )
            self.assertEqual(
                r_abs.window,
                {"from": "2026-10-01T00:00:00", "to": "2026-11-01T00:00:00"},
            )

    def test_all_time_units_relative_and_absolute(self) -> None:
        raw = self.analysis.plan("pl_sales").to_json()  # type: ignore[union-attr]
        raw["params"][0]["allow"]["units"] = ["day", "week", "month", "quarter", "year"]
        plan = Plan.model_validate(raw)
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            # 2026-12-26 是周六，该周周一为 2026-12-21
            r_day = resolve_params(
                plan,
                {"pa_month": {"unit": "day", "offset": 0, "length": 2}},
                timezone="Asia/Shanghai",
            )
            self.assertEqual(
                r_day.window, {"from": "2026-12-25T00:00:00", "to": "2026-12-27T00:00:00"}
            )
            r_week = resolve_params(
                plan,
                {"pa_month": {"unit": "week", "offset": 0, "length": 1}},
                timezone="Asia/Shanghai",
            )
            self.assertEqual(
                r_week.window, {"from": "2026-12-21T00:00:00", "to": "2026-12-28T00:00:00"}
            )
            r_q = resolve_params(
                plan,
                {"pa_month": {"unit": "quarter", "offset": -1, "length": 1}},
                timezone="Asia/Shanghai",
            )
            self.assertEqual(
                r_q.window, {"from": "2026-07-01T00:00:00", "to": "2026-10-01T00:00:00"}
            )
            r_y = resolve_params(
                plan,
                {"pa_month": {"unit": "year", "at": "2026", "length": 1}},
                timezone="Asia/Shanghai",
            )
            self.assertEqual(
                r_y.window, {"from": "2026-01-01T00:00:00", "to": "2027-01-01T00:00:00"}
            )

    def test_search_param_stores_digest_not_plaintext(self) -> None:
        detail = self.analysis.plan("pl_order_detail")
        assert detail is not None
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            res = resolve_params(detail, {"pa_keyword": "141010"}, timezone="Asia/Shanghai")
        self.assertEqual(res.bound["pa_keyword"], "141010")
        self.assertTrue(res.values["pa_keyword"].startswith("sha256:"))
        self.assertNotIn("141010", res.values["pa_keyword"])

    def test_invalid_params_raise_param_invalid(self) -> None:
        sales = self.analysis.plan("pl_sales")
        detail = self.analysis.plan("pl_order_detail")
        assert sales is not None and detail is not None
        bad_cases: list[tuple[Plan, dict[str, Any]]] = [
            (sales, {"pa_unknown": "x"}),
            (sales, {"pa_month": None}),
            (sales, {"pa_month": {"unit": "day", "offset": 0, "length": 1}}),  # 不允许的单位
            (sales, {"pa_month": {"unit": "month", "offset": -40, "length": 1}}),  # 超出 min_offset
            (sales, {"pa_month": {"unit": "month", "offset": 0, "length": 24}}),  # 超出 max_length
            (sales, {"pa_month": "2026-12"}),  # 类型不对
            (sales, {"pa_region": "华东"}),  # 非列表
            (sales, {"pa_region": [f"r{i}" for i in range(51)]}),  # 超过 max_items
            (detail, {"pa_keyword": "x" * 51}),  # 超过 max_length
            (detail, {"pa_keyword": 123}),  # 非文本
        ]
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            for plan, payload in bad_cases:
                with self.subTest(payload=payload):
                    with self.assertRaises(Problem) as ctx:
                        resolve_params(plan, payload, timezone="Asia/Shanghai")
                    self.assertEqual(ctx.exception.code, "PARAM_INVALID")


# ---------------------------------------------------------------- 2. 业务校验测试
class PlanCheckTests(SimpleTestCase):
    """覆盖第 3 步业务校验全部规则代码。"""

    def test_confirmed_sales_analysis_passes_cleanly(self) -> None:
        catalog = sales_catalog("pg")
        analysis = confirmed_sales_analysis(catalog)
        self.assertEqual(check_analysis(analysis, catalog), [])

    def test_unconfirmed_caliber_reported(self) -> None:
        catalog = sales_catalog("pg")
        issues = check_analysis(sales_analysis(), catalog)
        self.assertTrue(any(i.rule == "CALIBER_UNCONFIRMED" for i in issues))

    def test_missing_and_closed_field_return_identical_rule_and_message(self) -> None:
        catalog = sales_catalog("pg")
        analysis = confirmed_sales_analysis(catalog)

        # 关闭区域的 name 字段
        closed_regions = replace(
            catalog.tables["tb_regions"],
            fields={
                k: (replace(v, is_open=False) if k == "fd_g_name" else v)
                for k, v in catalog.tables["tb_regions"].fields.items()
            },
        )
        cat_closed = replace(catalog, tables={**catalog.tables, "tb_regions": closed_regions})
        issues_closed = [
            i
            for i in check_analysis(analysis, cat_closed, plan_ids=["pl_sales"])
            if i.rule == "FIELD_UNAVAILABLE"
        ]

        # 完全删除 fd_g_name 字段
        missing_regions = replace(
            catalog.tables["tb_regions"],
            fields={
                k: v for k, v in catalog.tables["tb_regions"].fields.items() if k != "fd_g_name"
            },
        )
        cat_missing = replace(catalog, tables={**catalog.tables, "tb_regions": missing_regions})
        issues_missing = [
            i
            for i in check_analysis(analysis, cat_missing, plan_ids=["pl_sales"])
            if i.rule == "FIELD_UNAVAILABLE"
        ]

        self.assertTrue(issues_closed)
        self.assertEqual(
            [(i.rule, i.message) for i in issues_closed],
            [(i.rule, i.message) for i in issues_missing],
        )

    def test_relation_unconfirmed_and_closed_key_column(self) -> None:
        catalog = sales_catalog("pg")
        analysis = confirmed_sales_analysis(catalog)
        pending_rel = replace(catalog.relations["rl_order_store"], decision="pending")
        cat_pending = replace(
            catalog, relations={**catalog.relations, "rl_order_store": pending_rel}
        )
        issues = check_analysis(analysis, cat_pending, plan_ids=["pl_sales"])
        self.assertTrue(any(i.rule == "RELATION_UNCONFIRMED" for i in issues))

        # 键列 store_id 未开放
        closed_orders = replace(
            catalog.tables["tb_orders"],
            fields={
                k: (replace(v, is_open=False) if k == "fd_o_store" else v)
                for k, v in catalog.tables["tb_orders"].fields.items()
            },
        )
        cat_key_closed = replace(catalog, tables={**catalog.tables, "tb_orders": closed_orders})
        issues2 = check_analysis(analysis, cat_key_closed, plan_ids=["pl_sales"])
        self.assertTrue(any(i.rule == "RELATION_UNCONFIRMED" for i in issues2))

    def test_relation_reversed_direction(self) -> None:
        catalog = sales_catalog("pg")
        analysis = confirmed_sales_analysis(catalog)
        reversed_rel = RelationInfo(
            "rl_order_store",
            uid("rl_order_store"),
            "tb_stores",
            "tb_orders",
            "many_to_one",
            "declared",
            "confirmed",
            (("fd_s_id", "fd_o_store"),),
        )
        cat_rev = replace(catalog, relations={**catalog.relations, "rl_order_store": reversed_rel})
        issues = check_analysis(analysis, cat_rev, plan_ids=["pl_sales"])
        self.assertTrue(any(i.rule == "RELATION_DIRECTION" for i in issues))

    def test_key_unverified_and_cross_source_and_detail_denied(self) -> None:
        catalog = sales_catalog("pg")
        analysis = confirmed_sales_analysis(catalog)

        # 去掉基表业务标识
        cat_nokey = replace(
            catalog,
            keys=tuple(
                k for k in catalog.keys if not (k.table == "tb_orders" and k.kind == "identity")
            ),
        )
        self.assertTrue(
            any(
                i.rule == "KEY_UNVERIFIED"
                for i in check_analysis(analysis, cat_nokey, ["pl_sales"])
            )
        )

        # 跨来源
        cat_other_src = replace(catalog, source_ref="src_other")
        self.assertTrue(
            any(
                i.rule == "CROSS_SOURCE"
                for i in check_analysis(analysis, cat_other_src, ["pl_sales"])
            )
        )

        # 基表关闭明细权限
        no_detail_orders = replace(catalog.tables["tb_orders"], allow_detail=False)
        cat_no_detail = replace(catalog, tables={**catalog.tables, "tb_orders": no_detail_orders})
        self.assertTrue(
            any(
                i.rule == "ACCESS_REVOKED"
                for i in check_analysis(analysis, cat_no_detail, ["pl_order_detail"])
            )
        )

    def test_agg_unsupported_and_unit_mismatch(self) -> None:
        catalog = sales_catalog("pg")
        analysis = confirmed_sales_analysis(catalog)

        # 对文本求和
        raw = analysis.to_json()
        raw["plans"][0]["rollups"][0]["measures"][0]["field"] = "fd_p_status"
        bad_agg = Analysis.model_validate(raw)
        issues = check_analysis(bad_agg, catalog, ["pl_sales"])
        self.assertTrue(any(i.rule == "AGG_UNSUPPORTED" for i in issues))

        # 两个输入单位不同（一个 CNY，一个 USD）
        usd_refund = replace(
            catalog.tables["tb_refunds"],
            fields={
                k: (replace(v, unit_code="USD") if k == "fd_r_amount" else v)
                for k, v in catalog.tables["tb_refunds"].fields.items()
            },
        )
        cat_usd = replace(catalog, tables={**catalog.tables, "tb_refunds": usd_refund})
        issues_unit = check_analysis(analysis, cat_usd, ["pl_sales"])
        self.assertTrue(any(i.rule == "UNIT_MISMATCH" for i in issues_unit))

        # 单位代码相同但 stored_exponent 不同也必须报 UNIT_MISMATCH
        raw_exp = analysis.to_json()
        raw_exp["plans"][0]["outputs"][1]["unit"]["stored_exponent"] = 0
        bad_exp = Analysis.model_validate(raw_exp)
        issues_exp = check_analysis(bad_exp, catalog, ["pl_sales"])
        self.assertTrue(any(i.rule == "UNIT_MISMATCH" for i in issues_exp))

        # 非日期字段做时间归并或时间窗筛选 -> TYPE_MISMATCH
        raw_dim = analysis.to_json()
        raw_dim["plans"][0]["dimensions"][0]["bucket"] = "month"
        bad_dim = Analysis.model_validate(raw_dim)
        self.assertTrue(
            any(i.rule == "TYPE_MISMATCH" for i in check_analysis(bad_dim, catalog, ["pl_sales"]))
        )

        # other 类型字段 -> ENGINE_UNSUPPORTED
        other_regions = replace(
            catalog.tables["tb_regions"],
            fields={
                k: (replace(v, data_type="other") if k == "fd_g_name" else v)
                for k, v in catalog.tables["tb_regions"].fields.items()
            },
        )
        cat_other = replace(catalog, tables={**catalog.tables, "tb_regions": other_regions})
        self.assertTrue(
            any(
                i.rule == "ENGINE_UNSUPPORTED"
                for i in check_analysis(analysis, cat_other, ["pl_sales"])
            )
        )


# ---------------------------------------------------------------- 3. 编译、方言与合并拆分测试
class CompileAndDialectTests(SimpleTestCase):
    """覆盖 PG/MySQL 双语编译、参数化隔离、combined/split 往返及辅助统计编译。"""

    def test_four_sample_plans_compile_for_pg_and_mysql(self) -> None:
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            for engine, kind in (("pg", "postgresql"), ("my", "mysql")):
                catalog = sales_catalog(engine)
                analysis = confirmed_sales_analysis(catalog)
                for plan in analysis.plans:
                    with self.subTest(engine=engine, plan=plan.id):
                        raw_params: dict[str, Any] = {}
                        if plan.id == "pl_sales":
                            raw_params["pa_region"] = ["华东", "华南"]
                        if plan.id == "pl_order_detail":
                            raw_params["pa_keyword"] = "1' OR '1'='1"
                        params = resolve_params(plan, raw_params, timezone=catalog.timezone)
                        compiled = compile_plan(analysis, plan, catalog, params)
                        self.assertTrue(compiled.main)
                        self.assertTrue(compiled.baseline)
                        self.assertIsNotNone(compiled.coverage)

                        for stmt in (*compiled.main, *compiled.baseline, compiled.coverage):
                            assert stmt is not None
                            sql = compile_sql_text(stmt.select, kind)
                            # 绝不把用户输入字符串拼进 SQL
                            self.assertNotIn("华东", sql)
                            self.assertNotIn("1' OR '1'='1", sql)
                            if (
                                kind == "mysql"
                                and plan.id == "pl_sales"
                                and stmt.name == "main_groups"
                            ):
                                self.assertIn("utf8mb4_0900_bin", sql)
                                self.assertIn("CONV(SUBSTRING(MD5(", sql)
                            if (
                                kind == "postgresql"
                                and plan.id == "pl_sales"
                                and stmt.name == "main_groups"
                            ):
                                self.assertIn("md5(", sql)
                                self.assertIn("bit(56)", sql)
                            if plan.id == "pl_trend" and stmt.name == "main_groups":
                                self.assertIn(
                                    "to_char" if kind == "postgresql" else "date_format",
                                    sql.lower(),
                                )

                        # 合并语句也可正常编译
                        combined = compiled.combined()
                        combined_sql = compile_sql_text(combined.select, kind)
                        self.assertIn("UNION ALL", combined_sql)

    def test_unknown_engine_raises_engine_unsupported(self) -> None:
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            catalog = replace(sales_catalog("pg"), kind="oracle")
            analysis = sales_analysis()
            plan = analysis.plan("pl_sales")
            assert plan is not None
            params = resolve_params(plan, {}, timezone=catalog.timezone)
            with self.assertRaises(Problem) as ctx:
                compile_plan(analysis, plan, catalog, params)
            self.assertEqual(ctx.exception.code, "PLAN_INVALID")
            self.assertEqual(ctx.exception.details.get("rule"), "ENGINE_UNSUPPORTED")

    def test_combined_and_split_lossless_roundtrip(self) -> None:
        catalog = sales_catalog("pg")
        analysis = confirmed_sales_analysis(catalog)
        plan = analysis.plan("pl_sales")
        assert plan is not None
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            params = resolve_params(plan, {}, timezone=catalog.timezone)
            compiled = compile_plan(analysis, plan, catalog, params)

        # 模拟 UNION ALL 返回全文本行，校验 split 无损还原 int / Decimal / datetime / None
        synthetic_combined_rows = [
            ("main_groups", "华东", "577", "577", "19925143377196969306", "50203248", "577", "0"),
            ("main_totals", "577", "577", "19925143377196969306", "50203248", "577", "0", None),
            ("base_groups", "华东", "577", "577", "19925143377196969306", "0", "0", None),
            ("base_totals", "577", "577", "19925143377196969306", "0", "0", None, None),
            ("base_ru_ru_paid", "华东", "51203248", "577", "0", None, None, None),
            ("base_ru_ru_paid_orphan", "0", None, None, None, None, None, None),
            ("base_ru_ru_refund", "华东", "1000000", "50", "0", None, None, None),
            ("base_ru_ru_refund_orphan", "0", None, None, None, None, None, None),
            ("coverage", "2026-12-20 21:46:00", None, None, None, None, None, None),
        ]
        split_res = compiled.split(synthetic_combined_rows)
        self.assertEqual(split_res["main_groups"][0][3], 19925143377196969306)
        self.assertIsInstance(split_res["main_groups"][0][3], int)
        self.assertEqual(split_res["main_groups"][0][4], Decimal("50203248"))
        self.assertEqual(split_res["coverage"][0][0], datetime(2026, 12, 20, 21, 46, 0))
        verdict = compiled.judge(split_res)
        self.assertEqual(verdict.status, "passed")
        assembled = compiled.assemble(split_res)
        self.assertEqual(assembled.rows, [["华东", "502032.48", 577]])
        self.assertEqual(assembled.totals, [None, "502032.48", 577])

    def test_share_row_limit_and_scope_unsupported(self) -> None:
        catalog = sales_catalog("pg")
        analysis = confirmed_sales_analysis(catalog)
        plan = analysis.plan("pl_sales")
        assert plan is not None
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            params = resolve_params(
                plan, {"pa_region": ["华东", "华南"]}, timezone=catalog.timezone
            )
            # 合法分享范围：编译后条件里会同时包含访客筛选和强制范围（交集）
            tree = build_tree(
                analysis, plan, catalog, params, row_limits=[RowLimit("fd_g_name", ("华东",))]
            )
            region_conds = [
                c for c in tree.filters if hasattr(c, "column") and c.column.field.id == "fd_g_name"
            ]
            self.assertEqual(len(region_conds), 2)

            # 不在计划基表/lookup 中的字段：抛 SCOPE_UNSUPPORTED
            with self.assertRaises(Problem) as ctx:
                compile_plan(
                    analysis,
                    plan,
                    catalog,
                    params,
                    row_limits=[RowLimit("fd_u_tier", ("VIP",))],
                )
            self.assertEqual(ctx.exception.code, "PLAN_INVALID")
            self.assertEqual(ctx.exception.details.get("rule"), "SCOPE_UNSUPPORTED")

    def test_helper_compilers_members_key_stats_match_stats(self) -> None:
        for engine, kind in (("pg", "postgresql"), ("my", "mysql")):
            catalog = sales_catalog(engine)
            analysis = confirmed_sales_analysis(catalog)
            plan = analysis.plan("pl_sales")
            assert plan is not None
            mem = compile_members(
                analysis,
                plan,
                catalog,
                "pa_region",
                "华",
                row_limits=[RowLimit("fd_g_name", ("华东", "华南"))],
            )
            mem_sql = compile_sql_text(mem.select, kind)
            self.assertIn("DISTINCT", mem_sql.upper())
            self.assertNotIn("华东", mem_sql)

            ks = compile_key_stats(catalog, "tb_orders", [["fd_o_id"], ["fd_o_store", "fd_o_at"]])
            self.assertEqual(len(ks), 2)
            for stmt in ks:
                self.assertIn("COUNT", compile_sql_text(stmt.select, kind).upper())

            ms = compile_match_stats(catalog, [("fd_p_order", "fd_o_id")], samples=3)
            self.assertEqual(
                [s.name for s in ms], ["match_summary", "target_unique", "match_samples"]
            )
            self.assertEqual(ms[2].max_rows, 3)
            for stmt in ms:
                self.assertTrue(compile_sql_text(stmt.select, kind))


# ---------------------------------------------------------------- 4. 核心防错与核对逻辑测试
class JudgeAndAssembleTests(SimpleTestCase):
    """覆盖下单 100/实付 60/退款 10、错连、漏单、重复、换单、主键重复、除零、缺键、提示与截断。"""

    def _compiled_sales(self, *, catalog: Catalog | None = None, limit: int | None = None) -> Any:
        cat = catalog or sales_catalog("pg")
        analysis = confirmed_sales_analysis(cat)
        if limit is not None:
            raw = analysis.to_json()
            raw["plans"][0]["limit"] = limit
            analysis = Analysis.model_validate(raw)
        plan = analysis.plan("pl_sales")
        assert plan is not None
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            params = resolve_params(plan, {}, timezone=cat.timezone)
        return compile_plan(analysis, plan, cat, params)

    def test_acceptance_50_yuan_and_two_regions_70_100(self) -> None:
        compiled = self._compiled_sales()
        # 下单 100 / 实付 60 / 退款 10 -> 50.00
        res_50 = {
            "main_groups": [("甲", 1, 1, 1001, Decimal("5000"), 1, 0)],
            "main_totals": [(1, 1, 1001, Decimal("5000"), 1, 0)],
            "base_groups": [("甲", 1, 1, 1001, 0, 0)],
            "base_totals": [(1, 1, 1001, 0, 0)],
            "base_ru_ru_paid": [("甲", Decimal("6000"), 1, 0)],
            "base_ru_ru_paid_orphan": [(0, None)],
            "base_ru_ru_refund": [("甲", Decimal("1000"), 1, 0)],
            "base_ru_ru_refund_orphan": [(0, None)],
        }
        self.assertEqual(compiled.judge(res_50).status, "passed")
        asm_50 = compiled.assemble(res_50)
        self.assertEqual(asm_50.rows, [["甲", "50.00", 1]])
        self.assertEqual(asm_50.totals, [None, "50.00", 1])

        # 甲 70 / 乙 100 / 合计 170
        res_170 = {
            "main_groups": [
                ("甲", 1, 1, 1001, Decimal("7000"), 1, 0),
                ("乙", 1, 1, 2002, Decimal("10000"), 1, 0),
            ],
            "main_totals": [(2, 2, 3003, Decimal("17000"), 2, 0)],
            "base_groups": [("甲", 1, 1, 1001, 0, 0), ("乙", 1, 1, 2002, 0, 0)],
            "base_totals": [(2, 2, 3003, 0, 0)],
            "base_ru_ru_paid": [("甲", Decimal("10000"), 1, 0), ("乙", Decimal("10000"), 1, 0)],
            "base_ru_ru_paid_orphan": [(0, None)],
            "base_ru_ru_refund": [("甲", Decimal("3000"), 1, 0)],
            "base_ru_ru_refund_orphan": [(0, None)],
        }
        self.assertEqual(compiled.judge(res_170).status, "passed")
        asm_170 = compiled.assemble(res_170)
        # 按 ou_net desc 排序：乙 100.00 在前，甲 70.00 在后
        self.assertEqual(asm_170.rows, [["乙", "100.00", 1], ["甲", "70.00", 1]])
        self.assertEqual(asm_170.totals, [None, "170.00", 2])

    def test_detect_wrong_join_same_total_170(self) -> None:
        """退款错连到乙区：主查询甲 100 乙 70，基准甲 70 乙 100，合计均 170，仍须拦截。"""
        compiled = self._compiled_sales()
        res = {
            "main_groups": [
                ("甲", 1, 1, 1001, Decimal("10000"), 1, 0),
                ("乙", 1, 1, 2002, Decimal("7000"), 1, 0),
            ],
            "main_totals": [(2, 2, 3003, Decimal("17000"), 2, 0)],
            "base_groups": [("甲", 1, 1, 1001, 0, 0), ("乙", 1, 1, 2002, 0, 0)],
            "base_totals": [(2, 2, 3003, 0, 0)],
            "base_ru_ru_paid": [("甲", Decimal("10000"), 1, 0), ("乙", Decimal("10000"), 1, 0)],
            "base_ru_ru_paid_orphan": [(0, None)],
            "base_ru_ru_refund": [("甲", Decimal("3000"), 1, 0)],
            "base_ru_ru_refund_orphan": [(0, None)],
        }
        verdict = compiled.judge(res)
        self.assertEqual(verdict.status, "mismatch")
        by_code = {c["code"]: c["result"] for c in verdict.checks}
        self.assertEqual(by_code["totals"], "passed")
        self.assertEqual(by_code["group_values"], "failed")
        diff_by_group = {tuple(d["group"]): d["values"][0] for d in verdict.diff}
        self.assertEqual(diff_by_group[("甲",)]["baseline"], "70.00")
        self.assertEqual(diff_by_group[("甲",)]["actual"], "100.00")
        self.assertEqual(diff_by_group[("甲",)]["delta"], "30.00")
        self.assertEqual(diff_by_group[("乙",)]["baseline"], "100.00")
        self.assertEqual(diff_by_group[("乙",)]["actual"], "70.00")
        self.assertEqual(diff_by_group[("乙",)]["delta"], "-30.00")

    def test_detect_missing_row_duplicate_row_swap_same_amount_and_dup_pk(self) -> None:
        compiled = self._compiled_sales()
        base_ok = {
            "base_groups": [("甲", 2, 2, 3003, 0, 0)],
            "base_totals": [(2, 2, 3003, 0, 0)],
            "base_ru_ru_paid": [("甲", Decimal("20000"), 2, 0)],
            "base_ru_ru_paid_orphan": [(0, None)],
            "base_ru_ru_refund": [],
            "base_ru_ru_refund_orphan": [(0, None)],
        }

        # 1. 漏单：主查询只有 1 行
        res_missing = {
            **base_ok,
            "main_groups": [("甲", 1, 1, 1001, Decimal("10000"), 1, 0)],
            "main_totals": [(1, 1, 1001, Decimal("10000"), 1, 0)],
        }
        v_missing = compiled.judge(res_missing)
        self.assertEqual(v_missing.status, "mismatch")
        self.assertEqual({c["code"]: c["result"] for c in v_missing.checks}["kept_rows"], "failed")

        # 2. 重复：主查询多 1 行
        res_dup = {
            **base_ok,
            "main_groups": [("甲", 3, 2, 4004, Decimal("30000"), 3, 0)],
            "main_totals": [(3, 2, 4004, Decimal("30000"), 3, 0)],
        }
        v_dup = compiled.judge(res_dup)
        self.assertEqual(v_dup.status, "mismatch")
        self.assertEqual({c["code"]: c["result"] for c in v_dup.checks}["kept_rows"], "failed")

        # 3. 漏一单又重复一单：行数=2、金额=200.00 不变，但不同业务键数=1（应为 2）
        res_drop_dup = {
            **base_ok,
            "main_groups": [("甲", 2, 1, 2002, Decimal("20000"), 2, 0)],
            "main_totals": [(2, 1, 2002, Decimal("20000"), 2, 0)],
        }
        v_drop_dup = compiled.judge(res_drop_dup)
        self.assertEqual(v_drop_dup.status, "mismatch")
        by_code = {c["code"]: c["result"] for c in v_drop_dup.checks}
        self.assertEqual(by_code["kept_rows"], "passed")
        self.assertEqual(by_code["totals"], "passed")
        self.assertEqual(by_code["distinct_count"], "failed")

        # 4. 换成同额另一单：行数=2、键数=2、金额=200.00 全相同，仅键校验和不同
        res_swap = {
            **base_ok,
            "main_groups": [("甲", 2, 2, 9999, Decimal("20000"), 2, 0)],
            "main_totals": [(2, 2, 9999, Decimal("20000"), 2, 0)],
        }
        v_swap = compiled.judge(res_swap)
        self.assertEqual(v_swap.status, "mismatch")
        by_code = {c["code"]: c["result"] for c in v_swap.checks}
        self.assertEqual(by_code["kept_rows"], "passed")
        self.assertEqual(by_code["distinct_count"], "passed")
        self.assertEqual(by_code["totals"], "passed")
        self.assertEqual(by_code["key_checksum"], "failed")

        # 5. 基表主键重复（dup_flag = 1）
        res_pk_dup = {
            "main_groups": [("甲", 2, 1, 2002, Decimal("20000"), 2, 0)],
            "main_totals": [(2, 1, 2002, Decimal("20000"), 2, 0)],
            "base_groups": [("甲", 2, 1, 2002, 1, 0)],
            "base_totals": [(2, 1, 2002, 1, 0)],
            "base_ru_ru_paid": [("甲", Decimal("20000"), 1, 1)],
            "base_ru_ru_paid_orphan": [(0, None)],
            "base_ru_ru_refund": [],
            "base_ru_ru_refund_orphan": [(0, None)],
        }
        v_pk = compiled.judge(res_pk_dup)
        self.assertEqual(v_pk.status, "mismatch")
        self.assertEqual({c["code"]: c["result"] for c in v_pk.checks}["key_unique"], "failed")

    def test_ratio_with_each_row_and_divide_by_zero_returns_null(self) -> None:
        catalog = sales_catalog("pg")
        analysis = make_ratio_analysis()
        plan = analysis.plan("pl_refund_rate")
        assert plan is not None
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            params = resolve_params(plan, {}, timezone=catalog.timezone)
        compiled = compile_plan(analysis, plan, catalog, params)

        # 策略 2：甲区 2 单中 1 单有退款（0.5000），乙区 0 分母测试除零得 null
        res = {
            "main_groups": [
                ("甲", 2, 2, 300, Decimal("1"), Decimal("2"), 0),
                ("乙", 0, 0, 0, Decimal("0"), Decimal("0"), 0),
            ],
            "main_totals": [(2, 2, 300, Decimal("1"), Decimal("2"), 0)],
            "base_rows": [
                (1, 100, 0, 0, "甲"),
                (2, 200, 0, 0, "甲"),
            ],
            "base_ru_ru_refund": [(1, Decimal("500"), 0)],
            "base_ru_ru_refund_orphan": [(0, None)],
        }
        # 先测正常两单（不含 0 行空组）
        res_normal = {
            **res,
            "main_groups": [("甲", 2, 2, 300, Decimal("1"), Decimal("2"), 0)],
        }
        self.assertEqual(compiled.judge(res_normal).status, "passed")
        asm = compiled.assemble(res_normal)
        self.assertEqual(asm.rows, [["甲", "0.5000"]])
        self.assertEqual(asm.totals, [None, "0.5000"])

        # 显式验证 assemble 遇到分母为 0 返回 None（不是 0）
        asm_zero = compiled.assemble(res)
        self.assertEqual(asm_zero.rows, [["乙", None], ["甲", "0.5000"]])

        # 若分子或分母不一致，均被 judge 拦截
        res_bad_den = {
            **res_normal,
            "main_groups": [("甲", 2, 2, 300, Decimal("1"), Decimal("3"), 0)],
        }
        v_bad = compiled.judge(res_bad_den)
        self.assertEqual(v_bad.status, "mismatch")
        self.assertTrue(any("分母" in item["label"] for d in v_bad.diff for item in d["values"]))

    def test_missing_business_key_returns_insufficient(self) -> None:
        catalog = sales_catalog("pg")
        cat_nokey = replace(
            catalog,
            keys=tuple(
                k for k in catalog.keys if not (k.table == "tb_orders" and k.kind == "identity")
            ),
        )
        compiled = self._compiled_sales(catalog=cat_nokey)
        self.assertEqual(compiled.baseline, ())
        verdict = compiled.judge({})
        self.assertEqual(verdict.status, "insufficient")
        self.assertTrue(verdict.unverified)
        self.assertTrue(any("业务标识" in msg for msg in verdict.unverified))

    def test_orphan_rows_and_empty_input_notices_do_not_block(self) -> None:
        compiled = self._compiled_sales()
        res = {
            "main_groups": [("甲", 1, 1, 1001, Decimal("5000"), 1, 2)],
            "main_totals": [(1, 1, 1001, Decimal("5000"), 1, 2)],
            "base_groups": [("甲", 1, 1, 1001, 0, 0)],
            "base_totals": [(1, 1, 1001, 0, 0)],
            "base_ru_ru_paid": [("甲", Decimal("6000"), 1, 0)],
            "base_ru_ru_paid_orphan": [(0, None)],
            "base_ru_ru_refund": [("甲", Decimal("1000"), 1, 0)],
            "base_ru_ru_refund_orphan": [(3, Decimal("4500"))],
        }
        verdict = compiled.judge(res)
        self.assertEqual(verdict.status, "passed")
        notice_checks = {c["code"]: c for c in verdict.checks if c["result"] == "notice"}
        self.assertIn("orphan_rows", notice_checks)
        self.assertIn("empty_input", notice_checks)

        assembled = compiled.assemble(res)
        notice_kinds = {n["kind"]: n for n in assembled.notices}
        self.assertEqual(notice_kinds["orphan_rows"]["rows"], 3)
        self.assertEqual(notice_kinds["orphan_rows"]["amount"], "45.00")
        self.assertEqual(notice_kinds["empty_input"]["rows"], 2)

    def test_limit_truncation_big_int_string_and_diff_cap_20(self) -> None:
        compiled = self._compiled_sales(limit=2)
        # 25 组：验证 assemble 截断为前 2 组且 truncated=True，同时 totals 保留全量
        # 以及超大整数（> 2^53）转字符串
        big_orders = MAX_SAFE_INT + 10
        main_groups = [(f"区{i:02d}", 1, 1, i + 1, Decimal((i + 1) * 100), 1, 0) for i in range(25)]
        base_groups = [(f"区{i:02d}", 1, 1, i + 1, 0, 0) for i in range(25)]
        paid_groups = [(f"区{i:02d}", Decimal((i + 1) * 100), 1, 0) for i in range(25)]
        total_amt = sum((i + 1) * 100 for i in range(25))
        total_ck = sum(i + 1 for i in range(25))
        res_ok = {
            "main_groups": main_groups,
            "main_totals": [(25, 25, total_ck, Decimal(total_amt), big_orders, 0)],
            "base_groups": base_groups,
            "base_totals": [(25, 25, total_ck, 0, 0)],
            "base_ru_ru_paid": paid_groups,
            "base_ru_ru_paid_orphan": [(0, None)],
            "base_ru_ru_refund": [],
            "base_ru_ru_refund_orphan": [(0, None)],
        }
        asm = compiled.assemble(res_ok)
        self.assertTrue(asm.truncated)
        self.assertEqual(len(asm.rows), 2)
        self.assertEqual(asm.rows[0][0], "区24")
        self.assertEqual(asm.totals[2], str(big_orders))  # type: ignore[index]

        # 25 组全不符：diff 必须上限 20 组
        bad_paid = [(f"区{i:02d}", Decimal((i + 2) * 100), 1, 0) for i in range(25)]
        res_bad = {**res_ok, "base_ru_ru_paid": bad_paid}
        verdict = compiled.judge(res_bad)
        self.assertEqual(verdict.status, "mismatch")
        self.assertEqual(len(verdict.diff), 20)

    def test_detail_key_values_mismatch_and_invalid_page_params(self) -> None:
        catalog = sales_catalog("pg")
        analysis = confirmed_sales_analysis(catalog)
        pl_detail = analysis.plan("pl_order_detail")
        assert pl_detail is not None
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            params = resolve_params(pl_detail, {}, timezone=catalog.timezone)
            # 非法 page_size 与游标长度
            with self.assertRaises(Problem) as ctx1:
                compile_plan(analysis, pl_detail, catalog, params, page_size=0)
            self.assertEqual(ctx1.exception.code, "PARAM_INVALID")
            with self.assertRaises(Problem) as ctx2:
                compile_plan(analysis, pl_detail, catalog, params, page_size=201)
            self.assertEqual(ctx2.exception.code, "PARAM_INVALID")
            with self.assertRaises(Problem) as ctx3:
                compile_plan(analysis, pl_detail, catalog, params, position=["only_one"])
            self.assertEqual(ctx3.exception.code, "PARAM_INVALID")

            # 明细单行金额不符 -> key_values failed，diff 换算为主单位
            c_det = compile_plan(analysis, pl_detail, catalog, params, page_size=2)
            t1 = datetime(2026, 12, 10, 10, 0, 0)
            res_det_bad = {
                "main_detail": [
                    (
                        101,
                        555,
                        101,
                        "华东",
                        t1,
                        Decimal("10000"),
                        Decimal("1000"),
                        Decimal("9999"),
                        t1,
                        101,
                    )
                ],
                "base_detail": [(101, 555, 0, 0, 101, "华东", t1)],
                "base_ru_ru_paid": [(101, Decimal("10000"), 0)],
                "base_ru_ru_paid_orphan": [(0, None)],
                "base_ru_ru_refund": [(101, Decimal("1000"), 0)],
                "base_ru_ru_refund_orphan": [(0, None)],
            }
            v = c_det.judge(res_det_bad)
            self.assertEqual(v.status, "mismatch")
            self.assertEqual({c["code"]: c["result"] for c in v.checks}["key_values"], "failed")
            self.assertEqual(v.diff[0]["group"], [101])
            self.assertEqual(v.diff[0]["values"][0]["baseline"], "90.00")
            self.assertEqual(v.diff[0]["values"][0]["actual"], "99.99")

    def test_empty_row_limit_and_strategy2_overflow_insufficient(self) -> None:
        catalog = sales_catalog("pg")
        analysis = confirmed_sales_analysis(catalog)
        pl_sales = analysis.plan("pl_sales")
        assert pl_sales is not None
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            params = resolve_params(pl_sales, {}, timezone=catalog.timezone)
            # 分享范围为空取值时必须生成恒假条件，不能生成空 IN ()
            c_empty_scope = compile_plan(
                analysis, pl_sales, catalog, params, row_limits=[RowLimit("fd_g_name", ())]
            )
            sql = compile_sql_text(c_empty_scope.main[0].select, "postgresql")
            self.assertIn("false", sql.lower())

        # 策略 2 超过 200_000 键 -> insufficient
        ratio_analysis = make_ratio_analysis()
        pl_ratio = ratio_analysis.plan("pl_refund_rate")
        assert pl_ratio is not None
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            p_ratio = resolve_params(pl_ratio, {}, timezone=catalog.timezone)
        c_ratio = compile_plan(ratio_analysis, pl_ratio, catalog, p_ratio)
        overflow_rows = [(i, i, 0, 0, "甲") for i in range(200_001)]
        v_over = c_ratio.judge({"main_groups": [], "main_totals": [], "base_rows": overflow_rows})
        self.assertEqual(v_over.status, "insufficient")
        self.assertTrue(any("200000" in msg for msg in v_over.unverified))

    def test_single_table_with_empty_as_and_nullable_avg(self) -> None:
        """单表计划：含 empty_as、avg 分子分母比对与空值不按 0 计算。"""
        tbl = make_table(
            "tb_ledger",
            "ledger",
            "台账",
            "一条台账",
            [
                ("fd_l_no", "order_no", "订单号", "text", None),
                ("fd_l_region", "region", "区域", "text", None),
                ("fd_l_paid", "paid", "实付", "decimal", 0),
                ("fd_l_refund", "refund", "退款", "decimal", 0),
            ],
            nullable=True,
        )
        cat = make_catalog(
            "postgresql",
            {"tb_ledger": tbl},
            {},
            {"tb_ledger": ("fd_l_no",)},
            source_ref="src_one",
            structure_ref="st_one",
        )
        raw = {
            "schema": "tao.analysis/1.0",
            "timezone": "Asia/Shanghai",
            "calibers": [
                {
                    "id": "cb_avg_net",
                    "term": "客单实收",
                    "statement": "每单实付减退款取平均，空退款按 0",
                    "row": "一条台账",
                    "inputs": [
                        {"id": "in_paid", "meaning": "实付"},
                        {"id": "in_refund", "meaning": "退款"},
                    ],
                    "value": {"op": "sub", "args": [{"input": "in_paid"}, {"input": "in_refund"}]},
                    "aggregate": "avg",
                    "conditions": [],
                }
            ],
            "plans": [
                {
                    "id": "pl_single",
                    "title": "各区客单实收",
                    "mode": "aggregate",
                    "calibers": [
                        {
                            "caliber_id": "cb_avg_net",
                            "as": "rw_net",
                            "inputs": {
                                "in_paid": {"at": "base", "field": "fd_l_paid"},
                                "in_refund": {
                                    "at": "base",
                                    "field": "fd_l_refund",
                                    "empty_as": "0",
                                },
                            },
                            "conditions": {},
                        }
                    ],
                    "source": {"source_id": "src_one", "structure_id": "st_one"},
                    "base": {"table": "tb_ledger", "grain": ["fd_l_no"]},
                    "lookups": [],
                    "rollups": [],
                    "filters": [],
                    "dimensions": [{"id": "dm_region", "at": "base", "field": "fd_l_region"}],
                    "metrics": [{"id": "mt_avg", "caliber_id": "cb_avg_net"}],
                    "params": [],
                    "outputs": [
                        {
                            "id": "ou_region",
                            "from": "dm_region",
                            "role": "dimension",
                            "type": "text",
                            "label": "区域",
                        },
                        {
                            "id": "ou_avg",
                            "from": "mt_avg",
                            "role": "metric",
                            "type": "decimal",
                            "label": "客单实收",
                            "digits": 2,
                        },
                    ],
                    "totals": True,
                    "sort": [{"by": "ou_region", "dir": "asc"}],
                    "limit": 100,
                }
            ],
        }
        analysis = Analysis.model_validate(raw)
        plan = analysis.plan("pl_single")
        assert plan is not None
        params = resolve_params(plan, {}, timezone=cat.timezone)
        compiled = compile_plan(analysis, plan, cat, params)
        # 因为 fd_l_paid 可空且没有 empty_as，应自动走策略 2 按键逐行核对，确保空值行不被当成 0
        self.assertEqual([s.name for s in compiled.baseline], ["base_rows"])
        # 行 1: paid=100, refund=None(empty_as=0)->100；行 2: paid=None, refund=10->None（不计入平均，empty_input=1）
        res = {
            "main_groups": [("甲", 2, 2, 300, Decimal("100"), 1, 1)],
            "main_totals": [(2, 2, 300, Decimal("100"), 1, 1)],
            "base_rows": [
                ("A001", 100, 0, 0, "甲", Decimal("100"), None),
                ("A002", 200, 0, 0, "甲", None, Decimal("10")),
            ],
        }
        verdict = compiled.judge(res)
        self.assertEqual(verdict.status, "passed")
        asm = compiled.assemble(res)
        self.assertEqual(asm.rows, [["甲", "100.00"]])
        self.assertEqual(asm.notices[0]["kind"], "empty_input")
        self.assertEqual(asm.notices[0]["rows"], 1)


# ---------------------------------------------------------------- 5. 真实 PG / MySQL 样本库验证
def _live_engines() -> list[str]:
    return [e for e in enabled_samples() if e in ("pg", "my")]


@unittest.skipUnless(_live_engines(), "未设置 TAO_SAMPLES=pg,my")
class LiveSampleQueryTests(SimpleTestCase):
    """在真实只读 PostgreSQL 16 和 MySQL 8.4 样本库上直接执行编译语句并逐项核对。"""

    def test_four_plans_match_recorded_answers_and_combined_roundtrip(self) -> None:
        fixture_raw = json.loads(FIXTURE_DECEMBER.read_text(encoding="utf-8"))
        expected_facts = {
            name: GroupFact(int(v["orders"]), int(v["checksum"])) for name, v in fixture_raw.items()
        }
        reconcile_rows: dict[str, list[tuple[Any, Any, Any]]] = {}

        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            for engine in _live_engines():
                catalog = sales_catalog(engine)
                analysis = confirmed_sales_analysis(catalog)
                with raw_connection(engine) as con:
                    # 1. pl_sales：2026 年 12 月各区实收（普通执行 + combined 单语句往返）
                    pl_sales = analysis.plan("pl_sales")
                    assert pl_sales is not None
                    p_sales = resolve_params(pl_sales, {}, timezone=catalog.timezone)
                    c_sales = compile_plan(analysis, pl_sales, catalog, p_sales)

                    res_sales = execute_compiled(con, c_sales)
                    self.assertEqual(c_sales.judge(res_sales).status, "passed")
                    asm_sales = c_sales.assemble(res_sales)
                    by_region = {r[0]: (r[1], r[2]) for r in asm_sales.rows}
                    self.assertEqual(
                        by_region,
                        {k: (v[0], v[1]) for k, v in DECEMBER.items()},
                    )
                    self.assertEqual(asm_sales.totals, [None, "2054115.87", 2310])
                    # 记录逐区校验和供 reconcile 跨库对账
                    reconcile_rows[engine] = [(r[0], r[1], r[3]) for r in res_sales["main_groups"]]
                    # 覆盖截止日为 2026-12-20
                    latest_order = res_sales["coverage"][0][0]
                    self.assertEqual(latest_order.date().isoformat(), "2026-12-20")

                    # combined() -> split() 单语句往返结果必须与逐条执行完全一致
                    comb_stmt = c_sales.combined()
                    comb_rows = [tuple(r) for r in con.execute(comb_stmt.select).fetchall()]
                    split_res = c_sales.split(comb_rows)
                    self.assertEqual(c_sales.judge(split_res).status, "passed")
                    self.assertEqual(c_sales.assemble(split_res).rows, asm_sales.rows)
                    self.assertEqual(c_sales.assemble(split_res).totals, asm_sales.totals)

                    # 2. pl_trend：近三月趋势（2026-10、11、12）
                    pl_trend = analysis.plan("pl_trend")
                    assert pl_trend is not None
                    p_trend = resolve_params(pl_trend, {}, timezone=catalog.timezone)
                    c_trend = compile_plan(analysis, pl_trend, catalog, p_trend)
                    res_trend = execute_compiled(con, c_trend)
                    self.assertEqual(c_trend.judge(res_trend).status, "passed")
                    asm_trend = c_trend.assemble(res_trend)
                    self.assertEqual(
                        asm_trend.rows,
                        [
                            ["2026-10", "3102132.63"],
                            ["2026-11", "5350752.43"],
                            ["2026-12", "2054115.87"],
                        ],
                    )
                    self.assertIsNone(asm_trend.totals)

                    # 3. pl_refund_orders：上上月（2026-10）退款订单数与笔数
                    pl_ref = analysis.plan("pl_refund_orders")
                    assert pl_ref is not None
                    p_ref = resolve_params(pl_ref, {}, timezone=catalog.timezone)
                    c_ref = compile_plan(analysis, pl_ref, catalog, p_ref)
                    res_ref = execute_compiled(con, c_ref)
                    self.assertEqual(c_ref.judge(res_ref).status, "passed")
                    asm_ref = c_ref.assemble(res_ref)
                    self.assertEqual(asm_ref.rows, [[321, 396]])
                    self.assertEqual(asm_ref.totals, [321, 396])
                    self.assertEqual(res_ref["coverage"][0][0].date().isoformat(), "2026-12-26")

                    # 4. pl_order_detail：稳定排序键续读 3 页（150 行不重不漏）+ 恶意检索 + 订单 1 不放大
                    pl_detail = analysis.plan("pl_order_detail")
                    assert pl_detail is not None
                    p_detail = resolve_params(pl_detail, {}, timezone=catalog.timezone)
                    seen_ids: list[int] = []
                    pos: list[Any] | None = None
                    for page_no in range(3):
                        c_page = compile_plan(
                            analysis, pl_detail, catalog, p_detail, page_size=50, position=pos
                        )
                        res_page = execute_compiled(con, c_page)
                        self.assertEqual(
                            c_page.judge(res_page).status, "passed", f"{engine} page {page_no}"
                        )
                        asm_page = c_page.assemble(res_page)
                        self.assertEqual(len(asm_page.rows), 50)
                        self.assertTrue(asm_page.truncated)
                        self.assertIsNotNone(asm_page.position)
                        seen_ids.extend(r[0] for r in asm_page.rows)
                        pos = asm_page.position
                    self.assertEqual(len(seen_ids), 150)
                    self.assertEqual(len(set(seen_ids)), 150)

                    # 明细 combined() -> split() 往返顺序与值一致
                    c_page1 = compile_plan(analysis, pl_detail, catalog, p_detail, page_size=10)
                    comb_detail = [
                        tuple(r) for r in con.execute(c_page1.combined().select).fetchall()
                    ]
                    split_detail = c_page1.split(comb_detail)
                    self.assertEqual(c_page1.judge(split_detail).status, "passed")
                    self.assertEqual(len(c_page1.assemble(split_detail).rows), 10)

                    # 恶意检索词返回 0 行
                    p_inj = resolve_params(
                        pl_detail, {"pa_keyword": "1' OR '1'='1"}, timezone=catalog.timezone
                    )
                    c_inj = compile_plan(analysis, pl_detail, catalog, p_inj, page_size=50)
                    res_inj = execute_compiled(con, c_inj)
                    self.assertEqual(c_inj.judge(res_inj).status, "passed")
                    self.assertEqual(c_inj.assemble(res_inj).rows, [])

                    # 订单 1 实付 1068.59（不被多表联接放大成 4274.36）
                    p_o1 = resolve_params(
                        pl_detail,
                        {
                            "pa_keyword": "1",
                            "pa_month": {"unit": "month", "offset": -35, "length": 1},
                        },
                        timezone=catalog.timezone,
                    )
                    c_o1 = compile_plan(analysis, pl_detail, catalog, p_o1, page_size=10)
                    res_o1 = execute_compiled(con, c_o1)
                    self.assertEqual(c_o1.judge(res_o1).status, "passed")
                    asm_o1 = c_o1.assemble(res_o1)
                    self.assertEqual(len(asm_o1.rows), 1)
                    self.assertEqual(asm_o1.rows[0][3], "1068.59")

        # 用 reconcile 逐区对账（订单数 + 20 位完整整数校验和），PG 与 MySQL 逐项相等
        self.assertEqual(
            reconcile(reconcile_rows, sources=_live_engines(), expected=expected_facts), []
        )

    def test_live_tampered_relation_row_limit_ratio_and_helpers(self) -> None:
        ratio_results: dict[str, list[list[Any]]] = {}
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            for engine in _live_engines():
                catalog = sales_catalog(engine)
                analysis = confirmed_sales_analysis(catalog)
                pl_sales = analysis.plan("pl_sales")
                assert pl_sales is not None

                with raw_connection(engine) as con:
                    # 1. 故意篡改关系 rl_refund_payment（改用 fd_r_item），基准用已确认引用键应拦住
                    bad_rel = replace(
                        catalog.relations["rl_refund_payment"],
                        pairs=(("fd_r_item", "fd_p_id"),),
                    )
                    bad_cat = replace(
                        catalog, relations={**catalog.relations, "rl_refund_payment": bad_rel}
                    )
                    p_sales = resolve_params(pl_sales, {}, timezone=catalog.timezone)
                    c_bad = compile_plan(analysis, pl_sales, bad_cat, p_sales)
                    res_bad = execute_compiled(con, c_bad)
                    verdict_bad = c_bad.judge(res_bad)
                    self.assertEqual(verdict_bad.status, "mismatch")
                    self.assertTrue(verdict_bad.diff)

                    # 2. 分享 RowLimit 强制与访客参数取交集
                    p_guest = resolve_params(
                        pl_sales, {"pa_region": ["华东", "华南"]}, timezone=catalog.timezone
                    )
                    c_limited = compile_plan(
                        analysis,
                        pl_sales,
                        catalog,
                        p_guest,
                        row_limits=[RowLimit("fd_g_name", ("华东",))],
                    )
                    res_limited = execute_compiled(con, c_limited)
                    self.assertEqual(c_limited.judge(res_limited).status, "passed")
                    asm_limited = c_limited.assemble(res_limited)
                    self.assertEqual(asm_limited.rows, [["华东", "502032.48", 577]])

                    # 3. 策略 2 比值计划（各区退款率）在真库执行并核对通过
                    ratio_analysis = make_ratio_analysis()
                    pl_ratio = ratio_analysis.plan("pl_refund_rate")
                    assert pl_ratio is not None
                    p_ratio = resolve_params(pl_ratio, {}, timezone=catalog.timezone)
                    c_ratio = compile_plan(ratio_analysis, pl_ratio, catalog, p_ratio)
                    res_ratio = execute_compiled(con, c_ratio)
                    self.assertEqual(c_ratio.judge(res_ratio).status, "passed")
                    ratio_results[engine] = c_ratio.assemble(res_ratio).rows

                    # 4. 成员候选值、业务键统计、关系匹配率统计在真库执行
                    mem_stmt = compile_members(
                        analysis,
                        pl_sales,
                        catalog,
                        "pa_region",
                        "华",
                        row_limits=[RowLimit("fd_g_name", ("华东", "华南", "西南"))],
                    )
                    mem_items = [r[0] for r in con.execute(mem_stmt.select).fetchall()]
                    self.assertEqual(mem_items, ["华东", "华南"])

                    ks_stmts = compile_key_stats(catalog, "tb_orders", [["fd_o_id"]])
                    ks_row = con.execute(ks_stmts[0].select).first()
                    assert ks_row is not None
                    self.assertEqual(
                        (int(ks_row[0]), int(ks_row[1]), int(ks_row[2])), (141010, 141010, 0)
                    )

                    ms_stmts = compile_match_stats(catalog, [("fd_p_order", "fd_o_id")], samples=3)
                    ms_sum = con.execute(ms_stmts[0].select).first()
                    ms_uniq = con.execute(ms_stmts[1].select).first()
                    ms_smp = con.execute(ms_stmts[2].select).fetchall()
                    assert ms_sum is not None and ms_uniq is not None
                    self.assertEqual(int(ms_sum[0]), int(ms_sum[1]))
                    self.assertEqual(int(ms_sum[2]), 0)
                    self.assertEqual(int(ms_uniq[0]), int(ms_uniq[1]))
                    self.assertEqual(len(ms_smp), 3)

        # PG 与 MySQL 算出的各区退款率必须逐项完全一致
        engines = _live_engines()
        for other in engines[1:]:
            self.assertEqual(ratio_results[other], ratio_results[engines[0]])

    def test_live_protocol_semantics_text_div_zero_hash_buckets_and_like_escape(self) -> None:
        """在真实 PG 16 与 MySQL 8.4 上直接验证计算语义：精确文本、除零、中文哈希、五种周期与通配符转义。"""
        hashes_by_engine: dict[str, dict[str, int]] = {}
        buckets_by_engine: dict[str, dict[str, str]] = {}
        utc_buckets_by_engine: dict[str, str] = {}

        for engine in _live_engines():
            kind = "postgresql" if engine == "pg" else "mysql"
            adapter = get_adapter(kind)
            with raw_connection(engine) as con:
                # 1. 精确文本比较：A001、a001、A001（带尾部空格）必须分为 3 组，且等值仅命中 1 行
                u_parts = [
                    sa.select(sa.literal("A001", sa.Unicode(32)).label("x")),
                    sa.select(sa.literal("a001", sa.Unicode(32)).label("x")),
                    sa.select(sa.literal("A001 ", sa.Unicode(32)).label("x")),
                ]
                t_sub = sa.union_all(*u_parts).subquery("txt_t")
                grp_cnt = con.execute(
                    sa.select(sa.func.count(sa.distinct(adapter.text_expr(t_sub.c.x)))).select_from(
                        t_sub
                    )
                ).scalar()
                eq_cnt = con.execute(
                    sa.select(sa.func.count())
                    .select_from(t_sub)
                    .where(adapter.eq_expr(t_sub.c.x, "A001", "text"))
                ).scalar()
                self.assertEqual((int(grp_cnt), int(eq_cnt)), (3, 1), f"{engine} 文本语义不符")

                # 2. 除零返回 NULL，正负数商截断到 12 位与 tree.quotient 一致
                div_row = con.execute(
                    sa.select(
                        adapter.row_div(sa.literal(10), sa.literal(0)),
                        adapter.row_div(sa.literal(10), sa.literal(3)),
                        adapter.row_div(sa.literal(-10), sa.literal(3)),
                    )
                ).first()
                assert div_row is not None
                self.assertIsNone(div_row[0])
                self.assertEqual(Decimal(str(div_row[1])), Decimal("3.333333333333"))
                self.assertEqual(Decimal(str(div_row[2])), Decimal("-3.333333333333"))

                # 3. 中文与大小写/空格文本键的 MD5 前 14 位哈希：5 个键全不同，且 PG 与 MySQL 逐位一致
                samples = ["甲01", "乙01", "A001", "a001", "A001 "]
                h_map: dict[str, int] = {}
                for s in samples:
                    hv = con.execute(
                        sa.select(adapter.key_hash(sa.literal(s, sa.Unicode(32)), "text"))
                    ).scalar()
                    h_map[s] = int(Decimal(str(hv)))
                self.assertEqual(len(set(h_map.values())), len(samples))
                hashes_by_engine[engine] = h_map

                # 4. 五种时间归并（day/week/month/quarter/year）+ UTC 转 Asia/Shanghai 归并
                dt_field = FieldInfo(
                    id="fd_t",
                    uuid=uid("fd_t"),
                    table_id="tb_t",
                    physical_name="t",
                    display_name="时间",
                    comment=None,
                    data_type="datetime",
                    physical_type="datetime",
                    precision=None,
                    scale=None,
                    nullable=False,
                    position=1,
                    is_open=True,
                    ai_visible=True,
                    time_basis="business",
                    unit_code=None,
                    unit_exponent=None,
                )
                moment = sa.cast(sa.literal(datetime(2026, 12, 26, 12, 30, 0)), sa.DateTime())
                b_map: dict[str, str] = {}
                for unit in ("day", "week", "month", "quarter", "year"):
                    b_map[unit] = str(
                        con.execute(
                            sa.select(adapter.time_bucket(moment, unit, dt_field, "Asia/Shanghai"))
                        ).scalar()
                    )
                self.assertEqual(
                    b_map,
                    {
                        "day": "2026-12-26",
                        "week": "2026-W52",
                        "month": "2026-12",
                        "quarter": "2026-Q4",
                        "year": "2026",
                    },
                )
                buckets_by_engine[engine] = b_map

                # UTC 2026-11-30 18:00:00 -> Asia/Shanghai 2026-12-01 02:00:00 -> 归月必须为 2026-12
                utc_field = replace(dt_field, time_basis="utc")
                utc_moment = sa.cast(sa.literal(datetime(2026, 11, 30, 18, 0, 0)), sa.DateTime())
                utc_month = str(
                    con.execute(
                        sa.select(
                            adapter.time_bucket(utc_moment, "month", utc_field, "Asia/Shanghai")
                        )
                    ).scalar()
                )
                self.assertEqual(utc_month, "2026-12")
                utc_buckets_by_engine[engine] = utc_month

                # 5. contains 检索正确转义 % 与 _ 通配符
                like_parts = [
                    sa.select(sa.literal("50%折扣", sa.Unicode(32)).label("x")),
                    sa.select(sa.literal("500折扣", sa.Unicode(32)).label("x")),
                ]
                l_sub = sa.union_all(*like_parts).subquery("like_t")
                matched = con.execute(
                    sa.select(l_sub.c.x)
                    .select_from(l_sub)
                    .where(adapter.text_search(l_sub.c.x, "text", "50%", contains=True))
                ).fetchall()
                self.assertEqual([r[0] for r in matched], ["50%折扣"])

        engines = _live_engines()
        for other in engines[1:]:
            self.assertEqual(hashes_by_engine[other], hashes_by_engine[engines[0]])
            self.assertEqual(buckets_by_engine[other], buckets_by_engine[engines[0]])
            self.assertEqual(utc_buckets_by_engine[other], utc_buckets_by_engine[engines[0]])
