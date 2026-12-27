"""口径计算说明、指纹稳定性、差异对比与缺失项检测单元测试。

覆盖实付减退款、比值 ``each_row``、常数 ``const``、空单元格 ``empty_as``、
变更触发 ``changed_from`` 与失效、样式/月份/显示名稳定性以及 ``CALIBER_INPUT_MISSING``。
"""

import copy
from dataclasses import replace

from django.test import SimpleTestCase

from tao.catalog.resolve import RelationInfo
from tao.common.errors import Problem
from tao.definitions.analysis import ANALYSIS_SCHEMA, Analysis
from tao.query.calibers import (
    caliber_issues,
    confirm,
    explain,
    missing_items,
    plan_basis,
    summary,
)
from tests.samples import sales_analysis, sales_catalog, uid


def _confirmed_sales():
    """返回已按真实目录确认过全部口径的示例分析定义和历史说明。"""
    catalog = sales_catalog()
    analysis = sales_analysis()
    previous = {}
    for exp in explain(analysis, catalog):
        analysis = confirm(analysis, exp, f"cc_{exp.caliber_id}", ["cl_01"])
        previous[exp.caliber_id] = summary(exp)
    return analysis, catalog, previous


def _by_caliber(exps):
    return {e.caliber_id: e for e in exps}


def _line_map(exp):
    return {line.key: line for line in exp.lines}


class CaliberExplainTests(SimpleTestCase):
    """计算说明生成：实付减退款、比值 each_row、常数 const、empty_as 与权限隐藏。"""

    def test_sales_explanation_lines_and_plan_merging(self):
        analysis = sales_analysis()
        catalog = sales_catalog()
        exps = _by_caliber(explain(analysis, catalog))

        net = exps["cb_net"]
        # 三份采用同一口径计算依据的计划合并成一份说明
        self.assertEqual(net.plan_ids, ("pl_sales", "pl_trend", "pl_order_detail"))
        self.assertFalse(net.confirmed)
        lines = _line_map(net)
        self.assertEqual(lines["formula"].text, "实际支付金额 − 退款金额，各行相加")
        self.assertIn("支付表的“支付金额”", lines["in_paid"].text)
        self.assertIn("只算“支付状态”为“success”的", lines["in_paid"].text)
        self.assertIn("没有记录按 0", lines["in_paid"].text)
        self.assertIn("退款表的“退款金额”（经支付关联）", lines["in_refund"].text)
        self.assertIn("空的保留", lines["cn_valid"].text)
        self.assertEqual(lines["period"].text, "订单表的“下单时间”")
        self.assertIn("一张订单", lines["row"].text)
        self.assertEqual(lines["fd_g_name"].text, "区域表的“区域”（经门店、城市关联）")

        refund = exps["cb_refund_orders"]
        self.assertEqual(refund.plan_ids, ("pl_refund_orders",))
        r_lines = _line_map(refund)
        self.assertEqual(r_lines["formula"].text, "退款所属的订单号，去掉重复后计数")
        self.assertEqual(r_lines["period"].text, "退款表的“退款时间”")

    def test_ratio_each_row_and_const_and_coalesce_if_explanation(self):
        catalog = sales_catalog()
        analysis = Analysis.model_validate(
            {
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
                                                    "args": [
                                                        {"input": "in_refund"},
                                                        {"const": "0.00"},
                                                    ],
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
                                "conditions": {},
                            }
                        ],
                        "source": {"source_id": "src_sales", "structure_id": "st_sales_3"},
                        "base": {"table": "tb_orders", "grain": ["fd_o_id"]},
                        "rollups": [
                            {
                                "id": "ru_refund",
                                "table": "tb_refunds",
                                "path": ["rl_refund_payment", "rl_payment_order"],
                                "filters": [],
                                "measures": [
                                    {"id": "ms_refund", "agg": "sum", "field": "fd_r_amount"}
                                ],
                            }
                        ],
                        "metrics": [{"id": "mt_rate", "caliber_id": "cb_refund_rate"}],
                        "outputs": [
                            {
                                "id": "ou_rate",
                                "from": "mt_rate",
                                "role": "metric",
                                "type": "decimal",
                                "label": "退款率",
                            }
                        ],
                        "totals": True,
                        "sort": [],
                        "limit": 1,
                    }
                ],
            }
        )
        exp = explain(analysis, catalog)[0]
        lines = _line_map(exp)
        self.assertEqual(
            lines["formula"].text,
            "（（退款金额，为空时取 0） 大于 0 时取 1，否则取 0） ÷ 订单数，"
            "分子和分母分别汇总后再相除，分母为 0 时没有结果",
        )
        self.assertEqual(lines["in_orders"].text, "订单表每一行记 1")
        self.assertIn("没有记录按 0", lines["in_refund"].text)

    def test_empty_as_enters_explanation_and_basis(self):
        catalog = sales_catalog()
        raw = sales_analysis().to_json()
        raw["plans"] = [raw["plans"][0]]
        raw["plans"][0]["calibers"][0]["inputs"]["in_paid"] = {
            "at": "base",
            "field": "fd_o_due",
            "empty_as": "0",
        }
        a1 = Analysis.model_validate(raw)
        e1 = explain(a1, catalog)[0]
        self.assertIn("空的按 0 计算", _line_map(e1)["in_paid"].text)

        # 去掉 empty_as 后指纹和说明必须变化
        raw2 = copy.deepcopy(raw)
        del raw2["plans"][0]["calibers"][0]["inputs"]["in_paid"]["empty_as"]
        a2 = Analysis.model_validate(raw2)
        e2 = explain(a2, catalog)[0]
        self.assertNotIn("空的按 0 计算", _line_map(e2)["in_paid"].text)
        self.assertNotEqual(e1.basis["in_paid"], e2.basis["in_paid"])
        self.assertNotEqual(e1.digest, e2.digest)

    def test_unopen_field_and_table_never_leak_names(self):
        analysis = sales_analysis()
        catalog = sales_catalog()
        closed_amount = replace(catalog.tables["tb_payments"].fields["fd_p_amount"], is_open=False)
        payments = replace(
            catalog.tables["tb_payments"],
            fields={**catalog.tables["tb_payments"].fields, "fd_p_amount": closed_amount},
        )
        regions = replace(catalog.tables["tb_regions"], is_open=False)
        restricted = replace(
            catalog,
            tables={**catalog.tables, "tb_payments": payments, "tb_regions": regions},
        )
        net = _by_caliber(explain(analysis, restricted))["cb_net"]
        lines = _line_map(net)
        self.assertNotIn("支付金额", lines["in_paid"].text)
        self.assertIn("不可用的字段", lines["in_paid"].text)
        self.assertNotIn("区域", lines["fd_g_name"].text)
        self.assertIn("不可用的表", lines["fd_g_name"].text)

    def test_twin_relations_disambiguated_by_key_column(self):
        catalog = sales_catalog()
        # 在 orders → stores 之间登记第二条已确认关系，触发关联列消歧
        extra = RelationInfo(
            id="rl_order_store_alt",
            uuid=uid("rl_order_store_alt"),
            from_table="tb_orders",
            to_table="tb_stores",
            cardinality="many_to_one",
            origin="manual",
            decision="confirmed",
            pairs=(("fd_o_customer", "fd_s_id"),),
        )
        catalog2 = replace(catalog, relations={**catalog.relations, extra.id: extra})
        net = _by_caliber(explain(sales_analysis(), catalog2))["cb_net"]
        self.assertIn("门店（按“门店”）", _line_map(net)["fd_g_name"].text)


class CaliberStabilityAndInvalidationTests(SimpleTestCase):
    """指纹稳定性、变更失效与 ``changed_from`` 差异展示。"""

    def test_confirm_does_not_mutate_and_makes_issues_empty(self):
        analysis = sales_analysis()
        catalog = sales_catalog()
        before = analysis.to_json()
        exps = explain(analysis, catalog)
        confirmed = analysis
        for exp in exps:
            confirmed = confirm(confirmed, exp, f"cc_{exp.caliber_id}", ["cl_01"])
        # 原对象不被修改
        self.assertEqual(analysis.to_json(), before)
        self.assertEqual(caliber_issues(confirmed, catalog), [])
        for exp in explain(confirmed, catalog):
            self.assertTrue(exp.confirmed)
            self.assertTrue(all(line.changed_from is None for line in exp.lines))

    def test_month_param_node_id_and_number_format_do_not_invalidate(self):
        analysis, catalog, previous = _confirmed_sales()
        original = _by_caliber(explain(analysis, catalog, previous))["cb_net"]

        raw = analysis.to_json()
        # 在允许范围内切换默认月份（本月 → 近三月 / 上上月）
        raw["plans"][0]["params"][0]["default"] = {"unit": "month", "offset": -2, "length": 1}
        # when_missing 写成等价小数 0.00，且重排 not_in 值顺序
        raw["calibers"][0]["inputs"][0]["when_missing"] = "0.00"
        # 更换内部节点编号 lk_region → lk_area 与结构版本 st_sales_4
        raw["plans"][0]["source"]["structure_id"] = "st_sales_4"
        raw["plans"][0]["lookups"][0]["id"] = "lk_area"
        raw["plans"][0]["filters"][2]["at"] = "lk_area"
        raw["plans"][0]["dimensions"][0]["at"] = "lk_area"

        mutated = Analysis.model_validate(raw)
        after = _by_caliber(explain(mutated, catalog, previous))["cb_net"]
        self.assertTrue(after.confirmed)
        self.assertEqual(after.basis, original.basis)
        self.assertEqual(after.digest, original.digest)
        self.assertEqual(caliber_issues(mutated, catalog), [])

    def test_display_name_change_keeps_confirmed_but_updates_digest(self):
        analysis, catalog, previous = _confirmed_sales()
        original = _by_caliber(explain(analysis, catalog, previous))["cb_net"]

        renamed_field = replace(
            catalog.tables["tb_payments"].fields["fd_p_amount"], display_name="实付金额"
        )
        payments = replace(
            catalog.tables["tb_payments"],
            fields={**catalog.tables["tb_payments"].fields, "fd_p_amount": renamed_field},
        )
        renamed_catalog = replace(catalog, tables={**catalog.tables, "tb_payments": payments})
        after = _by_caliber(explain(analysis, renamed_catalog, previous))["cb_net"]
        # 仅改显示名不使旧确认失效，但说明摘要更新以提示阅读中的用户
        self.assertTrue(after.confirmed)
        self.assertEqual(after.basis, original.basis)
        self.assertNotEqual(after.digest, original.digest)
        self.assertIn("实付金额", _line_map(after)["in_paid"].text)

    def test_formula_change_invalidates_with_changed_from(self):
        analysis, catalog, previous = _confirmed_sales()
        old_digest = _by_caliber(explain(analysis, catalog, previous))["cb_net"].digest

        raw = analysis.to_json()
        raw["calibers"][0]["value"]["op"] = "add"
        mutated = Analysis.model_validate(raw)
        net = _by_caliber(explain(mutated, catalog, previous))["cb_net"]
        self.assertFalse(net.confirmed)
        self.assertNotEqual(net.digest, old_digest)
        formula = _line_map(net)["formula"]
        self.assertEqual(formula.changed_from, "实际支付金额 − 退款金额，各行相加")
        self.assertEqual(formula.text, "实际支付金额 + 退款金额，各行相加")
        issues = [x for x in caliber_issues(mutated, catalog) if x.caliber_id == "cb_net"]
        self.assertEqual(len(issues), 3)
        self.assertTrue(all(x.rule == "CALIBER_UNCONFIRMED" for x in issues))

    def test_field_mapping_change_invalidates_with_changed_from(self):
        analysis, catalog, previous = _confirmed_sales()
        raw = analysis.to_json()
        # 把三份计划的“实际支付金额”都换成订单表“应收金额”
        for plan in raw["plans"]:
            for link in plan["calibers"]:
                if link["caliber_id"] == "cb_net":
                    link["inputs"]["in_paid"] = {"at": "base", "field": "fd_o_due"}
        mutated = Analysis.model_validate(raw)
        net = _by_caliber(explain(mutated, catalog, previous))["cb_net"]
        self.assertFalse(net.confirmed)
        line = _line_map(net)["in_paid"]
        self.assertEqual(line.text, "订单表的“应收金额”")
        self.assertIn("支付表的“支付金额”", line.changed_from or "")

    def test_lookup_path_condition_period_and_grain_changes_invalidate(self):
        # 1. 关联路径：门店区域 → 客户区域
        analysis, catalog, previous = _confirmed_sales()
        raw = analysis.to_json()
        for plan in raw["plans"]:
            for lk in plan["lookups"]:
                if lk["id"] == "lk_region" and plan["base"]["table"] == "tb_orders":
                    lk["path"] = ["rl_order_customer", "rl_customer_city", "rl_city_region"]
        net = _by_caliber(explain(Analysis.model_validate(raw), catalog, previous))["cb_net"]
        self.assertFalse(net.confirmed)
        region_line = _line_map(net)["fd_g_name"]
        self.assertEqual(region_line.changed_from, "区域表的“区域”（经门店、城市关联）")
        self.assertEqual(region_line.text, "区域表的“区域”（经客户、城市关联）")

        # 2. 条件变更
        analysis, catalog, previous = _confirmed_sales()
        raw = analysis.to_json()
        for plan in raw["plans"]:
            for flt in plan["filters"]:
                if flt["id"] == "ft_valid":
                    flt["value"] = ["cancelled", "void"]
        net = _by_caliber(explain(Analysis.model_validate(raw), catalog, previous))["cb_net"]
        self.assertFalse(net.confirmed)
        cond_line = _line_map(net)["cn_valid"]
        self.assertEqual(cond_line.changed_from, "订单表的“状态”不是“cancelled”，空的保留")
        self.assertIn("void", cond_line.text)

        # 3. 归期字段变更
        analysis, catalog, previous = _confirmed_sales()
        raw = analysis.to_json()
        raw["plans"] = [raw["plans"][0]]
        raw["plans"][0]["filters"][1]["field"] = "fd_o_due"
        net = _by_caliber(explain(Analysis.model_validate(raw), catalog, previous))["cb_net"]
        self.assertFalse(net.confirmed)
        period_line = _line_map(net)["period"]
        self.assertEqual(period_line.changed_from, "订单表的“下单时间”")
        self.assertEqual(period_line.text, "订单表的“应收金额”")

        # 4. 粒度变更
        analysis, catalog, previous = _confirmed_sales()
        raw = analysis.to_json()
        raw["plans"] = [raw["plans"][0]]
        raw["plans"][0]["base"]["grain"] = ["fd_o_id", "fd_o_store"]
        net = _by_caliber(explain(Analysis.model_validate(raw), catalog, previous))["cb_net"]
        self.assertFalse(net.confirmed)
        row_line = _line_map(net)["row"]
        self.assertEqual(row_line.changed_from, "一张订单，用订单表的“订单号”认出每一行")
        self.assertIn("门店", row_line.text)

    def test_removing_condition_or_fixed_filter_invalidates(self):
        analysis, catalog, previous = _confirmed_sales()
        # 移除口径条件 cn_valid 后旧确认必须失效
        raw = analysis.to_json()
        raw["plans"] = [raw["plans"][0]]
        raw["calibers"][0]["conditions"] = []
        raw["plans"][0]["calibers"][0]["conditions"] = {}
        raw["plans"][0]["filters"] = [
            f for f in raw["plans"][0]["filters"] if f["id"] != "ft_valid"
        ]
        mutated = Analysis.model_validate(raw)
        net = _by_caliber(explain(mutated, catalog, previous))["cb_net"]
        self.assertFalse(net.confirmed)
        issues = caliber_issues(mutated, catalog)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].rule, "CALIBER_UNCONFIRMED")
        self.assertIn("cn_valid", issues[0].details["changed"])

        # 新增非口径固定筛选 → 确认 → 移除固定筛选 → 再次失效
        raw2 = analysis.to_json()
        raw2["plans"] = [raw2["plans"][0]]
        raw2["plans"][0]["filters"].append(
            {
                "id": "ft_channel",
                "at": "base",
                "field": "fd_o_channel",
                "op": "eq",
                "value": "online",
            }
        )
        with_filter = Analysis.model_validate(raw2)
        exp_with = _by_caliber(explain(with_filter, catalog))["cb_net"]
        confirmed_with = confirm(with_filter, exp_with, "cc_filter")
        self.assertTrue(_by_caliber(explain(confirmed_with, catalog))["cb_net"].confirmed)

        raw3 = confirmed_with.to_json()
        raw3["plans"][0]["filters"] = [
            f for f in raw3["plans"][0]["filters"] if f["id"] != "ft_channel"
        ]
        removed_filter = Analysis.model_validate(raw3)
        self.assertFalse(_by_caliber(explain(removed_filter, catalog))["cb_net"].confirmed)
        issues2 = caliber_issues(removed_filter, catalog)
        self.assertEqual(issues2[0].rule, "CALIBER_UNCONFIRMED")
        self.assertIn("filter:fd_o_channel", issues2[0].details["changed"])

    def test_divergent_plans_sharing_caliber_split_and_invalidate(self):
        analysis, catalog, previous = _confirmed_sales()
        raw = analysis.to_json()
        # 仅改 pl_trend 的实付映射，使 pl_sales 与 pl_trend 算法不一致
        raw["plans"][1]["calibers"][0]["inputs"]["in_paid"] = {
            "at": "base",
            "field": "fd_o_due",
        }
        mutated = Analysis.model_validate(raw)
        net_groups = [e for e in explain(mutated, catalog, previous) if e.caliber_id == "cb_net"]
        self.assertEqual(len(net_groups), 2)
        self.assertTrue(all(not e.confirmed for e in net_groups))
        # pl_sales 本身没变，但由于同一口径在另一份计划算法不同，三份计划均报 CALIBER_UNCONFIRMED
        net_issues = [x for x in caliber_issues(mutated, catalog) if x.caliber_id == "cb_net"]
        self.assertEqual(
            {x.plan_id for x in net_issues}, {"pl_sales", "pl_trend", "pl_order_detail"}
        )
        self.assertTrue(all(x.rule == "CALIBER_UNCONFIRMED" for x in net_issues))
        self.assertNotEqual(
            plan_basis(mutated, mutated.plans[0], "cb_net", catalog),
            plan_basis(mutated, mutated.plans[1], "cb_net", catalog),
        )


class CaliberMissingInputTests(SimpleTestCase):
    """缺少口径必需输入/条件/归期时明确产出缺失清单，不静默顶替且禁止确认。"""

    def test_missing_inputs_conditions_and_period(self):
        analysis, catalog, _ = _confirmed_sales()
        raw = analysis.to_json()
        raw["plans"] = [raw["plans"][0]]
        link = raw["plans"][0]["calibers"][0]
        del link["inputs"]["in_paid"]
        del link["conditions"]["cn_valid"]
        link["period"] = None
        mutated = Analysis.model_validate(raw)

        self.assertEqual(
            missing_items(mutated.calibers[0], mutated.plans[0].calibers[0]),
            ["实际支付金额", "不含已取消的订单", "下单时间"],
        )

        issues = caliber_issues(mutated, catalog)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].rule, "CALIBER_INPUT_MISSING")
        self.assertEqual(issues[0].plan_id, "pl_sales")
        self.assertEqual(issues[0].caliber_id, "cb_net")
        self.assertEqual(
            issues[0].details["missing"],
            ["实际支付金额", "不含已取消的订单", "下单时间"],
        )

        exp = _by_caliber(explain(mutated, catalog))["cb_net"]
        self.assertFalse(exp.confirmed)
        lines = _line_map(exp)
        self.assertEqual(lines["in_paid"].text, "（没有对应的数据）")
        self.assertEqual(lines["cn_valid"].text, "（没有对应的数据）")
        self.assertEqual(lines["period"].text, "（没有对应的数据）")

        # 缺失数据时拒绝确认
        with self.assertRaises(Problem) as caught:
            confirm(mutated, exp, "cc_fail")
        self.assertEqual(caught.exception.code, "CALIBER_INPUT_MISSING")
