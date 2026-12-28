/**
 * 低代码看板编辑器（P-06）共享类型与组件库元数据定义。
 */
import type { components } from '@/api/schema'
import type { Accent, ChartVariant, WidgetType } from '@/protocol'

type Schemas = components['schemas']

/** 后端返回的草稿完整详情结构。 */
export type DraftDetail = Schemas['DraftDetail']

/** `LowCodeEditor` 公开组件属性契约。 */
export interface LowCodeEditorProps {
  panel?: 'palette' | 'catalog' | null
  toolHost?: HTMLElement | null
  railOpen?: boolean
  renderKey?: number
  /** 看板编号。 */
  boardId: string
  /** 当前看板绑定的来源编号。 */
  sourceId: string
  /** 当前草稿完整数据（含 `analysis` / `page` / `interaction` / `explanations` / `blockers` / `revision`）。 */
  draft: DraftDetail
  /** 最近一次读取草稿得到的 `ETag` 修订号，用于所有写操作的 `If-Match`。 */
  etag: string
}

/** 草稿更新（保存草稿 / 生成计划 / 换绑）后向宿主组件派发的同步载荷。 */
export interface DraftUpdatedPayload {
  /** 最新草稿修订号。 */
  revision: number
  /** 最新 `ETag` 字符串（带双引号）。 */
  etag: string
  /** 可选最新草稿快照。 */
  draft?: DraftDetail
}

/** 左侧组件库条目定义。 */
export interface WidgetLibraryItem {
  /** 协议组件类型（11 种之一）。 */
  type: WidgetType
  /** 展示名称。 */
  label: string
  /** 简短用途说明。 */
  description: string
  /** 所属分组。 */
  group: 'display' | 'data' | 'filter'
  /** 插入时的默认栅格宽度（3–12）。 */
  defaultSpan: number
  /** 若为图表组件，指定默认形态。 */
  chartVariant?: ChartVariant
}

/** 全部 11 种协议组件库清单（操作按钮仅含刷新/下一页，不含保存）。 */
export const WIDGET_LIBRARY: readonly WidgetLibraryItem[] = [
  {
    type: 'heading',
    label: '标题',
    description: '分区主标题，可关联口径说明',
    group: 'display',
    defaultSpan: 12,
  },
  {
    type: 'text',
    label: '说明文字',
    description: '纯文本分析注释或口径提示',
    group: 'display',
    defaultSpan: 12,
  },
  {
    type: 'action',
    label: '操作按钮',
    description: '支持刷新数据或跳转下一页',
    group: 'display',
    defaultSpan: 3,
  },
  {
    type: 'kpi',
    label: '指标卡',
    description: '展示总计行的单个数值指标',
    group: 'data',
    defaultSpan: 4,
  },
  {
    type: 'chart',
    label: '统计图表',
    description: '支持柱状、横条与折线图及点击联动',
    group: 'data',
    defaultSpan: 8,
    chartVariant: 'column',
  },
  {
    type: 'donut',
    label: '环形图',
    description: '展示分类占比分布及点击联动',
    group: 'data',
    defaultSpan: 4,
  },
  {
    type: 'table',
    label: '数据表格',
    description: '展示汇总表或明细表并支持行内下钻',
    group: 'data',
    defaultSpan: 12,
  },
  {
    type: 'filter_bar',
    label: '组合筛选栏',
    description: '集中放置多个筛选与重置按钮',
    group: 'filter',
    defaultSpan: 12,
  },
  {
    type: 'select_filter',
    label: '下拉筛选',
    description: '绑定成员变量的单/多选下拉框',
    group: 'filter',
    defaultSpan: 4,
  },
  {
    type: 'segment_filter',
    label: '分段筛选',
    description: '绑定成员变量的分段切换按钮',
    group: 'filter',
    defaultSpan: 4,
  },
  {
    type: 'search_box',
    label: '检索框',
    description: '绑定检索变量的关键词输入框',
    group: 'filter',
    defaultSpan: 4,
  },
]

/** 组件拖拽传递的自定义 MIME 类型。 */
export const DRAG_WIDGET_MIME = 'application/x-tao-widget'
/** 画布组件排序传递的自定义 MIME 类型。 */
export const DRAG_REORDER_MIME = 'application/x-tao-reorder'

/** 四色交响强调色槽位元数据（实际色值全部取自 `tokens.css` 变量）。 */
export const ACCENT_SLOTS: ReadonlyArray<{ value: Accent; label: string; cssVar: string }> = [
  { value: 'c1', label: '主色 c1', cssVar: 'var(--c1)' },
  { value: 'c2', label: '辅色 c2', cssVar: 'var(--c2)' },
  { value: 'c3', label: '青色 c3', cssVar: 'var(--c3)' },
  { value: 'c4', label: '琥珀 c4', cssVar: 'var(--c4)' },
]

/** 409 `STATE_CONFLICT` 多路径选择弹窗中的候选路径项。 */
export interface PathCandidateOption {
  /** 涉及的字段编号。 */
  field: string
  /** 可读路径标签。 */
  label: string
  /** 关系编号链路。 */
  relation_ids: string[]
}

/** 412 修订号冲突信息，用于提示用户重新加载而不悄悄覆盖。 */
export interface RevisionConflictInfo {
  /** 服务端提示说明。 */
  detail: string
  /** 最新修订号（若服务端返回）。 */
  latestRevision: number | null
  /** 最新修改者（`agent` / `user` 或未知）。 */
  updatedBy: string | null
}

/** 校验列表中的单条定位问题（合并前端实时校验与服务端 `draft/validate` 结果）。 */
export interface EditorIssueItem {
  /** 来源：前端实时校验或服务端复验。 */
  source: 'local' | 'server'
  /** 规则代码。 */
  rule: string
  /** 中文错误说明。 */
  message: string
  /** 所属文档。 */
  document: 'analysis' | 'page' | 'interaction'
  /** 点分字段路径。 */
  path: string | null
  /** 关联页签编号。 */
  pageId?: string | null
  /** 关联组件编号。 */
  widgetId?: string | null
  /** 关联变量编号。 */
  variableId?: string | null
  /** 关联规则编号。 */
  ruleId?: string | null
  /** 是否草稿允许保留、仅在正式保存时阻断。 */
  draftOk?: boolean
}
