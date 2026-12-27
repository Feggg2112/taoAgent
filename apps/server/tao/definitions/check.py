"""三类定义的前两步校验：结构和引用，见《查询与页面协议 · 校验与拒绝位置》。

只看定义本身，不查目录、不取数，前一步不过就不进入下一步。字段是否开放、关系是否已确认、
口径有没有确认属于第 3 步，由 ``query`` 检查。每条错误都带规则代码、位置和给用户看的说明。
"""

import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from tao.common.limits import (
    DEFINITIONS_MAX_BYTES,
    DEFINITIONS_MAX_PLANS,
    DEFINITIONS_MAX_WIDGETS,
)
from tao.definitions.analysis import (
    AbsoluteWindow,
    Analysis,
    Caliber,
    CaliberMetric,
    ConstTerm,
    Dimension,
    FieldBinding,
    FieldColumn,
    InputTerm,
    MeasureBinding,
    MemberParam,
    OpTerm,
    Output,
    Param,
    Plan,
    PlanCaliber,
    RefColumn,
    SearchFilter,
    SearchParam,
    TimeAllow,
    TimeParam,
    TimeWindow,
)
from tao.definitions.interaction import (
    GoToPage,
    Interaction,
    OpenPanel,
    PageScope,
    Refresh,
    ResetVariables,
    Rule,
    SetVariable,
    Variable,
)
from tao.definitions.page import (
    ActionWidget,
    ChartWidget,
    DonutWidget,
    FilterBarWidget,
    HeadingWidget,
    KpiWidget,
    PageDoc,
    SearchBoxWidget,
    SegmentFilterWidget,
    SelectFilterWidget,
    TableWidget,
    Widget,
)
from tao.definitions.schema import MODELS, DocumentKind


@dataclass(frozen=True, slots=True)
class DefinitionIssue:
    """一处错误。

    ``path`` 是在那份定义里的位置，如 ``pages.0.widgets.2.binding.value``。
    ``draft_ok`` 为真表示草稿可以这样存着，保存正式版本时才拒绝，例如空白页和还没选数据的组件。
    """

    rule: str
    message: str
    document: DocumentKind
    path: str = ""
    plan_id: str | None = None
    caliber_id: str | None = None
    page_id: str | None = None
    widget_id: str | None = None
    variable_id: str | None = None
    rule_id: str | None = None
    draft_ok: bool = False

    def to_dict(self) -> dict[str, Any]:
        """转成接口里的写法，没有的位置不写出。"""
        names = ("plan_id", "caliber_id", "page_id", "widget_id", "variable_id", "rule_id")
        out = {
            "rule": self.rule,
            "message": self.message,
            "document": self.document,
            "path": self.path or None,
        }
        return out | {n: v for n in names if (v := getattr(self, n)) is not None}


@dataclass(frozen=True, slots=True)
class Checked:
    """前两步的结果。结构不过时三份模型都为空，也不会有引用错误。"""

    issues: list[DefinitionIssue] = field(default_factory=list)
    analysis: Analysis | None = None
    page: PageDoc | None = None
    interaction: Interaction | None = None

    @property
    def can_write_draft(self) -> bool:
        """能不能写入草稿。草稿允许的问题不算。"""
        return all(x.draft_ok for x in self.issues)

    @property
    def can_save(self) -> bool:
        """前两步有没有挡住保存正式版本。口径、关系和核对另由后两步决定。"""
        return not self.issues


def check_definitions(
    analysis: Analysis | Mapping[str, Any],
    page: PageDoc | Mapping[str, Any],
    interaction: Interaction | Mapping[str, Any],
) -> Checked:
    """依次检查结构和引用。三份定义可以是 JSON，也可以是已解析的模型。"""
    given: dict[DocumentKind, Any] = {
        "analysis": analysis,
        "page": page,
        "interaction": interaction,
    }
    raws: dict[DocumentKind, Any] = {
        kind: value.to_json() if isinstance(value, MODELS[kind]) else value
        for kind, value in given.items()
    }
    issues = _limit_issues(raws)
    if issues:
        return Checked(issues)
    models: dict[DocumentKind, Any] = {}
    for kind, value in given.items():
        if isinstance(value, MODELS[kind]):
            models[kind] = value
            continue
        try:
            models[kind] = MODELS[kind].model_validate(value)
        except ValidationError as error:
            issues += structure_issues(kind, value, error)
    if issues:
        return Checked(issues)
    issues = check_references(models["analysis"], models["page"], models["interaction"])
    return Checked(issues, **models)


# ---------------------------------------------------------------- 第 1 步：结构
_UNKNOWN_WIDGET = ("union_tag_invalid", "union_tag_not_found")


def _limit_issues(raws: Mapping[DocumentKind, Any]) -> list[DefinitionIssue]:
    """总大小、计划数和组件数。先于结构检查，避免为超大的内容逐项解析。"""
    size = sum(
        len(json.dumps(x, ensure_ascii=False, separators=(",", ":")).encode())
        for x in raws.values()
    )
    if size > DEFINITIONS_MAX_BYTES:
        return [DefinitionIssue("LIMIT_EXCEEDED", "页面内容超过 1 MB，请减少组件或计划", "page")]

    def items(node: Any, key: str) -> list:
        value = node.get(key) if isinstance(node, Mapping) else None
        return value if isinstance(value, list) else []

    out = []
    if len(items(raws["analysis"], "plans")) > DEFINITIONS_MAX_PLANS:
        message = f"计划不能超过 {DEFINITIONS_MAX_PLANS} 份"
        out.append(DefinitionIssue("LIMIT_EXCEEDED", message, "analysis", "plans"))
    holders = items(raws["page"], "pages") + items(raws["page"], "panels")
    if sum(len(items(x, "widgets")) for x in holders) > DEFINITIONS_MAX_WIDGETS:
        message = f"所有页面的组件合计不能超过 {DEFINITIONS_MAX_WIDGETS} 个"
        out.append(DefinitionIssue("LIMIT_EXCEEDED", message, "page", "pages"))
    return out


def structure_issues(kind: DocumentKind, raw: Any, error: ValidationError) -> list[DefinitionIssue]:
    """把 pydantic 的错误整理成有位置的中文说明。"""
    found = _narrow(error.errors(include_url=False, include_input=False), raw, 0, ())
    return [_structure_issue(kind, raw, path, detail) for path, detail in found]


def _narrow(
    errors: Sequence[Any], node: Any, depth: int, path: tuple[str | int, ...]
) -> Iterator[tuple[tuple[str | int, ...], Any]]:
    """沿 JSON 的真实位置向下走，去掉 pydantic 插入的类型名。

    没有类型标记的联合会把每个分支的错误都列出来，这里只留最接近的一支，用户不用看无关的分支。
    """
    branches: dict[str | int, list[Any]] = defaultdict(list)
    for item in errors:
        loc = item["loc"]
        if len(loc) == depth:
            yield path, item
            continue
        step = loc[depth]
        inside = (isinstance(node, Mapping) and step in node) or (
            isinstance(node, list) and isinstance(step, int) and step < len(node)
        )
        if inside:
            branches[step].append(item)
        elif step == "[key]" or item["type"] == "missing" and len(loc) == depth + 1:
            yield (path if step == "[key]" else (*path, step)), item
        else:
            branches[f"\0{step}"].append(item)
    unions = {}
    for step, group in branches.items():
        if isinstance(step, str) and step.startswith("\0"):
            unions[step[1:]] = group
        else:
            yield from _narrow(group, node[step], depth + 1, (*path, step))
    if unions:
        tags = (
            {node.get(k) for k in ("type", "action", "kind") if isinstance(node.get(k), str)}
            if isinstance(node, Mapping)
            else set()
        )
        best = next((k for k in unions if k in tags), None) or min(
            unions, key=lambda k: len(unions[k])
        )
        yield from _narrow(unions[best], node, depth + 1, path)


def _structure_issue(
    kind: DocumentKind, raw: Any, path: tuple[str | int, ...], detail: Any
) -> DefinitionIssue:
    code, ctx = detail["type"], detail.get("ctx") or {}
    rule = "SCHEMA_INVALID"
    name = f"“{path[-1]}”" if path and isinstance(path[-1], str) else "这一项"
    if code in _UNKNOWN_WIDGET and len(path) >= 2 and path[-2] == "widgets":
        rule = "WIDGET_UNKNOWN"
        message = (
            "组件缺少类型"
            if code == "union_tag_not_found"
            else f"不认识的组件类型“{str(ctx.get('tag', ''))[:30]}”"
        )
    elif code == "missing":
        message = f"缺少{name}"
    elif code == "extra_forbidden":
        message = f"不认识的内容{name}"
    elif code == "value_error":
        message = str(ctx.get("error") or "内容不正确")
    elif code in ("too_long", "string_too_long"):
        limit = ctx.get("max_length")
        message = f"{name}超过上限 {limit}"
        rule = "LIMIT_EXCEEDED" if code == "too_long" else rule
    elif code in ("too_short", "string_too_short"):
        message = f"{name}不能为空" if ctx.get("min_length") == 1 else f"{name}数量不够"
    elif code in ("literal_error", *_UNKNOWN_WIDGET):
        message = f"{name}的取值不在允许范围内"
    elif code.startswith(("less_than", "greater_than")):
        bound = next(iter(ctx.values()), "")
        message = f"{name}不能{'大' if code.startswith('less') else '小'}于 {bound}"
    else:
        message = f"{name}的格式不正确"
    return DefinitionIssue(rule, message, kind, _dotted(path), **_owners(raw, path))


def _dotted(path: Iterable[str | int]) -> str:
    return ".".join(str(x) for x in path)


def _owners(raw: Any, path: Sequence[str | int]) -> dict[str, str]:
    """从位置反查所属的计划、组件、变量等编号，编号本身写错时不带。"""
    names = {
        "plans": "plan_id",
        "calibers": "caliber_id",
        "pages": "page_id",
        "widgets": "widget_id",
        "variables": "variable_id",
        "rules": "rule_id",
    }
    out: dict[str, str] = {}
    node = raw
    for i, step in enumerate(path):
        try:
            node = node[step]
        except (KeyError, IndexError, TypeError):
            break
        name = names.get(str(path[i - 1])) if i and isinstance(step, int) else None
        if name and isinstance(node, Mapping) and isinstance(node.get("id"), str) and node["id"]:
            out[name] = node["id"][:64]
    return out


# ---------------------------------------------------------------- 第 2 步：引用
_KINDS = {
    "heading": "标题",
    "text": "文字",
    "kpi": "指标卡",
    "chart": "图表",
    "donut": "环形图",
    "table": "表格",
    "filter_bar": "筛选条",
    "select_filter": "下拉筛选",
    "segment_filter": "分段筛选",
    "search_box": "检索框",
    "action": "按钮",
}
_EVENTS = {
    "chart": "select",
    "donut": "select",
    "table": "row_action",
    "filter_bar": "reset",
    "action": "click",
}
_VARIABLE_KINDS = {"member": "成员", "search": "检索", "time_window": "时间"}
_CONTROLS = {
    "select": "member",
    "segment": "member",
    "search": "search",
    "month": "time_window",
}
#: 行内的值能赋给哪种变量或参数：文本、整数可以当成员和检索词，周期和日期可以当时间范围
_ACCEPTS = {
    "member": {"text", "integer"},
    "search": {"text", "integer"},
    "time_window": {"period", "date"},
}
_NUMERIC = ("integer", "decimal")


def check_references(
    analysis: Analysis, page: PageDoc, interaction: Interaction
) -> list[DefinitionIssue]:
    """第 2 步：编号存在且唯一、类型相配、作用域正确。三份定义的结构必须已经通过。"""
    return [*check_analysis_references(analysis), *_Board(analysis, page, interaction).run()]


def check_analysis_references(analysis: Analysis) -> list[DefinitionIssue]:
    """只检查分析定义内部的引用，用于刚生成的计划。"""
    found = _Found("analysis")
    found.unique((c.id for c in analysis.calibers), "calibers", "口径", id_field="caliber_id")
    found.unique((p.id for p in analysis.plans), "plans", "计划", id_field="plan_id")
    first_source = analysis.plans[0].source.source_id if analysis.plans else None
    for i, caliber in enumerate(analysis.calibers):
        _check_caliber(caliber, found.at(f"calibers.{i}", caliber_id=caliber.id))
    for i, plan in enumerate(analysis.plans):
        if first_source and plan.source.source_id != first_source:
            found.add(
                "CROSS_SOURCE",
                f"计划“{plan.title}”使用了另一个数据源，一次只能使用一个数据源",
                f"plans.{i}.source.source_id",
                plan_id=plan.id,
            )
        _check_plan(plan, analysis, found.at(f"plans.{i}", plan_id=plan.id))
    return found.issues


class _Found:
    """收集错误。``at`` 得到带位置和所属编号的子收集器，共用同一个列表。"""

    def __init__(self, document: DocumentKind, base: str = "", issues=None, **ids: Any) -> None:
        self.document = document
        self.base = base
        self.issues: list[DefinitionIssue] = [] if issues is None else issues
        self.ids = ids

    def at(self, path: str, **ids: Any) -> "_Found":
        base = f"{self.base}.{path}" if self.base else path
        return _Found(self.document, base, self.issues, **(self.ids | ids))

    def of(self, **ids: Any) -> "_Found":
        """位置不变，只补充所属编号。"""
        return _Found(self.document, self.base, self.issues, **(self.ids | ids))

    def add(self, rule: str, message: str, path: str = "", **extra: Any) -> None:
        full = ".".join(x for x in (self.base, path) if x)
        self.issues.append(
            DefinitionIssue(rule, message, self.document, full, **(self.ids | extra))
        )

    def unique(
        self, ids: Iterable[str], path: str, what: str, *, id_field: str | None = None
    ) -> None:
        """同一类编号重复时，在第二次出现的位置报告。"""
        seen: set[str] = set()
        for i, key in enumerate(ids):
            if key in seen:
                extra = {id_field: key} if id_field else {}
                self.add("ID_DUPLICATE", f"{what}编号“{key}”重复", f"{path}.{i}", **extra)
            seen.add(key)


def _check_caliber(caliber: Caliber, found: _Found) -> None:
    found.unique((x.id for x in caliber.inputs), "inputs", "输入")
    found.unique((x.id for x in caliber.conditions), "conditions", "条件")
    declared = {x.id for x in caliber.inputs}
    used = set(formula_inputs(caliber.value))
    for name in sorted(used - declared):
        found.add("REF_DANGLING", f"“{caliber.term}”的公式用到了没有说明的输入", f"value.{name}")
    for i, item in enumerate(caliber.inputs):
        if item.id not in used:
            message = f"“{caliber.term}”的公式没有用到“{item.meaning}”"
            found.add("REF_UNUSED", message, f"inputs.{i}")


def formula_inputs(term: InputTerm | ConstTerm | OpTerm) -> Iterator[str]:
    """公式里出现的输入编号，按出现顺序，可能重复。"""
    if isinstance(term, InputTerm):
        yield term.input
    elif isinstance(term, OpTerm):
        for arg in term.args:
            yield from formula_inputs(arg)


def window_problem(window: TimeWindow, allow: TimeAllow) -> str | None:
    """时间范围超出参数允许的范围时返回原因。取数时提交的参数也按同一规则检查。"""
    if window.unit not in allow.units:
        return "不支持这个时间单位"
    if window.length > allow.max_length:
        return f"时间范围最多 {allow.max_length} 个周期"
    if isinstance(window, AbsoluteWindow):
        return None if allow.absolute else "不支持固定的时间"
    if not allow.min_offset <= window.offset <= allow.max_offset:
        return "时间超出允许的范围"
    return None


def _check_plan(plan: Plan, analysis: Analysis, found: _Found) -> None:
    """计划内部的节点互相引用是否成立。表、字段和关系要对照目录，不在这里检查。"""
    nodes = {
        "calibers": [x.as_ for x in plan.calibers],
        "lookups": [x.id for x in plan.lookups],
        "rollups": [x.id for x in plan.rollups],
        "filters": [x.id for x in plan.filters],
        "dimensions": [x.id for x in plan.dimensions],
        "metrics": [x.id for x in plan.metrics],
        "columns": [x.id for x in plan.columns],
        "params": [x.id for x in plan.params],
        "outputs": [x.id for x in plan.outputs],
    }
    for name, ids in nodes.items():
        found.unique(ids, name, "节点")
    seen_measures: set[str] = set()
    for i, rollup in enumerate(plan.rollups):
        for j, measure in enumerate(rollup.measures):
            if measure.id in seen_measures:
                found.add(
                    "ID_DUPLICATE",
                    f"预汇总编号“{measure.id}”重复",
                    f"rollups.{i}.measures.{j}",
                )
            seen_measures.add(measure.id)
    found.unique((c.caliber_id for c in plan.calibers), "calibers", "口径", id_field="caliber_id")
    found.unique(plan.base.grain, "base.grain", "粒度字段")

    places = {"base", *nodes["lookups"]}
    params = {x.id: x for x in plan.params}
    filters = {x.id: x for x in plan.filters}
    measures = {m.id for r in plan.rollups for m in r.measures}

    def place(at: str, path: str) -> None:
        if at not in places:
            found.add("REF_DANGLING", "计划引用了不存在的关联", path)

    for i, item in enumerate(plan.filters):
        spot = f"filters.{i}"
        for j, target in enumerate(item.targets if isinstance(item, SearchFilter) else ()):
            place(target.at, f"{spot}.targets.{j}.at")
        if not isinstance(item, SearchFilter):
            place(item.at, f"{spot}.at")
        if item.param is None:
            continue
        param = params.get(item.param)
        want = {"search": "search", "in_window": "time_window"}.get(item.op, "member")
        if param is None:
            found.add("REF_DANGLING", "条件引用了不存在的参数", f"{spot}.param")
        elif param.type != want:
            message = (
                f"条件需要{_VARIABLE_KINDS[want]}参数，引用的是{_VARIABLE_KINDS[param.type]}参数"
            )
            found.add("TYPE_MISMATCH", message, f"{spot}.param")
    used = {x.param for x in plan.filters}
    for i, param in enumerate(plan.params):
        if param.id not in used:
            found.add("REF_UNUSED", "参数没有对应的条件，改动它不会有任何效果", f"params.{i}")
        if isinstance(param, TimeParam):
            if param.allow.min_offset > param.allow.max_offset:
                found.add("PARAM_INVALID", "时间允许范围的起点不能晚于终点", f"params.{i}.allow")
            elif param.default:
                problem = window_problem(param.default, param.allow)
                if problem:
                    found.add("PARAM_INVALID", f"默认时间不正确：{problem}", f"params.{i}.default")
        elif isinstance(param, MemberParam) and param.default is not None:
            if len(param.default) > param.allow.max_items:
                found.add(
                    "PARAM_INVALID",
                    f"默认成员不能超过 {param.allow.max_items} 个",
                    f"params.{i}.default",
                )
        elif isinstance(param, SearchParam) and param.default is not None:
            if len(param.default) > param.allow.max_length:
                found.add(
                    "PARAM_INVALID",
                    f"默认检索词不能超过 {param.allow.max_length} 个字",
                    f"params.{i}.default",
                )
    for i, item in enumerate(plan.dimensions):
        place(item.at, f"dimensions.{i}.at")
    for i, item in enumerate(plan.columns):
        if isinstance(item, FieldColumn):
            place(item.at, f"columns.{i}.at")
        elif item.ref not in measures | set(nodes["calibers"]):
            found.add("REF_DANGLING", "明细列引用了不存在的计算结果", f"columns.{i}.ref")

    for i, item in enumerate(plan.calibers):
        _check_plan_caliber(item, analysis, filters, places, measures, found.at(f"calibers.{i}"))
    bound = {x.caliber_id for x in plan.calibers}
    for i, metric in enumerate(plan.metrics):
        if isinstance(metric, CaliberMetric) and metric.caliber_id not in bound:
            message = "指标引用的口径在这份计划里没有对应关系"
            found.add("REF_DANGLING", message, f"metrics.{i}", caliber_id=metric.caliber_id)
    _check_outputs(plan, found)


def _check_plan_caliber(
    item: PlanCaliber,
    analysis: Analysis,
    filters: Mapping[str, Any],
    places: set[str],
    measures: set[str],
    found: _Found,
) -> None:
    """口径的每一项都要有对应，缺一项就不能执行；也不能对应到口径里没有的项。"""
    caliber = analysis.caliber(item.caliber_id)
    if caliber is None:
        found.add(
            "REF_DANGLING", "计划引用了不存在的口径", "caliber_id", caliber_id=item.caliber_id
        )
        return
    found = found.of(caliber_id=caliber.id)
    inputs = {x.id: x.meaning for x in caliber.inputs}
    conditions = {x.id: x.meaning for x in caliber.conditions}
    missing = [f"inputs.{k}" for k in inputs if k not in item.inputs]
    missing += [f"conditions.{k}" for k in conditions if k not in item.conditions]
    for path in missing:
        name = (inputs | conditions)[path.partition(".")[2]]
        message = f"“{caliber.term}”需要的“{name}”没有对应的数据"
        found.add("CALIBER_INPUT_MISSING", message, path)
    if caliber.period_by and item.period is None:
        message = f"“{caliber.term}”按“{caliber.period_by}”归期，计划里没有对应的时间条件"
        found.add("CALIBER_INPUT_MISSING", message, "period")
    for path in [f"inputs.{k}" for k in item.inputs if k not in inputs] + [
        f"conditions.{k}" for k in item.conditions if k not in conditions
    ]:
        found.add("REF_DANGLING", f"“{caliber.term}”没有这一项", path)
    for key, binding in item.inputs.items():
        if isinstance(binding, FieldBinding) and binding.at not in places:
            found.add("REF_DANGLING", "计划引用了不存在的关联", f"inputs.{key}.at")
        if isinstance(binding, MeasureBinding) and binding.ref not in measures:
            found.add("REF_DANGLING", "计划引用了不存在的预汇总", f"inputs.{key}.ref")
    for key, filter_id in item.conditions.items():
        target = filters.get(filter_id)
        if target is None:
            found.add("REF_DANGLING", "口径的条件没有对应的过滤", f"conditions.{key}")
        elif target.param is not None:
            # 参数为空时条件不生效，口径里“必须满足”的条件就会被页面关掉
            message = f"“{caliber.term}”的条件必须固定，不能由页面筛选控制"
            found.add("TYPE_MISMATCH", message, f"conditions.{key}")
    if item.period is not None:
        target = filters.get(item.period)
        if target is None:
            found.add("REF_DANGLING", "归期没有对应的时间条件", "period")
        elif target.op != "in_window":
            found.add("TYPE_MISMATCH", "归期必须对应一个时间范围条件", "period")


def _check_outputs(plan: Plan, found: _Found) -> None:
    dimensions = {x.id: x for x in plan.dimensions}
    metrics = {x.id: x for x in plan.metrics}
    columns = {x.id: x for x in plan.columns}
    nodes: dict[str, Any] = dimensions | metrics | columns
    for i, out in enumerate(plan.outputs):
        node, spot = nodes.get(out.from_), f"outputs.{i}"
        if node is None:
            found.add("REF_DANGLING", f"“{out.label}”没有对应的分组、指标或列", f"{spot}.from")
            continue
        computed = out.from_ in metrics or isinstance(node, RefColumn)
        if (out.from_ in dimensions and out.role != "dimension") or (
            computed and out.role != "metric"
        ):
            found.add("TYPE_MISMATCH", f"“{out.label}”的用途与来源不符", f"{spot}.role")
        if isinstance(node, Dimension) and (node.bucket is not None) != (out.type == "period"):
            message = f"“{out.label}”按时间归并时类型应为周期，否则不能用周期"
            found.add("TYPE_MISMATCH", message, f"{spot}.type")
        if computed and out.type not in _NUMERIC:
            found.add("TYPE_MISMATCH", f"“{out.label}”是计算结果，应为数值", f"{spot}.type")
        if out.unit and out.type not in _NUMERIC:
            found.add("TYPE_MISMATCH", f"“{out.label}”不是数值，不能带金额单位", f"{spot}.unit")

    if plan.mode == "detail" and plan.totals:
        found.add("TYPE_MISMATCH", "明细计划不能计算总计行", "totals")

    outputs = {x.id: x for x in plan.outputs}
    found.unique((x.by for x in plan.sort), "sort", "排序")
    sorted_by = set()
    for i, key in enumerate(plan.sort):
        if key.by not in outputs:
            found.add("OUTPUT_DANGLING", "排序用到了不存在的输出", f"sort.{i}.by")
        else:
            sorted_by.add(outputs[key.by].from_)
    if plan.mode == "aggregate":
        # 每个分组字段都参与排序，才不会有两组并列、每次顺序不同
        unique = set(dimensions) <= sorted_by
    else:
        fields = {
            c.field
            for c in plan.columns
            if isinstance(c, FieldColumn) and c.at == "base" and c.id in sorted_by
        }
        unique = set(plan.base.grain) <= fields
    if not unique:
        need = "全部分组字段" if plan.mode == "aggregate" else "能认出一行的列"
        found.add("SORT_NOT_UNIQUE", f"“{plan.title}”的排序要包含{need}，否则顺序不固定", "sort")


@dataclass(frozen=True, slots=True)
class _Placed:
    """一个组件和它所在的位置。``page_id`` 与 ``panel_id`` 恰有一个。"""

    widget: Widget
    path: str
    page_id: str | None
    panel_id: str | None
    plan: Plan | None

    @property
    def name(self) -> str:
        props = self.widget.props
        title = getattr(props, "title", None) or getattr(props, "label", None)
        if isinstance(self.widget, HeadingWidget):
            title = props.text
        return _KINDS[self.widget.type] + (f"“{title}”" if title else "")

    @property
    def unbound(self) -> bool:
        """需要数据但还没有选。由 ``WIDGET_UNBOUND`` 统一报告，不再重复报告由此引起的问题。"""
        return hasattr(self.widget, "binding") and self.widget.binding is None

    def param(self, param_id: str) -> Param | None:
        return next((x for x in self.plan.params if x.id == param_id), None) if self.plan else None

    def output(self, output_id: str) -> Output | None:
        return _output(self.plan, output_id)


def _output(plan: Plan | None, output_id: str) -> Output | None:
    return next((x for x in plan.outputs if x.id == output_id), None) if plan else None


class _Board:
    """页面定义和交互定义的引用检查。"""

    def __init__(self, analysis: Analysis, page: PageDoc, interaction: Interaction) -> None:
        self.analysis = analysis
        self.page = page
        self.interaction = interaction
        self.on_page = _Found("page")
        self.on_rule = _Found("interaction")
        self.pages = {x.id for x in page.pages}
        self.panels = {x.id for x in page.panels}
        self.variables: dict[str, Variable] = {x.id: x for x in interaction.variables}
        self.placed: list[_Placed] = []
        for group, holders in (("pages", page.pages), ("panels", page.panels)):
            for i, holder in enumerate(holders):
                where = (holder.id, None) if group == "pages" else (None, holder.id)
                for j, widget in enumerate(holder.widgets):
                    binding = getattr(widget, "binding", None)
                    plan = analysis.plan(binding.plan_id) if binding else None
                    path = f"{group}.{i}.widgets.{j}"
                    self.placed.append(_Placed(widget, path, *where, plan))
        self.widgets = {x.widget.id: x for x in self.placed}
        # 面板从哪些页打开，决定页面级变量能不能控制面板里的组件
        self.openers: dict[str, set[str | None]] = defaultdict(set)
        for rule in interaction.rules:
            source = self.widgets.get(rule.on.widget_id)
            if isinstance(rule.do, OpenPanel) and source:
                self.openers[rule.do.panel_id].add(source.page_id)

    def run(self) -> list[DefinitionIssue]:
        self._ids()
        self._holders()
        for item in self.placed:
            self._widget(item)
        for i, variable in enumerate(self.interaction.variables):
            self._variable(variable, f"variables.{i}")
        self._conflicts()
        for i, rule in enumerate(self.interaction.rules):
            self._rule(rule, self.on_rule.at(f"rules.{i}", rule_id=rule.id))
        return [*self.on_page.issues, *self.on_rule.issues]

    def _ids(self) -> None:
        """页、面板、组件、变量和规则的编号在一个看板内唯一。"""
        self.on_page.unique((x.id for x in self.page.pages), "pages", "页面", id_field="page_id")
        self.on_page.unique((x.id for x in self.page.panels), "panels", "面板")
        self.on_rule.unique(
            (x.id for x in self.interaction.variables),
            "variables",
            "变量",
            id_field="variable_id",
        )
        self.on_rule.unique(
            (x.id for x in self.interaction.rules), "rules", "规则", id_field="rule_id"
        )
        seen: set[str] = set()
        for item in self.placed:
            key = item.widget.id
            if key in seen:
                self.on_page.add("ID_DUPLICATE", f"组件编号“{key}”重复", item.path, widget_id=key)
            seen.add(key)

    def _holders(self) -> None:
        if not self.page.pages:
            self.on_page.add("EMPTY_PAGE", "还没有页面", "pages", draft_ok=True)
        for i, page in enumerate(self.page.pages):
            if not page.widgets:
                message = f"页面“{page.title}”还没有组件"
                self.on_page.add(
                    "EMPTY_PAGE", message, f"pages.{i}", page_id=page.id, draft_ok=True
                )
        for i, panel in enumerate(self.page.panels):
            if not panel.widgets:
                message = f"面板“{panel.title}”还没有组件"
                self.on_page.add("EMPTY_PAGE", message, f"panels.{i}", draft_ok=True)

    # ------------------------------------------------ 组件
    def _widget(self, item: _Placed) -> None:
        widget = item.widget
        found = self.on_page.at(item.path, widget_id=widget.id, page_id=item.page_id)
        if item.unbound:
            found.add("WIDGET_UNBOUND", f"{item.name}还没有选择数据", "binding", draft_ok=True)
        elif getattr(widget, "binding", None) and item.plan is None:
            found.add(
                "OUTPUT_DANGLING",
                f"{item.name}绑定的计划不存在",
                "binding.plan_id",
                plan_id=widget.binding.plan_id,
            )
        elif isinstance(widget, KpiWidget):
            self._kpi(item, found.of(plan_id=item.plan.id))
        elif isinstance(widget, ChartWidget | DonutWidget):
            self._chart(item, found.of(plan_id=item.plan.id))
        elif isinstance(widget, TableWidget):
            binding = widget.binding
            bound = found.of(plan_id=item.plan.id)
            bound.unique(binding.columns, "binding.columns", "列")
            for i, output_id in enumerate(binding.columns):
                self._need_output(item, output_id, f"binding.columns.{i}", bound)
        if isinstance(widget, HeadingWidget) and widget.props.caliber_id:
            if self.analysis.caliber(widget.props.caliber_id) is None:
                found.add(
                    "REF_DANGLING",
                    f"{item.name}引用的口径不存在",
                    "props.caliber_id",
                    caliber_id=widget.props.caliber_id,
                )
        self._controls(item, found)
        self._highlight(item, found)

    def _need_output(
        self, item: _Placed, output_id: str, path: str, found: _Found
    ) -> Output | None:
        out = item.output(output_id)
        if out is None:
            found.add("OUTPUT_DANGLING", f"{item.name}绑定的输出不存在", path)
        return out

    def _kpi(self, item: _Placed, found: _Found) -> None:
        out = self._need_output(item, item.widget.binding.value, "binding.value", found)
        if out and (out.role != "metric" or out.type not in _NUMERIC):
            message = f"{item.name}需要一个数值，“{out.label}”不是数值"
            found.add("TYPE_MISMATCH", message, "binding.value")
        if not item.plan.totals:
            message = f"{item.name}要显示总计，但计划“{item.plan.title}”没有总计"
            found.add("TOTAL_MISSING", message, "binding.rows")

    def _chart(self, item: _Placed, found: _Found) -> None:
        binding, plan = item.widget.binding, item.plan
        category = self._need_output(item, binding.category, "binding.category", found)
        if category and category.role != "dimension":
            message = f"{item.name}的分类不能用“{category.label}”，请选择分组字段"
            found.add("TYPE_MISMATCH", message, "binding.category")
        found.unique(binding.values, "binding.values", "数值")
        for i, output_id in enumerate(binding.values):
            out = self._need_output(item, output_id, f"binding.values.{i}", found)
            if out and (out.role != "metric" or out.type not in _NUMERIC):
                message = f"{item.name}的数值不能用“{out.label}”"
                found.add("TYPE_MISMATCH", message, f"binding.values.{i}")
        # 明细一次只有一页，多个分组会让同一分类出现多次，画出来都会让人看错
        if plan.mode == "detail" or len(plan.dimensions) > 1:
            message = f"{item.name}需要只有一个分组字段的统计，不能用“{plan.title}”"
            found.add("TYPE_MISMATCH", message, "binding.plan_id")

    def _controls(self, item: _Placed, found: _Found) -> None:
        """筛选控件与变量类型相配，页面级变量的控件只能放在那一页。"""
        widget = item.widget
        if isinstance(widget, FilterBarWidget):
            controls = [
                (c.variable_id, _CONTROLS[c.kind], f"props.controls.{i}.variable_id")
                for i, c in enumerate(widget.props.controls)
            ]
            found.unique((x[0] for x in controls), "props.controls", "控件的变量")
        elif isinstance(widget, SelectFilterWidget | SegmentFilterWidget):
            controls = [(widget.props.variable_id, "member", "props.variable_id")]
        elif isinstance(widget, SearchBoxWidget):
            controls = [(widget.props.variable_id, "search", "props.variable_id")]
        else:
            return
        for variable_id, want, path in controls:
            variable = self._need_variable(item, variable_id, path, found)
            if variable and variable.type != want:
                message = (
                    f"{item.name}的控件用于{_VARIABLE_KINDS[want]}，"
                    f"“{variable.label}”是{_VARIABLE_KINDS[variable.type]}"
                )
                found.add("TYPE_MISMATCH", message, path)

    def _highlight(self, item: _Placed, found: _Found) -> None:
        variable_id = getattr(item.widget.props, "highlight_variable_id", None)
        if not variable_id:
            return
        path = "props.highlight_variable_id"
        variable = self._need_variable(item, variable_id, path, found)
        if not variable or not item.plan:
            return
        binding = item.widget.binding
        names = binding.columns if isinstance(item.widget, TableWidget) else [binding.category]
        types = {o.type for x in names if (o := item.output(x)) and o.role != "metric"}
        if types and not types & _ACCEPTS[variable.type]:
            message = f"{item.name}不能按“{variable.label}”高亮，两者类型不同"
            found.add("TYPE_MISMATCH", message, path)

    def _need_variable(
        self, item: _Placed, variable_id: str, path: str, found: _Found
    ) -> Variable | None:
        variable = self.variables.get(variable_id)
        if variable is None:
            found.add("REF_DANGLING", f"{item.name}使用的变量不存在", path, variable_id=variable_id)
        elif not self._reaches(variable, item):
            message = f"“{variable.label}”只属于另一页，不能用在{item.name}"
            found.add("SCOPE_VIOLATION", message, path, variable_id=variable_id)
        return variable

    # ------------------------------------------------ 变量
    def _reaches(self, variable: Variable, item: _Placed) -> bool:
        """变量的作用域是否包含这个组件。

        面板里的组件只有在面板全部从这一页打开时，才算属于这一页。
        """
        if not isinstance(variable.scope, PageScope):
            return True
        page_id = variable.scope.page_id
        if item.page_id is not None:
            return item.page_id == page_id
        return self.openers.get(item.panel_id or "") == {page_id}

    def _variable(self, variable: Variable, path: str) -> None:
        found = self.on_rule.at(path, variable_id=variable.id)
        if isinstance(variable.scope, PageScope) and variable.scope.page_id not in self.pages:
            found.add(
                "REF_DANGLING",
                f"“{variable.label}”所属的页面不存在",
                "scope.page_id",
                page_id=variable.scope.page_id,
            )
            return
        if variable.type == "member":
            source = variable.members_from
            plan = self.analysis.plan(source.plan_id)
            param = (
                next((x for x in plan.params if x.id == source.param_id), None) if plan else None
            )
            if param is None:
                message = f"“{variable.label}”的候选值来源不存在"
                found.add("PARAM_MISSING", message, "members_from", plan_id=source.plan_id)
            elif param.type != "member":
                message = f"“{variable.label}”的候选值要取自成员参数"
                found.add("TYPE_MISMATCH", message, "members_from", plan_id=source.plan_id)
        pairs = [(x.widget_id, x.param_id) for x in variable.targets]
        found.unique((f"{w} {p}" for w, p in pairs), "targets", "控制目标")
        for i, (widget_id, param_id) in enumerate(pairs):
            spot = f"targets.{i}"
            item = self.widgets.get(widget_id)
            here = found.at(spot, widget_id=widget_id)
            if item is None:
                here.add("REF_DANGLING", f"“{variable.label}”控制的组件不存在", "widget_id")
                continue
            if not self._reaches(variable, item):
                message = f"“{variable.label}”只属于一页，不能控制其他页的{item.name}"
                here.add("SCOPE_VIOLATION", message, "widget_id")
            self._need_param(item, param_id, variable, f"“{variable.label}”", here)

    def _need_param(
        self, item: _Placed, param_id: str, variable: Variable, who: str, found: _Found
    ) -> None:
        # 还没选数据或计划不存在时，组件一侧已经报告过
        if item.unbound or (getattr(item.widget, "binding", None) and not item.plan):
            return
        plan_extra = {"plan_id": item.plan.id} if item.plan else {}
        param = item.param(param_id)
        if param is None:
            message = f"{who}要控制的参数，{item.name}并没有"
            found.add("PARAM_MISSING", message, "param_id", **plan_extra)
        elif param.type != variable.type:
            message = (
                f"{who}是{_VARIABLE_KINDS[variable.type]}，"
                f"不能控制{item.name}的{_VARIABLE_KINDS[param.type]}参数"
            )
            found.add("TYPE_MISMATCH", message, "param_id", **plan_extra)
        elif variable.default is not None:
            if isinstance(param, TimeParam):
                problem = window_problem(variable.default, param.allow)
                if problem:
                    found.add(
                        "PARAM_INVALID",
                        f"{who}的默认时间超出{item.name}允许的范围：{problem}",
                        "param_id",
                        **plan_extra,
                    )
            elif isinstance(param, MemberParam) and len(variable.default) > param.allow.max_items:
                found.add(
                    "PARAM_INVALID",
                    f"{who}的默认成员超过{item.name}允许的上限 {param.allow.max_items}",
                    "param_id",
                    **plan_extra,
                )
            elif isinstance(param, SearchParam) and len(variable.default) > param.allow.max_length:
                found.add(
                    "PARAM_INVALID",
                    f"{who}的默认检索词超过{item.name}允许的长度 {param.allow.max_length}",
                    "param_id",
                    **plan_extra,
                )

    def _conflicts(self) -> None:
        """同一个组件的同一个参数只能由一个变量控制，避免先后覆盖。"""
        owner: dict[tuple[str, str], Variable] = {}
        for i, variable in enumerate(self.interaction.variables):
            for j, target in enumerate(variable.targets):
                key = (target.widget_id, target.param_id)
                first = owner.setdefault(key, variable)
                if first is not variable:
                    item = self.widgets.get(target.widget_id)
                    name = item.name if item else "同一组件"
                    message = f"{name}的同一个条件同时被“{first.label}”和“{variable.label}”控制"
                    self.on_rule.add(
                        "PARAM_CONFLICT",
                        message,
                        f"variables.{i}.targets.{j}",
                        variable_id=variable.id,
                        widget_id=target.widget_id,
                    )

    # ------------------------------------------------ 规则
    def _rule(self, rule: Rule, found: _Found) -> None:
        item = self.widgets.get(rule.on.widget_id)
        if item is None:
            found.add(
                "REF_DANGLING", "触发交互的组件不存在", "on.widget_id", widget_id=rule.on.widget_id
            )
            return
        found = found.of(widget_id=item.widget.id)
        if _EVENTS.get(item.widget.type) != rule.on.event:
            found.add("EVENT_UNSUPPORTED", f"{item.name}不支持这个事件", "on.event")
            return
        if not self._allowed(rule, item):
            found.add("EVENT_UNSUPPORTED", f"{item.name}不能触发这个动作", "do.action")
            return
        do = rule.do
        if isinstance(do, SetVariable):
            self._set_variable(do, item, found)
        elif isinstance(do, ResetVariables):
            found.unique(do.variable_ids, "do.variable_ids", "变量", id_field="variable_id")
            for i, variable_id in enumerate(do.variable_ids):
                self._need_variable(item, variable_id, f"do.variable_ids.{i}", found)
        elif isinstance(do, OpenPanel):
            self._open_panel(do, item, found)
        elif isinstance(do, GoToPage) and do.page_id not in self.pages:
            found.add(
                "REF_DANGLING", f"{item.name}要打开的页面不存在", "do.page_id", page_id=do.page_id
            )

    @staticmethod
    def _allowed(rule: Rule, item: _Placed) -> bool:
        """每种事件能做什么：重置只恢复变量，按钮只有刷新和换页，点选行才有值可以传。"""
        do = rule.do
        if isinstance(item.widget, ActionWidget):
            return isinstance(do, Refresh if item.widget.props.kind == "refresh" else GoToPage)
        if rule.on.event == "reset":
            return isinstance(do, ResetVariables)
        return True

    def _row_value(
        self, item: _Placed, output_id: str, want: str | None, path: str, found: _Found
    ) -> None:
        """从被点中的一行取值。``want`` 是接收方的类型，为空表示只作标题显示。"""
        if item.unbound or not item.plan:
            return
        out = item.output(output_id)
        if out is None:
            found.add("OUTPUT_DANGLING", f"{item.name}没有这个输出，点击时取不到值", path)
        elif want and (out.role == "metric" or out.type not in _ACCEPTS[want]):
            message = f"{item.name}的“{out.label}”不能作为{_VARIABLE_KINDS[want]}条件"
            found.add("TYPE_MISMATCH", message, path)

    def _set_variable(self, do: SetVariable, item: _Placed, found: _Found) -> None:
        variable = self._need_variable(item, do.variable_id, "do.variable_id", found)
        want = variable.type if variable else None
        self._row_value(item, do.from_output, want, "do.from_output", found)

    def _open_panel(self, do: OpenPanel, item: _Placed, found: _Found) -> None:
        if do.panel_id not in self.panels:
            found.add("REF_DANGLING", f"{item.name}要打开的面板不存在", "do.panel_id")
            return
        if do.title_output:
            self._row_value(item, do.title_output, None, "do.title_output", found)
        if do.back and do.back.focus_widget_id not in self.widgets:
            message = "关闭面板后要回到的组件不存在"
            found.add("REF_DANGLING", message, "do.back.focus_widget_id")
        given = Counter((x.widget_id, x.param_id) for x in do.map)
        for i, entry in enumerate(do.map):
            spot = f"do.map.{i}"
            target = self.widgets.get(entry.widget_id)
            if given[(entry.widget_id, entry.param_id)] > 1:
                given[(entry.widget_id, entry.param_id)] = 0
                found.add("PARAM_CONFLICT", "同一个参数传了两次", spot)
            if target is None:
                found.add("REF_DANGLING", "要传值的组件不存在", f"{spot}.widget_id")
                continue
            if target.panel_id != do.panel_id:
                message = f"{target.name}不在这个面板里，不能传值"
                found.add("SCOPE_VIOLATION", message, f"{spot}.widget_id")
                continue
            if target.unbound or not target.plan:
                continue
            param = target.param(entry.param_id)
            if param is None:
                message = f"{target.name}没有要传入的参数"
                found.add("PARAM_MISSING", message, f"{spot}.param_id")
            elif entry.from_output:
                self._row_value(item, entry.from_output, param.type, f"{spot}.from_output", found)
            elif not item.unbound and item.plan:
                source = item.param(entry.from_param or "")
                if source is None:
                    message = f"{item.name}没有要传出的参数"
                    found.add("PARAM_MISSING", message, f"{spot}.from_param")
                elif source.type != param.type:
                    message = "传出和传入的参数类型不同"
                    found.add("TYPE_MISMATCH", message, f"{spot}.from_param")
