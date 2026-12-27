"""计划的业务校验（第 3 步）。只看目录快照，不查库、不取数。"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from tao.catalog.resolve import Catalog, FieldInfo, TableInfo
from tao.definitions.analysis import (
    Analysis,
    Caliber,
    CaliberMetric,
    ConstTerm,
    FieldBinding,
    FieldColumn,
    FieldFilter,
    InputTerm,
    MeasureBinding,
    Plan,
    PlanCaliber,
    RefColumn,
    SearchFilter,
    Term,
)
from tao.query.calibers import caliber_issues
from tao.query.tree import (
    NUMERIC,
    TEMPORAL,
    UNAVAILABLE,
    Const,
    FieldAt,
    Leaf,
    Metric,
    Node,
    RuleViolation,
    coerce,
    combine,
    metric_unit,
)
from tao.query.types import PlanIssue


def check_analysis(
    analysis: Analysis, catalog: Catalog, plan_ids: Sequence[str] | None = None
) -> list[PlanIssue]:
    """校验来源、字段开放、关系已确认、方向、粒度、公式类型、单位和口径指纹。

    引用不存在和未开放的字段返回相同的代码和文字，不透露区别。
    口径部分由 ``calibers.caliber_issues`` 给出，这里合并后按计划排序。
    """
    selected = set(plan_ids) if plan_ids is not None else None
    order = {plan.id: idx for idx, plan in enumerate(analysis.plans)}
    issues: list[PlanIssue] = []

    for idx, plan in enumerate(analysis.plans):
        if selected is not None and plan.id not in selected:
            continue
        issues.extend(_PlanChecker(analysis, plan, idx, catalog).run())

    for issue in caliber_issues(analysis, catalog):
        if selected is not None and issue.plan_id not in selected:
            continue
        issues.append(issue)

    issues.sort(key=lambda item: order.get(item.plan_id or "", len(order)))
    return issues


def _shift(value: Decimal, power: int) -> Decimal:
    return value.scaleb(power)


def _output_compatible(output_type: str, source_type: str, *, is_metric: bool = False) -> bool:
    """判断对外输出类型是否与字段或表达式类型兼容。"""
    if output_type == source_type:
        return True
    if is_metric and output_type in NUMERIC and source_type in NUMERIC:
        return True
    # 整数存储的金额（如分）对外可声明为小数（元）
    return output_type == "decimal" and source_type == "integer"


class _PlanChecker:
    """单份计划的业务规则收集器，尽量一次暴露全部问题而不中途停下。"""

    def __init__(self, analysis: Analysis, plan: Plan, index: int, catalog: Catalog) -> None:
        self.analysis = analysis
        self.plan = plan
        self.prefix = f"plans.{index}"
        self.catalog = catalog
        self.issues: list[PlanIssue] = []
        self.places: dict[str, TableInfo] = {}
        self.measures: dict[str, tuple[str, FieldInfo | None, Decimal | None]] = {}
        self._unverified_tables: set[str] = set()

    def add(
        self,
        rule: str,
        message: str,
        path: str,
        *,
        caliber_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        full = f"{self.prefix}.{path}" if path else self.prefix
        self.issues.append(
            PlanIssue(
                rule=rule,
                message=message,
                plan_id=self.plan.id,
                caliber_id=caliber_id,
                path=full,
                details=details or {},
            )
        )

    def _open_table(self, table_id: str, path: str) -> TableInfo | None:
        table = self.catalog.tables.get(table_id)
        if table is None or not table.is_open:
            self.add("FIELD_UNAVAILABLE", UNAVAILABLE, path)
            return None
        return table

    def _open_field(self, table: TableInfo, field_id: str, path: str) -> FieldInfo | None:
        found = table.fields.get(field_id)
        if found is None or not found.is_open:
            self.add("FIELD_UNAVAILABLE", UNAVAILABLE, path)
            return None
        return found

    def _check_identity(self, table: TableInfo, path: str) -> None:
        """检查参与计算的表是否已核实业务标识，同一张表只报一次。"""
        if table.id in self._unverified_tables:
            return
        ident = self.catalog.identity(table.id)
        if ident is None:
            self._unverified_tables.add(table.id)
            self.add(
                "KEY_UNVERIFIED",
                f"“{table.display_name}”还没有核实业务标识",
                path,
                details={"table_id": table.id},
            )
            return
        if any((f := table.fields.get(fid)) is None or not f.is_open for fid in ident.fields):
            self._unverified_tables.add(table.id)
            self.add(
                "KEY_UNVERIFIED",
                f"“{table.display_name}”的业务标识列没有开放",
                path,
                details={"table_id": table.id},
            )

    def _check_path(
        self, path: Sequence[str], start_table_id: str, end_table_id: str, path_loc: str
    ) -> None:
        """逐跳核对关系已确认、方向从多到一、键列已开放，以及沿途表已核实业务标识。"""
        cur: str | None = start_table_id
        for ri, relation_id in enumerate(path):
            spot = f"{path_loc}.{ri}"
            relation = self.catalog.relations.get(relation_id)
            if relation is None or relation.decision != "confirmed":
                self.add(
                    "RELATION_UNCONFIRMED",
                    "计划用到的关系尚未确认",
                    spot,
                    details={"relation_id": relation_id},
                )
                cur = None
                continue
            if relation.cardinality not in ("many_to_one", "one_to_one"):
                self.add(
                    "RELATION_DIRECTION",
                    "关系方向不对，会放大行数",
                    spot,
                    details={"relation_id": relation_id},
                )
                cur = None
                continue
            if cur is not None and relation.from_table != cur:
                if relation.to_table == cur:
                    self.add(
                        "RELATION_DIRECTION",
                        "关系方向反了，会放大行数",
                        spot,
                        details={"relation_id": relation_id},
                    )
                else:
                    self.add(
                        "RELATION_DIRECTION",
                        "关系路径没有首尾相连",
                        spot,
                        details={"relation_id": relation_id},
                    )
                cur = None
                continue
            left = self.catalog.tables.get(relation.from_table)
            right = self.catalog.tables.get(relation.to_table)
            keys_open = (
                left is not None
                and right is not None
                and left.is_open
                and right.is_open
                and all(
                    (fa := left.fields.get(a)) is not None
                    and fa.is_open
                    and (fb := right.fields.get(b)) is not None
                    and fb.is_open
                    for a, b in relation.pairs
                )
            )
            if not keys_open:
                self.add(
                    "RELATION_UNCONFIRMED",
                    "计划用到的关系键列没有开放",
                    spot,
                    details={"relation_id": relation_id},
                )
                cur = None
                continue
            assert right is not None
            self._check_identity(right, spot)
            cur = relation.to_table

        if cur is not None and cur != end_table_id:
            self.add("RELATION_DIRECTION", "关系路径的终点与目标表不一致", path_loc)

    def _at(self, at: str, field_id: str, path: str) -> FieldAt | None:
        table = self.places.get(at)
        if table is None:
            return None
        field = self._open_field(table, field_id, path)
        return FieldAt(at, field) if field is not None else None

    def _check_value_coercion(self, field: FieldInfo, op: str, value: Any, path: str) -> None:
        if field.data_type == "other":
            self.add(
                "ENGINE_UNSUPPORTED",
                f"“{field.display_name}”的类型不能用于分析",
                path,
            )
            return
        if op in ("is_null", "not_null"):
            return
        items = value if isinstance(value, list) else [value]
        for item in items:
            try:
                coerce(field, item, self.catalog.timezone)
            except RuleViolation as exc:
                self.add(exc.rule, exc.message, path)
                return

    def run(self) -> list[PlanIssue]:
        """执行单份计划的全部第 3 步检查。"""
        plan = self.plan
        if plan.source.source_id != self.catalog.source_ref:
            self.add("CROSS_SOURCE", "一次只能使用一个数据源", "source.source_id")
            return self.issues

        # 1. 基表、明细权限与粒度
        base_table = self._open_table(plan.base.table, "base.table")
        if base_table is not None:
            self.places["base"] = base_table
            if plan.mode == "detail" and not base_table.allow_detail:
                self.add("ACCESS_REVOKED", "该表没有开放逐行明细权限", "base.table")
            grain_ok = True
            for gi, gid in enumerate(plan.base.grain):
                if self._open_field(base_table, gid, f"base.grain.{gi}") is None:
                    grain_ok = False
            self._check_identity(base_table, "base")
            ident = self.catalog.identity(base_table.id)
            if (
                grain_ok
                and ident is not None
                and (
                    len(plan.base.grain) != len(ident.fields)
                    or set(plan.base.grain) != set(ident.fields)
                )
            ):
                self.add(
                    "KEY_UNVERIFIED",
                    f"“{base_table.display_name}”的粒度必须使用已确认的业务标识",
                    "base.grain",
                )

        # 2. 多对一 lookups
        for li, lk in enumerate(plan.lookups):
            lk_table = self._open_table(lk.table, f"lookups.{li}.table")
            if lk_table is not None:
                self.places[lk.id] = lk_table
                self._check_identity(lk_table, f"lookups.{li}.table")
            if base_table is not None:
                self._check_path(lk.path, base_table.id, lk.table, f"lookups.{li}.path")

        # 3. 预汇总 rollups
        for rui, ru in enumerate(plan.rollups):
            ru_table = self._open_table(ru.table, f"rollups.{rui}.table")
            if ru_table is not None:
                self._check_identity(ru_table, f"rollups.{rui}.table")
                if base_table is not None:
                    self._check_path(ru.path, ru_table.id, base_table.id, f"rollups.{rui}.path")
                for fi, rf in enumerate(ru.filters):
                    field = self._open_field(ru_table, rf.field, f"rollups.{rui}.filters.{fi}")
                    if field is not None:
                        self._check_value_coercion(
                            field, rf.op, rf.value, f"rollups.{rui}.filters.{fi}"
                        )
                for mi, m in enumerate(ru.measures):
                    if m.field is None:
                        self.measures[m.id] = (m.agg, None, Decimal(0))
                        continue
                    field = self._open_field(ru_table, m.field, f"rollups.{rui}.measures.{mi}")
                    if field is None:
                        continue
                    if field.data_type == "other":
                        self.add(
                            "ENGINE_UNSUPPORTED",
                            f"“{field.display_name}”的类型不能用于分析",
                            f"rollups.{rui}.measures.{mi}",
                        )
                        continue
                    if field.data_type not in NUMERIC and (
                        m.agg == "sum" or field.data_type not in TEMPORAL
                    ):
                        self.add(
                            "AGG_UNSUPPORTED",
                            f"“{field.display_name}”不是数字，不能汇总",
                            f"rollups.{rui}.measures.{mi}",
                        )
                        continue
                    self.measures[m.id] = (m.agg, field, self._missing_for(m.id, m.agg))

        # 4. 条件 filters
        for fi, item in enumerate(plan.filters):
            if isinstance(item, SearchFilter):
                for ti, target in enumerate(item.targets):
                    col = self._at(target.at, target.field, f"filters.{fi}.targets.{ti}")
                    if col is not None and col.field.data_type == "other":
                        self.add(
                            "ENGINE_UNSUPPORTED",
                            f"“{col.field.display_name}”的类型不能用于分析",
                            f"filters.{fi}.targets.{ti}",
                        )
                continue
            assert isinstance(item, FieldFilter)
            col = self._at(item.at, item.field, f"filters.{fi}")
            if col is None:
                continue
            if col.field.data_type == "other":
                self.add(
                    "ENGINE_UNSUPPORTED",
                    f"“{col.field.display_name}”的类型不能用于分析",
                    f"filters.{fi}",
                )
                continue
            if item.op == "in_window":
                if col.field.data_type not in TEMPORAL:
                    self.add(
                        "TYPE_MISMATCH",
                        f"“{col.field.display_name}”不是日期，不能按时间范围筛选",
                        f"filters.{fi}",
                    )
            elif item.param is None:
                self._check_value_coercion(col.field, item.op, item.value, f"filters.{fi}")

        # 5. 分组 dimensions
        dim_sources: dict[str, tuple[FieldAt, str | None]] = {}
        for di, dim in enumerate(plan.dimensions):
            col = self._at(dim.at, dim.field, f"dimensions.{di}")
            if col is None:
                continue
            if col.field.data_type == "other":
                self.add(
                    "ENGINE_UNSUPPORTED",
                    f"“{col.field.display_name}”的类型不能用于分析",
                    f"dimensions.{di}",
                )
                continue
            if dim.bucket and col.field.data_type not in TEMPORAL:
                self.add(
                    "TYPE_MISMATCH",
                    f"“{col.field.display_name}”不是日期，不能按时间归并",
                    f"dimensions.{di}",
                )
            dim_sources[dim.id] = (col, dim.bucket)

        # 6. 口径绑定字段开放与类型预检
        caliber_links = {link.caliber_id: (ci, link) for ci, link in enumerate(plan.calibers)}
        row_nodes: dict[str, Node] = {}
        for ci, link in enumerate(plan.calibers):
            caliber = self.analysis.caliber(link.caliber_id)
            for in_id, binding in link.inputs.items():
                if isinstance(binding, FieldBinding):
                    col = self._at(binding.at, binding.field, f"calibers.{ci}.inputs.{in_id}")
                    if col is not None:
                        if col.field.data_type == "other":
                            self.add(
                                "ENGINE_UNSUPPORTED",
                                f"“{col.field.display_name}”的类型不能用于分析",
                                f"calibers.{ci}.inputs.{in_id}",
                                caliber_id=link.caliber_id,
                            )
                        elif binding.empty_as is not None and col.field.data_type not in NUMERIC:
                            self.add(
                                "AGG_UNSUPPORTED",
                                f"“{col.field.display_name}”不是数字，空值不能按数字计算",
                                f"calibers.{ci}.inputs.{in_id}",
                                caliber_id=link.caliber_id,
                            )
            if caliber is not None:
                node = self._build_caliber_node(
                    caliber, link, f"calibers.{ci}", record_errors=False
                )
                if node is not None:
                    row_nodes[link.as_] = node

        # 7. 指标公式与汇总兼容性
        metric_sources: dict[str, tuple[str, Node | None]] = {}
        for mi, metric in enumerate(plan.metrics):
            if not isinstance(metric, CaliberMetric):
                metric_sources[metric.id] = ("integer", None)
                continue
            caliber = self.analysis.caliber(metric.caliber_id)
            pair = caliber_links.get(metric.caliber_id)
            if caliber is None or pair is None:
                continue
            _, link = pair
            m_node = self._check_metric(metric.id, caliber, link, f"metrics.{mi}")
            if m_node is not None:
                unit_node = metric_unit(m_node)
                out_type = (
                    "integer"
                    if m_node.agg in ("count_rows", "count_distinct")
                    else (unit_node.type if unit_node is not None else "decimal")
                )
                metric_sources[metric.id] = (out_type, unit_node)

        # 8. 明细列
        col_sources: dict[str, tuple[str, FieldAt | Node]] = {}
        for ci, column in enumerate(plan.columns):
            if isinstance(column, FieldColumn):
                col = self._at(column.at, column.field, f"columns.{ci}")
                if col is None:
                    continue
                if col.field.data_type == "other":
                    self.add(
                        "ENGINE_UNSUPPORTED",
                        f"“{col.field.display_name}”的类型不能用于分析",
                        f"columns.{ci}",
                    )
                    continue
                col_sources[column.id] = (col.field.data_type, col)
            else:
                assert isinstance(column, RefColumn)
                if column.ref.startswith("ms_"):
                    info = self.measures.get(column.ref)
                    if info is not None:
                        _, m_field, m_missing = info
                        leaf = self._measure_leaf(column.ref, m_field, m_missing)
                        col_sources[column.id] = (leaf.type, leaf)
                elif column.ref in row_nodes:
                    node = row_nodes[column.ref]
                    col_sources[column.id] = (node.type, node)
                else:
                    link = next((x for x in plan.calibers if x.as_ == column.ref), None)
                    caliber = self.analysis.caliber(link.caliber_id) if link else None
                    if link is not None and caliber is not None:
                        node = self._build_caliber_node(
                            caliber, link, f"columns.{ci}", record_errors=True
                        )
                        if node is not None:
                            col_sources[column.id] = (node.type, node)

        # 9. 对外输出：单位与类型兼容
        for oi, out in enumerate(plan.outputs):
            spot = f"outputs.{oi}"
            if out.from_ in dim_sources:
                col, bucket = dim_sources[out.from_]
                if not bucket and not _output_compatible(out.type, col.field.data_type):
                    self.add(
                        "TYPE_MISMATCH",
                        f"“{out.label}”的输出类型与字段类型不符",
                        f"{spot}.type",
                    )
                if out.unit:
                    self._check_output_unit(out, col, f"{spot}.unit")
            elif out.from_ in metric_sources:
                src_type, unit_node = metric_sources[out.from_]
                if not _output_compatible(out.type, src_type, is_metric=True):
                    self.add(
                        "TYPE_MISMATCH",
                        f"“{out.label}”的输出类型与指标类型不符",
                        f"{spot}.type",
                    )
                if out.unit:
                    self._check_output_unit(out, unit_node, f"{spot}.unit")
            elif out.from_ in col_sources:
                src_type, src_obj = col_sources[out.from_]
                if not _output_compatible(out.type, src_type):
                    self.add(
                        "TYPE_MISMATCH",
                        f"“{out.label}”的输出类型与列类型不符",
                        f"{spot}.type",
                    )
                if out.unit:
                    self._check_output_unit(out, src_obj, f"{spot}.unit")

        return self.issues

    def _missing_for(self, measure_id: str, agg: str) -> Decimal | None:
        for link in self.plan.calibers:
            caliber = self.analysis.caliber(link.caliber_id)
            for item in caliber.inputs if caliber else ():
                binding = link.inputs.get(item.id)
                if (
                    isinstance(binding, MeasureBinding)
                    and binding.ref == measure_id
                    and item.when_missing is not None
                ):
                    return Decimal(item.when_missing)
        return Decimal(0) if agg == "count_rows" else None

    @staticmethod
    def _measure_leaf(measure_id: str, info: FieldInfo | None, when: Decimal | None) -> Leaf:
        if info is None:
            return Leaf(
                "measure", "integer", None, 0, measure=measure_id, missing=when or Decimal(0)
            )
        exponent = info.unit_exponent or 0
        numeric = info.data_type in NUMERIC
        return Leaf(
            "measure",
            info.data_type,
            info.unit_code,
            exponent,
            measure=measure_id,
            missing=_shift(when, -exponent) if when is not None and numeric else None,
        )

    def _term_node(self, caliber: Caliber, link: PlanCaliber, term: Term) -> Node | None:
        if isinstance(term, InputTerm):
            item = next((x for x in caliber.inputs if x.id == term.input), None)
            binding = link.inputs.get(term.input)
            if item is None or binding is None:
                return None
            when = None if item.when_missing is None else Decimal(item.when_missing)
            if isinstance(binding, FieldBinding):
                table = self.places.get(binding.at)
                if table is None:
                    return None
                info = table.fields.get(binding.field)
                if info is None or not info.is_open:
                    return None
                exponent = info.unit_exponent or 0
                empty = None if binding.empty_as is None else Decimal(binding.empty_as)
                if info.data_type not in NUMERIC and empty is not None:
                    return None
                return Leaf(
                    "field",
                    info.data_type,
                    info.unit_code,
                    exponent,
                    column=FieldAt(binding.at, info),
                    missing=(
                        None
                        if when is None or binding.at == "base" or info.data_type not in NUMERIC
                        else _shift(when, -exponent)
                    ),
                    empty=None if empty is None else _shift(empty, -exponent),
                )
            if isinstance(binding, MeasureBinding):
                m_info = self.measures.get(binding.ref)
                if m_info is None:
                    return None
                _, field, _ = m_info
                return self._measure_leaf(binding.ref, field, when)
            return Leaf("row", "integer", None, 0)
        if isinstance(term, ConstTerm):
            return Const(Decimal(term.const))
        args: list[Node] = []
        for sub in term.args:
            built = self._term_node(caliber, link, sub)
            if built is None:
                return None
            args.append(built)
        return combine(term.op, args)

    def _build_caliber_node(
        self, caliber: Caliber, link: PlanCaliber, path: str, *, record_errors: bool
    ) -> Node | None:
        try:
            return self._term_node(caliber, link, caliber.value)
        except RuleViolation as exc:
            if record_errors:
                self.add(exc.rule, exc.message, path, caliber_id=caliber.id)
            return None

    def _check_metric(
        self, metric_id: str, caliber: Caliber, link: PlanCaliber, path: str
    ) -> Metric | None:
        agg = caliber.aggregate
        try:
            if agg == "ratio":
                over = self._term_node(caliber, link, caliber.value.args[0])  # type: ignore[union-attr]
                under = self._term_node(caliber, link, caliber.value.args[1])  # type: ignore[union-attr]
                if over is None or under is None:
                    return None
                whole = combine("div", [over, under])
                if whole.type not in NUMERIC or isinstance(whole, Const):
                    raise RuleViolation("AGG_UNSUPPORTED", f"“{caliber.term}”的公式不能汇总")
                return Metric(metric_id, caliber.term, agg, over, under)
            value = self._term_node(caliber, link, caliber.value)
            if value is None:
                return None
            allowed = {
                "count_distinct": (*NUMERIC, *TEMPORAL, "text", "boolean"),
                "min": (*NUMERIC, *TEMPORAL),
                "max": (*NUMERIC, *TEMPORAL),
            }.get(agg, NUMERIC)
            if value.type not in allowed:
                raise RuleViolation("AGG_UNSUPPORTED", f"“{caliber.term}”用到的列不能这样汇总")
            return Metric(metric_id, caliber.term, agg, value)
        except RuleViolation as exc:
            self.add(exc.rule, exc.message, path, caliber_id=caliber.id)
            return None

    def _check_output_unit(self, out: Any, source: FieldAt | Node | None, path: str) -> None:
        if isinstance(source, FieldAt):
            code, exponent = source.field.unit_code, source.field.unit_exponent or 0
        else:
            code, exponent = (source.unit, source.exponent) if source else (None, 0)
        if (code, exponent) == (None, 0) and out.unit.stored_exponent == 0:
            return
        if out.unit.code != code or out.unit.stored_exponent != exponent:
            self.add("UNIT_MISMATCH", f"“{out.label}”的单位与目录登记的不一致", path)
