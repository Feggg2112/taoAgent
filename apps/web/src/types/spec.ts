/** 前端与后端共享的数据契约类型定义，对应 `apps/api/app/schemas.py` 与 `docs/接口契约.md`。 */

/** 工作表推断出的列数据类型。 */
export type FieldType = 'string' | 'number' | 'date' | 'boolean'
/** 过滤条件与条件标签共用的比较运算符。 */
export type FilterOp = 'eq' | 'ne' | 'contains' | 'gt' | 'gte' | 'lt' | 'lte'
/** 表格单元格与条件值支持的标量类型。 */
export type ScalarValue = string | number | boolean

/** 单列字段元数据，由解析 Worker 生成并在规划请求中上报后端。 */
export interface FieldMeta {
  /** 表头字段名。 */
  name: string
  /** 自动推断出的列类型。 */
  type: FieldType
  /** 唯一值较少且小于总行数时为 true，提示规划器推荐下拉筛选。 */
  enumHint?: boolean
}

/** 创建或更新智能体的请求载荷。 */
export interface AgentPayload {
  /** 智能体显示名称。 */
  name: string
  /** 用途简介。 */
  description: string
  /** 附加给大模型的系统提示词。 */
  systemPrompt: string
  /** 业务知识条目列表。 */
  knowledge: string[]
  /** 字段别名到真实字段名的映射。 */
  fieldAliases: Record<string, string>
  /** 绑定模型 ID；空字符串跟随默认模型，'offline' 强制使用离线规则。 */
  modelId: string
  /** 新打开表格时的默认每页条数。 */
  defaultPageSize: number
}

/** 已持久化的智能体配置。 */
export interface AgentItem extends AgentPayload {
  /** 服务端生成的唯一 ID。 */
  id: string
}

/** 创建、更新或测试模型的请求载荷。 */
export interface ModelPayload {
  /** 模型配置显示名称。 */
  name: string
  /** OpenAI 兼容接口 Base URL（不含认证信息与查询参数）。 */
  baseUrl: string
  /** 请求时传递的模型标识。 */
  model: string
  /** 明文 API Key；留空且配合 keepKey/savedId 时可复用服务端已有密钥。 */
  apiKey: string
  /** 服务端环境变量名（须符合后端白名单前缀）。 */
  keyEnv: string
  /** 请求超时时间（秒）。 */
  timeout: number
  /** 是否设为全局默认模型。 */
  isDefault: boolean
}

/** 服务端返回的脱敏模型配置。 */
export interface ModelItem {
  /** 服务端生成的唯一 ID。 */
  id: string
  /** 模型配置显示名称。 */
  name: string
  /** OpenAI 兼容接口 Base URL。 */
  baseUrl: string
  /** 模型标识。 */
  model: string
  /** 服务端是否已保存明文 API Key（代替明文返回）。 */
  hasApiKey: boolean
  /** 绑定的环境变量名。 */
  keyEnv: string
  /** 请求超时时间（秒）。 */
  timeout: number
  /** 是否为当前默认模型。 */
  isDefault: boolean
}

/** 单元格条件样式或徽章标签规则。 */
export interface ColumnRule {
  /** 比较运算符。 */
  op: FilterOp
  /** 比较目标值。 */
  value: ScalarValue
  /** 六位十六进制前景色（#RRGGBB）。 */
  color: string
  /** 为 true 时以徽章标签渲染，否则仅染色文本。 @default true */
  badge?: boolean
}

/** 明细表列展示配置。 */
export interface ColumnSpec {
  /** 对应工作表真实字段名。 */
  field: string
  /** 自定义表头显示文案；缺省回退为 field。 */
  label?: string
  /** 单元格对齐方式。 @default 'left' */
  align?: 'left' | 'center' | 'right'
  /** 固定列宽（px）；缺省自适应。 */
  width?: number | null
  /** 数值小数位数。 */
  decimals?: number | null
  /** 是否启用千分位分隔符。 */
  thousands?: boolean
  /** 数值前缀货币符号。 */
  currency?: '' | '¥' | '$'
  /** 日期显示格式。 @default 'YYYY-MM-DD' */
  dateFormat?: 'YYYY-MM-DD' | 'YYYY/MM/DD' | 'YYYY年MM月DD日'
  /** 命中后应用的条件样式规则列表。 */
  rules?: ColumnRule[]
}

/** 查询条件栏中的单个搜索控件配置。 */
export interface SearchSpec {
  /** 对应的真实字段名。 */
  field: string
  /** 自定义标签文案。 */
  label?: string
  /** 控件类型；auto 由后端按字段特征自动推断。 */
  component?: 'auto' | 'input' | 'select' | 'range' | 'dateRange'
  /** 查询比较方式。 */
  operator?: 'eq' | 'contains' | 'between' | null
  /** 输入占位提示。 */
  placeholder?: string
  /** 控件宽度（px）。 */
  width?: number | null
}

/** 过滤条件（用于固定过滤与搜索栏运行时条件）。 */
export interface FilterSpec {
  /** 过滤字段名。 */
  field: string
  /** 比较运算符。 */
  op: FilterOp
  /** 过滤比较值。 */
  value: ScalarValue
}

/** 排序规则。 */
export interface SortSpec {
  /** 排序字段名（报表模式可为分组字段或指标 label）。 */
  field: string
  /** 排序方向。 */
  direction: 'asc' | 'desc'
}

/** 查询页主题与表格外观配置。 */
export interface StyleSpec {
  /** 局部视觉主题。 */
  theme: 'business-blue' | 'light' | 'dark'
  /** 是否显示斑马纹。 */
  striped?: boolean
  /** 是否显示单元格边框。 */
  bordered?: boolean
  /** 是否吸顶固定表头。 */
  sticky?: boolean
  /** 自定义表头背景色（#RRGGBB）。 */
  headerColor?: string | null
  /** 行高密度预设。 @default 'normal' */
  density?: 'compact' | 'normal' | 'loose'
  /** 自定义行高（px），优先级高于 density。 */
  rowHeight?: number | null
  /** 查询条件栏每行排列控件数量。 */
  perRow: number
}

/** 分页配置。 */
export interface PaginationSpec {
  /** 每页展示条数。 */
  pageSize: number
}

/** 统计报表聚合指标定义。 */
export interface MetricSpec {
  /** 聚合方式。 */
  op: 'count' | 'sum' | 'avg' | 'min' | 'max' | 'distinct'
  /** 统计目标字段；count 时可为空。 */
  field?: string | null
  /** 指标显示名称（同时作为报表排序与表格表头标识）。 */
  label: string
  /** 指标数值保留的小数位数。 */
  decimals: number
}

/** 统计报表视图配置。 */
export interface ReportSpec {
  /** 分组维度字段列表；为空数组表示全表汇总。 */
  groupBy: string[]
  /** 聚合指标列表。 */
  metrics: MetricSpec[]
  /** 图表类型。 */
  chart: 'bar' | 'line' | 'none'
  /** 图表展示指标在 metrics 中的下标（从 0 开始）。 */
  chartIndex: number
  /** 默认排序字段（分组字段或指标 label）。 */
  orderBy?: string | null
  /** 排序方向。 */
  direction: 'asc' | 'desc'
  /** 日期维度分组聚合粒度。 */
  period: 'day' | 'month' | 'year'
}

/** 查询页完整声明式规范。 */
export interface PageSpec {
  /** 报表配置；为空或 null 时渲染明细查询视图。 */
  report?: ReportSpec | null
  /** 页面标题。 */
  title: string
  /** 绑定的工作表名称。 */
  sheet: string
  /** 明细表列配置。 */
  columns: ColumnSpec[]
  /** 查询条件栏配置。 */
  searchFields: SearchSpec[]
  /** 固定过滤条件，先于搜索栏条件生效。 */
  filters: FilterSpec[]
  /** 默认排序规则。 */
  sort: SortSpec[]
  /** 分页配置。 */
  pagination: PaginationSpec
  /** 主题与表格外观配置。 */
  style: StyleSpec
}

/** `POST /api/plan` 规划请求体。 */
export interface PlanRequest {
  /** 当前选中的智能体 ID。 */
  agentId: string
  /** 当前工作表名称。 */
  sheet: string
  /** 当前工作表字段元数据。 */
  fields: FieldMeta[]
  /** 当前生效的页面规范。 */
  current: PageSpec
  /** 用户输入的自然语言指令。 */
  question: string
}

/** `POST /api/plan` 规划响应体。 */
export interface PlanResponse {
  /** 规划成功时返回的新页面规范。 */
  spec?: PageSpec
  /** 规划成功时的操作说明文案。 */
  message?: string
  /** 指令不明确或校验未通过时的澄清提示。 */
  clarify?: string
}

/** 报表模式下的全表汇总结果与图表预览数据。 */
export interface ReportSummary {
  /** 全表维度下各指标的汇总值，下标与 `report.metrics` 对应。 */
  totals: Array<number | null>
  /** 参与本次统计的过滤后原始明细行数。 */
  count: number
  /** 排序后截取的前 12 组数据，供柱状图/折线图渲染。 */
  preview: Array<Array<ScalarValue | null>>
}

/** 左侧对话区域中的单条消息记录。 */
export interface ChatMessage {
  /** 会话内自增唯一 ID。 */
  id: number
  /** 消息角色：assistant / user / error / loading。 */
  role: 'assistant' | 'user' | 'error' | 'loading'
  /** 消息文本内容。 */
  content: string
}
