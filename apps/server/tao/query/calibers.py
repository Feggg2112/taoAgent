"""口径的计算说明与指纹。

说明由服务端按将要执行的计划生成，不由模型撰写。确认时按项目存下指纹，之后任何一份计划换了
公式、字段、条件、粒度、关联路径或归期字段，对应项目的指纹就对不上，原来的确认失效。
只改样式、布局，或在允许范围内切换月份，指纹不变。

指纹只取计算依据本身：表、字段和关系的编号，运算和固定取值。显示名、节点编号、结构版本都不参与，
所以管理员改显示名只会改变说明的文字，不会让确认失效。
"""

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from tao.catalog.resolve import Catalog, RelationInfo
from tao.common.errors import Problem
from tao.definitions.analysis import (
    Analysis,
    Caliber,
    ConstTerm,
    FieldBinding,
    FieldFilter,
    InputTerm,
    MeasureBinding,
    OpTerm,
    Plan,
    PlanCaliber,
    RollupFilter,
    RowBinding,
    SearchFilter,
)
from tao.query.types import Explanation, ExplanationLine, PlanIssue

#: 上次确认时用户看到的说明，取自 ``caliber_confirmation.summary``：口径编号 → 逐项的 key、item、text
Previous = Mapping[str, Sequence[Mapping[str, str]]]

_LOST = "（没有对应的数据）"


def explain(
    analysis: Analysis, catalog: Catalog, previous: Previous | None = None
) -> list[Explanation]:
    """每条被计划引用的口径一份说明。

    ``basis`` 的键：``formula`` 公式和汇总方式；``row`` 每行代表什么；各输入和条件的编号；
    ``period`` 归期字段；以及分组或筛选用到的字段编号，值包含到达它的关联路径。
    归期字段和认出一行的列已经在 ``period``、``row`` 里，不再重复列出。
    同一口径在两份计划里的依据不同时，按计划分别列出并视为未确认。

    Args:
        previous: 各口径最近一次确认时的说明，用来给出 ``changed_from``。没有时只判断是否变化。
    """
    found: list[Explanation] = []
    for caliber in analysis.calibers:
        groups = _groups(analysis, caliber, catalog)
        old = {x["key"]: x["text"] for x in (previous or {}).get(caliber.id, ())}
        known = caliber.confirmed.basis if caliber.confirmed else {}
        for lines, plan_ids in groups:
            basis = {x.key: x.print for x in lines.values()}
            has_missing = any(x.print == _MISSING_PRINT for x in lines.values())
            found.append(
                Explanation(
                    caliber_id=caliber.id,
                    confirmed=not has_missing and len(groups) == 1 and _covered(basis, caliber),
                    digest=_digest(caliber, lines.values()),
                    basis=basis,
                    plan_ids=tuple(plan_ids),
                    lines=tuple(
                        ExplanationLine(
                            x.key,
                            x.item,
                            x.text,
                            old.get(x.key) if known and known.get(x.key) != x.print else None,
                        )
                        for x in lines.values()
                    ),
                )
            )
    return found


def caliber_issues(analysis: Analysis, catalog: Catalog) -> list[PlanIssue]:
    """未确认或依据已变的口径，规则 ``CALIBER_UNCONFIRMED``；缺少输入或条件的，规则 ``CALIBER_INPUT_MISSING``。

    逐份计划判断。某份计划多了一个分组字段时只影响它自己；同一项在两份计划里算法不同时，
    两份都不能执行，因为用户确认的是哪一种已经说不清。
    """
    issues: list[PlanIssue] = []
    split = {c.id for c in analysis.calibers if len(_groups(analysis, c, catalog)) > 1}
    for i, plan in enumerate(analysis.plans):
        for j, item in enumerate(plan.calibers):
            caliber = analysis.caliber(item.caliber_id)
            if caliber is None:
                continue
            path = f"plans.{i}.calibers.{j}"
            missing = missing_items(caliber, item)
            if missing:
                names = "、".join(f"“{x}”" for x in missing)
                message = f"数据源里缺少“{caliber.term}”需要的{names}"
                issues.append(
                    PlanIssue(
                        "CALIBER_INPUT_MISSING",
                        message,
                        plan.id,
                        caliber.id,
                        path,
                        {"missing": missing},
                    )
                )
                continue
            lines = _plan_lines(caliber, item, plan, catalog)
            basis = {x.key: x.print for x in lines}
            if caliber.id not in split and _covered(basis, caliber):
                continue
            known = caliber.confirmed.basis if caliber.confirmed else None
            changed = [x for x in lines if known is not None and known.get(x.key) != x.print]
            removed = (
                [k for k in known if _mandatory(k) and k not in basis] if known is not None else []
            )
            if known is None:
                message = f"“{caliber.term}”的口径尚未确认"
            elif changed or removed:
                names = "、".join(f"“{x.item}”" for x in changed)
                if names:
                    message = f"“{caliber.term}”的计算依据与确认时不同：{names}"
                else:
                    message = f"“{caliber.term}”的计算依据与确认时不同，部分条件或归期已移除"
            else:
                message = f"“{caliber.term}”在几份计划里的算法不一致，请先统一再确认"
            issues.append(
                PlanIssue(
                    "CALIBER_UNCONFIRMED",
                    message,
                    plan.id,
                    caliber.id,
                    path,
                    {"changed": [x.key for x in changed] + removed},
                )
            )
    return issues


def confirm(
    analysis: Analysis,
    explanation: Explanation,
    confirmation_id: str,
    clarification_ids: Sequence[str] = (),
) -> Analysis:
    """把一次确认写回口径，返回新的分析定义，不改传入的对象。

    调用方先核对用户提交的摘要与 ``explanation.digest`` 相同，再写确认记录和草稿。
    """
    if any(v == _MISSING_PRINT for v in explanation.basis.values()):
        raise Problem("CALIBER_INPUT_MISSING", "口径缺少必要的数据，补齐后才能确认")
    raw = analysis.to_json()
    target = next((x for x in raw["calibers"] if x["id"] == explanation.caliber_id), None)
    if target is None:
        raise Problem("STATE_CONFLICT", "要确认的口径已经不在草稿里，请重新查看")
    target["confirmed"] = {
        "confirmation_id": confirmation_id,
        "clarification_ids": list(clarification_ids),
        "basis": dict(explanation.basis),
    }
    return Analysis.model_validate(raw)


def summary(explanation: Explanation) -> list[dict[str, str]]:
    """用户当时看到的说明，存进 ``caliber_confirmation.summary``，之后作为 ``previous`` 传回。"""
    return [{"key": x.key, "item": x.item, "text": x.text} for x in explanation.lines]


def plan_basis(analysis: Analysis, plan: Plan, caliber_id: str, catalog: Catalog) -> dict[str, str]:
    """某份计划里一条口径的计算依据指纹，用来判断两份计划是不是同一种算法。"""
    caliber = analysis.caliber(caliber_id)
    item = next((x for x in plan.calibers if x.caliber_id == caliber_id), None)
    if caliber is None or item is None:
        return {}
    return {x.key: x.print for x in _plan_lines(caliber, item, plan, catalog)}


def missing_items(caliber: Caliber, item: PlanCaliber) -> list[str]:
    """口径里没有对应数据的输入、条件和归期，用业务说法列出。"""
    out = [x.meaning for x in caliber.inputs if x.id not in item.inputs]
    out += [x.meaning for x in caliber.conditions if x.id not in item.conditions]
    if caliber.period_by and item.period is None:
        out.append(caliber.period_by)
    return out


# ---------------------------------------------------------------- 指纹
@dataclass(frozen=True, slots=True)
class _Line:
    """说明的一项和它的指纹。"""

    key: str
    item: str
    text: str
    print: str


def _hash(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


#: 缺失项的固定指纹，用于识别未补齐的输入、条件或归期
_MISSING_PRINT = _hash(["missing"])


def _mandatory(key: str) -> bool:
    """不可静默移除的计算依据键：公式、粒度、归期、口径输入/条件以及计划固定筛选。"""
    return key in ("formula", "row", "period") or key.startswith(("in_", "cn_", "filter:"))


def _digest(caliber: Caliber, lines: Iterable[_Line]) -> str:
    """整份说明的摘要。文字变了也算变，用户阅读期间换了显示名同样要重新看一遍。"""
    seen = [caliber.term, caliber.statement, [[x.key, x.item, x.text, x.print] for x in lines]]
    return _hash(seen)[:16]


def _covered(basis: Mapping[str, str], caliber: Caliber) -> bool:
    """每一项都与确认时相同，且确认时的公式、输入、条件、归期和固定筛选不能被移除。

    确认过而现在不再用到的分组或参数筛选字段不影响结论。
    """
    known = caliber.confirmed.basis if caliber.confirmed else {}
    if not basis or not all(known.get(k) == v for k, v in basis.items()):
        return False
    return all(k in basis for k in known if _mandatory(k))


def _groups(
    analysis: Analysis, caliber: Caliber, catalog: Catalog
) -> list[tuple[dict[str, _Line], list[str]]]:
    """把用到这条口径的计划按依据是否相容分组，正常情况下只有一组。

    只比较共同的分组/参数筛选字段（一份计划按区域分组、另一份没有分组不算冲突），
    但两份计划的必选依据（公式、输入、条件、归期、固定筛选）集合必须一致。
    """
    groups: list[tuple[dict[str, _Line], list[str]]] = []
    for plan in analysis.plans:
        item = next((x for x in plan.calibers if x.caliber_id == caliber.id), None)
        if item is None:
            continue
        lines = {x.key: x for x in _plan_lines(caliber, item, plan, catalog)}
        mine_req = {k for k in lines if _mandatory(k)}
        for merged, plan_ids in groups:
            merged_req = {k for k in merged if _mandatory(k)}
            if mine_req == merged_req and all(
                k not in merged or merged[k].print == x.print for k, x in lines.items()
            ):
                for key, line in lines.items():
                    merged.setdefault(key, line)
                plan_ids.append(plan.id)
                break
        else:
            groups.append((lines, [plan.id]))
    return groups


def _number(text: str | None) -> str | None:
    """``0`` 与 ``0.00`` 是同一个取值，不应让确认失效。"""
    if text is None:
        return None
    value = Decimal(text)
    return format(value.normalize(), "f") if value else "0"


def _operand(op: str, value: Any) -> Any:
    """一组值与书写顺序无关。"""
    if op in ("in", "not_in") and isinstance(value, list):
        return sorted(value, key=lambda x: (type(x).__name__, str(x)))
    return value


def _term(term: Any) -> Any:
    if isinstance(term, InputTerm):
        return {"input": term.input}
    if isinstance(term, ConstTerm):
        return {"const": _number(term.const)}
    return {"op": term.op, "args": [_term(x) for x in term.args]}


def _plan_lines(caliber: Caliber, item: PlanCaliber, plan: Plan, catalog: Catalog) -> list[_Line]:
    """一条口径在一份计划里的全部依据，顺序就是给用户看的顺序。"""
    words = _Words(catalog, plan)
    filters = {x.id: x for x in plan.filters}
    lines = [
        _Line(
            "formula",
            "计算方式",
            words.formula(caliber),
            _hash([_term(caliber.value), caliber.aggregate]),
        )
    ]

    rollups = {m.id: (r, m) for r in plan.rollups for m in r.measures}
    for need in caliber.inputs:
        binding = item.inputs.get(need.id)
        missing = _number(need.when_missing)
        basis: list[Any] = ["missing"]
        text = _LOST
        if isinstance(binding, RowBinding):
            basis, text = ["each_row", plan.base.table, missing], f"{words.base}每一行记 1"
        elif isinstance(binding, FieldBinding) and words.known(binding.at):
            empty = _number(binding.empty_as)
            basis = ["field", *words.spot(binding.at), binding.field, empty, missing]
            text = words.place(binding.at, binding.field)
            if missing is not None and binding.at != "base":
                text += f"，没有记录按 {missing}"
            if empty is not None:
                text += f"，空的按 {empty} 计算"
        elif isinstance(binding, MeasureBinding) and binding.ref in rollups:
            rollup, measure = rollups[binding.ref]
            kept = [[x.field, x.op, _operand(x.op, x.value)] for x in rollup.filters]
            basis = ["rollup", rollup.table, rollup.path, sorted(kept, key=_hash)]
            basis += [measure.agg, measure.field, missing]
            text = words.rollup(rollup.table, rollup.path, rollup.filters, measure)
            if missing is not None:
                text += f"，没有记录按 {missing}"
        lines.append(_Line(need.id, need.meaning, text, _hash(basis)))

    for need in caliber.conditions:
        target = filters.get(item.conditions.get(need.id, ""))
        if isinstance(target, FieldFilter) and target.param is None and words.known(target.at):
            basis = [*words.spot(target.at), target.field, target.op]
            basis.append(_operand(target.op, target.value))
            text = f"{words.place(target.at, target.field)}{_condition(target.op, target.value)}"
        else:
            basis, text = ["missing"], _LOST
        lines.append(_Line(need.id, need.meaning, text, _hash(basis)))

    period = filters.get(item.period or "")
    period_spot = None
    if isinstance(period, FieldFilter) and period.op == "in_window" and words.known(period.at):
        period_spot = (words.spot(period.at), period.field)
        text = words.place(period.at, period.field)
        lines.append(_Line("period", "归期", text, _hash([*period_spot[0], period.field])))
    elif caliber.period_by:
        lines.append(_Line("period", "归期", _LOST, _hash(["missing"])))

    grain = [words.field(x) for x in plan.base.grain]
    text = f"{words.row}，用{words.base}的{'、'.join(grain)}认出每一行"
    lines.append(
        _Line("row", "每行代表什么", text, _hash([plan.base.table, sorted(plan.base.grain)]))
    )
    lines += _used_fields(plan, item, words, period_spot)
    return lines


def _used_fields(plan: Plan, item: PlanCaliber, words: "_Words", period: Any) -> list[_Line]:
    """分组和筛选用到的字段。

    由页面提供取值的筛选只记字段和路径（键为字段编号）；固定的筛选会改变计算范围，
    单独记在 ``filter:<字段编号>`` 下并连同取值一起参与指纹，移除时必须让确认失效。
    """
    uses: dict[str, tuple[str, dict[str, tuple[Any, str]]]] = {}

    def use(at: str, field: str, fixed: FieldFilter | None = None) -> None:
        if not words.known(at):
            return
        spot = words.spot(at)
        if fixed is None and (
            (spot, field) == period or (at == "base" and field in plan.base.grain)
        ):
            return
        basis: list[Any] = [*spot, field]
        text = words.place(at, field)
        key = field
        if fixed is not None:
            basis += [fixed.op, _operand(fixed.op, fixed.value)]
            text += _condition(fixed.op, fixed.value)
            key = f"filter:{field}"
        _, bucket = uses.setdefault(key, (words.name(field), {}))
        bucket[_hash(basis)] = (basis, text)

    named = set(item.conditions.values())
    for dimension in plan.dimensions:
        use(dimension.at, dimension.field)
    for one in plan.filters:
        if isinstance(one, SearchFilter):
            for target in one.targets:
                use(target.at, target.field)
        elif one.id not in named:
            use(one.at, one.field, one if one.param is None else None)
    lines = []
    for key, (label, found) in uses.items():
        ordered = [found[k] for k in sorted(found)]
        text = "；".join(x[1] for x in ordered)
        lines.append(_Line(key, label, text, _hash([x[0] for x in ordered])))
    return lines


# ---------------------------------------------------------------- 文字
_SIGNS = {"add": " + ", "sub": " − ", "mul": " × ", "div": " ÷ "}
_COMPARE = {
    "eq": " 等于 ",
    "ne": " 不等于 ",
    "gt": " 大于 ",
    "ge": " 不小于 ",
    "lt": " 小于 ",
    "le": " 不大于 ",
}
_AGGREGATES = {
    "sum": "各行相加",
    "avg": "各行取平均",
    "min": "取最小的一行",
    "max": "取最大的一行",
    "count_distinct": "去掉重复后计数",
    "ratio": "分子和分母分别汇总后再相除，分母为 0 时没有结果",
}
_MEASURES = {"sum": "合计", "count_rows": "计数", "min": "取最小", "max": "取最大"}


def _values(value: Any) -> str:
    items = value if isinstance(value, list) else [value]
    names = {True: "是", False: "否"}
    return "、".join(f"“{names[x] if isinstance(x, bool) else x}”" for x in items)


def _condition(op: str, value: Any) -> str:
    """接在字段名后面的条件说法。"""
    if op in ("eq", "in"):
        return f"为{_values(value)}"
    if op in ("ne", "not_in"):
        # 只有 not_in 保留空值行，两者的结果不同，说明里要写清
        return f"不是{_values(value)}，空的{'保留' if op == 'not_in' else '不算'}"
    if op == "between":
        return f"在{_values(value[0])}到{_values(value[1])}之间"
    if op in ("is_null", "not_null"):
        return "为空" if op == "is_null" else "不为空"
    return f"{_COMPARE[op].strip()}{_values(value)}"


class _Words:
    """用目录的显示名说明计划里的位置。没有开放的表和字段一律说“不可用”，不透露名称。"""

    def __init__(self, catalog: Catalog, plan: Plan) -> None:
        self.catalog = catalog
        self.plan = plan
        self.lookups = {x.id: x for x in plan.lookups}
        table = self._open_table(plan.base.table)
        self.base = self.table(plan.base.table)
        self.row = (table.row_meaning or f"一条{table.display_name}") if table else "一行"

    def _open_table(self, table_id: str) -> Any:
        table = self.catalog.tables.get(table_id)
        return table if table and table.is_open else None

    def table(self, table_id: str) -> str:
        found = self._open_table(table_id)
        if not found:
            return "不可用的表"
        name = found.display_name
        return name if name.endswith("表") else f"{name}表"

    def name(self, field_id: str) -> str:
        found = self.catalog.field(field_id)
        usable = found and found.is_open and self._open_table(found.table_id)
        return found.display_name if found and usable else "不可用的字段"

    def field(self, field_id: str) -> str:
        return f"“{self.name(field_id)}”"

    def known(self, at: str) -> bool:
        return at == "base" or at in self.lookups

    def spot(self, at: str) -> tuple[str, list[str]]:
        """取值位置的依据：哪张表、沿哪些关系到达。不含节点编号，重新编号不影响指纹。"""
        if at == "base":
            return self.plan.base.table, []
        lookup = self.lookups[at]
        return lookup.table, list(lookup.path)

    def place(self, at: str, field_id: str) -> str:
        table, path = self.spot(at)
        text = f"{self.table(table)}的{self.field(field_id)}"
        via = self.via(path)
        return f"{text}（经{via}关联）" if via else text

    def via(self, path: Sequence[str]) -> str:
        """经过哪些表，例如“门店、城市”。只有一步且没有歧义时不必说明。"""
        steps = []
        for i, relation_id in enumerate(path):
            relation = self.catalog.relations.get(relation_id)
            if relation is None:
                return "不可用的关系"
            column = self._twin_column(relation)
            if i < len(path) - 1 or column:
                target = self._open_table(relation.to_table)
                steps.append((target.display_name if target else "不可用的表") + column)
        return "、".join(steps)

    def _twin_column(self, relation: RelationInfo) -> str:
        """两张表之间不止一条关系时，例如发货城市和收货城市，要指明按哪一列关联。"""
        ends = (relation.from_table, relation.to_table)
        twins = [
            x
            for x in self.catalog.relations.values()
            if (x.from_table, x.to_table) == ends and x.decision == "confirmed"
        ]
        if len(twins) < 2:
            return ""
        return "（按" + "、".join(self.field(a) for a, _ in relation.pairs) + "）"

    def rollup(
        self, table_id: str, path: Sequence[str], filters: Sequence[RollupFilter], measure: Any
    ) -> str:
        """例如：支付表的“支付金额”，只算“支付状态”为“success”的，按订单合计。"""
        text = self.table(table_id)
        if measure.field:
            text += f"的{self.field(measure.field)}"
        # 终点就是基表，途中经过别的表时才需要说明
        via = self.via(path)
        if via:
            text += f"（经{via}关联）"
        for one in filters:
            text += f"，只算{self.field(one.field)}{_condition(one.op, one.value)}的"
        base = self._open_table(self.plan.base.table)
        unit = base.display_name.removesuffix("表") if base else "每行"
        return f"{text}，按{unit or '每行'}{_MEASURES[measure.agg]}"

    def formula(self, caliber: Caliber) -> str:
        names = {x.id: x.meaning for x in caliber.inputs}
        return f"{_formula(caliber.value, names)}，{_AGGREGATES[caliber.aggregate]}"


def _formula(term: Any, names: Mapping[str, str], nested: bool = False) -> str:
    """把公式写成一句话。嵌套的加减乘除带括号，不依赖读者记得运算顺序。"""
    if isinstance(term, InputTerm):
        return names.get(term.input, "没有说明的输入")
    if isinstance(term, ConstTerm):
        return _number(term.const) or "0"
    assert isinstance(term, OpTerm)
    parts = [_formula(x, names, True) for x in term.args]
    if term.op in _SIGNS:
        text = _SIGNS[term.op].join(parts)
        return f"（{text}）" if nested else text
    if term.op in _COMPARE:
        return _COMPARE[term.op].join(parts)
    if term.op == "coalesce":
        return f"（{'，为空时取 '.join(parts)}）"
    return f"（{parts[0]} 时取 {parts[1]}，否则取 {parts[2]}）"
