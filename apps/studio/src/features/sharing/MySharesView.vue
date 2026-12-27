<script setup lang="ts">
/** 我的分享页（P-19）：按全部/有效/维护中/已失效筛选，支持复制、更新范围、取消与重新分享。 */
import {
  Button,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@agent-studio/ui'
import { useInfiniteQuery, useQueryClient } from '@tanstack/vue-query'
import {
  Copy,
  ExternalLink,
  LoaderCircle,
  Lock,
  RefreshCw,
  Share2,
  SlidersHorizontal,
  Trash2,
} from '@lucide/vue'
import { computed, ref } from 'vue'
import { api, call, isProblem } from '@/api/client'
import { IdempotentSubmission } from '@/api/idempotency'
import type { components } from '@/api/schema'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadMore from '@/components/LoadMore.vue'
import PageHeader from '@/components/PageHeader.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import { copyText } from '@/lib/clipboard'
import ShareDialog from './ShareDialog.vue'
import {
  endReasonLabel,
  formatDateTime,
  formatExpiry,
  formatRowScope,
  SHARE_STATE_META,
  sourceKindLabel,
} from './helpers'

type ShareItem = components['schemas']['ShareItem']
type ShareStateFilter = 'all' | 'ok' | 'paused' | 'ended'

const FILTER_TABS: readonly { id: ShareStateFilter; label: string }[] = [
  { id: 'all', label: '全部' },
  { id: 'ok', label: '有效' },
  { id: 'paused', label: '维护中' },
  { id: 'ended', label: '已失效' },
]

const queryClient = useQueryClient()
const activeFilter = ref<ShareStateFilter>('all')

const sharesQuery = useInfiniteQuery({
  queryKey: computed(() => ['shares', activeFilter.value]),
  initialPageParam: null as string | null,
  queryFn: ({ pageParam }) =>
    call(
      api.GET('/api/v1/shares', {
        params: {
          query: {
            state: activeFilter.value === 'all' ? undefined : activeFilter.value,
            cursor: pageParam ?? undefined,
            limit: 20,
          },
        },
      }),
    ),
  getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
})

const items = computed<ShareItem[]>(() =>
  (sharesQuery.data.value?.pages ?? []).flatMap((page) => page.items),
)
const isInitialLoading = computed(() => sharesQuery.isPending.value && items.value.length === 0)
const initialError = computed(() => (items.value.length === 0 ? sharesQuery.error.value : null))
const loadMoreError = computed(() => (items.value.length > 0 ? sharesQuery.error.value : null))

// 一键复制原链接
const copyingId = ref<string | null>(null)
const copySubmissions = new Map<string, IdempotentSubmission>()

async function copyShareLink(item: ShareItem) {
  if (copyingId.value) return
  copyingId.value = item.share_id
  let submission = copySubmissions.get(item.board.id)
  if (!submission) {
    submission = new IdempotentSubmission()
    copySubmissions.set(item.board.id, submission)
  }
  try {
    const result = await call(
      api.POST('/api/v1/boards/{board_id}/share', {
        params: {
          path: { board_id: item.board.id },
          header: submission.headers({ kind: 'copy', boardId: item.board.id }),
        },
        body: null,
      }),
    )
    submission.done()
    const ok = await copyText(result.url)
    showToast(ok ? '已复制原来的链接' : '链接已取出，请打开分享设置复制')
  } catch (error) {
    if (isProblem(error, 'SHARE_SETTINGS_REQUIRED')) {
      showToast('该分享链接已失效，请重新分享', 'error')
      await sharesQuery.refetch()
      return
    }
    showToast(isProblem(error) ? error.detail : '复制链接失败，请稍后重试', 'error')
  } finally {
    copyingId.value = null
  }
}

// 复用 ShareDialog 进行更新范围或重新分享
const dialogOpen = ref(false)
const dialogBoardId = ref('')
const dialogBoardTitle = ref('')
const dialogDefaultVersionId = ref<string | null>(null)
const dialogStartInUpdate = ref(false)

function openShareDialog(item: ShareItem, startInUpdate: boolean) {
  dialogBoardId.value = item.board.id
  dialogBoardTitle.value = item.board.title
  dialogDefaultVersionId.value = item.version.id
  dialogStartInUpdate.value = startInUpdate
  dialogOpen.value = true
}

// 取消分享二次确认
const revokeTarget = ref<ShareItem | null>(null)
const revokeOpen = ref(false)
const revoking = ref(false)
const revokeError = ref<string | null>(null)

function askRevoke(item: ShareItem) {
  revokeTarget.value = item
  revokeError.value = null
  revokeOpen.value = true
}

async function confirmRevoke() {
  const target = revokeTarget.value
  if (!target || revoking.value) return
  revoking.value = true
  revokeError.value = null
  try {
    await call(
      api.POST('/api/v1/shares/{share_id}/revoke', {
        params: { path: { share_id: target.share_id } },
      }),
    )
    revokeOpen.value = false
    showToast('分享已取消，原链接永久失效')
    await queryClient.invalidateQueries({ queryKey: ['shares'] })
  } catch (error) {
    revokeError.value = isProblem(error) ? error.detail : '取消分享失败，请稍后重试'
  } finally {
    revoking.value = false
  }
}

async function handleDialogChanged() {
  await queryClient.invalidateQueries({ queryKey: ['shares'] })
}
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col overflow-hidden px-5 pt-5 pb-4 max-[760px]:px-3.5">
    <PageHeader
      title="我的分享"
      description="每个看板最多保留一条有效链接；仅数据源维护为暂停，到期、取消、归档与失权均为永久失效且不支持延期。"
    >
      <template #actions>
        <Button
          type="button"
          variant="outline"
          size="sm"
          :disabled="sharesQuery.isFetching.value"
          @click="sharesQuery.refetch()"
        >
          <RefreshCw
            :size="14"
            :class="sharesQuery.isFetching.value && 'animate-spin'"
            aria-hidden="true"
          />
          刷新
        </Button>
      </template>
    </PageHeader>

    <!-- 状态筛选分段条 -->
    <div
      role="tablist"
      aria-label="分享状态筛选"
      class="mb-4 flex shrink-0 flex-wrap items-center gap-1.5 rounded-xl border border-border bg-card p-1 w-fit"
    >
      <button
        v-for="tab in FILTER_TABS"
        :key="tab.id"
        type="button"
        role="tab"
        :aria-selected="activeFilter === tab.id"
        :data-share-filter="tab.id"
        class="rounded-lg px-3 py-1.5 text-[13px] font-medium transition-colors"
        :class="
          activeFilter === tab.id
            ? 'bg-primary text-primary-foreground shadow-xs'
            : 'text-muted-foreground hover:bg-secondary hover:text-foreground'
        "
        @click="activeFilter = tab.id"
      >
        {{ tab.label }}
      </button>
    </div>

    <div class="scroll-area flex-1 pr-0.5">
      <SkeletonBlock
        v-if="isInitialLoading"
        :lines="5"
        :line-height="44"
        label="正在加载分享列表"
      />

      <ErrorState
        v-else-if="initialError"
        :error="initialError"
        :retrying="sharesQuery.isFetching.value"
        @retry="sharesQuery.refetch()"
      />

      <EmptyState
        v-else-if="items.length === 0"
        :icon="Share2"
        :title="activeFilter === 'all' ? '还没有分享链接' : '当前筛选下没有分享记录'"
        description="在已保存版本的看板中点击「分享」，即可生成固定版本和范围的只读访问链接。"
      >
        <Button as-child variant="default" size="sm">
          <RouterLink :to="{ name: 'boards' }">前往我的看板</RouterLink>
        </Button>
      </EmptyState>

      <div v-else class="flex flex-col gap-3">
        <div class="overflow-x-auto rounded-2xl border border-border bg-card shadow-[var(--as-shadow-card)]">
          <Table>
            <TableHeader>
              <TableRow class="bg-[var(--as-table-head-bg)]">
                <TableHead class="whitespace-nowrap">看板</TableHead>
                <TableHead class="whitespace-nowrap">来源</TableHead>
                <TableHead class="whitespace-nowrap">版本</TableHead>
                <TableHead class="whitespace-nowrap">范围与安全</TableHead>
                <TableHead class="whitespace-nowrap">状态</TableHead>
                <TableHead class="whitespace-nowrap">到期时间</TableHead>
                <TableHead class="text-right whitespace-nowrap">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <TableRow
                v-for="item in items"
                :key="item.share_id"
                :data-share-row="item.share_id"
              >
                <TableCell class="min-w-[180px]">
                  <div class="flex flex-col gap-1">
                    <div class="flex items-center gap-1.5">
                      <RouterLink
                        v-if="!item.board.archived"
                        :to="{
                          name: 'board-page',
                          params: { boardId: item.board.id, versionId: item.version.id },
                        }"
                        class="font-[600] text-foreground hover:text-primary hover:underline"
                      >
                        {{ item.board.title }}
                      </RouterLink>
                      <span v-else class="font-[600] text-muted-foreground">
                        {{ item.board.title }}
                      </span>
                      <StatusBadge v-if="item.board.archived" tone="neutral">已归档</StatusBadge>
                    </div>
                    <span class="text-[11.5px] text-muted-foreground">
                      创建于 {{ formatDateTime(item.created_at) }}
                    </span>
                  </div>
                </TableCell>

                <TableCell class="whitespace-nowrap">
                  <div class="flex flex-col gap-0.5">
                    <span class="text-[13px]">{{ item.source.name }}</span>
                    <span class="text-[11.5px] text-muted-foreground">
                      {{ sourceKindLabel(item.source.kind) }}
                    </span>
                  </div>
                </TableCell>

                <TableCell class="whitespace-nowrap">
                  <StatusBadge tone="primary">V{{ item.version.version_no }}</StatusBadge>
                </TableCell>

                <TableCell class="min-w-[200px]">
                  <div class="flex flex-col gap-1">
                    <span class="text-[12.5px] text-foreground">
                      {{ formatRowScope(item.row_scope) }}
                    </span>
                    <div class="flex flex-wrap items-center gap-1.5">
                      <StatusBadge :tone="item.allow_detail ? 'info' : 'neutral'">
                        {{ item.allow_detail ? '允许明细' : '仅汇总' }}
                      </StatusBadge>
                      <StatusBadge :tone="item.has_password ? 'warn' : 'neutral'">
                        <Lock v-if="item.has_password" :size="11" aria-hidden="true" />
                        {{ item.has_password ? '已设密码' : '无密码' }}
                      </StatusBadge>
                    </div>
                  </div>
                </TableCell>

                <TableCell class="min-w-[140px]">
                  <div class="flex flex-col gap-0.5">
                    <StatusBadge :tone="SHARE_STATE_META[item.state].tone">
                      {{ SHARE_STATE_META[item.state].label }}
                    </StatusBadge>
                    <span
                      v-if="item.state === 'ended' && item.end_reason"
                      class="text-[11.5px] text-muted-foreground"
                    >
                      {{ endReasonLabel(item.end_reason) }}
                    </span>
                  </div>
                </TableCell>

                <TableCell class="text-[12.5px] whitespace-nowrap text-muted-foreground">
                  {{ formatExpiry(item.expires_at) }}
                </TableCell>

                <TableCell class="text-right whitespace-nowrap">
                  <div class="flex items-center justify-end gap-1.5">
                    <template v-if="item.state !== 'ended'">
                      <Button
                        type="button"
                        variant="outline"
                        size="mini"
                        :data-share-copy="item.share_id"
                        :disabled="copyingId === item.share_id"
                        @click="copyShareLink(item)"
                      >
                        <LoaderCircle
                          v-if="copyingId === item.share_id"
                          :size="12"
                          class="animate-spin"
                          aria-hidden="true"
                        />
                        <Copy v-else :size="12" aria-hidden="true" />
                        复制链接
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="mini"
                        :data-share-edit-binding="item.share_id"
                        @click="openShareDialog(item, true)"
                      >
                        <SlidersHorizontal :size="12" aria-hidden="true" />
                        更新范围
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="mini"
                        class="text-destructive hover:text-destructive"
                        :data-share-revoke="item.share_id"
                        @click="askRevoke(item)"
                      >
                        <Trash2 :size="12" aria-hidden="true" />
                        取消
                      </Button>
                    </template>
                    <template v-else>
                      <Button
                        v-if="!item.board.archived"
                        type="button"
                        variant="outline"
                        size="mini"
                        :data-share-recreate="item.share_id"
                        @click="openShareDialog(item, false)"
                      >
                        <ExternalLink :size="12" aria-hidden="true" />
                        重新分享
                      </Button>
                      <span v-else class="text-[12px] text-muted-foreground">已归档不可分享</span>
                    </template>
                  </div>
                </TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </div>

        <LoadMore
          :has-more="Boolean(sharesQuery.hasNextPage.value)"
          :loading="sharesQuery.isFetchingNextPage.value"
          :error="loadMoreError"
          end-text="已加载全部记录"
          @load="sharesQuery.fetchNextPage()"
        />
      </div>
    </div>

    <ShareDialog
      v-model:open="dialogOpen"
      :board-id="dialogBoardId"
      :board-title="dialogBoardTitle"
      :default-version-id="dialogDefaultVersionId"
      :start-in-update="dialogStartInUpdate"
      @changed="handleDialogChanged"
    />

    <ConfirmDialog
      v-model:open="revokeOpen"
      tone="danger"
      title="取消这个分享链接？"
      :description="`取消后「${revokeTarget?.board.title ?? ''}」的分享链接会立即永久失效，无法恢复。`"
      :impacts="[
        '访客下次操作或刷新时将立刻清空数据并提示失效',
        '原链接不可延期或恢复，如需分享请重新创建',
      ]"
      confirm-text="确认取消分享"
      :pending="revoking"
      @confirm="confirmRevoke"
    >
      <p v-if="revokeError" role="alert" class="m-0 text-[12.5px] text-danger-ink">
        {{ revokeError }}
      </p>
    </ConfirmDialog>
  </div>
</template>
