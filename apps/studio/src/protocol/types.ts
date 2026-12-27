/**
 * 三类查询与页面协议定义的 TypeScript 类型与常量。
 *
 * 与后端导出的 `src/contract/{analysis,page,interaction}.schema.json` 一一对应，
 * 供前端编辑器、渲染器与校验器共享，不包含任何可执行内容。
 */

/** 当前支持的分析定义协议版本。 */
export const ANALYSIS_SCHEMA = 'tao.analysis/1.0' as const
/** 当前支持的页面定义协议版本。 */
export const PAGE_SCHEMA = 'tao.page/1.0' as const
/** 当前支持的交互定义协议版本。 */
export const INTERACTION_SCHEMA = 'tao.interaction/1.0' as const
/** 当前前端认识的组件版本号。 */
export const WIDGET_VERSION = 1 as const

/** 三类定义合计数 UTF-8 字节上限（1 MiB）。 */
export const DEFINITIONS_MAX_BYTES = 1024 * 1024
/** 单个看板最多允许的查询计划数量。 */
export const DEFINITIONS_MAX_PLANS = 50
/** 所有页面和下钻面板合计最多允许的组件数量。 */
export const DEFINITIONS_MAX_WIDGETS = 200

/** 三类定义文档类别。 */
export type DocumentKind = 'analysis' | 'page' | 'interaction'

// ---------------------------------------------------------------- 分析定义（tao.analysis）

/** 时间周期单位。 */
export type TimeUnit = 'day' | 'week' | 'month' | 'quarter' | 'year'

/** 口径汇总方式。`ratio` 会先分别汇总分子与分母再相除。 */
export type Aggregate = 'sum' | 'count_distinct' | 'avg' | 'min' | 'max' | 'ratio'

/** 过滤条件比较运算符。 */
export type CompareOp =
  | 'eq'
  | 'ne'
  | 'in'
  | 'not_in'
  | 'gt'
  | 'ge'
  | 'lt'
  | 'le'
  | 'between'
  | 'is_null'
  | 'not_null'

/** 公式运算符。比较运算只能作为 `if` 的第一个参数。 */
export type FormulaOp =
  | 'add'
  | 'sub'
  | 'mul'
  | 'div'
  | 'coalesce'
  | 'if'
  | 'eq'
  | 'ne'
  | 'gt'
  | 'ge'
  | 'lt'
  | 'le'

/** 过滤条件支持的标量取值。 */
export type Scalar = string | number | boolean

/** 对外输出字段的数据类型。 */
export type OutputType =
  | 'text'
  | 'integer'
  | 'decimal'
  | 'date'
  | 'datetime'
  | 'period'
  | 'boolean'

/** 公式里的一项输入引用。 */
export interface InputTerm {
  /** 口径输入编号（`in_*`）。 */
  input: string
}

/** 公式里的十进制常数（字符串表示，避免浮点误差）。 */
export interface ConstTerm {
  /** 普通十进制数字字符串，如 `"0"` 或 `"-10.5"`。 */
  const: string
}

/** 公式里的一次运算。 */
export interface OpTerm {
  /** 运算符。 */
  op: FormulaOp
  /** 运算参数列表（2～8 项）。 */
  args: Term[]
}

/** 口径每行值公式的节点。 */
export type Term = InputTerm | ConstTerm | OpTerm

/** 口径公式用到的一项数据。 */
export interface CaliberInput {
  /** 输入编号（`in_*`）。 */
  id: string
  /** 业务含义说明。 */
  meaning: string
  /** 没有关联记录时采用的十进制默认值，缺省为 `null`。 */
  when_missing?: string | null
}

/** 口径必须满足的业务条件。 */
export interface CaliberCondition {
  /** 条件编号（`cn_*`）。 */
  id: string
  /** 业务说法描述。 */
  meaning: string
}

/** 服务端写入的口径确认信息。 */
export interface CaliberConfirmed {
  /** 确认记录编号（`cc_*`）。 */
  confirmation_id: string
  /** 对应的追问编号列表（`cl_*`）。 */
  clarification_ids?: string[]
  /** 确认时各项计算依据的指纹映射。 */
  basis: Record<string, string>
}

/** 一条与具体来源无关的业务口径。 */
export interface Caliber {
  /** 口径编号（`cb_*`）。 */
  id: string
  /** 业务术语说法。 */
  term: string
  /** 口径文字说明。 */
  statement: string
  /** 每行代表的业务对象说明。 */
  row?: string | null
  /** 参与公式的输入清单。 */
  inputs: CaliberInput[]
  /** 每行值的计算公式。 */
  value: Term
  /** 各行汇总方式。 */
  aggregate: Aggregate
  /** 口径要求必须满足的条件列表。 */
  conditions?: CaliberCondition[]
  /** 归期时间说明。 */
  period_by?: string | null
  /** 确认状态与指纹，未确认时为 `null` 或省略。 */
  confirmed?: CaliberConfirmed | null
}

/** 输入直接取自基表或多对一关联表的某一列。 */
export interface FieldBinding {
  /** 取值位置：`base` 或某个 `lk_*` 关联。 */
  at: string
  /** 字段编号（`fd_*`）。 */
  field: string
  /** 空单元格替换值，须经用户确认后写入。 */
  empty_as?: string | null
}

/** 输入取自一对多预汇总的结果。 */
export interface MeasureBinding {
  /** 预汇总指标编号（`ms_*`）。 */
  ref: string
}

/** 每一行记 1，常用于比值口径的分母（如订单数）。 */
export interface RowBinding {
  /** 固定为 1。 */
  each_row: 1
}

/** 计划中口径输入的绑定方式。 */
export type CaliberInputBinding = FieldBinding | MeasureBinding | RowBinding

/** 口径各项在当前来源计划里的具体对应关系。 */
export interface PlanCaliber {
  /** 引用的口径编号（`cb_*`）。 */
  caliber_id: string
  /** 每行值在计划内的别名（`rw_*`）。 */
  as: string
  /** 输入编号到字段、预汇总或每行记 1 的映射。 */
  inputs: Record<string, CaliberInputBinding>
  /** 条件编号到固定过滤编号（`ft_*`）的映射。 */
  conditions?: Record<string, string>
  /** 归期对应的时间范围过滤编号（`ft_*`）。 */
  period?: string | null
}

/** 计划绑定的来源与结构版本。 */
export interface PlanSource {
  /** 来源编号（`src_*`）。 */
  source_id: string
  /** 结构版本编号（`st_*`）。 */
  structure_id: string
}

/** 计划基表与粒度。 */
export interface PlanBase {
  /** 基表编号（`tb_*`）。 */
  table: string
  /** 已确认的业务标识字段列表（`fd_*`）。 */
  grain: string[]
}

/** 沿多对一关系读取的关联表。 */
export interface Lookup {
  /** 关联节点编号（`lk_*`）。 */
  id: string
  /** 目标表编号（`tb_*`）。 */
  table: string
  /** 从多侧走向一侧的关系编号路径（`rl_*`）。 */
  path: string[]
}

/** 预汇总前的固定过滤条件。 */
export interface RollupFilter {
  /** 过滤字段编号（`fd_*`）。 */
  field: string
  /** 比较运算符。 */
  op: CompareOp
  /** 固定取值，`is_null` / `not_null` 时省略或为 `null`。 */
  value?: Scalar | Scalar[] | null
}

/** 预汇总的一个聚合值。 */
export interface Measure {
  /** 预汇总指标编号（`ms_*`）。 */
  id: string
  /** 汇总方式。 */
  agg: 'sum' | 'count_rows' | 'min' | 'max'
  /** 汇总字段，`count_rows` 时省略或为 `null`。 */
  field?: string | null
}

/** 先按基表粒度汇总再连接的一对多表，防止行数放大。 */
export interface Rollup {
  /** 预汇总节点编号（`ru_*`）。 */
  id: string
  /** 来源明细表编号（`tb_*`）。 */
  table: string
  /** 从多侧走向基表的关系编号路径（`rl_*`）。 */
  path: string[]
  /** 预汇总前的固定过滤条件。 */
  filters?: RollupFilter[]
  /** 汇总产出的指标列表。 */
  measures: Measure[]
}

/** 检索框的目标列。 */
export interface SearchTarget {
  /** 取值位置：`base` 或 `lk_*`。 */
  at: string
  /** 字段编号（`fd_*`）。 */
  field: string
}

/** 对某一列的过滤条件，固定值 `value` 与页面参数 `param` 互斥。 */
export interface FieldFilter {
  /** 过滤节点编号（`ft_*`）。 */
  id: string
  /** 取值位置：`base` 或 `lk_*`。 */
  at: string
  /** 字段编号（`fd_*`）。 */
  field: string
  /** 比较或时间范围运算符。 */
  op: CompareOp | 'in_window'
  /** 固定过滤值。 */
  value?: Scalar | Scalar[] | null
  /** 页面参数编号（`pa_*`）。 */
  param?: string | null
}

/** 检索框过滤条件。 */
export interface SearchFilter {
  /** 过滤节点编号（`ft_*`）。 */
  id: string
  /** 固定为 `search`。 */
  op: 'search'
  /** 对应的检索参数编号（`pa_*`）。 */
  param: string
  /** 参与检索的列清单（1～5 列）。 */
  targets: SearchTarget[]
  /** 匹配方式，缺省为 `exact`。 */
  match?: 'exact' | 'contains'
}

/** 计划里的过滤条件。 */
export type PlanFilter = SearchFilter | FieldFilter

/** 分组维度字段。 */
export interface Dimension {
  /** 维度节点编号（`dm_*`）。 */
  id: string
  /** 取值位置：`base` 或 `lk_*`。 */
  at: string
  /** 字段编号（`fd_*`）。 */
  field: string
  /** 时间归并粒度，非时间归并时省略或为 `null`。 */
  bucket?: TimeUnit | null
}

/** 引用口径的聚合指标。 */
export interface CaliberMetric {
  /** 指标节点编号（`mt_*`）。 */
  id: string
  /** 口径编号（`cb_*`）。 */
  caliber_id: string
}

/** 数行数的聚合指标。 */
export interface CountMetric {
  /** 指标节点编号（`mt_*`）。 */
  id: string
  /** 固定为 `count_rows`。 */
  agg: 'count_rows'
}

/** 聚合计划里的指标。 */
export type PlanMetric = CaliberMetric | CountMetric

/** 明细计划里直接取自某列的输出列。 */
export interface FieldColumn {
  /** 明细列编号（`co_*`）。 */
  id: string
  /** 取值位置：`base` 或 `lk_*`。 */
  at: string
  /** 字段编号（`fd_*`）。 */
  field: string
}

/** 明细计划里取自预汇总或口径每行值的列。 */
export interface RefColumn {
  /** 明细列编号（`co_*`）。 */
  id: string
  /** 引用的 `ms_*` 或 `rw_*` 编号。 */
  ref: string
}

/** 明细计划的列定义。 */
export type PlanColumn = FieldColumn | RefColumn

/** 相对时间范围，`offset` 为最后一个周期，`length` 向前数含本身。 */
export interface RelativeWindow {
  /** 时间单位。 */
  unit: TimeUnit
  /** 相对当前周期的偏移量（-1200～1200）。 */
  offset: number
  /** 跨越周期个数（1～1200）。 */
  length: number
}

/** 固定时间范围，`at` 为最后一个周期。 */
export interface AbsoluteWindow {
  /** 时间单位。 */
  unit: TimeUnit
  /** 周期写法，如 `2026`、`2026-Q4`、`2026-10`、`2026-W43`、`2026-10-05`。 */
  at: string
  /** 跨越周期个数，缺省为 1。 */
  length?: number
}

/** 时间参数取值。 */
export type TimeWindow = RelativeWindow | AbsoluteWindow

/** 时间参数允许范围。 */
export interface TimeAllow {
  /** 允许选择的时间单位。 */
  units: TimeUnit[]
  /** 最小相对偏移，缺省 -36。 */
  min_offset?: number
  /** 最大相对偏移，缺省 0。 */
  max_offset?: number
  /** 最大周期长度，缺省 12。 */
  max_length?: number
  /** 是否允许固定时间，缺省 `true`。 */
  absolute?: boolean
}

/** 时间参数定义。 */
export interface TimeParam {
  /** 参数编号（`pa_*`）。 */
  id: string
  /** 固定为 `time_window`。 */
  type: 'time_window'
  /** 是否必填，缺省 `true`。 */
  required?: boolean
  /** 默认时间范围。 */
  default?: TimeWindow | null
  /** 允许的时间范围约束。 */
  allow: TimeAllow
}

/** 成员参数允许范围。 */
export interface MemberAllow {
  /** 最多允许选择的成员数，缺省 50。 */
  max_items?: number
}

/** 成员参数定义。 */
export interface MemberParam {
  /** 参数编号（`pa_*`）。 */
  id: string
  /** 固定为 `member`。 */
  type: 'member'
  /** 是否必填，缺省 `false`。 */
  required?: boolean
  /** 默认成员列表。 */
  default?: string[] | null
  /** 成员数量约束。 */
  allow?: MemberAllow
}

/** 检索参数允许范围。 */
export interface SearchAllow {
  /** 检索词最大长度，缺省 50。 */
  max_length?: number
}

/** 检索参数定义。 */
export interface SearchParam {
  /** 参数编号（`pa_*`）。 */
  id: string
  /** 固定为 `search`。 */
  type: 'search'
  /** 是否必填，缺省 `false`。 */
  required?: boolean
  /** 默认检索词。 */
  default?: string | null
  /** 长度约束。 */
  allow?: SearchAllow
}

/** 计划对外暴露的可调参数。 */
export type Param = TimeParam | MemberParam | SearchParam

/** 金额单位配置。 */
export interface Unit {
  /** 三位大写货币代码，如 `CNY`。 */
  code: string
  /** 存储指数，如 `-2` 表示源数据按分存储，缺省 0。 */
  stored_exponent?: number
}

/** 计划对外的结果字段，组件只能绑定这里的编号。 */
export interface Output {
  /** 输出编号（`ou_*`）。 */
  id: string
  /** 来源节点编号（`dm_*`、`mt_*` 或 `co_*`）。 */
  from: string
  /** 字段角色。 */
  role: 'dimension' | 'metric' | 'key'
  /** 数据类型。 */
  type: OutputType
  /** 显示名称。 */
  label: string
  /** 金额单位，仅数值输出可带。 */
  unit?: Unit | null
  /** 显示保留小数位（0～8）。 */
  digits?: number | null
}

/** 结果排序键。 */
export interface SortKey {
  /** 输出编号（`ou_*`）。 */
  by: string
  /** 排序方向。 */
  dir: 'asc' | 'desc'
}

/** 一份查询计划，只访问单个来源。 */
export interface Plan {
  /** 计划编号（`pl_*`）。 */
  id: string
  /** 计划标题。 */
  title: string
  /** 聚合统计或逐行明细。 */
  mode: 'aggregate' | 'detail'
  /** 关联的问题编号列表（`qs_*`）。 */
  question_ids?: string[]
  /** 计划内用到的口径映射。 */
  calibers?: PlanCaliber[]
  /** 绑定的来源与结构版本。 */
  source: PlanSource
  /** 基表与业务粒度。 */
  base: PlanBase
  /** 多对一关联表列表。 */
  lookups?: Lookup[]
  /** 一对多预汇总列表。 */
  rollups?: Rollup[]
  /** 固定与参数化过滤条件。 */
  filters?: PlanFilter[]
  /** 聚合分组字段。 */
  dimensions?: Dimension[]
  /** 聚合指标列表。 */
  metrics?: PlanMetric[]
  /** 明细列列表。 */
  columns?: PlanColumn[]
  /** 页面可调参数列表。 */
  params?: Param[]
  /** 对外结果字段列表。 */
  outputs: Output[]
  /** 是否另算总计行，缺省 `false`。 */
  totals?: boolean
  /** 保证唯一顺序的排序键。 */
  sort?: SortKey[]
  /** 返回行数上限（1～5000）。 */
  limit: number
}

/** 分析定义整体（`tao.analysis/1.0`）。 */
export interface Analysis {
  /** 协议版本标识。 */
  schema: typeof ANALYSIS_SCHEMA
  /** 业务时区，如 `Asia/Shanghai`。 */
  timezone: string
  /** 口径定义列表。 */
  calibers?: Caliber[]
  /** 查询计划列表。 */
  plans?: Plan[]
}

// ---------------------------------------------------------------- 页面定义（tao.page）

/** 约定的主题强调色槽位。 */
export type Accent = 'c1' | 'c2' | 'c3' | 'c4'
/** 指标卡底色风格。 */
export type Tone = 'default' | 'soft'
/** 表格行高密度。 */
export type Density = 'cozy' | 'compact'
/** 图表形态：柱状、横条或折线。 */
export type ChartVariant = 'column' | 'bar' | 'line'
/** 筛选条内的控件类型。 */
export type FilterControlKind = 'select' | 'segment' | 'search' | 'month'
/** 按钮类型。 */
export type ActionKind = 'refresh' | 'next_page'

/** 标题组件属性。 */
export interface HeadingProps {
  /** 标题文案。 */
  text: string
  /** 可选关联的口径编号（`cb_*`），用于在页面展开口径说明。 */
  caliber_id?: string | null
}

/** 说明文字组件属性。 */
export interface TextProps {
  /** 纯文本说明内容。 */
  text: string
}

/** 指标卡组件属性。 */
export interface KpiProps {
  /** 指标卡标题。 */
  title: string
  /** 数值前缀，如 `¥`。 */
  prefix?: string | null
  /** 数值后缀，如 `单`。 */
  suffix?: string | null
  /** 强调色槽位。 */
  accent?: Accent | null
  /** 卡片底色风格。 */
  tone?: Tone | null
}

/** 图表组件属性。 */
export interface ChartProps {
  /** 图表标题。 */
  title: string
  /** 图表形态。 */
  variant: ChartVariant
  /** 强调色槽位。 */
  accent?: Accent | null
  /** 是否显示数值标签。 */
  show_values?: boolean | null
  /** 联动高亮的变量编号（`va_*`）。 */
  highlight_variable_id?: string | null
}

/** 环形图组件属性。 */
export interface DonutProps {
  /** 图表标题。 */
  title: string
  /** 是否显示数值标签。 */
  show_values?: boolean | null
  /** 联动高亮的变量编号（`va_*`）。 */
  highlight_variable_id?: string | null
}

/** 表格组件属性。 */
export interface TableProps {
  /** 表格标题。 */
  title: string
  /** 每页行数（1～200）。 */
  page_size?: number | null
  /** 行高密度。 */
  density?: Density | null
  /** 金额列是否加粗。 */
  amount_bold?: boolean | null
  /** 行内操作按钮文案，有值时才渲染按钮。 */
  row_action_label?: string | null
  /** 联动高亮的变量编号（`va_*`）。 */
  highlight_variable_id?: string | null
}

/** 筛选条中的单个控件。 */
export interface FilterControl {
  /** 控件类型。 */
  kind: FilterControlKind
  /** 绑定的变量编号（`va_*`）。 */
  variable_id: string
}

/** 筛选条组件属性。 */
export interface FilterBarProps {
  /** 可选标题。 */
  title?: string | null
  /** 控件列表（1～8 个）。 */
  controls: FilterControl[]
}

/** 单变量筛选控件属性。 */
export interface VariableProps {
  /** 控件标签。 */
  label?: string | null
  /** 占位提示语。 */
  placeholder?: string | null
  /** 绑定的变量编号（`va_*`）。 */
  variable_id: string
}

/** 按钮组件属性。 */
export interface ActionProps {
  /** 按钮文案。 */
  label: string
  /** 按钮类型，缺省为 `refresh`。 */
  kind?: ActionKind
}

/** 指标卡数据绑定（绑定总计行）。 */
export interface KpiBinding {
  /** 计划编号（`pl_*`）。 */
  plan_id: string
  /** 固定为 `total`。 */
  rows: 'total'
  /** 绑定的数值输出编号（`ou_*`）。 */
  value: string
}

/** 图表数据绑定（1 个分类 + 1～4 个数值）。 */
export interface ChartBinding {
  /** 计划编号（`pl_*`）。 */
  plan_id: string
  /** 固定为 `groups`。 */
  rows: 'groups'
  /** 分类维度输出编号（`ou_*`）。 */
  category: string
  /** 数值指标输出编号列表（1～4 项）。 */
  values: string[]
}

/** 环形图数据绑定（1 个分类 + 1 个数值）。 */
export interface DonutBinding {
  /** 计划编号（`pl_*`）。 */
  plan_id: string
  /** 固定为 `groups`。 */
  rows: 'groups'
  /** 分类维度输出编号（`ou_*`）。 */
  category: string
  /** 数值指标输出编号列表（恰 1 项）。 */
  values: string[]
}

/** 表格数据绑定。 */
export interface TableBinding {
  /** 计划编号（`pl_*`）。 */
  plan_id: string
  /** 固定为 `groups`。 */
  rows: 'groups'
  /** 作为列的输出编号列表。 */
  columns: string[]
}

/** 数据组件绑定联合类型。 */
export type WidgetBinding = KpiBinding | ChartBinding | DonutBinding | TableBinding

/** 所有组件共有的基础字段。 */
interface WidgetBase {
  /** 组件编号（`wg_*`）。 */
  id: string
  /** 组件版本号，当前固定为 1。 */
  v?: typeof WIDGET_VERSION
  /** 12 列网格跨度（3～12）。 */
  span: number
}

/** 标题组件。 */
export interface HeadingWidget extends WidgetBase {
  type: 'heading'
  props: HeadingProps
}

/** 文字组件。 */
export interface TextWidget extends WidgetBase {
  type: 'text'
  props: TextProps
}

/** 指标卡组件。 */
export interface KpiWidget extends WidgetBase {
  type: 'kpi'
  props: KpiProps
  /** 数据绑定，为空表示草稿中尚未选数。 */
  binding?: KpiBinding | null
}

/** 图表组件。 */
export interface ChartWidget extends WidgetBase {
  type: 'chart'
  props: ChartProps
  /** 数据绑定，为空表示草稿中尚未选数。 */
  binding?: ChartBinding | null
}

/** 环形图组件。 */
export interface DonutWidget extends WidgetBase {
  type: 'donut'
  props: DonutProps
  /** 数据绑定，为空表示草稿中尚未选数。 */
  binding?: DonutBinding | null
}

/** 表格组件。 */
export interface TableWidget extends WidgetBase {
  type: 'table'
  props: TableProps
  /** 数据绑定，为空表示草稿中尚未选数。 */
  binding?: TableBinding | null
}

/** 筛选条组件。 */
export interface FilterBarWidget extends WidgetBase {
  type: 'filter_bar'
  props: FilterBarProps
}

/** 下拉筛选组件。 */
export interface SelectFilterWidget extends WidgetBase {
  type: 'select_filter'
  props: VariableProps
}

/** 分段筛选组件。 */
export interface SegmentFilterWidget extends WidgetBase {
  type: 'segment_filter'
  props: VariableProps
}

/** 检索框组件。 */
export interface SearchBoxWidget extends WidgetBase {
  type: 'search_box'
  props: VariableProps
}

/** 按钮组件。 */
export interface ActionWidget extends WidgetBase {
  type: 'action'
  props: ActionProps
}

/** 协议支持的 11 种页面组件。 */
export type Widget =
  | HeadingWidget
  | TextWidget
  | KpiWidget
  | ChartWidget
  | DonutWidget
  | TableWidget
  | FilterBarWidget
  | SelectFilterWidget
  | SegmentFilterWidget
  | SearchBoxWidget
  | ActionWidget

/** 11 种组件类型名称。 */
export type WidgetType = Widget['type']

/** 一个页签定义。 */
export interface PageDef {
  /** 页签编号（`pg_*`）。 */
  id: string
  /** 页签标题。 */
  title: string
  /** 页签内的组件列表。 */
  widgets?: Widget[]
}

/** 下钻时打开的侧边面板定义。 */
export interface PanelDef {
  /** 面板编号（`pn_*`）。 */
  id: string
  /** 面板标题。 */
  title: string
  /** 面板内的组件列表。 */
  widgets?: Widget[]
}

/** 页面定义整体（`tao.page/1.0`）。 */
export interface PageDoc {
  /** 协议版本标识。 */
  schema: typeof PAGE_SCHEMA
  /** 页签列表。 */
  pages?: PageDef[]
  /** 下钻面板列表。 */
  panels?: PanelDef[]
}

// ---------------------------------------------------------------- 交互定义（tao.interaction）

/** 全看板变量作用域。 */
export interface BoardScope {
  kind: 'board'
}

/** 单页签变量作用域。 */
export interface PageScope {
  kind: 'page'
  /** 所属页签编号（`pg_*`）。 */
  page_id: string
}

/** 变量作用域。 */
export type Scope = BoardScope | PageScope

/** 变量控制的单个组件参数目标。 */
export interface Target {
  /** 组件编号（`wg_*`）。 */
  widget_id: string
  /** 参数编号（`pa_*`）。 */
  param_id: string
}

/** 成员变量候选值来源。 */
export interface MembersFrom {
  /** 计划编号（`pl_*`）。 */
  plan_id: string
  /** 成员参数编号（`pa_*`）。 */
  param_id: string
}

/** 变量公共字段。 */
interface VariableBase {
  /** 变量编号（`va_*`）。 */
  id: string
  /** 变量显示名称。 */
  label: string
  /** 作用域。 */
  scope: Scope
  /** 受此变量控制的组件与参数清单。 */
  targets?: Target[]
}

/** 成员变量。 */
export interface MemberVariable extends VariableBase {
  type: 'member'
  /** 默认选中成员列表。 */
  default?: string[] | null
  /** 候选值来源。 */
  members_from: MembersFrom
}

/** 检索变量。 */
export interface SearchVariable extends VariableBase {
  type: 'search'
  /** 默认检索词。 */
  default?: string | null
}

/** 时间变量。 */
export interface TimeVariable extends VariableBase {
  type: 'time_window'
  /** 默认时间范围。 */
  default?: TimeWindow | null
}

/** 页面筛选变量。 */
export type Variable = MemberVariable | SearchVariable | TimeVariable

/** 变量类型名称。 */
export type VariableType = Variable['type']

/** 交互触发事件名称。 */
export type TriggerEvent = 'select' | 'row_action' | 'reset' | 'click'

/** 规则触发器。 */
export interface Trigger {
  /** 触发组件编号（`wg_*`）。 */
  widget_id: string
  /** 事件类型。 */
  event: TriggerEvent
}

/** 用选中行的输出给变量赋值。 */
export interface SetVariable {
  action: 'set_variable'
  /** 目标变量编号（`va_*`）。 */
  variable_id: string
  /** 取自当前行的输出编号（`ou_*`）。 */
  from_output: string
  /** 为真时再次点击同一项会清空变量，缺省 `false`。 */
  toggle?: boolean
}

/** 将若干变量恢复默认值。 */
export interface ResetVariables {
  action: 'reset_variables'
  /** 待重置的变量编号列表。 */
  variable_ids: string[]
}

/** 下钻打开面板时的参数传递映射，`from_output` 与 `from_param` 二选一。 */
export interface PanelMap {
  /** 面板内目标组件编号（`wg_*`）。 */
  widget_id: string
  /** 目标组件的参数编号（`pa_*`）。 */
  param_id: string
  /** 从当前点击行取值的输出编号（`ou_*`）。 */
  from_output?: string | null
  /** 从触发组件当前参数透传的参数编号（`pa_*`）。 */
  from_param?: string | null
}

/** 关闭下钻面板后的焦点回退目标。 */
export interface PanelBack {
  /** 回到焦点所在的组件编号（`wg_*`）。 */
  focus_widget_id: string
}

/** 打开下钻面板动作。 */
export interface OpenPanel {
  action: 'open_panel'
  /** 目标面板编号（`pn_*`）。 */
  panel_id: string
  /** 面板副标题取自的输出编号（`ou_*`）。 */
  title_output?: string | null
  /** 传给面板内组件的参数映射列表。 */
  map?: PanelMap[]
  /** 关闭面板后的焦点回退配置。 */
  back?: PanelBack | null
}

/** 按当前变量重新取数动作。 */
export interface Refresh {
  action: 'refresh'
}

/** 切换页签动作。 */
export interface GoToPage {
  action: 'go_to_page'
  /** 目标页签编号（`pg_*`）。 */
  page_id: string
}

/** 交互规则动作。 */
export type Action = SetVariable | ResetVariables | OpenPanel | Refresh | GoToPage

/** 一条交互规则。 */
export interface Rule {
  /** 规则编号（`ir_*`）。 */
  id: string
  /** 触发条件。 */
  on: Trigger
  /** 执行动作。 */
  do: Action
}

/** 交互定义整体（`tao.interaction/1.0`）。 */
export interface Interaction {
  /** 协议版本标识。 */
  schema: typeof INTERACTION_SCHEMA
  /** 变量清单。 */
  variables?: Variable[]
  /** 交互规则清单。 */
  rules?: Rule[]
}

// ---------------------------------------------------------------- 校验结果与规则代码

/** 协议前两步（结构与引用）可能产出的全部规则代码，与后端 `tao.definitions` 一致。 */
export type RuleCode =
  | 'SCHEMA_INVALID'
  | 'SCHEMA_UNSUPPORTED'
  | 'LIMIT_EXCEEDED'
  | 'WIDGET_UNKNOWN'
  | 'ID_DUPLICATE'
  | 'OUTPUT_DANGLING'
  | 'REF_DANGLING'
  | 'REF_UNUSED'
  | 'CALIBER_INPUT_MISSING'
  | 'CROSS_SOURCE'
  | 'PARAM_INVALID'
  | 'TYPE_MISMATCH'
  | 'TOTAL_MISSING'
  | 'PARAM_MISSING'
  | 'PARAM_CONFLICT'
  | 'SCOPE_VIOLATION'
  | 'EVENT_UNSUPPORTED'
  | 'EMPTY_PAGE'
  | 'WIDGET_UNBOUND'
  | 'SORT_NOT_UNIQUE'

/** 单条定义校验错误，包含规则代码、精确位置与所属对象编号。 */
export interface DefinitionIssue {
  /** 规则代码，前端按代码判断，不匹配文案。 */
  rule: RuleCode
  /** 用户可读的中文错误说明。 */
  message: string
  /** 所属定义文档。 */
  document: DocumentKind
  /** 点分定位路径，如 `pages.0.widgets.2.binding.value`；整体超限时为 `null`。 */
  path: string | null
  /** 关联的计划编号。 */
  plan_id?: string
  /** 关联的口径编号。 */
  caliber_id?: string
  /** 关联的页签编号。 */
  page_id?: string
  /** 关联的组件编号。 */
  widget_id?: string
  /** 关联的变量编号。 */
  variable_id?: string
  /** 关联的交互规则编号。 */
  rule_id?: string
  /** 为真表示草稿允许保留、保存正式版本时才拒绝（如空白页、未选数据的组件）。 */
  draft_ok?: boolean
}

/** 单文档校验结果。 */
export interface ValidationResult<T> {
  /** 是否没有任何错误（等同于 `canSave`）。 */
  ok: boolean
  /** 能否写入草稿（忽略 `draft_ok` 项）。 */
  canWriteDraft: boolean
  /** 能否通过前两步保存门禁。 */
  canSave: boolean
  /** 结构通过时的强类型结果，否则为 `null`。 */
  value: T | null
  /** 校验发现的全部问题列表。 */
  issues: DefinitionIssue[]
}

/** 三类定义联合校验结果。 */
export interface BundleValidationResult {
  /** 三类定义结构与跨文档引用是否全部通过。 */
  ok: boolean
  /** 能否写入草稿（仅含 `draft_ok` 项时仍为真）。 */
  canWriteDraft: boolean
  /** 前两步是否允许保存正式版本。 */
  canSave: boolean
  /** 结构通过时的分析定义，否则为 `null`。 */
  analysis: Analysis | null
  /** 结构通过时的页面定义，否则为 `null`。 */
  page: PageDoc | null
  /** 结构通过时的交互定义，否则为 `null`。 */
  interaction: Interaction | null
  /** 校验发现的全部问题列表。 */
  issues: DefinitionIssue[]
}
