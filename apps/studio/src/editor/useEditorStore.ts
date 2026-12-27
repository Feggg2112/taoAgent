/**
 * 低代码看板编辑器 Pinia Store（`useEditorStore`）。
 *
 * 严格遵循《工程约定》：编辑器草稿副本集中由 Pinia 管理，三类定义
 * （`analysis` / `page` / `interaction`）的每一次变更均即时通过 `@/protocol` 的
 * `validateBundle` 执行前两步结构与跨文档引用校验。
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import type { components } from '@/api/schema'
import {
  ANALYSIS_SCHEMA,
  INTERACTION_SCHEMA,
  PAGE_SCHEMA,
  validateBundle,
  type Analysis,
  type BundleValidationResult,
  type ChartVariant,
  type Interaction,
  type MemberVariable,
  type PageDef,
  type PageDoc,
  type PanelDef,
  type Plan,
  type Rule,
  type SearchVariable,
  type TimeVariable,
  type Variable,
  type Widget,
  type WidgetBinding,
  type WidgetType,
} from '@/protocol'
import {
  clampSpan,
  cloneJson,
  createDefaultWidget,
  createProtocolId,
  normalizeAnalysis,
  normalizeInteraction,
  normalizePage,
} from './helpers'
import type { DraftDetail, EditorIssueItem, RevisionConflictInfo } from './types'

type Schemas = components['schemas']

/** 当前画布编辑容器：普通页签或下钻面板。 */
export type ActiveContainer = { kind: 'page'; id: string } | { kind: 'panel'; id: string }

/** 新增变量时的入参类型（按联合分支分别省略 `id`，保留各自专有字段如 `members_from`）。 */
export type VariableDraft =
  | Omit<MemberVariable, 'id'>
  | Omit<SearchVariable, 'id'>
  | Omit<TimeVariable, 'id'>

/** 低代码编辑器草稿状态仓库。 */
export const useEditorStore = defineStore('tao-lowcode-editor', () => {
  /** 当前编辑的看板编号。 */
  const boardId = ref('')
  /** 当前看板绑定的来源编号。 */
  const sourceId = ref('')
  /** 草稿乐观锁修订号。 */
  const revision = ref(0)
  /** 响应头 `ETag` 原值，用于写请求 `If-Match`。 */
  const etag = ref('')
  /** 最近修改者（`user` 或 `agent`）。 */
  const updatedBy = ref<'user' | 'agent'>('user')
  /** 已保存最新正式版本号（草稿与最新版一致时有值）。 */
  const savedVersionNo = ref<number | null>(null)

  /** 分析定义副本（`tao.analysis/1.0`）。 */
  const analysis = ref<Analysis>({
    schema: ANALYSIS_SCHEMA,
    timezone: 'Asia/Shanghai',
    calibers: [],
    plans: [],
  })
  /** 页面定义副本（`tao.page/1.0`）。 */
  const page = ref<PageDoc>({
    schema: PAGE_SCHEMA,
    pages: [],
    panels: [],
  })
  /** 交互定义副本（`tao.interaction/1.0`）。 */
  const interaction = ref<Interaction>({
    schema: INTERACTION_SCHEMA,
    variables: [],
    rules: [],
  })
  /** 服务端生成的口径说明列表。 */
  const explanations = ref<DraftDetail['explanations']>([])
  /** 服务端返回的保存阻断项列表。 */
  const blockers = ref<DraftDetail['blockers']>([])
  /** 文件来源草稿附带的数据版本状态。 */
  const pageData = ref<DraftDetail['data']>(null)

  /** 当前激活的页签或下钻面板。 */
  const activeContainer = ref<ActiveContainer>({ kind: 'page', id: '' })
  /** 当前选中的组件编号。 */
  const selectedWidgetId = ref<string | null>(null)
  /** 画布模式：编辑态或只读实时预览态。 */
  const mode = ref<'edit' | 'preview'>('edit')
  /** 相对最近一次加载/保存是否有未提交改动。 */
  const dirty = ref(false)
  /** 最近一次调用 `POST /boards/{boardId}/draft/validate` 返回的服务端错误。 */
  const serverIssues = ref<Schemas['DefinitionIssue'][]>([])
  /** 412 修订号冲突信息（提示重新加载，不悄悄覆盖）。 */
  const conflictInfo = ref<RevisionConflictInfo | null>(null)
  /** 窄屏抽屉当前展开状态。 */
  const mobileDrawer = ref<'none' | 'left' | 'right'>('none')

  // ---------------------------------------------------------------- 计算属性（Getters）

  const pages = computed<PageDef[]>(() => page.value.pages ?? [])
  const panels = computed<PanelDef[]>(() => page.value.panels ?? [])
  const variables = computed<Variable[]>(() => interaction.value.variables ?? [])
  const rules = computed<Rule[]>(() => interaction.value.rules ?? [])
  const plans = computed<Plan[]>(() => analysis.value.plans ?? [])

  /** 仅 1 页时隐藏页签栏，>= 2 页时展示页签栏。 */
  const showPageTabs = computed(() => pages.value.length >= 2)

  const activePageId = computed(() =>
    activeContainer.value.kind === 'page'
      ? activeContainer.value.id
      : (pages.value[0]?.id ?? ''),
  )

  const activeHolder = computed<PageDef | PanelDef | null>(() => {
    if (activeContainer.value.kind === 'panel') {
      return panels.value.find((pn) => pn.id === activeContainer.value.id) ?? null
    }
    return (
      pages.value.find((pg) => pg.id === activeContainer.value.id) ?? pages.value[0] ?? null
    )
  })

  const activeWidgets = computed<Widget[]>(() => activeHolder.value?.widgets ?? [])

  /** 扁平索引全部页面与下钻面板中的组件。 */
  const allPlacedWidgets = computed<
    Array<{ widget: Widget; container: ActiveContainer; holderTitle: string }>
  >(() => {
    const out: Array<{ widget: Widget; container: ActiveContainer; holderTitle: string }> = []
    for (const pg of pages.value) {
      for (const widget of pg.widgets ?? []) {
        out.push({ widget, container: { kind: 'page', id: pg.id }, holderTitle: pg.title })
      }
    }
    for (const pn of panels.value) {
      for (const widget of pn.widgets ?? []) {
        out.push({ widget, container: { kind: 'panel', id: pn.id }, holderTitle: pn.title })
      }
    }
    return out
  })

  const selectedWidget = computed<Widget | null>(() => {
    if (!selectedWidgetId.value) return null
    return (
      allPlacedWidgets.value.find((entry) => entry.widget.id === selectedWidgetId.value)?.widget ??
      null
    )
  })

  /** 实时三类定义联合校验结果（由 `@/protocol` 的 `validateBundle` 驱动）。 */
  const liveValidation = computed<BundleValidationResult>(() =>
    validateBundle(analysis.value, page.value, interaction.value),
  )

  /** 合并前端实时校验与服务端 `draft/validate` 返回的定位错误清单。 */
  const allIssues = computed<EditorIssueItem[]>(() => {
    const localItems: EditorIssueItem[] = liveValidation.value.issues.map((item) => ({
      source: 'local',
      rule: item.rule,
      message: item.message,
      document: item.document,
      path: item.path,
      pageId: item.page_id ?? null,
      widgetId: item.widget_id ?? null,
      variableId: item.variable_id ?? null,
      ruleId: item.rule_id ?? null,
      draftOk: Boolean(item.draft_ok),
    }))
    const serverItems: EditorIssueItem[] = serverIssues.value.map((item) => ({
      source: 'server',
      rule: item.rule,
      message: item.message,
      document: item.document,
      path: item.path,
      widgetId: item.widget_id ?? null,
    }))
    return [...localItems, ...serverItems]
  })

  /** 严重错误数（排除草稿允许的 `draft_ok` 项）。 */
  const blockingIssueCount = computed(
    () => allIssues.value.filter((item) => !item.draftOk).length,
  )

  function issuesForWidget(widgetId: string): EditorIssueItem[] {
    return allIssues.value.filter((item) => item.widgetId === widgetId)
  }

  /** 当前草稿完整快照，用于向宿主组件回传。 */
  const draftSnapshot = computed<DraftDetail>(() => ({
    revision: revision.value,
    updated_by: updatedBy.value,
    analysis: cloneJson(analysis.value) as unknown as Schemas['Analysis'],
    page: cloneJson(page.value) as unknown as Schemas['PageDoc'],
    interaction: cloneJson(interaction.value) as unknown as Schemas['Interaction'],
    explanations: cloneJson(explanations.value),
    blockers: cloneJson(blockers.value),
    saved_version_no: savedVersionNo.value,
    data: pageData.value ? cloneJson(pageData.value) : null,
  }))

  // ---------------------------------------------------------------- 内部辅助

  function collectExistingIds() {
    return {
      pages: new Set(pages.value.map((p) => p.id)),
      panels: new Set(panels.value.map((p) => p.id)),
      widgets: new Set(allPlacedWidgets.value.map((w) => w.widget.id)),
      variables: new Set(variables.value.map((v) => v.id)),
      rules: new Set(rules.value.map((r) => r.id)),
    }
  }

  function ensureAtLeastOnePage(): PageDef {
    page.value.pages ??= []
    if (page.value.pages.length === 0) {
      const id = createProtocolId('pg', new Set(), 'page')
      const created: PageDef = { id, title: '总览页', widgets: [] }
      page.value.pages.push(created)
      activeContainer.value = { kind: 'page', id }
      return created
    }
    const current = page.value.pages.find((p) => p.id === activeContainer.value.id)
    if (activeContainer.value.kind === 'page' && current) return current
    const first = page.value.pages[0]!
    if (activeContainer.value.kind === 'page') {
      activeContainer.value = { kind: 'page', id: first.id }
    }
    return first
  }

  function markMutated() {
    dirty.value = true
    serverIssues.value = []
  }

  // ---------------------------------------------------------------- Actions

  /** 从宿主传入的草稿数据初始化或重置编辑器状态。 */
  function hydrate(params: {
    boardId: string
    sourceId: string
    draft: DraftDetail
    etag: string
  }) {
    boardId.value = params.boardId
    sourceId.value = params.sourceId
    revision.value = params.draft.revision
    etag.value = params.etag || `"${params.draft.revision}"`
    updatedBy.value = params.draft.updated_by
    savedVersionNo.value = params.draft.saved_version_no
    analysis.value = normalizeAnalysis(params.draft.analysis)
    page.value = normalizePage(params.draft.page)
    interaction.value = normalizeInteraction(params.draft.interaction)
    explanations.value = cloneJson(params.draft.explanations ?? [])
    blockers.value = cloneJson(params.draft.blockers ?? [])
    pageData.value = params.draft.data ? cloneJson(params.draft.data) : null

    const firstPage = page.value.pages?.[0]
    if (
      activeContainer.value.kind === 'page' &&
      page.value.pages?.some((p) => p.id === activeContainer.value.id)
    ) {
      // 保留当前所在页签
    } else if (
      activeContainer.value.kind === 'panel' &&
      page.value.panels?.some((pn) => pn.id === activeContainer.value.id)
    ) {
      // 保留当前所在下钻面板
    } else {
      activeContainer.value = { kind: 'page', id: firstPage?.id ?? '' }
    }

    if (
      selectedWidgetId.value &&
      !allPlacedWidgets.value.some((entry) => entry.widget.id === selectedWidgetId.value)
    ) {
      selectedWidgetId.value = null
    }
    dirty.value = false
    serverIssues.value = []
    conflictInfo.value = null
  }

  /** 切换编辑态与只读实时预览态。 */
  function setMode(next: 'edit' | 'preview') {
    mode.value = next
  }

  /** 选中或取消选中组件，并自动切到组件所在的页签或下钻面板。 */
  function selectWidget(widgetId: string | null) {
    selectedWidgetId.value = widgetId
    if (!widgetId) return
    const placed = allPlacedWidgets.value.find((entry) => entry.widget.id === widgetId)
    if (placed) {
      activeContainer.value = { ...placed.container }
    }
  }

  /** 新增一个页签并自动切换到该页签。 */
  function addPage(title?: string): PageDef {
    page.value.pages ??= []
    const ids = collectExistingIds()
    const id = createProtocolId('pg', ids.pages, 'page')
    const nextPage: PageDef = {
      id,
      title: title?.trim() || `页签 ${page.value.pages.length + 1}`,
      widgets: [],
    }
    page.value.pages.push(nextPage)
    activeContainer.value = { kind: 'page', id }
    selectedWidgetId.value = null
    markMutated()
    return nextPage
  }

  /** 切换当前页签。 */
  function selectPage(pageId: string) {
    if (!pages.value.some((p) => p.id === pageId)) return
    activeContainer.value = { kind: 'page', id: pageId }
    selectedWidgetId.value = null
  }

  /** 重命名页签。 */
  function renamePage(pageId: string, nextTitle: string) {
    const trimmed = nextTitle.trim()
    if (!trimmed) return
    const target = pages.value.find((p) => p.id === pageId)
    if (!target || target.title === trimmed) return
    target.title = trimmed.slice(0, 60)
    markMutated()
  }

  /** 删除页签（至少保留 1 页）。 */
  function deletePage(pageId: string) {
    const list = page.value.pages ?? []
    if (list.length <= 1) return
    const idx = list.findIndex((p) => p.id === pageId)
    if (idx === -1) return
    const removed = list[idx]!
    const removedWidgetIds = new Set((removed.widgets ?? []).map((w) => w.id))
    list.splice(idx, 1)

    // 同步清理指向已删除页签或组件的交互引用，防止遗留悬空引用
    if (interaction.value.variables) {
      interaction.value.variables = interaction.value.variables
        .filter((v) => !(v.scope.kind === 'page' && v.scope.page_id === pageId))
        .map((v) => ({
          ...v,
          targets: (v.targets ?? []).filter((t) => !removedWidgetIds.has(t.widget_id)),
        }))
    }
    if (interaction.value.rules) {
      interaction.value.rules = interaction.value.rules.filter(
        (r) =>
          !removedWidgetIds.has(r.on.widget_id) &&
          !(r.do.action === 'go_to_page' && r.do.page_id === pageId),
      )
    }

    if (activeContainer.value.kind === 'page' && activeContainer.value.id === pageId) {
      activeContainer.value = { kind: 'page', id: list[Math.max(0, idx - 1)]!.id }
    }
    if (selectedWidgetId.value && removedWidgetIds.has(selectedWidgetId.value)) {
      selectedWidgetId.value = null
    }
    markMutated()
  }

  /** 新增一个下钻面板并选中。 */
  function addPanel(title?: string): PanelDef {
    page.value.panels ??= []
    const ids = collectExistingIds()
    const id = createProtocolId('pn', ids.panels, 'panel')
    const panel: PanelDef = {
      id,
      title: title?.trim() || `下钻明细 ${page.value.panels.length + 1}`,
      widgets: [],
    }
    page.value.panels.push(panel)
    activeContainer.value = { kind: 'panel', id }
    selectedWidgetId.value = null
    markMutated()
    return panel
  }

  /** 切换当前编辑容器到指定下钻面板。 */
  function selectPanel(panelId: string) {
    if (!panels.value.some((p) => p.id === panelId)) return
    activeContainer.value = { kind: 'panel', id: panelId }
    selectedWidgetId.value = null
  }

  /** 删除指定下钻面板。 */
  function deletePanel(panelId: string) {
    const list = page.value.panels ?? []
    const idx = list.findIndex((p) => p.id === panelId)
    if (idx === -1) return
    const removed = list[idx]!
    const removedWidgetIds = new Set((removed.widgets ?? []).map((w) => w.id))
    list.splice(idx, 1)
    if (interaction.value.rules) {
      interaction.value.rules = interaction.value.rules.filter(
        (r) => !(r.do.action === 'open_panel' && r.do.panel_id === panelId),
      )
    }
    if (activeContainer.value.kind === 'panel' && activeContainer.value.id === panelId) {
      const firstPage = ensureAtLeastOnePage()
      activeContainer.value = { kind: 'page', id: firstPage.id }
    }
    if (selectedWidgetId.value && removedWidgetIds.has(selectedWidgetId.value)) {
      selectedWidgetId.value = null
    }
    markMutated()
  }

  /** 向当前页签或下钻面板添加一个组件并自动选中。 */
  function addWidget(
    type: WidgetType,
    options: { chartVariant?: ChartVariant; insertIndex?: number } = {},
  ): Widget {
    let holder = activeHolder.value
    if (!holder) {
      holder = ensureAtLeastOnePage()
    }
    holder.widgets ??= []
    const ids = collectExistingIds()
    const targetPageId =
      activeContainer.value.kind === 'page' ? holder.id : (pages.value[0]?.id ?? ensureAtLeastOnePage().id)

    const { widget, createdVariable } = createDefaultWidget(type, {
      existingWidgetIds: ids.widgets,
      existingVariableIds: ids.variables,
      activePageId: targetPageId,
      analysis: analysis.value,
      interaction: interaction.value,
      chartVariant: options.chartVariant,
    })

    if (createdVariable) {
      interaction.value.variables ??= []
      interaction.value.variables.push(createdVariable)
    }

    if (
      typeof options.insertIndex === 'number' &&
      options.insertIndex >= 0 &&
      options.insertIndex <= holder.widgets.length
    ) {
      holder.widgets.splice(options.insertIndex, 0, widget)
    } else {
      holder.widgets.push(widget)
    }

    selectedWidgetId.value = widget.id
    markMutated()
    return widget
  }

  /** 删除指定组件并同步清理悬空交互目标/规则。 */
  function removeWidget(widgetId: string) {
    for (const holder of [...pages.value, ...panels.value]) {
      const list = holder.widgets ?? []
      const idx = list.findIndex((w) => w.id === widgetId)
      if (idx !== -1) {
        list.splice(idx, 1)
        break
      }
    }
    if (interaction.value.variables) {
      for (const v of interaction.value.variables) {
        if (v.targets) {
          v.targets = v.targets.filter((t) => t.widget_id !== widgetId)
        }
      }
    }
    if (interaction.value.rules) {
      interaction.value.rules = interaction.value.rules.filter((r) => r.on.widget_id !== widgetId)
    }
    if (selectedWidgetId.value === widgetId) {
      selectedWidgetId.value = null
    }
    markMutated()
  }

  /** 在当前容器内上下移动组件。 */
  function moveWidget(widgetId: string, direction: 'up' | 'down') {
    const holder = activeHolder.value
    const list = holder?.widgets
    if (!list) return
    const idx = list.findIndex((w) => w.id === widgetId)
    if (idx === -1) return
    const targetIdx = direction === 'up' ? idx - 1 : idx + 1
    if (targetIdx < 0 || targetIdx >= list.length) return
    const [moved] = list.splice(idx, 1)
    list.splice(targetIdx, 0, moved!)
    markMutated()
  }

  /** 拖拽排序重排当前容器内的组件顺序。 */
  function reorderWidget(fromIndex: number, toIndex: number) {
    const holder = activeHolder.value
    const list = holder?.widgets
    if (!list) return
    if (
      fromIndex < 0 ||
      fromIndex >= list.length ||
      toIndex < 0 ||
      toIndex >= list.length ||
      fromIndex === toIndex
    ) {
      return
    }
    const [moved] = list.splice(fromIndex, 1)
    list.splice(toIndex, 0, moved!)
    markMutated()
  }

  /** 调整组件 12 列网格跨度（3–12）。 */
  function setWidgetSpan(widgetId: string, nextSpan: number) {
    const placed = allPlacedWidgets.value.find((entry) => entry.widget.id === widgetId)
    if (!placed) return
    placed.widget.span = clampSpan(nextSpan)
    markMutated()
  }

  /** 更新组件的 `props` 局部字段。 */
  function updateWidgetProps(widgetId: string, patch: Record<string, unknown>) {
    const placed = allPlacedWidgets.value.find((entry) => entry.widget.id === widgetId)
    if (!placed) return
    Object.assign(placed.widget.props, patch)
    markMutated()
  }

  /** 更新数据组件的 `binding` 绑定配置。 */
  function updateWidgetBinding(widgetId: string, binding: WidgetBinding | null) {
    const placed = allPlacedWidgets.value.find((entry) => entry.widget.id === widgetId)
    if (!placed) return
    const w = placed.widget
    if (w.type === 'kpi' || w.type === 'chart' || w.type === 'donut' || w.type === 'table') {
      ;(w as { binding?: WidgetBinding | null }).binding = binding
      markMutated()
    }
  }

  /**
   * 接纳服务端 `POST /draft/plans` 生成或复用的查询计划，并自动把输出绑定到目标组件：
   * - `chart` / `donut`：自动写入 `category` 与 `values`；
   * - `kpi`：自动写入总计行 `value`；
   * - `table`：自动写入 `columns`。
   */
  function applyGeneratedPlan(widgetId: string, created: Schemas['DraftPlanCreated']) {
    analysis.value.plans ??= []
    const plan = cloneJson(created.plan) as unknown as Plan
    const existingIdx = analysis.value.plans.findIndex((p) => p.id === plan.id)
    if (existingIdx >= 0) {
      analysis.value.plans.splice(existingIdx, 1, plan)
    } else {
      analysis.value.plans.push(plan)
    }

    revision.value = created.revision
    etag.value = `"${created.revision}"`

    const placed = allPlacedWidgets.value.find((entry) => entry.widget.id === widgetId)
    if (!placed) return
    const w = placed.widget
    const firstMetric =
      created.values[0] ?? plan.outputs.find((o) => o.role === 'metric')?.id ?? plan.outputs[0]?.id

    if (w.type === 'kpi' && firstMetric) {
      w.binding = { plan_id: plan.id, rows: 'total', value: firstMetric }
    } else if (w.type === 'chart') {
      const cat =
        created.category ?? plan.outputs.find((o) => o.role === 'dimension')?.id ?? plan.outputs[0]?.id
      const vals = created.values.length ? created.values.slice(0, 4) : firstMetric ? [firstMetric] : []
      if (cat && vals.length) {
        w.binding = { plan_id: plan.id, rows: 'groups', category: cat, values: vals }
      }
    } else if (w.type === 'donut') {
      const cat =
        created.category ?? plan.outputs.find((o) => o.role === 'dimension')?.id ?? plan.outputs[0]?.id
      const val = created.values[0] ?? firstMetric
      if (cat && val) {
        w.binding = { plan_id: plan.id, rows: 'groups', category: cat, values: [val] }
      }
    } else if (w.type === 'table') {
      const cols = plan.outputs.map((o) => o.id)
      if (cols.length) {
        w.binding = { plan_id: plan.id, rows: 'groups', columns: cols }
      }
    }
    markMutated()
  }

  // ---------------------------------------------------------------- 交互变量与规则管理

  function addVariable(variable: VariableDraft): Variable {
    interaction.value.variables ??= []
    const ids = collectExistingIds()
    const created = {
      ...cloneJson(variable),
      id: createProtocolId('va', ids.variables, variable.type),
    } as Variable
    interaction.value.variables.push(created)
    markMutated()
    return created
  }

  function updateVariable(variableId: string, patch: Partial<Variable>) {
    const list = interaction.value.variables ?? []
    const idx = list.findIndex((v) => v.id === variableId)
    if (idx === -1) return
    list[idx] = { ...list[idx]!, ...patch } as Variable
    markMutated()
  }

  function removeVariable(variableId: string) {
    if (interaction.value.variables) {
      interaction.value.variables = interaction.value.variables.filter((v) => v.id !== variableId)
    }
    if (interaction.value.rules) {
      interaction.value.rules = interaction.value.rules.filter((r) => {
        if (r.do.action === 'set_variable' && r.do.variable_id === variableId) return false
        return true
      })
    }
    markMutated()
  }

  /** 为某个变量勾选/取消监听某个组件的参数目标。 */
  function toggleVariableTarget(variableId: string, widgetId: string, paramId: string) {
    const variable = variables.value.find((v) => v.id === variableId)
    if (!variable) return
    variable.targets ??= []
    const existingIdx = variable.targets.findIndex(
      (t) => t.widget_id === widgetId && t.param_id === paramId,
    )
    if (existingIdx >= 0) {
      variable.targets.splice(existingIdx, 1)
    } else {
      variable.targets.push({ widget_id: widgetId, param_id: paramId })
    }
    markMutated()
  }

  function addRule(rule: Omit<Rule, 'id'>): Rule {
    interaction.value.rules ??= []
    const ids = collectExistingIds()
    const created: Rule = {
      id: createProtocolId('ir', ids.rules, rule.do.action),
      on: cloneJson(rule.on),
      do: cloneJson(rule.do),
    }
    interaction.value.rules.push(created)
    markMutated()
    return created
  }

  function updateRule(ruleId: string, nextRule: Omit<Rule, 'id'>) {
    const list = interaction.value.rules ?? []
    const idx = list.findIndex((r) => r.id === ruleId)
    if (idx === -1) return
    list[idx] = { id: ruleId, on: cloneJson(nextRule.on), do: cloneJson(nextRule.do) }
    markMutated()
  }

  function removeRule(ruleId: string) {
    if (interaction.value.rules) {
      interaction.value.rules = interaction.value.rules.filter((r) => r.id !== ruleId)
    }
    markMutated()
  }

  // ---------------------------------------------------------------- 校验、保存与冲突状态

  function setServerIssues(issues: Schemas['DefinitionIssue'][]) {
    serverIssues.value = cloneJson(issues)
  }

  function markSaved(saved: Schemas['DraftSaved'], nextEtag: string) {
    revision.value = saved.revision
    etag.value = nextEtag || `"${saved.revision}"`
    blockers.value = cloneJson(saved.blockers)
    savedVersionNo.value = saved.saved_version_no
    updatedBy.value = 'user'
    dirty.value = false
    conflictInfo.value = null
  }

  function updateRevision(nextRevision: number, nextEtag?: string) {
    revision.value = nextRevision
    etag.value = nextEtag || `"${nextRevision}"`
    conflictInfo.value = null
  }

  function setConflict(info: RevisionConflictInfo | null) {
    conflictInfo.value = info
  }

  /** 点击校验问题时定位到对应页签与组件。 */
  function focusIssue(issue: EditorIssueItem) {
    if (issue.widgetId) {
      selectWidget(issue.widgetId)
      return
    }
    if (issue.pageId && pages.value.some((p) => p.id === issue.pageId)) {
      selectPage(issue.pageId)
    }
  }

  return {
    // state
    boardId,
    sourceId,
    revision,
    etag,
    updatedBy,
    savedVersionNo,
    analysis,
    page,
    interaction,
    explanations,
    blockers,
    pageData,
    activeContainer,
    selectedWidgetId,
    mode,
    dirty,
    serverIssues,
    conflictInfo,
    mobileDrawer,
    // getters
    pages,
    panels,
    variables,
    rules,
    plans,
    showPageTabs,
    activePageId,
    activeHolder,
    activeWidgets,
    allPlacedWidgets,
    selectedWidget,
    liveValidation,
    allIssues,
    blockingIssueCount,
    draftSnapshot,
    issuesForWidget,
    // actions
    hydrate,
    setMode,
    selectWidget,
    addPage,
    selectPage,
    renamePage,
    deletePage,
    addPanel,
    selectPanel,
    deletePanel,
    addWidget,
    removeWidget,
    moveWidget,
    reorderWidget,
    setWidgetSpan,
    updateWidgetProps,
    updateWidgetBinding,
    applyGeneratedPlan,
    addVariable,
    updateVariable,
    removeVariable,
    toggleVariableTarget,
    addRule,
    updateRule,
    removeRule,
    setServerIssues,
    markSaved,
    updateRevision,
    setConflict,
    focusIssue,
  }
})
