"""分析定义 ``tao.analysis``：数据怎么取、怎么算。

口径用业务词汇写公式，计划说明每一项对应哪个字段，两者都不含 SQL、脚本和表达式字符串。
字段含义见《查询与页面协议 · 分析定义》。
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import Field, model_validator

from tao.definitions.base import DecimalText, Label, LongText, Strict, ref

ANALYSIS_SCHEMA = "tao.analysis/1.0"

TableId, FieldId, RelationId = ref("tb"), ref("fd"), ref("rl")
SourceId, StructureId = ref("src"), ref("st")
CaliberId, InputId, ConditionId = ref("cb"), ref("in"), ref("cn")
PlanId, ParamId, OutputId, FilterId = ref("pl"), ref("pa"), ref("ou"), ref("ft")
LookupId, RollupId, MeasureId, RowValueId = ref("lk"), ref("ru"), ref("ms"), ref("rw")
DimensionId, MetricId, ColumnId, QuestionId = ref("dm"), ref("mt"), ref("co"), ref("qs")
#: 取值位置：基表，或某个多对一的关联
At = Annotated[str, Field(pattern=r"^(base|lk_[A-Za-z0-9_]{1,60})$")]

TimeUnit = Literal["day", "week", "month", "quarter", "year"]
Aggregate = Literal["sum", "count_distinct", "avg", "min", "max", "ratio"]


# ---------------------------------------------------------------- 口径
class InputTerm(Strict):
    """公式里的一项输入。"""

    input: InputId


class ConstTerm(Strict):
    """公式里的常数，例如 ``coalesce`` 的后备值。"""

    const: DecimalText


_COMPARE_OPS = frozenset({"eq", "ne", "gt", "ge", "lt", "le"})


class OpTerm(Strict):
    """一次运算。比较只能出现在 ``if`` 的第一个参数里。"""

    op: Literal["add", "sub", "mul", "div", "coalesce", "if", "eq", "ne", "gt", "ge", "lt", "le"]
    args: list[Term] = Field(min_length=2, max_length=8)

    @model_validator(mode="after")
    def _arity(self) -> OpTerm:
        if self.op == "if":
            if len(self.args) != 3:
                raise ValueError("if 需要条件、成立时的值和不成立时的值")
            if not (isinstance(self.args[0], OpTerm) and self.args[0].op in _COMPARE_OPS):
                raise ValueError("if 的第一个参数必须是比较")
        elif self.op in _COMPARE_OPS | {"sub", "div"} and len(self.args) != 2:
            raise ValueError(f"{self.op} 只接受两个参数")
        rest = self.args[1:] if self.op == "if" else self.args
        if any(isinstance(a, OpTerm) and a.op in _COMPARE_OPS for a in rest):
            raise ValueError("比较只能用作 if 的条件")
        return self


Term = InputTerm | ConstTerm | OpTerm
OpTerm.model_rebuild()


class CaliberInput(Strict):
    """公式用到的一项数据。``when_missing`` 是没有关联记录时取的值。"""

    id: InputId
    meaning: Label
    when_missing: DecimalText | None = None


class CaliberCondition(Strict):
    """必须满足的条件，用业务说法描述。"""

    id: ConditionId
    meaning: Label


class CaliberConfirmed(Strict):
    """确认信息，只由服务端写入。``basis`` 是确认时各项计算依据的指纹。"""

    confirmation_id: ref("cc")
    clarification_ids: list[ref("cl")] = Field(default_factory=list, max_length=20)
    basis: dict[str, str]


class Caliber(Strict):
    """一条口径：公式只写一份，与来源无关。"""

    id: CaliberId
    term: Label
    statement: LongText
    row: Label | None = None
    inputs: list[CaliberInput] = Field(min_length=1, max_length=20)
    value: Term
    aggregate: Aggregate
    conditions: list[CaliberCondition] = Field(default_factory=list, max_length=20)
    period_by: Label | None = None
    confirmed: CaliberConfirmed | None = None

    @model_validator(mode="after")
    def _ratio(self) -> Caliber:
        # 比较只能用作 if 的条件，不能直接作为每行的值
        if isinstance(self.value, OpTerm) and self.value.op in _COMPARE_OPS:
            raise ValueError("比较只能用作 if 的条件")
        # 比值先分别汇总分子和分母再相除，所以最外层必须是除法
        if self.aggregate == "ratio" and not (
            isinstance(self.value, OpTerm) and self.value.op == "div"
        ):
            raise ValueError("ratio 的公式最外层必须是 div")
        return self


# ---------------------------------------------------------------- 计划
class FieldBinding(Strict):
    """输入直接取自某一列。``empty_as`` 说明空单元格按什么值算，须经用户确认。"""

    at: At
    field: FieldId
    empty_as: DecimalText | None = None


class MeasureBinding(Strict):
    """输入取自预汇总的结果。"""

    ref: MeasureId


class RowBinding(Strict):
    """每一行记 1，用作比值的分母，例如“订单数”。"""

    each_row: Literal[1]


class PlanCaliber(Strict):
    """口径的每一项在这个来源里对应什么。缺一项就不能执行。"""

    caliber_id: CaliberId
    as_: RowValueId = Field(alias="as")
    inputs: dict[InputId, FieldBinding | MeasureBinding | RowBinding]
    conditions: dict[ConditionId, FilterId] = Field(default_factory=dict)
    period: FilterId | None = None


class PlanSource(Strict):
    """来源和生成计划时的结构版本。读哪份文件不写在这里。"""

    source_id: SourceId
    structure_id: StructureId


class PlanBase(Strict):
    """基表和粒度。``grain`` 必须是该表已确认的业务标识。"""

    table: TableId
    grain: list[FieldId] = Field(min_length=1, max_length=8)


class Lookup(Strict):
    """沿“多对一”关系取另一张表的字段，不会让行数变多。"""

    id: LookupId
    table: TableId
    path: list[RelationId] = Field(min_length=1, max_length=8)


Scalar = str | int | bool
CompareOp = Literal[
    "eq", "ne", "in", "not_in", "gt", "ge", "lt", "le", "between", "is_null", "not_null"
]


def _check_operand(op: str, value: Scalar | list[Scalar] | None) -> None:
    """固定值的个数要与运算相配，否则编译时会得到恒真或恒假的条件。"""
    if op in ("is_null", "not_null"):
        if value is not None:
            raise ValueError("判断是否为空时不带取值")
    elif op in ("in", "not_in"):
        if not (isinstance(value, list) and value):
            raise ValueError("in 和 not_in 需要一组值")
    elif op == "between":
        if not (isinstance(value, list) and len(value) == 2):
            raise ValueError("between 需要起止两个值")
    elif value is None or isinstance(value, list):
        raise ValueError("这个条件需要一个值")


class RollupFilter(Strict):
    """预汇总前的固定条件，例如只算支付成功的。"""

    field: FieldId
    op: CompareOp
    value: Scalar | list[Scalar] | None = None

    @model_validator(mode="after")
    def _operand(self) -> RollupFilter:
        _check_operand(self.op, self.value)
        return self


class Measure(Strict):
    """预汇总的一个值。``count_rows`` 不需要字段。"""

    id: MeasureId
    agg: Literal["sum", "count_rows", "min", "max"]
    field: FieldId | None = None

    @model_validator(mode="after")
    def _field(self) -> Measure:
        if (self.agg == "count_rows") == (self.field is not None):
            raise ValueError("count_rows 不带字段，其余汇总必须带字段")
        return self


class Rollup(Strict):
    """把“一对多”的表先汇总到基表粒度，防止重复计入。

    ``path`` 从多的一侧走向一的一侧，终点是基表。
    """

    id: RollupId
    table: TableId
    path: list[RelationId] = Field(min_length=1, max_length=8)
    filters: list[RollupFilter] = Field(default_factory=list, max_length=20)
    measures: list[Measure] = Field(min_length=1, max_length=20)


class SearchTarget(Strict):
    """检索框要查的列。"""

    at: At
    field: FieldId


class FieldFilter(Strict):
    """对一列的条件。``value`` 是固定值，``param`` 由页面提供，两者必须且只能有一个。

    ``is_null`` 和 ``not_null`` 两者都不带。参数值为空时该条件不生效。
    """

    id: FilterId
    at: At
    field: FieldId
    op: CompareOp | Literal["in_window"]
    value: Scalar | list[Scalar] | None = None
    param: ParamId | None = None

    @model_validator(mode="after")
    def _operand(self) -> FieldFilter:
        if self.param is not None:
            if self.value is not None:
                raise ValueError("固定值和参数只能有一个")
            # 参数只有时间、成员和检索三类，能配的运算也只有这几种，检索另有专门的写法
            if self.op not in ("in_window", "in", "not_in"):
                raise ValueError("这个条件不能由参数提供")
        elif self.op == "in_window":
            raise ValueError("时间范围必须由参数提供")
        else:
            _check_operand(self.op, self.value)
        return self


class SearchFilter(Strict):
    """检索框。``match`` 为 ``exact`` 时整值相等，``contains`` 为包含。"""

    id: FilterId
    op: Literal["search"]
    param: ParamId
    targets: list[SearchTarget] = Field(min_length=1, max_length=5)
    match: Literal["exact", "contains"] = "exact"


class Dimension(Strict):
    """分组字段，可按时间单位归并。"""

    id: DimensionId
    at: At
    field: FieldId
    bucket: TimeUnit | None = None


class CaliberMetric(Strict):
    """引用口径的指标。"""

    id: MetricId
    caliber_id: CaliberId


class CountMetric(Strict):
    """数行数的指标。"""

    id: MetricId
    agg: Literal["count_rows"]


class FieldColumn(Strict):
    """明细里直接取自某一列的列。"""

    id: ColumnId
    at: At
    field: FieldId


class RefColumn(Strict):
    """明细里取自预汇总或口径每行值的列。"""

    id: ColumnId
    ref: Annotated[str, Field(pattern=r"^(ms|rw)_[A-Za-z0-9_]{1,60}$")]


class RelativeWindow(Strict):
    """相对时间。``offset`` 是最后一个周期，``length`` 从它往前数，含它本身。"""

    unit: TimeUnit
    offset: int = Field(ge=-1200, le=1200)
    length: int = Field(ge=1, le=1200)


def _period_matches(unit: str, at: str) -> bool:
    """``at`` 的写法要与单位一致：2026、2026-Q4、2026-10、2026-W43、2026-10-05。"""
    year, _, rest = at.partition("-")
    try:
        if unit == "year":
            return not rest and int(year) > 0
        if unit == "quarter":
            return rest.startswith("Q") and int(year) > 0
        if unit == "week":
            return rest.startswith("W") and bool(date.fromisocalendar(int(year), int(rest[1:]), 1))
        if rest[:1] in ("Q", "W") or len(at) != (7 if unit == "month" else 10):
            return False
        return bool(date.fromisoformat(at if unit == "day" else f"{at}-01"))
    except ValueError:
        return False


class AbsoluteWindow(Strict):
    """固定时间，例如点击图表中的 2026-10。``at`` 是最后一个周期。"""

    unit: TimeUnit
    at: Annotated[str, Field(pattern=r"^\d{4}(-\d{2}(-\d{2})?|-Q[1-4]|-W\d{2})?$")]
    length: int = Field(default=1, ge=1, le=1200)

    @model_validator(mode="after")
    def _at(self) -> AbsoluteWindow:
        if not _period_matches(self.unit, self.at):
            raise ValueError("日期与时间单位不匹配，或日期不存在")
        return self


TimeWindow = RelativeWindow | AbsoluteWindow


class TimeAllow(Strict):
    """页面可以选择的时间范围。"""

    units: list[TimeUnit] = Field(min_length=1, max_length=5)
    min_offset: int = -36
    max_offset: int = 0
    max_length: int = Field(default=12, ge=1, le=1200)
    absolute: bool = True


class TimeParam(Strict):
    """时间参数。"""

    id: ParamId
    type: Literal["time_window"]
    required: bool = True
    default: TimeWindow | None = None
    allow: TimeAllow


class MemberAllow(Strict):
    """一次最多选多少个成员。"""

    max_items: int = Field(default=50, ge=1, le=200)


class MemberParam(Strict):
    """成员参数，例如区域。值是一组文本，为空表示不限制。"""

    id: ParamId
    type: Literal["member"]
    required: bool = False
    default: list[str] | None = None
    allow: MemberAllow = Field(default_factory=MemberAllow)


class SearchAllow(Strict):
    """检索词长度上限。"""

    max_length: int = Field(default=50, ge=1, le=100)


class SearchParam(Strict):
    """检索参数。"""

    id: ParamId
    type: Literal["search"]
    required: bool = False
    default: str | None = None
    allow: SearchAllow = Field(default_factory=SearchAllow)


Param = Annotated[TimeParam | MemberParam | SearchParam, Field(discriminator="type")]


class Unit(Strict):
    """金额单位。``stored_exponent`` 为 ``-2`` 表示来源按分存储，返回前换算成元。"""

    code: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    stored_exponent: int = Field(default=0, ge=-6, le=6)


OutputType = Literal["text", "integer", "decimal", "date", "datetime", "period", "boolean"]


class Output(Strict):
    """对外的结果字段，组件只能绑定这里的编号。"""

    id: OutputId
    from_: Annotated[str, Field(pattern=r"^(dm|mt|co)_[A-Za-z0-9_]{1,60}$")] = Field(alias="from")
    role: Literal["dimension", "metric", "key"]
    type: OutputType
    label: Label
    unit: Unit | None = None
    digits: int | None = Field(default=None, ge=0, le=8)


class SortKey(Strict):
    """排序键。整组排序必须能确定唯一顺序。"""

    by: OutputId
    dir: Literal["asc", "desc"]


class Plan(Strict):
    """一份查询计划，只访问一个来源。"""

    id: PlanId
    title: Label
    mode: Literal["aggregate", "detail"]
    question_ids: list[QuestionId] = Field(default_factory=list, max_length=20)
    calibers: list[PlanCaliber] = Field(default_factory=list, max_length=10)
    source: PlanSource
    base: PlanBase
    lookups: list[Lookup] = Field(default_factory=list, max_length=20)
    rollups: list[Rollup] = Field(default_factory=list, max_length=10)
    filters: list[SearchFilter | FieldFilter] = Field(default_factory=list, max_length=30)
    dimensions: list[Dimension] = Field(default_factory=list, max_length=4)
    metrics: list[CaliberMetric | CountMetric] = Field(default_factory=list, max_length=12)
    columns: list[FieldColumn | RefColumn] = Field(default_factory=list, max_length=40)
    params: list[Param] = Field(default_factory=list, max_length=20)
    outputs: list[Output] = Field(min_length=1, max_length=40)
    totals: bool = False
    sort: list[SortKey] = Field(default_factory=list, max_length=6)
    limit: int = Field(ge=1, le=5000)

    @model_validator(mode="after")
    def _mode(self) -> Plan:
        if self.mode == "aggregate" and (self.columns or not self.metrics):
            raise ValueError("分组统计必须有指标，且不能有明细列")
        if self.mode == "detail" and (self.metrics or self.dimensions or not self.columns):
            raise ValueError("明细必须有列，且不能有指标和分组")
        return self


class Analysis(Strict):
    """分析定义整体。"""

    schema_: Literal["tao.analysis/1.0"] = Field(alias="schema")
    timezone: Annotated[str, Field(max_length=64)]
    calibers: list[Caliber] = Field(default_factory=list, max_length=50)
    plans: list[Plan] = Field(default_factory=list, max_length=50)

    def plan(self, plan_id: str) -> Plan | None:
        """按编号取计划。"""
        return next((p for p in self.plans if p.id == plan_id), None)

    def caliber(self, caliber_id: str) -> Caliber | None:
        """按编号取口径。"""
        return next((c for c in self.calibers if c.id == caliber_id), None)
