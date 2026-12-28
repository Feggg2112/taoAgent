<script setup lang="ts">
/**
 * 草稿预览、口径确认、核对与保存版本页（`board-editor`）。
 *
 * - 顶栏状态徽标与「保存版本」按钮可用性严格以服务端返回的 `draft.blockers` 和 `saved_version_no` 为准，绝不自行推断。
 * - 内嵌口径说明确认面板，逐条展示 `lines` 与 `changed_from` 变更对比，并携带 `If-Match` 确认口径。
 * - 保存版本前强制确认预览，并携带 `Idempotency-Key` 提交。
 */
import {
  Button,
  Checkbox,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
} from '@agent-studio/ui'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  ArrowLeft,
  BookOpen,
  Sparkles,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Database,
  ExternalLink,
  Eye,
  FileSearch,
  History,
  LayoutDashboard,
  LayoutGrid,
  LoaderCircle,
  Pencil,
  RefreshCw,
  Save,
  Share2,
  ShieldAlert,
  ShieldCheck,
  X,
} from '@lucide/vue'
import ThemeSwitcher from '@/layouts/ThemeSwitcher.vue'
import { computed, ref, nextTick, onMounted, onUnmounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, call, callWithRevision, ifMatch, isProblem, QUERY_TIMEOUT_MS, withTimeout } from '@/api/client'
import { IdempotentSubmission } from '@/api/idempotency'
import type { components } from '@/api/schema'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import { LowCodeEditor, useEditorStore, type DraftUpdatedPayload } from '@/editor'
import ChatRail from '@/features/chat/ChatRail.vue'
import ExecutionAuditDrawer from '@/features/evidence/ExecutionAuditDrawer.vue'
import ShareDialog from '@/features/sharing/ShareDialog.vue'
import { BoardRenderer, EvidenceDrawer, type QueryContext } from '@/renderer'
import {
  BLOCKER_META,
  formatDateTime,
  pageDataIssueLabel,
  sourceKindLabel,
  VERIFICATION_STATUS_META,
} from './helpers'

type DraftBlocker = components['schemas']['DraftBlocker']
type CaliberExplanation = components['schemas']['CaliberExplanation']
type RecheckResponse = components['schemas']['RecheckResponse']

const SAVE_VERSION_TIMEOUT_MS = 65_000

const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()

const boardId = computed(() => String(route.params.boardId ?? ''))
const saveSubmission = new IdempotentSubmission()

/** 记下最近一次 `GET /draft` 返回的 `ETag` 修订号，供确认口径等写接口通过 `If-Match` 传回。 */
const draftRevision = ref<string | null>(null)
const renderKey = ref(0)

// ---------------------------------------------------------------- 加载看板与草稿

const boardQuery = useQuery({
  queryKey: computed(() => ['board-detail', boardId.value]),
  enabled: computed(() => Boolean(boardId.value)),
  queryFn: () =>
    call(
      api.GET('/api/v1/boards/{board_id}', {
        params: { path: { board_id: boardId.value } },
      }),
    ),
})

const draftQuery = useQuery({
  queryKey: computed(() => ['board-draft', boardId.value]),
  enabled: computed(() => Boolean(boardId.value)),
  queryFn: async () => {
    const res = await callWithRevision(
      api.GET('/api/v1/boards/{board_id}/draft', {
        params: { path: { board_id: boardId.value } },
      }),
    )
    draftRevision.value = res.revision
    return res.data
  },
})

const versionsOpen = ref(false)
const versionsQuery = useQuery({
  queryKey: computed(() => ['board-versions', boardId.value]),
  enabled: computed(() => versionsOpen.value && Boolean(boardId.value)),
  queryFn: () =>
    call(
      api.GET('/api/v1/boards/{board_id}/versions', {
        params: { path: { board_id: boardId.value }, query: { limit: 50 } },
      }),
    ),
})

const board = computed(() => boardQuery.data.value ?? null)
const draft = computed(() => draftQuery.data.value ?? null)
const draftEtag = computed(() => draftRevision.value ?? `"${draft.value?.revision ?? 1}"`)
const isArchived = computed(() => board.value?.archived_at != null)

const isLoading = computed(
  () => (boardQuery.isPending.value && !board.value) || (draftQuery.isPending.value && !draft.value),
)
const loadError = computed(() => boardQuery.error.value ?? draftQuery.error.value ?? null)

const rendererContext = computed<QueryContext>(() => ({
  kind: 'draft',
  boardId: boardId.value,
}))

// ---------------------------------------------------------------- 状态徽标（严格仅看 draft.blockers 与 saved_version_no）

const statusBadge = computed<{
  label: string
  tone: 'ok' | 'warn' | 'danger' | 'primary' | 'neutral'
}>(() => {
  const current = draft.value
  if (!current) return { label: '草稿', tone: 'neutral' }
  if (current.blockers.length > 0) {
    if (current.blockers.some((item) => item.code === 'VERIFICATION_FAILED')) {
      return { label: '草稿 · 核对失败', tone: 'danger' }
    }
    if (current.blockers.some((item) => item.code === 'VERIFICATION_INCONCLUSIVE')) {
      return { label: '草稿 · 未核实', tone: 'warn' }
    }
    return { label: `草稿 · ${current.blockers.length} 项阻断`, tone: 'warn' }
  }
  if (current.saved_version_no !== null) {
    return { label: `已保存 V${current.saved_version_no}`, tone: 'ok' }
  }
  return { label: '草稿可保存', tone: 'primary' }
})

const canSaveVersion = computed(
  () => Boolean(draft.value) && draft.value!.blockers.length === 0 && !isArchived.value,
)

// ---------------------------------------------------------------- 顶栏原地改名

const editingTitle = ref(false)
const titleInput = ref('')
const savingTitle = ref(false)

function startRename() {
  if (!board.value || isArchived.value) return
  titleInput.value = board.value.title
  editingTitle.value = true
}

function cancelRename() {
  editingTitle.value = false
}

async function submitRename() {
  const next = titleInput.value.trim()
  if (!board.value || !next || savingTitle.value) return
  if (next === board.value.title) {
    editingTitle.value = false
    return
  }
  savingTitle.value = true
  try {
    await call(
      api.PATCH('/api/v1/boards/{board_id}', {
        params: { path: { board_id: boardId.value } },
        body: { title: next },
      }),
    )
    editingTitle.value = false
    showToast('看板名称已更新')
    await boardQuery.refetch()
    await queryClient.invalidateQueries({ queryKey: ['boards'] })
  } catch (error) {
    showToast(isProblem(error) ? error.detail : '修改名称失败', 'error')
  } finally {
    savingTitle.value = false
  }
}

// ---------------------------------------------------------------- 口径说明确认面板

const explanations = computed<CaliberExplanation[]>(() => draft.value?.explanations ?? [])
const draftCalibers = computed(() =>
  explanations.value.map((exp) => {
    const meta = caliberMeta(exp.caliber_id)
    return {
      ...exp,
      term: meta.term,
      statement: meta.statement ?? undefined,
    }
  }),
)
const unconfirmedCount = computed(() => explanations.value.filter((e) => !e.confirmed).length)
const blockersOpen = ref(false)
const caliberPanelOpen = ref(false)
const highlightedCaliberId = ref<string | null>(null)
const confirmingCaliberId = ref<string | null>(null)
const caliberError = ref<string | null>(null)

/** 从分析定义中查找口径术语与文字描述，辅助展示口径标题。 */
function caliberMeta(caliberId: string): { term: string; statement: string | null } {
  const found = draft.value?.analysis.calibers?.find((c) => c.id === caliberId)
  return {
    term: found?.term ?? caliberId,
    statement: found?.statement ?? null,
  }
}

function toggleCalibers() {
  if (window.innerWidth < 1024) rail.value = null
  caliberPanelOpen.value = !caliberPanelOpen.value
}

/** 定位并高亮阻断项对应的口径卡片。 */
async function focusCaliber(caliberId: string | null | undefined) {
  if (window.innerWidth < 1024) rail.value = null
  caliberPanelOpen.value = true
  highlightedCaliberId.value = caliberId ?? null
  await nextTick()
  if (caliberId) {
    const el = document.querySelector(`[data-caliber-card="${caliberId}"]`)
    if (el && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    }
  }
}

/** 携带 `If-Match` 与 `basis_digest` 确认单条口径说明。 */
async function confirmCaliber(explanation: CaliberExplanation) {
  if (confirmingCaliberId.value || isArchived.value) return
  const revision = draftRevision.value ?? (draft.value ? `"${draft.value.revision}"` : null)
  if (!revision) {
    caliberError.value = '缺少草稿修订信息，请刷新页面后重试'
    return
  }

  confirmingCaliberId.value = explanation.caliber_id
  caliberError.value = null
  try {
    const result = await call(
      api.POST('/api/v1/boards/{board_id}/draft/calibers/{caliber_id}/confirm', {
        params: {
          path: { board_id: boardId.value, caliber_id: explanation.caliber_id },
          header: ifMatch(revision),
        },
        body: { basis_digest: explanation.basis_digest },
      }),
    )
    draftRevision.value = `"${result.revision}"`
    showToast('口径说明已确认')
    await draftQuery.refetch()
  } catch (error) {
    if (isProblem(error, 'STATE_CONFLICT', 'REVISION_CONFLICT')) {
      caliberError.value = '口径说明或草稿在阅读期间已更新，已为您刷新最新内容，请核对后再确认'
      await draftQuery.refetch()
      return
    }
    caliberError.value = isProblem(error) ? error.detail : '确认口径失败，请稍后重试'
  } finally {
    confirmingCaliberId.value = null
  }
}

// ---------------------------------------------------------------- 重新核对

const rechecking = ref(false)
const recheckResult = ref<RecheckResponse | null>(null)
const recheckError = ref<string | null>(null)

/** 重新执行并核对草稿全部查询计划（不带 `If-Match`）。 */
async function runRecheck() {
  if (rechecking.value || isArchived.value || !boardId.value) return
  if (window.innerWidth < 1024) rail.value = null
  rechecking.value = true
  recheckError.value = null
  try {
    const result = await call(
      api.POST('/api/v1/boards/{board_id}/draft/recheck', {
        params: { path: { board_id: boardId.value } },
        fetch: withTimeout(QUERY_TIMEOUT_MS),
      }),
    )
    recheckResult.value = result
    draftRevision.value = `"${result.revision}"`
    const failedCount = result.plans.filter((p) => p.verification !== 'passed').length
    showToast(
      failedCount > 0 ? `重新核对完成，有 ${failedCount} 份计划未通过` : '全部查询计划已重新核对通过',
      failedCount > 0 ? 'error' : 'default',
    )
    await draftQuery.refetch()
    renderKey.value += 1
  } catch (error) {
    recheckError.value = isProblem(error) ? error.detail : '重新核对失败，请稍后重试'
  } finally {
    rechecking.value = false
  }
}

// ---------------------------------------------------------------- 保存正式版本

const saveDialogOpen = ref(false)
const previewConfirmed = ref(false)
const savingVersion = ref(false)
const saveError = ref<string | null>(null)
const saveBlockedItems = ref<DraftBlocker[]>([])

function openSaveDialog() {
  if (!canSaveVersion.value) return
  previewConfirmed.value = false
  saveError.value = null
  saveBlockedItems.value = []
  saveDialogOpen.value = true
}

/** 携带 `Idempotency-Key` 原子保存不可变正式版本。 */
async function submitSaveVersion() {
  const current = draft.value
  if (!current || !previewConfirmed.value || savingVersion.value) return
  savingVersion.value = true
  saveError.value = null
  saveBlockedItems.value = []

  const body = {
    draft_revision: current.revision,
    preview_confirmed: true,
  }
  try {
    const created = await call(
      api.POST('/api/v1/boards/{board_id}/versions', {
        params: {
          path: { board_id: boardId.value },
          header: saveSubmission.headers(body),
        },
        body,
        fetch: withTimeout(SAVE_VERSION_TIMEOUT_MS),
      }),
    )
    saveSubmission.done()
    saveDialogOpen.value = false
    showToast(`已保存正式版本 V${created.version_no}`)
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['boards'] }),
      queryClient.invalidateQueries({ queryKey: ['board-detail', boardId.value] }),
      queryClient.invalidateQueries({ queryKey: ['board-draft', boardId.value] }),
      queryClient.invalidateQueries({ queryKey: ['board-versions', boardId.value] }),
    ])
    await router.push({
      name: 'board-page',
      params: { boardId: boardId.value, versionId: created.version_id },
    })
  } catch (error) {
    if (isProblem(error, 'SAVE_BLOCKED')) {
      saveError.value = error.detail
      const rawBlockers = error.details.blockers
      saveBlockedItems.value = Array.isArray(rawBlockers) ? (rawBlockers as DraftBlocker[]) : []
      await draftQuery.refetch()
      return
    }
    if (isProblem(error, 'REVISION_CONFLICT')) {
      saveError.value = '草稿修订号已变化，已为您重新加载最新草稿，请重新预览确认后再保存'
      await draftQuery.refetch()
      return
    }
    if (isProblem(error, 'TIMEOUT')) {
      saveError.value = '保存核对超时，已核对通过的计划结果已保留，可直接重试'
      return
    }
    saveError.value = isProblem(error) ? error.detail : '保存正式版本失败，请稍后重试'
  } finally {
    savingVersion.value = false
  }
}

// ---------------------------------------------------------------- 依据、审计、分享与画布回调

const auditOpen = ref(false)
const shareOpen = ref(false)
const evidenceOpen = ref(false)
const selectedOutput = ref<string | null>(null)
const referenceLabels = computed(() => {
  const labels: Record<string, string> = {}
  // 同名局部编号跨计划可能指向不同指标，正文缺少计划上下文时不猜测。
  function add(id: string, label: string) {
    labels[id] = labels[id] === undefined || labels[id] === label ? label : ''
  }
  for (const plan of draft.value?.analysis.plans ?? []) {
    add(plan.id, plan.title)
    for (const output of plan.outputs) {
      add(output.id, output.label)
      add(output.from, output.label)
      labels[plan.id + ':' + output.id] = output.label
    }
  }
  for (const caliber of draft.value?.analysis.calibers ?? []) add(caliber.id, caliber.term)
  const widgetKinds: Record<string, string> = { chart: '图表', table: '明细表', kpi: '指标卡', donut: '环形图' }
  for (const page of draft.value?.page.pages ?? []) {
    add(page.id, page.title)
    for (const widget of page.widgets ?? []) {
      const kind = widgetKinds[widget.type]
      if (kind) add(widget.id, 'title' in widget.props && widget.props.title ? widget.props.title + ' · ' + kind : kind)
    }
  }
  return labels
})
const selectedExecutionId = ref<string | null>(null)
const editor = useEditorStore()
const railItems = [
  { key: 'chat', label: '对话', icon: Sparkles },
  { key: 'palette', label: '组件', icon: LayoutGrid },
  { key: 'catalog', label: '数据', icon: Database },
] as const
type Rail = (typeof railItems)[number]['key']
const rail = ref<Rail | null>('chat')
const preview = computed(() => !isArchived.value && editor.mode === 'preview')
const toolHost = ref<HTMLElement | null>(null)
watch(boardId, () => {
  editor.setMode('edit')
  editor.mobileDrawer = 'none'
  editor.selectWidget(null)
  rail.value = 'chat'
  blockersOpen.value = false
  caliberPanelOpen.value = false
}, { immediate: true })
function exitPreview(event: KeyboardEvent) {
  if (event.key === 'Escape' && !event.defaultPrevented && preview.value) editor.setMode('edit')
}
onMounted(() => window.addEventListener('keydown', exitPreview))
onUnmounted(() => window.removeEventListener('keydown', exitPreview))

function openEvidence(executionId: string, outputId?: string) {
  selectedOutput.value = outputId ?? null
  selectedExecutionId.value = executionId
  evidenceOpen.value = true
}

function handleEditorUpdated(payload: DraftUpdatedPayload) {
  draftRevision.value = payload.etag
  void draftQuery.refetch().then(() => {
    renderKey.value += 1
  })
}

function handleRendererError(code: string) {
  if (code === 'DATA_VERSION_CHANGED') {
    showToast('文件数据已更新，正在刷新草稿')
    void draftQuery.refetch().then(() => {
      renderKey.value += 1
    })
    return
  }
  if (code === 'BOARD_ARCHIVED') {
    void boardQuery.refetch()
  }
}

async function reloadAll() {
  await Promise.all([boardQuery.refetch(), draftQuery.refetch()])
  renderKey.value += 1
}

function openVersionsHistory() {
  versionsOpen.value = true
  void versionsQuery.refetch()
}
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col overflow-hidden" data-board-draft-view>
    <!-- 顶部工具栏 -->
    <header v-show="!preview" class="flex min-h-[54px] shrink-0 items-center gap-2 border-b border-border bg-card px-3 max-xl:flex-wrap max-xl:py-1">
      <div class="flex min-w-0 flex-1 items-center gap-2 max-xl:basis-full xl:min-w-[230px]">
        <Button as-child variant="ghost" size="sm" class="shrink-0 px-2">
          <RouterLink :to="{ name: 'boards' }">
            <ArrowLeft :size="14" aria-hidden="true" />
            <span class="sr-only">我的看板</span>
          </RouterLink>
        </Button>

        <span class="h-4 w-px shrink-0 bg-border" aria-hidden="true" />

        <!-- 标题（支持原地改名） -->
        <template v-if="editingTitle">
          <form class="flex items-center gap-1.5" @submit.prevent="submitRename">
            <Input
              v-model="titleInput"
              data-draft-title-input
              maxlength="80"
              class="h-8 w-52 text-[13.5px]"
              :disabled="savingTitle"
            />
            <Button type="submit" size="mini" :disabled="savingTitle" aria-label="保存名称">
              <Check :size="13" aria-hidden="true" />
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="mini"
              :disabled="savingTitle"
              aria-label="取消改名"
              @click="cancelRename"
            >
              <X :size="13" aria-hidden="true" />
            </Button>
          </form>
        </template>
        <div v-else class="flex min-w-0 items-center gap-1.5">
          <h1
            data-draft-title
            @dblclick="board && !isArchived && startRename()"
            class="m-0 max-w-[260px] truncate text-[15px] font-[700] text-foreground"
            :title="board?.title"
          >
            {{ board?.title ?? '加载中…' }}
          </h1>
          <Button
            v-if="board && !isArchived"
            type="button"
            variant="ghost"
            size="icon"
            class="size-7"
            data-draft-rename-btn
            aria-label="修改看板名称"
            @click="startRename"
          >
            <Pencil :size="13" aria-hidden="true" />
          </Button>
        </div>

        <!-- 状态徽标（严格只读 draft.blockers 与 saved_version_no） -->
        <StatusBadge v-if="draft" data-draft-status-badge :tone="statusBadge.tone">
          {{ statusBadge.label }}
        </StatusBadge>

        <!-- 来源与文件版本提示 -->
        <div
          v-if="board"
          class="hidden min-w-0 items-center gap-1.5 truncate text-[12px] text-muted-foreground 2xl:flex"
        >
          <Database :size="13" aria-hidden="true" />
          <span class="truncate" :title="board.source.name">{{ board.source.name }}</span>
          <span class="rounded border border-border bg-secondary px-1.5 py-0.5 text-[11px]">
            {{ sourceKindLabel(board.source.kind) }}
          </span>
          <template v-if="draft?.data?.file_version_no != null">
            <span>· 文件 F{{ draft.data.file_version_no }}</span>
          </template>
        </div>
      </div>

      <!-- 右侧操作按钮组 -->
      <div class="flex min-w-0 items-center gap-1.5 overflow-x-auto max-xl:w-full">
        <div ref="toolHost" class="flex shrink-0 items-center gap-1" />
        <Button v-if="draft && !isArchived" variant="ghost" size="sm" class="shrink-0 px-2" data-draft-mode-preview @click="editor.setMode('preview')">
          <Eye :size="14" />预览
        </Button>
        <Button
          v-if="explanations.length"
          type="button"
          variant="ghost"
          size="sm" class="shrink-0 px-2"
          data-draft-calibers-toggle
          @click="toggleCalibers"
        >
          <BookOpen :size="14" aria-hidden="true" />
          口径说明
          <span
            v-if="unconfirmedCount > 0"
            class="rounded-full bg-warn px-1.5 py-0.5 text-[11px] font-semibold text-warn-ink"
          >
            {{ unconfirmedCount }} 待确认
          </span>
          <ChevronUp v-if="caliberPanelOpen" :size="13" aria-hidden="true" />
          <ChevronDown v-else :size="13" aria-hidden="true" />
        </Button>

        <Button
          type="button"
          variant="ghost"
          size="sm" class="shrink-0 px-2"
          title="重新核对"
          data-draft-recheck-btn
          :disabled="rechecking || isArchived || !draft"
          @click="runRecheck"
        >
          <LoaderCircle v-if="rechecking" :size="14" class="animate-spin" aria-hidden="true" />
          <RefreshCw v-else :size="14" aria-hidden="true" />
          <span class="min-[1280px]:max-[1380px]:sr-only">{{ rechecking ? '正在核对…' : '重新核对' }}</span>
        </Button>

        <Button
          v-if="draft?.blockers.length && !isArchived"
          type="button"
          variant="outline"
          size="sm"
          class="max-xl:order-first shrink-0 border-warn-line bg-warn px-2 text-warn-ink hover:bg-warn"
          data-draft-blockers-trigger
          aria-haspopup="dialog"
          title="查看无法保存正式版本的原因"
          @click="blockersOpen = true"
        >
          <ShieldAlert :size="14" aria-hidden="true" />
          仅留草稿
          <ChevronDown :size="12" aria-hidden="true" />
        </Button>
        <Button
          v-else
          type="button"
          size="sm"
          class="max-xl:order-first shrink-0 px-2"
          data-draft-save-btn
          :disabled="!canSaveVersion"
          :title="isArchived ? '已归档看板不可保存版本' : '确认预览并保存为不可变正式版本'"
          @click="openSaveDialog"
        >
          <Save :size="14" aria-hidden="true" />
          保存版本
        </Button>

        <Button
          type="button"
          variant="ghost"
          size="sm" class="shrink-0 px-2"
          aria-label="版本历史" title="版本历史"
          data-draft-versions-btn
          @click="openVersionsHistory"
        >
          <History :size="14" aria-hidden="true" />
          {{ board?.latest_version ? `V${board.latest_version.version_no}` : '版本历史' }}
        </Button>

        <Button
          type="button"
          variant="ghost"
          size="sm" class="shrink-0 px-2"
          title="执行审计"
          data-draft-audit-btn
          @click="auditOpen = true"
        >
          <FileSearch :size="14" aria-hidden="true" />
          <span class="sr-only">执行审计</span>
        </Button>

        <Button
          type="button"
          variant="ghost"
          size="sm" class="shrink-0 px-2"
          data-draft-share-btn
          :disabled="isArchived || !board"
          @click="shareOpen = true"
        >
          <Share2 :size="14" aria-hidden="true" />
          分享
        </Button>
        <ThemeSwitcher />
      </div>
    </header>

    <div class="draft-workspace relative flex min-h-0 flex-1 overflow-hidden">
      <nav v-if="!preview && (!isArchived || board?.conversation_id)" class="flex w-[54px] shrink-0 flex-col items-center gap-2 border-r border-border bg-card py-3" aria-label="编辑器导航">
        <template v-for="item in railItems" :key="item.key">
          <button
            v-if="item.key === 'chat' ? board?.conversation_id : !isArchived"
            type="button"
            :data-rail="item.key"
            :aria-pressed="rail === item.key"
            class="flex w-11 flex-col items-center gap-1 rounded-xl py-2 text-[11px] font-semibold text-muted-foreground hover:bg-secondary aria-pressed:bg-accent aria-pressed:text-primary"
            @click="rail = rail === item.key ? null : item.key"
          >
            <component :is="item.icon" :size="18" />
            {{ item.label }}
          </button>
        </template>
        <button
          type="button"
          data-rail="canvas"
          :aria-pressed="!rail || (rail === 'chat' && !board?.conversation_id)"
          class="hidden flex-col items-center rounded-xl text-[11px] font-semibold text-muted-foreground hover:bg-secondary aria-pressed:bg-accent aria-pressed:text-primary"
          @click="rail = null"
        >
          <LayoutDashboard :size="18" />
          画布
        </button>
      </nav>
      <aside
        v-if="board?.conversation_id"
        v-show="rail === 'chat' && !preview"
        data-draft-chat-rail
        class="flex min-h-0 w-[clamp(272px,25vw,344px)] shrink-0 flex-col border-r border-border bg-card max-lg:w-[296px]"
      >
        <ChatRail
          :key="board.conversation_id"
          @collapse="rail = null"
          @show-fields="rail = 'catalog'"
          :conversation-id="board.conversation_id"
          mode="business"
          :board-id="boardId"
          :source-id="board.source.id"
          :source-name="board.source.name"
          :readonly="isArchived"
          @draft-updated="reloadAll"
          :reference-labels="referenceLabels"
          @open-execution="(res) => openEvidence(res.execution_id, res.output_id)"
          @open-files="router.push({ name: 'files' })"
        />
      </aside>

      <!-- 提示区独立滚动，保留画布空间。 -->
      <div class="draft-main flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <SkeletonBlock
          v-if="isLoading"
          :lines="6"
          :line-height="36"
          label="正在加载看板草稿"
        />

        <ErrorState
          v-else-if="loadError"
          :error="loadError"
          :retrying="boardQuery.isFetching.value || draftQuery.isFetching.value"
          @retry="reloadAll"
        />

        <template v-else-if="board && draft">
          <div v-show="!preview" class="scroll-area max-h-[45%] shrink-0 space-y-2 empty:hidden">
          <!-- 归档提醒 -->
          <NoticeBar v-if="isArchived" tone="warn" title="该看板已归档">
            归档期间不可修改草稿、重新核对、保存版本或创建分享，请先前往「已归档」恢复看板。
            <template #actions>
              <Button as-child variant="outline" size="sm">
                <RouterLink :to="{ name: 'boards-archived' }">前往已归档</RouterLink>
              </Button>
            </template>
          </NoticeBar>

          <!-- 文件数据换版停旧版 / 解除绑定提示 -->
          <NoticeBar
            v-if="draft.data?.state === 'held' && draft.data.newer"
            tone="warn"
            :title="`当前停在旧文件版本 F${draft.data.file_version_no ?? '-'}`"
          >
            <p class="m-0">
              检测到更新的文件版本 F{{ draft.data.newer.file_version_no }}，因以下原因未自动切换：
            </p>
            <ul v-if="draft.data.newer.issues.length" class="m-0 mt-1 list-disc pl-4">
              <li v-for="(issue, idx) in draft.data.newer.issues" :key="idx">
                {{ pageDataIssueLabel(issue) }}
              </li>
            </ul>
          </NoticeBar>

          <NoticeBar
            v-else-if="draft.data?.state === 'detached'"
            tone="danger"
            title="当前草稿已解除文件数据绑定"
          >
            文件数据已解绑，请重新绑定数据后再取数或保存版本。
          </NoticeBar>

          <!-- 重新核对结果反馈 -->
          <NoticeBar v-if="recheckError" tone="danger">{{ recheckError }}</NoticeBar>

          <section
            v-if="recheckResult"
            data-draft-recheck-result
            class="flex flex-col gap-2 rounded-2xl border border-border bg-card p-3.5"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="flex items-center gap-1.5 text-[13px] font-[650]">
                <ShieldCheck :size="15" class="text-primary" aria-hidden="true" />
                最近一次重新核对结果（修订号 #{{ recheckResult.revision }}）
              </span>
              <Button type="button" variant="ghost" size="mini" @click="recheckResult = null">
                收起
              </Button>
            </div>
            <div class="flex flex-wrap gap-2">
              <div
                v-for="plan in recheckResult.plans"
                :key="plan.plan_id"
                class="flex items-center gap-2 rounded-lg border border-border bg-secondary/50 px-3 py-1.5 text-[12.5px]"
              >
                <span class="font-medium">{{ plan.plan_id }}</span>
                <StatusBadge
                  :tone="
                    (plan.verification && VERIFICATION_STATUS_META[plan.verification]?.tone) ||
                      'neutral'
                  "
                >
                  {{
                    (plan.verification && VERIFICATION_STATUS_META[plan.verification]?.label) ||
                      plan.error_code ||
                      '已完成'
                  }}
                </StatusBadge>
                <span v-if="plan.message" class="text-muted-foreground">{{ plan.message }}</span>
                <Button
                  v-if="plan.execution_id"
                  type="button"
                  variant="ghost"
                  size="mini"
                  @click="openEvidence(plan.execution_id)"
                >
                  查看依据
                </Button>
              </div>
            </div>
          </section>

          <!-- 内嵌口径说明确认面板 -->
          <section
            v-if="explanations.length > 0 && caliberPanelOpen"
            data-caliber-panel
            class="flex flex-col gap-3 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)]"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 class="m-0 flex items-center gap-2 text-[14.5px] font-[700]">
                  <BookOpen :size="15" class="text-primary" aria-hidden="true" />
                  口径说明与确认
                </h2>
                <p class="m-0 mt-0.5 text-[12px] text-muted-foreground">
                  请逐条核对以下指标的计算依据；标注变更对比的条目须重新确认后才可保存正式版本。
                </p>
              </div>
              <StatusBadge :tone="unconfirmedCount === 0 ? 'ok' : 'warn'">
                {{
                  unconfirmedCount === 0
                    ? `全部 ${explanations.length} 项已确认`
                    : `待确认 ${unconfirmedCount} / ${explanations.length}`
                }}
              </StatusBadge>
            </div>

            <NoticeBar v-if="caliberError" tone="danger">{{ caliberError }}</NoticeBar>

            <div class="grid grid-cols-1 gap-3 lg:grid-cols-2">
              <article
                v-for="exp in explanations"
                :key="exp.caliber_id"
                :data-caliber-card="exp.caliber_id"
                class="flex flex-col justify-between gap-3 rounded-xl border p-3.5 transition-colors"
                :class="
                  highlightedCaliberId === exp.caliber_id
                    ? 'border-primary bg-accent/40'
                    : exp.confirmed
                      ? 'border-border bg-secondary/35'
                      : 'border-warn-line bg-warn/25'
                "
              >
                <div class="flex flex-col gap-2">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="min-w-0">
                      <h3 class="m-0 text-[13.5px] font-[680] text-foreground">
                        {{ caliberMeta(exp.caliber_id).term }}
                      </h3>
                      <p
                        v-if="caliberMeta(exp.caliber_id).statement"
                        class="m-0 mt-0.5 text-[12px] text-muted-foreground"
                      >
                        {{ caliberMeta(exp.caliber_id).statement }}
                      </p>
                    </div>
                    <StatusBadge :tone="exp.confirmed ? 'ok' : 'warn'">
                      <CheckCircle2 v-if="exp.confirmed" :size="12" aria-hidden="true" />
                      {{ exp.confirmed ? '已确认' : '待确认' }}
                    </StatusBadge>
                  </div>

                  <!-- 计算说明行与 changed_from 变更对比 -->
                  <ul class="m-0 flex list-none flex-col gap-2 p-0">
                    <li
                      v-for="(line, lIdx) in exp.lines"
                      :key="`${line.item}-${lIdx}`"
                      class="rounded-lg border border-border bg-card px-3 py-2 text-[12.5px]"
                    >
                      <p class="m-0 font-[600] text-foreground">{{ line.item }}</p>
                      <div
                        v-if="line.changed_from"
                        data-caliber-diff
                        class="mt-1.5 flex flex-col gap-1 text-[12px]"
                      >
                        <div class="rounded bg-danger/70 px-2 py-1 text-danger-ink line-through">
                          <span class="mr-1 font-medium no-underline">变更前：</span>
                          {{ line.changed_from }}
                        </div>
                        <div class="rounded bg-ok/80 px-2 py-1 text-ok-ink">
                          <span class="mr-1 font-medium">变更后：</span>
                          {{ line.text }}
                        </div>
                      </div>
                      <p v-else class="m-0 mt-1 text-muted-foreground">{{ line.text }}</p>
                    </li>
                  </ul>
                </div>

                <div class="flex items-center justify-between gap-2 pt-1">
                  <span class="text-[11.5px] text-muted-foreground">
                    涉及计划：{{ exp.plan_ids.join('、') || '-' }}
                  </span>
                  <Button
                    v-if="!exp.confirmed"
                    type="button"
                    size="sm"
                    :data-confirm-caliber="exp.caliber_id"
                    :disabled="confirmingCaliberId === exp.caliber_id || isArchived"
                    @click="confirmCaliber(exp)"
                  >
                    <LoaderCircle
                      v-if="confirmingCaliberId === exp.caliber_id"
                      :size="13"
                      class="animate-spin"
                      aria-hidden="true"
                    />
                    <Check v-else :size="13" aria-hidden="true" />
                    确认口径
                  </Button>
                </div>
              </article>
            </div>
          </section>

          </div>
          <!-- 画布渲染 / 低代码编辑区 -->
          <section
            class="flex min-h-0 flex-1 flex-col"
            data-draft-canvas
          >
            <LowCodeEditor
              v-if="!isArchived"
              :panel="rail === 'chat' ? null : rail"
              :tool-host="toolHost"
              :rail-open="Boolean(rail && (rail !== 'chat' || board.conversation_id))"
              :render-key="renderKey"
              @page-error="handleRendererError"
              @close-panel="rail = null"
              @confirm-caliber="focusCaliber(explanations.find(exp => !exp.confirmed)?.caliber_id)"
              @open-chat="rail = board.conversation_id ? 'chat' : 'palette'"
              :board-id="boardId"
              :source-id="board.source.id"
              :draft="draft"
              :etag="draftEtag"
              @updated="handleEditorUpdated"
            />
            <BoardRenderer
              v-else
              :key="renderKey"
              :context="rendererContext"
              :page="draft.page"
              :interaction="draft.interaction"
              :calibers="draftCalibers"
              :on-page-error="handleRendererError"
            />
          </section>
        </template>
      </div>
    </div>

    <Dialog v-if="draft?.blockers.length" v-model:open="blockersOpen">
      <DialogContent class="w-[min(94vw,620px)]">
        <DialogHeader>
          <DialogTitle>保存版本前还有 {{ draft.blockers.length }} 项待处理</DialogTitle>
          <DialogDescription>可以继续编辑草稿，全部处理后才能保存正式版本。</DialogDescription>
        </DialogHeader>
            <ul data-draft-blockers class="scroll-area max-h-[60dvh] m-0 flex list-none flex-col gap-2 p-0">
              <li
                v-for="(blocker, idx) in draft.blockers"
                :key="`${blocker.code}-${idx}`"
                :data-blocker-code="blocker.code"
                class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-card px-3.5 py-2.5"
              >
                <div class="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                  <StatusBadge :tone="BLOCKER_META[blocker.code].tone">
                    {{ BLOCKER_META[blocker.code].label }}
                  </StatusBadge>
                  <span class="text-[13px] text-foreground">{{ blocker.message }}</span>
                  <span
                    v-if="blocker.ticket_no != null"
                    class="text-[12px] text-muted-foreground"
                  >
                    （工单 #{{ blocker.ticket_no }}）
                  </span>
                  <span
                    v-if="blocker.widget_id"
                    class="text-[12px] text-muted-foreground"
                  >
                    组件：{{ blocker.widget_id }}
                  </span>
                </div>

                <div class="flex shrink-0 items-center gap-1.5">
                  <Button
                    v-if="blocker.code === 'CALIBER_UNCONFIRMED'"
                    type="button"
                    variant="outline"
                    size="mini"
                    @click="blockersOpen = false; focusCaliber(blocker.caliber_id)"
                  >
                    去确认口径
                  </Button>
                  <Button
                    v-if="
                      ['TASK_CANCELLED', 'VERIFICATION_FAILED', 'VERIFICATION_INCONCLUSIVE', 'EXECUTION_FAILED'].includes(
                        blocker.code,
                      )
                    "
                    type="button"
                    variant="outline"
                    size="mini"
                    :disabled="rechecking || isArchived"
                    @click="blockersOpen = false; runRecheck()"
                  >
                    重新核对
                  </Button>
                  <Button v-if="blocker.code === 'EMPTY_PAGE'" variant="outline" size="mini"
                    @click="blockersOpen = false; rail = 'palette'">打开组件库</Button>
                  <Button v-if="blocker.code === 'CALIBER_INPUT_MISSING' && board?.conversation_id" variant="outline" size="mini"
                    @click="blockersOpen = false; rail = 'chat'">返回对话</Button>
                  <Button
                    v-if="blocker.execution_id"
                    type="button"
                    variant="outline"
                    size="mini"
                    @click="blockersOpen = false; openEvidence(blocker.execution_id)"
                  >
                    查看依据
                  </Button>
                </div>
              </li>
            </ul>
      </DialogContent>
    </Dialog>

    <!-- 保存正式版本确认弹窗 -->
    <Dialog v-model:open="saveDialogOpen">
      <DialogContent class="w-[min(94vw,480px)]">
        <div data-save-version-dialog class="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>保存为正式版本</DialogTitle>
            <DialogDescription>
              正式版本不可修改，打开时将脱离 AI 模型与 Worker 直接实时查询数据并复验当前授权。
            </DialogDescription>
          </DialogHeader>

          <div class="flex flex-col gap-3.5">
            <div class="rounded-xl border border-border bg-secondary/50 p-3 text-[12.5px] text-muted-foreground">
              <div>看板：{{ board?.title }}</div>
              <div>当前草稿修订号：#{{ draft?.revision }}</div>
              <div>数据源：{{ board?.source.name }}</div>
            </div>

            <Checkbox v-model="previewConfirmed" data-save-preview-checkbox>
              我已预览并确认结果，将其保存为正式版本
            </Checkbox>

            <NoticeBar v-if="saveError" tone="danger" :title="saveError">
              <ul v-if="saveBlockedItems.length" class="m-0 mt-1 list-disc pl-4">
                <li v-for="(item, idx) in saveBlockedItems" :key="idx">
                  {{ item.message }}
                </li>
              </ul>
            </NoticeBar>
          </div>

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              :disabled="savingVersion"
              @click="saveDialogOpen = false"
            >
              取消
            </Button>
            <Button
              type="button"
              data-save-version-confirm
              :disabled="!previewConfirmed || savingVersion"
              :aria-busy="savingVersion"
              @click="submitSaveVersion"
            >
              <LoaderCircle v-if="savingVersion" :size="14" class="animate-spin" aria-hidden="true" />
              {{ savingVersion ? '正在核对并保存…' : '确认保存版本' }}
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>

    <!-- 版本历史弹窗 -->
    <Dialog v-model:open="versionsOpen">
      <DialogContent class="w-[min(94vw,540px)]">
        <div data-versions-dialog class="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle class="flex items-center gap-2">
              <History :size="16" class="text-primary" aria-hidden="true" />
              {{ board?.latest_version ? `V${board.latest_version.version_no}` : '版本历史' }}
            </DialogTitle>
            <DialogDescription>
              每个正式版本均为不可变快照，可随时打开独立运行或恢复为草稿继续迭代。
            </DialogDescription>
          </DialogHeader>

          <SkeletonBlock v-if="versionsQuery.isPending.value" :lines="3" :line-height="36" />
          <ErrorState
            v-else-if="versionsQuery.error.value"
            compact
            :error="versionsQuery.error.value"
            @retry="versionsQuery.refetch()"
          />
          <EmptyState
            v-else-if="!versionsQuery.data.value?.items.length"
            :icon="History"
            title="还没有已保存版本"
            description="确认口径并完成核对后，点击顶栏「保存版本」即可创建第一个正式版本。"
          />
          <ul v-else class="m-0 flex list-none flex-col gap-2 p-0">
            <li
              v-for="ver in versionsQuery.data.value.items"
              :key="ver.id"
              class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-secondary/40 px-3.5 py-2.5"
            >
              <div class="flex flex-col gap-0.5">
                <div class="flex items-center gap-2">
                  <StatusBadge tone="primary">V{{ ver.version_no }}</StatusBadge>
                  <span class="text-[13px] font-medium">{{ ver.created_by }}</span>
                  <span
                    v-if="ver.data?.file_version_no != null"
                    class="text-[11.5px] text-muted-foreground"
                  >
                    文件 F{{ ver.data.file_version_no }}
                  </span>
                </div>
                <span class="text-[12px] text-muted-foreground">
                  保存于 {{ formatDateTime(ver.created_at) }}
                </span>
              </div>
              <Button as-child variant="outline" size="sm" @click="versionsOpen = false">
                <RouterLink
                  :to="{ name: 'board-page', params: { boardId, versionId: ver.id } }"
                >
                  <ExternalLink :size="13" aria-hidden="true" />
                  打开运行页
                </RouterLink>
              </Button>
            </li>
          </ul>
        </div>
      </DialogContent>
    </Dialog>

    <!-- 执行审计、依据详情与分享浮层 -->
    <ExecutionAuditDrawer
      v-model:open="auditOpen"
      :board-id="boardId"
      :board-title="board?.title"
    />
    <EvidenceDrawer v-model:open="evidenceOpen" :execution-id="selectedExecutionId" :output-id="selectedOutput" />
    <ShareDialog
      v-model:open="shareOpen"
      :board-id="boardId"
      :board-title="board?.title"
      :default-version-id="board?.latest_version?.id ?? null"
    />
  </div>
</template>

<style scoped>
[data-draft-chat-rail] :deep([data-chat-rail]) {
  overflow-y: auto;
}
[data-draft-chat-rail] :deep([data-chat-rail] > .scroll-area) {
  min-height: 48px;
}

@media (max-width: 760px), (max-width: 1023px) and (max-height: 520px) {
  .draft-workspace [data-rail="canvas"] {
    display: flex;
  }
  .draft-workspace {
    flex-direction: column;
  }
  .draft-workspace > nav {
    width: 100%;
    flex-direction: row;
    justify-content: space-evenly;
    gap: 6px;
    padding: 10px 6px;
    border-right: none;
    border-bottom: 1px solid var(--border);
  }
  .draft-workspace [data-rail] {
    width: 42px;
    gap: 3px;
    padding: 7px 2px;
  }
  [data-draft-chat-rail] {
    position: static;
    width: 100%;
    flex: 1;
    border: 0;
    box-shadow: none;
  }
  /* 对话保持挂载以保留输入；收起或进入预览时直接释放整屏。 */
  .draft-workspace:has([data-rail="chat"][aria-pressed="true"]) > .draft-main {
    display: none;
  }
  .draft-main :deep([data-editor-left-sidebar]) {
    width: 100%;
  }
  .draft-main:has([data-editor-left-sidebar]) :deep([data-editor-canvas]) {
    visibility: hidden;
  }
}

@media (max-width: 1279px) {
  [data-draft-recheck-btn] {
    order: -1;
    flex-shrink: 0;
  }
}
@media (max-height: 520px) and (max-width: 1023px) {
  [data-board-draft-view] > header {
    min-height: 44px;
    flex-wrap: nowrap;
    overflow-x: auto;
  }
  [data-board-draft-view] > header > div {
    flex: none;
    width: auto;
    overflow: visible;
  }
  [data-board-draft-view] > header > div:first-child {
    max-width: 36vw;
  }
  .draft-main :deep([data-editor-empty-canvas]) {
    padding-block: 12px;
    gap: 6px;
  }
  .draft-main :deep([data-editor-empty-canvas] > span) {
    width: 34px;
    height: 34px;
    border-radius: 10px;
  }
  .draft-workspace > nav {
    padding-block: 3px;
  }
  .draft-workspace [data-rail] {
    flex-direction: row;
    justify-content: center;
    gap: 5px;
    width: auto;
    padding: 5px 10px;
  }
}

@media (min-width: 560px) and (max-width: 1023px) and (max-height: 520px) {
  /* 矮横屏将来源与助手标题并排，消息和操作共用完整宽度。 */
  [data-draft-chat-rail] :deep([data-chat-rail]) {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr) auto auto;
  }
  [data-draft-chat-rail] :deep([data-chat-rail] > header),
  [data-draft-chat-rail] :deep([data-chat-rail] > :has(> [data-chat-source-pill])) {
    grid-row: 1;
    min-width: 0;
    padding-block: 4px;
  }
  [data-draft-chat-rail] :deep([data-chat-rail] > .scroll-area),
  [data-draft-chat-rail] :deep([data-assistant-unavailable]) {
    grid-area: 2 / 1 / 3 / -1;
    min-height: 0;
    overflow-y: auto;
  }
  [data-draft-chat-rail] :deep([data-chat-rail] > :has([data-chat-error])) {
    grid-area: 3 / 1 / 4 / -1;
    max-height: 48px;
    overflow-y: auto;
  }
  [data-draft-chat-rail] :deep([data-chat-rail] > :has(> [data-model-composer])) {
    grid-area: 4 / 1 / 5 / -1;
    min-width: 0;
    padding: 5px 8px;
  }
}
</style>
