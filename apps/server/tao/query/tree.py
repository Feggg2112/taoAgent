"""计算树：把口径、计划和参数合成一份与引擎无关的说明，主查询、基准和服务端计算都只看它。

表名、列名、类型和单位全部取自目录快照。金额按目录登记的单位换算，同一公式里先统一到最小的存储单位；
口径里写的常数、``when_missing``、``empty_as`` 和条件里的金额都按主单位（元）理解。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import ROUND_DOWN, Context, Decimal, localcontext
from typing import TYPE_CHECKING, Any, Literal
from zoneinfo import ZoneInfo

from tao.catalog.resolve import Catalog, FieldInfo, TableInfo
from tao.definitions.analysis import (
    Analysis,
    Caliber,
    CaliberMetric,
    ConstTerm,
    FieldBinding,
    FieldColumn,
    InputTerm,
    MeasureBinding,
    Plan,
    SearchFilter,
    Term,
)
from tao.query.types import ColumnInfo

if TYPE_CHECKING:
    from tao.query.compiled import ResolvedParams, RowLimit

NUMERIC = ("integer", "decimal")
TEMPORAL = ("date", "datetime")
COMPARE = ("eq", "ne", "gt", "ge", "lt", "le")
#: 每行相除的商统一保留的小数位，多余的截去。各库除法的位数不同，只有写死才能逐行比较
QUOTIENT_DIGITS = 12
#: 服务端计算用的精度，足够放下四库最宽的十进制合计，不会悄悄舍入
EXACT = Context(prec=120)

UNAVAILABLE = "计划引用了不可用的字段"


class RuleViolation(Exception):
    """计划违反一条业务规则。``rule`` 是《校验与拒绝位置》里的规则代码。"""

    def __init__(self, rule: str, message: str) -> None:
        self.rule = rule
        self.message = message
        super().__init__(f"{rule}: {message}")


# ---------------------------------------------------------------- 取值与公式
@dataclass(frozen=True, slots=True)
class FieldAt:
    """某个位置上的一列。``at`` 为 ``base``、关联编号，或预汇总内部的 ``fact``。"""

    at: str
    field: FieldInfo


@dataclass(frozen=True, slots=True)
class Leaf:
    """公式里的一项输入。

    ``missing`` 是没有关联记录时取的值，``empty`` 是单元格为空时取的值，都已换成存储单位。
    两者都没有给时结果为空，该行不计入合计。
    """

    kind: Literal["field", "measure", "row"]
    type: str
    unit: str | None
    exponent: int
    column: FieldAt | None = None
    measure: str | None = None
    missing: Decimal | None = None
    empty: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Const:
    """公式里的常数。没有单位，参与加减和比较时按对方的单位换算。"""

    value: Decimal | None
    type: str = "decimal"
    unit: str | None = None
    exponent: int = 0


@dataclass(frozen=True, slots=True)
class Op:
    """一次运算。``unit`` 和 ``exponent`` 是结果的单位。"""

    op: str
    args: tuple[Node, ...]
    unit: str | None
    exponent: int
    type: str = "decimal"


Node = Leaf | Const | Op


def leaves(node: Node) -> Iterator[Leaf]:
    """公式用到的全部输入，可能重复。"""
    if isinstance(node, Leaf):
        yield node
    elif isinstance(node, Op):
        for arg in node.args:
            yield from leaves(arg)


def quotient(a: Decimal, b: Decimal) -> Decimal | None:
    """每行相除：除数为 0 得空值，商截到固定位数。"""
    if b == 0:
        return None
    with localcontext(EXACT):
        return (a / b).quantize(Decimal(1).scaleb(-QUOTIENT_DIGITS), rounding=ROUND_DOWN)


def apply_op(op: str, args: Sequence[Any]) -> Any:
    """服务端用十进制执行一次运算，空值规则与协议一致：任一项为空则结果为空，``coalesce`` 除外。

    ``if`` 只看条件和被选中的那一支。条件里有空值时无法判断，结果为空。
    """
    if op == "coalesce":
        return next((a for a in args if a is not None), None)
    if op == "if":
        return None if args[0] is None else args[1] if args[0] else args[2]
    if any(a is None for a in args):
        return None
    with localcontext(EXACT):
        if op == "add":
            return sum(args, Decimal(0))
        if op == "mul":
            out = Decimal(1)
            for arg in args:
                out *= arg
            return out
        a, b = args
        if op == "sub":
            return a - b
        if op == "div":
            return quotient(a, b)
        return {"eq": a == b, "ne": a != b, "gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b}[
            op
        ]


def evaluate(node: Node, values: Mapping[Leaf, Any]) -> Any:
    """按每项输入的取值算出一行的值，用于基准。"""
    if isinstance(node, Leaf):
        return values[node]
    if isinstance(node, Const):
        return node.value
    return apply_op(node.op, [evaluate(a, values) for a in node.args])


def _shift(value: Decimal, power: int) -> Decimal:
    return value.scaleb(power, EXACT)


def _rescale(node: Node, unit: str | None, exponent: int) -> Node:
    """把一项换算到更小的存储单位。常数直接改值，其余乘以 10 的幂，不会产生小数误差。"""
    if isinstance(node, Const):
        value = None if node.value is None else _shift(node.value, -exponent)
        return Const(value, unit=unit, exponent=exponent)
    power = node.exponent - exponent
    if power == 0:
        return node
    return Op("mul", (node, Const(Decimal(10) ** power)), unit, exponent)


def _align(args: Sequence[Node]) -> tuple[list[Node], str | None, int]:
    """加减、比较和取舍的各项必须是同一种单位，存储单位不同时先换算。"""
    known = [a for a in args if not isinstance(a, Const)]
    units = {a.unit for a in known}
    if len(units) > 1:
        raise RuleViolation("UNIT_MISMATCH", "同一公式的各项单位不同，或有的没有登记单位")
    unit = units.pop() if units else None
    exponent = min((a.exponent for a in known), default=0)
    return [_rescale(a, unit, exponent) for a in args], unit, exponent


def combine(op: str, args: Sequence[Node]) -> Node:
    """组成一次运算并推出结果的单位。全是常数时直接算出来。"""
    if any(a.type not in NUMERIC for a in args if not (isinstance(a, Op) and a.op in COMPARE)):
        raise RuleViolation("AGG_UNSUPPORTED", "公式里只能使用数字列")
    if all(isinstance(a, Const) for a in args):
        value = apply_op(op, [a.value for a in args])  # type: ignore[union-attr]
        return Const(value) if op not in COMPARE else Op(op, tuple(args), None, 0)
    if op == "if":
        branches, unit, exponent = _align(args[1:])
        return Op("if", (args[0], *branches), unit, exponent)
    if op == "mul":
        priced = [a for a in args if a.unit]
        if len(priced) > 1:
            raise RuleViolation("UNIT_MISMATCH", "两个金额不能相乘")
        return Op(
            "mul", tuple(args), priced[0].unit if priced else None, sum(a.exponent for a in args)
        )
    if op == "div":
        a, b = args
        if b.unit and a.unit != b.unit:
            raise RuleViolation("UNIT_MISMATCH", "相除的两项单位不同，或有的没有登记单位")
        return Op("div", (a, b), None if b.unit else a.unit, a.exponent - b.exponent)
    aligned, unit, exponent = _align(args)
    if op in COMPARE:
        return Op(op, tuple(aligned), None, 0)
    return Op(op, tuple(aligned), unit, exponent)


# ---------------------------------------------------------------- 计划的各部分
@dataclass(frozen=True, slots=True)
class Step:
    """沿一条关系走一步，从多的一侧到一的一侧。``pairs`` 只给主查询用，基准另按业务键取列。"""

    relation_id: str
    left: TableInfo
    right: TableInfo
    pairs: tuple[tuple[FieldInfo, FieldInfo], ...]


@dataclass(frozen=True, slots=True)
class Lookup:
    """多对一的关联，终点是 ``table``。"""

    id: str
    table: TableInfo
    steps: tuple[Step, ...]


@dataclass(frozen=True, slots=True)
class Cond:
    """对一列的条件。``values`` 已换成存储单位和该列的时间含义，``never`` 表示不可能成立。"""

    op: str
    column: FieldAt
    values: tuple[Any, ...] = ()


@dataclass(frozen=True, slots=True)
class SearchCond:
    """检索：任意一列命中即可。"""

    columns: tuple[FieldAt, ...]
    text: str
    contains: bool


@dataclass(frozen=True, slots=True)
class Measure:
    """预汇总的一个值。``when_missing`` 是没有关联记录时明细里显示的值。"""

    id: str
    agg: str
    field: FieldInfo | None
    when_missing: Decimal | None


@dataclass(frozen=True, slots=True)
class Rollup:
    """先汇总到基表粒度的事实表。``steps`` 的终点是基表。"""

    id: str
    table: TableInfo
    steps: tuple[Step, ...]
    filters: tuple[Cond, ...]
    measures: tuple[Measure, ...]


@dataclass(frozen=True, slots=True)
class Dim:
    """分组字段。"""

    id: str
    column: FieldAt
    bucket: str | None


@dataclass(frozen=True, slots=True)
class Metric:
    """一个指标。``agg`` 为 ``ratio`` 时 ``value`` 是分子、``under`` 是分母；``count_rows`` 没有公式。"""

    id: str
    label: str
    agg: str
    value: Node | None = None
    under: Node | None = None


@dataclass(frozen=True, slots=True)
class Column:
    """明细的一列：直接取自字段，或由公式算出。"""

    id: str
    label: str
    column: FieldAt | None = None
    value: Node | None = None

    @property
    def type(self) -> str:
        """取值的类型。"""
        return self.column.field.data_type if self.column else self.value.type  # type: ignore[union-attr]


@dataclass(frozen=True, slots=True)
class Output:
    """对外的一列，``source`` 是对应的分组、指标或明细列的编号。"""

    source: str
    type: str
    info: ColumnInfo


@dataclass(frozen=True, slots=True)
class Tree:
    """一份计划的全部计算步骤。适配器不能增减，也看不到口径文字。"""

    catalog: Catalog
    plan: Plan
    base: TableInfo
    grain: tuple[FieldInfo, ...]
    lookups: Mapping[str, Lookup]
    rollups: tuple[Rollup, ...]
    filters: tuple[Cond | SearchCond, ...]
    dims: tuple[Dim, ...]
    metrics: tuple[Metric, ...]
    columns: tuple[Column, ...]
    outputs: tuple[Output, ...]
    #: 归期字段，用来取“数据截至”
    period: FieldAt | None

    def measure(self, measure_id: str) -> tuple[Rollup, Measure]:
        """按编号找到预汇总和其中的值。"""
        return next((r, m) for r in self.rollups for m in r.measures if m.id == measure_id)

    def rollups_for(self, nodes: Sequence[Node]) -> tuple[Rollup, ...]:
        """公式实际用到的预汇总。没有用到的不查询。"""
        used = {leaf.measure for n in nodes for leaf in leaves(n) if leaf.measure}
        return tuple(r for r in self.rollups if any(m.id in used for m in r.measures))

    def window(self, column: FieldAt) -> tuple[datetime, datetime] | None:
        """该列上时间范围条件的边界，没有限制返回 ``None``。"""
        for cond in self.filters:
            if isinstance(cond, Cond) and cond.op == "in_window" and cond.column == column:
                return cond.values[0], cond.values[1]
        return None


# ---------------------------------------------------------------- 从计划生成
def to_utc(moment: datetime, timezone: str) -> datetime:
    """业务时区的本地时间换成 UTC，结果不带偏移。"""
    aware = moment.replace(tzinfo=ZoneInfo(timezone))
    return (aware - aware.utcoffset()).replace(tzinfo=None)  # type: ignore[operator]


def to_local(moment: datetime, timezone: str) -> datetime:
    """UTC 换成业务时区的本地时间，结果不带偏移。"""
    offset = moment.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(timezone)).utcoffset()
    return moment + offset  # type: ignore[operator]


def coerce(field: FieldInfo, value: Any, timezone: str) -> Any:
    """把定义里的取值转成与该列可比较的值。金额按主单位书写，时间按业务时区书写。"""
    kind = field.data_type
    wrong = RuleViolation("TYPE_MISMATCH", f"“{field.display_name}”的条件取值与字段类型不符")
    try:
        if kind == "text" and not isinstance(value, bool):
            return str(value)
        if kind == "boolean" and isinstance(value, bool):
            return value
        if kind in NUMERIC and not isinstance(value, bool):
            number = _shift(Decimal(str(value)), -(field.unit_exponent or 0))
            if not number.is_finite():
                raise wrong
            return int(number) if number == number.to_integral_value() else number
        if kind == "date" and isinstance(value, str):
            return date.fromisoformat(value)
        if kind == "datetime" and isinstance(value, str):
            moment = datetime.fromisoformat(value)
            if moment.tzinfo is None:
                return to_utc(moment, timezone) if field.time_basis in ("utc", "offset") else moment
    except (ValueError, ArithmeticError):
        raise wrong from None
    raise wrong


def _window(field: FieldInfo, bounds: tuple[datetime, datetime], timezone: str) -> tuple[Any, Any]:
    if field.data_type == "date":
        return bounds[0].date(), bounds[1].date()
    if field.data_type != "datetime":
        raise RuleViolation("TYPE_MISMATCH", f"“{field.display_name}”不是日期，不能按时间范围筛选")
    if field.time_basis in ("utc", "offset"):
        return to_utc(bounds[0], timezone), to_utc(bounds[1], timezone)
    return bounds


class _Builder:
    """逐项解析计划。引用不到的内容一律按“不可用”拒绝，不区分不存在和未开放。"""

    def __init__(self, analysis: Analysis, plan: Plan, catalog: Catalog, bound: Mapping[str, Any]):
        self.analysis, self.plan, self.catalog, self.bound = analysis, plan, catalog, bound
        self.zone = catalog.timezone
        if plan.source.source_id != catalog.source_ref:
            raise RuleViolation("CROSS_SOURCE", "一次只能使用一个数据源")
        self.base = self.table(plan.base.table)
        if plan.mode == "detail" and not self.base.allow_detail:
            raise RuleViolation("ACCESS_REVOKED", "该表没有开放逐行明细权限")
        self.lookups = {
            x.id: Lookup(x.id, self.table(x.table), self.steps(x.path, self.base.id, x.table))
            for x in plan.lookups
        }
        self.rollups = tuple(self.rollup(x) for x in plan.rollups)

    def table(self, table_id: str) -> TableInfo:
        found = self.catalog.tables.get(table_id)
        if found is None or not found.is_open:
            raise RuleViolation("FIELD_UNAVAILABLE", UNAVAILABLE)
        return found

    def field(self, table: TableInfo, field_id: str) -> FieldInfo:
        found = table.fields.get(field_id)
        if found is None or not found.is_open:
            raise RuleViolation("FIELD_UNAVAILABLE", UNAVAILABLE)
        return found

    def at(self, at: str, field_id: str) -> FieldAt:
        if at != "base" and at not in self.lookups:
            raise RuleViolation("FIELD_UNAVAILABLE", UNAVAILABLE)
        table = self.base if at == "base" else self.lookups[at].table
        return FieldAt(at, self.field(table, field_id))

    def steps(
        self, path: Sequence[str], start_table_id: str, end_table_id: str
    ) -> tuple[Step, ...]:
        out: list[Step] = []
        cur = start_table_id
        for relation_id in path:
            relation = self.catalog.relations.get(relation_id)
            if relation is None or relation.decision != "confirmed":
                raise RuleViolation("RELATION_UNCONFIRMED", "计划用到的关系尚未确认")
            if relation.cardinality not in ("many_to_one", "one_to_one"):
                raise RuleViolation("RELATION_DIRECTION", "关系方向不对，会放大行数")
            if relation.from_table != cur:
                if relation.to_table == cur:
                    raise RuleViolation("RELATION_DIRECTION", "关系方向反了，会放大行数")
                raise RuleViolation("RELATION_DIRECTION", "关系路径没有首尾相连")
            left = self.catalog.tables.get(relation.from_table)
            right = self.catalog.tables.get(relation.to_table)
            if left is None or right is None or not left.is_open or not right.is_open:
                raise RuleViolation("RELATION_UNCONFIRMED", "计划用到的关系键列没有开放")
            pairs: list[tuple[FieldInfo, FieldInfo]] = []
            for a, b in relation.pairs:
                fa, fb = left.fields.get(a), right.fields.get(b)
                if fa is None or fb is None or not fa.is_open or not fb.is_open:
                    raise RuleViolation("RELATION_UNCONFIRMED", "计划用到的关系键列没有开放")
                pairs.append((fa, fb))
            out.append(Step(relation_id, left, right, tuple(pairs)))
            cur = relation.to_table
        if cur != end_table_id:
            raise RuleViolation("RELATION_DIRECTION", "关系路径的终点与目标表不一致")
        return tuple(out)

    def rollup(self, raw: Any) -> Rollup:
        table = self.table(raw.table)
        filters = tuple(
            self.condition(FieldAt("fact", self.field(table, f.field)), f.op, f.value)
            for f in raw.filters
        )
        measures = tuple(
            Measure(m.id, m.agg, self.field(table, m.field) if m.field else None, self.missing(m))
            for m in raw.measures
        )
        return Rollup(
            raw.id, table, self.steps(raw.path, table.id, self.base.id), filters, measures
        )

    def missing(self, measure: Any) -> Decimal | None:
        """没有关联记录时取口径里写的值，主单位。计数没有写时就是 0。"""
        for link in self.plan.calibers:
            caliber = self.analysis.caliber(link.caliber_id)
            for item in caliber.inputs if caliber else ():
                binding = link.inputs.get(item.id)
                if (
                    isinstance(binding, MeasureBinding)
                    and binding.ref == measure.id
                    and item.when_missing is not None
                ):
                    return Decimal(item.when_missing)
        return Decimal(0) if measure.agg == "count_rows" else None

    # ------------------------------------------------------------ 条件
    def condition(self, column: FieldAt, op: str, value: Any) -> Cond:
        if column.field.data_type == "other":
            raise RuleViolation(
                "ENGINE_UNSUPPORTED", f"“{column.field.display_name}”的类型不能用于分析"
            )
        if op in ("is_null", "not_null"):
            return Cond(op, column)
        raw = value if isinstance(value, list) else [value]
        return Cond(op, column, tuple(coerce(column.field, v, self.zone) for v in raw))

    def member(self, column: FieldAt, op: str, items: Sequence[str]) -> Cond:
        """成员参数总是一组文本。转不成该列类型的取值不可能命中，直接去掉。"""
        values = []
        for item in items:
            raw: Any = item
            if column.field.data_type == "boolean" and isinstance(item, str):
                lowered = item.lower()
                if lowered in ("true", "false"):
                    raw = lowered == "true"
            try:
                values.append(coerce(column.field, raw, self.zone))
            except RuleViolation:
                continue
        return Cond({"eq": "in", "ne": "not_in"}.get(op, op), column, tuple(values))

    def filters(self) -> tuple[Cond | SearchCond, ...]:
        out: list[Cond | SearchCond] = []
        for item in self.plan.filters:
            if isinstance(item, SearchFilter):
                text = self.bound.get(item.param)
                columns = tuple(self.at(t.at, t.field) for t in item.targets)
                for col in columns:
                    if col.field.data_type == "other":
                        raise RuleViolation(
                            "ENGINE_UNSUPPORTED", f"“{col.field.display_name}”的类型不能用于分析"
                        )
                if text is not None:
                    out.append(SearchCond(columns, text, item.match == "contains"))
                continue
            column = self.at(item.at, item.field)
            if column.field.data_type == "other":
                raise RuleViolation(
                    "ENGINE_UNSUPPORTED", f"“{column.field.display_name}”的类型不能用于分析"
                )
            if item.param is None:
                out.append(self.condition(column, item.op, item.value))
                continue
            given = self.bound.get(item.param)
            if given is None:
                continue
            if item.op == "in_window":
                out.append(Cond("in_window", column, _window(column.field, given, self.zone)))
            else:
                out.append(self.member(column, item.op, given))
        return tuple(out)

    # ------------------------------------------------------------ 公式
    def leaf(self, caliber: Caliber, link: Any, input_id: str) -> Leaf:
        item = next((x for x in caliber.inputs if x.id == input_id), None)
        binding = link.inputs.get(input_id)
        if item is None or binding is None:
            raise RuleViolation("CALIBER_INPUT_MISSING", f"“{caliber.term}”缺少需要的数据")
        when = None if item.when_missing is None else Decimal(item.when_missing)
        if isinstance(binding, FieldBinding):
            column = self.at(binding.at, binding.field)
            info = column.field
            exponent = info.unit_exponent or 0
            empty = None if binding.empty_as is None else Decimal(binding.empty_as)
            if info.data_type not in NUMERIC and (empty is not None):
                raise RuleViolation(
                    "AGG_UNSUPPORTED", f"“{info.display_name}”不是数字，空值不能按数字计算"
                )
            return Leaf(
                "field", info.data_type, info.unit_code, exponent, column=column,
                missing=None if when is None or binding.at == "base" or info.data_type not in NUMERIC
                else _shift(when, -exponent),
                empty=None if empty is None else _shift(empty, -exponent),
            )  # fmt: skip
        if isinstance(binding, MeasureBinding):
            return self.measure_leaf(binding.ref, when)
        return Leaf("row", "integer", None, 0)

    def measure_leaf(self, measure_id: str, when: Decimal | None) -> Leaf:
        measure = next((m for r in self.rollups for m in r.measures if m.id == measure_id), None)
        if measure is None:
            raise RuleViolation("CALIBER_INPUT_MISSING", "计划里没有这一项预汇总")
        info = measure.field
        if info is None:
            return Leaf(
                "measure", "integer", None, 0, measure=measure_id, missing=when or Decimal(0)
            )
        if info.data_type not in NUMERIC and (
            measure.agg == "sum" or info.data_type not in TEMPORAL
        ):
            raise RuleViolation("AGG_UNSUPPORTED", f"“{info.display_name}”不是数字，不能汇总")
        exponent = info.unit_exponent or 0
        numeric = info.data_type in NUMERIC
        return Leaf(
            "measure", info.data_type, info.unit_code, exponent, measure=measure_id,
            missing=_shift(when, -exponent) if when is not None and numeric else None,
        )  # fmt: skip

    def term(self, caliber: Caliber, link: Any, term: Term) -> Node:
        if isinstance(term, InputTerm):
            return self.leaf(caliber, link, term.input)
        if isinstance(term, ConstTerm):
            return Const(Decimal(term.const))
        return combine(term.op, [self.term(caliber, link, a) for a in term.args])

    def caliber(self, caliber_id: str) -> tuple[Caliber, Any]:
        caliber = self.analysis.caliber(caliber_id)
        link = next((x for x in self.plan.calibers if x.caliber_id == caliber_id), None)
        if caliber is None or link is None:
            raise RuleViolation("CALIBER_INPUT_MISSING", "计划没有对应到口径")
        return caliber, link

    def metric(self, metric_id: str, label: str, caliber_id: str) -> Metric:
        caliber, link = self.caliber(caliber_id)
        agg = caliber.aggregate
        if agg == "ratio":
            over, under = (self.term(caliber, link, a) for a in caliber.value.args)  # type: ignore[union-attr]
            whole = combine("div", [over, under])  # 只用来检查单位和类型
            if whole.type not in NUMERIC or isinstance(whole, Const):
                raise RuleViolation("AGG_UNSUPPORTED", f"“{caliber.term}”的公式不能汇总")
            return Metric(metric_id, label, agg, over, under)
        value = self.term(caliber, link, caliber.value)
        allowed = {"count_distinct": (*NUMERIC, *TEMPORAL, "text", "boolean"),
                   "min": (*NUMERIC, *TEMPORAL), "max": (*NUMERIC, *TEMPORAL)}.get(agg, NUMERIC)  # fmt: skip
        if value.type not in allowed:
            raise RuleViolation("AGG_UNSUPPORTED", f"“{caliber.term}”用到的列不能这样汇总")
        return Metric(metric_id, label, agg, value)

    # ------------------------------------------------------------ 组装
    def build(self) -> Tree:
        plan = self.plan
        label = {o.from_: o.label for o in plan.outputs}
        dims = tuple(Dim(d.id, self.at(d.at, d.field), d.bucket) for d in plan.dimensions)
        metrics = tuple(
            self.metric(m.id, label.get(m.id, "指标"), m.caliber_id)
            if isinstance(m, CaliberMetric)
            else Metric(m.id, label.get(m.id, "行数"), "count_rows")
            for m in plan.metrics
        )
        columns = tuple(self.column(c, label.get(c.id, "列")) for c in plan.columns)
        for dim in dims:
            if dim.bucket and dim.column.field.data_type not in TEMPORAL:
                raise RuleViolation(
                    "TYPE_MISMATCH", f"“{dim.column.field.display_name}”不是日期，不能按时间归并"
                )
        for used in (*(d.column for d in dims), *(c.column for c in columns if c.column)):
            if used.field.data_type == "other":
                raise RuleViolation(
                    "ENGINE_UNSUPPORTED", f"“{used.field.display_name}”的类型不能用于分析"
                )
        periods = [c.period for c in plan.calibers if c.period]
        windows = [
            f for f in plan.filters if not isinstance(f, SearchFilter) and f.op == "in_window"
        ]
        first = next((f for f in windows if f.id in periods), windows[0] if windows else None)
        return Tree(
            catalog=self.catalog, plan=plan, base=self.base,
            grain=tuple(self.field(self.base, g) for g in plan.base.grain),
            lookups=self.lookups, rollups=self.rollups, filters=self.filters(), dims=dims,
            metrics=metrics, columns=columns, outputs=tuple(self.outputs(dims, metrics, columns)),
            period=self.at(first.at, first.field) if first else None,
        )  # fmt: skip

    def column(self, raw: Any, label: str) -> Column:
        if isinstance(raw, FieldColumn):
            return Column(raw.id, label, column=self.at(raw.at, raw.field))
        if raw.ref.startswith("ms_"):
            measure = next((m for r in self.rollups for m in r.measures if m.id == raw.ref), None)
            return Column(
                raw.id, label, value=self.measure_leaf(raw.ref, measure and measure.when_missing)
            )
        link = next((x for x in self.plan.calibers if x.as_ == raw.ref), None)
        if link is None:
            raise RuleViolation("CALIBER_INPUT_MISSING", "计划没有对应到口径")
        caliber, _ = self.caliber(link.caliber_id)
        return Column(raw.id, label, value=self.term(caliber, link, caliber.value))

    def outputs(self, dims: Any, metrics: Any, columns: Any) -> Iterator[Output]:
        sources: dict[str, Node | FieldAt | None] = {d.id: d.column for d in dims}
        sources |= {m.id: metric_unit(m) for m in metrics}
        sources |= {c.id: c.column or c.value for c in columns}
        for raw in self.plan.outputs:
            if raw.from_ not in sources:
                raise RuleViolation("FIELD_UNAVAILABLE", UNAVAILABLE)
            source = sources[raw.from_]
            if raw.unit:
                self.check_unit(raw, source)
            info = ColumnInfo(
                raw.id, raw.type, raw.label, raw.unit.code if raw.unit else None, raw.digits
            )
            yield Output(raw.from_, raw.type, info)

    @staticmethod
    def check_unit(raw: Any, source: Node | FieldAt | None) -> None:
        """声明的单位必须与目录登记的一致，否则显示出来会差一百倍。目录没有登记时只接受主单位。"""
        if isinstance(source, FieldAt):
            code, exponent = source.field.unit_code, source.field.unit_exponent or 0
        else:
            code, exponent = (source.unit, source.exponent) if source else (None, 0)
        if (code, exponent) == (None, 0) and raw.unit.stored_exponent == 0:
            return
        if raw.unit.code != code or raw.unit.stored_exponent != exponent:
            raise RuleViolation("UNIT_MISMATCH", f"“{raw.label}”的单位与目录登记的不一致")


def metric_unit(metric: Metric) -> Node | None:
    """指标结果的单位所在的节点。计数没有单位，比值的单位由分子分母约去。"""
    if metric.agg in ("count_rows", "count_distinct") or metric.value is None:
        return None
    if metric.agg == "ratio":
        return combine("div", [metric.value, metric.under])  # type: ignore[list-item]
    return metric.value


def build_tree(
    analysis: Analysis,
    plan: Plan,
    catalog: Catalog,
    params: ResolvedParams,
    row_limits: Sequence[RowLimit] = (),
) -> Tree:
    """合成计算树。

    Raises:
        RuleViolation: 引用不到字段、类型或单位不对、口径缺少输入，或分享范围限制不住。
    """
    tree = _Builder(analysis, plan, catalog, params.bound).build()
    extra = [cond for limit in row_limits for cond in _limit(tree, limit)]
    return replace(tree, filters=(*tree.filters, *extra))


def _limit(tree: Tree, limit: RowLimit) -> list[Cond]:
    """分享范围落到这份计划的哪一列。

    优先用计划已经用来分组或筛选的那一处；同一字段从几条路径都能到达时全部限制，宁可少给。
    范围里没有任何取值时，什么都看不到。
    """
    found = [
        FieldAt(at, table.fields[limit.field_id])
        for at, table in [("base", tree.base), *((k, v.table) for k, v in tree.lookups.items())]
        if limit.field_id in table.fields and table.is_open and table.fields[limit.field_id].is_open
    ]
    used = {d.column for d in tree.dims}
    used |= {c.column for c in tree.columns if c.column is not None}
    for f in tree.plan.filters:
        if isinstance(f, SearchFilter):
            for target in f.targets:
                if (tree_field := tree.catalog.field(target.field)) is not None:
                    used.add(FieldAt(target.at, tree_field))
        elif (tree_field := tree.catalog.field(f.field)) is not None:
            used.add(FieldAt(f.at, tree_field))
    chosen = [c for c in found if c in used] or found
    if not chosen:
        raise RuleViolation("SCOPE_UNSUPPORTED", "这份计划不能按分享范围限制数据")
    values = []
    for column in chosen[:1]:
        for text in limit.values:
            raw: Any = text
            if column.field.data_type == "boolean" and isinstance(text, str):
                lowered = text.lower()
                if lowered in ("true", "false"):
                    raw = lowered == "true"
            try:
                values.append(coerce(column.field, raw, tree.catalog.timezone))
            except RuleViolation:
                continue
    return [Cond("in", c, tuple(values)) for c in chosen]


def output_value(amount: Decimal | None, node: Node | None) -> Decimal | None:
    """换算成主单位。"""
    return None if amount is None else _shift(amount, node.exponent if node else 0)
