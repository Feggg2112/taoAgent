"""编译结果的形状与实现：编译与执行两部分之间的约定。

编译是纯函数：输入计划、目录快照和已解析的参数，输出要执行的语句，以及怎样比较、怎样组装。
执行只负责开会话、逐条取回、交回给 ``judge`` 和 ``assemble``，不理解语句内容。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Any, Literal, Protocol
from uuid import UUID

import sqlalchemy as sa
from pydantic import TypeAdapter, ValidationError

from tao.catalog.resolve import Catalog, FieldInfo
from tao.common.clock import business_now
from tao.common.errors import Problem
from tao.common.limits import DETAIL_PAGE_DEFAULT, DETAIL_PAGE_MAX
from tao.definitions.analysis import (
    AbsoluteWindow,
    Analysis,
    FieldFilter,
    MemberParam,
    Plan,
    RelativeWindow,
    SearchParam,
    TimeParam,
    TimeWindow,
)
from tao.definitions.check import window_problem
from tao.query.adapters import Adapter, BaselineKeyStep, StatementSpec, get_adapter
from tao.query.adapters.base import BASELINE_KEY_LIMIT, resolve_baseline_steps
from tao.query.reconcile import exact_int
from tao.query.tree import (
    EXACT,
    QUOTIENT_DIGITS,
    UNAVAILABLE,
    Cond,
    Const,
    FieldAt,
    Leaf,
    Metric,
    Node,
    Op,
    Rollup,
    RuleViolation,
    Tree,
    build_tree,
    evaluate,
    leaves,
    output_value,
)
from tao.query.types import ColumnInfo

#: 语句名称 → 取回的行
Results = Mapping[str, Sequence[tuple[Any, ...]]]

#: JS 安全整数上限（2⁵³ - 1），超过则转字符串避免前端精度丢失
MAX_SAFE_INT = (1 << 53) - 1

#: 核对失败时最多返回的差异组数
MAX_DIFF_GROUPS = 20

_WINDOW_ADAPTER: TypeAdapter[TimeWindow] = TypeAdapter(TimeWindow)


@dataclass(frozen=True, slots=True)
class Statement:
    """一条参数化查询。``max_rows`` 是允许取回的行数，超过即拒绝，不悄悄截断。"""

    name: str
    select: sa.Select | sa.CompoundSelect
    max_rows: int


@dataclass(frozen=True, slots=True)
class ResolvedParams:
    """已校验的参数。

    ``values`` 是写进执行记录的实际参数，检索词只存摘要；``bound`` 是编译时使用的值；
    ``window`` 是相对时间解析后的半开区间，业务时区，不带偏移。
    """

    values: dict[str, Any]
    bound: dict[str, Any]
    window: dict[str, str] | None


@dataclass(frozen=True, slots=True)
class RowLimit:
    """分享固定的数据范围，编译时强制加入，再与访客提交的参数取交集。"""

    field_id: str
    values: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Verdict:
    """两侧比较的结论。

    ``mismatch`` 由执行部分决定是复核还是判定失败；``insufficient`` 列出没有验证的项。
    ``checks`` 每项含名称、两侧数值摘要和是否一致；``diff`` 最多 20 组，金额已换算成主单位。
    """

    status: Literal["passed", "mismatch", "insufficient"]
    checks: list[dict[str, Any]] = field(default_factory=list)
    diff: list[dict[str, Any]] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Assembled:
    """可以返回给调用方的结果。``position`` 是下一页的续读位置，由执行部分加密成游标。"""

    rows: list[list[Any]]
    totals: list[Any] | None
    truncated: bool
    position: list[Any] | None = None
    notices: tuple[dict[str, Any], ...] = ()


class CompiledPlan(Protocol):
    """一份计划的编译结果。"""

    plan: Plan
    columns: tuple[ColumnInfo, ...]
    #: 主查询：分组与总计，或一页明细。只用已确认的关系连接
    main: tuple[Statement, ...]
    #: 基准：只用已确认的业务键找归属，不读取计划里的关系
    baseline: tuple[Statement, ...]
    #: 归期字段最后一条数据的时间，用来区分“没有数据覆盖”和“真的是 0”。没有归期字段时为空
    coverage: Statement | None

    def combined(self) -> Statement:
        """把两侧合成一条语句，供只能做到语句级一致的来源使用。"""

    def split(self, rows: Sequence[tuple[Any, ...]]) -> Results:
        """把合成语句的结果拆回各条语句。"""

    def judge(self, results: Results) -> Verdict:
        """逐键逐组比较，精确十进制，不设误差容忍。"""

    def assemble(self, results: Results) -> Assembled:
        """排序、截取前 N 组、换算单位、统一成接口的数据格式。只在 ``judge`` 通过后调用。"""


# ---------------------------------------------------------------- 参数解析与时间窗
def _add_months(year: int, month: int, delta: int) -> datetime:
    y, m = divmod(year * 12 + (month - 1) + delta, 12)
    return datetime(y, m + 1, 1)


def _resolve_window_bounds(win: TimeWindow, now: datetime) -> tuple[datetime, datetime]:
    """把相对或绝对时间窗解析为业务时区的半开区间 ``[from, to)``。

    ``offset`` 与 ``at`` 均指最后一个周期，``length`` 从该周期向前计数（含自身）。
    """
    try:
        if isinstance(win, RelativeWindow):
            if win.unit == "day":
                last = now.date() + timedelta(days=win.offset)
                start = datetime.combine(last - timedelta(days=win.length - 1), time.min)
                end = datetime.combine(last + timedelta(days=1), time.min)
                return start, end
            if win.unit == "week":
                cur_mon = now.date() - timedelta(days=now.weekday())
                last_mon = cur_mon + timedelta(weeks=win.offset)
                start = datetime.combine(last_mon - timedelta(weeks=win.length - 1), time.min)
                end = datetime.combine(last_mon + timedelta(weeks=1), time.min)
                return start, end
            if win.unit == "month":
                end = _add_months(now.year, now.month, win.offset + 1)
                start = _add_months(now.year, now.month, win.offset + 1 - win.length)
                return start, end
            if win.unit == "quarter":
                q_start_month = ((now.month - 1) // 3) * 3 + 1
                end = _add_months(now.year, q_start_month, (win.offset + 1) * 3)
                start = _add_months(now.year, q_start_month, (win.offset + 1 - win.length) * 3)
                return start, end
            # year
            end_y = now.year + win.offset + 1
            return datetime(end_y - win.length, 1, 1), datetime(end_y, 1, 1)

        assert isinstance(win, AbsoluteWindow)
        if win.unit == "day":
            last = date.fromisoformat(win.at)
            start = datetime.combine(last - timedelta(days=win.length - 1), time.min)
            end = datetime.combine(last + timedelta(days=1), time.min)
            return start, end
        if win.unit == "week":
            y, w = int(win.at[:4]), int(win.at[6:])
            last_mon = date.fromisocalendar(y, w, 1)
            start = datetime.combine(last_mon - timedelta(weeks=win.length - 1), time.min)
            end = datetime.combine(last_mon + timedelta(weeks=1), time.min)
            return start, end
        if win.unit == "month":
            y, m = int(win.at[:4]), int(win.at[5:7])
            return _add_months(y, m, 1 - win.length), _add_months(y, m, 1)
        if win.unit == "quarter":
            y, q1 = int(win.at[:4]), int(win.at[6])
            q_start_month = (q1 - 1) * 3 + 1
            return (
                _add_months(y, q_start_month, (1 - win.length) * 3),
                _add_months(y, q_start_month, 3),
            )
        # year
        y = int(win.at)
        return datetime(y + 1 - win.length, 1, 1), datetime(y + 1, 1, 1)
    except (ValueError, OverflowError) as exc:
        raise Problem("PARAM_INVALID", "时间范围超出可表示的日期边界") from exc


def _period_param_id(plan: Plan) -> str | None:
    """找出计划归期对应的参数编号，用作执行记录 ``window`` 的首选时间窗。"""
    period_filters = {c.period for c in plan.calibers if c.period}
    for f in plan.filters:
        if isinstance(f, FieldFilter) and f.id in period_filters and f.param:
            return f.param
    for f in plan.filters:
        if isinstance(f, FieldFilter) and f.op == "in_window" and f.param:
            return f.param
    return None


def resolve_params(plan: Plan, raw: dict[str, Any], *, timezone: str) -> ResolvedParams:
    """校验参数并解析相对时间。

    Raises:
        Problem: 未声明的参数、类型不对或超出允许范围，``PARAM_INVALID``。
    """
    declared = {p.id: p for p in plan.params}
    for key in raw:
        if key not in declared:
            raise Problem("PARAM_INVALID", f"计划没有声明参数“{key}”", details={"param": key})

    now = business_now(timezone)
    values: dict[str, Any] = {}
    bound: dict[str, Any] = {}
    windows: dict[str, dict[str, str]] = {}

    for param in plan.params:
        given = raw[param.id] if param.id in raw else param.default
        if given is None:
            if param.required:
                raise Problem(
                    "PARAM_INVALID", f"缺少必填参数“{param.id}”", details={"param": param.id}
                )
            values[param.id] = None
            bound[param.id] = None
            continue

        if isinstance(param, TimeParam):
            if isinstance(given, RelativeWindow | AbsoluteWindow):
                win: TimeWindow = given
            elif isinstance(given, Mapping):
                try:
                    win = _WINDOW_ADAPTER.validate_python(given)
                except ValidationError as exc:
                    raise Problem(
                        "PARAM_INVALID", "时间参数格式不正确", details={"param": param.id}
                    ) from exc
            else:
                raise Problem("PARAM_INVALID", "时间参数格式不正确", details={"param": param.id})
            if reason := window_problem(win, param.allow):
                raise Problem("PARAM_INVALID", reason, details={"param": param.id})
            start, end = _resolve_window_bounds(win, now)
            bound[param.id] = (start, end)
            values[param.id] = win.to_json()
            windows[param.id] = {"from": start.isoformat(), "to": end.isoformat()}
            continue

        if isinstance(param, MemberParam):
            if not isinstance(given, list) or any(not isinstance(x, str) for x in given):
                raise Problem(
                    "PARAM_INVALID", "成员参数必须是一组文本", details={"param": param.id}
                )
            deduped = list(dict.fromkeys(given))
            if not deduped:
                if param.required:
                    raise Problem(
                        "PARAM_INVALID", f"缺少必填参数“{param.id}”", details={"param": param.id}
                    )
                values[param.id] = None
                bound[param.id] = None
                continue
            if len(deduped) > param.allow.max_items:
                raise Problem(
                    "PARAM_INVALID",
                    f"一次最多选择 {param.allow.max_items} 项",
                    details={"param": param.id},
                )
            values[param.id] = deduped
            bound[param.id] = deduped
            continue

        assert isinstance(param, SearchParam)
        if not isinstance(given, str):
            raise Problem("PARAM_INVALID", "检索参数必须是文本", details={"param": param.id})
        if given == "":
            if param.required:
                raise Problem(
                    "PARAM_INVALID", f"缺少必填参数“{param.id}”", details={"param": param.id}
                )
            values[param.id] = None
            bound[param.id] = None
            continue
        if len(given) > param.allow.max_length:
            raise Problem(
                "PARAM_INVALID",
                f"检索词不能超过 {param.allow.max_length} 个字",
                details={"param": param.id},
            )
        digest = hashlib.sha256(given.encode("utf-8")).hexdigest()[:16]
        # 审计与执行记录只存检索词摘要，不留原文
        values[param.id] = f"sha256:{digest}"
        bound[param.id] = given

    primary_param = _period_param_id(plan)
    window = windows.get(primary_param) if primary_param else None
    if window is None and windows:
        window = next(iter(windows.values()))
    return ResolvedParams(values=values, bound=bound, window=window)


# ---------------------------------------------------------------- 精确数值与格式
def _to_decimal(val: Any) -> Decimal | None:
    if val is None:
        return None
    if isinstance(val, Decimal):
        return val
    if isinstance(val, bool):
        return Decimal(int(val))
    return Decimal(str(val))


def _format_decimal(value: Decimal, digits: int | None = None) -> str:
    """精确十进制格式化：去多余尾零且绝不四舍五入丢位，有 ``digits`` 时补足最少小数位。"""
    with localcontext(EXACT):
        norm = value.normalize()
    if norm == 0:
        norm = Decimal(0)
    exp = norm.as_tuple().exponent
    assert isinstance(exp, int)
    if digits is not None and -exp < digits:
        with localcontext(EXACT):
            norm = norm.quantize(Decimal(1).scaleb(-digits))
    elif exp > 0:
        with localcontext(EXACT):
            norm = norm.quantize(Decimal(1))
    return format(norm, "f")


def _divide_display(
    num: Decimal | None, den: Decimal | None, exponent_shift: int = 0
) -> Decimal | None:
    """比值与平均值在服务端用十进制相除；分母为 0 或空时得 ``None``。"""
    if num is None or den is None or den == 0:
        return None
    with localcontext(EXACT):
        q = (num / den).scaleb(exponent_shift)
        norm = q.normalize()
        exp = norm.as_tuple().exponent
        if isinstance(exp, int) and -exp > QUOTIENT_DIGITS:
            return q.quantize(Decimal(1).scaleb(-QUOTIENT_DIGITS), rounding=ROUND_HALF_UP)
        return norm


def _format_cell(value: Any, output_type: str, digits: int | None = None) -> Any:
    """按接口协议格式化单个结果格：小数与超大整数为字符串，空值为 ``None``。"""
    if value is None:
        return None
    if output_type == "decimal":
        dec = _to_decimal(value)
        return None if dec is None else _format_decimal(dec, digits)
    if output_type == "integer":
        iv = exact_int(value)
        return str(iv) if abs(iv) > MAX_SAFE_INT else iv
    if output_type == "boolean":
        return bool(value)
    if output_type == "date":
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        return str(value)
    if output_type == "datetime":
        if isinstance(value, datetime):
            return value.isoformat()
        return str(value)
    return str(value)


def _format_diff_num(
    value: Decimal | None, exponent: int = 0, digits: int | None = None
) -> str | None:
    if value is None:
        return None
    with localcontext(EXACT):
        shifted = value.scaleb(exponent)
    return _format_decimal(shifted, digits)


def _diff_entry_num(
    label: str,
    base_val: Decimal | None,
    main_val: Decimal | None,
    *,
    exponent: int = 0,
    digits: int | None = None,
) -> dict[str, Any]:
    delta = (
        None
        if base_val is None or main_val is None
        else _format_diff_num(main_val - base_val, exponent, digits)
    )
    return {
        "label": label,
        "baseline": _format_diff_num(base_val, exponent, digits),
        "actual": _format_diff_num(main_val, exponent, digits),
        "delta": delta,
    }


def _diff_entry_scalar(label: str, base_val: Any, main_val: Any) -> dict[str, Any]:
    return {
        "label": label,
        "baseline": None if base_val is None else str(base_val),
        "actual": None if main_val is None else str(main_val),
        "delta": None,
    }


def _sort_key_tuple(values: Sequence[Any], dirs: Sequence[bool]) -> tuple[Any, ...]:
    """Python 侧与 SQL 一致的排序键（空值一律排后）。"""

    class _Rev:
        __slots__ = ("val",)

        def __init__(self, val: Any) -> None:
            self.val = val

        def __lt__(self, other: _Rev) -> bool:
            return other.val < self.val

        def __eq__(self, other: object) -> bool:
            return isinstance(other, _Rev) and self.val == other.val

    out: list[Any] = []
    for val, is_desc in zip(values, dirs, strict=True):
        if val is None:
            out.append((1, None))
        else:
            out.append((0, _Rev(val) if is_desc else val))
    return tuple(out)


def _serialize_cursor_value(value: Any, data_type: str) -> Any:
    if value is None:
        return None
    if data_type == "datetime":
        return value.isoformat() if isinstance(value, datetime) else str(value)
    if data_type == "date":
        return value.isoformat() if isinstance(value, date) else str(value)
    if data_type == "decimal":
        return format(_to_decimal(value), "f")
    if data_type == "integer":
        iv = exact_int(value)
        return str(iv) if abs(iv) > MAX_SAFE_INT else iv
    if data_type == "boolean":
        return bool(value)
    return str(value)


def _parse_cursor_value(raw: Any, data_type: str) -> Any:
    if raw is None:
        return None
    try:
        if data_type == "integer":
            if isinstance(raw, bool):
                raise ValueError("bool")
            return exact_int(raw)
        if data_type == "decimal":
            if isinstance(raw, bool):
                raise ValueError("bool")
            return Decimal(str(raw))
        if data_type == "boolean":
            if not isinstance(raw, bool):
                raise ValueError("not bool")
            return raw
        if data_type == "date":
            return date.fromisoformat(str(raw))
        if data_type == "datetime":
            return datetime.fromisoformat(str(raw))
        return str(raw)
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise Problem("PARAM_INVALID", "分页游标格式不正确") from exc


def _normalize_scalar(value: Any, data_type: str) -> Any:
    """把两侧取回的标量归一化到精确 Python 类型，避免驱动差异（如 int vs Decimal）。"""
    if value is None:
        return None
    if data_type == "integer":
        return exact_int(value)
    if data_type == "decimal":
        return _to_decimal(value)
    if data_type == "boolean":
        return bool(value)
    if data_type == "date":
        if isinstance(value, datetime):
            return value.date()
        return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    if data_type == "datetime":
        return (
            value
            if isinstance(value, datetime)
            else datetime.fromisoformat(str(value).replace(" ", "T"))
        )
    return str(value)


def _equal_exact(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is b
    if (
        isinstance(a, Decimal | int)
        and isinstance(b, Decimal | int)
        and not isinstance(a, bool)
        and not isinstance(b, bool)
    ):
        return Decimal(a) == Decimal(b)
    return a == b


# ---------------------------------------------------------------- 线性分解（策略 1 判定）
@dataclass(frozen=True, slots=True)
class _LinearForm:
    """节点分解为 ``const + sum(coeff * leaf)``，供基准按组合并后在服务端十进制计算。"""

    const: Decimal
    terms: tuple[tuple[Leaf, Decimal], ...]


def _extract_linear(node: Node, tree: Tree) -> _LinearForm | None:
    """仅当公式为纯线性组合且空值语义满足分组可加性时返回线性形式，否则走逐键核对（策略 2）。"""
    if isinstance(node, Const):
        return None if node.value is None else _LinearForm(node.value, ())
    if isinstance(node, Leaf):
        if node.kind == "row":
            return _LinearForm(Decimal(1), ())
        if node.kind == "measure":
            assert node.measure is not None
            _, measure = tree.measure(node.measure)
            if measure.agg not in ("sum", "count_rows"):
                return None
            if node.missing is None:
                return None
            if node.missing != 0 and measure.field is not None and measure.field.nullable:
                return None
            return _LinearForm(Decimal(0), ((node, Decimal(1)),))
        return _LinearForm(Decimal(0), ((node, Decimal(1)),))

    assert isinstance(node, Op)
    if node.op in ("add", "sub"):
        forms = [_extract_linear(arg, tree) for arg in node.args]
        if any(f is None for f in forms):
            return None
        parsed = [f for f in forms if f is not None]
        const_acc = parsed[0].const
        acc: dict[Leaf, Decimal] = dict(parsed[0].terms)
        sign = Decimal(1) if node.op == "add" else Decimal(-1)
        for item in parsed[1:]:
            const_acc += sign * item.const
            for leaf, coeff in item.terms:
                acc[leaf] = acc.get(leaf, Decimal(0)) + sign * coeff
        return _LinearForm(const_acc, tuple((k, v) for k, v in acc.items() if v != 0))
    if node.op == "mul":
        # 允许叶节点乘以常数（含单位换算 _rescale 生成的 10^k 因子）
        const_prod = Decimal(1)
        non_const: _LinearForm | None = None
        for arg in node.args:
            sub = _extract_linear(arg, tree)
            if sub is None:
                return None
            if not sub.terms:
                const_prod *= sub.const
            elif non_const is None:
                non_const = sub
            else:
                return None
        if non_const is None:
            return _LinearForm(const_prod, ())
        return _LinearForm(
            non_const.const * const_prod,
            tuple((k, v * const_prod) for k, v in non_const.terms if v * const_prod != 0),
        )
    return None


def _linear_null_safe(form: _LinearForm) -> bool:
    """多叶线性公式只有在空值不会串扰兄弟项时才可按组合并，否则须按业务键逐行计算。"""
    if len(form.terms) <= 1:
        return True
    for leaf, _ in form.terms:
        if leaf.kind == "field":
            assert leaf.column is not None
            if leaf.column.at != "base" and leaf.missing is None:
                return False
            if leaf.column.field.nullable and leaf.empty is None:
                return False
        elif leaf.kind == "measure" and leaf.missing is None:
            return False
    return True


@dataclass(frozen=True, slots=True)
class _GroupMetricPlan:
    """策略 1 下每个指标的基准组装方案。"""

    metric_idx: int
    agg: str
    # 分子（或唯一值）与分母（仅 ratio）的线性分解；min/max/count_distinct 则为直接基表槽位
    over_linear: _LinearForm | None = None
    under_linear: _LinearForm | None = None
    direct_base_slot: int | None = None


def _plan_strategy_one(
    tree: Tree,
) -> (
    tuple[list[_GroupMetricPlan], list[tuple[int, str, Node | None, Node | None]], dict[Leaf, int]]
    | None
):
    """尝试把全部指标规划为策略 1（按组合并 + Python 十进制计算）；任一指标不满足则返回 ``None``。"""
    plans: list[_GroupMetricPlan] = []
    # base_slots: (slot_idx, agg, value_node, under_node)
    base_slots: list[tuple[int, str, Node | None, Node | None]] = []
    field_leaf_slots: dict[Leaf, int] = {}

    def alloc_field_sum(leaf: Leaf) -> int:
        if leaf not in field_leaf_slots:
            slot = len(base_slots)
            field_leaf_slots[leaf] = slot
            base_slots.append((slot, "sum", leaf, None))
        return field_leaf_slots[leaf]

    for mi, metric in enumerate(tree.metrics):
        if metric.agg == "count_rows":
            plans.append(_GroupMetricPlan(mi, "count_rows"))
            continue
        if metric.agg in ("min", "max", "count_distinct"):
            assert metric.value is not None
            if isinstance(metric.value, Leaf) and metric.value.kind == "field":
                slot = len(base_slots)
                base_slots.append((slot, metric.agg, metric.value, None))
                plans.append(_GroupMetricPlan(mi, metric.agg, direct_base_slot=slot))
                continue
            return None
        if metric.agg == "sum":
            assert metric.value is not None
            form = _extract_linear(metric.value, tree)
            if form is None or not _linear_null_safe(form):
                return None
            for leaf, _ in form.terms:
                if leaf.kind == "field":
                    alloc_field_sum(leaf)
            plans.append(_GroupMetricPlan(mi, "sum", over_linear=form))
            continue
        if metric.agg == "avg":
            assert metric.value is not None
            form = _extract_linear(metric.value, tree)
            if form is None or not _linear_null_safe(form):
                return None
            # 若存在可能为空的叶节点，无法仅靠 group_rows 得到准确分母，改走策略 2
            for leaf, _ in form.terms:
                if leaf.kind == "field":
                    assert leaf.column is not None
                    if (leaf.column.field.nullable and leaf.empty is None) or (
                        leaf.column.at != "base" and leaf.missing is None
                    ):
                        return None
                    alloc_field_sum(leaf)
            plans.append(_GroupMetricPlan(mi, "avg", over_linear=form))
            continue
        if metric.agg == "ratio":
            assert metric.value is not None and metric.under is not None
            over_f = _extract_linear(metric.value, tree)
            under_f = _extract_linear(metric.under, tree)
            if (
                over_f is None
                or under_f is None
                or not _linear_null_safe(over_f)
                or not _linear_null_safe(under_f)
            ):
                return None
            for form in (over_f, under_f):
                for leaf, _ in form.terms:
                    if leaf.kind == "field":
                        alloc_field_sum(leaf)
            plans.append(_GroupMetricPlan(mi, "ratio", over_linear=over_f, under_linear=under_f))
            continue
        return None
    return plans, base_slots, field_leaf_slots


# ---------------------------------------------------------------- 公共编译实现
def _check_baseline_keys(
    tree: Tree, used_rollups: Sequence[Rollup]
) -> tuple[
    tuple[FieldInfo, ...] | None,
    dict[str, tuple[BaselineKeyStep, ...]],
    dict[str, tuple[BaselineKeyStep, ...]],
    list[str],
]:
    """核实基准所需的全部业务标识与引用键；缺少任何一项则收集未验证项，不抛错中断编译。"""
    catalog = tree.catalog
    unverified: list[str] = []

    base_ident = catalog.identity(tree.base.id)
    base_id_fields: tuple[FieldInfo, ...] | None = None
    if base_ident is None:
        unverified.append(
            f"缺少“{tree.base.display_name}”表的已确认业务标识，无法验证基表唯一性与键校验和"
        )
    else:
        fields = tuple(
            tree.base.fields[fid] for fid in base_ident.fields if fid in tree.base.fields
        )
        if len(fields) != len(base_ident.fields) or any(not f.is_open for f in fields):
            unverified.append(f"“{tree.base.display_name}”表的业务标识列不可用")
        elif set(g.id for g in tree.grain) != set(base_ident.fields):
            unverified.append(f"“{tree.base.display_name}”表的计划粒度与已确认业务标识不一致")
        else:
            base_id_fields = fields

    lookup_steps: dict[str, tuple[BaselineKeyStep, ...]] = {}
    for lk_id, lk in tree.lookups.items():
        steps, missing = resolve_baseline_steps(catalog, lk.steps)
        if steps is None:
            unverified.extend(missing)
        else:
            lookup_steps[lk_id] = steps

    rollup_steps: dict[str, tuple[BaselineKeyStep, ...]] = {}
    for ru in used_rollups:
        if catalog.identity(ru.table.id) is None:
            unverified.append(f"缺少“{ru.table.display_name}”表的已确认业务标识")
        steps, missing = resolve_baseline_steps(catalog, ru.steps)
        if steps is None:
            unverified.extend(missing)
        else:
            rollup_steps[ru.id] = steps

    # 去重并保持发现顺序
    deduped = list(dict.fromkeys(unverified))
    return base_id_fields, lookup_steps, rollup_steps, deduped


def _orphan_notices_from_results(
    used_rollups: Sequence[Rollup], results: Results
) -> tuple[int, list[dict[str, Any]], list[dict[str, Any]]]:
    """从各预汇总孤儿检测语句中汇总不阻断提示。"""
    total_orphans = 0
    checks: list[dict[str, Any]] = []
    notices: list[dict[str, Any]] = []
    for ru in used_rollups:
        rows = results.get(f"base_ru_{ru.id}_orphan", ())
        if not rows:
            continue
        count = exact_int(rows[0][0]) if rows[0][0] is not None else 0
        if count <= 0:
            continue
        total_orphans += count
        raw_amt = _to_decimal(rows[0][1])
        amt_measure = next(
            (
                m
                for m in ru.measures
                if m.agg == "sum" and m.field is not None and m.field.unit_code
            ),
            next((m for m in ru.measures if m.agg == "sum" and m.field is not None), None),
        )
        exp = (amt_measure.field.unit_exponent or 0) if amt_measure and amt_measure.field else 0
        amt_str = (
            _format_diff_num(raw_amt, exp, 2 if exp < 0 else None) if raw_amt is not None else None
        )
        msg = f"“{ru.table.display_name}”中有 {count} 条找不到归属的记录"
        if amt_str is not None:
            msg += f"，涉及金额 {amt_str}"
        notices.append({"kind": "orphan_rows", "message": msg, "rows": count, "amount": amt_str})
    if total_orphans > 0:
        note = "；".join(n["message"] for n in notices)
        checks.append(
            {
                "code": "orphan_rows",
                "label": "找不到归属的记录",
                "result": "notice",
                "baseline": str(total_orphans),
                "actual": str(total_orphans),
                "note": note,
            }
        )
    return total_orphans, checks, notices


class _AggregateCompiled:
    """分组统计计划的编译结果（支持策略 1 按组合并与策略 2 逐键计算）。"""

    def __init__(
        self,
        *,
        tree: Tree,
        adapter: Adapter,
        used_rollups: tuple[Rollup, ...],
        main_specs: tuple[StatementSpec, ...],
        baseline_specs: tuple[StatementSpec, ...],
        coverage_spec: StatementSpec | None,
        unverified: list[str],
        strategy: Literal["group", "rows"],
        group_plans: list[_GroupMetricPlan] | None = None,
        field_leaf_slots: Mapping[Leaf, int] | None = None,
        row_field_idx: Mapping[str, int] | None = None,
        row_presence_idx: Mapping[str, int] | None = None,
    ) -> None:
        self.tree = tree
        self.plan = tree.plan
        self.columns = tuple(o.info for o in tree.outputs)
        self.adapter = adapter
        self.used_rollups = used_rollups
        self._main_specs = main_specs
        self._baseline_specs = baseline_specs
        self._coverage_spec = coverage_spec
        self._all_specs = (
            *main_specs,
            *baseline_specs,
            *([coverage_spec] if coverage_spec else []),
        )
        self.main = tuple(s.statement for s in main_specs)
        self.baseline = tuple(s.statement for s in baseline_specs)
        self.coverage = coverage_spec.statement if coverage_spec else None
        self._unverified = unverified
        self._strategy = strategy
        self._group_plans = group_plans or []
        self._field_leaf_slots = field_leaf_slots or {}
        self._row_field_idx = row_field_idx or {}
        self._row_presence_idx = row_presence_idx or {}
        self._dim_types = tuple("text" if d.bucket else d.column.field.data_type for d in tree.dims)
        self._output_by_source = {o.source: o for o in tree.outputs}

    def combined(self) -> Statement:
        return self.adapter.build_combined(self._all_specs)

    def split(self, rows: Sequence[tuple[Any, ...]]) -> Results:
        return self.adapter.split_combined(self._all_specs, rows)

    def _parse_main_row(
        self, row: tuple[Any, ...], *, has_dims: bool
    ) -> tuple[tuple[Any, ...], int, int, int, list[Any], int]:
        """解析主查询单行：(dim_tuple, rows, distinct_keys, checksum, metric_raw_values, empty_rows)。"""
        pos = 0
        dims: list[Any] = []
        if has_dims:
            for dt in self._dim_types:
                dims.append(_normalize_scalar(row[pos], dt))
                pos += 1
        row_count = exact_int(row[pos]) if row[pos] is not None else 0
        distinct_keys = exact_int(row[pos + 1]) if row[pos + 1] is not None else 0
        checksum = exact_int(row[pos + 2]) if row[pos + 2] is not None else 0
        pos += 3
        metrics: list[Any] = []
        for metric in self.tree.metrics:
            if metric.agg == "count_rows":
                metrics.append(exact_int(row[pos]) if row[pos] is not None else 0)
                pos += 1
            elif metric.agg == "sum":
                metrics.append(_to_decimal(row[pos]))
                pos += 1
            elif metric.agg == "avg":
                num = _to_decimal(row[pos])
                den = exact_int(row[pos + 1]) if row[pos + 1] is not None else 0
                metrics.append((num, Decimal(den)))
                pos += 2
            elif metric.agg == "ratio":
                num = _to_decimal(row[pos])
                den = _to_decimal(row[pos + 1])
                metrics.append((num, den))
                pos += 2
            elif metric.agg == "count_distinct":
                metrics.append(exact_int(row[pos]) if row[pos] is not None else 0)
                pos += 1
            else:
                assert metric.value is not None
                metrics.append(_normalize_scalar(row[pos], metric.value.type))
                pos += 1
        empty_rows = exact_int(row[pos]) if row[pos] is not None else 0
        return tuple(dims), row_count, distinct_keys, checksum, metrics, empty_rows

    def _eval_linear_form(
        self,
        form: _LinearForm,
        group_rows: int,
        base_slot_vals: Mapping[int, Any],
        rollup_vals: Mapping[str, tuple[Decimal | None, int]],
    ) -> Decimal | None:
        """在服务端用精确 ``Decimal`` 计算线性组合（含 ``when_missing`` 补偿）。"""
        if group_rows == 0:
            return None
        with localcontext(EXACT):
            total = form.const * Decimal(group_rows)
            any_value = form.const != 0 or not form.terms
            for leaf, coeff in form.terms:
                if leaf.kind == "field":
                    raw = _to_decimal(base_slot_vals.get(self._field_leaf_slots[leaf]))
                    if raw is None:
                        if len(form.terms) == 1 and form.const == 0:
                            return None
                        raw = Decimal(0)
                    else:
                        any_value = True
                    total += coeff * raw
                elif leaf.kind == "measure":
                    assert leaf.measure is not None
                    ms_val, matched_keys = rollup_vals.get(leaf.measure, (None, 0))
                    val = ms_val if ms_val is not None else Decimal(0)
                    if leaf.missing is not None:
                        unmatched = max(0, group_rows - matched_keys)
                        val += leaf.missing * Decimal(unmatched)
                    any_value = True
                    total += coeff * val
            return total if any_value else None

    def _baseline_from_group(
        self, results: Results
    ) -> tuple[
        dict[tuple[Any, ...], tuple[int, int, int, list[Any]]],
        tuple[int, int, int, list[Any]],
        bool,
    ]:
        """策略 1：合并基表与各预汇总表结果，返回 ``(groups, totals, key_unique_ok)``。"""
        has_dims = bool(self.tree.dims)
        key_unique_ok = True

        # 解析各预汇总表：group_key -> {measure_id: (sum_val, matched_keys)}
        ru_by_group: dict[tuple[Any, ...], dict[str, tuple[Decimal | None, int]]] = {}
        ru_totals: dict[str, tuple[Decimal | None, int]] = {}
        for ru in self.used_rollups:
            for row in results.get(f"base_ru_{ru.id}", ()):
                pos = 0
                gkey_list: list[Any] = []
                if has_dims:
                    for dt in self._dim_types:
                        gkey_list.append(_normalize_scalar(row[pos], dt))
                        pos += 1
                gkey = tuple(gkey_list)
                ms_vals: list[Decimal | None] = []
                for _ in ru.measures:
                    ms_vals.append(_to_decimal(row[pos]))
                    pos += 1
                matched = exact_int(row[pos]) if row[pos] is not None else 0
                dup = exact_int(row[pos + 1]) if row[pos + 1] is not None else 0
                if dup > 0:
                    key_unique_ok = False
                bucket = ru_by_group.setdefault(gkey, {})
                for ms, val in zip(ru.measures, ms_vals, strict=True):
                    bucket[ms.id] = (val, matched)
                    prev_v, prev_m = ru_totals.get(ms.id, (None, 0))
                    new_v = val if prev_v is None else (prev_v if val is None else prev_v + val)
                    ru_totals[ms.id] = (new_v, prev_m + matched)

        def parse_base_rows(
            stmt_name: str, *, with_dims: bool
        ) -> list[tuple[tuple[Any, ...], int, int, int, dict[int, Any]]]:
            nonlocal key_unique_ok
            parsed = []
            for row in results.get(stmt_name, ()):
                pos = 0
                gkey_list = []
                if with_dims:
                    for dt in self._dim_types:
                        gkey_list.append(_normalize_scalar(row[pos], dt))
                        pos += 1
                rc = exact_int(row[pos]) if row[pos] is not None else 0
                dk = exact_int(row[pos + 1]) if row[pos + 1] is not None else 0
                ck = exact_int(row[pos + 2]) if row[pos + 2] is not None else 0
                dup = exact_int(row[pos + 3]) if row[pos + 3] is not None else 0
                null_g = exact_int(row[pos + 4]) if row[pos + 4] is not None else 0
                pos += 5
                if dup > 0 or null_g > 0:
                    key_unique_ok = False
                slots: dict[int, Any] = {}
                slot_idx = 0
                while pos < len(row):
                    slots[slot_idx] = row[pos]
                    slot_idx += 1
                    pos += 1
                parsed.append((tuple(gkey_list), rc, dk, ck, slots))
            return parsed

        def build_metrics(
            rc: int, slots: Mapping[int, Any], rvals: Mapping[str, tuple[Decimal | None, int]]
        ) -> list[Any]:
            out: list[Any] = []
            for gp in self._group_plans:
                metric = self.tree.metrics[gp.metric_idx]
                if gp.agg == "count_rows":
                    out.append(rc)
                elif gp.direct_base_slot is not None:
                    raw = slots.get(gp.direct_base_slot)
                    if gp.agg == "count_distinct":
                        out.append(exact_int(raw) if raw is not None else 0)
                    else:
                        assert metric.value is not None
                        out.append(_normalize_scalar(raw, metric.value.type))
                elif gp.agg == "sum":
                    assert gp.over_linear is not None
                    out.append(self._eval_linear_form(gp.over_linear, rc, slots, rvals))
                elif gp.agg == "avg":
                    assert gp.over_linear is not None
                    num = self._eval_linear_form(gp.over_linear, rc, slots, rvals)
                    out.append((num, Decimal(rc)))
                elif gp.agg == "ratio":
                    assert gp.over_linear is not None and gp.under_linear is not None
                    num = self._eval_linear_form(gp.over_linear, rc, slots, rvals)
                    den = self._eval_linear_form(gp.under_linear, rc, slots, rvals)
                    out.append((num, den))
            return out

        base_groups: dict[tuple[Any, ...], tuple[int, int, int, list[Any]]] = {}
        if has_dims:
            for gkey, rc, dk, ck, slots in parse_base_rows("base_groups", with_dims=True):
                rvals = ru_by_group.get(gkey, {})
                base_groups[gkey] = (rc, dk, ck, build_metrics(rc, slots, rvals))

        tot_rows = parse_base_rows("base_totals", with_dims=False)
        if tot_rows:
            _, trc, tdk, tck, tslots = tot_rows[0]
            base_totals = (trc, tdk, tck, build_metrics(trc, tslots, ru_totals))
        else:
            base_totals = (0, 0, 0, build_metrics(0, {}, {}))

        return base_groups, base_totals, key_unique_ok

    def _baseline_from_rows(
        self, results: Results
    ) -> tuple[
        dict[tuple[Any, ...], tuple[int, int, int, list[Any]]],
        tuple[int, int, int, list[Any]],
        bool,
        bool,
    ]:
        """策略 2：按业务键在服务端用 ``tree.evaluate`` 逐行计算，超过 20 万键则判依据不足。"""
        base_rows = results.get("base_rows", ())
        if len(base_rows) > BASELINE_KEY_LIMIT:
            return {}, (0, 0, 0, []), True, True

        key_unique_ok = True
        n_grain = len(self.tree.grain)
        n_dims = len(self.tree.dims)

        # 读取各预汇总表按业务键聚合的结果
        ru_map: dict[tuple[Any, ...], dict[str, Any]] = {}
        for ru in self.used_rollups:
            for row in results.get(f"base_ru_{ru.id}", ()):
                gkey = tuple(
                    _normalize_scalar(row[i], self.tree.grain[i].data_type) for i in range(n_grain)
                )
                dup = (
                    exact_int(row[n_grain + len(ru.measures)])
                    if row[n_grain + len(ru.measures)] is not None
                    else 0
                )
                if dup > 0:
                    key_unique_ok = False
                bucket = ru_map.setdefault(gkey, {})
                for mi, ms in enumerate(ru.measures):
                    raw_val = row[n_grain + mi]
                    if ms.agg == "count_rows":
                        bucket[ms.id] = (
                            Decimal(exact_int(raw_val)) if raw_val is not None else Decimal(0)
                        )
                    elif ms.field is not None and ms.field.data_type in ("integer", "decimal"):
                        bucket[ms.id] = _to_decimal(raw_val)
                    else:
                        bucket[ms.id] = raw_val

        # 收集全部叶节点
        all_leaves: list[Leaf] = []
        for m in self.tree.metrics:
            for n in (m.value, m.under):
                if n is None:
                    continue
                for leaf in leaves(n):
                    if leaf not in all_leaves:
                        all_leaves.append(leaf)

        seen_keys: set[tuple[Any, ...]] = set()
        per_group_rows: dict[
            tuple[Any, ...], list[tuple[tuple[Any, ...], int, dict[Leaf, Any]]]
        ] = {}
        all_evaluated: list[tuple[tuple[Any, ...], int, dict[Leaf, Any]]] = []

        for row in base_rows:
            gkey = tuple(
                _normalize_scalar(row[i], self.tree.grain[i].data_type) for i in range(n_grain)
            )
            h_val = exact_int(row[n_grain]) if row[n_grain] is not None else 0
            dup = exact_int(row[n_grain + 1]) if row[n_grain + 1] is not None else 0
            null_g = exact_int(row[n_grain + 2]) if row[n_grain + 2] is not None else 0
            if dup > 0 or null_g > 0 or gkey in seen_keys:
                key_unique_ok = False
            seen_keys.add(gkey)

            dim_tuple = tuple(
                _normalize_scalar(row[n_grain + 3 + di], self._dim_types[di])
                for di in range(n_dims)
            )
            ru_vals = ru_map.get(gkey, {})
            leaf_values: dict[Leaf, Any] = {}
            for leaf in all_leaves:
                if leaf.kind == "row":
                    leaf_values[leaf] = Decimal(1)
                elif leaf.kind == "measure":
                    assert leaf.measure is not None
                    val = ru_vals.get(leaf.measure)
                    if val is None and leaf.missing is not None:
                        val = leaf.missing
                    leaf_values[leaf] = val
                else:
                    assert leaf.column is not None
                    raw = row[self._row_field_idx[f"{leaf.column.at}:{leaf.column.field.id}"]]
                    val = (
                        _to_decimal(raw)
                        if leaf.column.field.data_type in ("integer", "decimal")
                        else _normalize_scalar(raw, leaf.column.field.data_type)
                    )
                    if leaf.column.at == "base":
                        if val is None and leaf.empty is not None:
                            val = leaf.empty
                    else:
                        present = exact_int(row[self._row_presence_idx[leaf.column.at]])
                        if present == 0:
                            val = leaf.missing
                        elif val is None and leaf.empty is not None:
                            val = leaf.empty
                    leaf_values[leaf] = val

            entry = (gkey, h_val, leaf_values)
            all_evaluated.append(entry)
            if n_dims > 0:
                per_group_rows.setdefault(dim_tuple, []).append(entry)

        def aggregate_rows(
            entries: Sequence[tuple[tuple[Any, ...], int, dict[Leaf, Any]]],
        ) -> tuple[int, int, int, list[Any]]:
            rc = len(entries)
            dk = len({e[0] for e in entries if all(p is not None for p in e[0])})
            ck = sum(e[1] for e in entries)
            m_out: list[Any] = []
            for metric in self.tree.metrics:
                if metric.agg == "count_rows":
                    m_out.append(rc)
                elif metric.agg == "sum":
                    assert metric.value is not None
                    vals = [
                        v for _, _, lv in entries if (v := evaluate(metric.value, lv)) is not None
                    ]
                    m_out.append(sum(vals, Decimal(0)) if vals else None)
                elif metric.agg == "avg":
                    assert metric.value is not None
                    vals = [
                        v for _, _, lv in entries if (v := evaluate(metric.value, lv)) is not None
                    ]
                    m_out.append((sum(vals, Decimal(0)) if vals else None, Decimal(len(vals))))
                elif metric.agg == "ratio":
                    assert metric.value is not None and metric.under is not None
                    overs = [
                        v for _, _, lv in entries if (v := evaluate(metric.value, lv)) is not None
                    ]
                    unders = [
                        v for _, _, lv in entries if (v := evaluate(metric.under, lv)) is not None
                    ]
                    m_out.append(
                        (
                            sum(overs, Decimal(0)) if overs else None,
                            sum(unders, Decimal(0)) if unders else None,
                        )
                    )
                elif metric.agg in ("min", "max"):
                    assert metric.value is not None
                    vals = [
                        v for _, _, lv in entries if (v := evaluate(metric.value, lv)) is not None
                    ]
                    m_out.append(
                        (min(vals) if metric.agg == "min" else max(vals)) if vals else None
                    )
                elif metric.agg == "count_distinct":
                    assert metric.value is not None
                    vals = {
                        v for _, _, lv in entries if (v := evaluate(metric.value, lv)) is not None
                    }
                    m_out.append(len(vals))
            return rc, dk, ck, m_out

        base_groups = {gk: aggregate_rows(items) for gk, items in per_group_rows.items()}
        base_totals = aggregate_rows(all_evaluated)
        return base_groups, base_totals, key_unique_ok, False

    def _compare_metric_pair(
        self,
        metric: Metric,
        base_val: Any,
        main_val: Any,
    ) -> list[dict[str, Any]]:
        """比对单个指标（比值与平均值分别比对分子和分母），返回差异项列表。"""
        out_spec = self._output_by_source.get(metric.id)
        digits = out_spec.info.digits if out_spec else None
        if metric.agg == "count_rows" or metric.agg == "count_distinct":
            if _equal_exact(base_val, main_val):
                return []
            return [
                _diff_entry_num(
                    metric.label,
                    _to_decimal(base_val),
                    _to_decimal(main_val),
                    exponent=0,
                    digits=0,
                )
            ]
        if metric.agg == "avg":
            b_num, b_den = base_val
            m_num, m_den = main_val
            exp = metric.value.exponent if metric.value else 0
            diffs = []
            if not _equal_exact(b_num, m_num):
                diffs.append(
                    _diff_entry_num(
                        f"{metric.label}（分子）", b_num, m_num, exponent=exp, digits=digits
                    )
                )
            if not _equal_exact(b_den, m_den):
                diffs.append(
                    _diff_entry_num(f"{metric.label}（分母）", b_den, m_den, exponent=0, digits=0)
                )
            return diffs
        if metric.agg == "ratio":
            b_num, b_den = base_val
            m_num, m_den = main_val
            over_exp = metric.value.exponent if metric.value else 0
            under_exp = metric.under.exponent if metric.under else 0
            diffs = []
            if not _equal_exact(b_num, m_num):
                diffs.append(
                    _diff_entry_num(
                        f"{metric.label}（分子）", b_num, m_num, exponent=over_exp, digits=digits
                    )
                )
            if not _equal_exact(b_den, m_den):
                diffs.append(
                    _diff_entry_num(
                        f"{metric.label}（分母）", b_den, m_den, exponent=under_exp, digits=digits
                    )
                )
            return diffs
        if metric.agg == "sum" or (metric.value and metric.value.type in ("integer", "decimal")):
            if _equal_exact(base_val, main_val):
                return []
            exp = metric.value.exponent if metric.value else 0
            return [
                _diff_entry_num(
                    metric.label,
                    _to_decimal(base_val),
                    _to_decimal(main_val),
                    exponent=exp,
                    digits=digits,
                )
            ]
        if _equal_exact(base_val, main_val):
            return []
        return [_diff_entry_scalar(metric.label, base_val, main_val)]

    def _format_group_key(self, gkey: tuple[Any, ...]) -> list[Any]:
        out = []
        for di, dim in enumerate(self.tree.dims):
            spec = self._output_by_source.get(dim.id)
            out_type = (
                spec.type if spec else ("period" if dim.bucket else dim.column.field.data_type)
            )
            out.append(_format_cell(gkey[di], out_type))
        return out

    def judge(self, results: Results) -> Verdict:
        if self._unverified:
            return Verdict(status="insufficient", unverified=list(self._unverified))

        has_dims = bool(self.tree.dims)
        main_groups: dict[tuple[Any, ...], tuple[int, int, int, list[Any]]] = {}
        if has_dims:
            for row in results.get("main_groups", ()):
                gk, rc, dk, ck, mv, _ = self._parse_main_row(row, has_dims=True)
                main_groups[gk] = (rc, dk, ck, mv)
        tot_raw = results.get("main_totals", ())
        if tot_raw:
            _, m_trc, m_tdk, m_tck, m_tmv, m_empty = self._parse_main_row(
                tot_raw[0], has_dims=False
            )
        else:
            m_trc, m_tdk, m_tck, m_tmv, m_empty = 0, 0, 0, [None] * len(self.tree.metrics), 0

        if self._strategy == "group":
            base_groups, base_totals, key_unique_ok = self._baseline_from_group(results)
            overflow = False
        else:
            base_groups, base_totals, key_unique_ok, overflow = self._baseline_from_rows(results)

        if overflow:
            return Verdict(
                status="insufficient",
                unverified=[f"基表行数超过 {BASELINE_KEY_LIMIT}，无法按业务键逐行核对"],
            )

        b_trc, b_tdk, b_tck, b_tmv = base_totals
        checks: list[dict[str, Any]] = []
        diffs: list[dict[str, Any]] = []

        # 1. 基表与关联表业务标识唯一性
        checks.append(
            {
                "code": "key_unique",
                "label": "基表业务标识唯一",
                "result": "passed" if key_unique_ok else "failed",
                "baseline": "唯一" if key_unique_ok else "存在重复或空值",
                "actual": "唯一" if key_unique_ok else "存在重复或空值",
                "note": None if key_unique_ok else "基表或关联表存在重复或为空的业务标识",
            }
        )

        # 2. 保留行数、3. 不同业务键数、4. 键校验和、5. 每组指标值
        rows_ok = m_trc == b_trc
        distinct_ok = m_tdk == b_tdk
        checksum_ok = m_tck == b_tck
        group_values_ok = True

        if has_dims:
            all_keys = sorted(
                main_groups.keys() | base_groups.keys(),
                key=lambda k: tuple((1, "") if v is None else (0, str(v)) for v in k),
            )
            for gk in all_keys:
                m_item = main_groups.get(gk)
                b_item = base_groups.get(gk)
                group_diffs: list[dict[str, Any]] = []
                if m_item is None or b_item is None:
                    rows_ok = False
                    distinct_ok = False
                    checksum_ok = False
                    group_values_ok = False
                    b_rc = b_item[0] if b_item else None
                    m_rc = m_item[0] if m_item else None
                    group_diffs.append(
                        _diff_entry_num(
                            "行数",
                            _to_decimal(b_rc),
                            _to_decimal(m_rc),
                            digits=0,
                        )
                    )
                    for mi, metric in enumerate(self.tree.metrics):
                        b_v = (
                            b_item[3][mi]
                            if b_item
                            else (None, None)
                            if metric.agg in ("avg", "ratio")
                            else None
                        )
                        m_v = (
                            m_item[3][mi]
                            if m_item
                            else (None, None)
                            if metric.agg in ("avg", "ratio")
                            else None
                        )
                        group_diffs.extend(self._compare_metric_pair(metric, b_v, m_v))
                else:
                    m_rc, m_dk, m_ck, m_mv = m_item
                    b_rc, b_dk, b_ck, b_mv = b_item
                    if m_rc != b_rc:
                        rows_ok = False
                        group_diffs.append(
                            _diff_entry_num("行数", Decimal(b_rc), Decimal(m_rc), digits=0)
                        )
                    if m_dk != b_dk:
                        distinct_ok = False
                        group_diffs.append(
                            _diff_entry_num("不同业务键数", Decimal(b_dk), Decimal(m_dk), digits=0)
                        )
                    if m_ck != b_ck:
                        checksum_ok = False
                        group_diffs.append(
                            _diff_entry_num("键校验和", Decimal(b_ck), Decimal(m_ck), digits=0)
                        )
                    for mi, metric in enumerate(self.tree.metrics):
                        m_diffs = self._compare_metric_pair(metric, b_mv[mi], m_mv[mi])
                        if m_diffs:
                            group_values_ok = False
                            if metric.agg == "count_distinct":
                                distinct_ok = False
                            group_diffs.extend(m_diffs)
                if group_diffs and len(diffs) < MAX_DIFF_GROUPS:
                    diffs.append({"group": self._format_group_key(gk), "values": group_diffs})

        # 6. 总计比对
        total_diffs: list[dict[str, Any]] = []
        for mi, metric in enumerate(self.tree.metrics):
            m_diffs = self._compare_metric_pair(metric, b_tmv[mi], m_tmv[mi])
            if m_diffs:
                if metric.agg == "count_distinct":
                    distinct_ok = False
                total_diffs.extend(m_diffs)
        totals_ok = not total_diffs
        if total_diffs and len(diffs) < MAX_DIFF_GROUPS:
            diffs.append({"group": [], "values": total_diffs})

        checks.extend(
            [
                {
                    "code": "kept_rows",
                    "label": "保留行数",
                    "result": "passed" if rows_ok else "failed",
                    "baseline": str(b_trc),
                    "actual": str(m_trc),
                    "note": None if rows_ok else "主查询与基准保留的行数不一致",
                },
                {
                    "code": "distinct_count",
                    "label": "不同业务键数",
                    "result": "passed" if distinct_ok else "failed",
                    "baseline": str(b_tdk),
                    "actual": str(m_tdk),
                    "note": None if distinct_ok else "主查询与基准的去重计数不一致",
                },
                {
                    "code": "key_checksum",
                    "label": "键校验和",
                    "result": "passed" if checksum_ok else "failed",
                    "baseline": str(b_tck),
                    "actual": str(m_tck),
                    "note": None if checksum_ok else "业务键集合校验和不一致，可能发生了错连或换单",
                },
                {
                    "code": "group_values",
                    "label": "各组指标值",
                    "result": "passed" if group_values_ok else "failed",
                    "baseline": f"{len(base_groups)} 组" if has_dims else "汇总",
                    "actual": f"{len(main_groups)} 组" if has_dims else "汇总",
                    "note": None if group_values_ok else "存在分组的指标金额或数值与基准不符",
                },
                {
                    "code": "totals",
                    "label": "总计",
                    "result": "passed" if totals_ok else "failed",
                    "baseline": "一致" if totals_ok else "不符",
                    "actual": "一致" if totals_ok else "不符",
                    "note": None if totals_ok else "总计行指标与基准不符",
                },
            ]
        )

        # 不阻断提示：无归属记录与空输入行
        _, orphan_checks, _ = _orphan_notices_from_results(self.used_rollups, results)
        checks.extend(orphan_checks)
        if m_empty > 0:
            checks.append(
                {
                    "code": "empty_input",
                    "label": "必要数据为空的行",
                    "result": "notice",
                    "baseline": str(m_empty),
                    "actual": str(m_empty),
                    "note": f"有 {m_empty} 行必要数据为空，未按 0 计算且未计入合计",
                }
            )

        all_passed = all(c["result"] != "failed" for c in checks)
        if all_passed:
            return Verdict(status="passed", checks=checks, diff=[], unverified=[])
        return Verdict(
            status="mismatch", checks=checks, diff=diffs[:MAX_DIFF_GROUPS], unverified=[]
        )

    def _compute_metric_display(self, metric: Metric, raw: Any) -> Any:
        """把原始汇总结果换算为主单位的精确值（比值与平均值在此做十进制除法）。"""
        if metric.agg in ("count_rows", "count_distinct"):
            return exact_int(raw) if raw is not None else 0
        if metric.agg == "avg":
            num, den = raw
            exp = metric.value.exponent if metric.value else 0
            return _divide_display(num, den, exp)
        if metric.agg == "ratio":
            num, den = raw
            over_exp = metric.value.exponent if metric.value else 0
            under_exp = metric.under.exponent if metric.under else 0
            return _divide_display(num, den, over_exp - under_exp)
        if metric.agg == "sum":
            return output_value(_to_decimal(raw), metric.value)
        if metric.value and metric.value.type in ("integer", "decimal"):
            return output_value(_to_decimal(raw), metric.value)
        return raw

    def assemble(self, results: Results) -> Assembled:
        has_dims = bool(self.tree.dims)
        _, _, notices_list = _orphan_notices_from_results(self.used_rollups, results)
        tot_raw = results.get("main_totals", ())
        if tot_raw:
            _, m_trc, _, _, m_tmv, m_empty = self._parse_main_row(tot_raw[0], has_dims=False)
        else:
            m_trc, m_tmv, m_empty = 0, [None] * len(self.tree.metrics), 0
        if m_empty > 0:
            notices_list.append(
                {
                    "kind": "empty_input",
                    "message": f"有 {m_empty} 行必要数据为空，未按 0 计算且未计入合计",
                    "rows": m_empty,
                    "amount": None,
                }
            )

        metric_idx_by_id = {m.id: i for i, m in enumerate(self.tree.metrics)}
        dim_idx_by_id = {d.id: i for i, d in enumerate(self.tree.dims)}
        out_idx_by_id = {o.info.id: i for i, o in enumerate(self.tree.outputs)}

        def build_output_values(
            dim_vals: Sequence[Any] | None, metric_raws: Sequence[Any]
        ) -> list[Any]:
            row_vals: list[Any] = []
            for out in self.tree.outputs:
                if out.source in dim_idx_by_id:
                    row_vals.append(
                        None if dim_vals is None else dim_vals[dim_idx_by_id[out.source]]
                    )
                else:
                    mi = metric_idx_by_id[out.source]
                    row_vals.append(
                        self._compute_metric_display(self.tree.metrics[mi], metric_raws[mi])
                    )
            return row_vals

        if not has_dims:
            single_vals = build_output_values(None, m_tmv)
            formatted = [
                _format_cell(val, out.type, out.info.digits)
                for val, out in zip(single_vals, self.tree.outputs, strict=True)
            ]
            rows = [] if m_trc == 0 else [formatted]
            totals = formatted if self.plan.totals else None
            return Assembled(
                rows=rows,
                totals=totals,
                truncated=False,
                position=None,
                notices=tuple(notices_list),
            )

        raw_groups: list[list[Any]] = []
        for row in results.get("main_groups", ()):
            gk, _, _, _, mv, _ = self._parse_main_row(row, has_dims=True)
            raw_groups.append(build_output_values(gk, mv))

        # 精确十进制排序，并补齐所有维度作为确定性 tie-breaker
        sort_indices = [out_idx_by_id[sk.by] for sk in self.plan.sort]
        sort_dirs = [sk.dir == "desc" for sk in self.plan.sort]
        for out_i, out in enumerate(self.tree.outputs):
            if out.source in dim_idx_by_id and out_i not in sort_indices:
                sort_indices.append(out_i)
                sort_dirs.append(False)

        raw_groups.sort(key=lambda r: _sort_key_tuple([r[i] for i in sort_indices], sort_dirs))
        truncated = len(raw_groups) > self.plan.limit
        kept_rows = raw_groups[: self.plan.limit]
        formatted_rows = [
            [
                _format_cell(val, out.type, out.info.digits)
                for val, out in zip(r, self.tree.outputs, strict=True)
            ]
            for r in kept_rows
        ]

        totals_row: list[Any] | None = None
        if self.plan.totals:
            t_vals = build_output_values(None, m_tmv)
            totals_row = [
                _format_cell(val, out.type, out.info.digits)
                for val, out in zip(t_vals, self.tree.outputs, strict=True)
            ]

        return Assembled(
            rows=formatted_rows,
            totals=totals_row,
            truncated=truncated,
            position=None,
            notices=tuple(notices_list),
        )


class _DetailCompiled:
    """逐行明细计划的编译结果（按稳定排序键续读，逐页核对每个键的列值）。"""

    def __init__(
        self,
        *,
        tree: Tree,
        adapter: Adapter,
        used_rollups: tuple[Rollup, ...],
        main_specs: tuple[StatementSpec, ...],
        baseline_specs: tuple[StatementSpec, ...],
        coverage_spec: StatementSpec | None,
        unverified: list[str],
        sort_spec: tuple[tuple[str, bool, str], ...],
        page_size: int,
        position: list[Any] | None,
        baseline_mode: Literal["page", "all"],
        field_idx: Mapping[str, int],
        presence_idx: Mapping[str, int],
    ) -> None:
        self.tree = tree
        self.plan = tree.plan
        self.columns = tuple(o.info for o in tree.outputs)
        self.adapter = adapter
        self.used_rollups = used_rollups
        self._main_specs = main_specs
        self._baseline_specs = baseline_specs
        self._coverage_spec = coverage_spec
        self._all_specs = (
            *main_specs,
            *baseline_specs,
            *([coverage_spec] if coverage_spec else []),
        )
        self.main = tuple(s.statement for s in main_specs)
        self.baseline = tuple(s.statement for s in baseline_specs)
        self.coverage = coverage_spec.statement if coverage_spec else None
        self._unverified = unverified
        self._sort_spec = sort_spec
        self._page_size = page_size
        self._position = position
        self._baseline_mode = baseline_mode
        self._field_idx = field_idx
        self._presence_idx = presence_idx
        self._col_by_id = {c.id: c for c in tree.columns}

    def combined(self) -> Statement:
        return self.adapter.build_combined(self._all_specs)

    def split(self, rows: Sequence[tuple[Any, ...]]) -> Results:
        out = self.adapter.split_combined(self._all_specs, rows)
        # UNION ALL 不保证分支内顺序，拆回后按本页排序键恢复精确顺序
        if "main_detail" in out and out["main_detail"]:
            n_grain = len(self.tree.grain)
            n_out = len(self.tree.outputs)
            s_start = n_grain + 1 + n_out
            dirs = [is_desc for _, is_desc, _ in self._sort_spec]
            out["main_detail"] = sorted(
                out["main_detail"],
                key=lambda r: _sort_key_tuple(
                    [
                        _normalize_scalar(r[s_start + i], self._sort_spec[i][2])
                        for i in range(len(self._sort_spec))
                    ],
                    dirs,
                ),
            )
        return out

    def _parse_main_detail(
        self, results: Results
    ) -> list[tuple[tuple[Any, ...], int, list[Any], list[Any]]]:
        """解析明细主查询行：(grain_key, hash, output_raw_values, sort_values)。"""
        n_grain = len(self.tree.grain)
        n_out = len(self.tree.outputs)
        parsed = []
        for row in results.get("main_detail", ()):
            gkey = tuple(
                _normalize_scalar(row[i], self.tree.grain[i].data_type) for i in range(n_grain)
            )
            h_val = exact_int(row[n_grain]) if row[n_grain] is not None else 0
            out_vals = []
            for oi, out in enumerate(self.tree.outputs):
                col = self._col_by_id[out.source]
                dtype = col.column.field.data_type if col.column else col.value.type  # type: ignore[union-attr]
                out_vals.append(_normalize_scalar(row[n_grain + 1 + oi], dtype))
            sort_vals = [
                _normalize_scalar(row[n_grain + 1 + n_out + si], self._sort_spec[si][2])
                for si in range(len(self._sort_spec))
            ]
            parsed.append((gkey, h_val, out_vals, sort_vals))
        return parsed

    def _build_baseline_detail(
        self, results: Results
    ) -> tuple[list[tuple[tuple[Any, ...], int, list[Any]]], bool, bool]:
        """用基准基表与预汇总表在服务端逐行计算每列的值。"""
        stmt_name = "base_detail" if self._baseline_mode == "page" else "base_rows"
        raw_rows = results.get(stmt_name, ())
        if self._baseline_mode == "all" and len(raw_rows) > BASELINE_KEY_LIMIT:
            return [], True, True

        n_grain = len(self.tree.grain)
        key_unique_ok = True
        ru_map: dict[tuple[Any, ...], dict[str, Any]] = {}
        for ru in self.used_rollups:
            for row in results.get(f"base_ru_{ru.id}", ()):
                gkey = tuple(
                    _normalize_scalar(row[i], self.tree.grain[i].data_type) for i in range(n_grain)
                )
                dup = (
                    exact_int(row[n_grain + len(ru.measures)])
                    if row[n_grain + len(ru.measures)] is not None
                    else 0
                )
                if dup > 0:
                    key_unique_ok = False
                bucket = ru_map.setdefault(gkey, {})
                for mi, ms in enumerate(ru.measures):
                    raw_val = row[n_grain + mi]
                    if ms.agg == "count_rows":
                        bucket[ms.id] = (
                            Decimal(exact_int(raw_val)) if raw_val is not None else Decimal(0)
                        )
                    elif ms.field is not None and ms.field.data_type in ("integer", "decimal"):
                        bucket[ms.id] = _to_decimal(raw_val)
                    else:
                        bucket[ms.id] = raw_val

        all_leaves: list[Leaf] = []
        for col in self.tree.columns:
            if col.value is not None:
                for leaf in leaves(col.value):
                    if leaf not in all_leaves:
                        all_leaves.append(leaf)

        seen_keys: set[tuple[Any, ...]] = set()
        out_idx_by_id = {o.info.id: i for i, o in enumerate(self.tree.outputs)}
        built: list[tuple[tuple[Any, ...], int, list[Any], list[Any]]] = []

        for row in raw_rows:
            gkey = tuple(
                _normalize_scalar(row[i], self.tree.grain[i].data_type) for i in range(n_grain)
            )
            h_val = exact_int(row[n_grain]) if row[n_grain] is not None else 0
            dup = exact_int(row[n_grain + 1]) if row[n_grain + 1] is not None else 0
            null_g = exact_int(row[n_grain + 2]) if row[n_grain + 2] is not None else 0
            if dup > 0 or null_g > 0 or gkey in seen_keys:
                key_unique_ok = False
            seen_keys.add(gkey)

            ru_vals = ru_map.get(gkey, {})
            leaf_values: dict[Leaf, Any] = {}
            for leaf in all_leaves:
                if leaf.kind == "row":
                    leaf_values[leaf] = Decimal(1)
                elif leaf.kind == "measure":
                    assert leaf.measure is not None
                    val = ru_vals.get(leaf.measure)
                    if val is None and leaf.missing is not None:
                        val = leaf.missing
                    leaf_values[leaf] = val
                else:
                    assert leaf.column is not None
                    raw = row[self._field_idx[f"{leaf.column.at}:{leaf.column.field.id}"]]
                    val = (
                        _to_decimal(raw)
                        if leaf.column.field.data_type in ("integer", "decimal")
                        else _normalize_scalar(raw, leaf.column.field.data_type)
                    )
                    if leaf.column.at == "base":
                        if val is None and leaf.empty is not None:
                            val = leaf.empty
                    else:
                        present = exact_int(row[self._presence_idx[leaf.column.at]])
                        if present == 0:
                            val = leaf.missing
                        elif val is None and leaf.empty is not None:
                            val = leaf.empty
                    leaf_values[leaf] = val

            out_vals: list[Any] = []
            for out in self.tree.outputs:
                col = self._col_by_id[out.source]
                if col.column is not None:
                    raw = row[self._field_idx[f"{col.column.at}:{col.column.field.id}"]]
                    out_vals.append(_normalize_scalar(raw, col.column.field.data_type))
                else:
                    assert col.value is not None
                    out_vals.append(evaluate(col.value, leaf_values))

            sort_vals: list[Any] = []
            for skey, _, _ in self._sort_spec:
                if skey.startswith("grain:"):
                    sort_vals.append(gkey[int(skey.split(":", 1)[1])])
                else:
                    sort_vals.append(out_vals[out_idx_by_id[skey]])
            built.append((gkey, h_val, out_vals, sort_vals))

        if self._baseline_mode == "all":
            dirs = [is_desc for _, is_desc, _ in self._sort_spec]
            built.sort(key=lambda item: _sort_key_tuple(item[3], dirs))
            if self._position is not None:
                pos_key = _sort_key_tuple(self._position, dirs)
                built = [item for item in built if _sort_key_tuple(item[3], dirs) > pos_key]
            built = built[: self._page_size + 1]

        return [(g, h, ov) for g, h, ov, _ in built], key_unique_ok, False

    def _col_exponent(self, out_source: str) -> int:
        col = self._col_by_id[out_source]
        if col.column is not None:
            return col.column.field.unit_exponent or 0
        return col.value.exponent if col.value is not None else 0

    def judge(self, results: Results) -> Verdict:
        if self._unverified:
            return Verdict(status="insufficient", unverified=list(self._unverified))

        main_rows = self._parse_main_detail(results)
        base_rows, key_unique_ok, overflow = self._build_baseline_detail(results)
        if overflow:
            return Verdict(
                status="insufficient",
                unverified=[f"基表行数超过 {BASELINE_KEY_LIMIT}，无法按业务键逐行核对"],
            )

        main_keys = [r[0] for r in main_rows]
        if len(main_keys) != len(set(main_keys)):
            key_unique_ok = False

        m_rc, b_rc = len(main_rows), len(base_rows)
        m_dk = len({g for g in main_keys if all(p is not None for p in g)})
        b_dk = len({r[0] for r in base_rows if all(p is not None for p in r[0])})
        m_ck = sum(r[1] for r in main_rows)
        b_ck = sum(r[1] for r in base_rows)

        main_by_key = {r[0]: r[2] for r in main_rows}
        base_by_key = {r[0]: r[2] for r in base_rows}

        key_values_ok = [r[0] for r in main_rows] == [r[0] for r in base_rows]
        diffs: list[dict[str, Any]] = []
        all_keys = list(dict.fromkeys([*(r[0] for r in base_rows), *(r[0] for r in main_rows)]))
        for gk in all_keys:
            m_vals = main_by_key.get(gk)
            b_vals = base_by_key.get(gk)
            row_diffs: list[dict[str, Any]] = []
            if m_vals is None or b_vals is None:
                key_values_ok = False
                for oi, out in enumerate(self.tree.outputs):
                    exp = self._col_exponent(out.source)
                    bv = b_vals[oi] if b_vals is not None else None
                    mv = m_vals[oi] if m_vals is not None else None
                    if out.type in ("integer", "decimal"):
                        row_diffs.append(
                            _diff_entry_num(
                                out.info.label,
                                _to_decimal(bv),
                                _to_decimal(mv),
                                exponent=exp,
                                digits=out.info.digits,
                            )
                        )
                    else:
                        row_diffs.append(_diff_entry_scalar(out.info.label, bv, mv))
            else:
                for oi, out in enumerate(self.tree.outputs):
                    if not _equal_exact(b_vals[oi], m_vals[oi]):
                        key_values_ok = False
                        exp = self._col_exponent(out.source)
                        if out.type in ("integer", "decimal"):
                            row_diffs.append(
                                _diff_entry_num(
                                    out.info.label,
                                    _to_decimal(b_vals[oi]),
                                    _to_decimal(m_vals[oi]),
                                    exponent=exp,
                                    digits=out.info.digits,
                                )
                            )
                        else:
                            row_diffs.append(
                                _diff_entry_scalar(out.info.label, b_vals[oi], m_vals[oi])
                            )
            if row_diffs and len(diffs) < MAX_DIFF_GROUPS:
                grp = [
                    _format_cell(gk[gi], self.tree.grain[gi].data_type)
                    for gi in range(len(self.tree.grain))
                ]
                diffs.append({"group": grp, "values": row_diffs})

        checks: list[dict[str, Any]] = [
            {
                "code": "key_unique",
                "label": "基表业务标识唯一",
                "result": "passed" if key_unique_ok else "failed",
                "baseline": "唯一" if key_unique_ok else "存在重复或空值",
                "actual": "唯一" if key_unique_ok else "存在重复或空值",
                "note": None if key_unique_ok else "基表或关联表存在重复或为空的业务标识",
            },
            {
                "code": "kept_rows",
                "label": "保留行数",
                "result": "passed" if m_rc == b_rc else "failed",
                "baseline": str(b_rc),
                "actual": str(m_rc),
                "note": None if m_rc == b_rc else "主查询与基准本页行数不一致",
            },
            {
                "code": "distinct_count",
                "label": "不同业务键数",
                "result": "passed" if m_dk == b_dk else "failed",
                "baseline": str(b_dk),
                "actual": str(m_dk),
                "note": None if m_dk == b_dk else "主查询与基准本页不同业务键数不一致",
            },
            {
                "code": "key_checksum",
                "label": "键校验和",
                "result": "passed" if m_ck == b_ck else "failed",
                "baseline": str(b_ck),
                "actual": str(m_ck),
                "note": None if m_ck == b_ck else "本页业务键校验和不一致",
            },
            {
                "code": "key_values",
                "label": "逐行明细值",
                "result": "passed" if key_values_ok else "failed",
                "baseline": f"{b_rc} 行",
                "actual": f"{m_rc} 行",
                "note": None if key_values_ok else "存在明细行的列值与基准不符",
            },
        ]
        _, orphan_checks, _ = _orphan_notices_from_results(self.used_rollups, results)
        checks.extend(orphan_checks)

        all_passed = all(c["result"] != "failed" for c in checks)
        if all_passed:
            return Verdict(status="passed", checks=checks, diff=[], unverified=[])
        return Verdict(
            status="mismatch", checks=checks, diff=diffs[:MAX_DIFF_GROUPS], unverified=[]
        )

    def assemble(self, results: Results) -> Assembled:
        _, _, notices_list = _orphan_notices_from_results(self.used_rollups, results)
        parsed = self._parse_main_detail(results)
        has_more = len(parsed) > self._page_size
        page_items = parsed[: self._page_size]

        formatted_rows: list[list[Any]] = []
        for _, _, out_vals, _ in page_items:
            row_cells: list[Any] = []
            for val, out in zip(out_vals, self.tree.outputs, strict=True):
                exp = self._col_exponent(out.source)
                if val is not None and exp != 0 and out.type in ("integer", "decimal"):
                    with localcontext(EXACT):
                        val = _to_decimal(val).scaleb(exp)  # type: ignore[union-attr]
                row_cells.append(_format_cell(val, out.type, out.info.digits))
            formatted_rows.append(row_cells)

        next_pos: list[Any] | None = None
        if has_more and page_items:
            last_sort = page_items[-1][3]
            next_pos = [
                _serialize_cursor_value(val, self._sort_spec[si][2])
                for si, val in enumerate(last_sort)
            ]

        return Assembled(
            rows=formatted_rows,
            totals=None,
            truncated=has_more,
            position=next_pos,
            notices=tuple(notices_list),
        )


# ---------------------------------------------------------------- 公开编译入口
def compile_plan(
    analysis: Analysis,
    plan: Plan,
    catalog: Catalog,
    params: ResolvedParams,
    *,
    row_limits: Sequence[RowLimit] = (),
    page_size: int | None = None,
    position: list[Any] | None = None,
) -> CompiledPlan:
    """把口径和计划合成计算树，再由来源对应的适配器写成参数化语句。

    Raises:
        Problem: 来源做不到要求的计算，``PLAN_INVALID``，规则 ``ENGINE_UNSUPPORTED``；
            分享范围在这份计划上限制不住，``PLAN_INVALID``，规则 ``SCOPE_UNSUPPORTED``。
    """
    try:
        base_tree = build_tree(analysis, plan, catalog, params, row_limits=())
        tree = build_tree(analysis, plan, catalog, params, row_limits=row_limits)
        adapter = get_adapter(catalog.kind)
    except RuleViolation as exc:
        raise Problem(
            "PLAN_INVALID", exc.message, details={"rule": exc.rule, "plan_id": plan.id}
        ) from exc

    row_limit_conds = tuple(
        c for c in tree.filters[len(base_tree.filters) :] if isinstance(c, Cond)
    )
    coverage_spec = adapter.build_coverage(tree, row_limit_conds=row_limit_conds)

    if plan.mode == "aggregate":
        return _compile_aggregate(tree, adapter, coverage_spec)
    return _compile_detail(tree, adapter, coverage_spec, page_size=page_size, position=position)


def _compile_aggregate(
    tree: Tree, adapter: Adapter, coverage_spec: StatementSpec | None
) -> _AggregateCompiled:
    metric_nodes: list[Node] = []
    for m in tree.metrics:
        if m.value is not None:
            metric_nodes.append(m.value)
        if m.under is not None:
            metric_nodes.append(m.under)
    used_rollups = tree.rollups_for(metric_nodes)

    main_specs_list: list[StatementSpec] = []
    if tree.dims:
        main_specs_list.append(
            adapter.build_aggregate_main(
                tree, used_rollups, grouped=True, name="main_groups", prefix="mg_"
            )
        )
    main_specs_list.append(
        adapter.build_aggregate_main(
            tree, used_rollups, grouped=False, name="main_totals", prefix="mt_"
        )
    )

    base_identity, lookup_steps, rollup_steps, unverified = _check_baseline_keys(tree, used_rollups)
    if unverified or base_identity is None:
        return _AggregateCompiled(
            tree=tree,
            adapter=adapter,
            used_rollups=used_rollups,
            main_specs=tuple(main_specs_list),
            baseline_specs=(),
            coverage_spec=coverage_spec,
            unverified=unverified,
            strategy="group",
        )

    plan_one = _plan_strategy_one(tree)
    if plan_one is not None:
        group_plans, base_slots, field_leaf_slots = plan_one
        base_specs: list[StatementSpec] = []
        if tree.dims:
            base_specs.append(
                adapter.build_aggregate_baseline_base(
                    tree,
                    base_identity,
                    lookup_steps,
                    base_slots,
                    grouped=True,
                    name="base_groups",
                    prefix="bg_",
                )
            )
        base_specs.append(
            adapter.build_aggregate_baseline_base(
                tree,
                base_identity,
                lookup_steps,
                base_slots,
                grouped=False,
                name="base_totals",
                prefix="bt_",
            )
        )
        for rui, ru in enumerate(used_rollups):
            ru_spec, orphan_spec = adapter.build_aggregate_baseline_rollup(
                tree,
                ru,
                rollup_steps[ru.id],
                base_identity,
                lookup_steps,
                name=f"base_ru_{ru.id}",
                prefix=f"br{rui}_",
            )
            base_specs.append(ru_spec)
            base_specs.append(orphan_spec)
        return _AggregateCompiled(
            tree=tree,
            adapter=adapter,
            used_rollups=used_rollups,
            main_specs=tuple(main_specs_list),
            baseline_specs=tuple(base_specs),
            coverage_spec=coverage_spec,
            unverified=[],
            strategy="group",
            group_plans=group_plans,
            field_leaf_slots=field_leaf_slots,
        )

    # 策略 2：非线性公式按业务键逐行取回由服务端十进制计算
    needed_fields: list[FieldAt] = []
    needed_presences: list[str] = []
    for n in metric_nodes:
        for leaf in leaves(n):
            if leaf.kind == "field" and leaf.column is not None:
                needed_fields.append(leaf.column)
                if leaf.column.at != "base":
                    needed_presences.append(leaf.column.at)
    row_specs, field_idx, presence_idx = adapter.build_aggregate_baseline_rows(
        tree,
        base_identity,
        lookup_steps,
        used_rollups,
        rollup_steps,
        needed_fields,
        needed_presences,
        prefix="bs2_",
    )
    return _AggregateCompiled(
        tree=tree,
        adapter=adapter,
        used_rollups=used_rollups,
        main_specs=tuple(main_specs_list),
        baseline_specs=tuple(row_specs),
        coverage_spec=coverage_spec,
        unverified=[],
        strategy="rows",
        row_field_idx=field_idx,
        row_presence_idx=presence_idx,
    )


def _compile_detail(
    tree: Tree,
    adapter: Adapter,
    coverage_spec: StatementSpec | None,
    *,
    page_size: int | None,
    position: list[Any] | None,
) -> _DetailCompiled:
    plan = tree.plan
    effective_size = min(plan.limit, DETAIL_PAGE_DEFAULT) if page_size is None else page_size
    if effective_size < 1 or effective_size > DETAIL_PAGE_MAX:
        raise Problem("PARAM_INVALID", f"每页行数必须在 1 到 {DETAIL_PAGE_MAX} 之间")

    col_nodes = [c.value for c in tree.columns if c.value is not None]
    used_rollups = tree.rollups_for(col_nodes)
    col_by_id = {c.id: c for c in tree.columns}
    out_by_id = {o.info.id: o for o in tree.outputs}

    # 构造确定性排序键：plan.sort 之后补齐所有尚未包含的基表 grain 字段
    sort_spec: list[tuple[str, bool, str]] = []
    covered_grain_fields: set[str] = set()
    sort_field_sources: list[tuple[FieldAt, bool]] | None = []
    for sk in plan.sort:
        out = out_by_id[sk.by]
        col = col_by_id[out.source]
        dtype = col.column.field.data_type if col.column else col.value.type  # type: ignore[union-attr]
        is_desc = sk.dir == "desc"
        sort_spec.append((sk.by, is_desc, dtype))
        if col.column is not None:
            if col.column.at == "base":
                covered_grain_fields.add(col.column.field.id)
            if sort_field_sources is not None:
                sort_field_sources.append((col.column, is_desc))
        else:
            # 排序键依赖预汇总或公式时，基准须按全部过滤键排序再切片
            sort_field_sources = None

    for gi, g in enumerate(tree.grain):
        if g.id not in covered_grain_fields:
            sort_spec.append((f"grain:{gi}", False, g.data_type))
            if sort_field_sources is not None:
                sort_field_sources.append((FieldAt("base", g), False))

    parsed_position: list[Any] | None = None
    if position is not None:
        if len(position) != len(sort_spec):
            raise Problem("PARAM_INVALID", "分页游标格式不正确")
        parsed_position = [
            _parse_cursor_value(val, sort_spec[i][2]) for i, val in enumerate(position)
        ]

    main_spec = adapter.build_detail_main(
        tree, used_rollups, sort_spec, effective_size, parsed_position, prefix="md_"
    )

    base_identity, lookup_steps, rollup_steps, unverified = _check_baseline_keys(tree, used_rollups)
    if unverified or base_identity is None:
        return _DetailCompiled(
            tree=tree,
            adapter=adapter,
            used_rollups=used_rollups,
            main_specs=(main_spec,),
            baseline_specs=(),
            coverage_spec=coverage_spec,
            unverified=unverified,
            sort_spec=tuple(sort_spec),
            page_size=effective_size,
            position=parsed_position,
            baseline_mode="page",
            field_idx={},
            presence_idx={},
        )

    needed_fields: list[FieldAt] = []
    needed_presences: list[str] = []
    for col in tree.columns:
        if col.column is not None:
            needed_fields.append(col.column)
        elif col.value is not None:
            for leaf in leaves(col.value):
                if leaf.kind == "field" and leaf.column is not None:
                    needed_fields.append(leaf.column)
                    if leaf.column.at != "base":
                        needed_presences.append(leaf.column.at)

    if sort_field_sources is not None:
        base_specs, field_idx, presence_idx = adapter.build_detail_baseline_page(
            tree,
            base_identity,
            lookup_steps,
            used_rollups,
            rollup_steps,
            needed_fields,
            needed_presences,
            sort_field_sources,
            effective_size,
            parsed_position,
            prefix="bd_",
        )
        b_mode: Literal["page", "all"] = "page"
    else:
        base_specs, field_idx, presence_idx = adapter.build_aggregate_baseline_rows(
            tree,
            base_identity,
            lookup_steps,
            used_rollups,
            rollup_steps,
            needed_fields,
            needed_presences,
            prefix="bda_",
        )
        b_mode = "all"

    return _DetailCompiled(
        tree=tree,
        adapter=adapter,
        used_rollups=used_rollups,
        main_specs=(main_spec,),
        baseline_specs=tuple(base_specs),
        coverage_spec=coverage_spec,
        unverified=[],
        sort_spec=tuple(sort_spec),
        page_size=effective_size,
        position=parsed_position,
        baseline_mode=b_mode,
        field_idx=field_idx,
        presence_idx=presence_idx,
    )


def compile_members(
    analysis: Analysis,
    plan: Plan,
    catalog: Catalog,
    param_id: str,
    keyword: str | None,
    *,
    row_limits: Sequence[RowLimit] = (),
) -> Statement:
    """某个成员参数的候选值：该列去重后的非空取值。"""
    param = next((p for p in plan.params if p.id == param_id), None)
    if param is None or not isinstance(param, MemberParam):
        raise Problem("PARAM_INVALID", f"计划没有声明成员参数“{param_id}”")
    target_filter = next(
        (f for f in plan.filters if isinstance(f, FieldFilter) and f.param == param_id), None
    )
    if target_filter is None:
        raise Problem("PLAN_INVALID", "该成员参数没有对应的筛选字段")

    try:
        empty_params = ResolvedParams(values={}, bound={}, window=None)
        tree = build_tree(analysis, plan, catalog, empty_params, row_limits=row_limits)
        adapter = get_adapter(catalog.kind)
        target_table = (
            tree.base if target_filter.at == "base" else tree.lookups[target_filter.at].table
        )
        target_field = target_table.fields.get(target_filter.field)
        if target_field is None or not target_field.is_open:
            raise RuleViolation("FIELD_UNAVAILABLE", UNAVAILABLE)
        target = FieldAt(target_filter.at, target_field)
        return adapter.build_members(tree, target, keyword)
    except RuleViolation as exc:
        raise Problem(
            "PLAN_INVALID", exc.message, details={"rule": exc.rule, "plan_id": plan.id}
        ) from exc


def compile_key_stats(
    catalog: Catalog, table_id: str, groups: Sequence[Sequence[str]]
) -> list[Statement]:
    """统计若干组列的行数、不同值数和空值行数，每组一条。"""
    table = catalog.tables.get(table_id)
    if table is None:
        raise Problem("PLAN_INVALID", UNAVAILABLE, details={"rule": "FIELD_UNAVAILABLE"})
    for group in groups:
        if not group or any(fid not in table.fields for fid in group):
            raise Problem("PLAN_INVALID", UNAVAILABLE, details={"rule": "FIELD_UNAVAILABLE"})
    try:
        adapter = get_adapter(catalog.kind)
        return adapter.build_key_stats(catalog, table_id, groups)
    except RuleViolation as exc:
        raise Problem("PLAN_INVALID", exc.message, details={"rule": exc.rule}) from exc


def compile_match_stats(
    catalog: Catalog, pairs: Sequence[tuple[str, str]], samples: int
) -> list[Statement]:
    """统计多的一侧有多少行能在一的一侧找到，``samples`` 大于 0 时另取示例键。"""
    if not pairs:
        raise Problem("PARAM_INVALID", "至少需要一对键列")
    from_tables: set[str] = set()
    to_tables: set[str] = set()
    for a, b in pairs:
        fa, fb = catalog.field(a), catalog.field(b)
        if fa is None or fb is None:
            raise Problem("PLAN_INVALID", UNAVAILABLE, details={"rule": "FIELD_UNAVAILABLE"})
        from_tables.add(fa.table_id)
        to_tables.add(fb.table_id)
    if len(from_tables) != 1 or len(to_tables) != 1:
        raise Problem("PARAM_INVALID", "键对必须位于同一对表之间")
    try:
        adapter = get_adapter(catalog.kind)
        return adapter.build_match_stats(catalog, pairs, samples)
    except RuleViolation as exc:
        raise Problem("PLAN_INVALID", exc.message, details={"rule": exc.rule}) from exc


__all__ = [
    "UUID", "Assembled", "CompiledPlan", "ResolvedParams", "Results", "RowLimit", "Statement",
    "Verdict", "compile_key_stats", "compile_match_stats", "compile_members", "compile_plan",
    "resolve_params",
]  # fmt: skip
