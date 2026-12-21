"""多页看板页面协议（v1.0）定义、组件注册表与服务端独立复验引擎。

与前端 Ajv 校验共用同一套 12 类平权组件与 12 列自由栅格语义：
- 严格禁止未声明字段、未知组件类型与非受控脚本动作；
- 独立执行结构校验、跨节点语义校验、用户数据集访问权限与开放列白名单复验；
- 拦截对非数值字段应用 ``sum`` / ``avg`` / ``min`` / ``max`` 数值聚合。
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from .models import Dataset, User

PROTOCOL_VERSION = "1.0"
GRID_COLUMNS = 12

FilterOperator = Literal["eq", "ne", "contains", "gt", "gte", "lt", "lte"]
AggregateOp = Literal["count", "sum", "avg", "min", "max", "distinct"]
NumericAggregateOps = frozenset({"sum", "avg", "min", "max"})
FilterNodeTypes = frozenset({"filter-bar", "select-filter", "search-input", "segment-filter"})
DataNodeTypes = frozenset({"metric-card", "line-chart", "bar-chart", "pie-chart", "data-table"})
ActionKind = Literal["query", "reset", "switchPage"]
ScalarValue = str | float | int | bool

IdentifierStr = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")]
ShortText = Annotated[str, Field(min_length=1, max_length=128)]
HexColor = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


class StrictProtocolModel(BaseModel):
    """协议严格基类：禁止未声明属性与 NaN/Infinity，阻断任意脚本字段注入。"""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class FilterCondition(StrictProtocolModel):
    """固定过滤条件定义（用户点重置时保留）。"""

    field: ShortText
    op: FilterOperator
    value: ScalarValue


class SortSpec(StrictProtocolModel):
    """排序规则定义。"""

    field: ShortText
    direction: Literal["asc", "desc"] = "asc"


class MetricBinding(StrictProtocolModel):
    """图表或汇总区域的单指标聚合绑定。"""

    op: AggregateOp
    field: ShortText | None = None
    label: str = Field(default="", max_length=64)
    decimals: int = Field(default=2, ge=0, le=8)


class TableBadgeRule(StrictProtocolModel):
    """明细表条件徽章高亮规则。"""

    op: FilterOperator
    value: ScalarValue
    color: HexColor
    badge: bool = True


class TableColumnSpec(StrictProtocolModel):
    """数据明细表单列配置。"""

    field: ShortText
    label: str = Field(default="", max_length=64)
    align: Literal["left", "center", "right"] = "left"
    width: int | None = Field(default=None, ge=60, le=800)
    decimals: int | None = Field(default=None, ge=0, le=8)
    thousands: bool = False
    currency: Literal["", "¥", "$"] = ""
    bold: bool = False
    rules: list[TableBadgeRule] = Field(default_factory=list, max_length=12)


class FilterBarItemSpec(StrictProtocolModel):
    """组合筛选栏内的单个筛选项配置。"""

    id: IdentifierStr
    field: ShortText
    label: str = Field(default="", max_length=64)
    control: Literal["select", "input", "dateRange", "numberRange", "segment"] = "input"
    operator: Literal["eq", "contains", "between"] | None = None
    placeholder: str = Field(default="", max_length=64)
    options: list[str] = Field(default_factory=list, max_length=100)


class NodeInteractions(StrictProtocolModel):
    """节点受控联动声明：仅允许白名单动作枚举与同页筛选器引用。"""

    listenTo: list[IdentifierStr] = Field(default_factory=list, max_length=20)
    emitAction: ActionKind | None = None
    targetPageId: IdentifierStr | None = None


class BaseNode(StrictProtocolModel):
    """12 类平权组件共享的布局与绑定外壳。"""

    id: IdentifierStr
    title: str = Field(default="", max_length=128)
    span: int = Field(default=12, ge=3, le=12)
    datasetId: str | None = Field(default=None, max_length=64)
    interactions: NodeInteractions = Field(default_factory=NodeInteractions)


class HeadingProps(StrictProtocolModel):
    """标题组件属性：支持 H1 主标题 / H2 分区标题、副标题与对齐切换。"""

    level: Literal["h1", "h2"] = "h1"
    text: str = Field(min_length=1, max_length=160)
    subtitle: str = Field(default="", max_length=300)
    align: Literal["left", "center", "right"] = "left"


class HeadingNode(BaseNode):
    type: Literal["heading"] = "heading"
    props: HeadingProps


class TextProps(StrictProtocolModel):
    """文本说明组件属性。"""

    content: str = Field(min_length=1, max_length=2000)
    tone: Literal["default", "muted", "accent"] = "default"


class TextNode(BaseNode):
    type: Literal["text"] = "text"
    props: TextProps


class ActionButtonProps(StrictProtocolModel):
    """受控操作按钮属性（严禁任意脚本回调）。"""

    label: str = Field(min_length=1, max_length=64)
    variant: Literal["primary", "secondary", "outline"] = "primary"
    action: ActionKind = "query"
    targetPageId: IdentifierStr | None = None


class ActionButtonNode(BaseNode):
    type: Literal["action-button"] = "action-button"
    props: ActionButtonProps


class FilterBarProps(StrictProtocolModel):
    """组合筛选栏属性：支持多筛选控件、触发查询及重置保留固定过滤。"""

    items: list[FilterBarItemSpec] = Field(default_factory=list, max_length=12)
    showQueryButton: bool = True
    showResetButton: bool = True
    queryLabel: str = Field(default="查询", max_length=32)
    resetLabel: str = Field(default="重置", max_length=32)


class FilterBarNode(BaseNode):
    type: Literal["filter-bar"] = "filter-bar"
    props: FilterBarProps


class SelectFilterProps(StrictProtocolModel):
    """独立下拉筛选组件属性。"""

    field: ShortText
    label: str = Field(default="", max_length=64)
    placeholder: str = Field(default="全部", max_length=64)
    options: list[str] = Field(default_factory=list, max_length=200)
    clearable: bool = True


class SelectFilterNode(BaseNode):
    type: Literal["select-filter"] = "select-filter"
    props: SelectFilterProps


class SearchInputProps(StrictProtocolModel):
    """独立关键词搜索框属性。"""

    field: ShortText
    label: str = Field(default="", max_length=64)
    placeholder: str = Field(default="输入关键词搜索", max_length=64)
    operator: Literal["contains", "eq"] = "contains"


class SearchInputNode(BaseNode):
    type: Literal["search-input"] = "search-input"
    props: SearchInputProps


class SegmentFilterProps(StrictProtocolModel):
    """独立分段切换筛选组件属性。"""

    field: ShortText
    label: str = Field(default="", max_length=64)
    options: list[str] = Field(default_factory=list, max_length=24)
    includeAll: bool = True
    allLabel: str = Field(default="全部", max_length=32)


class SegmentFilterNode(BaseNode):
    type: Literal["segment-filter"] = "segment-filter"
    props: SegmentFilterProps


class MetricCardProps(StrictProtocolModel):
    """指标卡属性：按全部命中明细汇总，不受明细表分页影响。"""

    op: AggregateOp = "sum"
    field: ShortText | None = None
    label: str = Field(default="", max_length=64)
    decimals: int = Field(default=2, ge=0, le=8)
    prefix: str = Field(default="", max_length=16)
    suffix: str = Field(default="", max_length=16)
    trendText: str = Field(default="", max_length=64)
    fixedFilters: list[FilterCondition] = Field(default_factory=list, max_length=20)


class MetricCardNode(BaseNode):
    type: Literal["metric-card"] = "metric-card"
    props: MetricCardProps


class LineChartProps(StrictProtocolModel):
    """折线图属性（Apache ECharts）。"""

    dimension: ShortText
    metric: MetricBinding
    sortDirection: Literal["asc", "desc"] = "asc"
    limit: int = Field(default=12, ge=1, le=50)
    smooth: bool = True
    area: bool = True
    fixedFilters: list[FilterCondition] = Field(default_factory=list, max_length=20)


class LineChartNode(BaseNode):
    type: Literal["line-chart"] = "line-chart"
    props: LineChartProps


class BarChartProps(StrictProtocolModel):
    """柱状图属性（Apache ECharts）。"""

    dimension: ShortText
    metric: MetricBinding
    sortDirection: Literal["asc", "desc"] = "desc"
    limit: int = Field(default=12, ge=1, le=50)
    horizontal: bool = False
    fixedFilters: list[FilterCondition] = Field(default_factory=list, max_length=20)


class BarChartNode(BaseNode):
    type: Literal["bar-chart"] = "bar-chart"
    props: BarChartProps


class PieChartProps(StrictProtocolModel):
    """环形/饼图占比属性（Apache ECharts）。"""

    dimension: ShortText
    metric: MetricBinding
    donut: bool = True
    limit: int = Field(default=8, ge=1, le=20)
    fixedFilters: list[FilterCondition] = Field(default_factory=list, max_length=20)


class PieChartNode(BaseNode):
    type: Literal["pie-chart"] = "pie-chart"
    props: PieChartProps


class DataTableProps(StrictProtocolModel):
    """数据明细表属性（TanStack Table 驱动排序、格式化与分页）。"""

    columns: list[TableColumnSpec] = Field(min_length=1, max_length=50)
    pageSize: int = Field(default=20, ge=1, le=200)
    defaultSort: list[SortSpec] = Field(default_factory=list, max_length=5)
    striped: bool = False
    bordered: bool = False
    fixedFilters: list[FilterCondition] = Field(default_factory=list, max_length=20)


class DataTableNode(BaseNode):
    type: Literal["data-table"] = "data-table"
    props: DataTableProps


DashboardNode = Annotated[
    HeadingNode
    | TextNode
    | ActionButtonNode
    | FilterBarNode
    | SelectFilterNode
    | SearchInputNode
    | SegmentFilterNode
    | MetricCardNode
    | LineChartNode
    | BarChartNode
    | PieChartNode
    | DataTableNode,
    Field(discriminator="type"),
]


class DashboardPage(StrictProtocolModel):
    """看板单个页签定义，独占 12 列栅格布局与平权组件列表。"""

    id: IdentifierStr
    name: str = Field(min_length=1, max_length=64)
    columns: Literal[12] = 12
    nodes: list[DashboardNode] = Field(default_factory=list, max_length=80)


class DashboardSchema(StrictProtocolModel):
    """多页看板顶层协议对象（v1.0）。"""

    protocolVersion: Literal["1.0"] = "1.0"
    title: ShortText
    defaultDatasetId: str | None = Field(default=None, max_length=64)
    fixedFilters: list[FilterCondition] = Field(default_factory=list, max_length=20)
    pages: list[DashboardPage] = Field(min_length=1, max_length=20)


class ValidationIssue(BaseModel):
    """结构化协议复验问题条目，供前端属性面板与 AI 诊断展示。"""

    code: str
    path: str
    message: str
    severity: Literal["error", "warning"] = "error"
    pageId: str | None = None
    nodeId: str | None = None


class ValidationResult(BaseModel):
    """协议复验汇总响应。"""

    valid: bool
    protocolVersion: str = PROTOCOL_VERSION
    issues: list[ValidationIssue] = Field(default_factory=list)
    datasetRefs: list[str] = Field(default_factory=list)
    emptyPageIds: list[str] = Field(default_factory=list)


# 12 类平权组件注册表（供服务端协议端点、AI 规划与前端组件库保持单一口径）
COMPONENT_REGISTRY: list[dict[str, Any]] = [
    {
        "type": "heading",
        "label": "标题",
        "group": "basic",
        "groupLabel": "基础展示组件",
        "defaultSpan": 12,
        "minSpan": 3,
        "maxSpan": 12,
        "requiresDataset": False,
        "supportedActions": [],
        "description": "支持 H1 主标题、H2 分区标题、副标题与对齐方式",
    },
    {
        "type": "text",
        "label": "文本说明",
        "group": "basic",
        "groupLabel": "基础展示组件",
        "defaultSpan": 6,
        "minSpan": 3,
        "maxSpan": 12,
        "requiresDataset": False,
        "supportedActions": [],
        "description": "展示指标口径、业务注释或使用说明",
    },
    {
        "type": "action-button",
        "label": "操作按钮",
        "group": "basic",
        "groupLabel": "基础展示组件",
        "defaultSpan": 3,
        "minSpan": 3,
        "maxSpan": 12,
        "requiresDataset": False,
        "supportedActions": ["query", "reset", "switchPage"],
        "description": "触发受控动作：查询、重置筛选或切换页签",
    },
    {
        "type": "filter-bar",
        "label": "组合筛选栏",
        "group": "filter",
        "groupLabel": "输入与筛选组件",
        "defaultSpan": 12,
        "minSpan": 6,
        "maxSpan": 12,
        "requiresDataset": True,
        "supportedActions": ["query", "reset"],
        "description": "集合多个下拉、搜索、区间、分段条件并联动全页数据组件",
    },
    {
        "type": "select-filter",
        "label": "下拉筛选",
        "group": "filter",
        "groupLabel": "输入与筛选组件",
        "defaultSpan": 4,
        "minSpan": 3,
        "maxSpan": 12,
        "requiresDataset": True,
        "supportedActions": ["query"],
        "description": "单字段下拉精准筛选，可自动读取数据集去重选项",
    },
    {
        "type": "search-input",
        "label": "搜索框",
        "group": "filter",
        "groupLabel": "输入与筛选组件",
        "defaultSpan": 4,
        "minSpan": 3,
        "maxSpan": 12,
        "requiresDataset": True,
        "supportedActions": ["query"],
        "description": "针对指定字段执行包含或精确搜索",
    },
    {
        "type": "segment-filter",
        "label": "分段切换",
        "group": "filter",
        "groupLabel": "输入与筛选组件",
        "defaultSpan": 4,
        "minSpan": 3,
        "maxSpan": 12,
        "requiresDataset": True,
        "supportedActions": ["query"],
        "description": "高频枚举维度的快速分段切换器",
    },
    {
        "type": "metric-card",
        "label": "指标卡",
        "group": "data",
        "groupLabel": "数据与图表组件",
        "defaultSpan": 4,
        "minSpan": 3,
        "maxSpan": 12,
        "requiresDataset": True,
        "supportedActions": [],
        "description": "按全部命中明细计算单指标汇总，不受明细分页影响",
    },
    {
        "type": "line-chart",
        "label": "折线图",
        "group": "data",
        "groupLabel": "数据与图表组件",
        "defaultSpan": 8,
        "minSpan": 4,
        "maxSpan": 12,
        "requiresDataset": True,
        "supportedActions": [],
        "description": "基于 ECharts 渲染趋势变化，默认展示前 12 组",
    },
    {
        "type": "bar-chart",
        "label": "柱状图",
        "group": "data",
        "groupLabel": "数据与图表组件",
        "defaultSpan": 6,
        "minSpan": 4,
        "maxSpan": 12,
        "requiresDataset": True,
        "supportedActions": [],
        "description": "基于 ECharts 渲染分组对比，默认展示前 12 组",
    },
    {
        "type": "pie-chart",
        "label": "环形占比",
        "group": "data",
        "groupLabel": "数据与图表组件",
        "defaultSpan": 4,
        "minSpan": 4,
        "maxSpan": 12,
        "requiresDataset": True,
        "supportedActions": [],
        "description": "基于 ECharts 渲染结构占比，支持环形与饼图切换",
    },
    {
        "type": "data-table",
        "label": "数据明细表",
        "group": "data",
        "groupLabel": "数据与图表组件",
        "defaultSpan": 12,
        "minSpan": 6,
        "maxSpan": 12,
        "requiresDataset": True,
        "supportedActions": [],
        "description": "基于 TanStack Table 渲染可排序、分页与条件徽章高亮的明细表",
    },
]

_DASHBOARD_ADAPTER = TypeAdapter(DashboardSchema)


def export_dashboard_json_schema() -> dict[str, Any]:
    """导出协议 v1.0 的标准 JSON Schema，供前端、AI 与排查核对。"""
    return _DASHBOARD_ADAPTER.json_schema()


def extract_dataset_refs(schema: DashboardSchema) -> list[str]:
    """按出现顺序提取看板引用的全部去重数据集 ID。"""
    refs: list[str] = []
    seen: set[str] = set()

    def _add(ds_id: str | None) -> None:
        if ds_id and ds_id not in seen:
            seen.add(ds_id)
            refs.append(ds_id)

    _add(schema.defaultDatasetId)
    for page in schema.pages:
        for node in page.nodes:
            _add(node.datasetId)
    return refs


def _resolve_accessible_dataset(db: Session, dataset_id: str, user: User) -> Dataset | None:
    """检查数据集是否存在且允许当前用户访问（个人仅归属者可读，系统须启用）。"""
    row = db.get(Dataset, dataset_id)
    if not row:
        return None
    if row.source_type == "file":
        return row if row.owner_id == user.id else None
    return row if row.is_active else None


def _dataset_field_types(dataset: Dataset) -> tuple[set[str], dict[str, str]]:
    """提取数据集允许访问的列白名单及字段类型映射。"""
    allowed = set(dataset.allowed_columns_json or [])
    types: dict[str, str] = {}
    for col in dataset.schema_json or []:
        name = col.get("name")
        if name:
            types[str(name)] = str(col.get("type") or "string")
    return allowed, types


def _validate_metric_semantics(
    op: AggregateOp,
    field: str | None,
    path: str,
    page_id: str,
    node_id: str,
    allowed: set[str] | None,
    field_types: dict[str, str] | None,
    issues: list[ValidationIssue],
) -> None:
    """校验聚合指标字段必填性、白名单与数值聚合类型约束。"""
    if op != "count" and not field:
        issues.append(
            ValidationIssue(
                code="METRIC_FIELD_REQUIRED",
                path=path,
                message=f"聚合方式 {op} 必须指定有效字段",
                pageId=page_id,
                nodeId=node_id,
            )
        )
        return
    if not field:
        return
    if allowed is not None and field not in allowed:
        issues.append(
            ValidationIssue(
                code="FIELD_NOT_ALLOWED",
                path=path,
                message=f"字段「{field}」不存在或未在数据集中开放",
                pageId=page_id,
                nodeId=node_id,
            )
        )
        return
    if field_types is not None and op in NumericAggregateOps and field_types.get(field) != "number":
        issues.append(
            ValidationIssue(
                code="NON_NUMERIC_AGGREGATION",
                path=path,
                message=f"字段「{field}」为非数值类型，不支持 {op} 数值聚合",
                pageId=page_id,
                nodeId=node_id,
            )
        )


def _validate_field_allowed(
    field: str,
    path: str,
    page_id: str | None,
    node_id: str | None,
    allowed: set[str],
    issues: list[ValidationIssue],
) -> None:
    """校验单个字段引用是否在数据集白名单中。"""
    if field not in allowed:
        issues.append(
            ValidationIssue(
                code="FIELD_NOT_ALLOWED",
                path=path,
                message=f"字段「{field}」不存在或未在数据集中开放",
                pageId=page_id,
                nodeId=node_id,
            )
        )


def validate_dashboard_schema(
    raw: Any,
    *,
    db: Session | None = None,
    user: User | None = None,
) -> tuple[DashboardSchema | None, ValidationResult]:
    """对原始页面 JSON 执行严格结构复验、跨节点语义校验与数据集白名单复验。

    Args:
        raw: 待复验的原始字典或 JSON 结构。
        db: 可选平台数据库会话；与 ``user`` 同时传入时启用数据集权限与列白名单复验。
        user: 可选当前登录用户。

    Returns:
        ``(parsed_schema_or_none, validation_result)`` 二元组。
    """
    issues: list[ValidationIssue] = []
    try:
        schema = _DASHBOARD_ADAPTER.validate_python(raw)
    except ValidationError as exc:
        for err in exc.errors():
            loc_parts = [str(part) for part in err.get("loc", ())]
            path = ".".join(loc_parts) if loc_parts else "$"
            err_type = err.get("type", "schema_error")
            msg = err.get("msg", "页面协议结构校验失败")
            if err_type == "union_tag_invalid":
                code = "UNKNOWN_COMPONENT_TYPE"
                msg = f"存在未注册的组件类型（{msg}）"
            elif err_type == "extra_forbidden":
                code = "FORBIDDEN_FIELD"
                msg = f"包含协议不允许的字段：{loc_parts[-1] if loc_parts else path}"
            else:
                code = "SCHEMA_VALIDATION_ERROR"
            issues.append(ValidationIssue(code=code, path=path, message=msg))
        return None, ValidationResult(valid=False, issues=issues)

    # 1. 页面唯一性与空页统计
    page_ids: set[str] = set()
    page_names: set[str] = set()
    empty_page_ids: list[str] = []
    all_node_ids: set[str] = set()

    for page_idx, page in enumerate(schema.pages):
        p_path = f"pages[{page_idx}]"
        if page.id in page_ids:
            issues.append(
                ValidationIssue(
                    code="DUPLICATE_PAGE_ID",
                    path=f"{p_path}.id",
                    message=f"页面标识重复：{page.id}",
                    pageId=page.id,
                )
            )
        page_ids.add(page.id)

        if page.name in page_names:
            issues.append(
                ValidationIssue(
                    code="DUPLICATE_PAGE_NAME",
                    path=f"{p_path}.name",
                    message=f"页面名称在同一看板内不能重复：{page.name}",
                    pageId=page.id,
                )
            )
        page_names.add(page.name)

        if not page.nodes:
            empty_page_ids.append(page.id)

        for node_idx, node in enumerate(page.nodes):
            if node.id in all_node_ids:
                issues.append(
                    ValidationIssue(
                        code="DUPLICATE_NODE_ID",
                        path=f"{p_path}.nodes[{node_idx}].id",
                        message=f"组件标识重复：{node.id}",
                        pageId=page.id,
                        nodeId=node.id,
                    )
                )
            all_node_ids.add(node.id)

    # 2. 数据集权限解析（仅在提供 db 与 user 时执行）
    dataset_cache: dict[str, tuple[set[str], dict[str, str]]] = {}
    inaccessible_datasets: set[str] = set()
    dataset_refs = extract_dataset_refs(schema)

    if db is not None and user is not None:
        for ds_id in dataset_refs:
            row = _resolve_accessible_dataset(db, ds_id, user)
            if row is None:
                inaccessible_datasets.add(ds_id)
                issues.append(
                    ValidationIssue(
                        code="DATASET_INACCESSIBLE",
                        path="defaultDatasetId" if ds_id == schema.defaultDatasetId else "datasets",
                        message=f"数据集「{ds_id}」不存在、已停用或当前账号无权访问",
                    )
                )
            else:
                dataset_cache[ds_id] = _dataset_field_types(row)

        # 全局固定过滤字段白名单校验
        if schema.defaultDatasetId and schema.defaultDatasetId in dataset_cache:
            default_allowed, _ = dataset_cache[schema.defaultDatasetId]
            for f_idx, flt in enumerate(schema.fixedFilters):
                _validate_field_allowed(
                    flt.field,
                    f"fixedFilters[{f_idx}].field",
                    None,
                    None,
                    default_allowed,
                    issues,
                )

    # 3. 逐页、逐节点语义与绑定复验
    for page_idx, page in enumerate(schema.pages):
        p_path = f"pages[{page_idx}]"
        page_node_types = {n.id: n.type for n in page.nodes}

        for node_idx, node in enumerate(page.nodes):
            n_path = f"{p_path}.nodes[{node_idx}]"

            # 受控切页目标校验
            if node.type == "action-button" and node.props.action == "switchPage":
                if not node.props.targetPageId or node.props.targetPageId not in page_ids:
                    issues.append(
                        ValidationIssue(
                            code="INVALID_TARGET_PAGE",
                            path=f"{n_path}.props.targetPageId",
                            message="切页按钮必须指向当前看板中存在的页面",
                            pageId=page.id,
                            nodeId=node.id,
                        )
                    )
            if node.interactions.emitAction == "switchPage":
                if (
                    not node.interactions.targetPageId
                    or node.interactions.targetPageId not in page_ids
                ):
                    issues.append(
                        ValidationIssue(
                            code="INVALID_TARGET_PAGE",
                            path=f"{n_path}.interactions.targetPageId",
                            message="切页交互必须指向当前看板中存在的页面",
                            pageId=page.id,
                            nodeId=node.id,
                        )
                    )

            # 同页筛选器联动引用校验
            for ref_idx, ref_id in enumerate(node.interactions.listenTo):
                ref_type = page_node_types.get(ref_id)
                if ref_type is None or ref_type not in FilterNodeTypes:
                    issues.append(
                        ValidationIssue(
                            code="INVALID_FILTER_REF",
                            path=f"{n_path}.interactions.listenTo[{ref_idx}]",
                            message=f"联动引用的筛选组件「{ref_id}」不存在或非筛选类组件",
                            pageId=page.id,
                            nodeId=node.id,
                        )
                    )

            effective_ds_id = node.datasetId or schema.defaultDatasetId
            allowed: set[str] | None = None
            field_types: dict[str, str] | None = None
            if effective_ds_id and effective_ds_id in dataset_cache:
                allowed, field_types = dataset_cache[effective_ds_id]

            # 节点级字段与聚合语义复验
            if node.type == "metric-card":
                _validate_metric_semantics(
                    node.props.op,
                    node.props.field,
                    f"{n_path}.props.field",
                    page.id,
                    node.id,
                    allowed,
                    field_types,
                    issues,
                )
                if allowed is not None:
                    for f_idx, flt in enumerate(node.props.fixedFilters):
                        _validate_field_allowed(
                            flt.field,
                            f"{n_path}.props.fixedFilters[{f_idx}].field",
                            page.id,
                            node.id,
                            allowed,
                            issues,
                        )
            elif node.type in ("line-chart", "bar-chart", "pie-chart"):
                if allowed is not None:
                    _validate_field_allowed(
                        node.props.dimension,
                        f"{n_path}.props.dimension",
                        page.id,
                        node.id,
                        allowed,
                        issues,
                    )
                _validate_metric_semantics(
                    node.props.metric.op,
                    node.props.metric.field,
                    f"{n_path}.props.metric.field",
                    page.id,
                    node.id,
                    allowed,
                    field_types,
                    issues,
                )
                if allowed is not None:
                    for f_idx, flt in enumerate(node.props.fixedFilters):
                        _validate_field_allowed(
                            flt.field,
                            f"{n_path}.props.fixedFilters[{f_idx}].field",
                            page.id,
                            node.id,
                            allowed,
                            issues,
                        )
            elif node.type == "data-table":
                col_fields = [c.field for c in node.props.columns]
                if len(set(col_fields)) != len(col_fields):
                    issues.append(
                        ValidationIssue(
                            code="DUPLICATE_TABLE_COLUMN",
                            path=f"{n_path}.props.columns",
                            message="明细表不能包含重复字段列",
                            pageId=page.id,
                            nodeId=node.id,
                        )
                    )
                if allowed is not None:
                    for c_idx, col in enumerate(node.props.columns):
                        _validate_field_allowed(
                            col.field,
                            f"{n_path}.props.columns[{c_idx}].field",
                            page.id,
                            node.id,
                            allowed,
                            issues,
                        )
                    for s_idx, srt in enumerate(node.props.defaultSort):
                        _validate_field_allowed(
                            srt.field,
                            f"{n_path}.props.defaultSort[{s_idx}].field",
                            page.id,
                            node.id,
                            allowed,
                            issues,
                        )
                    for f_idx, flt in enumerate(node.props.fixedFilters):
                        _validate_field_allowed(
                            flt.field,
                            f"{n_path}.props.fixedFilters[{f_idx}].field",
                            page.id,
                            node.id,
                            allowed,
                            issues,
                        )
            elif node.type == "filter-bar":
                item_ids = [item.id for item in node.props.items]
                if len(set(item_ids)) != len(item_ids):
                    issues.append(
                        ValidationIssue(
                            code="DUPLICATE_FILTER_ITEM_ID",
                            path=f"{n_path}.props.items",
                            message="组合筛选栏内筛选项标识不能重复",
                            pageId=page.id,
                            nodeId=node.id,
                        )
                    )
                if allowed is not None:
                    for i_idx, item in enumerate(node.props.items):
                        _validate_field_allowed(
                            item.field,
                            f"{n_path}.props.items[{i_idx}].field",
                            page.id,
                            node.id,
                            allowed,
                            issues,
                        )
            elif node.type in ("select-filter", "search-input", "segment-filter"):
                if allowed is not None:
                    _validate_field_allowed(
                        node.props.field,
                        f"{n_path}.props.field",
                        page.id,
                        node.id,
                        allowed,
                        issues,
                    )

    has_error = any(issue.severity == "error" for issue in issues)
    return schema, ValidationResult(
        valid=not has_error,
        issues=issues,
        datasetRefs=dataset_refs,
        emptyPageIds=empty_page_ids,
    )
