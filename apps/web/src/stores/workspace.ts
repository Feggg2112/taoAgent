/** 工作台核心状态仓库，协调 Web Worker 表格解析/查询、对话规划、撤销栈与正式展示模式。 */
import { defineStore } from 'pinia'
import { computed, ref, shallowRef } from 'vue'
import { api } from '@/api/client'
import type {
  ChatMessage,
  FieldMeta,
  FilterSpec,
  PageSpec,
  ReportSummary,
  ScalarValue,
  SortSpec,
} from '@/types/spec'
import { useConfigStore } from './config'
import { useThemeStore, type ThemeSnapshot } from './theme'

/** 撤销栈条目：同时记录页面规范与可选的主题切换快照（支持保留用户最新手动主题偏好）。 */
interface UndoEntry {
  spec: PageSpec
  themeSnapshot: ThemeSnapshot | null
  manualTickAtPush: number
}

/** 文件上传区域的展示状态。 */
export type DropState = 'idle' | 'loading' | 'loaded' | 'error'

/** 根据页面规范提取初始排序规则（报表优先采用 report.orderBy 或首个指标）。 */
function initialOrderFor(spec: PageSpec | null): SortSpec[] {
  if (!spec) return []
  const r = spec.report
  if (r) {
    return [{ field: r.orderBy || r.metrics[0].label, direction: r.direction }]
  }
  return spec.sort.map((s) => ({ ...s }))
}

/** 维护工作台的数据源、当前 PageSpec、查询结果切片与对话历史。 */
export const useWorkspaceStore = defineStore('workspace', () => {
  const config = useConfigStore()
  const theme = useThemeStore()

  const selectedAgentId = ref('')
  const dropState = ref<DropState>('idle')
  const fileName = ref('')
  const hint = ref('支持 .xlsx 和 .csv')
  const sheets = ref<string[]>([])
  const currentSheet = ref('')

  const fields = ref<FieldMeta[]>([])
  const spec = ref<PageSpec | null>(null)
  const undoStack = ref<UndoEntry[]>([])
  const conditions = ref<FilterSpec[]>([])
  const sort = ref<SortSpec[]>([])
  const page = ref(1)
  // 使用 shallowRef 避免 Vue 对大体积行数据做深度响应式代理
  const rows = shallowRef<Array<Array<ScalarValue | null>>>([])
  const total = ref(0)
  const dropdownOptions = ref<Record<string, ScalarValue[]>>({})
  const summary = ref<ReportSummary | null>(null)

  const messages = ref<ChatMessage[]>([])
  const busy = ref(false)
  const formal = ref(false)
  // 递增通知 SearchForm 清空内部输入框草稿
  const searchResetTick = ref(0)

  let worker: Worker | null = null
  // generation 用于丢弃切换文件/工作表/智能体前的在途规划响应
  let generation = 0
  // seq 用于丢弃过期的 Worker 查询结果
  let seq = 0
  let msgSeq = 0

  const currentAgent = computed(
    () => config.agents.find((a) => a.id === selectedAgentId.value) ?? null,
  )

  /** 顶部/底部展示的当前运行模型名称，未匹配到模型时显示“离线演示”。 */
  const modeLabel = computed(() => {
    if (config.loadError) return '配置加载失败'
    if (!config.loaded) return '加载中…'
    const id = currentAgent.value?.modelId
    const model = config.models.find((m) => (id ? m.id === id : m.isDefault))
    return model ? model.name : '离线演示'
  })

  const canUndo = computed(() => !busy.value && undoStack.value.length > 0)
  const canOperatePreview = computed(() => Boolean(spec.value) && !busy.value)
  const showSuggest = computed(() => Boolean(spec.value) && Boolean(currentAgent.value))

  /** 追加一条对话消息并返回其唯一 ID。 */
  function pushMessage(content: string, role: ChatMessage['role'] = 'assistant'): number {
    const id = ++msgSeq
    messages.value = [...messages.value, { id, role, content }]
    return id
  }

  function removeMessage(id: number) {
    messages.value = messages.value.filter((m) => m.id !== id)
  }

  /** 向解析 Worker 发送查询请求，合并固定过滤与搜索栏条件。 */
  function runQuery(resetPage = true, dropdowns: string[] = []) {
    if (!worker || !spec.value) return
    if (resetPage) page.value = 1
    // 拷贝纯对象避免响应式 Proxy 触发 postMessage 克隆失败
    const rawFilters = [
      ...spec.value.filters.map((f) => ({ ...f })),
      ...conditions.value.map((c) => ({ ...c })),
    ]
    const rawSort = sort.value.map((s) => ({ ...s }))
    const rawReport = spec.value.report ? JSON.parse(JSON.stringify(spec.value.report)) : null
    worker.postMessage({
      kind: 'query',
      id: ++seq,
      report: rawReport,
      filters: rawFilters,
      sort: rawSort,
      page: page.value,
      size: spec.value.pagination.pageSize,
      dropdowns,
    })
  }

  /** 应用新的 PageSpec；仅在搜索项配置变更时重置用户输入并重新拉取下拉选项。 */
  function applySpec(next: PageSpec) {
    const sameSearch =
      spec.value != null &&
      JSON.stringify(spec.value.searchFields) === JSON.stringify(next.searchFields)
    spec.value = next
    sort.value = initialOrderFor(next)
    const dropdowns: string[] = []
    if (!sameSearch) {
      conditions.value = []
      dropdownOptions.value = {}
      searchResetTick.value++
      for (const s of next.searchFields) {
        if (s.component === 'select') dropdowns.push(s.field)
      }
    }
    runQuery(true, dropdowns)
  }

  /** 清空设计状态并递增版本号以作废尚未返回的异步请求。 */
  function resetDesignState() {
    generation++
    seq++
    busy.value = false
    undoStack.value = []
    spec.value = null
    fields.value = []
    conditions.value = []
    sort.value = []
    page.value = 1
    rows.value = []
    total.value = 0
    dropdownOptions.value = {}
    summary.value = null
    formal.value = false
    messages.value = []
    searchResetTick.value++
  }

  /** 终止当前 Worker 并重置为空闲态。 */
  function clearFile() {
    worker?.terminate()
    worker = null
    resetDesignState()
    dropState.value = 'idle'
    fileName.value = ''
    hint.value = '支持 .xlsx 和 .csv'
    sheets.value = []
    currentSheet.value = ''
    pushMessage(
      currentAgent.value
        ? '你好，上传 Excel 或 CSV 后，告诉我想展示哪些字段，以及需要哪些搜索条件。'
        : '请先在智能体管理中新建助手。',
    )
  }

  /**
   * 启动独立 Worker 解析用户上传的 `.xlsx`/`.csv` 文件，未传参时加载内置示例工作簿。
   */
  function loadFile(file?: File) {
    clearFile()
    if (file && !/\.(xlsx|csv)$/i.test(file.name)) {
      pushMessage('请选择 .xlsx 或 .csv 文件', 'error')
      return
    }
    dropState.value = 'loading'
    fileName.value = file?.name || '销售订单示例.xlsx'
    hint.value = '正在解析…'

    const w = new Worker(new URL('../workers/excel-parser.worker.ts', import.meta.url), {
      type: 'module',
    })
    worker = w

    const fail = (msg: string) => {
      if (w !== worker) return
      dropState.value = 'error'
      hint.value = '读取失败，请重选文件或工作表'
      pushMessage(msg, 'error')
    }

    w.onerror = () => fail('解析工具启动失败')
    w.onmessage = ({ data: d }) => {
      if (w !== worker) return
      if (d.kind === 'sheets') {
        sheets.value = d.sheets
        currentSheet.value = d.sheets[0] || ''
      } else if (d.kind === 'error') {
        fail(d.message)
      } else if (d.kind === 'result') {
        if (d.id !== seq) return
        if (Array.isArray(d.options) && d.options.length) {
          const nextOpts = { ...dropdownOptions.value }
          for (const [key, list] of d.options as Array<[string, ScalarValue[]]>) {
            nextOpts[key] = list
          }
          dropdownOptions.value = nextOpts
        }
        summary.value = d.summary ?? null
        total.value = d.total
        rows.value = d.rows
      } else if (d.kind === 'ready' && d.sheet === currentSheet.value) {
        resetDesignState()
        dropState.value = 'loaded'
        fields.value = d.fields
        hint.value = `${d.count} 行 · ${d.fields.length} 列 · 点击更换`
        pushMessage(`已读取 ${d.sheet} 表。点击字段可插入名称，也可以试试下方的示例指令。`)
        if (d.missing) {
          pushMessage(
            `${d.missing} 个单元格缺少公式缓存值或存在错误，已按空值显示。请重算后保存。`,
            'error',
          )
        }
        applySpec({
          title: `${d.sheet} 表数据查询`,
          sheet: d.sheet,
          columns: (d.fields as FieldMeta[]).map((f) => ({ field: f.name })),
          filters: [],
          sort: [],
          searchFields: [],
          pagination: { pageSize: currentAgent.value?.defaultPageSize || 20 },
          style: { theme: 'light', sticky: true, perRow: 3 },
        })
      }
    }

    if (file) {
      file
        .arrayBuffer()
        .then((buffer) => {
          if (w === worker) {
            // 使用 Transferable 零拷贝移交 ArrayBuffer 所有权给 Worker
            w.postMessage({ kind: 'open', buffer, csv: /\.csv$/i.test(file.name) }, [buffer])
          }
        })
        .catch(() => fail('无法读取文件'))
    } else {
      w.postMessage({ kind: 'open', sample: true })
    }
  }

  /** 切换当前工作簿中的工作表并清空既有设计状态。 */
  function switchSheet(nextSheet: string) {
    if (!worker) return
    currentSheet.value = nextSheet
    resetDesignState()
    dropState.value = 'loading'
    hint.value = '正在读取…'
    worker.postMessage({ kind: 'sheet', sheet: nextSheet })
  }

  /** 切换当前对话使用的智能体，保留已有预览页面但清空会话消息并作废在途请求。 */
  function switchAgent(nextAgentId: string) {
    selectedAgentId.value = nextAgentId
    generation++
    busy.value = false
    messages.value = []
    pushMessage('已切换智能体，当前页面保留。')
  }

  /** 回退到上一步保存的 PageSpec 快照；仅在用户未手动切换主题时同步回退主题。 */
  function undo() {
    const entry = undoStack.value.pop()
    if (!entry) return
    applySpec(entry.spec)
    if (entry.themeSnapshot && theme.manualChangeTick === entry.manualTickAtPush) {
      theme.restoreSnapshot(entry.themeSnapshot)
    }
  }

  /** 恢复默认全局主题与列样式，同时保留字段选择、过滤、排序与报表定义，支持撤销。 */
  function restoreDefaultStyle() {
    if (!spec.value) return
    const prevSnapshot = theme.captureSnapshot()
    undoStack.value.push({
      spec: JSON.parse(JSON.stringify(spec.value)),
      themeSnapshot: prevSnapshot,
      manualTickAtPush: theme.manualChangeTick,
    })
    theme.resetToDefault()
    applySpec({
      ...spec.value,
      style: { theme: 'light', sticky: true, perRow: 3 },
      columns: spec.value.columns.map(({ field, label }) => ({ field, label })),
      searchFields: spec.value.searchFields.map((s) => ({ ...s, width: null })),
    })
  }

  /** 应用搜索栏条件并回到第一页重新查询。 */
  function applySearch(nextConditions: FilterSpec[]) {
    conditions.value = nextConditions
    runQuery(true)
  }

  /** 清空搜索栏条件并恢复 PageSpec 初始排序。 */
  function resetSearch() {
    conditions.value = []
    sort.value = initialOrderFor(spec.value)
    runQuery(true)
  }

  /** 切换指定列的排序方向（首次点击升序，再次点击切换降序）。 */
  function toggleSort(field: string) {
    const currentDir = sort.value.find((s) => s.field === field)?.direction
    sort.value = [{ field, direction: currentDir === 'asc' ? 'desc' : 'asc' }]
    runQuery(true)
  }

  /** 跳转至目标页码（复用当前过滤/聚合缓存）。 */
  function goToPage(nextPage: number) {
    page.value = nextPage
    runQuery(false)
  }

  /** 发送自然语言指令至规划接口，成功返回新 spec 时压入撤销栈并应用。 */
  async function sendQuestion(rawQuestion: string) {
    const question = rawQuestion.trim()
    if (!question || busy.value || !spec.value || !currentAgent.value) return
    const version = generation
    busy.value = true
    pushMessage(question, 'user')
    const pendingId = pushMessage('正在生成预览…', 'loading')
    try {
      const result = await api.plan({
        question,
        agentId: currentAgent.value.id,
        fields: fields.value,
        current: spec.value,
        sheet: spec.value.sheet,
      })
      if (version !== generation) return
      if (result.spec) {
        const themeChanged = spec.value.style.theme !== result.spec.style.theme
        const prevSnapshot = themeChanged ? theme.captureSnapshot() : null
        undoStack.value.push({
          spec: JSON.parse(JSON.stringify(spec.value)),
          themeSnapshot: prevSnapshot,
          manualTickAtPush: theme.manualChangeTick,
        })
        if (themeChanged) {
          theme.syncFromPageTheme(result.spec.style.theme)
        }
        applySpec(result.spec)
      }
      pushMessage(result.clarify || result.message || '已更新页面配置')
    } catch (err: unknown) {
      if (version === generation) {
        pushMessage(err instanceof Error ? err.message : '请求失败', 'error')
      }
    } finally {
      removeMessage(pendingId)
      if (version === generation) busy.value = false
    }
  }

  /** 初始化工作台：拉取智能体/模型配置，默认选中首个智能体并准备欢迎语。 */
  async function init() {
    try {
      await config.loadAll()
      if (!selectedAgentId.value || !config.agents.some((a) => a.id === selectedAgentId.value)) {
        selectedAgentId.value = config.agents[0]?.id || ''
      }
      if (!worker) clearFile()
    } catch (err: unknown) {
      if (!worker) clearFile()
      pushMessage(err instanceof Error ? err.message : '配置加载失败', 'error')
    }
  }

  return {
    selectedAgentId,
    currentAgent,
    modeLabel,
    dropState,
    fileName,
    hint,
    sheets,
    currentSheet,
    fields,
    spec,
    undoStack,
    conditions,
    sort,
    page,
    rows,
    total,
    dropdownOptions,
    summary,
    messages,
    busy,
    formal,
    searchResetTick,
    canUndo,
    canOperatePreview,
    showSuggest,
    init,
    clearFile,
    loadFile,
    switchSheet,
    switchAgent,
    undo,
    restoreDefaultStyle,
    applySearch,
    resetSearch,
    toggleSort,
    goToPage,
    sendQuestion,
  }
})
