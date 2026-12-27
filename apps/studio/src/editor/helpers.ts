/**
 * 低代码编辑器纯工具函数：协议合规编号生成、默认组件构造、深拷贝与输出/参数匹配。
 */
import {
  ANALYSIS_SCHEMA,
  INTERACTION_SCHEMA,
  PAGE_SCHEMA,
  WIDGET_VERSION,
  type Analysis,
  type ChartVariant,
  type Interaction,
  type MemberVariable,
  type Output,
  type PageDoc,
  type Param,
  type Plan,
  type SearchVariable,
  type Variable,
  type Widget,
  type WidgetType,
} from '@/protocol'
import { WIDGET_LIBRARY } from './types'

/** 深拷贝可序列化 JSON 对象，隔离编辑器副本与外部 props 引用。 */
export function cloneJson<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

/**
 * 生成严格符合 JSON Schema 正则（`^<prefix>_[A-Za-z0-9_]{1,60}$`）的唯一协议编号。
 * 不使用连字符 `-`，避免触发结构校验错误。
 */
export function createProtocolId(
  prefix: 'pg' | 'pn' | 'wg' | 'va' | 'ir',
  existingIds: ReadonlySet<string>,
  hint = 'item',
): string {
  const safeHint = hint.replace(/[^A-Za-z0-9_]/g, '').slice(0, 16) || 'item'
  for (let i = 1; i <= 9999; i += 1) {
    const candidate = `${prefix}_${safeHint}_${i}`
    if (!existingIds.has(candidate)) return candidate
  }
  const fallback = `${prefix}_${Date.now().toString(36)}_${Math.floor(Math.random() * 10000)}`
  return fallback.slice(0, 62)
}

/** 把任意组件宽度夹紧到协议规定的 `3–12` 整数范围。 */
export function clampSpan(span: number): number {
  if (!Number.isFinite(span)) return 12
  return Math.min(12, Math.max(3, Math.round(span)))
}

/** 确保分析定义结构完整（补齐默认数组）。 */
export function normalizeAnalysis(raw: unknown): Analysis {
  const cloned = cloneJson((raw ?? {}) as Partial<Analysis>)
  return {
    schema: ANALYSIS_SCHEMA,
    timezone: cloned.timezone ?? 'Asia/Shanghai',
    calibers: cloned.calibers ?? [],
    plans: cloned.plans ?? [],
  }
}

/** 确保页面定义结构完整（补齐默认数组）。 */
export function normalizePage(raw: unknown): PageDoc {
  const cloned = cloneJson((raw ?? {}) as Partial<PageDoc>)
  return {
    schema: PAGE_SCHEMA,
    pages: (cloned.pages ?? []).map((p) => ({
      id: p.id,
      title: p.title,
      widgets: p.widgets ?? [],
    })),
    panels: (cloned.panels ?? []).map((pn) => ({
      id: pn.id,
      title: pn.title,
      widgets: pn.widgets ?? [],
    })),
  }
}

/** 确保交互定义结构完整（补齐默认数组）。 */
export function normalizeInteraction(raw: unknown): Interaction {
  const cloned = cloneJson((raw ?? {}) as Partial<Interaction>)
  return {
    schema: INTERACTION_SCHEMA,
    variables: cloned.variables ?? [],
    rules: cloned.rules ?? [],
  }
}

/** 获取组件中文类型名称。 */
export function widgetTypeLabel(type: WidgetType): string {
  return WIDGET_LIBRARY.find((item) => item.type === type)?.label ?? type
}

/** 获取组件可读标题。 */
export function widgetDisplayTitle(widget: Widget): string {
  if (widget.type === 'heading') return widget.props.text || '未命名标题'
  if (widget.type === 'text') return widget.props.text.slice(0, 24) || '说明文字'
  if (widget.type === 'action') return widget.props.label || '操作按钮'
  if ('title' in widget.props && widget.props.title) return widget.props.title
  if ('label' in widget.props && widget.props.label) return widget.props.label
  return widgetTypeLabel(widget.type)
}

/** 在当前分析计划中寻找第一个可用的成员参数，用于初始化成员变量。 */
export function findFirstMemberParam(
  analysis: Analysis,
): { planId: string; paramId: string } | null {
  for (const plan of analysis.plans ?? []) {
    for (const param of plan.params ?? []) {
      if (param.type === 'member') {
        return { planId: plan.id, paramId: param.id }
      }
    }
  }
  return null
}

/** 构造默认组件及按需自动补建的配套变量，保证拖入空白画布后即时通过 Schema 校验。 */
export function createDefaultWidget(
  type: WidgetType,
  ctx: {
    existingWidgetIds: ReadonlySet<string>
    existingVariableIds: ReadonlySet<string>
    activePageId: string
    analysis: Analysis
    interaction: Interaction
    chartVariant?: ChartVariant
  },
): { widget: Widget; createdVariable?: Variable } {
  const id = createProtocolId('wg', ctx.existingWidgetIds, type)
  const libMeta = WIDGET_LIBRARY.find((item) => item.type === type)
  const span = libMeta?.defaultSpan ?? 6
  const existingVars = ctx.interaction.variables ?? []

  switch (type) {
    case 'heading':
      return {
        widget: { id, v: WIDGET_VERSION, type: 'heading', span, props: { text: '新建标题' } },
      }
    case 'text':
      return {
        widget: {
          id,
          v: WIDGET_VERSION,
          type: 'text',
          span,
          props: { text: '在这里补充分析口径或阅读说明。' },
        },
      }
    case 'action':
      return {
        widget: {
          id,
          v: WIDGET_VERSION,
          type: 'action',
          span,
          props: { label: '刷新数据', kind: 'refresh' },
        },
      }
    case 'kpi':
      return {
        widget: {
          id,
          v: WIDGET_VERSION,
          type: 'kpi',
          span,
          props: { title: '新建指标卡', accent: 'c1', tone: 'default' },
          binding: null,
        },
      }
    case 'chart':
      return {
        widget: {
          id,
          v: WIDGET_VERSION,
          type: 'chart',
          span,
          props: {
            title: '新建统计图表',
            variant: ctx.chartVariant ?? 'column',
            accent: 'c1',
            show_values: true,
          },
          binding: null,
        },
      }
    case 'donut':
      return {
        widget: {
          id,
          v: WIDGET_VERSION,
          type: 'donut',
          span,
          props: { title: '新建环形图', show_values: true },
          binding: null,
        },
      }
    case 'table':
      return {
        widget: {
          id,
          v: WIDGET_VERSION,
          type: 'table',
          span,
          props: { title: '新建数据表', page_size: 50, density: 'cozy', amount_bold: false },
          binding: null,
        },
      }
    case 'search_box': {
      const existing = existingVars.find(
        (v) =>
          v.type === 'search' &&
          (v.scope.kind === 'board' || v.scope.page_id === ctx.activePageId),
      )
      if (existing) {
        return {
          widget: {
            id,
            v: WIDGET_VERSION,
            type: 'search_box',
            span,
            props: { label: existing.label, placeholder: '输入关键词搜索', variable_id: existing.id },
          },
        }
      }
      const created: SearchVariable = {
        id: createProtocolId('va', ctx.existingVariableIds, 'search'),
        type: 'search',
        label: '关键词检索',
        scope: { kind: 'page', page_id: ctx.activePageId },
        default: null,
        targets: [],
      }
      return {
        widget: {
          id,
          v: WIDGET_VERSION,
          type: 'search_box',
          span,
          props: { label: created.label, placeholder: '输入关键词搜索', variable_id: created.id },
        },
        createdVariable: created,
      }
    }
    case 'select_filter':
    case 'segment_filter': {
      const existing = existingVars.find(
        (v) =>
          v.type === 'member' &&
          (v.scope.kind === 'board' || v.scope.page_id === ctx.activePageId),
      )
      if (existing) {
        return {
          widget: {
            id,
            v: WIDGET_VERSION,
            type,
            span,
            props: { label: existing.label, placeholder: '请选择', variable_id: existing.id },
          },
        }
      }
      const memberParam = findFirstMemberParam(ctx.analysis)
      if (memberParam) {
        const created: MemberVariable = {
          id: createProtocolId('va', ctx.existingVariableIds, 'member'),
          type: 'member',
          label: '成员筛选',
          scope: { kind: 'page', page_id: ctx.activePageId },
          default: null,
          members_from: { plan_id: memberParam.planId, param_id: memberParam.paramId },
          targets: [],
        }
        return {
          widget: {
            id,
            v: WIDGET_VERSION,
            type,
            span,
            props: { label: created.label, placeholder: '请选择', variable_id: created.id },
          },
          createdVariable: created,
        }
      }
      // 尚无可用成员参数时仍分配合法占位变量 ID，由实时校验器引导用户先绑定计划参数
      const placeholderId = createProtocolId('va', ctx.existingVariableIds, 'member')
      return {
        widget: {
          id,
          v: WIDGET_VERSION,
          type,
          span,
          props: { label: '成员筛选', placeholder: '请先绑定成员变量', variable_id: placeholderId },
        },
      }
    }
    case 'filter_bar': {
      const existing = existingVars.find(
        (v) => v.scope.kind === 'board' || v.scope.page_id === ctx.activePageId,
      )
      if (existing) {
        const kind =
          existing.type === 'search'
            ? 'search'
            : existing.type === 'time_window'
              ? 'month'
              : 'select'
        return {
          widget: {
            id,
            v: WIDGET_VERSION,
            type: 'filter_bar',
            span,
            props: { title: '筛选条件', controls: [{ kind, variable_id: existing.id }] },
          },
        }
      }
      const created: SearchVariable = {
        id: createProtocolId('va', ctx.existingVariableIds, 'filter'),
        type: 'search',
        label: '关键词筛选',
        scope: { kind: 'page', page_id: ctx.activePageId },
        default: null,
        targets: [],
      }
      return {
        widget: {
          id,
          v: WIDGET_VERSION,
          type: 'filter_bar',
          span,
          props: { title: '筛选条件', controls: [{ kind: 'search', variable_id: created.id }] },
        },
        createdVariable: created,
      }
    }
  }
}

/** 筛选数值型指标输出（适用于指标卡、图表与环形图的数值项）。 */
export function numericMetricOutputs(plan: Plan | null | undefined): Output[] {
  if (!plan) return []
  return plan.outputs.filter(
    (o) => o.role === 'metric' && (o.type === 'integer' || o.type === 'decimal'),
  )
}

/** 筛选分类维度输出（适用于图表与环形图的分类轴）。 */
export function dimensionOutputs(plan: Plan | null | undefined): Output[] {
  if (!plan) return []
  return plan.outputs.filter((o) => o.role === 'dimension')
}

/** 查找组件所绑定计划中的全部可调参数。 */
export function widgetPlanParams(widget: Widget, analysis: Analysis): Param[] {
  if (
    widget.type !== 'kpi' &&
    widget.type !== 'chart' &&
    widget.type !== 'donut' &&
    widget.type !== 'table'
  ) {
    return []
  }
  const planId = widget.binding?.plan_id
  if (!planId) return []
  const plan = (analysis.plans ?? []).find((p) => p.id === planId)
  return plan?.params ?? []
}

/** 返回组件协议允许触发的事件名称，无触发事件时返回 `null`。 */
export function widgetTriggerEvent(
  type: WidgetType,
): 'select' | 'row_action' | 'reset' | 'click' | null {
  switch (type) {
    case 'chart':
    case 'donut':
      return 'select'
    case 'table':
      return 'row_action'
    case 'filter_bar':
      return 'reset'
    case 'action':
      return 'click'
    default:
      return null
  }
}
