<script setup lang="ts">
/**
 * A-对话工作台多页看板三轨编辑器（`/dashboards/:id`）：
 * - 严格 `54px` 三簇顶栏 + `calc(100dvh - 54px)` 四栏网格（`54px` 竖轨 + 可折叠二级侧栏 + 12 列自由画布 + 按需 `280px` 属性栏）；
 * - 支持多页原地行内改名与方向感知切页滑入、跨栏组件拖入与画布拖拽换位、右下角斜纹拖拽缩放 `3~12` 列宽；
 * - 支持 AI 变更定位脉冲高亮、窗体内全屏预览（右上毛玻璃退出胶囊，按 `Esc` 逐层退出）、版本历史与只读快照分享浮层；
 * - 共享撤销/重做栈（⌘Z / ⌘⇧Z）、保存（⌘S）、脏草稿离开拦截与 409 乐观锁冲突保护。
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
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Input,
} from '@agent-studio/ui'
import {
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  Copy,
  Database,
  ExternalLink,
  Eye,
  GripVertical,
  History,
  LayoutGrid,
  Link2,
  LogOut,
  Plus,
  Redo2,
  Rocket,
  RotateCcw,
  Save,
  Settings2,
  Share2,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Undo2,
  X,
} from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import BrandMark from '@/components/BrandMark.vue'
import ThemeSwitcher from '@/components/ThemeSwitcher.vue'
import EditorChatRail from '@/components/editor/EditorChatRail.vue'
import EditorPaletteRail from '@/components/editor/EditorPaletteRail.vue'
import EditorPropertyPanel from '@/components/editor/EditorPropertyPanel.vue'
import { showToast } from '@/composables/useToast'
import {
  COMPONENT_REGISTRY_MAP,
  isRegisteredNodeType,
  type DashboardNode,
  type DashboardNodeType,
} from '@/protocol'
import { DashboardRenderer } from '@/renderer'
import { useAuthStore } from '@/stores/auth'
import { useDashboardEditorStore } from '@/stores/editor'
import { useThemeStore } from '@/stores/theme'

type LeftRail = 'chat' | 'palette' | 'data'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const editor = useDashboardEditorStore()
const theme = useThemeStore()

const leftRail = ref<LeftRail>('chat')
const railCollapsed = ref(false)
const previewMode = ref(false)
const mobilePropOpen = ref(false)

// 顶栏就近轻量浮层（互斥）
const headerPop = ref<'' | 'version' | 'share' | 'help' | 'account'>('')
const shareVersionId = ref('')
const sharePassword = ref('')
const shareExpireDays = ref<string>('7')
const copiedShareId = ref('')
const shareCreating = ref(false)

// 原地行内编辑看板标题
const editingTitle = ref(false)
const titleDraft = ref('')
const titleInputRef = ref<HTMLInputElement | null>(null)

// 原地行内编辑页签名称与方向感知切页
const editingPageId = ref<string | null>(null)
const pageNameDraft = ref('')
const pageRenameError = ref('')
const pageSlideDir = ref<'r' | 'l' | ''>('')
const lastPageIdx = ref(0)

// 拖拽状态与落点吸附反馈
const draggingNodeId = ref<string | null>(null)
const dragOverNodeId = ref<string | null>(null)
const draggingPaletteType = ref<DashboardNodeType | null>(null)
const canvasDropActive = ref(false)
const armedDragNodeId = ref<string | null>(null)

// AI 定位脉冲高亮节点
const flashingNodeId = ref<string | null>(null)
let flashTimer: ReturnType<typeof setTimeout> | null = null

// 阻断与确认弹窗状态
const leaveConfirmOpen = ref(false)
const deleteBlockState = ref<{ nodeId: string; dependents: DashboardNode[] } | null>(null)
const datasetSwitchConfirm = ref<{
  nextDsId: string
  nextDsName: string
  invalidFields: string[]
  affectedNodeIds: string[]
} | null>(null)

const dashboardIdParam = computed(() => String(route.params.id || 'demo'))
const hasPropPanel = computed(() => Boolean(editor.selectedNode))
const userInitial = computed(() =>
  (auth.user?.displayName || auth.user?.username || '访').slice(0, 1).toUpperCase(),
)

const statusBadge = computed(() => {
  if (editor.isDemo) return { text: '内置多页示例', cls: 'pub' }
  if (editor.publishStatus === 'published' && !editor.dirty) {
    return { text: `V${editor.versions[0]?.versionNumber || 1} 已发布`, cls: 'pub' }
  }
  if (editor.publishStatus === 'published' || editor.publishStatus === 'published_with_draft') {
    return {
      text: `V${editor.versions[0]?.versionNumber || 1} · 有新修改`,
      cls: 'dirty-dot',
    }
  }
  if (editor.dirty) return { text: '未保存草稿', cls: 'dirty-dot' }
  return { text: '未发布草稿', cls: '' }
})

const workspaceGridClass = computed(() => {
  if (railCollapsed.value && hasPropPanel.value) {
    return 'grid-cols-[54px_minmax(0,1fr)_280px] max-[1320px]:grid-cols-[54px_minmax(0,1fr)]'
  }
  if (railCollapsed.value) {
    return 'grid-cols-[54px_minmax(0,1fr)]'
  }
  if (hasPropPanel.value) {
    return 'grid-cols-[54px_clamp(272px,21vw,324px)_minmax(0,1fr)_280px] max-[1320px]:grid-cols-[54px_clamp(268px,23vw,318px)_minmax(0,1fr)]'
  }
  return 'grid-cols-[54px_clamp(288px,23vw,344px)_minmax(0,1fr)]'
})

async function initEditor() {
  if (!auth.initialized) {
    await auth.fetchCurrentUser()
  }
  const initialPrompt = typeof route.query.prompt === 'string' ? route.query.prompt : ''
  const initialRail = typeof route.query.rail === 'string' ? route.query.rail : ''
  if (initialRail === 'palette' || initialRail === 'data' || initialRail === 'chat') {
    leftRail.value = initialRail
    railCollapsed.value = false
  }
  await editor.loadDashboard(dashboardIdParam.value, initialPrompt)
  if (initialPrompt || initialRail) {
    void router.replace({ name: 'dashboard-editor', params: { id: dashboardIdParam.value } })
  }
}

watch(dashboardIdParam, () => {
  void initEditor()
})

watch(
  () => editor.statusTip,
  (tip) => {
    if (tip) showToast(tip)
  },
)

watch(
  () => editor.activePageId,
  (nextId) => {
    const idx = editor.schema.pages.findIndex((p) => p.id === nextId)
    if (idx >= 0 && idx !== lastPageIdx.value) {
      pageSlideDir.value = idx > lastPageIdx.value ? 'r' : 'l'
      lastPageIdx.value = idx
    }
  },
)

function toggleRail(rail: LeftRail) {
  if (!railCollapsed.value && leftRail.value === rail) {
    railCollapsed.value = true
  } else {
    leftRail.value = rail
    railCollapsed.value = false
  }
}

function handleGlobalKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    if (editingTitle.value) {
      editingTitle.value = false
      return
    }
    if (editingPageId.value) {
      editingPageId.value = null
      pageRenameError.value = ''
      return
    }
    if (headerPop.value) {
      headerPop.value = ''
      return
    }
    if (previewMode.value) {
      previewMode.value = false
      return
    }
    if (editor.selectedNodeId) {
      editor.selectedNodeId = null
      mobilePropOpen.value = false
      return
    }
  }
  const meta = event.metaKey || event.ctrlKey
  if (!meta) return
  const key = event.key.toLowerCase()
  if (key === 's') {
    event.preventDefault()
    void editor.saveDraft()
  } else if (key === 'z' && !event.shiftKey) {
    const tag = (document.activeElement?.tagName || '').toLowerCase()
    if (tag === 'input' || tag === 'textarea') return
    event.preventDefault()
    editor.undo()
  } else if ((key === 'z' && event.shiftKey) || key === 'y') {
    const tag = (document.activeElement?.tagName || '').toLowerCase()
    if (tag === 'input' || tag === 'textarea') return
    event.preventDefault()
    editor.redo()
  }
}

function handleGlobalClick() {
  if (headerPop.value) headerPop.value = ''
}

onMounted(() => {
  void initEditor()
  window.addEventListener('keydown', handleGlobalKeydown)
  document.addEventListener('click', handleGlobalClick)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleGlobalKeydown)
  document.removeEventListener('click', handleGlobalClick)
  if (flashTimer) clearTimeout(flashTimer)
})

// -------- 顶栏标题原地编辑与返回拦截 --------
async function beginTitleEdit() {
  titleDraft.value = editor.title
  editingTitle.value = true
  await nextTick()
  titleInputRef.value?.focus()
  titleInputRef.value?.select()
}

function commitTitleEdit() {
  editingTitle.value = false
  if (titleDraft.value.trim()) {
    editor.setDashboardTitle(titleDraft.value.trim())
  }
}

function requestBackToStudio() {
  if (editor.dirty && !editor.isDemo) {
    leaveConfirmOpen.value = true
    return
  }
  void router.push('/')
}

async function saveAndLeave() {
  const ok = await editor.saveDraft()
  if (ok) {
    leaveConfirmOpen.value = false
    await router.push('/')
  }
}

function discardAndLeave() {
  leaveConfirmOpen.value = false
  editor.dirty = false
  void router.push('/')
}

// -------- 多页页签原地行内编辑 --------
async function handleAddPage() {
  const created = editor.addPage()
  editingPageId.value = created.id
  pageNameDraft.value = created.name
  pageRenameError.value = ''
  await nextTick()
  const el = document.querySelector<HTMLInputElement>('[data-inline-page-input="true"]')
  el?.focus()
  el?.select()
}

async function startPageRename(pageId: string, name: string) {
  editingPageId.value = pageId
  pageNameDraft.value = name
  pageRenameError.value = ''
  await nextTick()
  const el = document.querySelector<HTMLInputElement>('[data-inline-page-input="true"]')
  el?.focus()
  el?.select()
}

function commitPageRename(pageId: string) {
  const err = editor.renamePage(pageId, pageNameDraft.value)
  if (err) {
    pageRenameError.value = err
    return
  }
  pageRenameError.value = ''
  editingPageId.value = null
}

// -------- 画布拖放排布、指针缩放与定位脉冲 --------
function onNodeDragStart(event: DragEvent, nodeId: string) {
  draggingNodeId.value = nodeId
  if (event.dataTransfer) {
    event.dataTransfer.setData('application/x-agent-node-id', nodeId)
    event.dataTransfer.effectAllowed = 'move'
  }
}

function onNodeDragEnd() {
  draggingNodeId.value = null
  dragOverNodeId.value = null
  draggingPaletteType.value = null
  canvasDropActive.value = false
  armedDragNodeId.value = null
}

function onNodeDrop(event: DragEvent, targetNodeId: string) {
  event.preventDefault()
  dragOverNodeId.value = null
  canvasDropActive.value = false
  draggingPaletteType.value = null
  const page = editor.currentPage
  if (!page) return
  const targetIdx = page.nodes.findIndex((n) => n.id === targetNodeId)
  if (targetIdx < 0) return

  const paletteType = event.dataTransfer?.getData('application/x-agent-widget-type')
  if (paletteType && isRegisteredNodeType(paletteType)) {
    editor.addNode(paletteType, targetIdx)
    showToast(`已拖入「${COMPONENT_REGISTRY_MAP[paletteType].label}」`)
    return
  }

  const sourceId =
    event.dataTransfer?.getData('application/x-agent-node-id') || draggingNodeId.value
  if (sourceId && sourceId !== targetNodeId) {
    const fromIdx = page.nodes.findIndex((n) => n.id === sourceId)
    if (fromIdx >= 0) {
      editor.moveNode(fromIdx, targetIdx)
    }
  }
  draggingNodeId.value = null
  armedDragNodeId.value = null
}

function onCanvasDragOver(event: DragEvent) {
  event.preventDefault()
  canvasDropActive.value = true
  const raw = event.dataTransfer?.types.includes('application/x-agent-widget-type')
  if (!raw) draggingPaletteType.value = null
}

function onCanvasDrop(event: DragEvent) {
  event.preventDefault()
  canvasDropActive.value = false
  draggingPaletteType.value = null
  const paletteType = event.dataTransfer?.getData('application/x-agent-widget-type')
  if (paletteType && isRegisteredNodeType(paletteType)) {
    editor.addNode(paletteType)
    showToast(`已添加「${COMPONENT_REGISTRY_MAP[paletteType].label}」`)
  }
}

/** 卡片右下角斜纹手柄指针拖拽自由调节 3~12 列宽。 */
function startResizeSpan(event: PointerEvent, node: DashboardNode) {
  event.stopPropagation()
  event.preventDefault()
  const startX = event.clientX
  const startSpan = node.span
  const tileEl = (event.currentTarget as HTMLElement)?.closest<HTMLElement>('[data-node-id]')
  const boardEl = tileEl?.parentElement
  const boardWidth = boardEl?.getBoundingClientRect().width || 960
  const colWidth = boardWidth / 12

  const onMove = (ev: PointerEvent) => {
    const deltaCols = Math.round((ev.clientX - startX) / Math.max(colWidth, 32))
    const nextSpan = Math.max(3, Math.min(12, startSpan + deltaCols))
    if (nextSpan !== node.span) {
      editor.updateNodeSpan(node.id, nextSpan)
    }
  }
  const onUp = () => {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onUp)
  }
  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onUp)
}

function handleRequestDeleteNode(nodeId: string) {
  const result = editor.removeNode(nodeId)
  if (!result.removed && result.dependents.length > 0) {
    deleteBlockState.value = { nodeId, dependents: result.dependents }
  }
}

function handleInsertWidget(type: DashboardNodeType) {
  editor.addNode(type)
  showToast(`已插入「${COMPONENT_REGISTRY_MAP[type].label}」`)
}

function handleSelectNode(nodeId: string) {
  editor.selectedNodeId = nodeId
  if (typeof window !== 'undefined' && window.innerWidth <= 760) {
    mobilePropOpen.value = true
  }
}

/** AI 变更胶囊定位：选中目标组件、平滑滚动居中并触发双次光晕脉冲。 */
async function handleLocateNode(nodeId: string) {
  editor.selectedNodeId = nodeId
  flashingNodeId.value = null
  await nextTick()
  const el = document.querySelector<HTMLElement>(`[data-node-id="${CSS.escape(nodeId)}"]`)
  el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  flashingNodeId.value = nodeId
  if (flashTimer) clearTimeout(flashTimer)
  flashTimer = setTimeout(() => {
    flashingNodeId.value = null
  }, 2700)
}

// -------- 更换数据集前影响诊断 --------
function requestDatasetSwitch(nextDsId: string, nextDsName: string) {
  if (editor.schema.defaultDatasetId === nextDsId) return
  const impact = editor.previewDatasetChange(nextDsId)
  if (impact.invalidFields.length > 0 || impact.affectedNodeIds.length > 0) {
    datasetSwitchConfirm.value = {
      nextDsId,
      nextDsName,
      ...impact,
    }
    return
  }
  editor.applyDatasetChange(nextDsId)
  showToast(`已切换数据源为「${nextDsName}」`)
}

function confirmDatasetSwitch() {
  if (!datasetSwitchConfirm.value) return
  const name = datasetSwitchConfirm.value.nextDsName
  editor.applyDatasetChange(datasetSwitchConfirm.value.nextDsId)
  datasetSwitchConfirm.value = null
  showToast(`已切换数据源为「${name}」`)
}

async function handleConflictSaveCopy() {
  const created = await editor.saveAsCopy()
  if (created) {
    await router.replace({ name: 'dashboard-editor', params: { id: created.id } })
  }
}

async function handleConflictReload() {
  editor.conflict = null
  await editor.loadDashboard(editor.dashboardId)
}

async function handlePublish() {
  const published = await editor.publishCurrent()
  if (published) {
    shareVersionId.value = published.id
    headerPop.value = 'share'
    showToast(`已发布不可变版本 V${published.versionNumber}`)
  }
}

function toggleHeaderPop(pop: 'version' | 'share' | 'help' | 'account') {
  if (pop === 'share' && !shareVersionId.value && editor.versions.length > 0) {
    shareVersionId.value = editor.versions[0].id
  }
  headerPop.value = headerPop.value === pop ? '' : pop
}

async function handleCreateShare() {
  if (shareCreating.value) return
  shareCreating.value = true
  try {
    const days = shareExpireDays.value === 'never' ? null : Number(shareExpireDays.value)
    const created = await editor.createShareLink({
      versionId: shareVersionId.value || undefined,
      password: sharePassword.value.trim() || undefined,
      expiresInDays: days,
    })
    if (created) {
      sharePassword.value = ''
      showToast('已冻结数据快照并生成只读分享链接')
    }
  } finally {
    shareCreating.value = false
  }
}

function fullShareUrl(sharePath: string) {
  if (typeof window === 'undefined') return sharePath
  return `${window.location.origin}${sharePath}`
}

async function copyShareLink(shareId: string, sharePath: string) {
  const url = fullShareUrl(sharePath)
  try {
    await navigator.clipboard.writeText(url)
    copiedShareId.value = shareId
    showToast('已复制只读分享链接')
    setTimeout(() => {
      if (copiedShareId.value === shareId) copiedShareId.value = ''
    }, 1800)
  } catch {
    showToast(`分享链接：${url}`)
  }
}

function resetEditorThemeDefaults() {
  theme.setAccent('violet')
  theme.setAppearance('light')
  showToast('已恢复默认星云紫浅色主题')
}

async function handleLogout() {
  headerPop.value = ''
  await auth.logout()
  void router.push('/')
}
</script>

<template>
  <!-- 窗体内全屏预览模式（严禁调用 OS 全屏 API，右上角毛玻璃退出胶囊，Esc 退出） -->
  <div
    v-if="previewMode"
    data-in-window-preview="true"
    class="as-thin-scroll fixed inset-0 z-50 h-dvh overflow-y-auto bg-background text-foreground"
  >
    <div class="as-preview-float">
      <span class="text-xs font-semibold text-foreground">窗体内全屏预览</span>
      <Button type="button" size="mini" variant="outline" @click="previewMode = false">
        <X :size="12.5" />
        <span>退出预览 (Esc)</span>
      </Button>
    </div>

    <div class="mx-auto max-w-[1600px] px-[clamp(14px,2vw,28px)] pt-[18px] pb-12">
      <DashboardRenderer
        v-model:active-page-id="editor.activePageId"
        :schema="editor.schema"
        mode="preview"
        :data-adapter="editor.dataAdapter"
        :datasets="editor.datasetsDescriptorMap"
      />
    </div>
  </div>

  <!-- 编辑器主外壳：54px 顶栏 + calc(100dvh - 54px) 四栏网格 -->
  <div
    v-else
    class="flex h-dvh w-full flex-col overflow-hidden bg-background text-foreground max-[760px]:h-auto max-[760px]:min-h-dvh max-[760px]:overflow-visible"
  >
    <!-- 54px 编辑器顶栏（左身份状态簇 / 中右编排发布簇 / 右全局工具簇） -->
    <header
      class="relative z-30 flex h-[54px] shrink-0 items-center gap-[9px] border-b border-border bg-card px-4 max-[760px]:h-auto max-[760px]:min-h-[52px] max-[760px]:flex-wrap max-[760px]:px-2.5 max-[760px]:py-2"
    >
      <!-- 左簇：返回工作区 + 竖线 + 原地看板标题 + 状态胶囊 + 按需保存 -->
      <div class="flex min-w-0 items-center gap-2">
        <button
          type="button"
          class="as-brand-hover inline-flex cursor-pointer items-center gap-[7px] rounded-[9px] border border-transparent bg-transparent py-[5px] pr-[9px] pl-[7px] text-[13.5px] font-[620] text-foreground transition-colors hover:border-border hover:bg-secondary hover:text-primary"
          aria-label="返回工作台首页"
          @click="requestBackToStudio"
        >
          <BrandMark :size="22" :thinking="editor.chatSending" />
          <span class="max-[640px]:hidden">工作区</span>
        </button>

        <span class="h-[18px] border-l border-border" aria-hidden="true" />

        <input
          v-if="editingTitle"
          ref="titleInputRef"
          v-model="titleDraft"
          type="text"
          class="h-[30px] w-[186px] rounded-lg border border-primary bg-card px-2 text-[13.5px] font-semibold text-foreground focus:outline-none"
          @keydown.enter="commitTitleEdit"
          @keydown.escape="editingTitle = false"
          @blur="commitTitleEdit"
        />
        <button
          v-else
          type="button"
          class="max-w-[230px] cursor-pointer truncate rounded-[8px] border border-transparent bg-transparent px-2 py-1 text-left text-[14.5px] font-[650] text-foreground transition-colors hover:border-border hover:bg-secondary hover:text-primary"
          title="点击原地重命名看板"
          @click="beginTitleEdit"
        >
          {{ editor.title }}
        </button>

        <span class="as-status-badge hidden sm:inline-flex" :class="statusBadge.cls">
          {{ statusBadge.text }}
        </span>

        <!-- 按需保存按钮（dirty 时突出显示，或保存中显示） -->
        <Button
          v-if="editor.dirty || editor.saving"
          type="button"
          size="mini"
          variant="secondary"
          class="border-transparent bg-accent text-primary hover:bg-accent/80"
          :disabled="editor.saving"
          title="保存草稿 (⌘S)"
          @click="editor.saveDraft()"
        >
          <Save :size="12.5" />
          <span>{{ editor.saving ? '保存中…' : '保存' }}</span>
        </Button>
      </div>

      <div class="min-w-0 flex-1" />

      <!-- 中右簇：紧凑工具簇（撤销/重做/版本） + 预览 / 分享 / 发布 -->
      <div class="relative flex shrink-0 items-center gap-1.5" @click.stop>
        <div
          class="inline-flex items-center gap-0.5 rounded-[9px] border border-border bg-secondary p-0.5"
        >
          <Button
            type="button"
            variant="ghost"
            size="icon"
            class="size-7"
            :disabled="!editor.canUndo"
            title="撤销 (⌘Z)"
            aria-label="撤销"
            @click="editor.undo()"
          >
            <Undo2 :size="14" />
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            class="size-7"
            :disabled="!editor.canRedo"
            title="重做 (⌘⇧Z)"
            aria-label="重做"
            @click="editor.redo()"
          >
            <Redo2 :size="14" />
          </Button>
          <Button
            v-if="!editor.isDemo"
            type="button"
            variant="ghost"
            size="icon"
            class="size-7"
            :class="headerPop === 'version' && 'bg-accent text-primary'"
            :aria-expanded="headerPop === 'version'"
            title="版本历史"
            aria-label="版本历史"
            @click="toggleHeaderPop('version')"
          >
            <History :size="14" />
          </Button>
        </div>

        <Button
          type="button"
          variant="ghost"
          size="sm"
          class="h-8 text-[13px]"
          @click="previewMode = true"
        >
          <Eye :size="14.5" />
          <span class="max-[640px]:hidden">预览</span>
        </Button>

        <Button
          v-if="!editor.isDemo"
          type="button"
          variant="ghost"
          size="sm"
          class="h-8 text-[13px]"
          :class="headerPop === 'share' && 'bg-accent text-primary'"
          :aria-expanded="headerPop === 'share'"
          @click="toggleHeaderPop('share')"
        >
          <Share2 :size="14.5" />
          <span class="max-[640px]:hidden">分享</span>
        </Button>

        <Button
          v-if="!editor.isDemo"
          type="button"
          size="sm"
          class="h-8 px-3 text-[13px]"
          :disabled="editor.publishing"
          @click="handlePublish"
        >
          <Rocket :size="14" />
          <span>{{ editor.publishing ? '发布中…' : '发布' }}</span>
        </Button>

        <!-- 右簇：竖线 + ? 指引 + 主题切换器 + 头像 -->
        <span
          class="mx-0.5 h-[18px] border-l border-border max-[640px]:hidden"
          aria-hidden="true"
        />

        <Button
          type="button"
          variant="ghost"
          size="icon"
          class="size-8 max-[640px]:hidden"
          title="快捷键与编辑指引"
          aria-label="快捷键与编辑指引"
          @click="toggleHeaderPop('help')"
        >
          <CircleHelp :size="15.5" />
        </Button>

        <ThemeSwitcher :show-reset-style="true" @reset-style="resetEditorThemeDefaults" />

        <button
          v-if="auth.user"
          type="button"
          class="flex size-[30px] shrink-0 cursor-pointer items-center justify-center rounded-full border border-[color-mix(in_srgb,var(--primary)_28%,transparent)] bg-accent text-[13px] font-bold text-primary transition-colors hover:border-primary"
          aria-label="账号菜单"
          @click="toggleHeaderPop('account')"
        >
          {{ userInitial }}
        </button>

        <!-- 轻量浮层：版本历史 -->
        <div
          v-if="headerPop === 'version'"
          class="as-pop-layer as-pop-down absolute top-[calc(100%+6px)] right-0 w-[min(356px,92vw)] gap-2.5 p-3.5"
        >
          <div class="as-pop-fixed flex-row items-center justify-between">
            <span class="text-[13px] font-semibold text-foreground">
              版本历史（{{ editor.versions.length }}）
            </span>
            <button
              type="button"
              class="cursor-pointer text-xs text-muted-foreground hover:text-foreground"
              @click="headerPop = ''"
            >
              关闭
            </button>
          </div>
          <p class="text-[11.5px] leading-relaxed text-muted-foreground">
            恢复历史版本仅生成新草稿并递增修订号，不覆写原已发布快照，也不改变个人主题偏好。
          </p>
          <div
            v-if="editor.versions.length === 0"
            class="rounded-lg border border-dashed border-border py-6 text-center text-xs text-muted-foreground"
          >
            尚未发布版本，点击「发布」固化 V1 快照。
          </div>
          <div v-else class="as-pop-scroll space-y-1.5">
            <div
              v-for="ver in editor.versions"
              :key="ver.id"
              class="flex items-center justify-between gap-2 rounded-[10px] border border-border bg-card px-2.5 py-2 text-xs"
            >
              <div class="min-w-0">
                <div class="flex items-center gap-1.5 font-semibold text-foreground">
                  <span>V{{ ver.versionNumber }}</span>
                  <Badge variant="secondary">
                    {{ ver.publishedAccent }}/{{ ver.publishedMode === 'dark' ? '深色' : '浅色' }}
                  </Badge>
                </div>
                <div class="mt-0.5 text-[11px] text-muted-foreground">
                  {{ ver.createdAt.slice(0, 16).replace('T', ' ') }}
                </div>
              </div>
              <Button
                type="button"
                variant="outline"
                size="mini"
                @click="editor.restoreVersion(ver.id)"
              >
                <RotateCcw :size="12" />
                <span>恢复</span>
              </Button>
            </div>
          </div>
        </div>

        <!-- 轻量浮层：发布与只读快照分享 -->
        <div
          v-if="headerPop === 'share'"
          class="as-pop-layer as-pop-down absolute top-[calc(100%+6px)] right-0 w-[min(356px,92vw)] gap-2.5 p-3.5"
        >
          <div class="as-pop-fixed flex-row items-center justify-between">
            <span class="text-[13px] font-semibold text-foreground">只读快照分享</span>
            <button
              type="button"
              class="cursor-pointer text-xs text-muted-foreground hover:text-foreground"
              @click="headerPop = ''"
            >
              关闭
            </button>
          </div>
          <p class="text-[11.5px] leading-relaxed text-muted-foreground">
            访客只读页锁定发布时的页面、冻结数据与主题；引用系统开放数据集的版本禁止创建匿名分享。
          </p>

          <div
            v-if="editor.versions.length === 0"
            class="flex flex-col items-center gap-2.5 rounded-xl border border-dashed border-border p-4 text-center"
          >
            <span class="text-xs text-muted-foreground">当前尚未发布版本</span>
            <Button type="button" size="sm" :disabled="editor.publishing" @click="handlePublish">
              立即发布 V1 并开启分享
            </Button>
          </div>

          <div v-else class="space-y-3">
            <div class="space-y-2.5 rounded-xl border border-border bg-secondary/60 p-2.5">
              <div class="grid grid-cols-2 gap-2">
                <div class="space-y-1">
                  <div class="text-[11px] font-medium text-muted-foreground">选择版本</div>
                  <div class="flex flex-wrap gap-1">
                    <button
                      v-for="ver in editor.versions.slice(0, 4)"
                      :key="ver.id"
                      type="button"
                      class="cursor-pointer rounded-[6px] border px-2 py-0.5 text-[11px]"
                      :class="
                        (shareVersionId || editor.versions[0]?.id) === ver.id
                          ? 'border-primary bg-primary text-primary-foreground font-semibold'
                          : 'border-border bg-card text-foreground'
                      "
                      @click="shareVersionId = ver.id"
                    >
                      V{{ ver.versionNumber }}
                    </button>
                  </div>
                </div>
                <div class="space-y-1">
                  <div class="text-[11px] font-medium text-muted-foreground">有效期</div>
                  <div class="flex flex-wrap gap-1">
                    <button
                      v-for="opt in [
                        { v: '1', l: '1天' },
                        { v: '7', l: '7天' },
                        { v: '30', l: '30天' },
                        { v: 'never', l: '永久' },
                      ]"
                      :key="opt.v"
                      type="button"
                      class="cursor-pointer rounded-[6px] border px-1.5 py-0.5 text-[11px]"
                      :class="
                        shareExpireDays === opt.v
                          ? 'border-primary bg-primary text-primary-foreground font-semibold'
                          : 'border-border bg-card text-foreground'
                      "
                      @click="shareExpireDays = opt.v"
                    >
                      {{ opt.l }}
                    </button>
                  </div>
                </div>
              </div>

              <Input
                :model-value="sharePassword"
                type="password"
                placeholder="访问密码（可选，留空为免密链接）"
                class="h-8 text-xs"
                @update:model-value="(v) => (sharePassword = v)"
              />

              <Button
                type="button"
                size="sm"
                class="h-8 w-full text-xs"
                :disabled="shareCreating"
                @click="handleCreateShare"
              >
                <Link2 :size="13.5" />
                <span>{{ shareCreating ? '冻结快照并生成中…' : '生成只读链接' }}</span>
              </Button>
            </div>

            <div v-if="editor.shares.length > 0" class="as-pop-scroll space-y-1.5">
              <div
                v-for="sh in editor.shares"
                :key="sh.id"
                class="flex items-center justify-between gap-2 rounded-[10px] border border-border bg-card px-2.5 py-2 text-xs"
              >
                <div class="min-w-0">
                  <div class="flex items-center gap-1.5">
                    <span class="font-semibold">V{{ sh.versionNumber }}</span>
                    <Badge :variant="sh.status === 'active' ? 'success' : 'destructive'">
                      {{
                        sh.status === 'active'
                          ? '有效'
                          : sh.status === 'expired'
                            ? '已过期'
                            : '已关闭'
                      }}
                    </Badge>
                    <Badge v-if="sh.hasPassword" variant="outline">加密</Badge>
                  </div>
                  <div class="truncate text-[10.5px] text-muted-foreground">{{ sh.shareUrl }}</div>
                </div>
                <div class="flex shrink-0 items-center gap-0.5">
                  <Button
                    v-if="sh.status === 'active' && sh.shareUrl"
                    type="button"
                    variant="ghost"
                    size="icon"
                    class="size-7"
                    title="复制链接"
                    aria-label="复制分享链接"
                    @click="copyShareLink(sh.id, sh.shareUrl)"
                  >
                    <Check
                      v-if="copiedShareId === sh.id"
                      :size="13.5"
                      class="text-[var(--success)]"
                    />
                    <Copy v-else :size="13.5" />
                  </Button>
                  <Button
                    v-if="sh.status === 'active' && sh.shareUrl"
                    type="button"
                    variant="ghost"
                    size="icon"
                    class="size-7"
                    title="访客视角"
                    aria-label="以访客视角打开"
                    @click="router.push(sh.shareUrl)"
                  >
                    <ExternalLink :size="13.5" />
                  </Button>
                  <Button
                    v-if="sh.status === 'active'"
                    type="button"
                    variant="ghost"
                    size="mini"
                    class="text-destructive hover:text-destructive"
                    @click="editor.revokeShareLink(sh.id)"
                  >
                    关闭
                  </Button>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- 轻量浮层：快捷键指引 -->
        <div
          v-if="headerPop === 'help'"
          class="as-pop-layer as-pop-down absolute top-[calc(100%+6px)] right-0 w-[292px] gap-2 p-3.5 text-xs"
        >
          <div class="font-semibold text-foreground">编辑器快捷键与交互</div>
          <ul class="space-y-1 text-muted-foreground">
            <li>• 按住卡片左上手柄拖拽换位，拖动右下角斜纹自由缩放 3~12 列</li>
            <li>• 双击页签或单击顶栏标题原地行内改名</li>
            <li>
              • <code class="rounded bg-secondary px-1">⌘S</code> 保存 ·
              <code class="rounded bg-secondary px-1">⌘Z</code> 撤销 ·
              <code class="rounded bg-secondary px-1">Esc</code> 逐层退出
            </li>
          </ul>
        </div>

        <!-- 轻量浮层：账号菜单 -->
        <div
          v-if="headerPop === 'account' && auth.user"
          class="as-pop-layer as-pop-down absolute top-[calc(100%+6px)] right-0 w-[220px] p-1.5"
        >
          <div class="border-b border-border px-2.5 py-2">
            <div class="truncate text-[13px] font-semibold text-foreground">
              {{ auth.user.displayName || auth.user.username }}
            </div>
            <div class="text-[11px] text-muted-foreground">
              {{ auth.isAdmin ? '管理员' : '普通用户' }}
            </div>
          </div>
          <button
            type="button"
            class="mt-1 flex w-full cursor-pointer items-center gap-2 rounded-[8px] px-2.5 py-[7px] text-left text-[13px] text-destructive hover:bg-accent"
            @click="handleLogout"
          >
            <LogOut :size="14" />
            <span>退出登录</span>
          </button>
        </div>
      </div>
    </header>

    <!-- 仅在存在错误时显示红色错误横幅 -->
    <div
      v-if="editor.errorMessage"
      class="flex shrink-0 items-center justify-between border-b border-destructive/25 bg-[var(--as-danger-soft-bg)] px-4 py-1.5 text-xs text-destructive"
    >
      <span>{{ editor.errorMessage }}</span>
      <button
        type="button"
        class="cursor-pointer opacity-75 hover:opacity-100"
        @click="editor.errorMessage = ''"
      >
        关闭
      </button>
    </div>

    <!-- 主工作区：严格四栏网格（54px 三轨竖栏 + 可折叠二级侧栏 + 中央 12 列画布 + 按需 280px 属性栏） -->
    <div
      class="relative grid min-h-0 flex-1 overflow-hidden max-[760px]:flex max-[760px]:flex-col max-[760px]:overflow-visible"
      :class="workspaceGridClass"
    >
      <!-- 栏 1：54px 三轨竖栏（再次点击当前激活轨即收起二级侧栏） -->
      <nav
        class="flex flex-col items-center gap-[5px] border-r border-border bg-card py-2.5 max-[760px]:flex-row max-[760px]:justify-evenly max-[760px]:border-r-0 max-[760px]:border-b max-[760px]:p-1.5"
        aria-label="编辑器左侧三轨"
      >
        <button
          type="button"
          :aria-pressed="!railCollapsed && leftRail === 'chat'"
          class="flex w-[44px] cursor-pointer flex-col items-center justify-center gap-1 rounded-[10px] py-2 text-[11px] font-medium transition-colors max-[760px]:w-auto max-[760px]:flex-row max-[760px]:px-3 max-[760px]:py-1.5 max-[760px]:text-[12.5px]"
          :class="
            !railCollapsed && leftRail === 'chat'
              ? 'bg-accent text-primary font-semibold'
              : 'text-muted-foreground hover:bg-accent/60 hover:text-primary'
          "
          @click="toggleRail('chat')"
        >
          <Sparkles :size="17" />
          <span>对话</span>
        </button>

        <button
          type="button"
          :aria-pressed="!railCollapsed && leftRail === 'palette'"
          class="flex w-[44px] cursor-pointer flex-col items-center justify-center gap-1 rounded-[10px] py-2 text-[11px] font-medium transition-colors max-[760px]:w-auto max-[760px]:flex-row max-[760px]:px-3 max-[760px]:py-1.5 max-[760px]:text-[12.5px]"
          :class="
            !railCollapsed && leftRail === 'palette'
              ? 'bg-accent text-primary font-semibold'
              : 'text-muted-foreground hover:bg-accent/60 hover:text-primary'
          "
          @click="toggleRail('palette')"
        >
          <LayoutGrid :size="17" />
          <span>组件</span>
        </button>

        <button
          type="button"
          :aria-pressed="!railCollapsed && leftRail === 'data'"
          class="flex w-[44px] cursor-pointer flex-col items-center justify-center gap-1 rounded-[10px] py-2 text-[11px] font-medium transition-colors max-[760px]:w-auto max-[760px]:flex-row max-[760px]:px-3 max-[760px]:py-1.5 max-[760px]:text-[12.5px]"
          :class="
            !railCollapsed && leftRail === 'data'
              ? 'bg-accent text-primary font-semibold'
              : 'text-muted-foreground hover:bg-accent/60 hover:text-primary'
          "
          @click="toggleRail('data')"
        >
          <Database :size="17" />
          <span>数据</span>
        </button>
      </nav>

      <!-- 栏 2：可折叠二级侧栏 -->
      <aside
        v-if="!railCollapsed"
        class="h-full min-h-0 overflow-hidden border-r border-border bg-card max-[760px]:h-auto max-[760px]:border-r-0 max-[760px]:border-b"
      >
        <EditorChatRail
          v-if="leftRail === 'chat'"
          @collapse="railCollapsed = true"
          @switch-dataset="requestDatasetSwitch"
          @locate-node="handleLocateNode"
        />
        <EditorPaletteRail v-else-if="leftRail === 'palette'" @insert="handleInsertWidget" />

        <!-- 轨 3：字段显隐与数据集切换面板 -->
        <div v-else class="as-thin-scroll flex h-full flex-col gap-4 overflow-y-auto p-3.5 text-xs">
          <div class="space-y-1.5">
            <div class="font-semibold text-muted-foreground">当前绑定数据集</div>
            <div class="rounded-[11px] border border-border bg-secondary/50 p-3">
              <div class="font-semibold text-foreground">
                {{ editor.activeDatasetDescriptor?.name || '未绑定数据集' }}
              </div>
              <div class="mt-0.5 text-[11.5px] text-muted-foreground">
                {{ editor.activeDatasetDescriptor?.allowedColumns.length ?? 0 }} 个可用字段
              </div>
            </div>
          </div>

          <div class="space-y-2">
            <div class="flex items-center justify-between">
              <span class="font-semibold text-muted-foreground">字段显示开关</span>
              <button
                type="button"
                class="cursor-pointer text-[11.5px] font-medium text-primary hover:underline"
                @click="
                  () => {
                    for (const col of editor.activeDatasetDescriptor?.allowedColumns ?? []) {
                      if (!editor.isFieldVisibleInTable(col)) editor.toggleTableField(col)
                    }
                  }
                "
              >
                全选
              </button>
            </div>
            <div class="flex flex-wrap gap-1.5">
              <button
                v-for="col in editor.activeDatasetDescriptor?.schema ?? []"
                :key="col.name"
                type="button"
                class="cursor-pointer rounded-[7px] border px-2 py-1 text-xs transition-colors"
                :class="
                  editor.isFieldVisibleInTable(col.name)
                    ? 'border-primary bg-accent font-semibold text-primary'
                    : 'border-border bg-card text-muted-foreground hover:text-foreground'
                "
                @click="editor.toggleTableField(col.name)"
              >
                {{ col.name }}
              </button>
            </div>
          </div>

          <div v-if="editor.datasets.length > 0" class="space-y-1.5 border-t border-border pt-3">
            <div class="font-semibold text-muted-foreground">切换其他数据源</div>
            <div class="space-y-1">
              <button
                v-for="ds in editor.datasets"
                :key="ds.id"
                type="button"
                class="flex w-full cursor-pointer items-center justify-between rounded-[9px] border px-2.5 py-2 text-left transition-colors"
                :class="
                  editor.schema.defaultDatasetId === ds.id
                    ? 'border-primary bg-accent font-semibold text-primary'
                    : 'border-border bg-card hover:border-primary/45'
                "
                @click="requestDatasetSwitch(ds.id, ds.name)"
              >
                <span class="truncate">{{ ds.name }}</span>
                <Badge variant="outline">{{ ds.isSystem ? '系统' : '文件' }}</Badge>
              </button>
            </div>
          </div>
        </div>
      </aside>

      <!-- 栏 3：中央多页签吸顶 + 12 列自由画布 -->
      <section class="flex min-w-0 flex-1 flex-col overflow-hidden bg-background">
        <!-- 吸顶多页页签栏 (.pages) -->
        <div
          class="sticky top-0 z-15 flex flex-none flex-wrap items-center gap-1.5 border-b border-border bg-card px-[18px] py-[7px]"
        >
          <div
            v-for="(page, pIdx) in editor.schema.pages"
            :key="page.id"
            class="inline-flex shrink-0 items-center rounded-[8px] border transition-colors"
            :class="
              page.id === editor.activePageId
                ? 'border-[color-mix(in_srgb,var(--primary)_24%,transparent)] bg-accent'
                : 'border-transparent bg-transparent hover:bg-secondary/70'
            "
          >
            <input
              v-if="editingPageId === page.id"
              v-model="pageNameDraft"
              data-inline-page-input="true"
              type="text"
              class="h-[27px] w-[116px] rounded-[6px] border border-primary bg-card px-2 text-[12.5px] font-semibold text-foreground focus:outline-none"
              @keydown.enter="commitPageRename(page.id)"
              @keydown.escape="
                () => {
                  editingPageId = null
                  pageRenameError = ''
                }
              "
              @blur="commitPageRename(page.id)"
            />
            <button
              v-else
              type="button"
              class="cursor-pointer border-0 bg-transparent px-2.5 py-[5px] text-[13px] transition-colors"
              :class="
                page.id === editor.activePageId
                  ? 'font-semibold text-primary'
                  : 'text-muted-foreground hover:text-foreground'
              "
              title="单击切换，双击原地改名"
              @click="editor.activePageId = page.id"
              @dblclick="startPageRename(page.id, page.name)"
            >
              {{ page.name }}
            </button>

            <DropdownMenu v-if="page.id === editor.activePageId && editingPageId !== page.id">
              <DropdownMenuTrigger as-child>
                <button
                  type="button"
                  class="cursor-pointer rounded-r-[7px] py-1 pr-1.5 pl-0.5 text-primary hover:bg-primary/10"
                  aria-label="页面操作菜单"
                >
                  <ChevronDown :size="13" />
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" class="w-40">
                <DropdownMenuItem @select="startPageRename(page.id, page.name)">
                  重命名页面
                </DropdownMenuItem>
                <DropdownMenuItem @select="editor.duplicatePage(page.id)">
                  <Copy :size="13.5" class="mr-1.5" />
                  复制本页
                </DropdownMenuItem>
                <DropdownMenuItem :disabled="pIdx === 0" @select="editor.movePage(page.id, -1)">
                  <ChevronLeft :size="13.5" class="mr-1.5" />
                  向左移动
                </DropdownMenuItem>
                <DropdownMenuItem
                  :disabled="pIdx === editor.schema.pages.length - 1"
                  @select="editor.movePage(page.id, 1)"
                >
                  <ChevronRight :size="13.5" class="mr-1.5" />
                  向右移动
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  :disabled="editor.schema.pages.length <= 1"
                  class="text-destructive focus:text-destructive"
                  @select="editor.deletePage(page.id)"
                >
                  <Trash2 :size="13.5" class="mr-1.5" />
                  删除本页
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>

          <Button
            type="button"
            variant="ghost"
            size="mini"
            class="h-7 gap-1 px-2 text-xs"
            @click="handleAddPage"
          >
            <Plus :size="13.5" />
            <span>新建页</span>
          </Button>

          <span v-if="pageRenameError" class="ml-2 text-xs text-destructive">
            {{ pageRenameError }}
          </span>
        </div>

        <!-- 12 列自由画布局部滚动容器 -->
        <div
          class="as-thin-scroll min-h-0 flex-1 overflow-y-auto px-[clamp(14px,2vw,28px)] pt-[18px] pb-12 transition-colors"
          :class="canvasDropActive && 'bg-primary/[0.04]'"
          @dragover="onCanvasDragOver"
          @dragleave.self="canvasDropActive = false"
          @drop="onCanvasDrop"
          @click.self="editor.selectedNodeId = null"
        >
          <div
            :key="editor.activePageId"
            class="mx-auto max-w-[1600px]"
            :class="
              pageSlideDir === 'r' ? 'as-anim-page-r' : pageSlideDir === 'l' ? 'as-anim-page-l' : ''
            "
          >
            <DashboardRenderer
              v-model:active-page-id="editor.activePageId"
              :schema="editor.schema"
              mode="design"
              :selected-node-id="editor.selectedNodeId"
              :flashing-node-id="flashingNodeId"
              :data-adapter="editor.dataAdapter"
              :datasets="editor.datasetsDescriptorMap"
              :show-page-tabs="false"
              @select-node="handleSelectNode"
            >
              <!-- 设计态悬浮控制层：Arm-on-Grip 拖拽手柄 + 右上设置图标 + 右下角自由缩放斜纹 + 吸附高亮 -->
              <template #node-overlay="{ node }">
                <div
                  :draggable="armedDragNodeId === node.id"
                  class="pointer-events-none absolute inset-0 z-20 rounded-[14px]"
                  :class="
                    dragOverNodeId === node.id &&
                      'border-2 border-dashed border-primary bg-[color-mix(in_srgb,var(--primary)_12%,transparent)]'
                  "
                  @dragstart="onNodeDragStart($event, node.id)"
                  @dragend="onNodeDragEnd"
                  @dragover.prevent="dragOverNodeId = node.id"
                  @dragleave="dragOverNodeId = null"
                  @drop.stop="onNodeDrop($event, node.id)"
                >
                  <!-- 左上角 Arm-on-Grip 拖拽手柄 -->
                  <button
                    type="button"
                    class="pointer-events-auto absolute top-2 left-2 inline-flex cursor-grab items-center justify-center rounded-[5px] border-0 bg-transparent px-1 py-[3px] text-muted-foreground opacity-35 transition-all group-hover/tile:opacity-100 hover:bg-accent hover:text-primary active:cursor-grabbing"
                    :class="editor.selectedNodeId === node.id && 'opacity-100 text-primary'"
                    title="按住拖动换位"
                    aria-label="拖动调整组件顺序"
                    @pointerdown="armedDragNodeId = node.id"
                    @pointerup="armedDragNodeId = null"
                    @click.stop="handleSelectNode(node.id)"
                  >
                    <GripVertical :size="14" />
                  </button>

                  <!-- 右上角属性设置图标 -->
                  <button
                    type="button"
                    class="pointer-events-auto absolute top-2 right-2 inline-flex size-6 cursor-pointer items-center justify-center rounded-[6px] border border-transparent bg-card/85 text-muted-foreground opacity-0 transition-all group-hover/tile:opacity-100 hover:border-border hover:bg-accent hover:text-primary"
                    :class="editor.selectedNodeId === node.id && 'opacity-100 text-primary'"
                    title="编辑组件属性"
                    aria-label="编辑组件属性"
                    @click.stop="handleSelectNode(node.id)"
                  >
                    <Settings2 :size="13.5" />
                  </button>

                  <!-- 2D 吸附落点提示 -->
                  <div
                    v-if="dragOverNodeId === node.id"
                    class="flex h-full w-full items-center justify-center text-[13px] font-bold text-primary"
                  >
                    释放放置到此位置 · 跨 {{ node.span }} 列
                  </div>

                  <!-- 右下角自由缩放斜纹手柄（3~12 列宽 60fps 实时调节） -->
                  <div
                    class="as-resize-handle pointer-events-auto max-[860px]:hidden"
                    title="拖动调整列宽（3~12 列）"
                    @pointerdown="startResizeSpan($event, node)"
                  />
                </div>
              </template>
            </DashboardRenderer>

            <!-- 底部拖拽投放虚框（拖入新组件到末尾时显示） -->
            <div
              v-if="canvasDropActive && !dragOverNodeId"
              class="mt-3.5 grid h-16 place-items-center rounded-[14px] border-2 border-dashed border-primary bg-[color-mix(in_srgb,var(--primary)_12%,transparent)] text-[13px] font-bold text-primary"
            >
              释放以放置组件到当前页末尾
            </div>
          </div>
        </div>
      </section>

      <!-- 栏 4：按需展开的 280px 单页属性检查器（<=1320px 自动转右侧固定悬浮抽屉，<=760px 隐藏改由模态框兜底） -->
      <aside
        v-if="hasPropPanel"
        class="as-drawer-enter h-full min-h-0 border-l border-border bg-card max-[1320px]:fixed max-[1320px]:top-[54px] max-[1320px]:right-0 max-[1320px]:bottom-0 max-[1320px]:z-25 max-[1320px]:h-auto max-[1320px]:w-[282px] max-[1320px]:shadow-[-8px_4px_32px_rgba(15,20,42,0.16)] max-[760px]:hidden"
      >
        <EditorPropertyPanel
          @request-delete="handleRequestDeleteNode"
          @close="editor.selectedNodeId = null"
        />
      </aside>
    </div>

    <!-- 窄屏（<=760px）属性编辑浮标与模态框兜底 -->
    <Button
      v-if="editor.selectedNode"
      type="button"
      size="sm"
      class="fixed right-4 bottom-4 z-30 hidden shadow-lg max-[760px]:inline-flex"
      @click="mobilePropOpen = true"
    >
      <SlidersHorizontal :size="14" />
      <span>组件属性</span>
    </Button>

    <Dialog :open="mobilePropOpen" @update:open="(v) => (mobilePropOpen = v)">
      <DialogContent class="max-h-[82dvh] overflow-hidden p-0">
        <EditorPropertyPanel
          @request-delete="handleRequestDeleteNode"
          @close="mobilePropOpen = false"
        />
      </DialogContent>
    </Dialog>

    <!-- 阻断模态框 1：脏草稿离开拦截 -->
    <AlertDialog :open="leaveConfirmOpen" @update:open="(v) => (leaveConfirmOpen = v)">
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>当前看板有未保存的修改</AlertDialogTitle>
          <AlertDialogDescription>
            离开工作台前，你可以保存最新草稿、放弃本次更改或继续留在此页面编辑。
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>继续编辑</AlertDialogCancel>
          <Button type="button" variant="outline" @click="discardAndLeave">放弃更改</Button>
          <AlertDialogAction @click="saveAndLeave">保存并离开</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>

    <!-- 阻断模态框 2：删除被联动引用组件阻断 -->
    <AlertDialog
      :open="Boolean(deleteBlockState)"
      @update:open="(v) => !v && (deleteBlockState = null)"
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>无法直接删除该筛选组件</AlertDialogTitle>
          <AlertDialogDescription>
            以下组件正在显式联动引用它，请先在对应组件的属性面板取消勾选联动后再删除：
            <ul class="mt-2 list-disc pl-5 text-foreground">
              <li v-for="dep in deleteBlockState?.dependents ?? []" :key="dep.id">
                {{ dep.title || dep.id }}（{{ dep.type }}）
              </li>
            </ul>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogAction @click="deleteBlockState = null">知道了</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>

    <!-- 阻断模态框 3：更换数据集影响提示 -->
    <AlertDialog
      :open="Boolean(datasetSwitchConfirm)"
      @update:open="(v) => !v && (datasetSwitchConfirm = null)"
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>切换数据集将影响部分组件绑定</AlertDialogTitle>
          <AlertDialogDescription>
            目标数据集「{{ datasetSwitchConfirm?.nextDsName }}」缺少以下已绑定字段：
            {{ datasetSwitchConfirm?.invalidFields.join('、') || '部分字段' }}，将影响
            {{ datasetSwitchConfirm?.affectedNodeIds.length ?? 0 }} 个组件。取消将保留原配置。
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>取消并保留原配置</AlertDialogCancel>
          <AlertDialogAction @click="confirmDatasetSwitch">仍要切换</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>

    <!-- 阻断模态框 4：409 乐观锁冲突保护 -->
    <Dialog :open="Boolean(editor.conflict)" @update:open="(v) => !v && (editor.conflict = null)">
      <DialogContent class="sm:max-w-[440px]">
        <DialogHeader>
          <DialogTitle>检测到跨窗口保存冲突（v{{ editor.conflict?.currentRevision }}）</DialogTitle>
          <DialogDescription>
            {{ editor.conflict?.message }}。你的本地修改已完整保留，建议另存为副本以免丢失内容。
          </DialogDescription>
        </DialogHeader>
        <div class="flex flex-wrap justify-end gap-2 pt-2">
          <Button type="button" variant="outline" size="sm" @click="handleConflictReload">
            放弃本地并加载最新
          </Button>
          <Button type="button" variant="default" size="sm" @click="handleConflictSaveCopy">
            另存为新副本
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  </div>
</template>
