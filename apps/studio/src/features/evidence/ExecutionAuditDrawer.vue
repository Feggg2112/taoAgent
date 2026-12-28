<script setup lang="ts">
import { formatExecutionTime } from "@/renderer/format"
/** 执行审计抽屉（T-19）：分页列出看板历次真实取数记录，点击任意行打开依据抽屉。 */
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@agent-studio/ui'
import { useInfiniteQuery } from '@tanstack/vue-query'
import { FileSearch, RefreshCw, ShieldCheck } from '@lucide/vue'
import { computed, nextTick, ref, watch } from 'vue'
import { api, call } from '@/api/client'
import type { components } from '@/api/schema'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadMore from '@/components/LoadMore.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { EvidenceDrawer } from '@/renderer'

type ExecutionSummary = components['schemas']['ExecutionSummary']

/** ExecutionAuditDrawer 组件属性。 */
interface Props {
  /** 看板编号。 */
  boardId: string
  /** 可选看板标题，用于抽屉副标题展示。 */
  boardTitle?: string
}

const { boardId, boardTitle } = defineProps<Props>()

/** 抽屉是否打开。 */
const open = defineModel<boolean>('open', { required: true })

/** 当前选中待查看依据的执行记录编号。 */
const selectedExecutionId = ref<string | null>(null)
/** 依据详情抽屉开关。 */
const evidenceOpen = ref(false)

const PURPOSE_LABELS: Record<ExecutionSummary['purpose'], string> = {
  render: '读页取数',
  drill: '明细下钻',
  preview: '草稿预览',
  save_check: '保存核对',
  switch_check: '换版试算',
  explore: '探索查询',
  members: '筛选候选',
  sample: '表采样',
  relation_probe: '关系探测',
}

const STATUS_META: Record<
  ExecutionSummary['status'],
  { label: string; tone: 'ok' | 'warn' | 'danger' | 'info' | 'primary' | 'neutral'; pulse?: boolean }
> = {
  succeeded: { label: '成功', tone: 'ok' },
  running: { label: '执行中', tone: 'primary', pulse: true },
  queued: { label: '排队中', tone: 'info' },
  failed: { label: '失败', tone: 'danger' },
  cancelled: { label: '已取消', tone: 'neutral' },
  rejected: { label: '已拒绝', tone: 'danger' },
}

const VERIFICATION_META: Record<
  string,
  { label: string; tone: 'ok' | 'warn' | 'danger' | 'neutral' }
> = {
  passed: { label: '核对通过', tone: 'ok' },
  failed: { label: '核对失败', tone: 'danger' },
  inconclusive: { label: '未核实', tone: 'warn' },
  insufficient: { label: '依据不足', tone: 'warn' },
}

const ACTOR_KIND_LABELS: Record<ExecutionSummary['actor']['kind'], string> = {
  user: '用户',
  agent: 'AI 助手',
  share: '分享访客',
  system: '系统',
}

const executionsQuery = useInfiniteQuery({
  queryKey: computed(() => ['board-executions', boardId]),
  enabled: computed(() => open.value && Boolean(boardId)),
  initialPageParam: null as string | null,
  queryFn: ({ pageParam }) =>
    call(
      api.GET('/api/v1/boards/{board_id}/executions', {
        params: {
          path: { board_id: boardId },
          query: { cursor: pageParam ?? undefined, limit: 20 },
        },
      }),
    ),
  getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
})

// 每次重新打开抽屉时主动刷新最新执行记录
watch(open, (isOpen) => {
  if (!isOpen) evidenceOpen.value = false
  if (isOpen && boardId) {
    void executionsQuery.refetch()
  }
})

const items = computed<ExecutionSummary[]>(() =>
  (executionsQuery.data.value?.pages ?? []).flatMap((page) => page.items),
)

const isInitialLoading = computed(() => executionsQuery.isPending.value && items.value.length === 0)
const initialError = computed(() => (items.value.length === 0 ? executionsQuery.error.value : null))
const loadMoreError = computed(() => (items.value.length > 0 ? executionsQuery.error.value : null))

/** 展示发起人名称。 */
function actorLabel(actor: ExecutionSummary['actor']): string {
  return actor.name || ACTOR_KIND_LABELS[actor.kind] || actor.kind
}

// 详情保留在审计弹窗的焦点范围内，关闭后回到原记录并保留滚动位置。
const auditList = ref<HTMLElement | null>(null)
const evidenceHost = ref<HTMLElement | null>(null)
watch(evidenceOpen, async visible => {
  await nextTick()
  if (!open.value) return
  const target = visible
    ? evidenceHost.value?.querySelector<HTMLElement>('[data-testid="evidence-drawer-close"]')
    : Array.from(auditList.value?.querySelectorAll<HTMLElement>('[data-execution-row]') ?? [])
        .find(row => row.dataset.executionRow === selectedExecutionId.value)
  target?.focus({ preventScroll: true })
})

function dismissDetail(event: KeyboardEvent) {
  if (!evidenceOpen.value) return
  event.preventDefault()
  evidenceOpen.value = false
}

/** 打开对应执行记录的完整依据抽屉。 */
function openEvidence(executionId: string) {
  selectedExecutionId.value = executionId
  evidenceOpen.value = true
}
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent
      :show-close-button="!evidenceOpen"
      :class="{ 'tao-audit-detail-open': evidenceOpen }"
      @escape-key-down="dismissDetail"
      class="flex flex-col gap-3 p-0 max-sm:top-auto max-sm:bottom-0 max-sm:left-0 max-sm:max-h-[86dvh] max-sm:w-full max-sm:translate-x-0 max-sm:translate-y-0 max-sm:rounded-t-2xl max-sm:rounded-b-none sm:fixed sm:top-0 sm:right-0 sm:left-auto sm:h-dvh sm:max-h-dvh sm:w-[min(94vw,860px)] sm:translate-x-0 sm:translate-y-0 sm:rounded-none sm:rounded-l-2xl"
    >
      <div ref="auditList" :inert="evidenceOpen" data-audit-drawer class="flex min-h-0 flex-1 flex-col gap-3">
        <DialogHeader class="shrink-0 border-b border-border px-5 pt-5 pr-12 pb-3.5">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="min-w-0">
              <DialogTitle class="flex items-center gap-2 text-[16px]">
                <ShieldCheck :size="17" class="shrink-0 text-primary" aria-hidden="true" />
                执行审计
              </DialogTitle>
              <DialogDescription class="mt-0.5 text-[12.5px]">
                <template v-if="boardTitle">{{ boardTitle }} · </template>
                记录每次真实查询与核对过程，点击任意行可查看完整口径与核对依据。
              </DialogDescription>
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              :disabled="executionsQuery.isFetching.value"
              @click="executionsQuery.refetch()"
            >
              <RefreshCw
                :size="13"
                :class="executionsQuery.isFetching.value && 'animate-spin'"
                aria-hidden="true"
              />
              刷新
            </Button>
          </div>
        </DialogHeader>

        <div class="scroll-area flex-1 px-5 pb-5">
          <SkeletonBlock
            v-if="isInitialLoading"
            :lines="6"
            :line-height="36"
            label="正在加载执行审计记录"
          />

          <ErrorState
            v-else-if="initialError"
            :error="initialError"
            :retrying="executionsQuery.isFetching.value"
            @retry="executionsQuery.refetch()"
          />

          <EmptyState
            v-else-if="items.length === 0"
            :icon="FileSearch"
            title="还没有执行记录"
            description="当页面发生真实取数、筛选联动、明细下钻或重新核对后，每次执行的进程与核对结论都会留痕在这里。"
          />

          <div v-else class="flex flex-col gap-3">
            <div class="overflow-x-auto rounded-xl border border-border bg-card">
              <Table>
                <TableHeader>
                  <TableRow class="bg-[var(--as-table-head-bg)]">
                    <TableHead class="whitespace-nowrap">时间</TableHead>
                    <TableHead class="whitespace-nowrap">计划</TableHead>
                    <TableHead class="whitespace-nowrap">用途</TableHead>
                    <TableHead class="whitespace-nowrap">发起人 / 进程</TableHead>
                    <TableHead class="whitespace-nowrap">状态</TableHead>
                    <TableHead class="whitespace-nowrap">核对结论</TableHead>
                    <TableHead class="whitespace-nowrap">轮次</TableHead>
                    <TableHead class="text-right whitespace-nowrap">行数</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  <TableRow
                    v-for="item in items"
                    :key="item.id"
                    :data-execution-row="item.id"
                    tabindex="0"
                    role="button"
                    class="cursor-pointer transition-colors hover:bg-[var(--as-table-hover)] focus-visible:bg-[var(--as-table-hover)]"
                    @click="openEvidence(item.id)"
                    @keydown.enter.prevent="openEvidence(item.id)"
                    @keydown.space.prevent="openEvidence(item.id)"
                  >
                    <TableCell class="text-[12px] whitespace-nowrap text-muted-foreground">
                      {{ formatExecutionTime(item.read_at ?? item.queued_at) }}
                    </TableCell>
                    <TableCell class="min-w-[160px]">
                      <div class="flex flex-col gap-0.5">
                        <span class="font-medium text-foreground">
                          {{ item.plan_title || item.plan_id || '未命名计划' }}
                        </span>
                        <div class="flex flex-wrap items-center gap-1.5 text-[11.5px] text-muted-foreground">
                          <span v-if="item.version_no != null">V{{ item.version_no }}</span>
                          <span>{{ item.source.name }}</span>
                          <span v-if="item.source.file_version_no != null">
                            F{{ item.source.file_version_no }}
                          </span>
                        </div>
                      </div>
                    </TableCell>
                    <TableCell class="text-[12.5px] whitespace-nowrap">
                      {{ PURPOSE_LABELS[item.purpose] ?? item.purpose }}
                    </TableCell>
                    <TableCell class="whitespace-nowrap">
                      <div class="flex items-center gap-1.5">
                        <span class="text-[12.5px]">{{ actorLabel(item.actor) }}</span>
                        <StatusBadge :tone="item.process === 'web' ? 'info' : 'neutral'">
                          {{ item.process }}
                        </StatusBadge>
                      </div>
                    </TableCell>
                    <TableCell class="whitespace-nowrap">
                      <StatusBadge
                        :tone="STATUS_META[item.status].tone"
                        :pulse="STATUS_META[item.status].pulse"
                      >
                        {{ STATUS_META[item.status].label }}
                      </StatusBadge>
                    </TableCell>
                    <TableCell class="whitespace-nowrap">
                      <StatusBadge
                        v-if="item.verification && VERIFICATION_META[item.verification]"
                        :tone="VERIFICATION_META[item.verification]!.tone"
                      >
                        {{ VERIFICATION_META[item.verification]!.label }}
                      </StatusBadge>
                      <span v-else class="text-[12px] text-muted-foreground">-</span>
                    </TableCell>
                    <TableCell class="text-[12.5px] whitespace-nowrap">
                      <span>第 {{ item.round }} 轮</span>
                      <span
                        v-if="item.round >= 2"
                        class="ml-1 text-[11px] text-warn-ink"
                      >
                        复核
                      </span>
                    </TableCell>
                    <TableCell class="text-right text-[12.5px] whitespace-nowrap">
                      {{ item.row_count != null ? `${item.row_count} 行` : '-' }}
                    </TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </div>

            <LoadMore
              :has-more="Boolean(executionsQuery.hasNextPage.value)"
              :loading="executionsQuery.isFetchingNextPage.value"
              :error="loadMoreError"
              end-text="已加载全部执行记录"
              @load="executionsQuery.fetchNextPage()"
            />
          </div>
        </div>
      </div>
      <div v-if="evidenceOpen" ref="evidenceHost" class="contents">
        <EvidenceDrawer v-model:open="evidenceOpen" :execution-id="selectedExecutionId" />
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
/* 审计面板的平移会让内部 fixed 详情改以面板为边界；展开时恢复视口定位。 */
:global(.tao-audit-detail-open) {
  translate: none;
  transform: none;
  animation: none;
  overflow: visible;
}
</style>
