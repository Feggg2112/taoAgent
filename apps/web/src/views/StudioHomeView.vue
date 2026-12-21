<script setup lang="ts">
/**
 * Studio 一屏 `100dvh` 多用户工作区（`/`）：
 * - 固定 `54px` 顶栏 + `208px` 左导航 + 右侧局部滚动主舞台，桌面端零外层垂直滚动条；
 * - 默认「开始创作」采用 Bento-Weave `7:5` 非对称舞台与底部四色光栅指令舱；
 * - 统一 `.pane-shell` 承载我的看板（缩略图卡+原地改名）、我的文件（320px:1fr 实时预览）、
 *   智能体（1fr:352px 右侧原地配置抽屉）、我的分享与管理员系统管理五类配置视图。
 */
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  Badge,
  Button,
  FormField,
  Input,
  Textarea,
} from '@agent-studio/ui'
import {
  Bot,
  Check,
  ChevronDown,
  CircleHelp,
  Copy,
  Cpu,
  Database,
  ExternalLink,
  FileSpreadsheet,
  FolderOpen,
  Hash,
  LayoutDashboard,
  Link2,
  LogIn,
  LogOut,
  Pencil,
  Plug,
  Plus,
  Search,
  Settings2,
  ShieldCheck,
  Sparkles,
  Trash2,
  Type,
  Upload,
  UserCheck,
  X,
} from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  api,
  type AdminDataSourceRecord,
  type AdminModelRecord,
  type DashboardRecord,
  type DashboardShareRecord,
  type PlatformAgentRecord,
  type PlatformDatasetRecord,
  type PlatformUser,
  type UploadedFileRecord,
} from '@/api/client'
import BrandMark from '@/components/BrandMark.vue'
import ThemeSwitcher from '@/components/ThemeSwitcher.vue'
import AuthDialog from '@/components/studio/AuthDialog.vue'
import StudioStartPane from '@/components/studio/StudioStartPane.vue'
import { showToast } from '@/composables/useToast'
import { createSampleDataAdapter, SAMPLE_DATASET_DESCRIPTOR, SAMPLE_DATASET_ID } from '@/protocol'
import { useAuthStore } from '@/stores/auth'
import { useThemeStore } from '@/stores/theme'

type StudioTab = 'create' | 'dashboards' | 'files' | 'agents' | 'shares' | 'admin'
type AdminSubTab = 'users' | 'sources' | 'datasets' | 'models' | 'agents'

const router = useRouter()
const auth = useAuthStore()
const theme = useThemeStore()

const activeTab = ref<StudioTab>('create')
const adminSubTab = ref<AdminSubTab>('users')
const authDialogOpen = ref(false)
const headerPop = ref<'' | 'help' | 'account' | 'footAccount'>('')
const uploading = ref(false)

// 平台资源数据
const dashboards = ref<DashboardRecord[]>([])
const files = ref<UploadedFileRecord[]>([])
const datasets = ref<PlatformDatasetRecord[]>([])
const agents = ref<PlatformAgentRecord[]>([])
const myShares = ref<DashboardShareRecord[]>([])
const selectedDatasetId = ref<string>(SAMPLE_DATASET_ID)
const selectedAgentId = ref<string>('')
const copiedShareId = ref('')

// 管理员数据
const adminUsers = ref<PlatformUser[]>([])
const adminSources = ref<AdminDataSourceRecord[]>([])
const adminModels = ref<AdminModelRecord[]>([])
const adminBuiltinAgents = ref<PlatformAgentRecord[]>([])

// 我的看板：搜索（IME 保护）与原地行内改名
const boardSearchInput = ref('')
const boardSearch = ref('')
const boardSearchComposing = ref(false)
const renamingDashId = ref('')
const renamingDashTitle = ref('')
const renameInputRef = ref<HTMLInputElement | null>(null)
const pendingDeleteDash = ref<DashboardRecord | null>(null)

// 我的文件：左右双栏实时预览状态
const selectedFileSourceKey = ref<string>(`sample:${SAMPLE_DATASET_ID}`)
const filePreviewLoading = ref(false)
const filePreviewData = ref<{
  columns: string[]
  rows: Array<Array<string | number | boolean | null>>
  total: number
  sheet: string
} | null>(null)
const pendingDeleteFile = ref<UploadedFileRecord | null>(null)

// 智能体：右侧 352px 原地配置抽屉（零弹窗）
const agentDrawerOpen = ref(false)
const editingAgentId = ref<string>('')
const agentForm = ref({
  name: '',
  description: '',
  systemPrompt: '',
  knowledgeText: '',
})
const pendingDeleteAgent = ref<PlatformAgentRecord | null>(null)

// 分享关闭确认弹窗
const pendingRevokeShare = ref<DashboardShareRecord | null>(null)

// 系统管理：右侧 352px 配置抽屉（数据库连接 / 开放数据集 / AI 模型 / 内置智能体）
const adminDrawerOpen = ref(false)
const sourceForm = ref({
  name: '',
  dbType: 'postgresql' as 'postgresql' | 'mysql',
  host: '127.0.0.1',
  port: 5432,
  databaseName: '',
  username: '',
  password: '',
})
const modelForm = ref({
  name: '',
  baseUrl: 'https://api.openai.com/v1',
  model: '',
  apiKey: '',
  keyEnv: '',
  isDefault: false,
})
const builtinAgentForm = ref({
  name: '',
  description: '',
  systemPrompt: '',
  modelId: '',
})
const datasetForm = ref({
  name: '',
  description: '',
  dataSourceId: '',
  tableName: '',
  allowedColumnsText: '',
})
const savingAdmin = ref(false)
const testingSourceId = ref('')
const testingModelId = ref('')

const fileInputRef = ref<HTMLInputElement | null>(null)

const personalAgents = computed(() => agents.value.filter((a) => !a.isBuiltin))
const builtinAgents = computed(() => agents.value.filter((a) => a.isBuiltin))
const systemDatasets = computed(() => datasets.value.filter((d) => d.isSystem))

const filteredDashboards = computed(() => {
  const kw = boardSearch.value.trim().toLowerCase()
  if (!kw) return dashboards.value
  return dashboards.value.filter((d) => d.title.toLowerCase().includes(kw))
})

const userInitial = computed(() => {
  const name = auth.user?.displayName || auth.user?.username || '访'
  return name.slice(0, 1).toUpperCase()
})

const activePreviewItem = computed(() => {
  const key = selectedFileSourceKey.value
  if (key.startsWith('file:')) {
    const fileId = key.slice(5)
    const file = files.value.find((f) => f.id === fileId)
    if (file) {
      const ds = datasets.value.find((d) => d.sourceType === 'file' && d.fileId === file.id)
      const cols = file.sheets[0]?.columns ?? []
      return {
        kind: 'file' as const,
        id: file.id,
        datasetId: ds?.id ?? null,
        title: file.name || '未命名文件',
        badge: `${file.fileExt.toUpperCase()} · 个人文件`,
        subtitle: `工作表 ${file.sheets[0]?.name || 'Sheet1'} · ${file.sheets[0]?.rowCount ?? 0} 行样本 · ${cols.length} 个字段`,
        isSystem: false,
        columns: cols.map((c) => ({
          name: c.name,
          isNum: c.type === 'number',
        })),
        file,
      }
    }
  }
  if (key.startsWith('ds:')) {
    const dsId = key.slice(3)
    const ds = datasets.value.find((d) => d.id === dsId)
    if (ds) {
      return {
        kind: 'dataset' as const,
        id: ds.id,
        datasetId: ds.id,
        title: ds.name,
        badge: ds.isSystem ? '系统开放 · 只读' : '数据集',
        subtitle: ds.description || `${ds.allowedColumns.length} 个开放字段 · 仅允许白名单只读查询`,
        isSystem: ds.isSystem,
        columns: ds.schema?.length
          ? ds.schema.map((c) => ({ name: c.name, isNum: c.type === 'number' }))
          : ds.allowedColumns.map((name) => ({ name, isNum: false })),
      }
    }
  }
  return {
    kind: 'sample' as const,
    id: SAMPLE_DATASET_ID,
    datasetId: SAMPLE_DATASET_ID,
    title: SAMPLE_DATASET_DESCRIPTOR.name,
    badge: '内置样例',
    subtitle: `96 行演示样本 · ${SAMPLE_DATASET_DESCRIPTOR.allowedColumns.length} 个预检字段`,
    isSystem: false,
    columns: SAMPLE_DATASET_DESCRIPTOR.schema.map((c) => ({
      name: c.name,
      isNum: c.type === 'number',
    })),
  }
})

const adminNoticeMap: Record<AdminSubTab, string> = {
  users:
    '管理员仅可启停普通账号以即时收回会话权限，无权查看、下载或代为分享普通用户的私有文件与看板。',
  sources: '新增数据库连接默认不向普通用户开放任何数据表，所有凭据保存后永不回显。',
  datasets: '开放数据集须显式限定白名单列与行级过滤规则，系统开放数据集严禁匿名外部分享。',
  models: '系统模型由管理员统一维护，API Key 保存后脱敏存储不回显，供内置与个人智能体调用。',
  agents: '系统内置智能体对全站只读可见，用于提供标准化行业分析口径与看板编排策略。',
}

async function refreshWorkspaceData() {
  if (!auth.isAuthenticated) {
    dashboards.value = []
    files.value = []
    datasets.value = []
    agents.value = []
    myShares.value = []
    adminUsers.value = []
    adminSources.value = []
    adminModels.value = []
    adminBuiltinAgents.value = []
    selectedFileSourceKey.value = `sample:${SAMPLE_DATASET_ID}`
    return
  }
  try {
    const [dashList, fileList, dsList, agentList, shareList] = await Promise.all([
      api.listDashboards(),
      api.listFiles(),
      api.listDatasets(),
      api.listPlatformAgents(),
      api.listShares().catch(() => [] as DashboardShareRecord[]),
    ])
    dashboards.value = dashList
    files.value = fileList
    // 自动为历史上已上传但尚未生成个人数据集的文件补建数据集，保证对话框附件列表与创作按钮立即可用
    let nextDatasets = dsList
    const orphanFiles = fileList.filter(
      (f) => !nextDatasets.some((d) => d.sourceType === 'file' && d.fileId === f.id),
    )
    if (orphanFiles.length > 0) {
      const created = await Promise.all(
        orphanFiles.map((f) =>
          api
            .createFileDataset({
              name: (f.name || '未命名表格').replace(/\.(xlsx|csv)$/i, ''),
              fileId: f.id,
              sheetName: f.sheets?.[0]?.name ?? '',
            })
            .catch(() => null),
        ),
      )
      const validCreated = created.filter((d): d is PlatformDatasetRecord => Boolean(d))
      if (validCreated.length > 0) {
        nextDatasets = [...validCreated, ...nextDatasets]
      }
    }
    datasets.value = nextDatasets
    agents.value = agentList
    myShares.value = shareList
    if (
      selectedDatasetId.value !== SAMPLE_DATASET_ID &&
      !nextDatasets.some((d) => d.id === selectedDatasetId.value)
    ) {
      selectedDatasetId.value = nextDatasets[0]?.id ?? SAMPLE_DATASET_ID
    }
    if (selectedFileSourceKey.value === `sample:${SAMPLE_DATASET_ID}` && fileList.length > 0) {
      selectedFileSourceKey.value = `file:${fileList[0].id}`
    }
    if (auth.isAdmin) {
      const [uList, sList, mList, aList] = await Promise.all([
        api.adminListUsers().catch(() => [] as PlatformUser[]),
        api.adminListDataSources().catch(() => [] as AdminDataSourceRecord[]),
        api.adminListModels().catch(() => [] as AdminModelRecord[]),
        api.adminListAgents().catch(() => [] as PlatformAgentRecord[]),
      ])
      adminUsers.value = uList
      adminSources.value = sList
      adminModels.value = mList
      adminBuiltinAgents.value = aList
    }
  } catch (err) {
    showToast(err instanceof Error ? err.message : '加载平台数据失败')
  }
}

async function loadSelectedFilePreview() {
  const item = activePreviewItem.value
  if (item.kind === 'sample') {
    const adapter = createSampleDataAdapter()
    const res = await adapter.query(SAMPLE_DATASET_ID, { page: 1, pageSize: 6 })
    filePreviewData.value = {
      sheet: '示例销售表',
      columns: res.columns,
      rows: res.rows,
      total: res.total,
    }
    return
  }
  if (item.kind === 'file') {
    filePreviewLoading.value = true
    try {
      const sheet = item.file.sheets[0]?.name
      const data = await api.previewFile(item.id, sheet, 6)
      filePreviewData.value = {
        sheet: sheet || 'Sheet1',
        columns: data.columns,
        rows: data.rows,
        total: data.total,
      }
    } catch {
      filePreviewData.value = null
    } finally {
      filePreviewLoading.value = false
    }
    return
  }
  // 系统开放数据集：通过只读查询读取前 6 行样例
  filePreviewLoading.value = true
  try {
    const res = await api.queryDataset(item.id, { page: 1, pageSize: 6 })
    filePreviewData.value = {
      sheet: '开放数据集',
      columns: res.columns,
      rows: res.rows,
      total: res.total,
    }
  } catch {
    filePreviewData.value = null
  } finally {
    filePreviewLoading.value = false
  }
}

watch(
  [selectedFileSourceKey, () => activeTab.value, () => files.value.length],
  () => {
    if (activeTab.value === 'files') {
      void loadSelectedFilePreview()
    }
  },
  { immediate: false },
)

onMounted(async () => {
  if (!auth.initialized) {
    await auth.fetchCurrentUser()
  }
  await refreshWorkspaceData()
  document.addEventListener('click', handleGlobalClick)
  document.addEventListener('keydown', handleGlobalKeydown)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', handleGlobalClick)
  document.removeEventListener('keydown', handleGlobalKeydown)
})

watch(
  () => auth.user?.id,
  () => {
    void refreshWorkspaceData()
  },
)

function handleGlobalClick() {
  if (headerPop.value) headerPop.value = ''
}

function handleGlobalKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape') return
  if (renamingDashId.value) {
    renamingDashId.value = ''
    return
  }
  if (headerPop.value) {
    headerPop.value = ''
    return
  }
  if (agentDrawerOpen.value) {
    agentDrawerOpen.value = false
    return
  }
  if (adminDrawerOpen.value) {
    adminDrawerOpen.value = false
  }
}

function switchTab(tab: StudioTab) {
  activeTab.value = tab
  headerPop.value = ''
  agentDrawerOpen.value = false
  adminDrawerOpen.value = false
  if (tab === 'files') {
    void loadSelectedFilePreview()
  }
}

function statusBadgeMeta(item: DashboardRecord) {
  if (item.publishStatus === 'published') return { text: `V${item.revision} 已发布`, cls: 'pub' }
  if (item.publishStatus === 'published_with_draft') {
    return { text: `V${item.revision} · 有修改`, cls: 'dirty-dot' }
  }
  return { text: '未发布草稿', cls: '' }
}

function formatDateTime(iso: string) {
  return iso.slice(0, 16).replace('T', ' ')
}

function onBoardSearchInput(val: string) {
  boardSearchInput.value = val
  if (!boardSearchComposing.value) {
    boardSearch.value = val
  }
}

function onBoardSearchCompositionEnd() {
  boardSearchComposing.value = false
  boardSearch.value = boardSearchInput.value
}

/** 发起创作或打开看板编辑器（未登录时进入内置示例编辑器）。 */
async function startDashboard(
  initialPrompt = '',
  blank = false,
  overrideDatasetId?: string | null,
) {
  if (!auth.isAuthenticated) {
    await router.push({
      name: 'dashboard-editor',
      params: { id: 'demo' },
      query: initialPrompt ? { prompt: initialPrompt } : undefined,
    })
    return
  }
  try {
    const targetDs = overrideDatasetId ?? selectedDatasetId.value
    const useDatasetId = targetDs === SAMPLE_DATASET_ID ? (datasets.value[0]?.id ?? null) : targetDs
    const title = initialPrompt
      ? initialPrompt.slice(0, 20)
      : blank
        ? '空白自由看板'
        : '新建分析看板'
    const created = await api.createDashboard({
      title,
      schema: {
        protocolVersion: '1.0',
        title,
        defaultDatasetId: useDatasetId,
        fixedFilters: [],
        pages: [{ id: 'page-1', name: '总览', columns: 12, nodes: [] }],
      },
      themeAccent: theme.accent,
      themeAppearance: theme.appearance,
    })
    await router.push({
      name: 'dashboard-editor',
      params: { id: created.id },
      query: {
        ...(initialPrompt ? { prompt: initialPrompt } : {}),
        ...(blank ? { rail: 'palette' } : {}),
      },
    })
  } catch (err) {
    showToast(err instanceof Error ? err.message : '新建看板失败')
  }
}

function openDashboard(id: string) {
  void router.push({ name: 'dashboard-editor', params: { id } })
}

/** 原地行内重命名看板标题。 */
async function beginRenameDashboard(item: DashboardRecord) {
  renamingDashId.value = item.id
  renamingDashTitle.value = item.title
  await nextTick()
  renameInputRef.value?.focus()
  renameInputRef.value?.select()
}

async function commitRenameDashboard(item: DashboardRecord) {
  if (renamingDashId.value !== item.id) return
  const nextTitle = renamingDashTitle.value.trim()
  renamingDashId.value = ''
  if (!nextTitle || nextTitle === item.title) return
  try {
    const updated = await api.updateDashboard(item.id, {
      title: nextTitle,
      expectedRevision: item.revision,
    })
    dashboards.value = dashboards.value.map((d) => (d.id === item.id ? updated : d))
    showToast(`已重命名为「${nextTitle}」`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '重命名失败')
  }
}

function triggerUploadPicker() {
  if (!auth.isAuthenticated) {
    authDialogOpen.value = true
    return
  }
  fileInputRef.value?.click()
}

/** 确保个人上传文件已关联对应的个人数据集（若尚未创建则即时补建）。 */
async function ensureFileDataset(file: UploadedFileRecord): Promise<PlatformDatasetRecord> {
  const existing = datasets.value.find((d) => d.sourceType === 'file' && d.fileId === file.id)
  if (existing) return existing
  const baseName = (file.name || '未命名表格').replace(/\.(xlsx|csv)$/i, '')
  const created = await api.createFileDataset({
    name: baseName,
    fileId: file.id,
    sheetName: file.sheets?.[0]?.name ?? '',
  })
  datasets.value = [created, ...datasets.value]
  return created
}

/** 「我的文件」页：基于当前选中数据源直接新建看板并进入编辑器。 */
async function createDashboardFromPreview() {
  const item = activePreviewItem.value
  if (item.kind === 'sample') {
    if (!auth.isAuthenticated) {
      openDashboard('demo')
      return
    }
    await startDashboard('', false, SAMPLE_DATASET_ID)
    return
  }
  try {
    let targetDatasetId = item.datasetId
    if (item.kind === 'file' && !targetDatasetId) {
      const ds = await ensureFileDataset(item.file)
      targetDatasetId = ds.id
    }
    await startDashboard('', false, targetDatasetId)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '基于该数据源创建看板失败')
  }
}

/** 「我的文件」页：将当前选中数据源设为「开始创作」默认数据源并切回创作台。 */
async function usePreviewAsStartDataset() {
  const item = activePreviewItem.value
  try {
    if (item.kind === 'sample') {
      selectedDatasetId.value = SAMPLE_DATASET_ID
    } else if (item.kind === 'file') {
      const ds = await ensureFileDataset(item.file)
      selectedDatasetId.value = ds.id
    } else if (item.datasetId) {
      selectedDatasetId.value = item.datasetId
    }
    switchTab('create')
    showToast(`已切换创作数据源为「${item.title}」`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '挂载创作数据源失败')
  }
}

async function uploadSelectedFile(file: File) {
  if (!auth.isAuthenticated) {
    authDialogOpen.value = true
    return
  }
  if (!/\.(xlsx|csv)$/i.test(file.name)) {
    showToast('仅支持上传 .xlsx 或 .csv 表格文件')
    return
  }
  uploading.value = true
  try {
    const uploaded = await api.uploadFile(file)
    const firstSheet = uploaded.sheets?.[0]?.name ?? ''
    const displayName = (uploaded.name || file.name).replace(/\.(xlsx|csv)$/i, '')
    const createdDs = await api.createFileDataset({
      name: displayName,
      fileId: uploaded.id,
      sheetName: firstSheet,
    })
    await refreshWorkspaceData()
    selectedDatasetId.value = createdDs.id
    selectedFileSourceKey.value = `file:${uploaded.id}`
    showToast(`已上传并挂载「${createdDs.name}」（${createdDs.allowedColumns.length} 列）`)
    if (activeTab.value === 'files') {
      void loadSelectedFilePreview()
    }
  } catch (err) {
    showToast(err instanceof Error ? err.message : '上传文件失败')
  } finally {
    uploading.value = false
  }
}

function onFileInputChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (file) void uploadSelectedFile(file)
}

async function confirmDeleteFile() {
  if (!pendingDeleteFile.value) return
  const file = pendingDeleteFile.value
  pendingDeleteFile.value = null
  try {
    // 若存在对应个人数据集，先尝试移除个人数据集再删除原文件
    const linkedDatasets = datasets.value.filter(
      (d) => d.sourceType === 'file' && d.fileId === file.id,
    )
    for (const ds of linkedDatasets) {
      await api.deleteDataset(ds.id)
    }
    await api.deleteFile(file.id)
    await refreshWorkspaceData()
    if (selectedFileSourceKey.value === `file:${file.id}`) {
      selectedFileSourceKey.value = files.value[0]
        ? `file:${files.value[0].id}`
        : `sample:${SAMPLE_DATASET_ID}`
    }
    showToast(`已删除「${file.name}」及分析副本`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '删除文件失败（可能仍被看板引用）')
  }
}

async function confirmDeleteDashboard() {
  if (!pendingDeleteDash.value) return
  const dash = pendingDeleteDash.value
  pendingDeleteDash.value = null
  try {
    await api.deleteDashboard(dash.id)
    await refreshWorkspaceData()
    showToast(`已删除看板「${dash.title}」`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '删除看板失败')
  }
}

function openCreateAgentDrawer() {
  editingAgentId.value = ''
  agentForm.value = { name: '', description: '', systemPrompt: '', knowledgeText: '' }
  agentDrawerOpen.value = true
}

function openEditAgentDrawer(ag: PlatformAgentRecord) {
  editingAgentId.value = ag.id
  agentForm.value = {
    name: ag.name,
    description: ag.description || '',
    systemPrompt: ag.systemPrompt || '',
    knowledgeText: (ag.knowledge || []).join('\n'),
  }
  agentDrawerOpen.value = true
}

async function saveAgentDrawer() {
  const name = agentForm.value.name.trim()
  if (!name) {
    showToast('请填写智能体名称')
    return
  }
  const knowledge = agentForm.value.knowledgeText
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
  try {
    if (editingAgentId.value) {
      await api.updatePlatformAgent(editingAgentId.value, {
        name,
        description: agentForm.value.description.trim(),
        systemPrompt: agentForm.value.systemPrompt.trim(),
        knowledge,
      })
      showToast(`已更新智能体「${name}」`)
    } else {
      await api.createPlatformAgent({
        name,
        description: agentForm.value.description.trim(),
        systemPrompt: agentForm.value.systemPrompt.trim(),
        knowledge,
      })
      showToast(`已创建个人智能体「${name}」`)
    }
    agentDrawerOpen.value = false
    await refreshWorkspaceData()
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存智能体失败')
  }
}

async function confirmDeleteAgent() {
  if (!pendingDeleteAgent.value) return
  const ag = pendingDeleteAgent.value
  pendingDeleteAgent.value = null
  try {
    await api.deletePlatformAgent(ag.id)
    await refreshWorkspaceData()
    showToast(`已删除个人智能体「${ag.name}」`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '删除智能体失败')
  }
}

async function toggleUserActive(u: PlatformUser) {
  try {
    await api.adminUpdateUserStatus(u.id, !u.isActive)
    await refreshWorkspaceData()
    showToast(`${u.username} 已${u.isActive ? '停用' : '恢复启用'}`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '更新账号状态失败')
  }
}

async function saveAdminSource() {
  if (!sourceForm.value.name.trim() || !sourceForm.value.databaseName.trim()) {
    showToast('请填写连接名称与数据库名')
    return
  }
  savingAdmin.value = true
  try {
    await api.adminCreateDataSource({
      name: sourceForm.value.name.trim(),
      dbType: sourceForm.value.dbType,
      host: sourceForm.value.host.trim(),
      port: Number(sourceForm.value.port) || 5432,
      databaseName: sourceForm.value.databaseName.trim(),
      username: sourceForm.value.username.trim(),
      password: sourceForm.value.password || undefined,
    })
    sourceForm.value.password = ''
    adminDrawerOpen.value = false
    await refreshWorkspaceData()
    showToast('已新增外部数据库连接（默认未开放任何表）')
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存数据库连接失败')
  } finally {
    savingAdmin.value = false
  }
}

async function deleteAdminSource(src: AdminDataSourceRecord) {
  try {
    await api.adminDeleteDataSource(src.id)
    await refreshWorkspaceData()
    showToast(`已删除数据库连接「${src.name}」`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '删除数据库连接失败')
  }
}

async function testAdminSource(src: AdminDataSourceRecord) {
  testingSourceId.value = src.id
  try {
    await api.adminTestDataSource(src.id)
    showToast(`「${src.name}」连接测试成功`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '测试连接失败')
  } finally {
    testingSourceId.value = ''
  }
}

async function saveAdminModel() {
  if (
    !modelForm.value.name.trim() ||
    !modelForm.value.model.trim() ||
    !modelForm.value.baseUrl.trim()
  ) {
    showToast('请填写模型名称、Base URL 与模型 ID')
    return
  }
  savingAdmin.value = true
  try {
    await api.adminCreateModel({
      name: modelForm.value.name.trim(),
      baseUrl: modelForm.value.baseUrl.trim(),
      model: modelForm.value.model.trim(),
      apiKey: modelForm.value.apiKey.trim() || undefined,
      keyEnv: modelForm.value.keyEnv.trim() || undefined,
      isDefault: modelForm.value.isDefault,
    })
    modelForm.value = {
      name: '',
      baseUrl: 'https://api.openai.com/v1',
      model: '',
      apiKey: '',
      keyEnv: '',
      isDefault: false,
    }
    adminDrawerOpen.value = false
    await refreshWorkspaceData()
    showToast('已新增系统 AI 模型')
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存系统模型失败')
  } finally {
    savingAdmin.value = false
  }
}

async function testAdminModel(m: AdminModelRecord) {
  testingModelId.value = m.id
  try {
    const res = await api.adminTestModel(m.id)
    showToast(`「${m.name}」连通正常（${res.ms}ms）`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '模型连通测试失败')
  } finally {
    testingModelId.value = ''
  }
}

async function deleteAdminModel(m: AdminModelRecord) {
  try {
    await api.adminDeleteModel(m.id)
    await refreshWorkspaceData()
    showToast(`已删除系统模型「${m.name}」`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '删除系统模型失败')
  }
}

async function saveAdminDataset() {
  const cols = datasetForm.value.allowedColumnsText
    .split(/[,，\n]/)
    .map((s) => s.trim())
    .filter(Boolean)
  if (
    !datasetForm.value.name.trim() ||
    !datasetForm.value.dataSourceId ||
    !datasetForm.value.tableName.trim() ||
    cols.length === 0
  ) {
    showToast('请填写数据集名称、关联连接、表名及至少 1 个白名单字段')
    return
  }
  savingAdmin.value = true
  try {
    await api.adminCreateDataset({
      name: datasetForm.value.name.trim(),
      description: datasetForm.value.description.trim(),
      dataSourceId: datasetForm.value.dataSourceId,
      tableName: datasetForm.value.tableName.trim(),
      allowedColumns: cols,
    })
    datasetForm.value = {
      name: '',
      description: '',
      dataSourceId: '',
      tableName: '',
      allowedColumnsText: '',
    }
    adminDrawerOpen.value = false
    await refreshWorkspaceData()
    showToast('已新增系统开放数据集')
  } catch (err) {
    showToast(err instanceof Error ? err.message : '创建开放数据集失败')
  } finally {
    savingAdmin.value = false
  }
}

async function deleteAdminDataset(ds: PlatformDatasetRecord) {
  try {
    await api.adminDeleteDataset(ds.id)
    await refreshWorkspaceData()
    showToast(`已删除开放数据集「${ds.name}」`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '删除开放数据集失败')
  }
}

async function saveAdminBuiltinAgent() {
  if (!builtinAgentForm.value.name.trim()) {
    showToast('请填写内置智能体名称')
    return
  }
  savingAdmin.value = true
  try {
    await api.adminCreateAgent({
      name: builtinAgentForm.value.name.trim(),
      description: builtinAgentForm.value.description.trim(),
      systemPrompt: builtinAgentForm.value.systemPrompt.trim(),
      modelId: builtinAgentForm.value.modelId,
    })
    builtinAgentForm.value = { name: '', description: '', systemPrompt: '', modelId: '' }
    adminDrawerOpen.value = false
    await refreshWorkspaceData()
    showToast('已新增系统内置智能体')
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存内置智能体失败')
  } finally {
    savingAdmin.value = false
  }
}

async function deleteAdminBuiltinAgent(ag: PlatformAgentRecord) {
  try {
    await api.adminDeleteAgent(ag.id)
    await refreshWorkspaceData()
    showToast(`已删除内置智能体「${ag.name}」`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '删除内置智能体失败')
  }
}

async function copyStudioShareUrl(sh: DashboardShareRecord) {
  const full =
    typeof window !== 'undefined' ? `${window.location.origin}${sh.shareUrl}` : sh.shareUrl
  try {
    await navigator.clipboard.writeText(full)
    copiedShareId.value = sh.id
    showToast('已复制只读分享链接')
    setTimeout(() => {
      if (copiedShareId.value === sh.id) copiedShareId.value = ''
    }, 1800)
  } catch {
    showToast(`分享链接：${full}`)
  }
}

async function confirmRevokeShare() {
  if (!pendingRevokeShare.value) return
  const sh = pendingRevokeShare.value
  pendingRevokeShare.value = null
  try {
    await api.revokeShare(sh.id)
    await refreshWorkspaceData()
    showToast('已关闭该分享链接，访客将无法继续访问')
  } catch (err) {
    showToast(err instanceof Error ? err.message : '关闭分享失败')
  }
}

async function handleLogout() {
  headerPop.value = ''
  await auth.logout()
  selectedDatasetId.value = SAMPLE_DATASET_ID
  activeTab.value = 'create'
  showToast('已退出登录，恢复未登录态主题')
}
</script>

<template>
  <!-- 严格锁定 100dvh 桌面一屏外壳：54px 固定顶栏 + 208px 左导航 + 右侧局部滚动舞台 -->
  <div
    class="flex h-dvh w-full flex-col overflow-hidden bg-background text-foreground max-[760px]:h-auto max-[760px]:min-h-dvh max-[760px]:overflow-visible"
  >
    <input
      ref="fileInputRef"
      type="file"
      accept=".xlsx,.csv"
      class="hidden"
      @change="onFileInputChange"
    />

    <!-- 54px 固定工作区顶栏 -->
    <header
      class="relative z-30 flex h-[54px] shrink-0 items-center gap-[9px] border-b border-border bg-card px-4 max-[760px]:h-auto max-[760px]:min-h-[52px] max-[760px]:flex-wrap max-[760px]:px-2.5 max-[760px]:py-2"
    >
      <button
        type="button"
        class="as-brand-hover flex cursor-pointer items-center gap-2 border-0 bg-transparent p-0 text-[16px] font-[730] tracking-[-0.03em] text-foreground select-none"
        title="Agent Studio · Bento Weave 06-F"
        @click="switchTab('create')"
      >
        <BrandMark :size="30" />
        <span>Agent Studio</span>
        <span class="as-brand-tag">STUDIO</span>
      </button>

      <div class="min-w-0 flex-1" />

      <!-- 交互指引 (?) 轻量浮层 -->
      <div class="relative inline-flex" @click.stop>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          class="size-8"
          title="工作台交互指引"
          aria-label="工作台交互指引"
          @click="headerPop = headerPop === 'help' ? '' : 'help'"
        >
          <CircleHelp :size="16" />
        </Button>

        <div
          v-if="headerPop === 'help'"
          class="as-pop-layer as-pop-down absolute top-[calc(100%+6px)] right-0 w-[min(320px,92vw)] gap-2 p-3.5"
        >
          <div class="text-[13px] font-semibold text-foreground">Bento-Weave 06-F 工作台指引</div>
          <p class="text-xs leading-relaxed text-muted-foreground">
            上传表格或选用开放数据集后输入自然语言即可生成 12
            列自由画布看板；所有标题与页签支持原地行内改名，按
            <code class="rounded bg-secondary px-1 py-0.5 text-[11px]">Esc</code>
            逐层退出浮层与预览。
          </p>
          <div class="flex flex-wrap gap-1.5 pt-1">
            <Button
              type="button"
              variant="outline"
              size="mini"
              @click="
                () => {
                  headerPop = ''
                  openDashboard('demo')
                }
              "
            >
              体验多页示例看板
            </Button>
          </div>
        </div>
      </div>

      <ThemeSwitcher />

      <!-- 30×30 圆形用户头像与账号浮层 -->
      <div class="relative inline-flex" @click.stop>
        <button
          v-if="auth.user"
          type="button"
          class="flex size-[30px] shrink-0 cursor-pointer items-center justify-center rounded-full border border-[color-mix(in_srgb,var(--primary)_28%,transparent)] bg-accent text-[13px] font-bold text-primary transition-colors hover:border-primary"
          :title="auth.user.displayName || auth.user.username"
          aria-label="账号菜单"
          @click="headerPop = headerPop === 'account' ? '' : 'account'"
        >
          {{ userInitial }}
        </button>
        <Button v-else type="button" size="sm" class="h-8 text-xs" @click="authDialogOpen = true">
          <LogIn :size="14" />
          <span>登录</span>
        </Button>

        <div
          v-if="headerPop === 'account' && auth.user"
          class="as-pop-layer as-pop-down absolute top-[calc(100%+6px)] right-0 w-[226px] p-1.5"
        >
          <div class="border-b border-border px-2.5 py-2">
            <div class="truncate text-[13px] font-semibold text-foreground">
              {{ auth.user.displayName || auth.user.username }}
            </div>
            <div class="mt-0.5 flex items-center gap-1.5 text-[11.5px] text-muted-foreground">
              <span>@{{ auth.user.username }}</span>
              <span class="rounded bg-accent px-1.5 py-0.5 text-[10.5px] font-medium text-primary">
                {{ auth.isAdmin ? '管理员' : '普通用户' }}
              </span>
            </div>
          </div>
          <button
            type="button"
            class="mt-1 flex w-full cursor-pointer items-center gap-2 rounded-[8px] px-2.5 py-[7px] text-left text-[13px] text-destructive transition-colors hover:bg-accent"
            @click="handleLogout"
          >
            <LogOut :size="14" />
            <span>退出登录</span>
          </button>
        </div>
      </div>
    </header>

    <!-- 主体：208px 左侧导航 + 右侧局部滚动主区 -->
    <div
      class="grid min-h-0 flex-1 grid-cols-[208px_minmax(0,1fr)] overflow-hidden max-[1040px]:grid-cols-[178px_minmax(0,1fr)] max-[760px]:flex max-[760px]:flex-col max-[760px]:overflow-visible"
    >
      <!-- 左侧主导航栏 -->
      <aside
        class="relative z-20 flex h-full flex-col gap-1 border-r border-border bg-card px-[11px] py-3.5 max-[760px]:h-auto max-[760px]:flex-row max-[760px]:items-center max-[760px]:overflow-x-auto max-[760px]:border-r-0 max-[760px]:border-b max-[760px]:p-2"
      >
        <Button
          type="button"
          class="mb-2 h-9.5 w-full justify-center max-[760px]:mb-0 max-[760px]:h-8 max-[760px]:w-auto max-[760px]:px-2.5 max-[760px]:text-xs"
          @click="startDashboard('', true)"
        >
          <Plus :size="15" />
          <span>新建看板</span>
        </Button>

        <nav
          class="flex flex-1 flex-col gap-1 overflow-y-auto max-[760px]:flex-row max-[760px]:overflow-visible"
          aria-label="Studio 主导航"
        >
          <button
            type="button"
            class="flex w-full cursor-pointer items-center gap-2.5 rounded-[9px] px-[11px] py-2 text-left text-[13.5px] font-medium transition-colors max-[760px]:w-auto max-[760px]:px-2.5 max-[760px]:text-xs"
            :class="
              activeTab === 'create'
                ? 'bg-accent text-primary font-semibold'
                : 'text-muted-foreground hover:bg-accent/70 hover:text-primary'
            "
            @click="switchTab('create')"
          >
            <Sparkles :size="16" class="shrink-0" />
            <span>开始创作</span>
          </button>

          <button
            type="button"
            class="flex w-full cursor-pointer items-center gap-2.5 rounded-[9px] px-[11px] py-2 text-left text-[13.5px] font-medium transition-colors max-[760px]:w-auto max-[760px]:px-2.5 max-[760px]:text-xs"
            :class="
              activeTab === 'dashboards'
                ? 'bg-accent text-primary font-semibold'
                : 'text-muted-foreground hover:bg-accent/70 hover:text-primary'
            "
            @click="switchTab('dashboards')"
          >
            <LayoutDashboard :size="16" class="shrink-0" />
            <span class="flex-1 truncate">我的看板</span>
            <span v-if="dashboards.length" class="text-[11px] opacity-75">
              {{ dashboards.length }}
            </span>
          </button>

          <button
            type="button"
            class="flex w-full cursor-pointer items-center gap-2.5 rounded-[9px] px-[11px] py-2 text-left text-[13.5px] font-medium transition-colors max-[760px]:w-auto max-[760px]:px-2.5 max-[760px]:text-xs"
            :class="
              activeTab === 'files'
                ? 'bg-accent text-primary font-semibold'
                : 'text-muted-foreground hover:bg-accent/70 hover:text-primary'
            "
            @click="switchTab('files')"
          >
            <FolderOpen :size="16" class="shrink-0" />
            <span class="flex-1 truncate">我的文件</span>
            <span v-if="files.length + systemDatasets.length" class="text-[11px] opacity-75">
              {{ files.length + systemDatasets.length }}
            </span>
          </button>

          <button
            type="button"
            class="flex w-full cursor-pointer items-center gap-2.5 rounded-[9px] px-[11px] py-2 text-left text-[13.5px] font-medium transition-colors max-[760px]:w-auto max-[760px]:px-2.5 max-[760px]:text-xs"
            :class="
              activeTab === 'agents'
                ? 'bg-accent text-primary font-semibold'
                : 'text-muted-foreground hover:bg-accent/70 hover:text-primary'
            "
            @click="switchTab('agents')"
          >
            <Bot :size="16" class="shrink-0" />
            <span class="flex-1 truncate">智能体</span>
          </button>

          <button
            type="button"
            class="flex w-full cursor-pointer items-center gap-2.5 rounded-[9px] px-[11px] py-2 text-left text-[13.5px] font-medium transition-colors max-[760px]:w-auto max-[760px]:px-2.5 max-[760px]:text-xs"
            :class="
              activeTab === 'shares'
                ? 'bg-accent text-primary font-semibold'
                : 'text-muted-foreground hover:bg-accent/70 hover:text-primary'
            "
            @click="switchTab('shares')"
          >
            <Link2 :size="16" class="shrink-0" />
            <span class="flex-1 truncate">我的分享</span>
            <span v-if="myShares.length" class="text-[11px] opacity-75">
              {{ myShares.length }}
            </span>
          </button>

          <button
            v-if="auth.isAdmin"
            type="button"
            class="flex w-full cursor-pointer items-center gap-2.5 rounded-[9px] px-[11px] py-2 text-left text-[13.5px] font-medium transition-colors max-[760px]:w-auto max-[760px]:px-2.5 max-[760px]:text-xs"
            :class="
              activeTab === 'admin'
                ? 'bg-accent text-primary font-semibold'
                : 'text-muted-foreground hover:bg-accent/70 hover:text-primary'
            "
            @click="switchTab('admin')"
          >
            <Settings2 :size="16" class="shrink-0" />
            <span class="flex-1 truncate">系统管理</span>
          </button>
        </nav>

        <!-- 底部账号卡片栏（桌面端显示，向上展开账号浮层） -->
        <div class="relative mt-auto pt-2 max-[760px]:hidden" @click.stop>
          <button
            v-if="auth.user"
            type="button"
            class="flex w-full cursor-pointer items-center gap-2.5 rounded-[10px] border border-border bg-secondary px-2.5 py-2 text-left transition-colors hover:border-primary/45"
            @click="headerPop = headerPop === 'footAccount' ? '' : 'footAccount'"
          >
            <span
              class="flex size-[26px] shrink-0 items-center justify-center rounded-full border border-[color-mix(in_srgb,var(--primary)_28%,transparent)] bg-accent text-xs font-bold text-primary"
            >
              {{ userInitial }}
            </span>
            <div class="min-w-0 flex-1">
              <div class="truncate text-[12.5px] font-semibold text-foreground">
                {{ auth.user.displayName || auth.user.username }}
              </div>
              <div class="truncate text-[11px] text-muted-foreground">
                {{ auth.isAdmin ? '管理员' : '普通用户' }}
              </div>
            </div>
            <ChevronDown :size="14" class="shrink-0 text-muted-foreground" />
          </button>

          <button
            v-else
            type="button"
            class="flex w-full cursor-pointer items-center justify-center gap-2 rounded-[10px] border border-dashed border-border bg-secondary px-2.5 py-2.5 text-xs font-medium text-muted-foreground transition-colors hover:border-primary hover:bg-accent hover:text-primary"
            @click="authDialogOpen = true"
          >
            <LogIn :size="14" />
            <span>登录 / 注册账号</span>
          </button>

          <div
            v-if="headerPop === 'footAccount' && auth.user"
            class="as-pop-layer as-pop-up absolute bottom-[calc(100%+8px)] left-0 w-[216px] p-1.5"
          >
            <div class="px-2.5 py-1.5 text-[11px] font-semibold text-muted-foreground">
              当前登录账号
            </div>
            <button
              type="button"
              class="flex w-full cursor-pointer items-center gap-2 rounded-[8px] px-2.5 py-[7px] text-left text-[13px] text-destructive transition-colors hover:bg-accent"
              @click="handleLogout"
            >
              <LogOut :size="14" />
              <span>退出登录</span>
            </button>
          </div>
        </div>
      </aside>

      <!-- 右侧主视图舞台 -->
      <main class="relative flex h-full min-h-0 flex-col overflow-hidden">
        <!-- 视图 1：Bento-Weave 06-F 开始创作台 -->
        <StudioStartPane
          v-if="activeTab === 'create'"
          v-model:selected-dataset-id="selectedDatasetId"
          v-model:selected-agent-id="selectedAgentId"
          :datasets="datasets"
          :agents="agents"
          :dashboards="dashboards"
          :is-authenticated="auth.isAuthenticated"
          :uploading="uploading"
          @start-dashboard="(p, b) => startDashboard(p, b)"
          @open-dashboard="openDashboard"
          @switch-tab="switchTab"
          @trigger-upload="triggerUploadPicker"
          @drop-file="uploadSelectedFile"
        />

        <!-- 视图 2：我的看板（统一 .pane-shell + 缩略图表卡 + 原地行内改名） -->
        <section
          v-else-if="activeTab === 'dashboards'"
          class="as-anim-view mx-auto flex h-full min-h-0 w-[min(100%,1180px)] flex-col overflow-hidden px-[clamp(18px,3.5vw,40px)] pt-5"
        >
          <div
            class="mb-3.5 flex flex-none flex-wrap items-end justify-between gap-3 border-b border-border pb-3"
          >
            <div>
              <h1 class="text-[21px] font-bold tracking-[-0.025em] text-foreground">我的看板</h1>
              <p class="mt-0.5 text-xs text-muted-foreground">
                单击缩略图进入 12 列自由编辑器；双击标题或点击铅笔原地改名。
              </p>
            </div>
            <div class="flex items-center gap-2">
              <div class="relative w-[200px]">
                <Search
                  :size="14"
                  class="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted-foreground"
                />
                <input
                  :value="boardSearchInput"
                  type="text"
                  placeholder="搜索看板名称…"
                  class="h-8.5 w-full rounded-lg border border-border bg-card pr-2.5 pl-8 text-[13px] text-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none"
                  @compositionstart="boardSearchComposing = true"
                  @compositionend="onBoardSearchCompositionEnd"
                  @input="onBoardSearchInput(($event.target as HTMLInputElement).value)"
                />
              </div>
              <Button type="button" size="sm" class="h-8.5" @click="startDashboard('', true)">
                <Plus :size="14" />
                <span>新建看板</span>
              </Button>
            </div>
          </div>

          <div class="as-thin-scroll min-h-0 flex-1 overflow-y-auto pb-[26px]">
            <div
              v-if="!auth.isAuthenticated"
              class="flex flex-col items-center justify-center gap-3 rounded-[15px] border border-dashed border-border bg-card/60 py-16 text-center"
            >
              <p class="text-sm text-muted-foreground">登录后可保存与管理多份个人看板草稿</p>
              <div class="flex gap-2">
                <Button type="button" size="sm" @click="authDialogOpen = true">登录 / 注册</Button>
                <Button type="button" size="sm" variant="outline" @click="openDashboard('demo')">
                  打开内置示例看板
                </Button>
              </div>
            </div>

            <div
              v-else
              class="as-anim-stagger grid grid-cols-[repeat(auto-fill,minmax(264px,1fr))] gap-[15px]"
            >
              <article
                v-for="(item, idx) in filteredDashboards"
                :key="item.id"
                :style="{ '--i': idx }"
                class="flex flex-col gap-2.5 rounded-[15px] border border-border bg-card p-[13px] transition-all duration-200 hover:-translate-y-[3px] hover:border-[color-mix(in_srgb,var(--primary)_55%,var(--border))] hover:shadow-[0_10px_24px_rgba(21,34,77,0.07)]"
              >
                <!-- 看板缩略图预览区 (.art) -->
                <button
                  type="button"
                  class="cursor-pointer overflow-hidden rounded-[10px] border-0 bg-background p-[11px] text-left"
                  :aria-label="`打开看板 ${item.title}`"
                  @click="openDashboard(item.id)"
                >
                  <!-- 顶部 3 枚迷你指标条 -->
                  <div class="flex gap-1.5">
                    <span
                      v-for="barIdx in 3"
                      :key="barIdx"
                      class="h-[22px] flex-1 rounded-[4px] border-l-[3px] border-[var(--c1)] bg-card"
                    />
                  </div>
                  <!-- 下方左柱线微图 + 右 50px 四色环图 -->
                  <div class="mt-2 flex h-[60px] items-center gap-2.5">
                    <svg viewBox="0 0 130 56" class="h-full min-w-0 flex-1" aria-hidden="true">
                      <rect
                        x="6"
                        y="26"
                        width="12"
                        height="26"
                        rx="3"
                        fill="var(--c1)"
                        opacity="0.35"
                      />
                      <rect
                        x="24"
                        y="18"
                        width="12"
                        height="34"
                        rx="3"
                        fill="var(--c2)"
                        opacity="0.35"
                      />
                      <rect
                        x="42"
                        y="24"
                        width="12"
                        height="28"
                        rx="3"
                        fill="var(--c3)"
                        opacity="0.35"
                      />
                      <rect
                        x="60"
                        y="12"
                        width="12"
                        height="40"
                        rx="3"
                        fill="var(--c1)"
                        opacity="0.48"
                      />
                      <rect
                        x="78"
                        y="16"
                        width="12"
                        height="36"
                        rx="3"
                        fill="var(--c4)"
                        opacity="0.42"
                      />
                      <rect
                        x="96"
                        y="8"
                        width="12"
                        height="44"
                        rx="3"
                        fill="var(--c1)"
                        opacity="0.62"
                      />
                      <path
                        d="M12 24 L30 16 L48 22 L66 10 L84 14 L102 6"
                        fill="none"
                        stroke="var(--c1)"
                        stroke-width="2"
                        stroke-linecap="round"
                      />
                    </svg>
                    <div
                      class="size-[50px] shrink-0 rounded-full"
                      style="
                        background: conic-gradient(var(--c1) 40%, var(--c3) 40% 75%, var(--c4) 75%);
                        mask: radial-gradient(transparent 44%, #000 45%);
                      "
                      aria-hidden="true"
                    />
                  </div>
                </button>

                <!-- 标题行（支持原地行内编辑） -->
                <div class="flex items-center gap-1.5">
                  <input
                    v-if="renamingDashId === item.id"
                    ref="renameInputRef"
                    v-model="renamingDashTitle"
                    type="text"
                    class="h-[30px] flex-1 rounded-lg border border-primary bg-card px-2 text-[13.5px] font-semibold text-foreground focus:outline-none"
                    @blur="commitRenameDashboard(item)"
                    @keydown.enter.prevent="commitRenameDashboard(item)"
                    @keydown.escape.prevent="renamingDashId = ''"
                  />
                  <button
                    v-else
                    type="button"
                    class="min-w-0 flex-1 cursor-pointer truncate border-0 bg-transparent p-0 text-left text-[14px] font-semibold text-foreground hover:text-primary"
                    title="单击打开，双击原地改名"
                    @click="openDashboard(item.id)"
                    @dblclick.stop="beginRenameDashboard(item)"
                  >
                    {{ item.title }}
                  </button>

                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    class="size-7 text-muted-foreground"
                    title="原地重命名"
                    aria-label="重命名看板"
                    @click="beginRenameDashboard(item)"
                  >
                    <Pencil :size="13.5" />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    class="size-7 text-muted-foreground hover:text-destructive"
                    title="删除看板"
                    aria-label="删除看板"
                    @click="pendingDeleteDash = item"
                  >
                    <Trash2 :size="13.5" />
                  </Button>
                </div>

                <!-- 元信息行 -->
                <div class="flex items-center justify-between gap-2 text-xs text-muted-foreground">
                  <span class="truncate">{{ formatDateTime(item.updatedAt) }}</span>
                  <span class="as-status-badge" :class="statusBadgeMeta(item).cls">
                    {{ statusBadgeMeta(item).text }}
                  </span>
                </div>
              </article>

              <!-- 虚线新建空白看板卡 -->
              <button
                type="button"
                class="flex min-h-[186px] cursor-pointer flex-col items-center justify-center gap-2 rounded-[15px] border border-dashed border-border bg-transparent p-4 text-muted-foreground transition-all duration-200 hover:-translate-y-0.5 hover:border-primary hover:bg-accent hover:text-primary"
                @click="startDashboard('', true)"
              >
                <Plus :size="24" />
                <span class="text-[13.5px] font-medium">新建空白看板</span>
              </button>
            </div>
          </div>
        </section>

        <!-- 视图 3：我的文件（320px:1fr 左右双栏实时预览，融合个人文件与系统开放数据集） -->
        <section
          v-else-if="activeTab === 'files'"
          class="as-anim-view mx-auto flex h-full min-h-0 w-[min(100%,1180px)] flex-col overflow-hidden px-[clamp(18px,3.5vw,40px)] pt-5"
        >
          <div
            class="mb-3.5 flex flex-none flex-wrap items-end justify-between gap-3 border-b border-border pb-3"
          >
            <div>
              <h1 class="text-[21px] font-bold tracking-[-0.025em] text-foreground">
                我的文件与开放数据集
              </h1>
              <p class="mt-0.5 text-xs text-muted-foreground">
                个人上传表格自动转 Parquet 持久化隔离存储；点击左侧任意数据源即时预览字段与前 6
                行样例。
              </p>
            </div>
            <Button type="button" size="sm" class="h-8.5" @click="createDashboardFromPreview">
              <Plus :size="14" />
              <span>以此数据新建看板</span>
            </Button>
          </div>

          <div class="as-thin-scroll min-h-0 flex-1 overflow-y-auto pb-[26px]">
            <div
              class="grid grid-cols-[minmax(264px,320px)_minmax(0,1fr)] items-start gap-[18px] max-[1040px]:grid-cols-1"
            >
              <!-- 左栏：虚线上传区 + 个人文件列表 + 内置与系统开放库 -->
              <div
                class="flex flex-col gap-3 rounded-[14px] border border-border bg-card p-3.5 shadow-[var(--as-shadow-card)]"
              >
                <button
                  type="button"
                  class="flex w-full cursor-pointer items-center justify-center gap-2 rounded-[11px] border-[1.5px] border-dashed border-primary bg-accent px-3 py-[13px] text-[13px] font-semibold text-primary transition-all hover:-translate-y-px hover:brightness-[0.98]"
                  :disabled="uploading"
                  @click="triggerUploadPicker"
                >
                  <Upload :size="15" />
                  <span>{{ uploading ? '上传并解析中…' : '上传 Excel / CSV' }}</span>
                </button>

                <div class="space-y-2">
                  <div
                    class="flex items-center justify-between px-1 text-xs font-semibold text-muted-foreground"
                  >
                    <span>个人文件（{{ files.length }}）</span>
                  </div>
                  <div
                    v-if="!auth.isAuthenticated"
                    class="rounded-lg border border-dashed border-border p-3 text-center text-xs text-muted-foreground"
                  >
                    登录后可上传并私有存储个人表格
                  </div>
                  <div
                    v-else-if="files.length === 0"
                    class="rounded-lg border border-dashed border-border p-3 text-center text-xs text-muted-foreground"
                  >
                    暂无个人文件，点击上方虚线框上传
                  </div>
                  <div
                    v-for="file in files"
                    :key="file.id"
                    role="button"
                    tabindex="0"
                    class="flex cursor-pointer items-center gap-2.5 rounded-[10px] border px-[11px] py-[9px] transition-all hover:translate-x-[2px]"
                    :class="
                      selectedFileSourceKey === `file:${file.id}`
                        ? 'border-primary bg-accent'
                        : 'border-border bg-card hover:border-primary/50'
                    "
                    @click="selectedFileSourceKey = `file:${file.id}`"
                    @keydown.enter="selectedFileSourceKey = `file:${file.id}`"
                  >
                    <div
                      class="flex size-[34px] shrink-0 items-center justify-center rounded-[9px] bg-[color-mix(in_srgb,var(--success)_11%,var(--card))] text-[var(--success)]"
                    >
                      <FileSpreadsheet :size="16" />
                    </div>
                    <div class="min-w-0 flex-1">
                      <div class="truncate text-[13px] font-semibold text-foreground">
                        {{ file.name || '未命名文件' }}
                      </div>
                      <div class="truncate text-[11.5px] text-muted-foreground">
                        {{ file.sheets[0]?.rowCount ?? 0 }} 行 ·
                        {{ file.sheets[0]?.columns.length ?? 0 }} 列
                      </div>
                    </div>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      class="size-7 text-muted-foreground hover:text-destructive"
                      title="删除文件"
                      aria-label="删除文件"
                      @click.stop="pendingDeleteFile = file"
                    >
                      <Trash2 :size="13.5" />
                    </Button>
                  </div>
                </div>

                <hr class="border-border" />

                <!-- 分组 2：内置样例与系统开放数据集 -->
                <div class="space-y-2">
                  <div class="px-1 text-xs font-semibold text-muted-foreground">
                    内置与开放数据集（{{ systemDatasets.length + 1 }}）
                  </div>

                  <button
                    type="button"
                    class="flex w-full cursor-pointer items-center gap-2.5 rounded-[10px] border px-[11px] py-[9px] text-left transition-all hover:translate-x-[2px]"
                    :class="
                      selectedFileSourceKey === `sample:${SAMPLE_DATASET_ID}`
                        ? 'border-primary bg-accent'
                        : 'border-border bg-card hover:border-primary/50'
                    "
                    @click="selectedFileSourceKey = `sample:${SAMPLE_DATASET_ID}`"
                  >
                    <div
                      class="flex size-[34px] shrink-0 items-center justify-center rounded-[9px] bg-accent text-primary"
                    >
                      <FileSpreadsheet :size="16" />
                    </div>
                    <div class="min-w-0 flex-1">
                      <div class="truncate text-[13px] font-semibold text-foreground">
                        {{ SAMPLE_DATASET_DESCRIPTOR.name }}
                      </div>
                      <div class="truncate text-[11.5px] text-muted-foreground">
                        内置样例 · 96 行
                      </div>
                    </div>
                  </button>

                  <button
                    v-for="ds in systemDatasets"
                    :key="ds.id"
                    type="button"
                    class="flex w-full cursor-pointer items-center gap-2.5 rounded-[10px] border px-[11px] py-[9px] text-left transition-all hover:translate-x-[2px]"
                    :class="
                      selectedFileSourceKey === `ds:${ds.id}`
                        ? 'border-primary bg-accent'
                        : 'border-border bg-card hover:border-primary/50'
                    "
                    @click="selectedFileSourceKey = `ds:${ds.id}`"
                  >
                    <div
                      class="flex size-[34px] shrink-0 items-center justify-center rounded-[9px] bg-accent text-primary"
                    >
                      <Database :size="16" />
                    </div>
                    <div class="min-w-0 flex-1">
                      <div class="truncate text-[13px] font-semibold text-foreground">
                        {{ ds.name }}
                      </div>
                      <div class="truncate text-[11.5px] text-muted-foreground">
                        系统开放 · 只读 · {{ ds.allowedColumns.length }} 列
                      </div>
                    </div>
                  </button>
                </div>
              </div>

              <!-- 右栏：实时字段 Schema 与前 6 行样例预览 -->
              <div
                class="flex min-w-0 flex-col gap-3.5 rounded-[14px] border border-border bg-card p-4 shadow-[var(--as-shadow-card)]"
              >
                <div class="flex flex-wrap items-start justify-between gap-2">
                  <div class="min-w-0">
                    <div class="flex flex-wrap items-center gap-2">
                      <h2 class="truncate text-[16.5px] font-bold text-foreground">
                        {{ activePreviewItem.title }}
                      </h2>
                      <Badge variant="secondary">{{ activePreviewItem.badge }}</Badge>
                    </div>
                    <p class="mt-1 text-xs text-muted-foreground">
                      {{ activePreviewItem.subtitle }}
                    </p>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    class="h-7.5 text-xs"
                    @click="usePreviewAsStartDataset"
                  >
                    设为创作数据源
                  </Button>
                </div>

                <div v-if="activePreviewItem.isSystem" class="as-notice">
                  该数据源由管理员从外部业务库受控开放，仅限白名单字段只读查询，<strong>禁止创建匿名外部分享链接</strong>。
                </div>

                <!-- 字段 Schema 胶囊（# 数值 / T 文本） -->
                <div class="space-y-1.5">
                  <div class="text-xs font-semibold text-muted-foreground">
                    开放字段（{{ activePreviewItem.columns.length }}）
                  </div>
                  <div class="flex flex-wrap gap-1.5">
                    <span
                      v-for="col in activePreviewItem.columns"
                      :key="col.name"
                      class="inline-flex items-center gap-1 rounded-[7px] border border-border bg-secondary px-2 py-0.5 text-xs text-foreground"
                    >
                      <Hash v-if="col.isNum" :size="12" class="text-[var(--c1)]" />
                      <Type v-else :size="12" class="text-[var(--c3)]" />
                      <span>{{ col.name }}</span>
                    </span>
                  </div>
                </div>

                <!-- 前 6 行实时样例表 -->
                <div class="space-y-1.5">
                  <div class="flex items-center justify-between text-xs text-muted-foreground">
                    <span class="font-semibold">实时样例数据（前 6 行）</span>
                    <span v-if="filePreviewData">共 {{ filePreviewData.total }} 行</span>
                  </div>

                  <div
                    v-if="filePreviewLoading"
                    class="rounded-xl border border-border py-10 text-center text-xs text-muted-foreground"
                  >
                    正在加载样例数据…
                  </div>
                  <div
                    v-else-if="filePreviewData && filePreviewData.columns.length > 0"
                    class="as-thin-scroll overflow-x-auto rounded-xl border border-border"
                  >
                    <table class="w-full border-collapse text-left text-[13px] whitespace-nowrap">
                      <thead>
                        <tr class="bg-secondary text-xs text-muted-foreground">
                          <th
                            v-for="col in filePreviewData.columns"
                            :key="col"
                            class="border-b border-border px-3 py-2 font-medium"
                          >
                            {{ col }}
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr
                          v-for="(row, rIdx) in filePreviewData.rows"
                          :key="rIdx"
                          class="border-b border-border last:border-b-0 hover:bg-accent/50"
                        >
                          <td
                            v-for="(cell, cIdx) in row"
                            :key="cIdx"
                            class="px-3 py-2 text-foreground"
                          >
                            {{ cell ?? '—' }}
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  <div
                    v-else
                    class="rounded-xl border border-dashed border-border py-8 text-center text-xs text-muted-foreground"
                  >
                    暂无可展示的样例行数据
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        <!-- 视图 4：智能体（单栏 / 1fr:352px 右侧原地配置抽屉） -->
        <section
          v-else-if="activeTab === 'agents'"
          class="as-anim-view mx-auto flex h-full min-h-0 w-[min(100%,1180px)] flex-col overflow-hidden px-[clamp(18px,3.5vw,40px)] pt-5"
        >
          <div
            class="mb-3.5 flex flex-none flex-wrap items-end justify-between gap-3 border-b border-border pb-3"
          >
            <div>
              <h1 class="text-[21px] font-bold tracking-[-0.025em] text-foreground">智能体</h1>
              <p class="mt-0.5 text-xs text-muted-foreground">
                系统内置智能体全站可用；个人智能体仅本人可见，点击右侧原地滑入配置抽屉。
              </p>
            </div>
            <Button
              v-if="auth.isAuthenticated"
              type="button"
              size="sm"
              class="h-8.5"
              @click="openCreateAgentDrawer"
            >
              <Plus :size="14" />
              <span>新建个人智能体</span>
            </Button>
          </div>

          <div class="as-thin-scroll min-h-0 flex-1 overflow-y-auto pb-[26px]">
            <div
              v-if="!auth.isAuthenticated"
              class="rounded-[15px] border border-dashed border-border py-16 text-center text-sm text-muted-foreground"
            >
              请先登录查看与定制个人智能体。
            </div>

            <div
              v-else
              class="grid items-start gap-[18px]"
              :class="
                agentDrawerOpen
                  ? 'grid-cols-[minmax(0,1fr)_352px] max-[1040px]:grid-cols-1'
                  : 'grid-cols-1'
              "
            >
              <!-- 左侧智能体分组卡片 -->
              <div class="space-y-5">
                <div class="space-y-2.5">
                  <div class="text-xs font-semibold text-muted-foreground">
                    个人智能体（{{ personalAgents.length }}）
                  </div>
                  <div
                    v-if="personalAgents.length === 0"
                    class="rounded-xl border border-dashed border-border p-6 text-center text-xs text-muted-foreground"
                  >
                    暂无个人智能体，点击右上角「新建个人智能体」定制专属口径。
                  </div>
                  <div v-else class="grid grid-cols-[repeat(auto-fill,minmax(256px,1fr))] gap-3.5">
                    <article
                      v-for="ag in personalAgents"
                      :key="ag.id"
                      class="flex flex-col gap-2.5 rounded-[14px] border bg-card p-[15px] transition-all hover:-translate-y-0.5 hover:border-primary/45 hover:shadow-[0_8px_22px_rgba(21,34,77,0.06)]"
                      :class="
                        selectedAgentId === ag.id
                          ? 'border-primary shadow-[0_0_0_1px_color-mix(in_srgb,var(--primary)_30%,transparent)]'
                          : 'border-border'
                      "
                    >
                      <div class="flex items-center gap-2.5">
                        <div
                          class="flex size-[34px] shrink-0 items-center justify-center rounded-[9px] bg-accent text-primary"
                        >
                          <Bot :size="16" />
                        </div>
                        <div class="min-w-0 flex-1">
                          <div class="truncate text-[14px] font-semibold text-foreground">
                            {{ ag.name }}
                          </div>
                          <div class="text-[11.5px] text-muted-foreground">个人专属</div>
                        </div>
                        <Badge variant="outline">个人</Badge>
                      </div>
                      <p class="min-h-[36px] text-[13px] leading-relaxed text-muted-foreground">
                        {{ ag.description || '定制个人业务口径与默认看板编排风格。' }}
                      </p>
                      <div class="mt-auto flex items-center justify-between gap-2 pt-1">
                        <Button
                          type="button"
                          size="mini"
                          variant="outline"
                          @click="
                            () => {
                              selectedAgentId = ag.id
                              switchTab('create')
                              showToast(`已切换协作智能体为「${ag.name}」`)
                            }
                          "
                        >
                          用它创作
                        </Button>
                        <div class="flex items-center gap-1">
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            class="size-7"
                            title="编辑智能体"
                            aria-label="编辑智能体"
                            @click="openEditAgentDrawer(ag)"
                          >
                            <Pencil :size="13.5" />
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            class="size-7 hover:text-destructive"
                            title="删除智能体"
                            aria-label="删除智能体"
                            @click="pendingDeleteAgent = ag"
                          >
                            <Trash2 :size="13.5" />
                          </Button>
                        </div>
                      </div>
                    </article>
                  </div>
                </div>

                <div class="space-y-2.5">
                  <div class="text-xs font-semibold text-muted-foreground">
                    系统内置智能体（{{ builtinAgents.length }}）
                  </div>
                  <div class="grid grid-cols-[repeat(auto-fill,minmax(256px,1fr))] gap-3.5">
                    <article
                      v-for="ag in builtinAgents"
                      :key="ag.id"
                      class="flex flex-col gap-2.5 rounded-[14px] border bg-card p-[15px] transition-all hover:-translate-y-0.5 hover:border-primary/45 hover:shadow-[0_8px_22px_rgba(21,34,77,0.06)]"
                      :class="
                        selectedAgentId === ag.id
                          ? 'border-primary shadow-[0_0_0_1px_color-mix(in_srgb,var(--primary)_30%,transparent)]'
                          : 'border-border'
                      "
                    >
                      <div class="flex items-center gap-2.5">
                        <div
                          class="flex size-[34px] shrink-0 items-center justify-center rounded-[9px] bg-accent text-primary"
                        >
                          <Sparkles :size="16" />
                        </div>
                        <div class="min-w-0 flex-1">
                          <div class="truncate text-[14px] font-semibold text-foreground">
                            {{ ag.name }}
                          </div>
                          <div class="text-[11.5px] text-muted-foreground">系统内置 · 只读</div>
                        </div>
                        <Badge variant="secondary">内置</Badge>
                      </div>
                      <p class="min-h-[36px] text-[13px] leading-relaxed text-muted-foreground">
                        {{ ag.description || '标准数据分析与 12 列看板编排助手。' }}
                      </p>
                      <div class="mt-auto pt-1">
                        <Button
                          type="button"
                          size="mini"
                          variant="outline"
                          @click="
                            () => {
                              selectedAgentId = ag.id
                              switchTab('create')
                              showToast(`已切换协作智能体为「${ag.name}」`)
                            }
                          "
                        >
                          用它创作
                        </Button>
                      </div>
                    </article>
                  </div>
                </div>
              </div>

              <!-- 右侧 352px 原地配置抽屉（零弹窗） -->
              <aside
                v-if="agentDrawerOpen"
                class="as-drawer-enter flex flex-col gap-3 rounded-[14px] border border-border bg-card p-4 shadow-[var(--as-shadow-panel)]"
              >
                <div class="flex items-center justify-between border-b border-border pb-2.5">
                  <h2 class="text-[14px] font-bold text-foreground">
                    {{ editingAgentId ? '编辑个人智能体' : '新建个人智能体' }}
                  </h2>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    class="size-7"
                    aria-label="关闭抽屉"
                    @click="agentDrawerOpen = false"
                  >
                    <X :size="15" />
                  </Button>
                </div>

                <form class="flex flex-col gap-3" @submit.prevent="saveAgentDrawer">
                  <FormField label="名称" compact>
                    <Input
                      :model-value="agentForm.name"
                      placeholder="如：销售复盘助手"
                      @update:model-value="(v) => (agentForm.name = v)"
                    />
                  </FormField>
                  <FormField label="一句话简介" compact>
                    <Input
                      :model-value="agentForm.description"
                      placeholder="简述擅长分析领域与输出风格"
                      @update:model-value="(v) => (agentForm.description = v)"
                    />
                  </FormField>
                  <FormField label="系统提示词" compact>
                    <Textarea
                      :model-value="agentForm.systemPrompt"
                      :rows="4"
                      placeholder="定义默认指标口径、图表偏好与字段别名约定"
                      @update:model-value="(v) => (agentForm.systemPrompt = v)"
                    />
                  </FormField>
                  <FormField label="业务知识补充（每行一条）" compact>
                    <Textarea
                      :model-value="agentForm.knowledgeText"
                      :rows="3"
                      placeholder="如：华东区包含上海、江苏、浙江"
                      @update:model-value="(v) => (agentForm.knowledgeText = v)"
                    />
                  </FormField>
                  <div class="flex justify-end gap-2 pt-1">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      @click="agentDrawerOpen = false"
                    >
                      取消
                    </Button>
                    <Button type="submit" size="sm">保存</Button>
                  </div>
                </form>
              </aside>
            </div>
          </div>
        </section>

        <!-- 视图 5：我的分享 -->
        <section
          v-else-if="activeTab === 'shares'"
          class="as-anim-view mx-auto flex h-full min-h-0 w-[min(100%,1180px)] flex-col overflow-hidden px-[clamp(18px,3.5vw,40px)] pt-5"
        >
          <div class="mb-3.5 flex-none border-b border-border pb-3">
            <h1 class="text-[21px] font-bold tracking-[-0.025em] text-foreground">我的分享</h1>
            <p class="mt-0.5 text-xs text-muted-foreground">
              集中管理全部冻结数据快照的对外只读分享链接，随时切换访客视角检查、复制或关闭撤销。
            </p>
          </div>

          <div class="as-thin-scroll min-h-0 flex-1 overflow-y-auto pb-[26px]">
            <div
              v-if="!auth.isAuthenticated"
              class="rounded-[15px] border border-dashed border-border py-16 text-center text-sm text-muted-foreground"
            >
              请先登录管理你的只读分享链接。
            </div>
            <div
              v-else-if="myShares.length === 0"
              class="rounded-[15px] border border-dashed border-border py-16 text-center text-sm text-muted-foreground"
            >
              暂无分享链接。在看板编辑器顶栏点击「发布」即可生成首个锁定主题的只读快照链接。
            </div>
            <div
              v-else
              class="rounded-[14px] border border-border bg-card px-4 shadow-[var(--as-shadow-card)]"
            >
              <div
                v-for="sh in myShares"
                :key="sh.id"
                class="flex flex-wrap items-center gap-3 border-b border-border py-3 last:border-b-0"
              >
                <div
                  class="flex size-[34px] shrink-0 items-center justify-center rounded-[9px] bg-accent text-primary"
                >
                  <Link2 :size="16" />
                </div>
                <div class="min-w-0 flex-1">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="truncate text-[13.5px] font-semibold text-foreground">
                      {{ sh.dashboardTitle }} · V{{ sh.versionNumber }}
                    </span>
                    <Badge variant="secondary">
                      {{ sh.publishedAccent }} · {{ sh.publishedMode === 'dark' ? '深色' : '浅色' }}
                    </Badge>
                    <Badge :variant="sh.status === 'active' ? 'success' : 'destructive'">
                      {{
                        sh.status === 'active'
                          ? '有效'
                          : sh.status === 'expired'
                            ? '已过期'
                            : '已关闭'
                      }}
                    </Badge>
                    <Badge v-if="sh.hasPassword" variant="outline">密码保护</Badge>
                  </div>
                  <div class="mt-0.5 truncate text-xs text-muted-foreground">
                    {{ sh.hasPassword ? '需密码校验' : '免密访问' }}
                    ·
                    {{ sh.expiresAt ? `有效期至 ${formatDateTime(sh.expiresAt)}` : '长期有效' }}
                    · {{ sh.shareUrl }}
                  </div>
                </div>
                <div class="flex items-center gap-1.5">
                  <Button
                    type="button"
                    size="mini"
                    variant="outline"
                    :disabled="sh.status !== 'active' || !sh.shareUrl"
                    @click="router.push(sh.shareUrl)"
                  >
                    <ExternalLink :size="12" />
                    <span>访客视角</span>
                  </Button>
                  <Button
                    type="button"
                    size="mini"
                    variant="outline"
                    :disabled="sh.status !== 'active' || !sh.shareUrl"
                    @click="copyStudioShareUrl(sh)"
                  >
                    <Check
                      v-if="copiedShareId === sh.id"
                      :size="12"
                      class="text-[var(--success)]"
                    />
                    <Copy v-else :size="12" />
                    <span>{{ copiedShareId === sh.id ? '已复制' : '复制' }}</span>
                  </Button>
                  <Button
                    v-if="sh.status === 'active'"
                    type="button"
                    size="mini"
                    variant="ghost"
                    class="text-destructive hover:text-destructive"
                    @click="pendingRevokeShare = sh"
                  >
                    关闭
                  </Button>
                </div>
              </div>
            </div>
          </div>
        </section>

        <!-- 视图 6：系统管理（五类平级标签 + 安全边界提示 + 右侧 352px 配置抽屉） -->
        <section
          v-else-if="activeTab === 'admin' && auth.isAdmin"
          class="as-anim-view mx-auto flex h-full min-h-0 w-[min(100%,1180px)] flex-col overflow-hidden px-[clamp(18px,3.5vw,40px)] pt-5"
        >
          <div
            class="mb-3.5 flex flex-none flex-wrap items-end justify-between gap-3 border-b border-border pb-3"
          >
            <div>
              <h1 class="text-[21px] font-bold tracking-[-0.025em] text-foreground">系统管理</h1>
              <p class="mt-0.5 text-xs text-muted-foreground">
                管理员统一维护用户启停、外部数据库连接、开放数据集、系统模型与内置智能体。
              </p>
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <div class="as-seg">
                <button
                  type="button"
                  :class="{ on: adminSubTab === 'users' }"
                  @click="
                    () => {
                      adminSubTab = 'users'
                      adminDrawerOpen = false
                    }
                  "
                >
                  用户
                </button>
                <button
                  type="button"
                  :class="{ on: adminSubTab === 'sources' }"
                  @click="adminSubTab = 'sources'"
                >
                  数据库连接
                </button>
                <button
                  type="button"
                  :class="{ on: adminSubTab === 'datasets' }"
                  @click="
                    () => {
                      adminSubTab = 'datasets'
                      adminDrawerOpen = false
                    }
                  "
                >
                  开放数据集
                </button>
                <button
                  type="button"
                  :class="{ on: adminSubTab === 'models' }"
                  @click="
                    () => {
                      adminSubTab = 'models'
                      adminDrawerOpen = false
                    }
                  "
                >
                  AI 模型
                </button>
                <button
                  type="button"
                  :class="{ on: adminSubTab === 'agents' }"
                  @click="
                    () => {
                      adminSubTab = 'agents'
                      adminDrawerOpen = false
                    }
                  "
                >
                  内置智能体
                </button>
              </div>
              <Button
                v-if="adminSubTab !== 'users'"
                type="button"
                size="sm"
                class="h-8"
                @click="adminDrawerOpen = true"
              >
                <Plus :size="14" />
                <span>
                  {{
                    adminSubTab === 'sources'
                      ? '新增连接'
                      : adminSubTab === 'datasets'
                        ? '新增数据集'
                        : adminSubTab === 'models'
                          ? '新增模型'
                          : '新增内置智能体'
                  }}
                </span>
              </Button>
            </div>
          </div>

          <div class="as-thin-scroll min-h-0 flex-1 space-y-3.5 overflow-y-auto pb-[26px]">
            <div class="as-notice flex items-center gap-2">
              <ShieldCheck :size="16" class="shrink-0 text-primary" />
              <span>{{ adminNoticeMap[adminSubTab] }}</span>
            </div>

            <div
              class="grid items-start gap-[18px]"
              :class="
                adminDrawerOpen && adminSubTab !== 'users'
                  ? 'grid-cols-[minmax(0,1fr)_352px] max-[1040px]:grid-cols-1'
                  : 'grid-cols-1'
              "
            >
              <!-- 左侧列表卡片 -->
              <div
                class="rounded-[14px] border border-border bg-card px-4 shadow-[var(--as-shadow-card)]"
              >
                <!-- 1. 用户列表 -->
                <template v-if="adminSubTab === 'users'">
                  <div
                    v-for="u in adminUsers"
                    :key="u.id"
                    class="flex items-center gap-3 border-b border-border py-3 last:border-b-0"
                  >
                    <div
                      class="flex size-[34px] shrink-0 items-center justify-center rounded-[9px] bg-accent text-primary"
                    >
                      <UserCheck :size="16" />
                    </div>
                    <div class="min-w-0 flex-1">
                      <div class="flex items-center gap-2">
                        <span class="font-semibold text-foreground">{{ u.username }}</span>
                        <Badge variant="outline">
                          {{ u.role === 'admin' ? '管理员' : '普通用户' }}
                        </Badge>
                        <Badge :variant="u.isActive ? 'success' : 'destructive'">
                          {{ u.isActive ? '正常' : '已停用' }}
                        </Badge>
                      </div>
                      <div class="text-xs text-muted-foreground">
                        显示名：{{ u.displayName || '未设置' }}
                      </div>
                    </div>
                    <Button
                      v-if="u.id !== auth.user?.id"
                      type="button"
                      size="mini"
                      :variant="u.isActive ? 'ghost' : 'outline'"
                      :class="u.isActive && 'text-destructive hover:text-destructive'"
                      @click="toggleUserActive(u)"
                    >
                      {{ u.isActive ? '停用账号' : '恢复启用' }}
                    </Button>
                  </div>
                </template>

                <!-- 2. 数据库连接 -->
                <template v-else-if="adminSubTab === 'sources'">
                  <div
                    v-if="adminSources.length === 0"
                    class="py-12 text-center text-xs text-muted-foreground"
                  >
                    暂未配置外部数据库连接，点击右上角「新增连接」接入只读 PostgreSQL / MySQL。
                  </div>
                  <div
                    v-for="src in adminSources"
                    :key="src.id"
                    class="flex items-center gap-3 border-b border-border py-3 last:border-b-0"
                  >
                    <div
                      class="flex size-[34px] shrink-0 items-center justify-center rounded-[9px] bg-accent text-primary"
                    >
                      <Plug :size="16" />
                    </div>
                    <div class="min-w-0 flex-1">
                      <div class="flex items-center gap-2">
                        <span class="font-semibold text-foreground">{{ src.name }}</span>
                        <Badge variant="secondary">{{ src.dbType.toUpperCase() }}</Badge>
                      </div>
                      <div class="text-xs text-muted-foreground">
                        {{ src.host }}:{{ src.port }} / {{ src.databaseName }}
                      </div>
                    </div>
                    <div class="flex shrink-0 items-center gap-1">
                      <Button
                        type="button"
                        size="mini"
                        variant="outline"
                        :disabled="testingSourceId === src.id"
                        @click="testAdminSource(src)"
                      >
                        {{ testingSourceId === src.id ? '测试中…' : '测试连接' }}
                      </Button>
                      <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        class="size-7 hover:text-destructive"
                        aria-label="删除数据库连接"
                        @click="deleteAdminSource(src)"
                      >
                        <Trash2 :size="13.5" />
                      </Button>
                    </div>
                  </div>
                </template>

                <!-- 3. 开放数据集 -->
                <template v-else-if="adminSubTab === 'datasets'">
                  <div
                    v-if="systemDatasets.length === 0"
                    class="py-12 text-center text-xs text-muted-foreground"
                  >
                    当前暂无对外开放的外部业务数据集，点击右上角「新增数据集」按白名单字段开放。
                  </div>
                  <div
                    v-for="ds in systemDatasets"
                    :key="ds.id"
                    class="flex items-center gap-3 border-b border-border py-3 last:border-b-0"
                  >
                    <div
                      class="flex size-[34px] shrink-0 items-center justify-center rounded-[9px] bg-accent text-primary"
                    >
                      <Database :size="16" />
                    </div>
                    <div class="min-w-0 flex-1">
                      <div class="font-semibold text-foreground">{{ ds.name }}</div>
                      <div class="truncate text-xs text-muted-foreground">
                        白名单列（{{ ds.allowedColumns.length }}）：{{
                          ds.allowedColumns.join('、')
                        }}
                      </div>
                    </div>
                    <Badge variant="secondary">系统只读</Badge>
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      class="size-7 hover:text-destructive"
                      aria-label="删除开放数据集"
                      @click="deleteAdminDataset(ds)"
                    >
                      <Trash2 :size="13.5" />
                    </Button>
                  </div>
                </template>

                <!-- 4. AI 模型 -->
                <template v-else-if="adminSubTab === 'models'">
                  <div
                    v-if="adminModels.length === 0"
                    class="py-12 text-center text-xs text-muted-foreground"
                  >
                    暂未配置系统 AI 模型，点击右上角「新增模型」原地配置 OpenAI 兼容服务。
                  </div>
                  <div
                    v-for="m in adminModels"
                    :key="m.id"
                    class="flex items-center gap-3 border-b border-border py-3 last:border-b-0"
                  >
                    <div
                      class="flex size-[34px] shrink-0 items-center justify-center rounded-[9px] bg-accent text-primary"
                    >
                      <Cpu :size="16" />
                    </div>
                    <div class="min-w-0 flex-1">
                      <div class="flex items-center gap-2">
                        <span class="font-semibold text-foreground">{{ m.name }}</span>
                        <Badge v-if="m.isDefault" variant="secondary">默认</Badge>
                      </div>
                      <div class="truncate text-xs text-muted-foreground">
                        {{ m.model }} · {{ m.baseUrl }}
                      </div>
                    </div>
                    <div class="flex shrink-0 items-center gap-1">
                      <Button
                        type="button"
                        size="mini"
                        variant="outline"
                        :disabled="testingModelId === m.id"
                        @click="testAdminModel(m)"
                      >
                        {{ testingModelId === m.id ? '测试中…' : '测试连接' }}
                      </Button>
                      <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        class="size-7 hover:text-destructive"
                        aria-label="删除系统模型"
                        @click="deleteAdminModel(m)"
                      >
                        <Trash2 :size="13.5" />
                      </Button>
                    </div>
                  </div>
                </template>

                <!-- 5. 内置智能体 -->
                <template v-else>
                  <div
                    v-if="adminBuiltinAgents.length === 0"
                    class="py-12 text-center text-xs text-muted-foreground"
                  >
                    暂无内置智能体，点击右上角「新增内置智能体」创建全站默认分析助手。
                  </div>
                  <div
                    v-for="ag in adminBuiltinAgents"
                    :key="ag.id"
                    class="flex items-center gap-3 border-b border-border py-3 last:border-b-0"
                  >
                    <div
                      class="flex size-[34px] shrink-0 items-center justify-center rounded-[9px] bg-accent text-primary"
                    >
                      <Bot :size="16" />
                    </div>
                    <div class="min-w-0 flex-1">
                      <div class="font-semibold text-foreground">{{ ag.name }}</div>
                      <div class="truncate text-xs text-muted-foreground">
                        {{ ag.description || '系统内置智能体' }}
                      </div>
                    </div>
                    <Badge variant="secondary">内置</Badge>
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      class="size-7 hover:text-destructive"
                      aria-label="删除内置智能体"
                      @click="deleteAdminBuiltinAgent(ag)"
                    >
                      <Trash2 :size="13.5" />
                    </Button>
                  </div>
                </template>
              </div>

              <!-- 右侧 352px 系统管理配置抽屉（按当前子标签页动态切换） -->
              <aside
                v-if="adminDrawerOpen && adminSubTab !== 'users'"
                class="as-drawer-enter flex flex-col gap-3 rounded-[14px] border border-border bg-card p-4 shadow-[var(--as-shadow-panel)]"
              >
                <div class="flex items-center justify-between border-b border-border pb-2.5">
                  <h2 class="text-[14px] font-bold text-foreground">
                    {{
                      adminSubTab === 'sources'
                        ? '新增只读数据库连接'
                        : adminSubTab === 'datasets'
                          ? '新增系统开放数据集'
                          : adminSubTab === 'models'
                            ? '新增系统 AI 模型'
                            : '新增系统内置智能体'
                    }}
                  </h2>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    class="size-7"
                    aria-label="关闭抽屉"
                    @click="adminDrawerOpen = false"
                  >
                    <X :size="15" />
                  </Button>
                </div>

                <!-- 抽屉表单 1：数据库连接 -->
                <form
                  v-if="adminSubTab === 'sources'"
                  class="flex flex-col gap-2.5"
                  @submit.prevent="saveAdminSource"
                >
                  <FormField label="连接名称" compact>
                    <Input
                      :model-value="sourceForm.name"
                      placeholder="如：零售分析只读库"
                      @update:model-value="(v) => (sourceForm.name = v)"
                    />
                  </FormField>
                  <FormField label="数据库类型" compact>
                    <div class="as-seg">
                      <button
                        type="button"
                        :class="{ on: sourceForm.dbType === 'postgresql' }"
                        @click="
                          () => {
                            sourceForm.dbType = 'postgresql'
                            sourceForm.port = 5432
                          }
                        "
                      >
                        PostgreSQL
                      </button>
                      <button
                        type="button"
                        :class="{ on: sourceForm.dbType === 'mysql' }"
                        @click="
                          () => {
                            sourceForm.dbType = 'mysql'
                            sourceForm.port = 3306
                          }
                        "
                      >
                        MySQL
                      </button>
                    </div>
                  </FormField>
                  <div class="grid grid-cols-3 gap-2">
                    <div class="col-span-2">
                      <FormField label="主机" compact>
                        <Input
                          :model-value="sourceForm.host"
                          @update:model-value="(v) => (sourceForm.host = v)"
                        />
                      </FormField>
                    </div>
                    <FormField label="端口" compact>
                      <Input
                        :model-value="String(sourceForm.port)"
                        type="number"
                        @update:model-value="(v) => (sourceForm.port = Number(v) || 5432)"
                      />
                    </FormField>
                  </div>
                  <FormField label="数据库名" compact>
                    <Input
                      :model-value="sourceForm.databaseName"
                      placeholder="analytics"
                      @update:model-value="(v) => (sourceForm.databaseName = v)"
                    />
                  </FormField>
                  <FormField label="只读账号" compact>
                    <Input
                      :model-value="sourceForm.username"
                      placeholder="readonly_user"
                      @update:model-value="(v) => (sourceForm.username = v)"
                    />
                  </FormField>
                  <FormField label="密码（保存后永不回显）" compact>
                    <Input
                      :model-value="sourceForm.password"
                      type="password"
                      autocomplete="new-password"
                      @update:model-value="(v) => (sourceForm.password = v)"
                    />
                  </FormField>
                  <div class="flex justify-end gap-2 pt-1">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      @click="adminDrawerOpen = false"
                    >
                      取消
                    </Button>
                    <Button type="submit" size="sm" :disabled="savingAdmin">
                      {{ savingAdmin ? '保存中…' : '保存连接' }}
                    </Button>
                  </div>
                </form>

                <!-- 抽屉表单 2：开放数据集 -->
                <form
                  v-else-if="adminSubTab === 'datasets'"
                  class="flex flex-col gap-2.5"
                  @submit.prevent="saveAdminDataset"
                >
                  <FormField label="数据集名称" compact>
                    <Input
                      :model-value="datasetForm.name"
                      placeholder="如：华东销售只读汇总"
                      @update:model-value="(v) => (datasetForm.name = v)"
                    />
                  </FormField>
                  <FormField label="关联数据库连接" compact>
                    <select
                      v-model="datasetForm.dataSourceId"
                      class="h-9 w-full rounded-lg border border-border bg-card px-2.5 text-[13px] text-foreground"
                    >
                      <option value="">请选择外部连接</option>
                      <option v-for="src in adminSources" :key="src.id" :value="src.id">
                        {{ src.name }} ({{ src.dbType }})
                      </option>
                    </select>
                  </FormField>
                  <FormField label="数据表名" compact>
                    <Input
                      :model-value="datasetForm.tableName"
                      placeholder="sales_orders"
                      @update:model-value="(v) => (datasetForm.tableName = v)"
                    />
                  </FormField>
                  <FormField label="白名单开放列（逗号或换行分隔）" compact>
                    <Textarea
                      :model-value="datasetForm.allowedColumnsText"
                      :rows="3"
                      placeholder="月份, 地区, 客户, 金额"
                      @update:model-value="(v) => (datasetForm.allowedColumnsText = v)"
                    />
                  </FormField>
                  <FormField label="说明（可选）" compact>
                    <Input
                      :model-value="datasetForm.description"
                      placeholder="面向业务团队的只读口径说明"
                      @update:model-value="(v) => (datasetForm.description = v)"
                    />
                  </FormField>
                  <div class="flex justify-end gap-2 pt-1">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      @click="adminDrawerOpen = false"
                    >
                      取消
                    </Button>
                    <Button type="submit" size="sm" :disabled="savingAdmin">
                      {{ savingAdmin ? '保存中…' : '开放数据集' }}
                    </Button>
                  </div>
                </form>

                <!-- 抽屉表单 3：AI 模型 -->
                <form
                  v-else-if="adminSubTab === 'models'"
                  class="flex flex-col gap-2.5"
                  @submit.prevent="saveAdminModel"
                >
                  <FormField label="模型显示名" compact>
                    <Input
                      :model-value="modelForm.name"
                      placeholder="如：DeepSeek 分析模型"
                      @update:model-value="(v) => (modelForm.name = v)"
                    />
                  </FormField>
                  <FormField label="Base URL" compact>
                    <Input
                      :model-value="modelForm.baseUrl"
                      placeholder="https://api.openai.com/v1"
                      @update:model-value="(v) => (modelForm.baseUrl = v)"
                    />
                  </FormField>
                  <FormField label="模型 ID" compact>
                    <Input
                      :model-value="modelForm.model"
                      placeholder="gpt-4o-mini / deepseek-chat"
                      @update:model-value="(v) => (modelForm.model = v)"
                    />
                  </FormField>
                  <FormField label="API Key（加密落库永不回显）" compact>
                    <Input
                      :model-value="modelForm.apiKey"
                      type="password"
                      autocomplete="new-password"
                      placeholder="留空则改用下方环境变量"
                      @update:model-value="(v) => (modelForm.apiKey = v)"
                    />
                  </FormField>
                  <FormField label="密钥环境变量名（可选）" compact>
                    <Input
                      :model-value="modelForm.keyEnv"
                      placeholder="OPENAI_API_KEY"
                      @update:model-value="(v) => (modelForm.keyEnv = v)"
                    />
                  </FormField>
                  <label
                    class="flex cursor-pointer items-center justify-between rounded-[8px] border border-border px-2.5 py-2 text-xs text-foreground"
                  >
                    <span>设为平台默认模型</span>
                    <input v-model="modelForm.isDefault" type="checkbox" class="accent-primary" />
                  </label>
                  <div class="flex justify-end gap-2 pt-1">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      @click="adminDrawerOpen = false"
                    >
                      取消
                    </Button>
                    <Button type="submit" size="sm" :disabled="savingAdmin">
                      {{ savingAdmin ? '保存中…' : '保存模型' }}
                    </Button>
                  </div>
                </form>

                <!-- 抽屉表单 4：内置智能体 -->
                <form v-else class="flex flex-col gap-2.5" @submit.prevent="saveAdminBuiltinAgent">
                  <FormField label="内置智能体名称" compact>
                    <Input
                      :model-value="builtinAgentForm.name"
                      placeholder="如：销售经营分析助手"
                      @update:model-value="(v) => (builtinAgentForm.name = v)"
                    />
                  </FormField>
                  <FormField label="简介" compact>
                    <Input
                      :model-value="builtinAgentForm.description"
                      placeholder="面向全站用户的标准行业分析助手"
                      @update:model-value="(v) => (builtinAgentForm.description = v)"
                    />
                  </FormField>
                  <FormField label="绑定模型" compact>
                    <select
                      v-model="builtinAgentForm.modelId"
                      class="h-9 w-full rounded-lg border border-border bg-card px-2.5 text-[13px] text-foreground"
                    >
                      <option value="">跟随平台默认模型</option>
                      <option value="offline">离线确定性规则</option>
                      <option v-for="m in adminModels" :key="m.id" :value="m.id">
                        {{ m.name }} ({{ m.model }})
                      </option>
                    </select>
                  </FormField>
                  <FormField label="系统提示词" compact>
                    <Textarea
                      :model-value="builtinAgentForm.systemPrompt"
                      :rows="4"
                      placeholder="定义默认看板编排偏好与字段语义约定"
                      @update:model-value="(v) => (builtinAgentForm.systemPrompt = v)"
                    />
                  </FormField>
                  <div class="flex justify-end gap-2 pt-1">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      @click="adminDrawerOpen = false"
                    >
                      取消
                    </Button>
                    <Button type="submit" size="sm" :disabled="savingAdmin">
                      {{ savingAdmin ? '保存中…' : '保存内置智能体' }}
                    </Button>
                  </div>
                </form>
              </aside>
            </div>
          </div>
        </section>
      </main>
    </div>

    <!-- 登录 / 注册弹窗 -->
    <AuthDialog v-model:open="authDialogOpen" @success="refreshWorkspaceData" />

    <!-- 阻断弹窗 1：删除看板确认 -->
    <AlertDialog
      :open="Boolean(pendingDeleteDash)"
      @update:open="(v) => !v && (pendingDeleteDash = null)"
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>确认删除看板「{{ pendingDeleteDash?.title }}」？</AlertDialogTitle>
          <AlertDialogDescription>
            删除后将同步移除该看板的草稿与历史版本。
            <template v-if="(pendingDeleteDash?.activeShareCount ?? 0) > 0">
              当前有 {{ pendingDeleteDash?.activeShareCount }} 条有效分享链接将立即失效。
            </template>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>取消</AlertDialogCancel>
          <AlertDialogAction @click="confirmDeleteDashboard">确认删除</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>

    <!-- 阻断弹窗 2：删除个人文件确认 -->
    <AlertDialog
      :open="Boolean(pendingDeleteFile)"
      @update:open="(v) => !v && (pendingDeleteFile = null)"
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle> 确认删除文件「{{ pendingDeleteFile?.name }}」？ </AlertDialogTitle>
          <AlertDialogDescription>
            将同步删除该个人文件及其 Parquet
            分析副本；若仍有看板正在引用该文件，服务端将拒绝删除并提示关联关系。
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>取消</AlertDialogCancel>
          <AlertDialogAction @click="confirmDeleteFile">确认删除</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>

    <!-- 阻断弹窗 3：删除个人智能体确认 -->
    <AlertDialog
      :open="Boolean(pendingDeleteAgent)"
      @update:open="(v) => !v && (pendingDeleteAgent = null)"
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>确认删除智能体「{{ pendingDeleteAgent?.name }}」？</AlertDialogTitle>
          <AlertDialogDescription>
            删除后不可恢复；此前使用该智能体生成的历史对话记录仍会完整保留。
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>取消</AlertDialogCancel>
          <AlertDialogAction @click="confirmDeleteAgent">确认删除</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>

    <!-- 阻断弹窗 4：关闭分享链接确认 -->
    <AlertDialog
      :open="Boolean(pendingRevokeShare)"
      @update:open="(v) => !v && (pendingRevokeShare = null)"
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>确认关闭此分享链接？</AlertDialogTitle>
          <AlertDialogDescription>
            关闭后访客将立即无法通过原链接访问「{{ pendingRevokeShare?.dashboardTitle }} · V{{
              pendingRevokeShare?.versionNumber
            }}」的只读快照。
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>取消</AlertDialogCancel>
          <AlertDialogAction @click="confirmRevokeShare">确认关闭</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  </div>
</template>
