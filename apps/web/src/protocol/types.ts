/**
 * 多页看板页面协议（v1.0）核心 TypeScript 类型定义。
 * 与后端 ``apps/api/app/dashboard_protocol.py`` 保持完全一致的字段与枚举语义。
 */

/** 支持的过滤比较操作符（禁止任意表达式）。 */
export type FilterOperator = 'eq' | 'ne' | 'contains' | 'gt' | 'gte' | 'lt' | 'lte'

/** 支持的数据聚合函数。 */
export type AggregateOp = 'count' | 'sum' | 'avg' | 'min' | 'max' | 'distinct'

/** 仅允许在数值列上执行的聚合操作集合。 */
export const NUMERIC_AGGREGATE_OPS: ReadonlySet<AggregateOp> = new Set(['sum', 'avg', 'min', 'max'])

/** 受控交互动作枚举（严禁任意脚本或表达式）。 */
export type ControlledAction = 'query' | 'reset' | 'switchPage'

/** 12 类已注册平权组件类型枚举。 */
export type DashboardNodeType =
  | 'heading'
  | 'text'
  | 'action-button'
  | 'filter-bar'
  | 'select-filter'
  | 'search-input'
  | 'segment-filter'
  | 'metric-card'
  | 'line-chart'
  | 'bar-chart'
  | 'pie-chart'
  | 'data-table'

/** 组件库分组键。 */
export type ComponentGroupKey = 'basic' | 'filter' | 'data'

/** 标量过滤值类型。 */
export type ScalarFilterValue = string | number | boolean

/** 固定过滤条件（重置用户输入时始终保留）。 */
export interface FilterCondition {
  /** 绑定字段名（须在数据集开放白名单中）。 */
  field: string
  /** 比较操作符。 */
  op: FilterOperator
  /** 比较目标值。 */
  value: ScalarFilterValue
}

/** 排序定义。 */
export interface SortRule {
  /** 排序字段名。 */
  field: string
  /** 排序方向。 */
  direction: 'asc' | 'desc'
}

/** 指标聚合绑定定义。 */
export interface MetricBinding {
  /** 聚合方式。 */
  op: AggregateOp
  /** 聚合字段；仅 `op === 'count'` 时可省略为 null（表示 `COUNT(*)`）。 */
  field?: string | null
  /** 展示标签，缺省时按字段与聚合方式自动拼接。 */
  label?: string
  /** 小数位数（0~8）。 @default 2 */
  decimals?: number
}

/** 明细表条件徽章高亮规则。 */
export interface TableBadgeRule {
  op: FilterOperator
  value: ScalarFilterValue
  /** 六位十六进制色值（如 `#16a34a`）。 */
  color: string
  /** 是否渲染为徽章胶囊。 @default true */
  badge?: boolean
}

/** 数据明细表单列配置。 */
export interface TableColumnSpec {
  field: string
  label?: string
  align?: 'left' | 'center' | 'right'
  width?: number | null
  decimals?: number | null
  thousands?: boolean
  currency?: '' | '¥' | '$'
  bold?: boolean
  rules?: TableBadgeRule[]
}

/** 组合筛选栏单个筛选项配置。 */
export interface FilterBarItemSpec {
  id: string
  field: string
  label?: string
  control: 'select' | 'input' | 'dateRange' | 'numberRange' | 'segment'
  operator?: 'eq' | 'contains' | 'between' | null
  placeholder?: string
  options?: string[]
}

/** 节点受控联动声明。 */
export interface NodeInteractions {
  /** 显式监听的同页筛选组件 ID 列表；为空表示默认响应同页所有筛选器。 */
  listenTo?: string[]
  /** 触发的受控动作类型。 */
  emitAction?: ControlledAction | null
  /** `emitAction === 'switchPage'` 时的目标页 ID。 */
  targetPageId?: string | null
}

/** 12 类平权组件共享外壳。 */
export interface BaseDashboardNode {
  /** 看板内唯一节点标识（`^[a-zA-Z0-9_-]+$`）。 */
  id: string
  /** 组件标题（卡片头部或无障碍标签）。 */
  title?: string
  /** 12 列自由栅格下的占宽（整数 `3 ~ 12`）。 */
  span: number
  /** 节点绑定的数据集 ID；为空时继承看板 `defaultDatasetId`。 */
  datasetId?: string | null
  /** 受控交互与联动声明。 */
  interactions?: NodeInteractions
}

export interface HeadingProps {
  level: 'h1' | 'h2'
  text: string
  subtitle?: string
  align?: 'left' | 'center' | 'right'
}

export interface TextProps {
  content: string
  tone?: 'default' | 'muted' | 'accent'
}

export interface ActionButtonProps {
  label: string
  variant?: 'primary' | 'secondary' | 'outline'
  action: ControlledAction
  targetPageId?: string | null
}

export interface FilterBarProps {
  items: FilterBarItemSpec[]
  showQueryButton?: boolean
  showResetButton?: boolean
  queryLabel?: string
  resetLabel?: string
}

export interface SelectFilterProps {
  field: string
  label?: string
  placeholder?: string
  options?: string[]
  clearable?: boolean
}

export interface SearchInputProps {
  field: string
  label?: string
  placeholder?: string
  operator?: 'contains' | 'eq'
}

export interface SegmentFilterProps {
  field: string
  label?: string
  options?: string[]
  includeAll?: boolean
  allLabel?: string
}

export interface MetricCardProps {
  op: AggregateOp
  field?: string | null
  label?: string
  decimals?: number
  prefix?: string
  suffix?: string
  trendText?: string
  fixedFilters?: FilterCondition[]
}

export interface LineChartProps {
  dimension: string
  metric: MetricBinding
  sortDirection?: 'asc' | 'desc'
  limit?: number
  smooth?: boolean
  area?: boolean
  fixedFilters?: FilterCondition[]
}

export interface BarChartProps {
  dimension: string
  metric: MetricBinding
  sortDirection?: 'asc' | 'desc'
  limit?: number
  horizontal?: boolean
  fixedFilters?: FilterCondition[]
}

export interface PieChartProps {
  dimension: string
  metric: MetricBinding
  donut?: boolean
  limit?: number
  fixedFilters?: FilterCondition[]
}

export interface DataTableProps {
  columns: TableColumnSpec[]
  pageSize?: number
  defaultSort?: SortRule[]
  striped?: boolean
  bordered?: boolean
  fixedFilters?: FilterCondition[]
}

export interface HeadingNode extends BaseDashboardNode {
  type: 'heading'
  props: HeadingProps
}

export interface TextNode extends BaseDashboardNode {
  type: 'text'
  props: TextProps
}

export interface ActionButtonNode extends BaseDashboardNode {
  type: 'action-button'
  props: ActionButtonProps
}

export interface FilterBarNode extends BaseDashboardNode {
  type: 'filter-bar'
  props: FilterBarProps
}

export interface SelectFilterNode extends BaseDashboardNode {
  type: 'select-filter'
  props: SelectFilterProps
}

export interface SearchInputNode extends BaseDashboardNode {
  type: 'search-input'
  props: SearchInputProps
}

export interface SegmentFilterNode extends BaseDashboardNode {
  type: 'segment-filter'
  props: SegmentFilterProps
}

export interface MetricCardNode extends BaseDashboardNode {
  type: 'metric-card'
  props: MetricCardProps
}

export interface LineChartNode extends BaseDashboardNode {
  type: 'line-chart'
  props: LineChartProps
}

export interface BarChartNode extends BaseDashboardNode {
  type: 'bar-chart'
  props: BarChartProps
}

export interface PieChartNode extends BaseDashboardNode {
  type: 'pie-chart'
  props: PieChartProps
}

export interface DataTableNode extends BaseDashboardNode {
  type: 'data-table'
  props: DataTableProps
}

/** 合法的 12 类平权组件联合类型。 */
export type DashboardNode =
  | HeadingNode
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
  | DataTableNode

/** 看板单页定义。 */
export interface DashboardPage {
  id: string
  name: string
  columns: 12
  nodes: DashboardNode[]
}

/** 多页看板顶层页面协议（v1.0）。 */
export interface DashboardSchema {
  protocolVersion: '1.0'
  title: string
  defaultDatasetId?: string | null
  fixedFilters?: FilterCondition[]
  pages: DashboardPage[]
}

/** 数据集字段元信息（与阶段二 `/api/datasets` 保持一致）。 */
export interface DatasetColumnMeta {
  name: string
  type: 'string' | 'number' | 'date' | 'boolean'
  enumHint?: boolean
}

/** 渲染器与前端复验所需的数据集上下文描述。 */
export interface DatasetDescriptor {
  id: string
  name: string
  isActive: boolean
  allowedColumns: string[]
  schema: DatasetColumnMeta[]
}

/** 结构或语义校验问题项。 */
export interface ProtocolIssue {
  code: string
  path: string
  message: string
  severity: 'error' | 'warning'
  pageId?: string | null
  nodeId?: string | null
}

/** 协议校验结果汇总。 */
export interface ProtocolValidationResult {
  valid: boolean
  protocolVersion: string
  issues: ProtocolIssue[]
  datasetRefs: string[]
  emptyPageIds: string[]
}

/** 统一数据集查询请求载荷（对应 `POST /api/datasets/{id}/query`）。 */
export interface DatasetQueryPayload {
  columns?: string[]
  filters?: FilterCondition[]
  sort?: SortRule[]
  groupBy?: string[]
  metrics?: Array<{ op: AggregateOp; field?: string | null; label?: string }>
  page?: number
  pageSize?: number
}

/** 统一数据集查询响应载荷。 */
export interface DatasetQueryResponse {
  columns: string[]
  rows: Array<Array<string | number | boolean | null>>
  total: number
  page: number
  pageSize: number
  summary: { count: number; totals: Array<string | number | boolean | null> } | null
}

/** 渲染器数据查询适配器抽象：支持真实后端 API 或离线内存数据演练。 */
export interface DashboardDataAdapter {
  /** 执行明细或聚合查询。 */
  query: (datasetId: string, payload: DatasetQueryPayload) => Promise<DatasetQueryResponse>
  /** 获取指定字段的去重筛选项列表。 */
  distinctValues?: (datasetId: string, field: string) => Promise<string[]>
}

/** 渲染器运行模式：设计态、窗体内预览态、正式展示态、只读分享态。 */
export type RendererMode = 'design' | 'preview' | 'present' | 'share'
