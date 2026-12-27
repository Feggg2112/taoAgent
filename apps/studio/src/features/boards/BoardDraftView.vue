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
  Bot,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Database,
  ExternalLink,
  Eye,
  FileSearch,
  History,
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
import { computed, ref, watch } from 'vue'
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
import { LowCodeEditor, type DraftUpdatedPayload } from '@/editor'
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
const caliberPanelOpen = ref(false)
const highlightedCaliberId = ref<string | null>(null)
const confirmingCaliberId = ref<string | null>(null)
const caliberError = ref<string | null>(null)

// 存在待确认口径时自动展开面板，提醒业务员逐条确认
watch(
  unconfirmedCount,
  (count) => {
    if (count > 0) caliberPanelOpen.value = true
  },
  { immediate: true },
)

/** 从分析定义中查找口径术语与文字描述，辅助展示口径标题。 */
function caliberMeta(caliberId: string): { term: string; statement: string | null } {
  const found = draft.value?.analysis.calibers?.find((c) => c.id === caliberId)
  return {
    term: found?.term ?? caliberId,
    statement: found?.statement ?? null,
  }
}

/** 定位并高亮阻断项对应的口径卡片。 */
function focusCaliber(caliberId: string | null | undefined) {
  caliberPanelOpen.value = true
  highlightedCaliberId.value = caliberId ?? null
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
const selectedExecutionId = ref<string | null>(null)
const workspaceMode = ref<'preview' | 'edit'>('preview')
const chatOpen = ref(false)

function openEvidence(executionId: string) {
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
    <header
      class="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-border bg-card px-4 py-2.5 max-[760px]:px-3"
    >
      <div class="flex min-w-0 flex-wrap items-center gap-2">
        <Button as-child variant="ghost" size="sm">
          <RouterLink :to="{ name: 'boards' }">
            <ArrowLeft :size="14" aria-hidden="true" />
            我的看板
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
          class="hidden items-center gap-1.5 text-[12px] text-muted-foreground lg:flex"
        >
          <Database :size="13" aria-hidden="true" />
          <span>{{ board.source.name }}</span>
          <span class="rounded border border-border bg-secondary px-1.5 py-0.5 text-[11px]">
            {{ sourceKindLabel(board.source.kind) }}
          </span>
          <template v-if="draft?.data?.file_version_no != null">
            <span>· 文件 F{{ draft.data.file_version_no }}</span>
          </template>
        </div>
      </div>

      <!-- 右侧操作按钮组 -->
      <div class="flex flex-wrap items-center gap-1.5">
        <Button
          v-if="board?.conversation_id"
          type="button"
          :variant="chatOpen ? 'default' : 'outline'"
          size="sm"
          data-draft-chat-toggle
          @click="chatOpen = !chatOpen"
        >
          <Bot :size="14" aria-hidden="true" />
          分析助手
        </Button>

        <div
          v-if="draft"
          role="group"
          aria-label="草稿视图模式"
          class="inline-flex rounded-lg border border-border bg-secondary/60 p-0.5"
        >
          <button
            type="button"
            data-draft-mode-preview
            :aria-pressed="workspaceMode === 'preview'"
            class="inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-[12px] font-semibold transition-colors"
            :class="
              workspaceMode === 'preview'
                ? 'bg-card text-primary shadow-xs'
                : 'text-muted-foreground hover:text-foreground'
            "
            @click="workspaceMode = 'preview'"
          >
            <Eye :size="13" aria-hidden="true" />
            预览
          </button>
          <button
            type="button"
            data-draft-mode-edit
            :aria-pressed="workspaceMode === 'edit'"
            :disabled="isArchived"
            class="inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-[12px] font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-50"
            :class="
              workspaceMode === 'edit'
                ? 'bg-card text-primary shadow-xs'
                : 'text-muted-foreground hover:text-foreground'
            "
            @click="workspaceMode = 'edit'"
          >
            <LayoutGrid :size="13" aria-hidden="true" />
            低代码编辑
          </button>
        </div>

        <Button
          v-if="explanations.length"
          type="button"
          variant="outline"
          size="sm"
          data-draft-calibers-toggle
          @click="caliberPanelOpen = !caliberPanelOpen"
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
          variant="outline"
          size="sm"
          data-draft-recheck-btn
          :disabled="rechecking || isArchived || !draft"
          @click="runRecheck"
        >
          <LoaderCircle v-if="rechecking" :size="14" class="animate-spin" aria-hidden="true" />
          <RefreshCw v-else :size="14" aria-hidden="true" />
          {{ rechecking ? '正在核对…' : '重新核对' }}
        </Button>

        <Button
          type="button"
          size="sm"
          data-draft-save-btn
          :disabled="!canSaveVersion"
          :title="
            isArchived
              ? '已归档看板不可保存版本'
              : draft && draft.blockers.length > 0
                ? '存在未解除的阻断项，请先处理后再保存'
                : '确认预览并保存为不可变正式版本'
          "
          @click="openSaveDialog"
        >
          <Save :size="14" aria-hidden="true" />
          保存版本
        </Button>

        <Button
          type="button"
          variant="outline"
          size="sm"
          data-draft-versions-btn
          @click="openVersionsHistory"
        >
          <History :size="14" aria-hidden="true" />
          版本历史
        </Button>

        <Button
          type="button"
          variant="outline"
          size="sm"
          data-draft-audit-btn
          @click="auditOpen = true"
        >
          <FileSearch :size="14" aria-hidden="true" />
          执行审计
        </Button>

        <Button
          type="button"
          variant="outline"
          size="sm"
          data-draft-share-btn
          :disabled="isArchived || !board"
          @click="shareOpen = true"
        >
          <Share2 :size="14" aria-hidden="true" />
          分享
        </Button>
      </div>
    </header>

    <!-- 主体区：左侧可选 AI 对话轨 + 右侧草稿预览/低代码编辑滚动区 -->
    <div class="flex min-h-0 flex-1 overflow-hidden max-[960px]:flex-col">
      <aside
        v-if="chatOpen && board?.conversation_id"
        data-draft-chat-rail
        class="flex min-h-0 w-[360px] shrink-0 flex-col border-r border-border bg-card max-[960px]:max-h-[45dvh] max-[960px]:w-full max-[960px]:border-r-0 max-[960px]:border-b"
      >
        <ChatRail
          :conversation-id="board.conversation_id"
          mode="business"
          :board-id="boardId"
          :source-id="board.source.id"
          :source-name="board.source.name"
          :readonly="isArchived"
          @draft-updated="reloadAll"
          @open-execution="(res) => openEvidence(res.execution_id)"
          @open-files="router.push({ name: 'files' })"
        />
      </aside>

      <!-- 主内容滚动区 -->
      <div class="scroll-area flex min-h-0 min-w-0 flex-1 flex-col gap-4 p-4 sm:p-5">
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

          <!-- 阻断项清单（存在任意阻断时锁定仅留草稿，列出每项原因与修正入口） -->
          <section
            v-if="draft.blockers.length > 0"
            data-draft-blockers
            class="flex flex-col gap-2.5 rounded-2xl border border-warn-line bg-warn/70 p-4"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex items-center gap-2 text-warn-ink">
                <ShieldAlert :size="16" aria-hidden="true" />
                <h2 class="m-0 text-[14px] font-[700]">
                  当前仅留草稿，还有 {{ draft.blockers.length }} 项阻断需先处理
                </h2>
              </div>
              <span class="text-[12px] text-warn-ink/80">全部解除后「保存版本」将自动解锁</span>
            </div>

            <ul class="m-0 flex list-none flex-col gap-2 p-0">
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
                    @click="focusCaliber(blocker.caliber_id)"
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
                    @click="runRecheck"
                  >
                    重新核对
                  </Button>
                  <Button
                    v-if="blocker.execution_id"
                    type="button"
                    variant="outline"
                    size="mini"
                    @click="openEvidence(blocker.execution_id)"
                  >
                    查看依据
                  </Button>
                </div>
              </li>
            </ul>
          </section>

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

          <!-- 画布渲染 / 低代码编辑区 -->
          <section
            class="flex flex-1 flex-col"
            :class="workspaceMode === 'edit' && !isArchived ? 'min-h-[620px]' : 'min-h-[320px]'"
            data-draft-canvas
          >
            <LowCodeEditor
              v-if="workspaceMode === 'edit' && !isArchived"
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
              版本历史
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
    <EvidenceDrawer v-model:open="evidenceOpen" :execution-id="selectedExecutionId" />
    <ShareDialog
      v-model:open="shareOpen"
      :board-id="boardId"
      :board-title="board?.title"
      :default-version-id="board?.latest_version?.id ?? null"
    />
  </div>
</template>
