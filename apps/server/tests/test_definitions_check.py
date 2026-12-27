"""三类定义的结构校验、跨文档引用校验与协议升级单元测试。

覆盖《查询与页面协议 · 校验与拒绝位置》中的规则代码、体积与数量上限、
以及《协议演进》中的主/次版本判定、未知更高版本拒绝和迁移流水线幂等性。
"""

import copy
import json
import re

from django.test import SimpleTestCase

from tao.common.errors import Problem
from tao.common.limits import (
    DEFINITIONS_MAX_BYTES,
    DEFINITIONS_MAX_PLANS,
    DEFINITIONS_MAX_WIDGETS,
)
from tao.definitions.analysis import ANALYSIS_SCHEMA, Analysis
from tao.definitions.check import (
    check_analysis_references,
    check_definitions,
    window_problem,
)
from tao.definitions.interaction import INTERACTION_SCHEMA, Interaction
from tao.definitions.page import PAGE_SCHEMA, PageDoc
from tao.definitions.schema import json_schema
from tao.definitions.upgrade import (
    empty_definitions,
    load_analysis,
    load_interaction,
    load_page,
    parse_schema_version,
    upgrade,
)
from tests.samples import DOCS, sales_analysis, sales_interaction, sales_page


def _bundle() -> tuple[dict, dict, dict]:
    """返回文档示例三类定义的深拷贝，避免用例之间互相影响。"""
    return (
        sales_analysis().to_json(),
        sales_page().to_json(),
        sales_interaction().to_json(),
    )


def _rules(issues) -> list[str]:
    return [x.rule for x in issues]


def _excel_analysis_raw() -> dict:
    """从协议文档中读取 Excel 示例分析定义。"""
    text = (DOCS / "shared/查询与页面协议.md").read_text(encoding="utf-8")
    blocks = [json.loads(x) for x in re.findall(r"```json\n(.*?)```", text, flags=re.S)]
    return next(x for x in blocks if x.get("schema") == ANALYSIS_SCHEMA)


class DefinitionsPositiveTests(SimpleTestCase):
    """合法示例、空定义与 JSON Schema 导出。"""

    def test_valid_database_examples_pass(self):
        analysis, page, interaction = _bundle()
        checked = check_definitions(analysis, page, interaction)
        self.assertEqual(checked.issues, [])
        self.assertTrue(checked.can_write_draft)
        self.assertTrue(checked.can_save)
        self.assertIsInstance(checked.analysis, Analysis)
        self.assertIsInstance(checked.page, PageDoc)
        self.assertIsInstance(checked.interaction, Interaction)

        # 直接传入已解析的模型也应一致通过
        checked_models = check_definitions(checked.analysis, checked.page, checked.interaction)
        self.assertEqual(checked_models.issues, [])
        self.assertTrue(checked_models.can_save)

    def test_valid_excel_example_passes(self):
        if not (DOCS / "shared/查询与页面协议.md").exists():
            self.skipTest("没有挂载文档目录")
        excel = Analysis.model_validate(_excel_analysis_raw())
        self.assertEqual(check_analysis_references(excel), [])

    def test_ratio_const_coalesce_if_and_each_row_pass(self):
        analysis = {
            "schema": ANALYSIS_SCHEMA,
            "timezone": "Asia/Shanghai",
            "calibers": [
                {
                    "id": "cb_refund_rate",
                    "term": "退款率",
                    "statement": "退款订单数 ÷ 订单数",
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
                                    {
                                        "op": "gt",
                                        "args": [
                                            {
                                                "op": "coalesce",
                                                "args": [{"input": "in_refund"}, {"const": "0"}],
                                            },
                                            {"const": "0"},
                                        ],
                                    },
                                    {"const": "1"},
                                    {"const": "0"},
                                ],
                            },
                            {"input": "in_orders"},
                        ],
                    },
                    "aggregate": "ratio",
                    "conditions": [],
                }
            ],
            "plans": [
                {
                    "id": "pl_rate",
                    "title": "退款率",
                    "mode": "aggregate",
                    "calibers": [
                        {
                            "caliber_id": "cb_refund_rate",
                            "as": "rw_rate",
                            "inputs": {
                                "in_refund": {"at": "base", "field": "fd_o_refund"},
                                "in_orders": {"each_row": 1},
                            },
                            "conditions": {},
                        }
                    ],
                    "source": {"source_id": "src_sales", "structure_id": "st_1"},
                    "base": {"table": "tb_orders", "grain": ["fd_o_id"]},
                    "metrics": [{"id": "mt_rate", "caliber_id": "cb_refund_rate"}],
                    "outputs": [
                        {
                            "id": "ou_rate",
                            "from": "mt_rate",
                            "role": "metric",
                            "type": "decimal",
                            "label": "退款率",
                            "digits": 4,
                        }
                    ],
                    "totals": True,
                    "sort": [],
                    "limit": 1,
                }
            ],
        }
        parsed = Analysis.model_validate(analysis)
        self.assertEqual(check_analysis_references(parsed), [])

    def test_empty_definitions_draft_ok_but_cannot_save(self):
        analysis, page, interaction = empty_definitions("Asia/Shanghai")
        checked = check_definitions(analysis, page, interaction)
        self.assertTrue(checked.can_write_draft)
        self.assertFalse(checked.can_save)
        self.assertEqual(_rules(checked.issues), ["EMPTY_PAGE"])
        self.assertEqual(checked.issues[0].document, "page")
        self.assertEqual(checked.issues[0].path, "pages")
        self.assertTrue(checked.issues[0].draft_ok)

    def test_json_schema_exports_2020_12_without_discriminator(self):
        def _has_discriminator(node) -> bool:
            if isinstance(node, dict):
                if "discriminator" in node and "oneOf" in node:
                    return True
                return any(_has_discriminator(v) for v in node.values())
            if isinstance(node, list):
                return any(_has_discriminator(x) for x in node)
            return False

        for kind in ("analysis", "page", "interaction"):
            exported = json_schema(kind)
            self.assertEqual(exported["$schema"], "https://json-schema.org/draft/2020-12/schema")
            self.assertFalse(_has_discriminator(exported), f"{kind} schema 不应保留 discriminator")


class DefinitionsLimitAndStructureTests(SimpleTestCase):
    """第 1 步校验：体积/数量上限与结构错误。"""

    def test_total_size_over_1mib_rejected(self):
        analysis, page, interaction = _bundle()
        # 填充超长文本使三份定义总 UTF-8 字节数超过 1 MiB
        page["pages"][0]["widgets"].append(
            {
                "id": "wg_huge",
                "type": "text",
                "v": 1,
                "span": 12,
                "props": {"text": "x" * (DEFINITIONS_MAX_BYTES + 100)},
            }
        )
        checked = check_definitions(analysis, page, interaction)
        self.assertFalse(checked.can_write_draft)
        self.assertIsNone(checked.analysis)
        self.assertEqual(_rules(checked.issues), ["LIMIT_EXCEEDED"])
        self.assertEqual(checked.issues[0].document, "page")

    def test_more_than_50_plans_rejected(self):
        analysis, page, interaction = _bundle()
        base_plan = copy.deepcopy(analysis["plans"][0])
        analysis["plans"] = [
            {**copy.deepcopy(base_plan), "id": f"pl_{i}"} for i in range(DEFINITIONS_MAX_PLANS + 1)
        ]
        checked = check_definitions(analysis, page, interaction)
        self.assertFalse(checked.can_write_draft)
        self.assertEqual(_rules(checked.issues), ["LIMIT_EXCEEDED"])
        self.assertEqual(checked.issues[0].document, "analysis")
        self.assertEqual(checked.issues[0].path, "plans")

    def test_more_than_200_total_widgets_across_pages_and_panels_rejected(self):
        analysis, page, interaction = _bundle()
        page["pages"] = [
            {
                "id": "pg_1",
                "title": "第一页",
                "widgets": [
                    {
                        "id": f"wg_a_{i}",
                        "type": "text",
                        "v": 1,
                        "span": 12,
                        "props": {"text": "说明"},
                    }
                    for i in range(120)
                ],
            },
            {
                "id": "pg_2",
                "title": "第二页",
                "widgets": [
                    {
                        "id": f"wg_b_{i}",
                        "type": "text",
                        "v": 1,
                        "span": 12,
                        "props": {"text": "说明"},
                    }
                    for i in range(70)
                ],
            },
        ]
        page["panels"] = [
            {
                "id": "pn_1",
                "title": "面板",
                "widgets": [
                    {
                        "id": f"wg_c_{i}",
                        "type": "text",
                        "v": 1,
                        "span": 12,
                        "props": {"text": "说明"},
                    }
                    for i in range(DEFINITIONS_MAX_WIDGETS - 190 + 1)
                ],
            }
        ]
        checked = check_definitions(analysis, page, interaction)
        self.assertFalse(checked.can_write_draft)
        self.assertEqual(_rules(checked.issues), ["LIMIT_EXCEEDED"])
        self.assertEqual(checked.issues[0].document, "page")
        self.assertEqual(checked.issues[0].path, "pages")

    def test_unknown_widget_type_and_missing_widget_type(self):
        analysis, page, interaction = _bundle()
        page["pages"][0]["widgets"][0] = {
            "id": "wg_gauge",
            "type": "gauge",
            "v": 1,
            "span": 4,
            "props": {"title": "仪表盘"},
        }
        checked = check_definitions(analysis, page, interaction)
        self.assertFalse(checked.can_write_draft)
        self.assertIsNone(checked.page)
        issue = checked.issues[0]
        self.assertEqual(issue.rule, "WIDGET_UNKNOWN")
        self.assertEqual(issue.document, "page")
        self.assertEqual(issue.path, "pages.0.widgets.0")
        self.assertEqual(issue.page_id, "pg_main")
        self.assertEqual(issue.widget_id, "wg_gauge")
        self.assertIn("gauge", issue.message)

        # 缺失 type 字段也应归入 WIDGET_UNKNOWN 并给出清晰提示
        page["pages"][0]["widgets"][0] = {"id": "wg_no_type", "span": 4, "props": {}}
        checked2 = check_definitions(analysis, page, interaction)
        self.assertEqual(checked2.issues[0].rule, "WIDGET_UNKNOWN")
        self.assertEqual(checked2.issues[0].widget_id, "wg_no_type")
        self.assertEqual(checked2.issues[0].message, "组件缺少类型")

    def test_extra_field_and_span_bounds_and_missing_field(self):
        analysis, page, interaction = _bundle()
        page["pages"][0]["widgets"][2]["props"]["style"] = "color:red"
        page["pages"][0]["widgets"][2]["span"] = 2
        del page["pages"][0]["widgets"][2]["props"]["title"]
        checked = check_definitions(analysis, page, interaction)
        self.assertFalse(checked.can_write_draft)
        paths = {x.path: x for x in checked.issues}
        self.assertIn("pages.0.widgets.2.props.style", paths)
        self.assertEqual(paths["pages.0.widgets.2.props.style"].rule, "SCHEMA_INVALID")
        self.assertEqual(paths["pages.0.widgets.2.props.style"].widget_id, "wg_net")
        self.assertIn("pages.0.widgets.2.span", paths)
        self.assertIn("pages.0.widgets.2.props.title", paths)

    def test_formula_and_window_and_mode_validators(self):
        # ratio 最外层不是 div
        analysis, page, interaction = _bundle()
        analysis["calibers"][0]["aggregate"] = "ratio"
        checked = check_definitions(analysis, page, interaction)
        self.assertEqual(checked.issues[0].rule, "SCHEMA_INVALID")
        self.assertEqual(checked.issues[0].caliber_id, "cb_net")

        # 比较运算出现在 if 之外
        analysis, page, interaction = _bundle()
        analysis["calibers"][0]["value"] = {
            "op": "gt",
            "args": [{"input": "in_paid"}, {"input": "in_refund"}],
        }
        checked = check_definitions(analysis, page, interaction)
        self.assertEqual(checked.issues[0].rule, "SCHEMA_INVALID")
        self.assertEqual(checked.issues[0].caliber_id, "cb_net")

        # 固定时间日期不合法
        analysis, page, interaction = _bundle()
        analysis["plans"][0]["params"][0]["default"] = {
            "unit": "month",
            "at": "2026-13",
            "length": 1,
        }
        checked = check_definitions(analysis, page, interaction)
        self.assertEqual(checked.issues[0].rule, "SCHEMA_INVALID")
        self.assertEqual(checked.issues[0].plan_id, "pl_sales")

        # PanelMap 同时填写 from_output 与 from_param
        analysis, page, interaction = _bundle()
        interaction["rules"][3]["do"]["map"][0]["from_param"] = "pa_region"
        checked = check_definitions(analysis, page, interaction)
        self.assertEqual(checked.issues[0].rule, "SCHEMA_INVALID")
        self.assertEqual(checked.issues[0].document, "interaction")
        self.assertEqual(checked.issues[0].rule_id, "ir_region_drill")


class DefinitionsAnalysisReferenceTests(SimpleTestCase):
    """第 2 步校验：分析定义内部引用、跨源拦截、排序唯一性与参数范围。"""

    def test_cross_source_rejected(self):
        analysis, page, interaction = _bundle()
        analysis["plans"][1]["source"]["source_id"] = "src_other"
        checked = check_definitions(analysis, page, interaction)
        self.assertFalse(checked.can_write_draft)
        cross = [x for x in checked.issues if x.rule == "CROSS_SOURCE"]
        self.assertEqual(len(cross), 1)
        self.assertEqual(cross[0].document, "analysis")
        self.assertEqual(cross[0].path, "plans.1.source.source_id")
        self.assertEqual(cross[0].plan_id, "pl_trend")

    def test_duplicate_ids_with_exact_locations(self):
        analysis, page, interaction = _bundle()
        # 口径编号重复
        analysis["calibers"].append(copy.deepcopy(analysis["calibers"][0]))
        # 计划内不同 rollup 出现相同 measure ID，应精确定位到 rollups.1.measures.0
        analysis["plans"][0]["rollups"][1]["measures"][0]["id"] = "ms_paid"
        # 粒度字段重复
        analysis["plans"][0]["base"]["grain"] = ["fd_o_id", "fd_o_id"]
        checked = check_definitions(analysis, page, interaction)
        dups = [x for x in checked.issues if x.rule == "ID_DUPLICATE"]
        paths = {(x.path, x.caliber_id, x.plan_id) for x in dups}
        self.assertIn(("calibers.2", "cb_net", None), paths)
        self.assertIn(("plans.0.rollups.1.measures.0", None, "pl_sales"), paths)
        self.assertIn(("plans.0.base.grain.1", None, "pl_sales"), paths)

    def test_caliber_formula_dangling_and_unused_inputs(self):
        analysis, page, interaction = _bundle()
        analysis["calibers"][0]["value"] = {
            "op": "sub",
            "args": [{"input": "in_paid"}, {"input": "in_unknown"}],
        }
        checked = check_definitions(analysis, page, interaction)
        by_rule = {x.rule: x for x in checked.issues}
        self.assertIn("REF_DANGLING", by_rule)
        self.assertEqual(by_rule["REF_DANGLING"].caliber_id, "cb_net")
        self.assertEqual(by_rule["REF_DANGLING"].path, "calibers.0.value.in_unknown")
        self.assertIn("REF_UNUSED", by_rule)
        self.assertEqual(by_rule["REF_UNUSED"].path, "calibers.0.inputs.1")

    def test_plan_caliber_missing_input_condition_period_and_wrong_bindings(self):
        analysis, page, interaction = _bundle()
        link = analysis["plans"][0]["calibers"][0]
        del link["inputs"]["in_paid"]
        del link["conditions"]["cn_valid"]
        link["period"] = None
        checked = check_definitions(analysis, page, interaction)
        missing = [x for x in checked.issues if x.rule == "CALIBER_INPUT_MISSING"]
        self.assertEqual(len(missing), 3)
        self.assertEqual(
            {x.path for x in missing},
            {
                "plans.0.calibers.0.inputs.in_paid",
                "plans.0.calibers.0.conditions.cn_valid",
                "plans.0.calibers.0.period",
            },
        )
        self.assertTrue(all(x.plan_id == "pl_sales" and x.caliber_id == "cb_net" for x in missing))

        # 口径条件绑定到带参数的过滤、归期绑定到非时间过滤
        analysis2, page2, interaction2 = _bundle()
        analysis2["plans"][0]["calibers"][0]["conditions"]["cn_valid"] = "ft_region"
        analysis2["plans"][0]["calibers"][0]["period"] = "ft_valid"
        checked2 = check_definitions(analysis2, page2, interaction2)
        mismatches = [x for x in checked2.issues if x.rule == "TYPE_MISMATCH"]
        self.assertEqual(
            {x.path for x in mismatches},
            {"plans.0.calibers.0.conditions.cn_valid", "plans.0.calibers.0.period"},
        )

    def test_param_invalid_unused_and_window_problem(self):
        analysis, page, interaction = _bundle()
        # 默认时间超过允许范围
        analysis["plans"][0]["params"][0]["default"] = {
            "unit": "month",
            "offset": -40,
            "length": 1,
        }
        # 默认成员超过 max_items
        analysis["plans"][0]["params"][1]["allow"]["max_items"] = 1
        analysis["plans"][0]["params"][1]["default"] = ["华东", "华北"]
        # 检索默认词超过 max_length
        analysis["plans"][3]["params"][2]["allow"]["max_length"] = 3
        analysis["plans"][3]["params"][2]["default"] = "12345"
        # 未使用的参数
        analysis["plans"][0]["params"].append(
            {"id": "pa_unused", "type": "search", "required": False, "default": None}
        )
        checked = check_definitions(analysis, page, interaction)
        by_path = {x.path: x.rule for x in checked.issues}
        self.assertEqual(by_path.get("plans.0.params.0.default"), "PARAM_INVALID")
        self.assertEqual(by_path.get("plans.0.params.1.default"), "PARAM_INVALID")
        self.assertEqual(by_path.get("plans.3.params.2.default"), "PARAM_INVALID")
        self.assertEqual(by_path.get("plans.0.params.2"), "REF_UNUSED")

        # window_problem：不支持绝对时间、周期超长、单位不合法
        allow = sales_analysis().plans[0].params[0].allow
        no_abs = allow.model_copy(update={"absolute": False})
        from tao.definitions.analysis import AbsoluteWindow, RelativeWindow

        self.assertIsNotNone(window_problem(AbsoluteWindow(unit="month", at="2026-10"), no_abs))
        self.assertIsNotNone(window_problem(RelativeWindow(unit="day", offset=0, length=1), allow))
        self.assertIsNotNone(
            window_problem(RelativeWindow(unit="month", offset=0, length=24), allow)
        )

    def test_output_sort_and_detail_totals_checks(self):
        analysis, page, interaction = _bundle()
        # 分组计划排序缺少分组字段 -> SORT_NOT_UNIQUE
        analysis["plans"][0]["sort"] = [{"by": "ou_net", "dir": "desc"}]
        # 明细计划排序缺少基表粒度列 -> SORT_NOT_UNIQUE，且明细不能 totals=True
        analysis["plans"][3]["sort"] = [{"by": "ou_at", "dir": "desc"}]
        analysis["plans"][3]["totals"] = True
        # 排序引用不存在的输出 -> OUTPUT_DANGLING
        analysis["plans"][1]["sort"] = [{"by": "ou_missing", "dir": "asc"}]
        checked = check_definitions(analysis, page, interaction)
        by_path = {x.path: x.rule for x in checked.issues}
        self.assertEqual(by_path.get("plans.0.sort"), "SORT_NOT_UNIQUE")
        self.assertEqual(by_path.get("plans.3.sort"), "SORT_NOT_UNIQUE")
        self.assertEqual(by_path.get("plans.3.totals"), "TYPE_MISMATCH")
        self.assertEqual(by_path.get("plans.1.sort.0.by"), "OUTPUT_DANGLING")


class DefinitionsCrossDocumentReferenceTests(SimpleTestCase):
    """第 2 步校验：页面定义与交互定义的跨文档引用。"""

    def test_output_dangling_and_missing_plan(self):
        analysis, page, interaction = _bundle()
        # KPI 绑定不存在的输出
        page["pages"][0]["widgets"][2]["binding"]["value"] = "ou_ghost"
        # 图表绑定不存在的计划
        page["pages"][0]["widgets"][5]["binding"]["plan_id"] = "pl_ghost"
        checked = check_definitions(analysis, page, interaction)
        dangling = [x for x in checked.issues if x.rule == "OUTPUT_DANGLING"]
        by_widget = {x.widget_id: x for x in dangling}
        self.assertIn("wg_net", by_widget)
        self.assertEqual(by_widget["wg_net"].document, "page")
        self.assertEqual(by_widget["wg_net"].path, "pages.0.widgets.2.binding.value")
        self.assertEqual(by_widget["wg_net"].plan_id, "pl_sales")
        self.assertIn("wg_bar", by_widget)
        self.assertEqual(by_widget["wg_bar"].path, "pages.0.widgets.5.binding.plan_id")
        self.assertEqual(by_widget["wg_bar"].plan_id, "pl_ghost")

    def test_type_mismatch_kpi_and_chart(self):
        analysis, page, interaction = _bundle()
        # 把文本维度“区域”绑定到指标卡
        page["pages"][0]["widgets"][2]["binding"]["value"] = "ou_region"
        # 图表分类绑定数值指标、数值绑定文本维度
        page["pages"][0]["widgets"][5]["binding"]["category"] = "ou_net"
        page["pages"][0]["widgets"][5]["binding"]["values"] = ["ou_region"]
        # 环形图绑定明细计划
        page["pages"][0]["widgets"][6]["binding"] = {
            "plan_id": "pl_order_detail",
            "rows": "groups",
            "category": "ou_region",
            "values": ["ou_net"],
        }
        checked = check_definitions(analysis, page, interaction)
        mismatches = {(x.widget_id, x.path) for x in checked.issues if x.rule == "TYPE_MISMATCH"}
        self.assertIn(("wg_net", "pages.0.widgets.2.binding.value"), mismatches)
        self.assertIn(("wg_bar", "pages.0.widgets.5.binding.category"), mismatches)
        self.assertIn(("wg_bar", "pages.0.widgets.5.binding.values.0"), mismatches)
        self.assertIn(("wg_donut", "pages.0.widgets.6.binding.plan_id"), mismatches)

    def test_total_missing_for_kpi(self):
        analysis, page, interaction = _bundle()
        # pl_trend 没有 totals=True
        page["pages"][0]["widgets"][2]["binding"] = {
            "plan_id": "pl_trend",
            "rows": "total",
            "value": "ou_net",
        }
        checked = check_definitions(analysis, page, interaction)
        totals = [x for x in checked.issues if x.rule == "TOTAL_MISSING"]
        self.assertEqual(len(totals), 1)
        self.assertEqual(totals[0].widget_id, "wg_net")
        self.assertEqual(totals[0].plan_id, "pl_trend")
        self.assertEqual(totals[0].path, "pages.0.widgets.2.binding.rows")

    def test_param_missing_conflict_and_type_mismatch(self):
        analysis, page, interaction = _bundle()
        # 筛选控制了组件没有的参数
        interaction["variables"][0]["targets"].append(
            {"widget_id": "wg_net", "param_id": "pa_keyword"}
        )
        # 第二个变量控制同一个组件的同一个参数 -> PARAM_CONFLICT
        interaction["variables"].append(
            {
                "id": "va_region_2",
                "type": "member",
                "label": "区域2",
                "scope": {"kind": "board"},
                "default": None,
                "members_from": {"plan_id": "pl_sales", "param_id": "pa_region"},
                "targets": [{"widget_id": "wg_net", "param_id": "pa_region"}],
            }
        )
        # 检索变量控制成员参数 -> TYPE_MISMATCH（wg_bar 不在 va_region 的 targets 中，避免同时触发冲突）
        interaction["variables"][1]["targets"].append(
            {"widget_id": "wg_bar", "param_id": "pa_region"}
        )
        checked = check_definitions(analysis, page, interaction)
        by_rule = {}
        for x in checked.issues:
            by_rule.setdefault(x.rule, []).append(x)
        self.assertIn("PARAM_MISSING", by_rule)
        self.assertEqual(by_rule["PARAM_MISSING"][0].widget_id, "wg_net")
        self.assertIn("PARAM_CONFLICT", by_rule)
        self.assertEqual(by_rule["PARAM_CONFLICT"][0].variable_id, "va_region_2")
        self.assertEqual(by_rule["PARAM_CONFLICT"][0].widget_id, "wg_net")
        self.assertIn("TYPE_MISMATCH", by_rule)
        self.assertEqual(by_rule["TYPE_MISMATCH"][0].variable_id, "va_keyword")

    def test_scope_violation_for_page_variable_and_panel_map(self):
        analysis, page, interaction = _bundle()
        # pg_main 的页面级变量 va_keyword 不能控制 pg_region 上的组件
        interaction["variables"][1]["targets"].append(
            {"widget_id": "wg_region_table", "param_id": "pa_region"}
        )
        # 下钻面板传值给不在该面板里的组件
        interaction["rules"][3]["do"]["map"].append(
            {"widget_id": "wg_detail", "param_id": "pa_region", "from_output": "ou_region"}
        )
        checked = check_definitions(analysis, page, interaction)
        scopes = [x for x in checked.issues if x.rule == "SCOPE_VIOLATION"]
        self.assertEqual(len(scopes), 2)
        self.assertEqual(
            {x.path for x in scopes},
            {"variables.1.targets.1.widget_id", "rules.3.do.map.2.widget_id"},
        )

    def test_event_unsupported_and_action_mismatch(self):
        analysis, page, interaction = _bundle()
        # 指标卡不支持 select 事件
        interaction["rules"].append(
            {
                "id": "ir_bad_event",
                "on": {"widget_id": "wg_net", "event": "select"},
                "do": {"action": "refresh"},
            }
        )
        # 刷新按钮不能触发 go_to_page
        interaction["rules"][4]["do"] = {"action": "go_to_page", "page_id": "pg_main"}
        # 筛选条 reset 不能触发 refresh
        interaction["rules"][2]["do"] = {"action": "refresh"}
        checked = check_definitions(analysis, page, interaction)
        unsupported = [x for x in checked.issues if x.rule == "EVENT_UNSUPPORTED"]
        self.assertEqual(
            {(x.rule_id, x.path) for x in unsupported},
            {
                ("ir_bad_event", "rules.5.on.event"),
                ("ir_refresh", "rules.4.do.action"),
                ("ir_reset", "rules.2.do.action"),
            },
        )

    def test_dangling_variable_widget_caliber_and_page_refs(self):
        analysis, page, interaction = _bundle()
        # 标题引用不存在的口径
        page["pages"][0]["widgets"][0]["props"]["caliber_id"] = "cb_missing"
        # 筛选条引用不存在的变量
        page["pages"][0]["widgets"][1]["props"]["controls"][0]["variable_id"] = "va_missing"
        # 变量控制不存在的组件
        interaction["variables"][0]["targets"].append(
            {"widget_id": "wg_missing", "param_id": "pa_region"}
        )
        # 规则触发不存在的组件
        interaction["rules"].append(
            {
                "id": "ir_ghost",
                "on": {"widget_id": "wg_ghost", "event": "click"},
                "do": {"action": "refresh"},
            }
        )
        checked = check_definitions(analysis, page, interaction)
        dangling = {(x.document, x.path, x.rule) for x in checked.issues}
        self.assertIn(("page", "pages.0.widgets.0.props.caliber_id", "REF_DANGLING"), dangling)
        self.assertIn(
            ("page", "pages.0.widgets.1.props.controls.0.variable_id", "REF_DANGLING"), dangling
        )
        self.assertIn(("interaction", "variables.0.targets.4.widget_id", "REF_DANGLING"), dangling)
        self.assertIn(("interaction", "rules.5.on.widget_id", "REF_DANGLING"), dangling)

    def test_empty_page_and_unbound_widget_draft_ok_only(self):
        analysis, page, interaction = _bundle()
        page["pages"].append({"id": "pg_empty", "title": "空白页", "widgets": []})
        page["pages"][0]["widgets"].append(
            {
                "id": "wg_draft_kpi",
                "type": "kpi",
                "v": 1,
                "span": 4,
                "props": {"title": "待选数据"},
                "binding": None,
            }
        )
        checked = check_definitions(analysis, page, interaction)
        self.assertTrue(checked.can_write_draft)
        self.assertFalse(checked.can_save)
        self.assertEqual(set(_rules(checked.issues)), {"EMPTY_PAGE", "WIDGET_UNBOUND"})
        self.assertTrue(all(x.draft_ok for x in checked.issues))

    def test_duplicate_widget_id_across_pages(self):
        analysis, page, interaction = _bundle()
        page["pages"][1]["widgets"].append(
            {
                "id": "wg_net",
                "type": "text",
                "v": 1,
                "span": 12,
                "props": {"text": "重复编号"},
            }
        )
        checked = check_definitions(analysis, page, interaction)
        dups = [x for x in checked.issues if x.rule == "ID_DUPLICATE"]
        self.assertEqual(len(dups), 1)
        self.assertEqual(dups[0].widget_id, "wg_net")
        self.assertEqual(dups[0].path, "pages.1.widgets.3")

    def test_variable_default_violates_target_param_allow(self):
        analysis, page, interaction = _bundle()
        # va_month 默认时间超出 pl_sales.pa_month 的允许范围（min_offset=-36）
        interaction["variables"][2]["default"] = {"unit": "month", "offset": -100, "length": 1}
        checked = check_definitions(analysis, page, interaction)
        invalid = [x for x in checked.issues if x.rule == "PARAM_INVALID"]
        self.assertEqual(len(invalid), 1)
        self.assertEqual(invalid[0].variable_id, "va_month")
        self.assertEqual(invalid[0].widget_id, "wg_region_table")
        self.assertEqual(invalid[0].plan_id, "pl_sales")


class DefinitionsUpgradeTests(SimpleTestCase):
    """协议升级框架：主/次版本判定、未知更高版本拒绝、迁移流水线与幂等性。"""

    def test_parse_schema_version(self):
        self.assertEqual(parse_schema_version("tao.analysis/1.0"), ("tao.analysis", 1, 0))
        self.assertEqual(parse_schema_version("tao.page/2.15"), ("tao.page", 2, 15))
        self.assertIsNone(parse_schema_version("tao.analysis/01.0"))
        self.assertIsNone(parse_schema_version("tao.analysis/1.0.0"))
        self.assertIsNone(parse_schema_version("unknown/1.0"))
        self.assertIsNone(parse_schema_version(None))

    def test_higher_minor_version_ignores_unknown_optional_fields(self):
        analysis, page, interaction = _bundle()
        original = copy.deepcopy(analysis)
        analysis["schema"] = "tao.analysis/1.1"
        analysis["future_flag"] = True
        analysis["plans"][0]["future_hint"] = "next-minor"
        loaded_a = load_analysis(analysis)
        self.assertEqual(loaded_a.schema_, ANALYSIS_SCHEMA)
        self.assertEqual(loaded_a.to_json(), original)
        # 确认不修改传入对象
        self.assertEqual(analysis["schema"], "tao.analysis/1.1")

        page["schema"] = "tao.page/1.2"
        page["pages"][0]["widgets"][0]["props"]["future_badge"] = "new"
        loaded_p = load_page(page)
        self.assertEqual(loaded_p.schema_, PAGE_SCHEMA)

        interaction["schema"] = "tao.interaction/1.3"
        interaction["variables"][0]["future_meta"] = {"x": 1}
        loaded_i = load_interaction(interaction)
        self.assertEqual(loaded_i.schema_, INTERACTION_SCHEMA)

    def test_current_version_still_rejects_unknown_fields(self):
        analysis, _, _ = _bundle()
        analysis["unexpected"] = 1
        with self.assertRaises(Problem) as caught:
            load_analysis(analysis)
        self.assertEqual(caught.exception.code, "VALIDATION_FAILED")
        self.assertEqual(caught.exception.details["errors"][0]["rule"], "SCHEMA_INVALID")

    def test_higher_major_version_and_newer_widget_version_refused(self):
        analysis, page, interaction = _bundle()

        analysis["schema"] = "tao.analysis/2.0"
        with self.assertRaises(Problem) as caught:
            load_analysis(analysis)
        self.assertEqual(caught.exception.code, "STATE_CONFLICT")
        self.assertEqual(caught.exception.details["rule"], "SCHEMA_UNSUPPORTED")

        page_major = copy.deepcopy(page)
        page_major["schema"] = "tao.page/2.0"
        with self.assertRaises(Problem) as caught:
            load_page(page_major)
        self.assertEqual(caught.exception.details["rule"], "SCHEMA_UNSUPPORTED")

        # 同主版本但组件版本号更高 -> 拒绝
        page_widget = copy.deepcopy(page)
        page_widget["pages"][0]["widgets"][0]["v"] = 2
        with self.assertRaises(Problem) as caught:
            load_page(page_widget)
        self.assertEqual(caught.exception.code, "STATE_CONFLICT")
        self.assertEqual(caught.exception.details["rule"], "SCHEMA_UNSUPPORTED")

        # 面板里的组件版本更高 -> 同样拒绝
        page_panel = copy.deepcopy(page)
        page_panel["panels"][0]["widgets"][0]["v"] = 3
        with self.assertRaises(Problem) as caught:
            load_page(page_panel)
        self.assertEqual(caught.exception.details["rule"], "SCHEMA_UNSUPPORTED")

        # 族名不匹配 -> 拒绝
        with self.assertRaises(Problem) as caught:
            load_analysis(page)
        self.assertEqual(caught.exception.details["rule"], "SCHEMA_UNSUPPORTED")

        # 交互定义版本缺失 -> 拒绝
        del interaction["schema"]
        with self.assertRaises(Problem) as caught:
            load_interaction(interaction)
        self.assertEqual(caught.exception.details["rule"], "SCHEMA_UNSUPPORTED")

    def test_major_and_minor_migration_pipeline_and_idempotency(self):
        trace: list[str] = []

        def v1_to_v2(doc: dict) -> dict:
            trace.append("1->2")
            out = copy.deepcopy(doc)
            out["migrated_v2"] = True
            return out

        def v2_0_to_v2_1(doc: dict) -> dict:
            trace.append("2.0->2.1")
            out = copy.deepcopy(doc)
            out.setdefault("notes", []).append("2.1")
            return out

        def v2_1_to_v2_2(doc: dict) -> dict:
            trace.append("2.1->2.2")
            out = copy.deepcopy(doc)
            out.setdefault("notes", []).append("2.2")
            return out

        raw = {"schema": "tao.analysis/1.0", "timezone": "Asia/Shanghai"}
        snapshot = copy.deepcopy(raw)
        upgraded, newer = upgrade(
            "analysis",
            raw,
            current="tao.analysis/2.2",
            steps={1: v1_to_v2},
            minor_steps={(2, 0): v2_0_to_v2_1, (2, 1): v2_1_to_v2_2},
        )
        self.assertFalse(newer)
        self.assertEqual(raw, snapshot)
        self.assertEqual(trace, ["1->2", "2.0->2.1", "2.1->2.2"])
        self.assertEqual(upgraded["schema"], "tao.analysis/2.2")
        self.assertTrue(upgraded["migrated_v2"])
        self.assertEqual(upgraded["notes"], ["2.1", "2.2"])

        # 幂等验证：对已升级结果再次执行，不再触发迁移函数且内容完全一致
        trace.clear()
        again, newer2 = upgrade(
            "analysis",
            upgraded,
            current="tao.analysis/2.2",
            steps={1: v1_to_v2},
            minor_steps={(2, 0): v2_0_to_v2_1, (2, 1): v2_1_to_v2_2},
        )
        self.assertFalse(newer2)
        self.assertEqual(trace, [])
        self.assertEqual(again, upgraded)

        # 缺少旧主版本升级函数时明确拒绝
        with self.assertRaises(Problem) as caught:
            upgrade("analysis", raw, current="tao.analysis/3.0", steps={1: v1_to_v2})
        self.assertEqual(caught.exception.code, "STATE_CONFLICT")
        self.assertEqual(caught.exception.details["rule"], "SCHEMA_UNSUPPORTED")
