/**
 * 12 类平权组件注册表：供渲染器、属性面板、组件库与 AI 协议生成共用。
 * 所有注册组件均遵循 12 列自由栅格（`span` 取值 `3 ~ 12`）。
 */
import type { ComponentGroupKey, ControlledAction, DashboardNode, DashboardNodeType } from './types'

/** 单个组件注册表条目元数据。 */
export interface ComponentRegistryItem {
  type: DashboardNodeType
  label: string
  group: ComponentGroupKey
  groupLabel: string
  /** `@lucide/vue` 图标名称标识。 */
  icon: string
  defaultSpan: number
  minSpan: number
  maxSpan: number
  requiresDataset: boolean
  supportedActions: ControlledAction[]
  description: string
}

/** 筛选类组件类型集合（可用于跨节点联动引用校验）。 */
export const FILTER_NODE_TYPES: ReadonlySet<DashboardNodeType> = new Set([
  'filter-bar',
  'select-filter',
  'search-input',
  'segment-filter',
])

/** 数据与图表类组件类型集合。 */
export const DATA_NODE_TYPES: ReadonlySet<DashboardNodeType> = new Set([
  'metric-card',
  'line-chart',
  'bar-chart',
  'pie-chart',
  'data-table',
])

/** 12 类平权组件完整注册表（与后端 `COMPONENT_REGISTRY` 一一对应）。 */
export const COMPONENT_REGISTRY: readonly ComponentRegistryItem[] = [
  {
    type: 'heading',
    label: '标题',
    group: 'basic',
    groupLabel: '基础展示组件',
    icon: 'Heading',
    defaultSpan: 12,
    minSpan: 3,
    maxSpan: 12,
    requiresDataset: false,
    supportedActions: [],
    description: '支持 H1 主标题、H2 分区标题、副标题与对齐切换',
  },
  {
    type: 'text',
    label: '文本说明',
    group: 'basic',
    groupLabel: '基础展示组件',
    icon: 'Type',
    defaultSpan: 6,
    minSpan: 3,
    maxSpan: 12,
    requiresDataset: false,
    supportedActions: [],
    description: '展示指标口径、业务说明或数据来源备注',
  },
  {
    type: 'action-button',
    label: '操作按钮',
    group: 'basic',
    groupLabel: '基础展示组件',
    icon: 'MousePointerClick',
    defaultSpan: 3,
    minSpan: 3,
    maxSpan: 12,
    requiresDataset: false,
    supportedActions: ['query', 'reset', 'switchPage'],
    description: '执行受控动作：触发查询、重置筛选或切换看板页签',
  },
  {
    type: 'filter-bar',
    label: '组合筛选栏',
    group: 'filter',
    groupLabel: '输入与筛选组件',
    icon: 'ListFilter',
    defaultSpan: 12,
    minSpan: 6,
    maxSpan: 12,
    requiresDataset: true,
    supportedActions: ['query', 'reset'],
    description: '集合多字段下拉、关键词、区间或分段条件，联动全页刷新',
  },
  {
    type: 'select-filter',
    label: '下拉筛选',
    group: 'filter',
    groupLabel: '输入与筛选组件',
    icon: 'Filter',
    defaultSpan: 4,
    minSpan: 3,
    maxSpan: 12,
    requiresDataset: true,
    supportedActions: ['query'],
    description: '单字段下拉精准筛选，可自动读取数据集去重选项',
  },
  {
    type: 'search-input',
    label: '搜索框',
    group: 'filter',
    groupLabel: '输入与筛选组件',
    icon: 'Search',
    defaultSpan: 4,
    minSpan: 3,
    maxSpan: 12,
    requiresDataset: true,
    supportedActions: ['query'],
    description: '单字段模糊或精确关键词检索',
  },
  {
    type: 'segment-filter',
    label: '分段切换',
    group: 'filter',
    groupLabel: '输入与筛选组件',
    icon: 'SlidersHorizontal',
    defaultSpan: 4,
    minSpan: 3,
    maxSpan: 12,
    requiresDataset: true,
    supportedActions: ['query'],
    description: '高频枚举维度的一键分段筛选器',
  },
  {
    type: 'metric-card',
    label: '指标卡',
    group: 'data',
    groupLabel: '数据与图表组件',
    icon: 'Wallet',
    defaultSpan: 4,
    minSpan: 3,
    maxSpan: 12,
    requiresDataset: true,
    supportedActions: [],
    description: '按全部命中明细汇总核心 KPI，翻页不改变统计结果',
  },
  {
    type: 'line-chart',
    label: '折线图',
    group: 'data',
    groupLabel: '数据与图表组件',
    icon: 'ChartLine',
    defaultSpan: 8,
    minSpan: 4,
    maxSpan: 12,
    requiresDataset: true,
    supportedActions: [],
    description: '基于 Apache ECharts 展示时间或序列趋势，默认前 12 组',
  },
  {
    type: 'bar-chart',
    label: '柱状图',
    group: 'data',
    groupLabel: '数据与图表组件',
    icon: 'BarChart3',
    defaultSpan: 6,
    minSpan: 4,
    maxSpan: 12,
    requiresDataset: true,
    supportedActions: [],
    description: '基于 Apache ECharts 展示分组数值对比，默认前 12 组',
  },
  {
    type: 'pie-chart',
    label: '环形占比',
    group: 'data',
    groupLabel: '数据与图表组件',
    icon: 'ChartPie',
    defaultSpan: 4,
    minSpan: 4,
    maxSpan: 12,
    requiresDataset: true,
    supportedActions: [],
    description: '基于 Apache ECharts 展示构成占比，支持环形与实心切换',
  },
  {
    type: 'data-table',
    label: '数据明细表',
    group: 'data',
    groupLabel: '数据与图表组件',
    icon: 'Table2',
    defaultSpan: 12,
    minSpan: 6,
    maxSpan: 12,
    requiresDataset: true,
    supportedActions: [],
    description: '基于 TanStack Table 渲染排序、分页、数值格式化与条件徽章',
  },
] as const

/** 按组件类型快速检索注册表元数据。 */
export const COMPONENT_REGISTRY_MAP: Record<DashboardNodeType, ComponentRegistryItem> =
  Object.fromEntries(COMPONENT_REGISTRY.map((item) => [item.type, item])) as Record<
    DashboardNodeType,
    ComponentRegistryItem
  >

/** 快捷列宽比例预设（12 列自由栅格：`1/4`、`1/3`、`1/2`、`2/3`、`整行`）。 */
export const SPAN_PRESETS = [
  { label: '1/4', span: 3 },
  { label: '1/3', span: 4 },
  { label: '1/2', span: 6 },
  { label: '2/3', span: 8 },
  { label: '整行', span: 12 },
] as const

/** 判断字符串是否为已注册的合法组件类型。 */
export function isRegisteredNodeType(value: unknown): value is DashboardNodeType {
  return typeof value === 'string' && value in COMPONENT_REGISTRY_MAP
}

/**
 * 为指定组件类型创建合法的默认节点实例（供组件库拖入与新建页初始化使用）。
 * @param type 已注册的 12 类组件类型之一。
 * @param id 看板内唯一节点标识。
 * @param defaults 可选的默认绑定字段（维度字段与数值字段）。
 */
export function createDefaultNode(
  type: DashboardNodeType,
  id: string,
  defaults?: { dimensionField?: string; numericField?: string; allFields?: string[] },
): DashboardNode {
  const dim = defaults?.dimensionField || '地区'
  const num = defaults?.numericField || '金额'
  const cols = defaults?.allFields?.length ? defaults.allFields.slice(0, 6) : [dim, num]
  const meta = COMPONENT_REGISTRY_MAP[type]

  switch (type) {
    case 'heading':
      return {
        id,
        type: 'heading',
        title: '看板标题',
        span: meta.defaultSpan,
        props: {
          level: 'h1',
          text: '经营分析看板',
          subtitle: '实时数据查询与多维趋势洞察',
          align: 'left',
        },
      }
    case 'text':
      return {
        id,
        type: 'text',
        title: '口径说明',
        span: meta.defaultSpan,
        props: {
          content: '指标卡与图表按全部命中明细统计，明细表翻页不改变汇总口径。',
          tone: 'muted',
        },
      }
    case 'action-button':
      return {
        id,
        type: 'action-button',
        title: '快捷操作',
        span: meta.defaultSpan,
        props: {
          label: '重置筛选',
          variant: 'outline',
          action: 'reset',
        },
      }
    case 'filter-bar':
      return {
        id,
        type: 'filter-bar',
        title: '组合筛选栏',
        span: meta.defaultSpan,
        props: {
          items: [
            {
              id: `${id}-f1`,
              field: dim,
              label: dim,
              control: 'select',
              placeholder: '全部',
            },
          ],
          showQueryButton: true,
          showResetButton: true,
          queryLabel: '查询',
          resetLabel: '重置',
        },
      }
    case 'select-filter':
      return {
        id,
        type: 'select-filter',
        title: `${dim}筛选`,
        span: meta.defaultSpan,
        props: {
          field: dim,
          label: dim,
          placeholder: '全部',
          clearable: true,
        },
      }
    case 'search-input':
      return {
        id,
        type: 'search-input',
        title: `${dim}搜索`,
        span: meta.defaultSpan,
        props: {
          field: dim,
          label: dim,
          placeholder: `搜索${dim}`,
          operator: 'contains',
        },
      }
    case 'segment-filter':
      return {
        id,
        type: 'segment-filter',
        title: `${dim}分段`,
        span: meta.defaultSpan,
        props: {
          field: dim,
          label: dim,
          includeAll: true,
          allLabel: '全部',
        },
      }
    case 'metric-card':
      return {
        id,
        type: 'metric-card',
        title: `${num}合计`,
        span: meta.defaultSpan,
        props: {
          op: 'sum',
          field: num,
          label: `${num}合计`,
          decimals: 2,
        },
      }
    case 'line-chart':
      return {
        id,
        type: 'line-chart',
        title: `${dim}趋势`,
        span: meta.defaultSpan,
        props: {
          dimension: dim,
          metric: { op: 'sum', field: num, label: `${num}合计`, decimals: 2 },
          sortDirection: 'asc',
          limit: 12,
          smooth: true,
          area: true,
        },
      }
    case 'bar-chart':
      return {
        id,
        type: 'bar-chart',
        title: `${dim}对比`,
        span: meta.defaultSpan,
        props: {
          dimension: dim,
          metric: { op: 'sum', field: num, label: `${num}合计`, decimals: 2 },
          sortDirection: 'desc',
          limit: 12,
          horizontal: false,
        },
      }
    case 'pie-chart':
      return {
        id,
        type: 'pie-chart',
        title: `${dim}占比`,
        span: meta.defaultSpan,
        props: {
          dimension: dim,
          metric: { op: 'sum', field: num, label: `${num}合计`, decimals: 2 },
          donut: true,
          limit: 8,
        },
      }
    case 'data-table':
      return {
        id,
        type: 'data-table',
        title: '数据明细',
        span: meta.defaultSpan,
        props: {
          columns: cols.map((field) => ({ field, label: field, align: 'left' })),
          pageSize: 20,
          striped: false,
          bordered: false,
        },
      }
  }
}
