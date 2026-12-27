"""根据属性面板或助手的选择生成计划，以及换绑字段和更换数据源。

编号、来源、单位、参数范围和行数上限都由服务端写入。本模块只看目录快照，不直接查库。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import TypeAdapter, ValidationError

from tao.catalog.resolve import Catalog, FieldInfo, RelationInfo, TableInfo
from tao.common.errors import Problem
from tao.common.ids import encode_id, new_local_id, new_uuid
from tao.common.limits import AGGREGATE_MAX_GROUPS, DETAIL_PAGE_MAX
from tao.definitions.analysis import (
    AbsoluteWindow,
    Analysis,
    Caliber,
    CaliberConfirmed,
    CaliberInput,
    CaliberMetric,
    Dimension,
    FieldBinding,
    FieldColumn,
    FieldFilter,
    InputTerm,
    Lookup,
    Measure,
    MeasureBinding,
    MemberAllow,
    MemberParam,
    Output,
    Plan,
    PlanBase,
    PlanCaliber,
    PlanSource,
    RefColumn,
    RelativeWindow,
    Rollup,
    RollupFilter,
    RowBinding,
    SearchAllow,
    SearchFilter,
    SearchParam,
    SearchTarget,
    SortKey,
    TimeAllow,
    TimeParam,
    TimeUnit,
    TimeWindow,
    Unit,
)
from tao.definitions.check import check_analysis_references
from tao.query import calibers as caliber_mod
from tao.query.plan_check import check_analysis
from tao.query.tree import NUMERIC, TEMPORAL

_WINDOW_ADAPTER: TypeAdapter[TimeWindow] = TypeAdapter(TimeWindow)
_ALL_TIME_UNITS: tuple[TimeUnit, ...] = ("day", "week", "month", "quarter", "year")
_MAX_PATH_DEPTH = 8
_MAX_FOUND_PATHS = 20
_DEFAULT_AGG_LIMIT = 200


# ---------------------------------------------------------------- 公共辅助
def _label(text: str, *, fallback: str = "项") -> str:
    """规范化为满足 ``Label`` 长度约束（1..60）的显示名。"""
    cleaned = " ".join((text or "").split())
    return (cleaned[:60].strip()) or fallback


def _open_table(catalog: Catalog, table_id: str) -> TableInfo | None:
    table = catalog.tables.get(table_id)
    return table if table is not None and table.is_open else None


def _open_field(catalog: Catalog, field_id: str) -> tuple[TableInfo, FieldInfo] | None:
    found = catalog.field(field_id)
    if found is None or not found.is_open:
        return None
    table = _open_table(catalog, found.table_id)
    if table is None:
        return None
    return table, found


def _usable_relations(catalog: Catalog) -> list[RelationInfo]:
    """返回目录中已确认、方向合法且两端表与键列均已开放的关系。"""
    usable: list[RelationInfo] = []
    for rel in catalog.relations.values():
        if rel.decision != "confirmed":
            continue
        if rel.cardinality not in ("many_to_one", "one_to_one"):
            continue
        left = _open_table(catalog, rel.from_table)
        right = _open_table(catalog, rel.to_table)
        if left is None or right is None:
            continue
        if all(
            (fa := left.fields.get(a)) is not None
            and fa.is_open
            and (fb := right.fields.get(b)) is not None
            and fb.is_open
            for a, b in rel.pairs
        ):
            usable.append(rel)
    return usable


def _find_paths(catalog: Catalog, start_table: str, end_table: str) -> list[list[str]]:
    """沿已确认多对一/一对一关系搜索全部简单路径（最多 8 跳，最多返回 20 条）。"""
    if start_table == end_table:
        return [[]]
    adj: dict[str, list[RelationInfo]] = {}
    for rel in _usable_relations(catalog):
        adj.setdefault(rel.from_table, []).append(rel)

    found: list[list[str]] = []

    def dfs(curr: str, visited: set[str], acc: list[str]) -> None:
        if len(found) >= _MAX_FOUND_PATHS:
            return
        if len(acc) >= _MAX_PATH_DEPTH:
            return
        for rel in adj.get(curr, ()):
            nxt = rel.to_table
            if nxt in visited:
                continue
            acc.append(rel.id)
            if nxt == end_table:
                found.append(list(acc))
            else:
                visited.add(nxt)
                dfs(nxt, visited, acc)
                visited.remove(nxt)
            acc.pop()

    dfs(start_table, {start_table}, [])
    return found


def _validate_explicit_path(
    catalog: Catalog, relation_ids: Sequence[str], start_table: str, end_table: str
) -> list[str]:
    """校验调用方显式指定的路径是否逐跳已确认、开放且首尾相连。"""
    if not relation_ids or len(relation_ids) > _MAX_PATH_DEPTH:
        raise Problem("PLAN_INVALID", "所选的关联路径无效")
    curr = start_table
    visited = {start_table}
    for rid in relation_ids:
        rel = catalog.relations.get(rid)
        if rel is None or rel.decision != "confirmed":
            raise Problem(
                "RELATION_UNCONFIRMED",
                "所选路径中的关系尚未确认",
                details={"relation_id": rid},
            )
        if rel.cardinality not in ("many_to_one", "one_to_one") or rel.from_table != curr:
            raise Problem("PLAN_INVALID", "所选关联路径方向不正确或没有首尾相连")
        left = _open_table(catalog, rel.from_table)
        right = _open_table(catalog, rel.to_table)
        if left is None or right is None:
            raise Problem(
                "RELATION_UNCONFIRMED",
                "所选路径中的关系表未开放",
                details={"relation_id": rid},
            )
        if any(
            (fa := left.fields.get(a)) is None
            or not fa.is_open
            or (fb := right.fields.get(b)) is None
            or not fb.is_open
            for a, b in rel.pairs
        ):
            raise Problem(
                "RELATION_UNCONFIRMED",
                "所选路径中的关系键列未开放",
                details={"relation_id": rid},
            )
        if rel.to_table in visited:
            raise Problem("PLAN_INVALID", "所选关联路径存在环路")
        visited.add(rel.to_table)
        curr = rel.to_table
    if curr != end_table:
        raise Problem("PLAN_INVALID", "所选关联路径的终点与字段所在表不一致")
    return list(relation_ids)


def _path_label(catalog: Catalog, path: Sequence[str]) -> str:
    """把一条关系路径写成面向用户的中文说明，两表间存在多条关系时附带关联列。"""
    if not path:
        return ""
    confirmed_by_pair: dict[tuple[str, str], int] = {}
    for rel in catalog.relations.values():
        if rel.decision == "confirmed":
            key = (rel.from_table, rel.to_table)
            confirmed_by_pair[key] = confirmed_by_pair.get(key, 0) + 1

    parts: list[str] = []
    first_rel = catalog.relations.get(path[0])
    if first_rel is not None:
        start = _open_table(catalog, first_rel.from_table)
        parts.append(start.display_name if start else "不可用的表")
    for rid in path:
        rel = catalog.relations.get(rid)
        if rel is None:
            parts.append("不可用的表")
            continue
        target = _open_table(catalog, rel.to_table)
        name = target.display_name if target else "不可用的表"
        if confirmed_by_pair.get((rel.from_table, rel.to_table), 0) > 1:
            left = _open_table(catalog, rel.from_table)
            cols = [
                left.fields[a].display_name
                for a, _ in rel.pairs
                if left and a in left.fields and left.fields[a].is_open
            ]
            if cols:
                name += f"（按{'、'.join(cols)}）"
        parts.append(name)
    return " → ".join(parts)


def _resolve_field_path(
    catalog: Catalog,
    base_table: TableInfo,
    field: FieldInfo,
    explicit_paths: Mapping[str, list[str]],
    *,
    allow_rollup: bool = False,
) -> tuple[str, list[str]]:
    """确定从基表访问目标字段的方式，返回 ``("base"|"lookup"|"rollup", relation_ids)``。

    Raises:
        Problem: 无已确认路径 ``RELATION_UNCONFIRMED``；多条可行路径 ``STATE_CONFLICT``。
    """
    if field.table_id == base_table.id:
        return "base", []

    target_table = _open_table(catalog, field.table_id)
    assert target_table is not None

    chosen = explicit_paths.get(field.id)
    if chosen is not None:
        # 若支持 rollup 且显式路径从目标表指向基表，则按 rollup 校验，否则按 lookup 校验
        first_rel = catalog.relations.get(chosen[0]) if chosen else None
        if allow_rollup and first_rel is not None and first_rel.from_table == target_table.id:
            return "rollup", _validate_explicit_path(
                catalog, chosen, target_table.id, base_table.id
            )
        return "lookup", _validate_explicit_path(catalog, chosen, base_table.id, target_table.id)

    lookup_paths = _find_paths(catalog, base_table.id, target_table.id)
    if len(lookup_paths) == 1:
        return "lookup", lookup_paths[0]
    if len(lookup_paths) > 1:
        options = [
            {
                "field": field.id,
                "relation_ids": path,
                "label": _path_label(catalog, path),
            }
            for path in lookup_paths
        ]
        raise Problem(
            "STATE_CONFLICT",
            f"“{field.display_name}”有多条关联路径，请指定使用哪一条",
            details={"paths": options},
        )

    if allow_rollup:
        rollup_paths = _find_paths(catalog, target_table.id, base_table.id)
        if len(rollup_paths) == 1:
            return "rollup", rollup_paths[0]
        if len(rollup_paths) > 1:
            options = [
                {
                    "field": field.id,
                    "relation_ids": path,
                    "label": _path_label(catalog, path),
                }
                for path in rollup_paths
            ]
            raise Problem(
                "STATE_CONFLICT",
                f"“{field.display_name}”有多条关联路径，请指定使用哪一条",
                details={"paths": options},
            )

    raise Problem(
        "RELATION_UNCONFIRMED",
        f"“{base_table.display_name}”与“{target_table.display_name}”之间没有已确认的关系",
        details={
            "from_table": base_table.id,
            "to_table": target_table.id,
            "field": field.id,
        },
    )


def _fresh_id(prefix: str, used: set[str]) -> str:
    while True:
        cand = new_local_id(prefix)
        if cand not in used:
            used.add(cand)
            return cand


def _output_spec_for_field(
    field: FieldInfo, *, agg: str | None = None
) -> tuple[str, Unit | None, int | None]:
    """根据字段和汇总方式推导对外输出类型、金额单位和默认小数位。"""
    if agg in ("count", "count_distinct"):
        return "integer", None, None
    unit = (
        Unit(code=field.unit_code, stored_exponent=field.unit_exponent or 0)
        if field.unit_code and field.data_type in NUMERIC
        else None
    )
    if agg == "avg":
        digits = max(2, -(field.unit_exponent or 0)) if unit else 2
        return "decimal", unit, digits
    if unit is not None and (field.unit_exponent or 0) < 0:
        return "decimal", unit, max(2, -(field.unit_exponent or 0))
    if field.data_type == "decimal":
        return "decimal", unit, 2 if unit else None
    return field.data_type, unit, None


def _parse_window(raw_window: Any) -> TimeWindow:
    if isinstance(raw_window, RelativeWindow | AbsoluteWindow):
        return raw_window
    try:
        return _WINDOW_ADAPTER.validate_python(raw_window)
    except ValidationError as exc:
        raise Problem("PLAN_INVALID", "时间范围格式不正确") from exc


def _time_allow_for(window: TimeWindow) -> TimeAllow:
    min_offset = -36
    max_offset = 0
    if isinstance(window, RelativeWindow):
        min_offset = min(-36, window.offset)
        max_offset = max(0, window.offset)
    max_length = min(1200, max(12, window.length))
    return TimeAllow(
        units=list(_ALL_TIME_UNITS),
        min_offset=min_offset,
        max_offset=max_offset,
        max_length=max_length,
        absolute=True,
    )


# ---------------------------------------------------------------- 语义等价比对
def _plan_spot(plan: Plan, at: str) -> tuple[str, tuple[str, ...]]:
    if at == "base":
        return plan.base.table, ()
    lk = next(x for x in plan.lookups if x.id == at)
    return lk.table, tuple(lk.path)


def _norm_window(window: TimeWindow | None) -> Any:
    if window is None:
        return None
    if isinstance(window, RelativeWindow):
        return ("rel", window.unit, window.offset, window.length)
    return ("abs", window.unit, window.at, window.length)


def _norm_fixed_value(op: str, value: Any) -> Any:
    if op in ("in", "not_in") and isinstance(value, list):
        return tuple(sorted((type(x).__name__, str(x)) for x in value))
    if isinstance(value, list):
        return tuple((type(x).__name__, str(x)) for x in value)
    return (type(value).__name__, str(value))


def _fixed_filter_signature(plan: Plan) -> set[tuple[Any, ...]]:
    sig: set[tuple[Any, ...]] = set()
    for flt in plan.filters:
        if isinstance(flt, FieldFilter) and flt.param is None:
            sig.add(
                (_plan_spot(plan, flt.at), flt.field, flt.op, _norm_fixed_value(flt.op, flt.value))
            )
    return sig


def _time_filter_signature(plan: Plan) -> set[tuple[Any, ...]]:
    params = {p.id: p for p in plan.params}
    sig: set[tuple[Any, ...]] = set()
    for flt in plan.filters:
        if isinstance(flt, FieldFilter) and flt.op == "in_window" and flt.param:
            param = params.get(flt.param)
            if isinstance(param, TimeParam):
                sig.add((_plan_spot(plan, flt.at), flt.field, _norm_window(param.default)))
    return sig


def _interactive_filters(plan: Plan) -> dict[tuple[Any, ...], bool]:
    """提取成员与检索参数筛选，映射为 ``(spot, field, kind) -> is_optional_empty_default``。"""
    params = {p.id: p for p in plan.params}
    out: dict[tuple[Any, ...], bool] = {}
    for flt in plan.filters:
        if isinstance(flt, SearchFilter):
            param = params.get(flt.param)
            if isinstance(param, SearchParam) and len(flt.targets) == 1:
                t = flt.targets[0]
                key = (_plan_spot(plan, t.at), t.field, "search")
                out[key] = (not param.required) and (param.default is None)
        elif isinstance(flt, FieldFilter) and flt.param is not None and flt.op != "in_window":
            param = params.get(flt.param)
            if isinstance(param, MemberParam):
                key = (_plan_spot(plan, flt.at), flt.field, "member")
                out[key] = (not param.required) and (param.default is None)
    return out


def _field_metric_signature(
    analysis: Analysis, plan: Plan, caliber_id: str
) -> tuple[Any, ...] | None:
    """如果口径是由单字段直接汇总构成的，返回规范签名以便跨计划复用。"""
    caliber = analysis.caliber(caliber_id)
    link = next((x for x in plan.calibers if x.caliber_id == caliber_id), None)
    if caliber is None or link is None:
        return None
    if len(caliber.inputs) != 1 or caliber.conditions or not isinstance(caliber.value, InputTerm):
        return None
    in_id = caliber.inputs[0].id
    binding = link.inputs.get(in_id)
    if isinstance(binding, FieldBinding):
        return (
            "field",
            caliber.aggregate,
            _plan_spot(plan, binding.at),
            binding.field,
            binding.empty_as,
            caliber.inputs[0].when_missing,
        )
    if isinstance(binding, RowBinding):
        return ("row", caliber.aggregate, plan.base.table)
    if isinstance(binding, MeasureBinding):
        for ru in plan.rollups:
            for ms in ru.measures:
                if ms.id == binding.ref and not ru.filters:
                    return (
                        "rollup",
                        caliber.aggregate,
                        ru.table,
                        tuple(ru.path),
                        ms.agg,
                        ms.field,
                        caliber.inputs[0].when_missing,
                    )
    return None


def _can_reuse_plan(
    existing_analysis: Analysis,
    existing_plan: Plan,
    cand_analysis: Analysis,
    cand_plan: Plan,
    catalog: Catalog,
    selection: Mapping[str, Any],
) -> bool:
    """判断已有计划是否语义等价并可满足本次选择（避免重复建计划与重复取数）。"""
    if existing_plan.source.source_id != cand_plan.source.source_id:
        return False
    if existing_plan.mode != cand_plan.mode:
        return False
    if existing_plan.base.table != cand_plan.base.table:
        return False
    if set(existing_plan.base.grain) != set(cand_plan.base.grain):
        return False
    # 需要总计时，已有计划必须开启 totals
    if cand_plan.totals and not existing_plan.totals:
        return False

    # 分组必须一致
    exist_dims = [
        (_plan_spot(existing_plan, d.at), d.field, d.bucket) for d in existing_plan.dimensions
    ]
    cand_dims = [(_plan_spot(cand_plan, d.at), d.field, d.bucket) for d in cand_plan.dimensions]
    if exist_dims != cand_dims:
        return False

    # 固定条件和时间窗必须一致
    if _fixed_filter_signature(existing_plan) != _fixed_filter_signature(cand_plan):
        return False
    if _time_filter_signature(existing_plan) != _time_filter_signature(cand_plan):
        return False

    # 页面交互筛选：本次要求的筛选必须存在，已有计划多出来的参数必须是可空且无默认值的
    exist_flt = _interactive_filters(existing_plan)
    cand_flt = _interactive_filters(cand_plan)
    for key in cand_flt:
        if key not in exist_flt:
            return False
    for key, optional_empty in exist_flt.items():
        if key not in cand_flt and not optional_empty:
            return False

    # 指标或明细列覆盖检查
    metric = selection.get("metric")
    if cand_plan.mode == "aggregate":
        assert metric is not None
        if metric["kind"] == "caliber":
            cid = metric["caliber_id"]
            if not any(
                isinstance(m, CaliberMetric) and m.caliber_id == cid for m in existing_plan.metrics
            ):
                return False
            exist_basis = caliber_mod.plan_basis(existing_analysis, existing_plan, cid, catalog)
            cand_basis = caliber_mod.plan_basis(cand_analysis, cand_plan, cid, catalog)
            if not exist_basis or exist_basis != cand_basis:
                return False
            return (
                _find_metric_output_id(existing_analysis, existing_plan, catalog, metric)
                is not None
            )

        # metric.kind == "field"
        cand_cid = cand_plan.calibers[0].caliber_id
        cand_sig = _field_metric_signature(cand_analysis, cand_plan, cand_cid)
        if cand_sig is None:
            return False
        for m in existing_plan.metrics:
            if not isinstance(m, CaliberMetric):
                continue
            cal = existing_analysis.caliber(m.caliber_id)
            if cal is None or cal.confirmed is None:
                continue
            if _field_metric_signature(existing_analysis, existing_plan, m.caliber_id) == cand_sig:
                if any(o.from_ == m.id for o in existing_plan.outputs):
                    return True
        return False

    # detail 模式：所需明细列和可选口径列都必须在已有计划里
    exist_cols = {
        (_plan_spot(existing_plan, c.at), c.field)
        for c in existing_plan.columns
        if isinstance(c, FieldColumn) and any(o.from_ == c.id for o in existing_plan.outputs)
    }
    cand_cols = {
        (_plan_spot(cand_plan, c.at), c.field)
        for c in cand_plan.columns
        if isinstance(c, FieldColumn)
    }
    if not cand_cols <= exist_cols:
        return False
    if metric is not None:
        if metric["kind"] == "caliber":
            cid = metric["caliber_id"]
            link = next((x for x in existing_plan.calibers if x.caliber_id == cid), None)
            if link is None:
                return False
            if not any(
                isinstance(c, RefColumn)
                and c.ref == link.as_
                and any(o.from_ == c.id for o in existing_plan.outputs)
                for c in existing_plan.columns
            ):
                return False
            exist_basis = caliber_mod.plan_basis(existing_analysis, existing_plan, cid, catalog)
            cand_basis = caliber_mod.plan_basis(cand_analysis, cand_plan, cid, catalog)
            if not exist_basis or exist_basis != cand_basis:
                return False
        else:
            cand_cid = cand_plan.calibers[0].caliber_id
            cand_sig = _field_metric_signature(cand_analysis, cand_plan, cand_cid)
            matched = False
            for link in existing_plan.calibers:
                cal = existing_analysis.caliber(link.caliber_id)
                if cal is None or cal.confirmed is None:
                    continue
                if (
                    _field_metric_signature(existing_analysis, existing_plan, link.caliber_id)
                    == cand_sig
                ):
                    if any(
                        isinstance(c, RefColumn)
                        and c.ref == link.as_
                        and any(o.from_ == c.id for o in existing_plan.outputs)
                        for c in existing_plan.columns
                    ):
                        matched = True
                        break
            if not matched:
                return False
    return True


def _find_metric_output_id(
    analysis: Analysis, plan: Plan, catalog: Catalog, metric: Mapping[str, Any]
) -> str | None:
    """从计划中找出对应请求指标的输出编号。"""
    if metric["kind"] == "caliber":
        cid = metric["caliber_id"]
        if plan.mode == "aggregate":
            for m in plan.metrics:
                if isinstance(m, CaliberMetric) and m.caliber_id == cid:
                    out = next((o for o in plan.outputs if o.from_ == m.id), None)
                    if out is not None:
                        return out.id
            return None
        link = next((x for x in plan.calibers if x.caliber_id == cid), None)
        if link is None:
            return None
        for col in plan.columns:
            if isinstance(col, RefColumn) and col.ref == link.as_:
                out = next((o for o in plan.outputs if o.from_ == col.id), None)
                if out is not None:
                    return out.id
        return None

    # metric.kind == "field"
    field_id = metric["field"]
    field_info = catalog.field(field_id)
    field_table_id = field_info.table_id if field_info is not None else None
    agg = metric["agg"]
    target_agg = "sum" if agg == "count" else agg

    def matches(cid: str) -> bool:
        sig = _field_metric_signature(analysis, plan, cid)
        if sig is None:
            return False
        if agg == "count":
            if sig[0] == "row":
                return field_table_id is None or field_table_id == plan.base.table
            return (
                sig[0] == "rollup"
                and sig[4] == "count_rows"
                and (field_table_id is None or sig[2] == field_table_id)
            )
        if sig[0] == "field":
            return sig[1] == target_agg and sig[3] == field_id
        if sig[0] == "rollup":
            return sig[1] == target_agg and sig[4] == "sum" and sig[5] == field_id
        return False

    if plan.mode == "aggregate":
        for m in plan.metrics:
            if isinstance(m, CaliberMetric) and matches(m.caliber_id):
                out = next((o for o in plan.outputs if o.from_ == m.id), None)
                if out is not None:
                    return out.id
        return None

    for link in plan.calibers:
        if matches(link.caliber_id):
            for col in plan.columns:
                if isinstance(col, RefColumn) and col.ref == link.as_:
                    out = next((o for o in plan.outputs if o.from_ == col.id), None)
                    if out is not None:
                        return out.id
    return None


def plan_outputs(
    analysis: Analysis, plan: Plan, catalog: Catalog, selection: Mapping[str, Any]
) -> tuple[str | None, list[str]]:
    """计算本次选择对应的组件绑定输出：``(category, values)``。

    - 分组统计：``category`` 是分组输出编号（无分组时为 ``None``），``values`` 为指标输出编号列表。
    - 明细模式：``category`` 为 ``None``，``values`` 依次是所选明细列（及可选口径列）的输出编号。
    """
    if plan.mode == "aggregate":
        category: str | None = None
        dim_choice = selection.get("dimension")
        if dim_choice is not None:
            want_field = dim_choice["field"]
            want_bucket = dim_choice.get("bucket")
            dim = next(
                (d for d in plan.dimensions if d.field == want_field and d.bucket == want_bucket),
                plan.dimensions[0] if plan.dimensions else None,
            )
            if dim is not None:
                out = next((o for o in plan.outputs if o.from_ == dim.id), None)
                category = out.id if out is not None else None
        values: list[str] = []
        metric = selection.get("metric")
        if metric is not None:
            m_out = _find_metric_output_id(analysis, plan, catalog, metric)
            if m_out is not None:
                values.append(m_out)
        if not values:
            values = [o.id for o in plan.outputs if o.role == "metric"][:1]
        return category, values

    # detail 模式
    wanted_cols = list(dict.fromkeys(selection.get("columns") or []))
    values = []
    for fid in wanted_cols:
        col = next(
            (c for c in plan.columns if isinstance(c, FieldColumn) and c.field == fid),
            None,
        )
        if col is not None:
            out = next((o for o in plan.outputs if o.from_ == col.id), None)
            if out is not None:
                values.append(out.id)
    metric = selection.get("metric")
    if metric is not None:
        m_out = _find_metric_output_id(analysis, plan, catalog, metric)
        if m_out is not None and m_out not in values:
            values.append(m_out)
    return None, values


# ---------------------------------------------------------------- build_plan
def _copy_caliber_template(
    analysis: Analysis,
    catalog: Catalog,
    base_table: TableInfo,
    caliber: Caliber,
    *,
    has_time_choice: bool,
    used_ids: set[str],
    lookups: list[Lookup],
    lookup_index: dict[tuple[str, tuple[str, ...]], str],
    rollups: list[Rollup],
    filters: list[FieldFilter | SearchFilter],
    params: list[TimeParam | MemberParam | SearchParam],
) -> tuple[PlanCaliber, str | None, Output | None]:
    """从已有计划复制口径的字段映射、预汇总与固定条件，并核对所需字段和关系仍可用。

    Returns:
        ``(plan_caliber, inherited_time_filter_id, template_metric_output)``。
    """
    template_plan: Plan | None = None
    template_link: PlanCaliber | None = None
    for p in analysis.plans:
        if p.base.table != base_table.id:
            continue
        link = next((x for x in p.calibers if x.caliber_id == caliber.id), None)
        if link is not None:
            template_plan, template_link = p, link
            break

    if template_plan is None or template_link is None:
        missing = [x.meaning for x in caliber.inputs] + [x.meaning for x in caliber.conditions]
        if caliber.period_by and not has_time_choice:
            missing.append(caliber.period_by)
        names = "、".join(f"“{x}”" for x in missing)
        raise Problem(
            "CALIBER_INPUT_MISSING",
            f"数据源里缺少“{caliber.term}”需要的{names}",
            details={"caliber_id": caliber.id, "missing": missing},
        )

    missing = [x.meaning for x in caliber.inputs if x.id not in template_link.inputs]
    missing += [x.meaning for x in caliber.conditions if x.id not in template_link.conditions]
    if caliber.period_by and not has_time_choice and template_link.period is None:
        missing.append(caliber.period_by)
    if missing:
        names = "、".join(f"“{x}”" for x in missing)
        raise Problem(
            "CALIBER_INPUT_MISSING",
            f"数据源里缺少“{caliber.term}”需要的{names}",
            details={"caliber_id": caliber.id, "missing": missing},
        )

    tpl_lookups = {lk.id: lk for lk in template_plan.lookups}
    tpl_rollups = {m.id: (ru, m) for ru in template_plan.rollups for m in ru.measures}
    tpl_filters = {f.id: f for f in template_plan.filters}
    tpl_params = {p.id: p for p in template_plan.params}

    def ensure_lookup(old_at: str) -> str:
        if old_at == "base":
            return "base"
        old_lk = tpl_lookups.get(old_at)
        if old_lk is None:
            raise Problem("PLAN_INVALID", "模板计划的关联定义缺失")
        if _open_table(catalog, old_lk.table) is None:
            raise Problem(
                "CALIBER_INPUT_MISSING",
                f"数据源里缺少“{caliber.term}”需要的数据表",
                details={"caliber_id": caliber.id, "missing": [caliber.term]},
            )
        _validate_explicit_path(catalog, old_lk.path, base_table.id, old_lk.table)
        key = (old_lk.table, tuple(old_lk.path))
        if key not in lookup_index:
            lk_id = _fresh_id("lk", used_ids)
            lookups.append(Lookup(id=lk_id, table=old_lk.table, path=list(old_lk.path)))
            lookup_index[key] = lk_id
        return lookup_index[key]

    copied_rollups: dict[str, Rollup] = {}
    measure_map: dict[str, str] = {}

    def ensure_measure(old_ms_id: str, need_meaning: str) -> str:
        if old_ms_id in measure_map:
            return measure_map[old_ms_id]
        found = tpl_rollups.get(old_ms_id)
        if found is None:
            raise Problem(
                "CALIBER_INPUT_MISSING",
                f"数据源里缺少“{caliber.term}”需要的“{need_meaning}”",
                details={"caliber_id": caliber.id, "missing": [need_meaning]},
            )
        old_ru, old_ms = found
        ru_table = _open_table(catalog, old_ru.table)
        if ru_table is None:
            raise Problem(
                "CALIBER_INPUT_MISSING",
                f"数据源里缺少“{caliber.term}”需要的“{need_meaning}”",
                details={"caliber_id": caliber.id, "missing": [need_meaning]},
            )
        _validate_explicit_path(catalog, old_ru.path, ru_table.id, base_table.id)
        if old_ms.field is not None:
            fld = ru_table.fields.get(old_ms.field)
            if fld is None or not fld.is_open:
                raise Problem(
                    "CALIBER_INPUT_MISSING",
                    f"数据源里缺少“{caliber.term}”需要的“{need_meaning}”",
                    details={"caliber_id": caliber.id, "missing": [need_meaning]},
                )
        for rf in old_ru.filters:
            rf_fld = ru_table.fields.get(rf.field)
            if rf_fld is None or not rf_fld.is_open:
                raise Problem(
                    "CALIBER_INPUT_MISSING",
                    f"数据源里缺少“{caliber.term}”需要的“{need_meaning}”",
                    details={"caliber_id": caliber.id, "missing": [need_meaning]},
                )
        new_ms_id = _fresh_id("ms", used_ids)
        new_ms = Measure(id=new_ms_id, agg=old_ms.agg, field=old_ms.field)
        if old_ru.id not in copied_rollups:
            new_ru = Rollup(
                id=_fresh_id("ru", used_ids),
                table=old_ru.table,
                path=list(old_ru.path),
                filters=[
                    RollupFilter(field=rf.field, op=rf.op, value=rf.value) for rf in old_ru.filters
                ],
                measures=[new_ms],
            )
            copied_rollups[old_ru.id] = new_ru
            rollups.append(new_ru)
        else:
            copied_rollups[old_ru.id].measures.append(new_ms)
        measure_map[old_ms_id] = new_ms_id
        return new_ms_id

    new_inputs: dict[str, FieldBinding | MeasureBinding | RowBinding] = {}
    for need in caliber.inputs:
        binding = template_link.inputs[need.id]
        if isinstance(binding, RowBinding):
            new_inputs[need.id] = RowBinding(each_row=1)
        elif isinstance(binding, FieldBinding):
            new_at = ensure_lookup(binding.at)
            tbl_id = (
                base_table.id
                if new_at == "base"
                else next(x.table for x in lookups if x.id == new_at)
            )
            tbl = _open_table(catalog, tbl_id)
            fld = tbl.fields.get(binding.field) if tbl else None
            if fld is None or not fld.is_open:
                raise Problem(
                    "CALIBER_INPUT_MISSING",
                    f"数据源里缺少“{caliber.term}”需要的“{need.meaning}”",
                    details={"caliber_id": caliber.id, "missing": [need.meaning]},
                )
            new_inputs[need.id] = FieldBinding(
                at=new_at, field=binding.field, empty_as=binding.empty_as
            )
        else:
            assert isinstance(binding, MeasureBinding)
            new_inputs[need.id] = MeasureBinding(ref=ensure_measure(binding.ref, need.meaning))

    new_conditions: dict[str, str] = {}
    for cond in caliber.conditions:
        old_ft = tpl_filters.get(template_link.conditions[cond.id])
        if not isinstance(old_ft, FieldFilter) or old_ft.param is not None:
            raise Problem(
                "CALIBER_INPUT_MISSING",
                f"数据源里缺少“{caliber.term}”需要的“{cond.meaning}”",
                details={"caliber_id": caliber.id, "missing": [cond.meaning]},
            )
        new_at = ensure_lookup(old_ft.at)
        tbl_id = (
            base_table.id if new_at == "base" else next(x.table for x in lookups if x.id == new_at)
        )
        tbl = _open_table(catalog, tbl_id)
        fld = tbl.fields.get(old_ft.field) if tbl else None
        if fld is None or not fld.is_open:
            raise Problem(
                "CALIBER_INPUT_MISSING",
                f"数据源里缺少“{caliber.term}”需要的“{cond.meaning}”",
                details={"caliber_id": caliber.id, "missing": [cond.meaning]},
            )
        new_ft_id = _fresh_id("ft", used_ids)
        filters.append(
            FieldFilter(
                id=new_ft_id, at=new_at, field=old_ft.field, op=old_ft.op, value=old_ft.value
            )
        )
        new_conditions[cond.id] = new_ft_id

    inherited_period: str | None = None
    if not has_time_choice and template_link.period is not None:
        old_p = tpl_filters.get(template_link.period)
        if isinstance(old_p, FieldFilter) and old_p.op == "in_window" and old_p.param:
            old_param = tpl_params.get(old_p.param)
            if isinstance(old_param, TimeParam):
                new_at = ensure_lookup(old_p.at)
                tbl_id = (
                    base_table.id
                    if new_at == "base"
                    else next(x.table for x in lookups if x.id == new_at)
                )
                tbl = _open_table(catalog, tbl_id)
                fld = tbl.fields.get(old_p.field) if tbl else None
                if fld is None or not fld.is_open:
                    raise Problem(
                        "CALIBER_INPUT_MISSING",
                        f"数据源里缺少“{caliber.term}”需要的“{caliber.period_by or '归期'}”",
                        details={
                            "caliber_id": caliber.id,
                            "missing": [caliber.period_by or "归期"],
                        },
                    )
                new_pa_id = _fresh_id("pa", used_ids)
                params.append(
                    TimeParam(
                        id=new_pa_id,
                        type="time_window",
                        required=old_param.required,
                        default=old_param.default,
                        allow=old_param.allow,
                    )
                )
                inherited_period = _fresh_id("ft", used_ids)
                filters.append(
                    FieldFilter(
                        id=inherited_period,
                        at=new_at,
                        field=old_p.field,
                        op="in_window",
                        param=new_pa_id,
                    )
                )

    template_output: Output | None = None
    for m in template_plan.metrics:
        if isinstance(m, CaliberMetric) and m.caliber_id == caliber.id:
            template_output = next((o for o in template_plan.outputs if o.from_ == m.id), None)
            if template_output is not None:
                break
    if template_output is None:
        for col in template_plan.columns:
            if isinstance(col, RefColumn) and col.ref == template_link.as_:
                template_output = next(
                    (o for o in template_plan.outputs if o.from_ == col.id), None
                )
                if template_output is not None:
                    break

    new_link = PlanCaliber(
        caliber_id=caliber.id,
        **{"as": _fresh_id("rw", used_ids)},
        inputs=new_inputs,
        conditions=new_conditions,
        period=inherited_period,
    )
    return new_link, inherited_period, template_output


def build_plan(
    analysis: Analysis, catalog: Catalog, selection: dict[str, Any]
) -> tuple[Analysis, Plan]:
    """生成一份计划，返回新的分析定义和这份计划。

    ``selection`` 的结构见 ``POST /boards/{board_id}/draft/plans``。能复用已有计划时直接返回它。

    Raises:
        Problem: 没有已确认关系 ``RELATION_UNCONFIRMED``；有多条路径 ``STATE_CONFLICT``，
            ``details.paths`` 列出供选择；缺少数据 ``CALIBER_INPUT_MISSING``；类型不对 ``PLAN_INVALID``。
    """
    base_table_id = selection.get("base_table")
    if not isinstance(base_table_id, str):
        raise Problem("PLAN_INVALID", "必须指定基表")
    base_table = _open_table(catalog, base_table_id)
    if base_table is None:
        raise Problem("PLAN_INVALID", "所选的数据表不可用")

    columns_req = list(dict.fromkeys(selection.get("columns") or []))
    metric_req = selection.get("metric")
    dim_req = selection.get("dimension")
    time_req = selection.get("time")
    filters_req = list(selection.get("filters") or [])
    chart_only = bool(selection.get("chart_only", False))

    if metric_req is None and not columns_req:
        raise Problem("PLAN_INVALID", "分组统计要选指标，明细要选列")
    if columns_req and dim_req is not None:
        raise Problem("PLAN_INVALID", "明细不能分组")
    mode = "detail" if columns_req else "aggregate"
    if mode == "detail" and not base_table.allow_detail:
        raise Problem("ACCESS_REVOKED", "该表没有开放逐行明细权限")

    # 确认基表的业务标识作为粒度
    ident = catalog.identity(base_table.id)
    if ident is None or any(
        (gf := base_table.fields.get(fid)) is None or not gf.is_open for fid in ident.fields
    ):
        raise Problem(
            "PLAN_INVALID",
            f"“{base_table.display_name}”还没有核实业务标识",
            details={
                "errors": [
                    {
                        "rule": "KEY_UNVERIFIED",
                        "path": "base.grain",
                        "message": f"“{base_table.display_name}”还没有核实业务标识",
                    }
                ]
            },
        )
    grain = list(ident.fields)

    explicit_paths: dict[str, list[str]] = {}
    for entry in selection.get("paths") or []:
        if isinstance(entry, Mapping) and entry.get("field") and entry.get("relation_ids"):
            explicit_paths[str(entry["field"])] = list(entry["relation_ids"])

    used_ids: set[str] = {p.id for p in analysis.plans} | {c.id for c in analysis.calibers}
    lookups: list[Lookup] = []
    lookup_index: dict[tuple[str, tuple[str, ...]], str] = {}
    rollups: list[Rollup] = []
    plan_filters: list[FieldFilter | SearchFilter] = []
    plan_params: list[TimeParam | MemberParam | SearchParam] = []
    plan_calibers: list[PlanCaliber] = []
    new_calibers: list[Caliber] = []

    def add_lookup_for(field_info: FieldInfo) -> str:
        kind, path = _resolve_field_path(
            catalog, base_table, field_info, explicit_paths, allow_rollup=False
        )
        if kind == "base":
            return "base"
        key = (field_info.table_id, tuple(path))
        if key not in lookup_index:
            lk_id = _fresh_id("lk", used_ids)
            lookups.append(Lookup(id=lk_id, table=field_info.table_id, path=path))
            lookup_index[key] = lk_id
        return lookup_index[key]

    # 1. 时间范围参数
    time_filter_id: str | None = None
    if time_req is not None:
        tf_pair = _open_field(catalog, time_req["field"])
        if tf_pair is None:
            raise Problem("PLAN_INVALID", "所选的时间字段不可用")
        _, tf = tf_pair
        if tf.data_type not in TEMPORAL:
            raise Problem("PLAN_INVALID", f"“{tf.display_name}”不是日期，不能按时间范围筛选")
        win = _parse_window(time_req["window"])
        tf_at = add_lookup_for(tf)
        pa_id = _fresh_id("pa", used_ids)
        ft_id = _fresh_id("ft", used_ids)
        plan_params.append(
            TimeParam(
                id=pa_id,
                type="time_window",
                required=True,
                default=win,
                allow=_time_allow_for(win),
            )
        )
        plan_filters.append(
            FieldFilter(id=ft_id, at=tf_at, field=tf.id, op="in_window", param=pa_id)
        )
        time_filter_id = ft_id

    # 2. 页面筛选器参数
    for flt_choice in filters_req:
        ff_pair = _open_field(catalog, flt_choice["field"])
        if ff_pair is None:
            raise Problem("PLAN_INVALID", "筛选字段不可用")
        _, ff = ff_pair
        if ff.data_type == "other":
            raise Problem("PLAN_INVALID", f"“{ff.display_name}”的类型不能用于筛选")
        ff_at = add_lookup_for(ff)
        pa_id = _fresh_id("pa", used_ids)
        ft_id = _fresh_id("ft", used_ids)
        if flt_choice["type"] == "member":
            plan_params.append(
                MemberParam(
                    id=pa_id,
                    type="member",
                    required=False,
                    default=None,
                    allow=MemberAllow(max_items=50),
                )
            )
            plan_filters.append(FieldFilter(id=ft_id, at=ff_at, field=ff.id, op="in", param=pa_id))
        else:
            plan_params.append(
                SearchParam(
                    id=pa_id,
                    type="search",
                    required=False,
                    default=None,
                    allow=SearchAllow(max_length=50),
                )
            )
            plan_filters.append(
                SearchFilter(
                    id=ft_id,
                    op="search",
                    param=pa_id,
                    targets=[SearchTarget(at=ff_at, field=ff.id)],
                    match="contains",
                )
            )

    # 3. 指标与口径（复用已有口径，或根据字段自动生成单输入已确认口径）
    active_caliber: Caliber | None = None
    active_caliber_link: PlanCaliber | None = None
    metric_out_type = "decimal"
    metric_unit: Unit | None = None
    metric_digits: int | None = None
    metric_label = "指标"
    auto_confirm_caliber_id: str | None = None

    if metric_req is not None:
        if metric_req["kind"] == "caliber":
            cid = metric_req["caliber_id"]
            caliber = analysis.caliber(cid)
            if caliber is None:
                raise Problem("PLAN_INVALID", "所选的口径不存在")
            copied_link, inherited_period, tpl_out = _copy_caliber_template(
                analysis,
                catalog,
                base_table,
                caliber,
                has_time_choice=time_filter_id is not None,
                used_ids=used_ids,
                lookups=lookups,
                lookup_index=lookup_index,
                rollups=rollups,
                filters=plan_filters,
                params=plan_params,
            )
            if time_filter_id is not None and caliber.period_by:
                copied_link = copied_link.model_copy(update={"period": time_filter_id})
            elif inherited_period is not None:
                time_filter_id = inherited_period
            active_caliber = caliber
            active_caliber_link = copied_link
            plan_calibers.append(copied_link)
            metric_label = _label(tpl_out.label if tpl_out else caliber.term, fallback="指标")
            if tpl_out is not None:
                metric_out_type = tpl_out.type
                metric_unit = tpl_out.unit
                metric_digits = tpl_out.digits
            else:
                metric_out_type = "integer" if caliber.aggregate == "count_distinct" else "decimal"
        else:
            # metric.kind == "field"
            mf_pair = _open_field(catalog, metric_req["field"])
            if mf_pair is None:
                raise Problem("PLAN_INVALID", "所选的指标字段不可用")
            mf_table, mf = mf_pair
            if mf.data_type == "other":
                raise Problem("PLAN_INVALID", f"“{mf.display_name}”的类型不能用于分析")
            agg = metric_req["agg"]
            if agg in ("sum", "avg") and mf.data_type not in NUMERIC:
                action_text = "求和" if agg == "sum" else "求平均"
                raise Problem(
                    "PLAN_INVALID",
                    f"“{mf.display_name}”不是数字，不能{action_text}",
                    details={
                        "errors": [
                            {
                                "rule": "AGG_UNSUPPORTED",
                                "path": "metric.agg",
                                "message": f"“{mf.display_name}”不是数字，不能{action_text}",
                            }
                        ]
                    },
                )
            allow_rollup = agg in ("sum", "count")
            path_kind, path_rels = _resolve_field_path(
                catalog, base_table, mf, explicit_paths, allow_rollup=allow_rollup
            )
            cb_id = _fresh_id("cb", used_ids)
            in_id = _fresh_id("in", used_ids)
            rw_id = _fresh_id("rw", used_ids)

            if path_kind == "rollup":
                ru_id = _fresh_id("ru", used_ids)
                ms_id = _fresh_id("ms", used_ids)
                ms_agg = "count_rows" if agg == "count" else "sum"
                rollups.append(
                    Rollup(
                        id=ru_id,
                        table=mf_table.id,
                        path=path_rels,
                        filters=[],
                        measures=[
                            Measure(
                                id=ms_id,
                                agg=ms_agg,
                                field=None if ms_agg == "count_rows" else mf.id,
                            )
                        ],
                    )
                )
                binding: FieldBinding | MeasureBinding | RowBinding = MeasureBinding(ref=ms_id)
                cal_agg = "sum"
                when_missing: str | None = "0"
            elif agg == "count":
                binding = RowBinding(each_row=1)
                cal_agg = "sum"
                when_missing = None
            else:
                if path_kind == "lookup":
                    key = (mf_table.id, tuple(path_rels))
                    if key not in lookup_index:
                        lk_id = _fresh_id("lk", used_ids)
                        lookups.append(Lookup(id=lk_id, table=mf_table.id, path=path_rels))
                        lookup_index[key] = lk_id
                    at_ref = lookup_index[key]
                else:
                    at_ref = "base"
                binding = FieldBinding(at=at_ref, field=mf.id)
                cal_agg = agg
                when_missing = None

            agg_words = {
                "sum": "合计",
                "avg": "平均",
                "count": "计数",
                "count_distinct": "去重计数",
            }
            term = _label(f"{mf.display_name}{agg_words[agg]}", fallback="指标")
            statement = f"按{mf_table.display_name}的“{mf.display_name}”{agg_words[agg]}"[:500]
            caliber = Caliber(
                id=cb_id,
                term=term,
                statement=statement,
                row=_label(base_table.row_meaning or f"一条{base_table.display_name}"),
                inputs=[
                    CaliberInput(
                        id=in_id,
                        meaning=_label(mf.display_name),
                        when_missing=when_missing,
                    )
                ],
                value=InputTerm(input=in_id),
                aggregate=cal_agg,  # type: ignore[arg-type]
                conditions=[],
                period_by=None,
                confirmed=None,
            )
            link = PlanCaliber(
                caliber_id=cb_id,
                **{"as": rw_id},
                inputs={in_id: binding},
                conditions={},
                period=time_filter_id,
            )
            new_calibers.append(caliber)
            active_caliber = caliber
            active_caliber_link = link
            plan_calibers.append(link)
            auto_confirm_caliber_id = cb_id
            metric_out_type, metric_unit, metric_digits = _output_spec_for_field(mf, agg=agg)
            metric_label = term

    # 4. 按模式组装 dimensions / metrics / columns / outputs / sort / limit
    dimensions: list[Dimension] = []
    metrics: list[CaliberMetric] = []
    columns: list[FieldColumn | RefColumn] = []
    outputs: list[Output] = []
    sort_keys: list[SortKey] = []

    if mode == "aggregate":
        assert active_caliber is not None
        dim_out_id: str | None = None
        dim_bucket: TimeUnit | None = None
        if dim_req is not None:
            df_pair = _open_field(catalog, dim_req["field"])
            if df_pair is None:
                raise Problem("PLAN_INVALID", "分组字段不可用")
            _, df = df_pair
            if df.data_type == "other":
                raise Problem("PLAN_INVALID", f"“{df.display_name}”的类型不能用于分组")
            dim_bucket = dim_req.get("bucket")
            if dim_bucket is not None and df.data_type not in TEMPORAL:
                raise Problem("PLAN_INVALID", f"“{df.display_name}”不是日期，不能按时间归并")
            dim_at = add_lookup_for(df)
            dm_id = _fresh_id("dm", used_ids)
            dim_out_id = _fresh_id("ou", used_ids)
            dimensions.append(Dimension(id=dm_id, at=dim_at, field=df.id, bucket=dim_bucket))
            if dim_bucket is not None:
                d_type, d_unit, d_digits = "period", None, None
            else:
                d_type, d_unit, d_digits = _output_spec_for_field(df)
            outputs.append(
                Output(
                    id=dim_out_id,
                    **{"from": dm_id},
                    role="dimension",
                    type=d_type,  # type: ignore[arg-type]
                    label=_label(df.display_name),
                    unit=d_unit,
                    digits=d_digits,
                )
            )

        mt_id = _fresh_id("mt", used_ids)
        mt_out_id = _fresh_id("ou", used_ids)
        metrics.append(CaliberMetric(id=mt_id, caliber_id=active_caliber.id))
        outputs.append(
            Output(
                id=mt_out_id,
                **{"from": mt_id},
                role="metric",
                type=metric_out_type,  # type: ignore[arg-type]
                label=metric_label,
                unit=metric_unit,
                digits=metric_digits,
            )
        )
        totals = True if not dimensions else (not chart_only)
        if dim_out_id is not None:
            if dim_bucket is not None:
                sort_keys = [SortKey(by=dim_out_id, dir="asc")]
            else:
                sort_keys = [
                    SortKey(by=mt_out_id, dir="desc"),
                    SortKey(by=dim_out_id, dir="asc"),
                ]
        title_parts = [f"按{outputs[0].label}" if dim_out_id else "", metric_label]
        plan_title = _label("".join(title_parts), fallback="统计计划")
        limit = _DEFAULT_AGG_LIMIT if dimensions else 1
    else:
        # detail 模式
        grain_outputs: dict[str, str] = {}
        added_fields: dict[tuple[str, str], str] = {}

        def add_detail_field(fid: str, *, force_base: bool = False) -> str:
            pair = _open_field(catalog, fid)
            if pair is None:
                raise Problem("PLAN_INVALID", "明细列包含不可用的字段")
            _, fld = pair
            if fld.data_type == "other":
                raise Problem("PLAN_INVALID", f"“{fld.display_name}”的类型不能用于明细展示")
            col_at = "base" if force_base else add_lookup_for(fld)
            key = (col_at, fld.id)
            if key in added_fields:
                return added_fields[key]
            co_id = _fresh_id("co", used_ids)
            ou_id = _fresh_id("ou", used_ids)
            columns.append(FieldColumn(id=co_id, at=col_at, field=fld.id))
            c_type, c_unit, c_digits = _output_spec_for_field(fld)
            role = "key" if (col_at == "base" and fld.id in grain) else "dimension"
            outputs.append(
                Output(
                    id=ou_id,
                    **{"from": co_id},
                    role=role,  # type: ignore[arg-type]
                    type=c_type,  # type: ignore[arg-type]
                    label=_label(fld.display_name),
                    unit=c_unit,
                    digits=c_digits,
                )
            )
            added_fields[key] = ou_id
            if col_at == "base" and fld.id in grain:
                grain_outputs[fld.id] = ou_id
            return ou_id

        for fid in columns_req:
            add_detail_field(fid)
        for gid in grain:
            if gid not in grain_outputs:
                add_detail_field(gid, force_base=True)

        if active_caliber_link is not None:
            co_id = _fresh_id("co", used_ids)
            ou_id = _fresh_id("ou", used_ids)
            columns.append(RefColumn(id=co_id, ref=active_caliber_link.as_))
            outputs.append(
                Output(
                    id=ou_id,
                    **{"from": co_id},
                    role="metric",
                    type=metric_out_type,  # type: ignore[arg-type]
                    label=metric_label,
                    unit=metric_unit,
                    digits=metric_digits,
                )
            )

        totals = False
        sort_keys = [SortKey(by=grain_outputs[gid], dir="asc") for gid in grain]
        plan_title = _label(f"{base_table.display_name}明细", fallback="明细计划")
        limit = min(DETAIL_PAGE_MAX, AGGREGATE_MAX_GROUPS)

    plan_id = _fresh_id("pl", used_ids)
    cand_plan = Plan(
        id=plan_id,
        title=plan_title,
        mode=mode,  # type: ignore[arg-type]
        question_ids=[],
        calibers=plan_calibers,
        source=PlanSource(source_id=catalog.source_ref, structure_id=catalog.structure_ref),
        base=PlanBase(table=base_table.id, grain=grain),
        lookups=lookups,
        rollups=rollups,
        filters=plan_filters,
        dimensions=dimensions,
        metrics=metrics,
        columns=columns,
        params=plan_params,
        outputs=outputs,
        totals=totals,
        sort=sort_keys,
        limit=limit,
    )

    cand_raw = analysis.to_json()
    cand_raw["timezone"] = catalog.timezone
    cand_raw["calibers"] = [*cand_raw["calibers"], *(c.to_json() for c in new_calibers)]
    cand_raw["plans"] = [*cand_raw["plans"], cand_plan.to_json()]
    cand_analysis = Analysis.model_validate(cand_raw)

    # 字段直接汇总时，用户的选择即确认：写入服务端生成的计算依据指纹
    if auto_confirm_caliber_id is not None:
        basis = caliber_mod.plan_basis(cand_analysis, cand_plan, auto_confirm_caliber_id, catalog)
        conf_id = encode_id("confirmation", new_uuid())
        confirmed = CaliberConfirmed(confirmation_id=conf_id, clarification_ids=[], basis=basis)
        updated_calibers = [
            c.model_copy(update={"confirmed": confirmed}) if c.id == auto_confirm_caliber_id else c
            for c in cand_analysis.calibers
        ]
        cand_analysis = cand_analysis.model_copy(update={"calibers": updated_calibers})

    # 校验生成的计划本身满足协议和目录规则（复用已有未确认口径时允许 CALIBER_UNCONFIRMED）
    ref_issues = check_analysis_references(cand_analysis)
    bad_refs = [
        x
        for x in ref_issues
        if x.plan_id == cand_plan.id or x.caliber_id == auto_confirm_caliber_id
    ]
    if bad_refs:
        raise Problem(
            "PLAN_INVALID",
            bad_refs[0].message,
            details={"errors": [x.to_dict() for x in bad_refs]},
        )
    biz_issues = [
        x
        for x in check_analysis(cand_analysis, catalog, [cand_plan.id])
        if x.rule != "CALIBER_UNCONFIRMED"
    ]
    if biz_issues:
        first = biz_issues[0]
        if first.rule == "CALIBER_INPUT_MISSING":
            raise Problem("CALIBER_INPUT_MISSING", first.message, details=first.details)
        if first.rule == "RELATION_UNCONFIRMED":
            raise Problem("RELATION_UNCONFIRMED", first.message, details=first.details)
        if first.rule == "ACCESS_REVOKED":
            raise Problem("ACCESS_REVOKED", first.message, details=first.details)
        raise Problem(
            "PLAN_INVALID",
            first.message,
            details={
                "errors": [
                    {"rule": i.rule, "message": i.message, "path": i.path} for i in biz_issues
                ]
            },
        )

    # 若草稿中已有语义等价的计划，直接沿用而不新增计划
    for existing in analysis.plans:
        if _can_reuse_plan(analysis, existing, cand_analysis, cand_plan, catalog, selection):
            return analysis, existing

    return cand_analysis, cand_plan


# ---------------------------------------------------------------- remap
def _valid_confirmed_path(
    catalog: Catalog, path: Sequence[str], start_table: str, end_table: str
) -> bool:
    if not path:
        return False
    curr = start_table
    for rid in path:
        rel = catalog.relations.get(rid)
        if (
            rel is None
            or rel.decision != "confirmed"
            or rel.cardinality not in ("many_to_one", "one_to_one")
            or rel.from_table != curr
        ):
            return False
        left = _open_table(catalog, rel.from_table)
        right = _open_table(catalog, rel.to_table)
        if left is None or right is None:
            return False
        if any(
            (fa := left.fields.get(a)) is None
            or not fa.is_open
            or (fb := right.fields.get(b)) is None
            or not fb.is_open
            for a, b in rel.pairs
        ):
            return False
        curr = rel.to_table
    return curr == end_table


def _remap_id(mapping: Mapping[str, str], value: str) -> tuple[str, bool]:
    new_val = mapping.get(value, value)
    return new_val, new_val != value


def remap(
    analysis: Analysis, catalog: Catalog, *, tables: dict[str, str], fields: dict[str, str]
) -> Analysis:
    """只替换表和字段的引用，口径公式、布局和交互都不变。

    ``catalog`` 是目标来源的目录。还有没对应上的内容时抛 ``STRUCTURE_CHANGED``，
    ``details.issues`` 逐项列出。替换后受影响口径的旧确认失效，需要重新确认。
    """
    raw = analysis.to_json()
    raw["timezone"] = catalog.timezone
    issues: list[dict[str, Any]] = []
    affected_calibers: set[str] = set()

    for pi, plan in enumerate(raw.get("plans", ())):
        old_source_id = plan["source"]["source_id"]
        source_changed = old_source_id != catalog.source_ref
        plan_changed = source_changed
        plan["source"] = {"source_id": catalog.source_ref, "structure_id": catalog.structure_ref}

        new_base_table, ch = _remap_id(tables, plan["base"]["table"])
        plan["base"]["table"] = new_base_table
        plan_changed = plan_changed or ch

        new_grain: list[str] = []
        for fid in plan["base"]["grain"]:
            nf, fch = _remap_id(fields, fid)
            new_grain.append(nf)
            plan_changed = plan_changed or fch
        plan["base"]["grain"] = new_grain

        # 处理 lookups：替换表，折叠落到基表的关联，必要时在目标目录重算唯一路径
        folded_lookups: set[str] = set()
        kept_lookups: list[dict[str, Any]] = []
        for li, lk in enumerate(plan.get("lookups", ())):
            new_lk_table, tch = _remap_id(tables, lk["table"])
            lk["table"] = new_lk_table
            plan_changed = plan_changed or tch
            if new_lk_table == new_base_table:
                folded_lookups.add(lk["id"])
                plan_changed = True
                continue
            if not _valid_confirmed_path(catalog, lk["path"], new_base_table, new_lk_table):
                paths = _find_paths(catalog, new_base_table, new_lk_table)
                if len(paths) == 1:
                    lk["path"] = paths[0]
                    plan_changed = True
                elif len(paths) > 1:
                    issues.append(
                        {
                            "rule": "RELATION_UNCONFIRMED",
                            "plan_id": plan["id"],
                            "path": f"plans.{pi}.lookups.{li}.path",
                            "message": "目标数据源中存在多条关联路径，无法自动确定",
                        }
                    )
            kept_lookups.append(lk)
        if "lookups" in plan or kept_lookups:
            plan["lookups"] = kept_lookups

        def fold_at(at: str, *, folded: set[str] = folded_lookups) -> str:
            return "base" if at in folded else at

        # 处理 rollups
        for ri, ru in enumerate(plan.get("rollups", ())):
            new_ru_table, tch = _remap_id(tables, ru["table"])
            ru["table"] = new_ru_table
            plan_changed = plan_changed or tch
            if not _valid_confirmed_path(catalog, ru["path"], new_ru_table, new_base_table):
                paths = _find_paths(catalog, new_ru_table, new_base_table)
                if len(paths) == 1:
                    ru["path"] = paths[0]
                    plan_changed = True
                elif len(paths) > 1:
                    issues.append(
                        {
                            "rule": "RELATION_UNCONFIRMED",
                            "plan_id": plan["id"],
                            "path": f"plans.{pi}.rollups.{ri}.path",
                            "message": "目标数据源中存在多条汇总关联路径，无法自动确定",
                        }
                    )
            for rf in ru.get("filters", ()):
                nf, fch = _remap_id(fields, rf["field"])
                rf["field"] = nf
                plan_changed = plan_changed or fch
            for ms in ru.get("measures", ()):
                if ms.get("field"):
                    nf, fch = _remap_id(fields, ms["field"])
                    ms["field"] = nf
                    plan_changed = plan_changed or fch

        # 处理 filters
        for flt in plan.get("filters", ()):
            if flt.get("op") == "search":
                for target in flt.get("targets", ()):
                    target["at"] = fold_at(target["at"])
                    nf, fch = _remap_id(fields, target["field"])
                    target["field"] = nf
                    plan_changed = plan_changed or fch
            else:
                flt["at"] = fold_at(flt["at"])
                nf, fch = _remap_id(fields, flt["field"])
                flt["field"] = nf
                plan_changed = plan_changed or fch

        # 处理 dimensions
        for dim in plan.get("dimensions", ()):
            dim["at"] = fold_at(dim["at"])
            nf, fch = _remap_id(fields, dim["field"])
            dim["field"] = nf
            plan_changed = plan_changed or fch

        # 处理 columns
        for col in plan.get("columns", ()):
            if "field" in col:
                col["at"] = fold_at(col["at"])
                nf, fch = _remap_id(fields, col["field"])
                col["field"] = nf
                plan_changed = plan_changed or fch

        # 处理 calibers 映射
        for link in plan.get("calibers", ()):
            for bind in link.get("inputs", {}).values():
                if "field" in bind:
                    bind["at"] = fold_at(bind["at"])
                    nf, fch = _remap_id(fields, bind["field"])
                    bind["field"] = nf
                    plan_changed = plan_changed or fch
            if plan_changed:
                affected_calibers.add(link["caliber_id"])

        # 同币种不同存储指数（如数据库按分、Excel 按元）时同步输出的 stored_exponent
        _sync_output_exponents(plan, catalog)

    # 清除受影响口径的旧确认，换绑后必须重新确认计算说明
    for cal in raw.get("calibers", ()):
        if cal["id"] in affected_calibers or (
            any(p.source.source_id != catalog.source_ref for p in analysis.plans)
        ):
            cal.pop("confirmed", None)

    try:
        remapped = Analysis.model_validate(raw)
    except ValidationError as exc:
        issues.append(
            {
                "rule": "SCHEMA_INVALID",
                "message": "换绑后的编号或结构格式不正确",
                "details": str(exc.errors()[0]["msg"]) if exc.errors() else "",
            }
        )
        raise Problem(
            "STRUCTURE_CHANGED", "换绑后仍有未对应或无效的引用", details={"issues": issues}
        ) from None

    for ref_issue in check_analysis_references(remapped):
        issues.append(ref_issue.to_dict())

    for biz_issue in check_analysis(remapped, catalog):
        if biz_issue.rule == "CALIBER_UNCONFIRMED":
            continue
        item: dict[str, Any] = {
            "rule": biz_issue.rule,
            "message": biz_issue.message,
            "path": biz_issue.path,
        }
        if biz_issue.plan_id:
            item["plan_id"] = biz_issue.plan_id
        if biz_issue.caliber_id:
            item["caliber_id"] = biz_issue.caliber_id
        issues.append(item)

    if issues:
        raise Problem(
            "STRUCTURE_CHANGED",
            "还有未对应上的表、字段或类型不兼容项",
            details={"issues": issues},
        )

    # 再核对一次：任何原有确认指纹不再匹配的口径也必须清空确认
    final_calibers: list[Caliber] = []
    for cal in remapped.calibers:
        if cal.confirmed is not None:
            still_valid = all(
                caliber_mod.plan_basis(remapped, p, cal.id, catalog)
                for p in remapped.plans
                if any(x.caliber_id == cal.id for x in p.calibers)
            )
            if not still_valid or any(
                i.caliber_id == cal.id for i in caliber_mod.caliber_issues(remapped, catalog)
            ):
                cal = cal.model_copy(update={"confirmed": None})
        final_calibers.append(cal)
    return remapped.model_copy(update={"calibers": final_calibers})


def _sync_output_exponents(plan: dict[str, Any], catalog: Catalog) -> None:
    """当目标字段与原输出币种一致但存储指数不同（如分→元）时，同步输出单位指数。"""
    dims = {d["id"]: d["field"] for d in plan.get("dimensions", ())}
    cols = {c["id"]: c["field"] for c in plan.get("columns", ()) if "field" in c}
    for out in plan.get("outputs", ()):
        unit = out.get("unit")
        if not isinstance(unit, dict):
            continue
        src_id = out.get("from")
        fid = dims.get(src_id) or cols.get(src_id)
        if fid is not None:
            info = catalog.field(fid)
            if info is not None and info.is_open and info.unit_code == unit.get("code"):
                unit["stored_exponent"] = info.unit_exponent or 0
                continue
        # 指标输出：若口径引用的所有带单位字段都使用同一币种和指数，则同步该指数
        metric = next((m for m in plan.get("metrics", ()) if m.get("id") == src_id), None)
        if metric and "caliber_id" in metric:
            link = next(
                (
                    c
                    for c in plan.get("calibers", ())
                    if c.get("caliber_id") == metric["caliber_id"]
                ),
                None,
            )
            if link is None:
                continue
            exponents = _caliber_link_exponents(plan, link, catalog, unit.get("code"))
            if exponents:
                unit["stored_exponent"] = min(exponents)


def _caliber_link_exponents(
    plan: Mapping[str, Any],
    link: Mapping[str, Any],
    catalog: Catalog,
    unit_code: str | None,
) -> list[int]:
    if not unit_code:
        return []
    measures: dict[str, str | None] = {
        ms["id"]: ms.get("field") for ru in plan.get("rollups", ()) for ms in ru.get("measures", ())
    }
    exps: list[int] = []
    for bind in link.get("inputs", {}).values():
        fid = bind.get("field") if "field" in bind else measures.get(bind.get("ref", ""))
        if not fid:
            continue
        info = catalog.field(fid)
        if info is None or not info.is_open:
            return []
        if info.unit_code == unit_code:
            exps.append(info.unit_exponent or 0)
    return exps


__all__ = ["build_plan", "plan_outputs", "remap"]
