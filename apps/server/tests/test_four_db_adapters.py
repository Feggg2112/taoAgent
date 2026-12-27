"""SQL Server 2022 与 Doris 3.0.8 方言适配器、协议语义及四库应用级对账测试。

纯单测无需外部数据库即可校验 SQL Server / Doris SQL 编译语法特征以及对账缺区、金额/单数/
校验和差异时的非零退出；设置 ``TAO_SAMPLES=pg,my,ms,doris`` 与 ``TAO_BUSINESS_NOW`` 后，
在真实只读四库样本上跑通全部 4 份示例计划、合并拆分、翻页、协议语义与四库逐区应用级对账。
"""

from __future__ import annotations

import hashlib
import io
import os
import unittest
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import Any
from unittest import mock

import sqlalchemy as sa
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from tao.catalog.resolve import Catalog, FieldInfo
from tao.definitions.analysis import Analysis
from tao.query.adapters import (
    DorisAdapter,
    SQLServerAdapter,
    SqlServerAdapter,
    get_adapter,
)
from tao.query.calibers import confirm, explain
from tao.query.compiled import (
    RowLimit,
    compile_key_stats,
    compile_match_stats,
    compile_members,
    compile_plan,
    resolve_params,
)
from tao.query.reconcile import (
    DECEMBER_EXPECTED,
    AppReconcileOutcome,
    AppVerificationError,
    exact_decimal,
    reconcile,
    run_app_reconcile,
)
from tao.query.tree import RuleViolation
from tests.samples import (
    BUSINESS_NOW,
    DECEMBER,
    KINDS,
    enabled_samples,
    make_catalog,
    make_table,
    raw_connection,
    sales_catalog,
    uid,
)
from tests.test_query_compile import (
    compile_sql_text,
    confirmed_sales_analysis,
    execute_compiled,
    make_ratio_analysis,
)


def _sample_dt_field(*, time_basis: str = "business") -> FieldInfo:
    return FieldInfo(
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
        time_basis=time_basis,
        unit_code=None,
        unit_exponent=None,
    )


def _text_grain_catalog(kind: str) -> Catalog:
    """构造以文本订单号作业务键、含主表与退款表的最小目录，用于验证文本键分组与连接编译。"""
    t_orders = make_table(
        "tb_to",
        "t_orders",
        "订单",
        "一张订单",
        [
            ("fd_to_no", "order_no", "订单号", "text", None),
            ("fd_to_region", "region", "区域", "text", None),
            ("fd_to_paid", "paid", "实付", "decimal", 0),
        ],
    )
    t_refunds = make_table(
        "tb_tr",
        "t_refunds",
        "退款",
        "一笔退款",
        [
            ("fd_tr_id", "refund_id", "退款号", "text", None),
            ("fd_tr_no", "order_no", "订单号", "text", None),
            ("fd_tr_amt", "refund", "退款金额", "decimal", 0),
        ],
    )
    return make_catalog(
        kind,
        {"tb_to": t_orders, "tb_tr": t_refunds},
        {"rl_tr_to": ("tb_tr", "fd_tr_no", "tb_to", "fd_to_no")},
        {"tb_to": ("fd_to_no",), "tb_tr": ("fd_tr_id",)},
        source_ref="src_txt",
        structure_ref="st_txt_1",
    )


def _text_grain_analysis(catalog: Catalog) -> Analysis:
    raw = {
        "schema": "tao.analysis/1.0",
        "timezone": "Asia/Shanghai",
        "calibers": [
            {
                "id": "cb_txt_net",
                "term": "实收",
                "statement": "实收 = 实付 - 退款",
                "row": "一张订单",
                "inputs": [
                    {"id": "in_paid", "meaning": "实付"},
                    {"id": "in_refund", "meaning": "退款", "when_missing": "0"},
                ],
                "value": {"op": "sub", "args": [{"input": "in_paid"}, {"input": "in_refund"}]},
                "aggregate": "sum",
                "conditions": [],
            },
            {
                "id": "cb_txt_cd",
                "term": "不同订单数",
                "statement": "按订单号去重计数",
                "row": "一张订单",
                "inputs": [{"id": "in_no", "meaning": "订单号"}],
                "value": {"input": "in_no"},
                "aggregate": "count_distinct",
                "conditions": [],
            },
        ],
        "plans": [
            {
                "id": "pl_txt",
                "title": "文本键各区实收",
                "mode": "aggregate",
                "calibers": [
                    {
                        "caliber_id": "cb_txt_net",
                        "as": "rw_net",
                        "inputs": {
                            "in_paid": {"at": "base", "field": "fd_to_paid"},
                            "in_refund": {"ref": "ms_ref"},
                        },
                        "conditions": {},
                    },
                    {
                        "caliber_id": "cb_txt_cd",
                        "as": "rw_cd",
                        "inputs": {"in_no": {"at": "base", "field": "fd_to_no"}},
                        "conditions": {},
                    },
                ],
                "source": {"source_id": catalog.source_ref, "structure_id": catalog.structure_ref},
                "base": {"table": "tb_to", "grain": ["fd_to_no"]},
                "lookups": [],
                "rollups": [
                    {
                        "id": "ru_ref",
                        "table": "tb_tr",
                        "path": ["rl_tr_to"],
                        "filters": [],
                        "measures": [{"id": "ms_ref", "agg": "sum", "field": "fd_tr_amt"}],
                    }
                ],
                "filters": [],
                "dimensions": [{"id": "dm_reg", "at": "base", "field": "fd_to_region"}],
                "metrics": [
                    {"id": "mt_net", "caliber_id": "cb_txt_net"},
                    {"id": "mt_cd", "caliber_id": "cb_txt_cd"},
                ],
                "params": [],
                "outputs": [
                    {
                        "id": "ou_reg",
                        "from": "dm_reg",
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
                        "digits": 2,
                    },
                    {
                        "id": "ou_cd",
                        "from": "mt_cd",
                        "role": "metric",
                        "type": "integer",
                        "label": "不同订单数",
                    },
                ],
                "totals": True,
                "sort": [{"by": "ou_reg", "dir": "asc"}],
                "limit": 100,
            }
        ],
    }
    analysis = Analysis.model_validate(raw)
    for idx, exp in enumerate(explain(analysis, catalog), 1):
        analysis = confirm(analysis, exp, f"cc_txt_{idx}")
    return analysis


# ---------------------------------------------------------------- 1. 纯单测：编译语法与对账失败
class FourDbDialectUnitTests(SimpleTestCase):
    """纯单测：验证 SQL Server / Doris 适配器注册、SQL 语法特征以及对账必败条件。"""

    def test_adapter_registry_enables_all_supported_engines(self) -> None:
        self.assertIsInstance(get_adapter("sqlserver"), SQLServerAdapter)
        self.assertIs(SqlServerAdapter, SQLServerAdapter)
        self.assertIsInstance(get_adapter("doris"), DorisAdapter)
        for kind in ("postgresql", "mysql", "sqlserver", "doris"):
            self.assertEqual(get_adapter(kind).kind, kind)
        for file_kind in ("excel", "csv"):
            self.assertEqual(get_adapter(file_kind).kind, "duckdb")
        # 未注册的外部引擎仍须明确报 ENGINE_UNSUPPORTED
        with self.assertRaises(RuleViolation) as ctx:
            get_adapter("oracle")
        self.assertEqual(ctx.exception.rule, "ENGINE_UNSUPPORTED")

    def test_sqlserver_compiled_sql_features(self) -> None:
        adapter = get_adapter("sqlserver")
        catalog = sales_catalog("ms")
        analysis = confirmed_sales_analysis(catalog)

        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            # 1. 四份示例计划均可编译，绝不内联用户输入
            for plan in analysis.plans:
                raw_params: dict[str, Any] = {}
                if plan.id == "pl_sales":
                    raw_params["pa_region"] = ["华东", "华南"]
                if plan.id == "pl_order_detail":
                    raw_params["pa_keyword"] = "1' OR '1'='1"
                params = resolve_params(plan, raw_params, timezone=catalog.timezone)
                compiled = compile_plan(analysis, plan, catalog, params)
                for stmt in (*compiled.main, *compiled.baseline, compiled.coverage):
                    assert stmt is not None
                    sql = compile_sql_text(stmt.select, "sqlserver")
                    self.assertNotIn("华东", sql)
                    self.assertNotIn("1' OR '1'='1", sql)
                    self.assertNotIn("NTEXT", sql.upper())

                comb_sql = compile_sql_text(compiled.combined().select, "sqlserver")
                self.assertIn("UNION ALL", comb_sql)
                self.assertIn("CONVERT(NVARCHAR(max)", comb_sql)
                self.assertIn(", 126)", comb_sql)

            # pl_sales：UTF-8 VARBINARY MD5 校验和、Latin1_General_100_BIN2 + DATALENGTH 分组
            pl_sales = analysis.plan("pl_sales")
            assert pl_sales is not None
            c_sales = compile_plan(
                analysis,
                pl_sales,
                catalog,
                resolve_params(pl_sales, {"pa_region": ["华东"]}, timezone=catalog.timezone),
            )
            mg_sql = compile_sql_text(c_sales.main[0].select, "sqlserver")
            self.assertIn("HASHBYTES('MD5'", mg_sql)
            self.assertIn("Latin1_General_100_BIN2_UTF8", mg_sql)
            self.assertIn("VARBINARY(max)", mg_sql)
            self.assertIn("Latin1_General_100_BIN2", mg_sql)
            self.assertIn("datalength(", mg_sql.lower())

            # pl_order_detail：空值排后 + TOP；members 含 LIKE ESCAPE '\'
            pl_det = analysis.plan("pl_order_detail")
            assert pl_det is not None
            c_det = compile_plan(
                analysis,
                pl_det,
                catalog,
                resolve_params(pl_det, {"pa_keyword": "50%"}, timezone=catalog.timezone),
                page_size=50,
            )
            det_sql = compile_sql_text(c_det.main[0].select, "sqlserver")
            self.assertIn("CASE WHEN", det_sql)
            self.assertIn("IS NULL) THEN", det_sql)
            self.assertIn("TOP", det_sql)

            mem_sql = compile_sql_text(
                compile_members(analysis, pl_sales, catalog, "pa_region", "50%").select,
                "sqlserver",
            )
            self.assertIn("ESCAPE '\\'", mem_sql)

        # 2. row_div：除零得 NULL + ROUND(..., 12, 1) 截断
        div_sql = compile_sql_text(
            sa.select(adapter.row_div(sa.column("a"), sa.column("b"))), "sqlserver"
        )
        self.assertIn("= 0 THEN NULL", div_sql)
        self.assertIn("ROUND(", div_sql)
        self.assertIn(", 12, 1)", div_sql)

        # 3. 5 周期归并与 AT TIME ZONE
        utc_field = _sample_dt_field(time_basis="utc")
        week_sql = compile_sql_text(
            sa.select(adapter.time_bucket(sa.column("ts"), "week", utc_field, "Asia/Shanghai")),
            "sqlserver",
        )
        self.assertIn("AT TIME ZONE", week_sql)
        self.assertIn("DATEPART(ISO_WEEK", week_sql)

        # 4. 文本键表：预汇总 GROUP BY 带 DATALENGTH，COUNT(DISTINCT text) 走 VARBINARY(max)
        txt_cat = _text_grain_catalog("sqlserver")
        txt_ana = _text_grain_analysis(txt_cat)
        txt_plan = txt_ana.plan("pl_txt")
        assert txt_plan is not None
        c_txt = compile_plan(
            txt_ana, txt_plan, txt_cat, resolve_params(txt_plan, {}, timezone=txt_cat.timezone)
        )
        txt_sql = compile_sql_text(c_txt.main[0].select, "sqlserver")
        self.assertIn("datalength(", txt_sql.lower())
        self.assertIn("VARBINARY(max)", txt_sql)

        # 5. build_match_stats 规避 SQL Server 聚合内嵌套子查询限制；char_length 不用 CHAR_LENGTH
        ms_stmts = compile_match_stats(catalog, [("fd_p_order", "fd_o_id")], samples=2)
        ms0_sql = compile_sql_text(ms_stmts[0].select, "sqlserver")
        self.assertIn("AS ms_flags", ms0_sql)
        cl_sql = compile_sql_text(sa.select(adapter.char_length(sa.column("x"))), "sqlserver")
        self.assertNotIn("char_length", cl_sql.lower())
        self.assertIn("datalength(", cl_sql.lower())

    def test_doris_compiled_sql_features(self) -> None:
        adapter = get_adapter("doris")
        catalog = sales_catalog("doris")
        analysis = confirmed_sales_analysis(catalog)

        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            for plan in analysis.plans:
                raw_params: dict[str, Any] = {}
                if plan.id == "pl_sales":
                    raw_params["pa_region"] = ["华东", "华南"]
                if plan.id == "pl_order_detail":
                    raw_params["pa_keyword"] = "1' OR '1'='1"
                params = resolve_params(plan, raw_params, timezone=catalog.timezone)
                compiled = compile_plan(analysis, plan, catalog, params)
                for stmt in (*compiled.main, *compiled.baseline, compiled.coverage):
                    assert stmt is not None
                    sql = compile_sql_text(stmt.select, "doris")
                    self.assertNotIn("华东", sql)
                    self.assertNotIn("1' OR '1'='1", sql)
                    self.assertNotIn("utf8mb4_0900_bin", sql)

                comb_sql = compile_sql_text(compiled.combined().select, "doris")
                self.assertIn("UNION ALL", comb_sql)
                self.assertIn("AS STRING)", comb_sql)

            pl_sales = analysis.plan("pl_sales")
            assert pl_sales is not None
            c_sales = compile_plan(
                analysis,
                pl_sales,
                catalog,
                resolve_params(pl_sales, {}, timezone=catalog.timezone),
            )
            mg_sql = compile_sql_text(c_sales.main[0].select, "doris")
            self.assertIn("CAST(CONV(SUBSTRING(MD5(CAST(", mg_sql)
            self.assertIn("AS STRING)),1,14),16,10) AS DECIMAL(38,0))", mg_sql)

        # row_div 含 TRUNCATE + NULLIF(..., 0) + 12 位截断
        div_sql = compile_sql_text(
            sa.select(adapter.row_div(sa.column("a"), sa.column("b"))), "doris"
        )
        self.assertIn("TRUNCATE(", div_sql)
        self.assertIn("NULLIF(", div_sql)
        self.assertIn(", 12)", div_sql)

        # 5 周期归并与 CONVERT_TZ
        utc_field = _sample_dt_field(time_basis="utc")
        week_sql = compile_sql_text(
            sa.select(adapter.time_bucket(sa.column("ts"), "week", utc_field, "Asia/Shanghai")),
            "doris",
        )
        self.assertIn("convert_tz(", week_sql.lower())
        self.assertIn("date_format(", week_sql.lower())


class AppReconcileCommandUnitTests(SimpleTestCase):
    """纯单测：验证应用级四库对账在缺区、差 1 分、差 1 单、校验和差 1 与核对失败时必非零退出。"""

    def _ok_rows(self) -> tuple[tuple[str, int, int, Decimal], ...]:
        return tuple(
            (region, fact.orders, fact.checksum, fact.net)
            for region, fact in DECEMBER_EXPECTED.items()
            if fact.net is not None
        )

    def _make_outcome(
        self, engine: str, rows: Sequence[tuple[str, int, int, Decimal]]
    ) -> AppReconcileOutcome:
        return AppReconcileOutcome(
            engine=engine,
            kind=KINDS[engine],
            consistency="statement" if engine == "doris" else "live",
            read_mode="snapshot" if engine == "doris" else "live",
            verification="passed",
            rows=tuple(rows),
            totals=[None, "2054115.87", 2310],
            latest_order="2026-12-20T21:46:26",
        )

    def test_reconcile_detects_missing_region_one_cent_one_order_and_checksum(self) -> None:
        ok = list(self._ok_rows())
        dbs = ("pg", "my", "ms", "doris")

        # 顺序打乱仍通过
        self.assertEqual(
            reconcile(
                {"pg": ok, "my": list(reversed(ok)), "ms": ok, "doris": ok},
                sources=dbs,
                expected=DECEMBER_EXPECTED,
            ),
            [],
        )

        # 浮点数净额被拒绝
        with self.assertRaises(TypeError):
            exact_decimal(502032.48)

        first = ok[0]
        cases = {
            "缺一区": (ok[1:], {"分组缺失"}),
            "改 1 分": (
                [(first[0], first[1], first[2], first[3] + Decimal("0.01")), *ok[1:]],
                {"实收净额"},
            ),
            "改 1 单": ([(first[0], first[1] + 1, first[2], first[3]), *ok[1:]], {"订单数"}),
            "校验和差 1": (
                [(first[0], first[1], first[2] + 1, first[3]), *ok[1:]],
                {"订单号校验和"},
            ),
            "对调两区": (
                [(ok[0][0], *ok[1][1:]), (ok[1][0], *ok[0][1:]), *ok[2:]],
                {"订单数", "实收净额", "订单号校验和"},
            ),
        }
        for label, (tampered, expected_items) in cases.items():
            with self.subTest(label):
                found = reconcile(
                    {"pg": ok, "my": ok, "ms": tampered, "doris": ok},
                    sources=dbs,
                    expected=DECEMBER_EXPECTED,
                )
                self.assertEqual({m.item for m in found}, expected_items)
                self.assertTrue(all("ms" in m.source for m in found))

    def test_reconcile_sources_cli_app_mode_pass_and_fail_exit_code_1(self) -> None:
        ok = self._ok_rows()

        # 1. 四库全部一致 -> 退出码 0，输出四库 × 四区
        out, err = io.StringIO(), io.StringIO()
        with mock.patch(
            "tao.query.reconcile.reconcile_app_engine",
            side_effect=lambda eng, **kw: self._make_outcome(eng, ok),
        ):
            call_command("reconcile_sources", "--app", stdout=out, stderr=err)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("一致：4 库 × 4 区", out.getvalue())
        for label in ("PostgreSQL", "MySQL", "SQL Server", "Doris"):
            self.assertIn(label, out.getvalue())

        # 2. 缺一区 -> SystemExit(1) 且 stderr 逐行报出
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch(
                "tao.query.reconcile.reconcile_app_engine",
                side_effect=lambda eng, **kw: self._make_outcome(
                    eng, ok[1:] if eng == "ms" else ok
                ),
            ),
            self.assertRaises(SystemExit) as ctx,
        ):
            call_command("reconcile_sources", "--app", stdout=out, stderr=err)
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("分组缺失", err.getvalue())
        self.assertIn("ms", err.getvalue())

        # 3. 净额差 1 分 -> SystemExit(1)
        out, err = io.StringIO(), io.StringIO()
        bad_cent = ((ok[0][0], ok[0][1], ok[0][2], ok[0][3] + Decimal("0.01")), *ok[1:])
        with (
            mock.patch(
                "tao.query.reconcile.reconcile_app_engine",
                side_effect=lambda eng, **kw: self._make_outcome(
                    eng, bad_cent if eng == "doris" else ok
                ),
            ),
            self.assertRaises(SystemExit) as ctx,
        ):
            call_command("reconcile_sources", "--app", stdout=out, stderr=err)
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("实收净额", err.getvalue())
        self.assertIn("doris", err.getvalue())

        # 4. 独立核对未通过 -> SystemExit(1)
        def fail_verify(eng: str, **kw: Any) -> AppReconcileOutcome:
            if eng == "doris":
                raise AppVerificationError("mismatch", "核对未通过")
            return self._make_outcome(eng, ok)

        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch("tao.query.reconcile.reconcile_app_engine", side_effect=fail_verify),
            self.assertRaises(SystemExit) as ctx,
        ):
            call_command("reconcile_sources", "--app", stdout=out, stderr=err)
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("独立核对", err.getvalue())

        # 5. 冲突参数报错
        with self.assertRaises(CommandError):
            call_command("reconcile_sources", "--app", "--probe")
        with self.assertRaises(CommandError):
            call_command("reconcile_sources", "--app", "--mode", "probe")


# ---------------------------------------------------------------- 2. 四库真实样本库实测
def _ms_doris_engines() -> list[str]:
    return [e for e in enabled_samples() if e in ("ms", "doris")]


@unittest.skipUnless(_ms_doris_engines(), "未设置 TAO_SAMPLES 包含 ms 或 doris")
class LiveSqlServerAndDorisPlanTests(SimpleTestCase):
    """在真实只读 SQL Server 2022 与 Doris 3.0.8 样本库上跑通全部 4 份示例计划及核对。"""

    def test_four_plans_combined_split_pagination_and_helpers(self) -> None:
        detail_ids_by_engine: dict[str, list[int]] = {}
        ratio_by_engine: dict[str, list[list[Any]]] = {}

        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            for engine in _ms_doris_engines():
                catalog = sales_catalog(engine)
                analysis = confirmed_sales_analysis(catalog)
                with raw_connection(engine) as con:
                    # 1. pl_sales：逐条执行 + combined/split 单语句往返 + 中文筛选 + 分享交集
                    pl_sales = analysis.plan("pl_sales")
                    assert pl_sales is not None
                    p_sales = resolve_params(pl_sales, {}, timezone=catalog.timezone)
                    c_sales = compile_plan(analysis, pl_sales, catalog, p_sales)

                    res_sales = execute_compiled(con, c_sales)
                    self.assertEqual(c_sales.judge(res_sales).status, "passed")
                    asm_sales = c_sales.assemble(res_sales)
                    self.assertEqual(
                        {r[0]: (r[1], r[2]) for r in asm_sales.rows},
                        {k: (v[0], v[1]) for k, v in DECEMBER.items()},
                    )
                    self.assertEqual(asm_sales.totals, [None, "2054115.87", 2310])
                    self.assertEqual(res_sales["coverage"][0][0].date().isoformat(), "2026-12-20")

                    comb_rows = [
                        tuple(r) for r in con.execute(c_sales.combined().select).fetchall()
                    ]
                    split_res = c_sales.split(comb_rows)
                    self.assertEqual(c_sales.judge(split_res).status, "passed")
                    self.assertEqual(c_sales.assemble(split_res).rows, asm_sales.rows)
                    self.assertEqual(c_sales.assemble(split_res).totals, asm_sales.totals)

                    p_guest = resolve_params(
                        pl_sales, {"pa_region": ["华东", "华南"]}, timezone=catalog.timezone
                    )
                    c_lim = compile_plan(
                        analysis,
                        pl_sales,
                        catalog,
                        p_guest,
                        row_limits=[RowLimit("fd_g_name", ("华东",))],
                    )
                    res_lim = execute_compiled(con, c_lim)
                    self.assertEqual(c_lim.judge(res_lim).status, "passed")
                    self.assertEqual(c_lim.assemble(res_lim).rows, [["华东", "502032.48", 577]])

                    # 2. pl_trend：近三月实收 + combined/split
                    pl_trend = analysis.plan("pl_trend")
                    assert pl_trend is not None
                    c_trend = compile_plan(
                        analysis,
                        pl_trend,
                        catalog,
                        resolve_params(pl_trend, {}, timezone=catalog.timezone),
                    )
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
                    comb_trend = [
                        tuple(r) for r in con.execute(c_trend.combined().select).fetchall()
                    ]
                    split_trend = c_trend.split(comb_trend)
                    self.assertEqual(c_trend.judge(split_trend).status, "passed")
                    self.assertEqual(c_trend.assemble(split_trend).rows, asm_trend.rows)

                    # 3. pl_refund_orders：上上月退款订单数与笔数 + combined/split
                    pl_ref = analysis.plan("pl_refund_orders")
                    assert pl_ref is not None
                    c_ref = compile_plan(
                        analysis,
                        pl_ref,
                        catalog,
                        resolve_params(pl_ref, {}, timezone=catalog.timezone),
                    )
                    res_ref = execute_compiled(con, c_ref)
                    self.assertEqual(c_ref.judge(res_ref).status, "passed")
                    asm_ref = c_ref.assemble(res_ref)
                    self.assertEqual(asm_ref.rows, [[321, 396]])
                    self.assertEqual(asm_ref.totals, [321, 396])
                    self.assertEqual(res_ref["coverage"][0][0].date().isoformat(), "2026-12-26")

                    comb_ref = [tuple(r) for r in con.execute(c_ref.combined().select).fetchall()]
                    split_ref = c_ref.split(comb_ref)
                    self.assertEqual(c_ref.judge(split_ref).status, "passed")
                    self.assertEqual(c_ref.assemble(split_ref).rows, asm_ref.rows)

                    # 4. pl_order_detail：连续翻页 3 页（150 行不重不漏）+ combined/split + 恶意检索 + 订单 1
                    pl_det = analysis.plan("pl_order_detail")
                    assert pl_det is not None
                    p_det = resolve_params(pl_det, {}, timezone=catalog.timezone)
                    seen_ids: list[int] = []
                    pos: list[Any] | None = None
                    for page_no in range(3):
                        c_page = compile_plan(
                            analysis, pl_det, catalog, p_det, page_size=50, position=pos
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
                    detail_ids_by_engine[engine] = seen_ids

                    c_p1 = compile_plan(analysis, pl_det, catalog, p_det, page_size=10)
                    comb_det = [tuple(r) for r in con.execute(c_p1.combined().select).fetchall()]
                    split_det = c_p1.split(comb_det)
                    self.assertEqual(c_p1.judge(split_det).status, "passed")
                    self.assertEqual(len(c_p1.assemble(split_det).rows), 10)

                    # 恶意引号检索 -> 0 行
                    c_inj = compile_plan(
                        analysis,
                        pl_det,
                        catalog,
                        resolve_params(
                            pl_det, {"pa_keyword": "1' OR '1'='1"}, timezone=catalog.timezone
                        ),
                        page_size=50,
                    )
                    res_inj = execute_compiled(con, c_inj)
                    self.assertEqual(c_inj.judge(res_inj).status, "passed")
                    self.assertEqual(c_inj.assemble(res_inj).rows, [])

                    # 订单 1 实付 1068.59，不被多表联接放大成 4274.36
                    c_o1 = compile_plan(
                        analysis,
                        pl_det,
                        catalog,
                        resolve_params(
                            pl_det,
                            {
                                "pa_keyword": "1",
                                "pa_month": {"unit": "month", "offset": -35, "length": 1},
                            },
                            timezone=catalog.timezone,
                        ),
                        page_size=10,
                    )
                    res_o1 = execute_compiled(con, c_o1)
                    self.assertEqual(c_o1.judge(res_o1).status, "passed")
                    asm_o1 = c_o1.assemble(res_o1)
                    self.assertEqual(len(asm_o1.rows), 1)
                    self.assertEqual(asm_o1.rows[0][3], "1068.59")

                    # 5. 策略 2 比值计划（各区退款率）+ combined/split
                    ratio_ana = make_ratio_analysis()
                    pl_ratio = ratio_ana.plan("pl_refund_rate")
                    assert pl_ratio is not None
                    c_ratio = compile_plan(
                        ratio_ana,
                        pl_ratio,
                        catalog,
                        resolve_params(pl_ratio, {}, timezone=catalog.timezone),
                    )
                    res_ratio = execute_compiled(con, c_ratio)
                    self.assertEqual(c_ratio.judge(res_ratio).status, "passed")
                    asm_ratio = c_ratio.assemble(res_ratio)
                    ratio_by_engine[engine] = asm_ratio.rows
                    comb_ratio = [
                        tuple(r) for r in con.execute(c_ratio.combined().select).fetchall()
                    ]
                    split_ratio = c_ratio.split(comb_ratio)
                    self.assertEqual(c_ratio.judge(split_ratio).status, "passed")
                    self.assertEqual(c_ratio.assemble(split_ratio).rows, asm_ratio.rows)

                    # 6. 篡改退款关系后独立核对必拦住
                    bad_rel = replace(
                        catalog.relations["rl_refund_payment"],
                        pairs=(("fd_r_item", "fd_p_id"),),
                    )
                    bad_cat = replace(
                        catalog, relations={**catalog.relations, "rl_refund_payment": bad_rel}
                    )
                    c_bad = compile_plan(analysis, pl_sales, bad_cat, p_sales)
                    v_bad = c_bad.judge(execute_compiled(con, c_bad))
                    self.assertEqual(v_bad.status, "mismatch")
                    self.assertTrue(v_bad.diff)

                    # 7. members / key_stats / match_stats
                    mem_stmt = compile_members(
                        analysis,
                        pl_sales,
                        catalog,
                        "pa_region",
                        "华",
                        row_limits=[RowLimit("fd_g_name", ("华东", "华南", "西南"))],
                    )
                    self.assertEqual(
                        [r[0] for r in con.execute(mem_stmt.select).fetchall()], ["华东", "华南"]
                    )
                    ks_row = con.execute(
                        compile_key_stats(catalog, "tb_orders", [["fd_o_id"]])[0].select
                    ).first()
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

        engines = _ms_doris_engines()
        for other in engines[1:]:
            self.assertEqual(detail_ids_by_engine[other], detail_ids_by_engine[engines[0]])
            self.assertEqual(ratio_by_engine[other], ratio_by_engine[engines[0]])


@unittest.skipUnless(enabled_samples(), "未设置 TAO_SAMPLES")
class LiveFourDbSemanticsAndReconcileTests(SimpleTestCase):
    """在真实四库（PG / MySQL / SQL Server / Doris）上横向验证协议语义、50 元样例与应用级对账。"""

    def test_protocol_semantics_and_50_yuan_across_all_four_dbs(self) -> None:
        engines = enabled_samples()
        hashes_by_engine: dict[str, dict[str, int]] = {}
        buckets_by_engine: dict[str, dict[str, str]] = {}
        iso_weeks_by_engine: dict[str, dict[str, str]] = {}
        utc_month_by_engine: dict[str, str] = {}
        fifty_by_engine: dict[str, Decimal] = {}

        hash_samples = ["甲01", "乙01", "A001", "a001", "A001 ", "1", ""]
        py_md5_ref = {
            s: int(hashlib.md5(s.encode("utf-8")).hexdigest()[:14], 16) for s in hash_samples
        }

        for engine in engines:
            kind = KINDS[engine]
            adapter = get_adapter(kind)
            with self.subTest(engine=engine), raw_connection(engine) as con:
                # 1. 精确文本：'A001'、'a001'、'A001 ' 分为 3 组且等值仅命中 1 行
                u_parts = [
                    sa.select(sa.literal("A001", sa.Unicode(32)).label("x")),
                    sa.select(sa.literal("a001", sa.Unicode(32)).label("x")),
                    sa.select(sa.literal("A001 ", sa.Unicode(32)).label("x")),
                ]
                t_sub = sa.union_all(*u_parts).subquery("txt_t")
                distinct_cnt = con.execute(
                    sa.select(adapter.distinct_key_count([(t_sub.c.x, "text")])).select_from(t_sub)
                ).scalar()
                eq_cnt = con.execute(
                    sa.select(sa.func.count())
                    .select_from(t_sub)
                    .where(adapter.eq_expr(t_sub.c.x, "A001", "text"))
                ).scalar()
                self.assertEqual((int(distinct_cnt), int(eq_cnt)), (3, 1))

                # GROUP BY 真实分组：必须分出 3 组且完整保留 'A001 ' 尾部空格
                grp_col = adapter.text_expr(t_sub.c.x)
                grp_by = [grp_col]
                if isinstance(adapter, SQLServerAdapter):
                    grp_by.append(adapter._text_datalength(t_sub.c.x))
                grp_rows = con.execute(
                    sa.select(grp_col.label("g"), sa.func.count().label("n"))
                    .select_from(t_sub)
                    .group_by(*grp_by)
                ).fetchall()
                self.assertEqual(
                    {r[0]: int(r[1]) for r in grp_rows}, {"A001": 1, "a001": 1, "A001 ": 1}
                )

                # 2. 除零得 NULL，正负数商均向零截断至 12 位小数
                div_row = con.execute(
                    sa.select(
                        adapter.row_div(sa.literal(10), sa.literal(0)),
                        adapter.row_div(sa.literal(10), sa.literal(3)),
                        adapter.row_div(sa.literal(-10), sa.literal(3)),
                        adapter.row_div(sa.literal(2), sa.literal(3)),
                        adapter.row_div(sa.literal(-2), sa.literal(3)),
                    )
                ).first()
                assert div_row is not None
                self.assertIsNone(div_row[0])
                self.assertEqual(Decimal(str(div_row[1])), Decimal("3.333333333333"))
                self.assertEqual(Decimal(str(div_row[2])), Decimal("-3.333333333333"))
                self.assertEqual(Decimal(str(div_row[3])), Decimal("0.666666666666"))
                self.assertEqual(Decimal(str(div_row[4])), Decimal("-0.666666666666"))

                # 3. 中文与 ASCII / 尾部空格文本键 MD5 前 14 位哈希：全不碰撞且与标准 UTF-8 MD5 逐位相等
                h_map: dict[str, int] = {}
                for s in hash_samples:
                    hv = con.execute(
                        sa.select(adapter.key_hash(sa.literal(s, sa.Unicode(32)), "text"))
                    ).scalar()
                    h_map[s] = int(Decimal(str(hv)))
                self.assertEqual(h_map, py_md5_ref)
                self.assertEqual(len(set(h_map.values())), len(hash_samples))
                hashes_by_engine[engine] = h_map

                # 4. 五周期归并 + ISO 跨年周边界 + UTC → Asia/Shanghai 时区转换
                dt_field = _sample_dt_field(time_basis="business")
                moment = sa.cast(sa.literal(datetime(2026, 12, 26, 12, 30, 0)), sa.DateTime())
                b_map = {
                    unit: str(
                        con.execute(
                            sa.select(adapter.time_bucket(moment, unit, dt_field, "Asia/Shanghai"))
                        ).scalar()
                    )
                    for unit in ("day", "week", "month", "quarter", "year")
                }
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

                iso_map: dict[str, str] = {}
                for ds, expected_week in (
                    ("2020-12-31", "2020-W53"),
                    ("2021-01-01", "2020-W53"),
                    ("2025-12-29", "2026-W01"),
                    ("2026-01-01", "2026-W01"),
                ):
                    dm = sa.cast(
                        sa.literal(datetime.fromisoformat(f"{ds}T12:00:00")), sa.DateTime()
                    )
                    got_w = str(
                        con.execute(
                            sa.select(adapter.time_bucket(dm, "week", dt_field, "Asia/Shanghai"))
                        ).scalar()
                    )
                    self.assertEqual(got_w, expected_week)
                    iso_map[ds] = got_w
                iso_weeks_by_engine[engine] = iso_map

                utc_field = _sample_dt_field(time_basis="utc")
                utc_moment = sa.cast(sa.literal(datetime(2026, 11, 30, 18, 0, 0)), sa.DateTime())
                utc_m = str(
                    con.execute(
                        sa.select(
                            adapter.time_bucket(utc_moment, "month", utc_field, "Asia/Shanghai")
                        )
                    ).scalar()
                )
                self.assertEqual(utc_m, "2026-12")
                utc_month_by_engine[engine] = utc_m

                # 5. 空值排后排序 + LIKE ESCAPE '\' 通配符转义
                ord_sub = sa.union_all(
                    sa.select(sa.cast(sa.null(), sa.Unicode(32)).label("x")),
                    sa.select(sa.literal("A001 ", sa.Unicode(32)).label("x")),
                    sa.select(sa.literal("A001", sa.Unicode(32)).label("x")),
                ).subquery("ord_t")
                ordered = [
                    r[0]
                    for r in con.execute(
                        sa.select(ord_sub.c.x)
                        .select_from(ord_sub)
                        .order_by(*adapter.nulls_last_order(ord_sub.c.x, "text", desc=False))
                    ).fetchall()
                ]
                self.assertEqual(ordered, ["A001", "A001 ", None])

                like_sub = sa.union_all(
                    sa.select(sa.literal("50%折扣", sa.Unicode(32)).label("x")),
                    sa.select(sa.literal("500折扣", sa.Unicode(32)).label("x")),
                ).subquery("like_t")
                like_hit = [
                    r[0]
                    for r in con.execute(
                        sa.select(like_sub.c.x)
                        .select_from(like_sub)
                        .where(adapter.text_search(like_sub.c.x, "text", "50%", contains=True))
                    ).fetchall()
                ]
                self.assertEqual(like_hit, ["50%折扣"])

                # 6. 50 元验收样例：下单 100、实付 60、退款 10 → 实收 = 实际支付 - 退款 = 50.00 元
                orders_cte = sa.select(
                    sa.literal(1).label("order_id"),
                    sa.literal("甲", sa.Unicode(16)).label("region"),
                    sa.literal(10000).label("due_cents"),
                ).cte("o50")
                pay_src = sa.select(
                    sa.literal(1).label("order_id"),
                    sa.literal(6000).label("amount_cents"),
                ).subquery("p50_src")
                pay_cte = (
                    sa.select(
                        pay_src.c.order_id.label("order_id"),
                        sa.func.sum(pay_src.c.amount_cents).label("paid_cents"),
                    )
                    .group_by(pay_src.c.order_id)
                    .cte("p50")
                )
                ref_src = sa.select(
                    sa.literal(1).label("order_id"),
                    sa.literal(1000).label("amount_cents"),
                ).subquery("r50_src")
                ref_cte = (
                    sa.select(
                        ref_src.c.order_id.label("order_id"),
                        sa.func.sum(ref_src.c.amount_cents).label("ref_cents"),
                    )
                    .group_by(ref_src.c.order_id)
                    .cte("r50")
                )
                net_cents = adapter.cast_decimal(
                    sa.func.coalesce(pay_cte.c.paid_cents, 0)
                ) - adapter.cast_decimal(sa.func.coalesce(ref_cte.c.ref_cents, 0))
                fifty_row = con.execute(
                    sa.select(orders_cte.c.region, sa.func.sum(net_cents))
                    .select_from(
                        orders_cte.outerjoin(
                            pay_cte, pay_cte.c.order_id == orders_cte.c.order_id
                        ).outerjoin(ref_cte, ref_cte.c.order_id == orders_cte.c.order_id)
                    )
                    .group_by(orders_cte.c.region)
                ).first()
                assert fifty_row is not None
                yuan_val = (Decimal(str(fifty_row[1])) / Decimal(100)).quantize(Decimal("0.01"))
                self.assertEqual(yuan_val, Decimal("50.00"))
                fifty_by_engine[engine] = yuan_val

        # 四库横向逐位一致校验
        first = engines[0]
        for other in engines[1:]:
            self.assertEqual(hashes_by_engine[other], hashes_by_engine[first])
            self.assertEqual(buckets_by_engine[other], buckets_by_engine[first])
            self.assertEqual(iso_weeks_by_engine[other], iso_weeks_by_engine[first])
            self.assertEqual(utc_month_by_engine[other], utc_month_by_engine[first])
            self.assertEqual(fifty_by_engine[other], fifty_by_engine[first])

    def test_four_db_app_reconcile_and_tamper_failure(self) -> None:
        engines = enabled_samples()
        with mock.patch.dict(os.environ, {"TAO_BUSINESS_NOW": BUSINESS_NOW}):
            outcomes, found = run_app_reconcile(engines, expected=DECEMBER_EXPECTED)
            self.assertEqual(found, [], f"四库应用级对账出现不符：{found}")
            self.assertEqual(set(outcomes.keys()), set(engines))
            for eng, outcome in outcomes.items():
                self.assertEqual(outcome.verification, "passed", f"{eng} 独立核对未通过")
                self.assertEqual(len(outcome.rows), 4)
                self.assertEqual(outcome.totals, [None, "2054115.87", 2310])
                by_reg = {r[0]: (f"{r[3]:.2f}", r[1], r[2]) for r in outcome.rows}
                self.assertEqual(by_reg, DECEMBER)

            # 在真实四库结果上故意缺一区、改 1 分、改 1 单、校验和差 1，均必须判失败
            live_rows = {eng: list(outcome.rows) for eng, outcome in outcomes.items()}
            target_eng = "ms" if "ms" in live_rows else engines[-1]
            orig = live_rows[target_eng]

            # 缺一区
            m_drop = reconcile(
                {**live_rows, target_eng: orig[1:]}, sources=engines, expected=DECEMBER_EXPECTED
            )
            self.assertTrue(any(m.item == "分组缺失" for m in m_drop))

            # 改 1 分（+0.01 元）
            m_cent = reconcile(
                {
                    **live_rows,
                    target_eng: [
                        (orig[0][0], orig[0][1], orig[0][2], orig[0][3] + Decimal("0.01")),
                        *orig[1:],
                    ],
                },
                sources=engines,
                expected=DECEMBER_EXPECTED,
            )
            self.assertTrue(any(m.item == "实收净额" for m in m_cent))

            # 改 1 单
            m_ord = reconcile(
                {
                    **live_rows,
                    target_eng: [(orig[0][0], orig[0][1] + 1, orig[0][2], orig[0][3]), *orig[1:]],
                },
                sources=engines,
                expected=DECEMBER_EXPECTED,
            )
            self.assertTrue(any(m.item == "订单数" for m in m_ord))

            # 校验和差 1
            m_ck = reconcile(
                {
                    **live_rows,
                    target_eng: [(orig[0][0], orig[0][1], orig[0][2] + 1, orig[0][3]), *orig[1:]],
                },
                sources=engines,
                expected=DECEMBER_EXPECTED,
            )
            self.assertTrue(any(m.item == "订单号校验和" for m in m_ck))

            # 真实命令行执行 manage.py reconcile_sources --app
            out, err = io.StringIO(), io.StringIO()
            call_command("reconcile_sources", "--app", *engines, stdout=out, stderr=err)
            self.assertEqual(err.getvalue(), "")
            self.assertIn(f"一致：{len(engines)} 库 × 4 区", out.getvalue())
