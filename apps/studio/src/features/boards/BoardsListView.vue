<script setup lang="ts">
/**
 * 看板列表与归档页（P-13 我的看板 / P-14 已归档看板）。
 *
 * - 双页签切换活跃与已归档列表，看板无删除入口，仅支持归档与恢复。
 * - 归档严格执行两步确认：先 `confirmed: false` 获取永久失效分享数 `shares_ending`，再 `confirmed: true` 执行。
 */
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  FormField,
  Input,
} from '@agent-studio/ui'
import { useInfiniteQuery, useQueryClient } from '@tanstack/vue-query'
import {
  Archive,
  ArchiveRestore,
  Clock,
  Database,
  ExternalLink,
  LayoutDashboard,
  LoaderCircle,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  SquarePen,
} from '@lucide/vue'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, call, isProblem } from '@/api/client'
import type { components } from '@/api/schema'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadMore from '@/components/LoadMore.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import PageHeader from '@/components/PageHeader.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import { formatDateTime, sourceKindLabel } from './helpers'

type BoardSummary = components['schemas']['BoardSummary']

/** BoardsListView 组件属性。 */
interface Props {
  /** 是否默认显示已归档页签（由路由 `/boards/archived` 传入）。 @default false */
  archived?: boolean
}

const { archived = false } = defineProps<Props>()

const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()

/** 当前是否处于「已归档」页签，优先跟随路由名，无路由时回退到 prop。 */
const isArchivedTab = computed(() => {
  if (route.name === 'boards-archived') return true
  if (route.name === 'boards') return false
  return archived
})

// 搜索词（从地址栏 `q` 初始化）
const searchInput = ref(typeof route.query.q === 'string' ? route.query.q : '')
const activeSearch = ref(searchInput.value.trim())

let searchTimer: ReturnType<typeof setTimeout> | undefined
watch(searchInput, (value) => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    activeSearch.value = value.trim()
  }, 220)
})

function submitSearch() {
  clearTimeout(searchTimer)
  activeSearch.value = searchInput.value.trim()
}

function switchTab(targetArchived: boolean) {
  if (targetArchived === isArchivedTab.value) return
  void router.push({
    name: targetArchived ? 'boards-archived' : 'boards',
    query: activeSearch.value ? { q: activeSearch.value } : undefined,
  })
}

const boardsQuery = useInfiniteQuery({
  queryKey: computed(() => ['boards', isArchivedTab.value ? 'archived' : 'active', activeSearch.value]),
  initialPageParam: null as string | null,
  queryFn: ({ pageParam }) =>
    call(
      api.GET('/api/v1/boards', {
        params: {
          query: {
            q: activeSearch.value || undefined,
            archived: isArchivedTab.value,
            cursor: pageParam ?? undefined,
            limit: 20,
          },
        },
      }),
    ),
  getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
})

const items = computed<BoardSummary[]>(() =>
  (boardsQuery.data.value?.pages ?? []).flatMap((page) => page.items),
)
const isInitialLoading = computed(() => boardsQuery.isPending.value && items.value.length === 0)
const initialError = computed(() => (items.value.length === 0 ? boardsQuery.error.value : null))
const loadMoreError = computed(() => (items.value.length > 0 ? boardsQuery.error.value : null))

// ---------------------------------------------------------------- 改名弹窗

const renameOpen = ref(false)
const renameTarget = ref<BoardSummary | null>(null)
const renameTitle = ref('')
const renameSubmitting = ref(false)
const renameError = ref<string | null>(null)

function openRename(board: BoardSummary) {
  renameTarget.value = board
  renameTitle.value = board.title
  renameError.value = null
  renameOpen.value = true
}

async function submitRename() {
  const target = renameTarget.value
  const nextTitle = renameTitle.value.trim()
  if (!target || renameSubmitting.value) return
  if (!nextTitle) {
    renameError.value = '看板名称不能为空'
    return
  }
  renameSubmitting.value = true
  renameError.value = null
  try {
    await call(
      api.PATCH('/api/v1/boards/{board_id}', {
        params: { path: { board_id: target.id } },
        body: { title: nextTitle },
      }),
    )
    renameOpen.value = false
    showToast('看板名称已更新')
    await queryClient.invalidateQueries({ queryKey: ['boards'] })
  } catch (error) {
    renameError.value = isProblem(error) ? error.detail : '改名失败，请稍后重试'
  } finally {
    renameSubmitting.value = false
  }
}

// ---------------------------------------------------------------- 归档两步确认

const archiveOpen = ref(false)
const archiveTarget = ref<BoardSummary | null>(null)
const archiveCheckingId = ref<string | null>(null)
const archiveSharesEnding = ref<number>(0)
const archiveSubmitting = ref(false)
const archiveError = ref<string | null>(null)

/** 归档第 1 步：提交 `confirmed: false` 查询受影响的分享数量后再弹二次确认。 */
async function startArchive(board: BoardSummary) {
  if (archiveCheckingId.value) return
  archiveCheckingId.value = board.id
  archiveError.value = null
  try {
    const preview = await call(
      api.POST('/api/v1/boards/{board_id}/archive', {
        params: { path: { board_id: board.id } },
        body: { confirmed: false },
      }),
    )
    archiveTarget.value = board
    archiveSharesEnding.value = typeof preview?.shares_ending === 'number' ? preview.shares_ending : 0
    archiveOpen.value = true
  } catch (error) {
    showToast(isProblem(error) ? error.detail : '获取归档影响失败，请稍后重试', 'error')
  } finally {
    archiveCheckingId.value = null
  }
}

const archiveImpacts = computed(() => {
  const impacts: string[] = []
  if (archiveSharesEnding.value > 0) {
    impacts.push(`${archiveSharesEnding.value} 条有效分享链接将立即永久失效（恢复看板也不会恢复链接）`)
  } else {
    impacts.push('当前没有受影响的有效分享链接')
  }
  impacts.push('进行中的分析任务将被取消')
  impacts.push('草稿、已保存版本与对话记录均会完整保留，随时可在「已归档」恢复')
  impacts.push('归档不会解除对上传文件的引用')
  return impacts
})

/** 归档第 2 步：用户确认后提交 `confirmed: true` 正式归档。 */
async function confirmArchive() {
  const target = archiveTarget.value
  if (!target || archiveSubmitting.value) return
  archiveSubmitting.value = true
  archiveError.value = null
  try {
    await call(
      api.POST('/api/v1/boards/{board_id}/archive', {
        params: { path: { board_id: target.id } },
        body: { confirmed: true },
      }),
    )
    archiveOpen.value = false
    showToast('看板已归档，移至「已归档」列表')
    await queryClient.invalidateQueries({ queryKey: ['boards'] })
    await queryClient.invalidateQueries({ queryKey: ['shares'] })
  } catch (error) {
    archiveError.value = isProblem(error) ? error.detail : '归档失败，请稍后重试'
  } finally {
    archiveSubmitting.value = false
  }
}

// ---------------------------------------------------------------- 已归档恢复确认

const restoreOpen = ref(false)
const restoreTarget = ref<BoardSummary | null>(null)
const restoreSubmitting = ref(false)
const restoreError = ref<string | null>(null)

function openRestore(board: BoardSummary) {
  restoreTarget.value = board
  restoreError.value = null
  restoreOpen.value = true
}

async function confirmRestore() {
  const target = restoreTarget.value
  if (!target || restoreSubmitting.value) return
  restoreSubmitting.value = true
  restoreError.value = null
  try {
    await call(
      api.POST('/api/v1/boards/{board_id}/restore', {
        params: { path: { board_id: target.id } },
      }),
    )
    restoreOpen.value = false
    showToast('看板已恢复，原已失效的分享链接不会恢复')
    await queryClient.invalidateQueries({ queryKey: ['boards'] })
  } catch (error) {
    restoreError.value = isProblem(error) ? error.detail : '恢复看板失败，请稍后重试'
  } finally {
    restoreSubmitting.value = false
  }
}
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col overflow-hidden px-5 pt-5 pb-4 max-[760px]:px-3.5">
    <PageHeader
      :title="isArchivedTab ? '已归档看板' : '我的看板'"
      :description="
        isArchivedTab
          ? '已归档的看板会完整保留草稿、版本与对话，恢复后可继续编辑与取数；原有已失效的分享链接不会自动恢复。'
          : '管理您的分析草稿与已保存版本；看板仅支持归档与恢复，不会永久删除历史资产。'
      "
    >
      <template #actions>
        <Button
          type="button"
          variant="outline"
          size="sm"
          :disabled="boardsQuery.isFetching.value"
          @click="boardsQuery.refetch()"
        >
          <RefreshCw
            :size="14"
            :class="boardsQuery.isFetching.value && 'animate-spin'"
            aria-hidden="true"
          />
          刷新
        </Button>
        <Button v-if="!isArchivedTab" as-child size="sm">
          <RouterLink :to="{ name: 'home' }">
            <Plus :size="14" aria-hidden="true" />
            新建看板
          </RouterLink>
        </Button>
      </template>
    </PageHeader>

    <!-- 页签切换与名称检索栏 -->
    <div class="mb-4 flex shrink-0 flex-wrap items-center justify-between gap-3">
      <div
        role="tablist"
        aria-label="看板分类"
        class="flex items-center gap-1 rounded-xl border border-border bg-card p-1"
      >
        <button
          type="button"
          role="tab"
          :aria-selected="!isArchivedTab"
          data-boards-tab="active"
          class="rounded-lg px-3.5 py-1.5 text-[13px] font-medium transition-colors"
          :class="
            !isArchivedTab
              ? 'bg-primary text-primary-foreground shadow-xs'
              : 'text-muted-foreground hover:bg-secondary hover:text-foreground'
          "
          @click="switchTab(false)"
        >
          我的看板
        </button>
        <button
          type="button"
          role="tab"
          :aria-selected="isArchivedTab"
          data-boards-tab="archived"
          class="rounded-lg px-3.5 py-1.5 text-[13px] font-medium transition-colors"
          :class="
            isArchivedTab
              ? 'bg-primary text-primary-foreground shadow-xs'
              : 'text-muted-foreground hover:bg-secondary hover:text-foreground'
          "
          @click="switchTab(true)"
        >
          已归档
        </button>
      </div>

      <form class="relative w-full sm:w-72" @submit.prevent="submitSearch">
        <Search
          :size="15"
          class="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted-foreground"
          aria-hidden="true"
        />
        <Input
          v-model="searchInput"
          type="search"
          data-boards-search
          placeholder="按看板名称搜索…"
          class="pl-9"
        />
      </form>
    </div>

    <div class="scroll-area flex-1 pr-0.5">
      <SkeletonBlock
        v-if="isInitialLoading"
        :lines="4"
        :line-height="64"
        label="正在加载看板列表"
      />

      <ErrorState
        v-else-if="initialError"
        :error="initialError"
        :retrying="boardsQuery.isFetching.value"
        @retry="boardsQuery.refetch()"
      />

      <EmptyState
        v-else-if="items.length === 0"
        :icon="isArchivedTab ? Archive : LayoutDashboard"
        :title="
          activeSearch
            ? '没有匹配的看板'
            : isArchivedTab
              ? '还没有已归档的看板'
              : '还没有创建看板'
        "
        :description="
          activeSearch
            ? '换个关键词试试，或清空搜索查看全部看板。'
            : isArchivedTab
              ? '归档后的看板会保存在这里，随时可以恢复继续使用。'
              : '从新建看板首页选择一个数据源并提问，即可生成您的第一个看板。'
        "
      >
        <Button v-if="activeSearch" type="button" variant="outline" size="sm" @click="searchInput = ''">
          清空搜索
        </Button>
        <Button v-else-if="!isArchivedTab" as-child size="sm">
          <RouterLink :to="{ name: 'home' }">去新建看板</RouterLink>
        </Button>
      </EmptyState>

      <div v-else class="flex flex-col gap-4">
        <div class="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <article
            v-for="board in items"
            :key="board.id"
            :data-board-card="board.id"
            class="flex flex-col justify-between gap-3.5 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)] transition-colors hover:border-primary/40"
          >
            <div class="flex flex-col gap-2.5">
              <div class="flex items-start justify-between gap-2">
                <h2 class="m-0 line-clamp-2 text-[15px] leading-[1.4] font-[680] text-foreground">
                  {{ board.title }}
                </h2>
                <StatusBadge v-if="board.latest_version" tone="ok">
                  V{{ board.latest_version.version_no }}
                </StatusBadge>
                <StatusBadge v-else tone="neutral">未保存版本</StatusBadge>
              </div>

              <div class="flex flex-wrap items-center gap-2 text-[12px] text-muted-foreground">
                <span class="inline-flex items-center gap-1">
                  <Database :size="13" aria-hidden="true" />
                  {{ board.source.name }}
                </span>
                <span class="rounded border border-border bg-secondary px-1.5 py-0.5 text-[11px]">
                  {{ sourceKindLabel(board.source.kind) }}
                </span>
              </div>

              <NoticeBar
                v-if="board.data_held"
                tone="warn"
                data-board-data-held
                class="px-2.5 py-1.5 text-[12px]"
              >
                数据停在旧文件版本，请进入看板查看新文件兼容情况。
              </NoticeBar>

              <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-muted-foreground">
                <span class="inline-flex items-center gap-1">
                  <Clock :size="12" aria-hidden="true" />
                  更新于 {{ formatDateTime(board.updated_at) }}
                </span>
                <span v-if="board.archived_at">
                  归档于 {{ formatDateTime(board.archived_at) }}
                </span>
              </div>
            </div>

            <!-- 卡片底部操作区 -->
            <div class="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
              <template v-if="!isArchivedTab">
                <div class="flex flex-wrap items-center gap-1.5">
                  <Button
                    as-child
                    size="sm"
                    variant="default"
                    :data-board-open-draft="board.id"
                  >
                    <RouterLink :to="{ name: 'board-editor', params: { boardId: board.id } }">
                      <SquarePen :size="13" aria-hidden="true" />
                      进入草稿
                    </RouterLink>
                  </Button>
                  <Button
                    v-if="board.latest_version"
                    as-child
                    size="sm"
                    variant="outline"
                    :data-board-open-version="board.id"
                  >
                    <RouterLink
                      :to="{
                        name: 'board-page',
                        params: { boardId: board.id, versionId: board.latest_version.id },
                      }"
                    >
                      <ExternalLink :size="13" aria-hidden="true" />
                      打开 V{{ board.latest_version.version_no }}
                    </RouterLink>
                  </Button>
                </div>

                <div class="flex items-center gap-1">
                  <Button
                    type="button"
                    variant="ghost"
                    size="mini"
                    :data-board-rename="board.id"
                    @click="openRename(board)"
                  >
                    <Pencil :size="12" aria-hidden="true" />
                    改名
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="mini"
                    class="text-muted-foreground hover:text-destructive"
                    :data-board-archive="board.id"
                    :disabled="archiveCheckingId === board.id"
                    @click="startArchive(board)"
                  >
                    <LoaderCircle
                      v-if="archiveCheckingId === board.id"
                      :size="12"
                      class="animate-spin"
                      aria-hidden="true"
                    />
                    <Archive v-else :size="12" aria-hidden="true" />
                    归档
                  </Button>
                </div>
              </template>

              <template v-else>
                <span class="text-[12px] text-muted-foreground">已归档，恢复后可继续使用</span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  :data-board-restore="board.id"
                  @click="openRestore(board)"
                >
                  <ArchiveRestore :size="14" aria-hidden="true" />
                  恢复看板
                </Button>
              </template>
            </div>
          </article>
        </div>

        <LoadMore
          :has-more="Boolean(boardsQuery.hasNextPage.value)"
          :loading="boardsQuery.isFetchingNextPage.value"
          :error="loadMoreError"
          end-text="已加载全部看板"
          @load="boardsQuery.fetchNextPage()"
        />
      </div>
    </div>

    <!-- 改名弹窗 -->
    <Dialog v-model:open="renameOpen">
      <DialogContent class="w-[min(94vw,440px)]">
        <DialogHeader>
          <DialogTitle>重命名看板</DialogTitle>
          <DialogDescription>修改看板展示名称，不会影响已保存版本和分享链接。</DialogDescription>
        </DialogHeader>
        <form data-rename-dialog class="flex flex-col gap-4" @submit.prevent="submitRename">
          <FormField label="看板名称" for-id="board-rename-input" :error="renameError || undefined">
            <Input
              id="board-rename-input"
              v-model="renameTitle"
              name="board_title"
              maxlength="80"
              placeholder="请输入看板名称"
            />
          </FormField>
          <DialogFooter>
            <Button type="button" variant="outline" :disabled="renameSubmitting" @click="renameOpen = false">
              取消
            </Button>
            <Button type="submit" data-rename-submit :disabled="renameSubmitting">
              <LoaderCircle v-if="renameSubmitting" :size="14" class="animate-spin" aria-hidden="true" />
              保存名称
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>

    <!-- 归档二次确认弹窗（展示第 1 步返回的 shares_ending） -->
    <ConfirmDialog
      v-model:open="archiveOpen"
      tone="danger"
      title="归档这个看板？"
      :description="`确认归档「${archiveTarget?.title ?? ''}」？归档后该看板将移至「已归档」，期间不可编辑、取数或分享。`"
      :impacts="archiveImpacts"
      confirm-text="确认归档"
      :pending="archiveSubmitting"
      @confirm="confirmArchive"
    >
      <p v-if="archiveError" role="alert" class="m-0 text-[12.5px] text-danger-ink">
        {{ archiveError }}
      </p>
    </ConfirmDialog>

    <!-- 恢复看板确认弹窗 -->
    <ConfirmDialog
      v-model:open="restoreOpen"
      title="恢复这个看板？"
      :description="`恢复后「${restoreTarget?.title ?? ''}」将回到「我的看板」，保留的草稿、版本与对话均可继续使用。`"
      :impacts="[
        '归档时永久失效的分享链接不会恢复，如需分享请在恢复后重新创建',
        '打开页面时将按当前的数据源授权实时重新检查权限',
      ]"
      confirm-text="确认恢复"
      :pending="restoreSubmitting"
      @confirm="confirmRestore"
    >
      <p v-if="restoreError" role="alert" class="m-0 text-[12.5px] text-danger-ink">
        {{ restoreError }}
      </p>
    </ConfirmDialog>
  </div>
</template>
