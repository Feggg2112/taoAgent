<script setup lang="ts">
/**
 * 已保存页面与版本管理页（P-12，`board-page`）。
 *
 * - 支持访问指定版本 `/boards/:boardId/versions/:versionId` 或最新正式版本 `/boards/:boardId/versions`。
 * - 指定版本不存在时直接展示错误态，绝不静默回退至其他版本。
 * - 全程无 AI 模型与 Worker 依赖（模型调用 0 次），Web 实时直查数据与核对。
 * - 收到 `DATA_VERSION_CHANGED` 时自动刷新整页版本定义并提示用户。
 */
import { Button } from '@agent-studio/ui'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  ArrowLeft,
  Database,
  FileSearch,
  History,
  Link2,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  Share2,
  ShieldCheck,
  SquarePen,
} from '@lucide/vue'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, call, callWithRevision, ifMatch, isProblem, withTimeout } from '@/api/client'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import ExecutionAuditDrawer from '@/features/evidence/ExecutionAuditDrawer.vue'
import ShareDialog from '@/features/sharing/ShareDialog.vue'
import { BoardRenderer, type QueryContext } from '@/renderer'
import { formatDateTime, pageDataIssueLabel, sourceKindLabel } from './helpers'

const ATTACH_DATA_TIMEOUT_MS = 65_000

const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()

const boardId = computed(() => String(route.params.boardId ?? ''))
/** 路由里显式指定的版本编号；省略时打开最新版本。 */
const requestedVersionId = computed(() => {
  const raw = route.params.versionId
  return typeof raw === 'string' && raw.trim() ? raw.trim() : null
})

const renderKey = ref(0)
const dataChangedNotice = ref(false)
const reloadingDataVersion = ref(false)

// ---------------------------------------------------------------- 查询看板、版本清单与当前版本定义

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

const versionsQuery = useQuery({
  queryKey: computed(() => ['board-versions', boardId.value]),
  enabled: computed(() => Boolean(boardId.value)),
  queryFn: () =>
    call(
      api.GET('/api/v1/boards/{board_id}/versions', {
        params: { path: { board_id: boardId.value }, query: { limit: 50 } },
      }),
    ),
})

const board = computed(() => boardQuery.data.value ?? null)
const versionList = computed(() => versionsQuery.data.value?.items ?? [])
const isArchived = computed(() => board.value?.archived_at != null)

/** 最终要加载的版本编号：显式指定时绝不回退，省略时取最新版本。 */
const resolvedVersionId = computed<string | null>(() => {
  if (requestedVersionId.value) return requestedVersionId.value
  return board.value?.latest_version?.id ?? versionList.value[0]?.id ?? null
})

const versionQuery = useQuery({
  queryKey: computed(() => ['board-version-detail', resolvedVersionId.value]),
  enabled: computed(() => Boolean(resolvedVersionId.value)),
  queryFn: () =>
    call(
      api.GET('/api/v1/versions/{version_id}', {
        params: { path: { version_id: resolvedVersionId.value! } },
      }),
    ),
})

const version = computed(() => versionQuery.data.value ?? null)

/** 下拉选项：始终包含当前正在查看的版本，防止历史版本超页时无选中项。 */
const versionOptions = computed(() => {
  const options = versionList.value.map((item) => ({
    id: item.id,
    label: `V${item.version_no} · ${formatDateTime(item.created_at)}`,
  }))
  const cur = version.value
  if (cur && !options.some((opt) => opt.id === cur.id)) {
    options.unshift({ id: cur.id, label: `V${cur.version_no} · ${formatDateTime(cur.created_at)}` })
  }
  return options
})

watch(resolvedVersionId, () => {
  dataChangedNotice.value = false
})

const hasNoSavedVersions = computed(
  () =>
    !requestedVersionId.value &&
    !boardQuery.isPending.value &&
    !versionsQuery.isPending.value &&
    !boardQuery.error.value &&
    !resolvedVersionId.value,
)

const isInitialLoading = computed(() => {
  if (boardQuery.isPending.value && !board.value) return true
  if (!requestedVersionId.value && versionsQuery.isPending.value && !resolvedVersionId.value) {
    return true
  }
  return Boolean(resolvedVersionId.value) && versionQuery.isPending.value && !version.value
})

const loadError = computed(
  () => versionQuery.error.value ?? boardQuery.error.value ?? versionsQuery.error.value ?? null,
)

const rendererContext = computed<QueryContext>(() => ({
  kind: 'version',
  versionId: version.value?.id ?? resolvedVersionId.value ?? '',
  bindingNo: version.value?.data?.binding_no ?? null,
}))

/** 提取版本分析定义里的业务口径说明，供画布标题与组件展示。 */
const versionCalibers = computed(() => {
  const analysis = version.value?.analysis
  if (!analysis?.calibers?.length) return []
  return analysis.calibers.map((caliber) => {
    const planIds = (analysis.plans ?? [])
      .filter((plan) => plan.calibers?.some((pc) => pc.caliber_id === caliber.id))
      .map((plan) => plan.id)
    return {
      caliber_id: caliber.id,
      term: caliber.term,
      statement: caliber.statement,
      plan_ids: planIds,
    }
  })
})

/** 切换版本下拉。 */
function switchVersion(nextVersionId: string) {
  if (!nextVersionId || nextVersionId === resolvedVersionId.value) return
  void router.push({
    name: 'board-page',
    params: { boardId: boardId.value, versionId: nextVersionId },
  })
}

/** 手动刷新整页版本定义与组件取数。 */
async function refreshPage() {
  dataChangedNotice.value = false
  await Promise.all([
    boardQuery.refetch(),
    versionsQuery.refetch(),
    resolvedVersionId.value ? versionQuery.refetch() : Promise.resolve(),
  ])
  renderKey.value += 1
}

/** 渲染器取数上报 `DATA_VERSION_CHANGED` 时自动刷新整页版本定义，防止新旧文件数据混显。 */
async function handlePageError(code: string) {
  if (code === 'DATA_VERSION_CHANGED') {
    if (reloadingDataVersion.value) return
    reloadingDataVersion.value = true
    showToast('数据文件已切换到新版本，正在为您刷新页面')
    try {
      await versionQuery.refetch()
      renderKey.value += 1
      dataChangedNotice.value = true
    } finally {
      reloadingDataVersion.value = false
    }
    return
  }
  if (code === 'BOARD_ARCHIVED') {
    await boardQuery.refetch()
  }
}

// ---------------------------------------------------------------- 重新绑定数据（已解绑态）

const attachingData = ref(false)
const attachError = ref<string | null>(null)

async function reattachData() {
  if (!version.value || attachingData.value) return
  attachingData.value = true
  attachError.value = null
  try {
    const nextData = await call(
      api.POST('/api/v1/versions/{version_id}/attach-data', {
        params: { path: { version_id: version.value.id } },
        fetch: withTimeout(ATTACH_DATA_TIMEOUT_MS),
      }),
    )
    await versionQuery.refetch()
    renderKey.value += 1
    if (nextData.state === 'current') {
      showToast(`已重新绑定至文件版本 F${nextData.file_version_no ?? ''}`)
    } else {
      attachError.value = '新文件尚未通过试算检查，请查看下方原因'
    }
  } catch (error) {
    attachError.value = isProblem(error) ? error.detail : '重新绑定数据失败，请稍后重试'
  } finally {
    attachingData.value = false
  }
}

// ---------------------------------------------------------------- 恢复为草稿（携带草稿当前 ETag）

const restoreOpen = ref(false)
const restoring = ref(false)
const restoreError = ref<string | null>(null)

function openRestoreDialog() {
  if (!version.value || isArchived.value) return
  restoreError.value = null
  restoreOpen.value = true
}

/** 先读取当前草稿修订号，再带 `If-Match` 调用 `POST /versions/{version_id}/restore`。 */
async function confirmRestoreToDraft() {
  if (!version.value || restoring.value) return
  restoring.value = true
  restoreError.value = null
  try {
    const { revision } = await callWithRevision(
      api.GET('/api/v1/boards/{board_id}/draft', {
        params: { path: { board_id: boardId.value } },
      }),
    )
    await call(
      api.POST('/api/v1/versions/{version_id}/restore', {
        params: {
          path: { version_id: version.value.id },
          header: ifMatch(revision),
        },
      }),
    )
    restoreOpen.value = false
    showToast(`已用 V${version.value.version_no} 恢复为草稿`)
    await queryClient.invalidateQueries({ queryKey: ['board-draft', boardId.value] })
    await router.push({ name: 'board-editor', params: { boardId: boardId.value } })
  } catch (error) {
    restoreError.value = isProblem(error) ? error.detail : '恢复为草稿失败，请稍后重试'
  } finally {
    restoring.value = false
  }
}

// ---------------------------------------------------------------- 执行审计与分享浮层

const auditOpen = ref(false)
const shareOpen = ref(false)
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col overflow-hidden" data-board-version-view>
    <!-- 顶部运行栏 -->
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

        <h1
          data-version-board-title
          class="m-0 max-w-[240px] truncate text-[15px] font-[700] text-foreground"
          :title="board?.title"
        >
          {{ board?.title ?? '已保存看板' }}
        </h1>

        <StatusBadge v-if="version" data-version-badge tone="primary">
          V{{ version.version_no }}
        </StatusBadge>

        <!-- 版本切换下拉 -->
        <select
          v-if="versionOptions.length > 0"
          aria-label="切换正式版本"
          data-version-switcher
          :value="resolvedVersionId ?? ''"
          class="h-8 rounded-lg border border-input bg-card px-2.5 text-[12.5px] text-foreground outline-none focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring/40"
          @change="switchVersion(($event.target as HTMLSelectElement).value)"
        >
          <option v-for="item in versionOptions" :key="item.id" :value="item.id">
            {{ item.label }}
          </option>
        </select>

        <!-- 无 AI 独立运行提示（模型调用 0 次） -->
        <StatusBadge tone="ok" :icon="ShieldCheck" data-no-ai-badge>
          无 AI 独立运行 · 模型调用 0 次
        </StatusBadge>
      </div>

      <div class="flex flex-wrap items-center gap-1.5">
        <Button
          type="button"
          variant="outline"
          size="sm"
          data-version-refresh-btn
          :disabled="versionQuery.isFetching.value || reloadingDataVersion"
          @click="refreshPage"
        >
          <RefreshCw
            :size="14"
            :class="(versionQuery.isFetching.value || reloadingDataVersion) && 'animate-spin'"
            aria-hidden="true"
          />
          刷新
        </Button>

        <Button
          v-if="version && !isArchived"
          type="button"
          variant="outline"
          size="sm"
          data-version-restore-btn
          @click="openRestoreDialog"
        >
          <RotateCcw :size="14" aria-hidden="true" />
          恢复为草稿
        </Button>

        <Button v-if="!isArchived" as-child variant="outline" size="sm">
          <RouterLink :to="{ name: 'board-editor', params: { boardId } }">
            <SquarePen :size="14" aria-hidden="true" />
            进入草稿
          </RouterLink>
        </Button>

        <Button
          type="button"
          variant="outline"
          size="sm"
          data-version-audit-btn
          @click="auditOpen = true"
        >
          <FileSearch :size="14" aria-hidden="true" />
          执行审计
        </Button>

        <Button
          type="button"
          size="sm"
          data-version-share-btn
          :disabled="!version || isArchived"
          @click="shareOpen = true"
        >
          <Share2 :size="14" aria-hidden="true" />
          分享
        </Button>
      </div>
    </header>

    <!-- 来源与数据版本元信息条 -->
    <div
      v-if="version"
      class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border bg-secondary/45 px-4 py-2 text-[12px] text-muted-foreground max-[760px]:px-3"
    >
      <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span class="inline-flex items-center gap-1.5 font-medium text-foreground/85">
          <Database :size="13" aria-hidden="true" />
          {{ version.source.name }}
        </span>
        <span class="rounded border border-border bg-card px-1.5 py-0.5 text-[11px]">
          {{ sourceKindLabel(version.source.kind) }}
        </span>
        <span>保存于 {{ formatDateTime(version.created_at) }}</span>
        <template v-if="version.data">
          <span v-if="version.data.file_version_no != null" data-version-file-info>
            文件版本 F{{ version.data.file_version_no }}
          </span>
          <span v-if="version.data.uploaded_at">
            上传于 {{ formatDateTime(version.data.uploaded_at) }}
          </span>
        </template>
      </div>
      <span class="text-[11.5px]">Web 直查最新数据并执行独立核对，停用模型与 Worker 不受影响</span>
    </div>

    <!-- 主内容滚动区 -->
    <div class="scroll-area flex min-h-0 flex-1 flex-col gap-4 p-4 sm:p-5">
      <SkeletonBlock
        v-if="isInitialLoading"
        :lines="6"
        :line-height="36"
        label="正在加载已保存版本"
      />

      <EmptyState
        v-else-if="hasNoSavedVersions"
        :icon="History"
        title="该看板还没有正式版本"
        description="请先在草稿页确认口径并完成核对，再保存为可独立运行的正式版本。"
      >
        <Button as-child size="sm">
          <RouterLink :to="{ name: 'board-editor', params: { boardId } }">进入草稿</RouterLink>
        </Button>
      </EmptyState>

      <ErrorState
        v-else-if="loadError"
        :error="loadError"
        :retrying="versionQuery.isFetching.value"
        @retry="refreshPage"
      >
        <Button as-child variant="outline" size="sm">
          <RouterLink :to="{ name: 'boards' }">返回我的看板</RouterLink>
        </Button>
      </ErrorState>

      <template v-else-if="version">
        <NoticeBar v-if="isArchived" tone="warn" title="所属看板已归档">
          归档期间不可刷新取数、恢复为草稿或创建分享；如需继续使用请先前往「已归档」恢复看板。
        </NoticeBar>

        <NoticeBar
          v-if="dataChangedNotice"
          tone="info"
          title="数据版本已自动更新"
          data-version-changed-notice
        >
          检测到文件已切换到新版本，整页定义与查询结果已同步刷新。
        </NoticeBar>

        <!-- 文件停在旧版提示 -->
        <NoticeBar
          v-if="version.data?.state === 'held' && version.data.newer"
          tone="warn"
          :title="`数据停在旧文件版本 F${version.data.file_version_no ?? '-'}`"
        >
          <p class="m-0">
            新上传的文件版本 F{{ version.data.newer.file_version_no }} 未能自动切换，原因如下：
          </p>
          <ul v-if="version.data.newer.issues.length" class="m-0 mt-1 list-disc pl-4">
            <li v-for="(issue, idx) in version.data.newer.issues" :key="idx">
              {{ pageDataIssueLabel(issue) }}
            </li>
          </ul>
        </NoticeBar>

        <!-- 版本已解除数据绑定提示 -->
        <NoticeBar
          v-else-if="version.data?.state === 'detached'"
          tone="danger"
          title="该版本已解除数据绑定"
        >
          <p class="m-0">当前版本无法读取文件数据，可尝试重新绑定到最新文件版本。</p>
          <p v-if="attachError" class="m-0 mt-1 font-medium">{{ attachError }}</p>
          <template #actions>
            <Button
              type="button"
              variant="outline"
              size="sm"
              :disabled="attachingData || isArchived"
              @click="reattachData"
            >
              <LoaderCircle
                v-if="attachingData"
                :size="13"
                class="animate-spin"
                aria-hidden="true"
              />
              <Link2 v-else :size="13" aria-hidden="true" />
              重新绑定数据
            </Button>
          </template>
        </NoticeBar>

        <!-- 画布渲染区 -->
        <section class="flex min-h-[320px] flex-1 flex-col" data-version-canvas>
          <BoardRenderer
            :key="renderKey"
            :context="rendererContext"
            :page="version.page"
            :interaction="version.interaction"
            :calibers="versionCalibers"
            :on-page-error="handlePageError"
          />
        </section>
      </template>
    </div>

    <!-- 恢复为草稿确认弹窗 -->
    <ConfirmDialog
      v-model:open="restoreOpen"
      :title="`用 V${version?.version_no ?? ''} 恢复为草稿？`"
      description="将使用此版本的分析、页面和交互定义覆盖当前草稿，已保存的各正式版本不会发生任何改变。"
      :impacts="[
        '当前草稿中尚未保存的修改将被覆盖',
        '已有正式版本与现有分享链接均不受影响',
      ]"
      confirm-text="确认恢复为草稿"
      :pending="restoring"
      @confirm="confirmRestoreToDraft"
    >
      <p v-if="restoreError" role="alert" class="m-0 text-[12.5px] text-danger-ink">
        {{ restoreError }}
      </p>
    </ConfirmDialog>

    <!-- 执行审计抽屉与分享浮层 -->
    <ExecutionAuditDrawer
      v-model:open="auditOpen"
      :board-id="boardId"
      :board-title="board?.title"
    />
    <ShareDialog
      v-model:open="shareOpen"
      :board-id="boardId"
      :board-title="board?.title"
      :default-version-id="version?.id ?? null"
    />
  </div>
</template>
