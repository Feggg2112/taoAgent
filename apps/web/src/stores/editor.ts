/**
 * A-对话工作台看板编辑器状态仓库：
 * - 支持真实持久化看板（对接 `/api/dashboards` 与 `/api/conversations`）及免登录示例模式（`id === 'demo'`）；
 * - 对话与手动编辑共享草稿与撤销/重做栈（支持保留手动主题偏好）；
 * - 提供 12 列自由画布增删改移、联动依赖阻断、多页原地编辑、实时字段显隐与 409 乐观锁冲突处理。
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import {
  api,
  ApiHttpError,
  type ConversationMessageRecord,
  type ConversationRecord,
  type DashboardRecord,
  type DashboardShareRecord,
  type DashboardVersionRecord,
  type PlatformAgentRecord,
  type PlatformDatasetRecord,
} from '@/api/client'
import {
  analyzeDatasetChange,
  createDefaultNode,
  createSampleDataAdapter,
  findNodeDependents,
  SAMPLE_DASHBOARD_SCHEMA,
  SAMPLE_DATASET_DESCRIPTOR,
  SAMPLE_DATASET_ID,
  validateDashboardSchema,
  type DashboardDataAdapter,
  type DashboardNode,
  type DashboardNodeType,
  type DashboardPage,
  type DashboardSchema,
  type DatasetDescriptor,
} from '@/protocol'
import { createApiDataAdapter } from '@/renderer'
import { useThemeStore, type ThemeAccent, type ThemeAppearance, type ThemeSnapshot } from './theme'

interface HistoryEntry {
  schema: DashboardSchema
  activePageId: string
  theme: ThemeSnapshot
  themeChangedByAi: boolean
  manualTickAtPush: number
}

export interface ConflictInfo {
  message: string
  currentRevision: number
}

function deepClone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function uid(prefix: string): string {
  return `${prefix}-${Math.random().toString(36).slice(2, 8)}`
}

/** 演示态免登录本地离线看板增量规划（与后端离线规则保持同口径）。 */
function runDemoOfflinePlan(
  schema: DashboardSchema,
  activePageId: string,
  question: string,
): {
  schema: DashboardSchema | null
  summary: string
  clarify: string | null
  themeAction: { accent?: ThemeAccent; appearance?: ThemeAppearance } | null
} {
  const q = question.trim()
  const next = deepClone(schema)
  const page = next.pages.find((p) => p.id === activePageId) ?? next.pages[0]
  const changes: string[] = []
  let themeAction: { accent?: ThemeAccent; appearance?: ThemeAppearance } | null = null

  if (/深色|暗黑|夜间/.test(q)) {
    themeAction = { ...(themeAction ?? {}), appearance: 'dark' }
    changes.push('已切换为深色外观')
  } else if (/浅色|亮色|日间/.test(q)) {
    themeAction = { ...(themeAction ?? {}), appearance: 'light' }
    changes.push('已切换为浅色外观')
  }
  if (/商务蓝|蓝色/.test(q)) {
    themeAction = { ...(themeAction ?? {}), accent: 'blue' }
    changes.push('已切换主题色系为商务蓝')
  } else if (/翡翠青|绿色|青色/.test(q)) {
    themeAction = { ...(themeAction ?? {}), accent: 'emerald' }
    changes.push('已切换主题色系为翡翠青')
  } else if (/琥珀橙|橙色/.test(q)) {
    themeAction = { ...(themeAction ?? {}), accent: 'amber' }
    changes.push('已切换主题色系为琥珀橙')
  } else if (/星云紫|紫色/.test(q)) {
    themeAction = { ...(themeAction ?? {}), accent: 'violet' }
    changes.push('已切换主题色系为星云紫')
  }

  const titleMatch = q.match(/标题(?:改为|改成|设为|换成)[：:\s「"']?([^」"'，。\n]+)/)
  if (titleMatch?.[1]?.trim()) {
    const newTitle = titleMatch[1].trim()
    next.title = newTitle
    const heading = page.nodes.find((n) => n.type === 'heading')
    if (heading && heading.type === 'heading') heading.props.text = newTitle
    changes.push(`已将标题更新为「${newTitle}」`)
  }

  if (q.includes('加粗')) {
    const tbl = page.nodes.find((n) => n.type === 'data-table')
    if (tbl && tbl.type === 'data-table') {
      const target =
        tbl.props.columns.find((c) => q.includes(c.field)) ??
        tbl.props.columns.find((c) => c.field === '金额') ??
        tbl.props.columns[tbl.props.columns.length - 1]
      if (target) {
        target.bold = true
        changes.push(`已加粗明细表「${target.field}」列`)
      }
    }
  }

  if (/搜索框|关键词|客户搜索/.test(q)) {
    const field = SAMPLE_DATASET_DESCRIPTOR.allowedColumns.find((c) => q.includes(c)) || '客户'
    const insertAt = page.nodes[0]?.type === 'heading' ? 1 : 0
    page.nodes.splice(insertAt, 0, {
      id: uid('search'),
      type: 'search-input',
      title: `${field}搜索`,
      span: 4,
      props: {
        field,
        label: `${field}搜索`,
        placeholder: `输入${field}关键词`,
        operator: 'contains',
      },
    })
    changes.push(`已向画布插入「${field}搜索」组件`)
  }

  if (/柱状图|条形图/.test(q)) {
    const dim =
      SAMPLE_DATASET_DESCRIPTOR.allowedColumns.find((c) => q.includes(c) && c !== '金额') || '地区'
    page.nodes.push({
      id: uid('bar'),
      type: 'bar-chart',
      title: `${dim}销售额对比`,
      span: 6,
      props: {
        dimension: dim,
        metric: { op: 'sum', field: '金额', label: '销售额', decimals: 2 },
        sortDirection: 'desc',
        limit: 12,
        horizontal: q.includes('条形'),
      },
    })
    changes.push(`已新增按「${dim}」统计的柱状图`)
  } else if (/折线图|趋势图/.test(q)) {
    const dim = q.includes('地区') ? '地区' : '月份'
    page.nodes.push({
      id: uid('line'),
      type: 'line-chart',
      title: `${dim}销售趋势`,
      span: 8,
      props: {
        dimension: dim,
        metric: { op: 'sum', field: '金额', label: '销售额', decimals: 2 },
        sortDirection: 'asc',
        limit: 12,
        smooth: true,
        area: true,
      },
    })
    changes.push(`已新增按「${dim}」统计的折线图`)
  } else if (/环形图|饼图|占比/.test(q)) {
    const dim = q.includes('渠道') ? '渠道' : '地区'
    page.nodes.push({
      id: uid('pie'),
      type: 'pie-chart',
      title: `${dim}占比`,
      span: 4,
      props: {
        dimension: dim,
        metric: { op: 'sum', field: '金额', label: '销售额', decimals: 2 },
        donut: true,
        limit: 8,
      },
    })
    changes.push(`已新增按「${dim}」统计的环形占比图`)
  }

  if (/新建页|新增页|加一页/.test(q)) {
    const name = `分析页 ${next.pages.length + 1}`
    next.pages.push({
      id: uid('page'),
      name,
      columns: 12,
      nodes: [
        {
          id: uid('head'),
          type: 'heading',
          title: '页标题',
          span: 12,
          props: { level: 'h2', text: name, subtitle: '可继续对话或拖入左侧组件', align: 'left' },
        },
      ],
    })
    changes.push(`已新增页面「${name}」`)
  }

  if (changes.length === 0) {
    return {
      schema: null,
      summary: '',
      clarify: `演示模式暂未识别该指令，可尝试「加粗金额列」「增加客户搜索框」「新增按地区柱状图」「切换深色商务蓝主题」或「新建一页」。可用字段：${SAMPLE_DATASET_DESCRIPTOR.allowedColumns.join('、')}`,
      themeAction: null,
    }
  }

  return { schema: next, summary: `${changes.join('；')}。`, clarify: null, themeAction }
}

export const useDashboardEditorStore = defineStore('dashboard-editor', () => {
  const dashboardId = ref<string>('demo')
  const isDemo = computed(() => dashboardId.value === 'demo')
  const title = ref('2026 年度销售经营看板')
  const revision = ref(1)
  const publishStatus = ref<DashboardRecord['publishStatus']>('unpublished')
  const schema = ref<DashboardSchema>(deepClone(SAMPLE_DASHBOARD_SCHEMA))
  const activePageId = ref<string>(SAMPLE_DASHBOARD_SCHEMA.pages[0].id)
  const selectedNodeId = ref<string | null>(null)

  const loading = ref(false)
  const saving = ref(false)
  const publishing = ref(false)
  const dirty = ref(false)
  const errorMessage = ref('')
  const statusTip = ref('')
  const conflict = ref<ConflictInfo | null>(null)
  const versions = ref<DashboardVersionRecord[]>([])
  const shares = ref<DashboardShareRecord[]>([])

  // 数据集与智能体上下文
  const datasets = ref<PlatformDatasetRecord[]>([])
  const agents = ref<PlatformAgentRecord[]>([])
  const selectedAgentId = ref<string>('')

  // 多段对话状态
  const conversations = ref<ConversationRecord[]>([])
  const activeConversationId = ref<string>('')
  const messages = ref<ConversationMessageRecord[]>([])
  const chatSending = ref(false)

  // 共享撤销 / 重做栈
  const undoStack = ref<HistoryEntry[]>([])
  const redoStack = ref<HistoryEntry[]>([])

  const canUndo = computed(() => undoStack.value.length > 0)
  const canRedo = computed(() => redoStack.value.length > 0)

  const currentPage = computed<DashboardPage | null>(
    () =>
      schema.value.pages.find((p) => p.id === activePageId.value) ?? schema.value.pages[0] ?? null,
  )

  const selectedNode = computed<DashboardNode | null>(() => {
    if (!selectedNodeId.value || !currentPage.value) return null
    return currentPage.value.nodes.find((n) => n.id === selectedNodeId.value) ?? null
  })

  const datasetsDescriptorMap = computed<Record<string, DatasetDescriptor>>(() => {
    const map: Record<string, DatasetDescriptor> = {
      [SAMPLE_DATASET_ID]: SAMPLE_DATASET_DESCRIPTOR,
    }
    for (const ds of datasets.value) {
      map[ds.id] = {
        id: ds.id,
        name: ds.name,
        isActive: ds.isActive,
        allowedColumns: ds.allowedColumns,
        schema: ds.schema,
      }
    }
    return map
  })

  const activeDatasetDescriptor = computed<DatasetDescriptor | null>(() => {
    const dsId = schema.value.defaultDatasetId
    if (!dsId) return null
    return datasetsDescriptorMap.value[dsId] ?? null
  })

  const dataAdapter = computed<DashboardDataAdapter>(() => {
    if (isDemo.value || schema.value.defaultDatasetId === SAMPLE_DATASET_ID) {
      return createSampleDataAdapter()
    }
    return createApiDataAdapter()
  })

  const validation = computed(() =>
    validateDashboardSchema(schema.value, datasetsDescriptorMap.value),
  )

  function pushHistory(themeChangedByAi = false) {
    const themeStore = useThemeStore()
    undoStack.value.push({
      schema: deepClone(schema.value),
      activePageId: activePageId.value,
      theme: themeStore.captureSnapshot(),
      themeChangedByAi,
      manualTickAtPush: themeStore.manualChangeTick,
    })
    if (undoStack.value.length > 50) undoStack.value.shift()
    redoStack.value = []
  }

  function undo() {
    const prev = undoStack.value.pop()
    if (!prev) return
    const themeStore = useThemeStore()
    redoStack.value.push({
      schema: deepClone(schema.value),
      activePageId: activePageId.value,
      theme: themeStore.captureSnapshot(),
      themeChangedByAi: prev.themeChangedByAi,
      manualTickAtPush: themeStore.manualChangeTick,
    })
    schema.value = prev.schema
    title.value = prev.schema.title
    activePageId.value = prev.activePageId
    // 仅当由对话变更主题且之后用户未手动切换主题时回退主题
    if (prev.themeChangedByAi && themeStore.manualChangeTick === prev.manualTickAtPush) {
      themeStore.restoreSnapshot(prev.theme)
    }
    dirty.value = true
  }

  function redo() {
    const next = redoStack.value.pop()
    if (!next) return
    const themeStore = useThemeStore()
    undoStack.value.push({
      schema: deepClone(schema.value),
      activePageId: activePageId.value,
      theme: themeStore.captureSnapshot(),
      themeChangedByAi: next.themeChangedByAi,
      manualTickAtPush: themeStore.manualChangeTick,
    })
    schema.value = next.schema
    title.value = next.schema.title
    activePageId.value = next.activePageId
    dirty.value = true
  }

  /** 加载指定看板（`demo` 或真实看板 ID）与关联资源、会话。 */
  async function loadDashboard(id: string, initialPrompt = '') {
    dashboardId.value = id
    loading.value = true
    errorMessage.value = ''
    statusTip.value = ''
    conflict.value = null
    undoStack.value = []
    redoStack.value = []
    selectedNodeId.value = null
    dirty.value = false

    try {
      if (id === 'demo') {
        schema.value = deepClone(SAMPLE_DASHBOARD_SCHEMA)
        title.value = schema.value.title
        revision.value = 1
        publishStatus.value = 'unpublished'
        activePageId.value = schema.value.pages[0].id
        conversations.value = [
          {
            id: 'demo-conv-1',
            dashboardId: 'demo',
            title: '销售看板探索对话',
            agentId: null,
            createdAt: new Date().toISOString(),
            updatedAt: new Date().toISOString(),
          },
        ]
        activeConversationId.value = 'demo-conv-1'
        messages.value = [
          {
            id: 'demo-welcome',
            conversationId: 'demo-conv-1',
            role: 'assistant',
            content:
              '已载入「2026 年度销售经营看板」内置多页示例（96 条合成订单）。你可以直接拖拽画布组件、调整 3~12 列宽，或输入自然语言指令（如「加粗金额列」「增加客户搜索框」「新增按地区柱状图」「切换深色商务蓝主题」）。',
            appliedRevision: null,
            createdAt: new Date().toISOString(),
          },
        ]
      } else {
        const [dash, dsList, agentList, convList, verList, shareList] = await Promise.all([
          api.getDashboard(id),
          api.listDatasets().catch(() => [] as PlatformDatasetRecord[]),
          api.listPlatformAgents().catch(() => [] as PlatformAgentRecord[]),
          api.listConversations(id).catch(() => [] as ConversationRecord[]),
          api.listDashboardVersions(id).catch(() => [] as DashboardVersionRecord[]),
          api.listShares().catch(() => [] as DashboardShareRecord[]),
        ])
        datasets.value = dsList
        agents.value = agentList
        versions.value = verList
        shares.value = shareList.filter((s) => s.dashboardId === id)
        if (!selectedAgentId.value && agentList.length > 0) {
          selectedAgentId.value = agentList[0].id
        }
        title.value = dash.title
        revision.value = dash.revision
        publishStatus.value = dash.publishStatus
        schema.value =
          dash.schema && dash.schema.pages?.length
            ? deepClone(dash.schema)
            : {
                protocolVersion: '1.0',
                title: dash.title,
                defaultDatasetId: dsList[0]?.id ?? null,
                fixedFilters: [],
                pages: [{ id: 'page-1', name: '总览', columns: 12, nodes: [] }],
              }
        activePageId.value = schema.value.pages[0]?.id ?? 'page-1'
        conversations.value = convList
        if (convList.length > 0) {
          await selectConversation(convList[0].id)
        } else {
          await createNewConversation()
        }
      }

      if (initialPrompt.trim()) {
        await sendChat(initialPrompt.trim())
      }
    } catch (err) {
      errorMessage.value = err instanceof Error ? err.message : '加载看板失败'
    } finally {
      loading.value = false
    }
  }

  async function selectConversation(convId: string) {
    activeConversationId.value = convId
    if (isDemo.value) return
    try {
      messages.value = await api.listMessages(convId)
    } catch (err) {
      errorMessage.value = err instanceof Error ? err.message : '读取会话历史失败'
    }
  }

  async function createNewConversation() {
    if (isDemo.value) {
      const conv: ConversationRecord = {
        id: uid('demo-conv'),
        dashboardId: 'demo',
        title: '新对话',
        agentId: null,
        createdAt: new Date().toISOString(),
        updatedAt: new Date().toISOString(),
      }
      conversations.value = [conv, ...conversations.value]
      activeConversationId.value = conv.id
      messages.value = []
      return
    }
    const conv = await api.createConversation(dashboardId.value, {
      title: '新对话',
      agentId: selectedAgentId.value || null,
    })
    conversations.value = [conv, ...conversations.value]
    activeConversationId.value = conv.id
    messages.value = []
  }

  async function renameConversation(convId: string, nextTitle: string) {
    const clean = nextTitle.trim()
    if (!clean) return
    if (isDemo.value) {
      const target = conversations.value.find((c) => c.id === convId)
      if (target) target.title = clean
      return
    }
    const updated = await api.renameConversation(convId, clean)
    conversations.value = conversations.value.map((c) => (c.id === convId ? updated : c))
  }

  async function deleteConversation(convId: string) {
    if (!isDemo.value) {
      await api.deleteConversation(convId)
    }
    conversations.value = conversations.value.filter((c) => c.id !== convId)
    if (activeConversationId.value === convId) {
      if (conversations.value.length > 0) {
        await selectConversation(conversations.value[0].id)
      } else {
        await createNewConversation()
      }
    }
  }

  /** 发送自然语言指令，增量更新草稿并纳入共享撤销栈；模型失败不回退离线。 */
  async function sendChat(content: string) {
    const text = content.trim()
    if (!text || chatSending.value) return
    chatSending.value = true
    errorMessage.value = ''

    const themeStore = useThemeStore()
    try {
      if (isDemo.value) {
        const now = new Date().toISOString()
        const userMsg: ConversationMessageRecord = {
          id: uid('u'),
          conversationId: activeConversationId.value,
          role: 'user',
          content: text,
          appliedRevision: null,
          createdAt: now,
        }
        messages.value = [...messages.value, userMsg]
        const activeConv = conversations.value.find((c) => c.id === activeConversationId.value)
        if (activeConv && activeConv.title === '新对话') {
          activeConv.title = text.slice(0, 18) + (text.length > 18 ? '…' : '')
        }
        const res = runDemoOfflinePlan(schema.value, activePageId.value, text)
        if (res.schema) {
          pushHistory(Boolean(res.themeAction))
          schema.value = res.schema
          title.value = res.schema.title
          if (!schema.value.pages.some((p) => p.id === activePageId.value)) {
            activePageId.value = schema.value.pages[0].id
          }
          if (res.themeAction) {
            if (res.themeAction.accent)
              themeStore.setAccent(res.themeAction.accent, { manual: false })
            if (res.themeAction.appearance)
              themeStore.setAppearance(res.themeAction.appearance, { manual: false })
          }
          dirty.value = true
        }
        messages.value = [
          ...messages.value,
          {
            id: uid('a'),
            conversationId: activeConversationId.value,
            role: 'assistant',
            content: res.clarify || res.summary,
            appliedRevision: null,
            createdAt: new Date().toISOString(),
          },
        ]
        return
      }

      if (!activeConversationId.value) {
        await createNewConversation()
      }
      const res = await api.sendMessage(activeConversationId.value, {
        content: text,
        activePageId: activePageId.value,
        agentId: selectedAgentId.value || null,
        currentSchema: schema.value,
        applyToDraft: false,
      })
      conversations.value = conversations.value.map((c) =>
        c.id === res.conversation.id ? res.conversation : c,
      )
      messages.value = [...messages.value, res.userMessage, res.assistantMessage]
      if (res.schema) {
        pushHistory(Boolean(res.themeAction))
        schema.value = res.schema
        title.value = res.schema.title
        if (!schema.value.pages.some((p) => p.id === activePageId.value)) {
          activePageId.value = schema.value.pages[0].id
        }
        if (res.themeAction) {
          if (res.themeAction.accent)
            themeStore.setAccent(res.themeAction.accent, { manual: false })
          if (res.themeAction.appearance)
            themeStore.setAppearance(res.themeAction.appearance, { manual: false })
        }
        dirty.value = true
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : '指令执行失败，请重试或切换智能体'
      errorMessage.value = msg
      messages.value = [
        ...messages.value,
        {
          id: uid('err'),
          conversationId: activeConversationId.value,
          role: 'error',
          content: msg,
          appliedRevision: null,
          createdAt: new Date().toISOString(),
        },
      ]
    } finally {
      chatSending.value = false
    }
  }

  /** 保存草稿（携带乐观锁 expectedRevision，冲突返回 409 且保留本地修改）。 */
  async function saveDraft() {
    if (saving.value) return false
    if (isDemo.value) {
      dirty.value = false
      statusTip.value = '示例看板修改已保存在当前会话（登录后可持久化到个人空间）'
      return true
    }
    saving.value = true
    errorMessage.value = ''
    conflict.value = null
    try {
      const themeStore = useThemeStore()
      const updated = await api.updateDashboard(dashboardId.value, {
        title: title.value.trim() || schema.value.title,
        schema: { ...schema.value, title: title.value.trim() || schema.value.title },
        expectedRevision: revision.value,
        themeAccent: themeStore.accent,
        themeAppearance: themeStore.appearance,
      })
      revision.value = updated.revision
      publishStatus.value = updated.publishStatus
      dirty.value = false
      statusTip.value = `已保存草稿（修订号 v${updated.revision}）`
      return true
    } catch (err) {
      if (err instanceof ApiHttpError && err.status === 409) {
        const detail = err.detail as { message?: string; currentRevision?: number } | undefined
        conflict.value = {
          message: detail?.message || '看板已在其他窗口保存新版本，已保留你的本地修改',
          currentRevision: detail?.currentRevision ?? revision.value + 1,
        }
        return false
      }
      errorMessage.value = err instanceof Error ? err.message : '保存失败'
      return false
    } finally {
      saving.value = false
    }
  }

  async function refreshVersionsAndShares() {
    if (isDemo.value) return
    const [verList, shareList] = await Promise.all([
      api.listDashboardVersions(dashboardId.value).catch(() => [] as DashboardVersionRecord[]),
      api.listShares().catch(() => [] as DashboardShareRecord[]),
    ])
    versions.value = verList
    shares.value = shareList.filter((s) => s.dashboardId === dashboardId.value)
  }

  /**
   * 发布当前看板为不可变版本，锁定当前色系与已解析深浅外观；有空页时由服务端与前端双端阻断。
   */
  async function publishCurrent() {
    if (isDemo.value) {
      errorMessage.value = '示例看板仅用于本地体验，请登录后创建个人看板再发布与分享'
      return null
    }
    if (validation.value.emptyPageIds.length > 0) {
      errorMessage.value = '存在空白页面，请先添加组件或删除空页后再发布'
      return null
    }
    if (dirty.value) {
      const saved = await saveDraft()
      if (!saved) return null
    }
    publishing.value = true
    errorMessage.value = ''
    try {
      const themeStore = useThemeStore()
      const res = await api.publishDashboard(dashboardId.value, {
        accent: themeStore.accent,
        resolvedMode: themeStore.resolvedMode,
      })
      publishStatus.value = 'published'
      statusTip.value = `已发布不可变版本 v${res.version.versionNumber}（锁定 ${res.version.publishedAccent}/${res.version.publishedMode} 主题）`
      await refreshVersionsAndShares()
      return res.version
    } catch (err) {
      errorMessage.value = err instanceof Error ? err.message : '发布失败'
      return null
    } finally {
      publishing.value = false
    }
  }

  /** 从历史不可变版本恢复为新草稿（不覆写原已发布版，不改动个人主题偏好）。 */
  async function restoreVersion(versionId: string) {
    if (isDemo.value) return false
    errorMessage.value = ''
    try {
      const res = await api.restoreDashboardVersion(dashboardId.value, versionId)
      pushHistory(false)
      schema.value = deepClone(res.schema)
      title.value = res.title
      revision.value = res.revision
      activePageId.value = schema.value.pages[0]?.id ?? 'page-1'
      selectedNodeId.value = null
      dirty.value = false
      if (versions.value.length > 0 && res.publishedVersionId) {
        publishStatus.value = 'published_with_draft'
      }
      statusTip.value = `已将历史版本 v${res.restoredFromVersion} 恢复到当前草稿（修订号 v${res.revision}），原已发布版本未受影响`
      return true
    } catch (err) {
      errorMessage.value = err instanceof Error ? err.message : '恢复历史版本失败'
      return false
    }
  }

  /** 基于指定已发布版本创建冻结快照只读分享链接。 */
  async function createShareLink(options: {
    versionId?: string
    password?: string
    expiresInDays?: number | null
  }) {
    if (isDemo.value) {
      errorMessage.value = '示例模式不支持创建外部分享链接，请登录后使用'
      return null
    }
    errorMessage.value = ''
    try {
      const created = await api.createDashboardShare(dashboardId.value, options)
      await refreshVersionsAndShares()
      statusTip.value = `已创建 v${created.versionNumber} 只读快照分享链接`
      return created
    } catch (err) {
      errorMessage.value = err instanceof Error ? err.message : '创建分享链接失败'
      return null
    }
  }

  async function revokeShareLink(shareId: string) {
    try {
      await api.revokeShare(shareId)
      await refreshVersionsAndShares()
      statusTip.value = '已关闭分享链接'
    } catch (err) {
      errorMessage.value = err instanceof Error ? err.message : '关闭分享失败'
    }
  }

  /** 冲突兜底：将当前本地草稿另存为一份全新的独立看板，不丢失任何修改。 */
  async function saveAsCopy() {
    if (isDemo.value) return null
    const themeStore = useThemeStore()
    const copyTitle = `${title.value.trim() || '未命名看板'}（副本）`
    const created = await api.createDashboard({
      title: copyTitle,
      schema: { ...schema.value, title: copyTitle },
      themeAccent: themeStore.accent,
      themeAppearance: themeStore.appearance,
    })
    conflict.value = null
    dirty.value = false
    return created
  }

  // -------- 画布与组件操作 --------
  function setDashboardTitle(nextTitle: string) {
    const clean = nextTitle.trim()
    if (!clean || clean === title.value) return
    pushHistory()
    title.value = clean
    schema.value.title = clean
    dirty.value = true
  }

  function addNode(type: DashboardNodeType, insertIndex?: number) {
    if (!currentPage.value) return null
    pushHistory()
    const ds = activeDatasetDescriptor.value
    const dim = ds?.schema.find((c) => c.type !== 'number')?.name ?? ds?.allowedColumns[0] ?? '地区'
    const num = ds?.schema.find((c) => c.type === 'number')?.name ?? ds?.allowedColumns[1] ?? '金额'
    const node = createDefaultNode(type, uid(type.replace('-', '')), {
      dimensionField: dim,
      numericField: num,
      allFields: ds?.allowedColumns,
    })
    if (
      typeof insertIndex === 'number' &&
      insertIndex >= 0 &&
      insertIndex <= currentPage.value.nodes.length
    ) {
      currentPage.value.nodes.splice(
        insertAtClamp(insertIndex, currentPage.value.nodes.length),
        0,
        node,
      )
    } else {
      currentPage.value.nodes.push(node)
    }
    selectedNodeId.value = node.id
    dirty.value = true
    return node
  }

  function insertAtClamp(idx: number, len: number) {
    return Math.max(0, Math.min(len, idx))
  }

  function moveNode(fromIdx: number, toIdx: number) {
    if (!currentPage.value || fromIdx === toIdx) return
    const list = currentPage.value.nodes
    if (fromIdx < 0 || fromIdx >= list.length || toIdx < 0 || toIdx >= list.length) return
    pushHistory()
    const [item] = list.splice(fromIdx, 1)
    list.splice(toIdx, 0, item)
    dirty.value = true
  }

  function stepNode(nodeId: string, delta: -1 | 1) {
    if (!currentPage.value) return
    const idx = currentPage.value.nodes.findIndex((n) => n.id === nodeId)
    if (idx < 0) return
    moveNode(idx, idx + delta)
  }

  function duplicateNode(nodeId: string) {
    if (!currentPage.value) return
    const idx = currentPage.value.nodes.findIndex((n) => n.id === nodeId)
    if (idx < 0) return
    pushHistory()
    const cloned = deepClone(currentPage.value.nodes[idx])
    cloned.id = uid(cloned.type.replace('-', ''))
    cloned.title = cloned.title ? `${cloned.title} 副本` : ''
    currentPage.value.nodes.splice(idx + 1, 0, cloned)
    selectedNodeId.value = cloned.id
    dirty.value = true
  }

  /**
   * 删除组件前执行联动依赖检查；若仍被其他组件显式引用则阻断并返回受影响组件列表。
   */
  function removeNode(nodeId: string): { removed: boolean; dependents: DashboardNode[] } {
    if (!currentPage.value) return { removed: false, dependents: [] }
    const deps = findNodeDependents(schema.value, currentPage.value.id, nodeId)
    if (deps.length > 0) {
      return { removed: false, dependents: deps }
    }
    const idx = currentPage.value.nodes.findIndex((n) => n.id === nodeId)
    if (idx < 0) return { removed: false, dependents: [] }
    pushHistory()
    currentPage.value.nodes.splice(idx, 1)
    if (selectedNodeId.value === nodeId) selectedNodeId.value = null
    dirty.value = true
    return { removed: true, dependents: [] }
  }

  function updateNodeSpan(nodeId: string, span: number) {
    if (!currentPage.value) return
    const node = currentPage.value.nodes.find((n) => n.id === nodeId)
    if (!node) return
    const clamped = Math.max(3, Math.min(12, Math.round(span)))
    if (node.span === clamped) return
    pushHistory()
    node.span = clamped
    dirty.value = true
  }

  function mutateNode(nodeId: string, mutator: (node: DashboardNode) => void) {
    if (!currentPage.value) return
    const node = currentPage.value.nodes.find((n) => n.id === nodeId)
    if (!node) return
    pushHistory()
    mutator(node)
    dirty.value = true
  }

  // -------- 多页页签操作 --------
  function addPage(): DashboardPage {
    pushHistory()
    const names = new Set(schema.value.pages.map((p) => p.name))
    let idx = schema.value.pages.length + 1
    let name = `页面 ${idx}`
    while (names.has(name)) {
      idx += 1
      name = `页面 ${idx}`
    }
    const page: DashboardPage = { id: uid('page'), name, columns: 12, nodes: [] }
    schema.value.pages.push(page)
    activePageId.value = page.id
    selectedNodeId.value = null
    dirty.value = true
    return page
  }

  function renamePage(pageId: string, nextName: string): string | null {
    const clean = nextName.trim()
    if (!clean) return '页面名称不能为空'
    if (schema.value.pages.some((p) => p.id !== pageId && p.name === clean)) {
      return `页面名称「${clean}」已存在，请换一个名称`
    }
    const target = schema.value.pages.find((p) => p.id === pageId)
    if (!target || target.name === clean) return null
    pushHistory()
    target.name = clean
    dirty.value = true
    return null
  }

  function duplicatePage(pageId: string) {
    const idx = schema.value.pages.findIndex((p) => p.id === pageId)
    if (idx < 0) return
    pushHistory()
    const cloned = deepClone(schema.value.pages[idx])
    cloned.id = uid('page')
    const names = new Set(schema.value.pages.map((p) => p.name))
    let candidate = `${cloned.name} 副本`
    let seq = 2
    while (names.has(candidate)) {
      candidate = `${cloned.name} 副本 ${seq++}`
    }
    cloned.name = candidate
    cloned.nodes = cloned.nodes.map((n) => ({ ...n, id: uid(n.type.replace('-', '')) }))
    schema.value.pages.splice(idx + 1, 0, cloned)
    activePageId.value = cloned.id
    selectedNodeId.value = null
    dirty.value = true
  }

  function movePage(pageId: string, delta: -1 | 1) {
    const idx = schema.value.pages.findIndex((p) => p.id === pageId)
    const nextIdx = idx + delta
    if (idx < 0 || nextIdx < 0 || nextIdx >= schema.value.pages.length) return
    pushHistory()
    const [item] = schema.value.pages.splice(idx, 1)
    schema.value.pages.splice(nextIdx, 0, item)
    dirty.value = true
  }

  function deletePage(pageId: string): boolean {
    if (schema.value.pages.length <= 1) return false
    const idx = schema.value.pages.findIndex((p) => p.id === pageId)
    if (idx < 0) return false
    pushHistory()
    schema.value.pages.splice(idx, 1)
    if (activePageId.value === pageId) {
      activePageId.value = schema.value.pages[Math.max(0, idx - 1)].id
    }
    selectedNodeId.value = null
    dirty.value = true
    return true
  }

  // -------- 实时字段显隐联动 --------
  function isFieldVisibleInTable(field: string): boolean {
    const tbl = currentPage.value?.nodes.find((n) => n.type === 'data-table')
    if (!tbl || tbl.type !== 'data-table') return false
    return tbl.props.columns.some((c) => c.field === field)
  }

  function toggleTableField(field: string) {
    if (!currentPage.value) return
    const tbl = currentPage.value.nodes.find((n) => n.type === 'data-table')
    if (!tbl || tbl.type !== 'data-table') return
    const exists = tbl.props.columns.some((c) => c.field === field)
    if (exists && tbl.props.columns.length <= 1) return
    pushHistory()
    if (exists) {
      tbl.props.columns = tbl.props.columns.filter((c) => c.field !== field)
    } else {
      tbl.props.columns.push({ field, label: field, align: 'left' })
    }
    dirty.value = true
  }

  function isFieldInFilterBar(field: string): boolean {
    const fbar = currentPage.value?.nodes.find((n) => n.type === 'filter-bar')
    if (!fbar || fbar.type !== 'filter-bar') return false
    return fbar.props.items.some((it) => it.field === field)
  }

  function toggleFilterField(field: string) {
    if (!currentPage.value) return
    const fbar = currentPage.value.nodes.find((n) => n.type === 'filter-bar')
    if (!fbar || fbar.type !== 'filter-bar') return
    pushHistory()
    const exists = fbar.props.items.some((it) => it.field === field)
    if (exists) {
      fbar.props.items = fbar.props.items.filter((it) => it.field !== field)
    } else {
      const colMeta = activeDatasetDescriptor.value?.schema.find((c) => c.name === field)
      fbar.props.items.push({
        id: uid('fi'),
        field,
        label: field,
        control: colMeta?.enumHint ? 'select' : 'input',
        operator: colMeta?.enumHint ? 'eq' : 'contains',
        placeholder: colMeta?.enumHint ? `全部${field}` : `搜索${field}`,
      })
    }
    dirty.value = true
  }

  // -------- 更换数据集影响分析 --------
  function previewDatasetChange(nextDsId: string) {
    const nextDesc = datasetsDescriptorMap.value[nextDsId]
    if (!nextDesc) return { invalidFields: [], affectedNodeIds: [] }
    return analyzeDatasetChange(schema.value, nextDesc)
  }

  function applyDatasetChange(nextDsId: string) {
    pushHistory()
    schema.value.defaultDatasetId = nextDsId
    dirty.value = true
  }

  return {
    dashboardId,
    isDemo,
    title,
    revision,
    publishStatus,
    schema,
    activePageId,
    selectedNodeId,
    loading,
    saving,
    publishing,
    dirty,
    errorMessage,
    statusTip,
    conflict,
    versions,
    shares,
    datasets,
    agents,
    selectedAgentId,
    conversations,
    activeConversationId,
    messages,
    chatSending,
    canUndo,
    canRedo,
    currentPage,
    selectedNode,
    datasetsDescriptorMap,
    activeDatasetDescriptor,
    dataAdapter,
    validation,
    loadDashboard,
    selectConversation,
    createNewConversation,
    renameConversation,
    deleteConversation,
    sendChat,
    saveDraft,
    saveAsCopy,
    refreshVersionsAndShares,
    publishCurrent,
    restoreVersion,
    createShareLink,
    revokeShareLink,
    undo,
    redo,
    setDashboardTitle,
    addNode,
    moveNode,
    stepNode,
    duplicateNode,
    removeNode,
    updateNodeSpan,
    mutateNode,
    addPage,
    renamePage,
    duplicatePage,
    movePage,
    deletePage,
    isFieldVisibleInTable,
    toggleTableField,
    isFieldInFilterBar,
    toggleFilterField,
    previewDatasetChange,
    applyDatasetChange,
  }
})
