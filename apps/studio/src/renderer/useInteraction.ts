/**
 * 看板多页签与五类交互动作的组合式引擎（`tao.interaction/1.0`）。
 *
 * 负责维护：
 * - 多页签激活状态与“单页隐藏页签栏、多页展示页签栏”派生标志；
 * - 按 `board` / `page` 作用域管理的筛选变量及默认值重置；
 * - 组件最终参数解析（下钻传参 > 绑定变量 > 省略由服务端取计划默认值）；
 * - `set_variable`（含 `toggle` 二次点击取消）、`reset_variables`、`open_panel`
 *   （含 `from_output` / `from_param` / `title_output` / 关闭恢复筛选、滚动与焦点）、
 *   `refresh`、`go_to_page` 五种规则动作。
 */

import { computed, nextTick, ref, toValue, watch, type ComputedRef, type MaybeRefOrGetter, type Ref } from 'vue'
import type {
  AbsoluteWindow,
  Interaction,
  OpenPanel,
  PageDef,
  PageDoc,
  Rule,
  SetVariable,
  TimeWindow,
  TriggerEvent,
  Variable,
  VariableType,
  Widget,
} from '@/protocol'
import type {
  CellValue,
  OpenPanelState,
  ParamMap,
  ParamValue,
  PlanDataColumn,
  RowRecord,
} from './types'

/** 事件派发时由组件传入的上下文载荷。 */
export interface DispatchPayload {
  /** 被点击行或图形对应的输出键值记录（键为 `ou_*`）。 */
  row?: RowRecord
  /** 触发组件当前已解析的参数集合（供 `open_panel.map[].from_param` 透传）。 */
  currentParams?: ParamMap
  /** 触发组件结果列元信息（用于判断周期/时间输出类型）。 */
  columns?: PlanDataColumn[]
}

/** `useInteraction` 可选宿主钩子，用于下钻返回时恢复滚动与焦点以及响应刷新动作。 */
export interface UseInteractionOptions {
  /** 执行 `refresh` 动作时的回调。 */
  onRefresh?: () => void
  /** 读取当前画布垂直滚动位置，用于下钻前记录现场。 */
  getScrollTop?: () => number
  /** 恢复画布垂直滚动位置，用于关闭下钻面板后还原现场。 */
  restoreScrollTop?: (top: number) => void
  /** 将焦点还回指定组件（对应 `open_panel.back.focus_widget_id`）。 */
  focusWidget?: (widgetId: string) => void
}

/** `useInteraction` 返回的完整交互状态与方法契约。 */
export interface UseInteractionReturn {
  /** 页签定义列表。 */
  pages: ComputedRef<PageDef[]>
  /** 当前激活页签编号。 */
  activePageId: Ref<string>
  /** 当前激活页签定义。 */
  activePage: ComputedRef<PageDef | null>
  /** 是否显示页签栏（>= 2 页时为真，单页隐藏）。 */
  showTabs: ComputedRef<boolean>
  /** 全部变量的当前值映射（键为 `va_*`）。 */
  variableValues: Ref<Record<string, ParamValue>>
  /** 变量定义索引表（键为 `va_*`）。 */
  variableMap: ComputedRef<Record<string, Variable>>
  /** 当前打开的下钻面板状态，关闭时为 `null`。 */
  activePanel: Ref<OpenPanelState | null>
  /** `refresh` 规则触发次数，用于驱动外部查询刷新。 */
  refreshVersion: Ref<number>
  /** 切换当前页签。 */
  setActivePage: (pageId: string) => void
  /** 读取变量定义。 */
  getVariable: (variableId: string) => Variable | undefined
  /** 读取变量当前值。 */
  getVariableValue: (variableId: string) => ParamValue
  /** 设置单个变量值。 */
  setVariableValue: (variableId: string, value: ParamValue) => void
  /** 将指定变量（或全部变量）恢复为协议声明的默认值。 */
  resetVariables: (variableIds?: string[]) => void
  /** 解析单个组件的最终查询参数（下钻传参 > 绑定变量 > 计划默认值）。 */
  resolveWidgetParams: (
    widgetId: string,
    pageId?: string | null,
    panelOverride?: ParamMap | null,
  ) => ParamMap
  /** 派发组件交互事件并依次执行匹配的规则动作。 */
  dispatchEvent: (widgetId: string, event: TriggerEvent, payload?: DispatchPayload) => void
  /** 关闭下钻面板，保留原筛选并恢复滚动位置与目标组件焦点。 */
  closePanel: () => void
  /** 读取指定高亮变量对应的当前选中标识列表，用于图表与表格高亮。 */
  getHighlightValues: (highlightVariableId?: string | null) => string[]
  /** 判断组件在指定事件上是否绑定了至少一条交互规则。 */
  hasRuleFor: (widgetId: string, event: TriggerEvent) => boolean
}

/** 深拷贝参数取值，避免修改组件筛选态时污染协议原始定义。 */
function cloneParamValue(value: ParamValue | undefined): ParamValue {
  if (value === undefined || value === null) return null
  if (Array.isArray(value)) return [...value]
  if (typeof value === 'object') return { ...value }
  return value
}

/** 判断参数取值是否为空（为空时省略传给后端，使后端回退到计划默认值）。 */
function isEmptyParamValue(value: ParamValue | undefined): boolean {
  if (value === undefined || value === null) return true
  if (typeof value === 'string') return value.trim() === ''
  if (Array.isArray(value)) return value.length === 0
  return false
}

/** 将单元格周期/日期字符串转换为协议 `AbsoluteWindow`；无法识别时返回 `null`。 */
export function parsePeriodToWindow(raw: CellValue | TimeWindow | undefined): TimeWindow | null {
  if (raw === null || raw === undefined) return null
  if (typeof raw === 'object') return { ...raw }
  const text = String(raw).trim()
  if (!text) return null

  if (/^\d{4}-\d{2}-\d{2}/.test(text)) {
    return { unit: 'day', at: text.slice(0, 10), length: 1 }
  }
  if (/^\d{4}-W\d{2}$/i.test(text)) {
    return { unit: 'week', at: text.toUpperCase(), length: 1 }
  }
  if (/^\d{4}-\d{2}$/.test(text)) {
    return { unit: 'month', at: text, length: 1 }
  }
  if (/^\d{4}-Q[1-4]$/i.test(text)) {
    return { unit: 'quarter', at: text.toUpperCase(), length: 1 }
  }
  if (/^\d{4}$/.test(text)) {
    return { unit: 'year', at: text, length: 1 }
  }
  return null
}

/** 比较两个时间范围对象是否语义等价（用于 `toggle` 取消选中判断）。 */
function isSameTimeWindow(a: ParamValue | undefined, b: TimeWindow): boolean {
  if (!a || typeof a !== 'object' || Array.isArray(a)) return false
  if (a.unit !== b.unit) return false
  if ((a.length ?? 1) !== (b.length ?? 1)) return false
  if ('at' in a && 'at' in b) return a.at === b.at
  if ('offset' in a && 'offset' in b) return a.offset === b.offset
  return false
}

/** 根据目标变量类型将点击行输出转换为对应参数值。 */
function coerceValueForType(
  raw: CellValue | undefined,
  targetType: VariableType,
): ParamValue {
  if (raw === null || raw === undefined) return null
  if (targetType === 'member') {
    const text = String(raw)
    return text ? [text] : null
  }
  if (targetType === 'time_window') {
    return parsePeriodToWindow(raw)
  }
  const text = String(raw).trim()
  return text || null
}

/** 收集每个组件所属的页签编号，用于 `page` 作用域检查。 */
function buildWidgetPageIndex(pageDoc: PageDoc): Map<string, string> {
  const index = new Map<string, string>()
  for (const page of pageDoc.pages ?? []) {
    for (const widget of page.widgets ?? []) {
      index.set(widget.id, page.id)
    }
  }
  return index
}

/** 查找组件列表中所有引用某个 `param_id` 的变量类型，供下钻 `from_output` 推断目标类型。 */
function inferParamType(
  paramId: string,
  outputId: string,
  variables: readonly Variable[],
  columns?: readonly PlanDataColumn[],
): VariableType {
  for (const variable of variables) {
    if (
      variable.targets?.some((t) => t.param_id === paramId) ||
      (variable.type === 'member' && variable.members_from.param_id === paramId)
    ) {
      return variable.type
    }
  }
  const col = columns?.find((c) => c.id === outputId)
  if (col && (col.type === 'period' || col.type === 'date' || col.type === 'datetime')) {
    return 'time_window'
  }
  return 'member'
}

/**
 * 创建看板交互状态与规则执行引擎。
 *
 * @param page 页面定义（支持普通对象、Ref 或 getter）
 * @param interaction 交互定义（支持普通对象、Ref 或 getter）
 * @param options 宿主滚动/焦点恢复与刷新回调
 */
export function useInteraction(
  page: MaybeRefOrGetter<PageDoc>,
  interaction: MaybeRefOrGetter<Interaction>,
  options: UseInteractionOptions = {},
): UseInteractionReturn {
  const pageDoc = computed(() => toValue(page))
  const interactionDoc = computed(() => toValue(interaction))

  const pages = computed<PageDef[]>(() => pageDoc.value.pages ?? [])
  const activePageId = ref<string>(pages.value[0]?.id ?? '')

  // 页签结构变化时确保激活页签始终指向有效页
  watch(
    pages,
    (nextPages) => {
      if (!nextPages.length) {
        activePageId.value = ''
        return
      }
      if (!nextPages.some((p) => p.id === activePageId.value)) {
        activePageId.value = nextPages[0]?.id ?? ''
      }
    },
    { immediate: true },
  )

  const activePage = computed<PageDef | null>(
    () => pages.value.find((p) => p.id === activePageId.value) ?? pages.value[0] ?? null,
  )

  // 协议约定：仅 1 页时隐藏页签栏，>= 2 页时展示页签栏
  const showTabs = computed<boolean>(() => pages.value.length >= 2)

  const variableList = computed<Variable[]>(() => interactionDoc.value.variables ?? [])
  const variableMap = computed<Record<string, Variable>>(() => {
    const map: Record<string, Variable> = {}
    for (const v of variableList.value) {
      map[v.id] = v
    }
    return map
  })

  const rules = computed<Rule[]>(() => interactionDoc.value.rules ?? [])
  const widgetPageIndex = computed(() => buildWidgetPageIndex(pageDoc.value))

  /** 按当前变量清单初始化默认值表。 */
  function createInitialValues(vars: readonly Variable[]): Record<string, ParamValue> {
    const next: Record<string, ParamValue> = {}
    for (const v of vars) {
      next[v.id] = cloneParamValue(v.default ?? null)
    }
    return next
  }

  const variableValues = ref<Record<string, ParamValue>>(createInitialValues(variableList.value))

  // 交互定义变更时保留仍在使用的变量值，新增变量按协议默认值初始化
  watch(
    variableList,
    (nextVars) => {
      const current = variableValues.value
      const merged: Record<string, ParamValue> = {}
      for (const v of nextVars) {
        merged[v.id] = v.id in current ? current[v.id]! : cloneParamValue(v.default ?? null)
      }
      variableValues.value = merged
    },
    { deep: true },
  )

  const activePanel = ref<OpenPanelState | null>(null)
  const refreshVersion = ref(0)

  function setActivePage(pageId: string): void {
    if (pages.value.some((p) => p.id === pageId)) {
      activePageId.value = pageId
    }
  }

  function getVariable(variableId: string): Variable | undefined {
    return variableMap.value[variableId]
  }

  function getVariableValue(variableId: string): ParamValue {
    return variableValues.value[variableId] ?? null
  }

  function setVariableValue(variableId: string, value: ParamValue): void {
    if (!(variableId in variableMap.value)) return
    variableValues.value = {
      ...variableValues.value,
      [variableId]: cloneParamValue(value),
    }
  }

  function resetVariables(variableIds?: string[]): void {
    const targetIds = variableIds ?? variableList.value.map((v) => v.id)
    const next = { ...variableValues.value }
    for (const id of targetIds) {
      const def = variableMap.value[id]
      if (def) {
        next[id] = cloneParamValue(def.default ?? null)
      }
    }
    variableValues.value = next
  }

  function resolveWidgetParams(
    widgetId: string,
    pageId?: string | null,
    panelOverride?: ParamMap | null,
  ): ParamMap {
    const effectivePageId = pageId ?? widgetPageIndex.value.get(widgetId) ?? null
    const resolved: ParamMap = {}

    // 第 2 优先级：作用域匹配且 targets 指向当前组件的变量值
    for (const variable of variableList.value) {
      if (variable.scope.kind === 'page' && variable.scope.page_id !== effectivePageId) {
        continue
      }
      const target = variable.targets?.find((t) => t.widget_id === widgetId)
      if (!target) continue
      const val = variableValues.value[variable.id]
      if (!isEmptyParamValue(val)) {
        resolved[target.param_id] = cloneParamValue(val)
      }
    }

    // 第 1 优先级：下钻面板显式传入的参数覆盖同名变量值
    if (panelOverride) {
      for (const [paramId, val] of Object.entries(panelOverride)) {
        if (!isEmptyParamValue(val)) {
          resolved[paramId] = cloneParamValue(val)
        }
      }
    }

    // 按参数名排序输出，确保同计划双组件参数相同得到稳定一致的查询键
    const sorted: ParamMap = {}
    for (const key of Object.keys(resolved).sort()) {
      sorted[key] = resolved[key]!
    }
    return sorted
  }

  function applySetVariable(action: SetVariable, payload?: DispatchPayload): void {
    const targetVar = variableMap.value[action.variable_id]
    if (!targetVar) return

    const raw = payload?.row?.[action.from_output]
    if (raw === undefined || raw === null) return

    const nextValue = coerceValueForType(raw, targetVar.type)
    if (nextValue === null) return

    const currentValue = variableValues.value[targetVar.id]
    if (action.toggle) {
      if (
        targetVar.type === 'member' &&
        Array.isArray(currentValue) &&
        Array.isArray(nextValue) &&
        currentValue.length === 1 &&
        currentValue[0] === nextValue[0]
      ) {
        setVariableValue(targetVar.id, null)
        return
      }
      if (
        targetVar.type === 'time_window' &&
        typeof nextValue === 'object' &&
        !Array.isArray(nextValue) &&
        isSameTimeWindow(currentValue, nextValue)
      ) {
        setVariableValue(targetVar.id, null)
        return
      }
      if (targetVar.type === 'search' && currentValue === nextValue) {
        setVariableValue(targetVar.id, null)
        return
      }
    }

    setVariableValue(targetVar.id, nextValue)
  }

  function applyOpenPanel(action: OpenPanel, payload?: DispatchPayload): void {
    const panel = (pageDoc.value.panels ?? []).find((p) => p.id === action.panel_id)
    if (!panel) return

    const rawSubtitle = action.title_output ? payload?.row?.[action.title_output] : null
    const subtitle =
      rawSubtitle !== null && rawSubtitle !== undefined && String(rawSubtitle).trim() !== ''
        ? String(rawSubtitle)
        : null

    const widgetParams: Record<string, ParamMap> = {}
    for (const entry of action.map ?? []) {
      let mapped: ParamValue = null
      if (entry.from_output) {
        const raw = payload?.row?.[entry.from_output]
        const targetType = inferParamType(
          entry.param_id,
          entry.from_output,
          variableList.value,
          payload?.columns,
        )
        mapped = coerceValueForType(raw, targetType)
      } else if (entry.from_param) {
        mapped = cloneParamValue(payload?.currentParams?.[entry.from_param] ?? null)
      }

      if (!isEmptyParamValue(mapped)) {
        widgetParams[entry.widget_id] ??= {}
        widgetParams[entry.widget_id]![entry.param_id] = mapped
      }
    }

    const savedScrollTop = options.getScrollTop?.() ?? 0
    activePanel.value = {
      panelId: panel.id,
      panel,
      title: panel.title,
      subtitle,
      widgetParams,
      focusWidgetId: action.back?.focus_widget_id ?? null,
      savedScrollTop,
    }
  }

  function dispatchEvent(widgetId: string, event: TriggerEvent, payload?: DispatchPayload): void {
    const matched = rules.value.filter((r) => r.on.widget_id === widgetId && r.on.event === event)
    for (const rule of matched) {
      const action = rule.do
      switch (action.action) {
        case 'set_variable':
          applySetVariable(action, payload)
          break
        case 'reset_variables':
          resetVariables(action.variable_ids)
          break
        case 'open_panel':
          applyOpenPanel(action, payload)
          break
        case 'refresh':
          refreshVersion.value += 1
          options.onRefresh?.()
          break
        case 'go_to_page':
          setActivePage(action.page_id)
          break
      }
    }
  }

  function closePanel(): void {
    const prev = activePanel.value
    if (!prev) return
    activePanel.value = null

    // 变量状态从未在下钻期间改动，关闭后恢复原画布滚动位置与目标组件焦点
    void nextTick(() => {
      options.restoreScrollTop?.(prev.savedScrollTop)
      if (prev.focusWidgetId) {
        options.focusWidget?.(prev.focusWidgetId)
      }
    })
  }

  function getHighlightValues(highlightVariableId?: string | null): string[] {
    if (!highlightVariableId) return []
    const val = variableValues.value[highlightVariableId]
    if (val === null || val === undefined) return []
    if (Array.isArray(val)) return val.map(String)
    if (typeof val === 'string') return val.trim() ? [val.trim()] : []
    if (typeof val === 'object' && 'at' in val) {
      return [(val as AbsoluteWindow).at]
    }
    return []
  }

  function hasRuleFor(widgetId: string, event: TriggerEvent): boolean {
    return rules.value.some((r) => r.on.widget_id === widgetId && r.on.event === event)
  }

  return {
    pages,
    activePageId,
    activePage,
    showTabs,
    variableValues,
    variableMap,
    activePanel,
    refreshVersion,
    setActivePage,
    getVariable,
    getVariableValue,
    setVariableValue,
    resetVariables,
    resolveWidgetParams,
    dispatchEvent,
    closePanel,
    getHighlightValues,
    hasRuleFor,
  }
}

/** 辅助判定：判断组件定义是否属于带数据绑定的展示组件。 */
export function isDataWidget(
  widget: Widget,
): widget is Extract<Widget, { type: 'kpi' | 'chart' | 'donut' | 'table' }> {
  return (
    widget.type === 'kpi' ||
    widget.type === 'chart' ||
    widget.type === 'donut' ||
    widget.type === 'table'
  )
}
