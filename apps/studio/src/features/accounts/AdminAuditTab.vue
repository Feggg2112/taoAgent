<script setup lang="ts">
/**
 * 治理审计只读分页页签（P-25 第二页签）：
 * 通过 `GET /api/v1/admin/audit-logs?cursor=` 按时间倒序展示治理操作审计记录，
 * 仅提供只读查阅，不提供修改或删除入口，也不包含密码、链接、查询结果与消息内容。
 */
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@agent-studio/ui'
import { useInfiniteQuery } from '@tanstack/vue-query'
import { ShieldCheck } from '@lucide/vue'
import { computed } from 'vue'
import { api, call } from '@/api/client'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadMore from '@/components/LoadMore.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { formatDateTime } from '@/features/sources/format'

type Schemas = components['schemas']

/** 游标分页读取治理审计日志。 */
const auditQuery = useInfiniteQuery(
  {
    queryKey: ['admin-audit-logs'],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      call(
        api.GET('/api/v1/admin/audit-logs', {
          params: { query: pageParam ? { cursor: pageParam } : {} },
          signal,
        }),
      ),
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
  },
  queryClient,
)

const logs = computed<Schemas['AuditLogItem'][]>(
  () => auditQuery.data.value?.pages.flatMap((page) => page.items) ?? [],
)

function actorKindLabel(kind: Schemas['AuditActor']['kind']): string {
  switch (kind) {
    case 'user':
      return '账号'
    case 'share':
      return '分享访客'
    case 'system':
      return '系统'
  }
}

function targetKindLabel(kind: string): string {
  switch (kind) {
    case 'user':
      return '账号'
    case 'source':
      return '数据源'
    case 'board':
      return '看板'
    case 'share':
      return '分享链接'
    case 'file':
      return '文件'
    default:
      return kind
  }
}
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col gap-3" data-admin-audit-tab>
    <NoticeBar tone="info" title="只读审计记录">
      治理审计日志按最新操作在前顺序展示，仅支持只读查阅，不可修改或删除；日志中不包含密码、分享链接、查询结果与对话内容。
    </NoticeBar>

    <SkeletonBlock
      v-if="auditQuery.isPending.value"
      :lines="5"
      :line-height="40"
      label="正在加载治理审计日志"
    />

    <ErrorState
      v-else-if="auditQuery.isError.value"
      :error="auditQuery.error.value"
      :retrying="auditQuery.isRefetching.value"
      @retry="auditQuery.refetch()"
    />

    <EmptyState
      v-else-if="!logs.length"
      title="暂无治理审计记录"
      description="账号管理、授权变更、数据源维护与资产交接等关键操作会自动记录于此。"
      :icon="ShieldCheck"
    />

    <section
      v-else
      class="overflow-hidden rounded-2xl border border-border bg-card shadow-[var(--as-shadow-card)]"
    >
      <div class="overflow-x-auto">
        <Table class="min-w-[820px]">
          <TableHeader class="sticky top-0 z-10 bg-[var(--as-table-head-bg)]">
            <TableRow>
              <TableHead>时间</TableHead>
              <TableHead>操作人</TableHead>
              <TableHead>动作</TableHead>
              <TableHead>对象</TableHead>
              <TableHead>结果</TableHead>
              <TableHead>原因 / 说明</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            <TableRow v-for="item in logs" :key="item.id" :data-audit-row="item.id">
              <TableCell class="whitespace-nowrap font-mono text-[12px] text-muted-foreground">
                {{ formatDateTime(item.occurred_at) }}
              </TableCell>
              <TableCell>
                <div class="flex flex-wrap items-center gap-1.5">
                  <span class="font-medium text-foreground">
                    {{ item.actor.name ?? actorKindLabel(item.actor.kind) }}
                  </span>
                  <StatusBadge tone="neutral">{{ actorKindLabel(item.actor.kind) }}</StatusBadge>
                </div>
              </TableCell>
              <TableCell>
                <div class="flex flex-col gap-0.5">
                  <span class="font-semibold text-foreground">{{ item.action_label }}</span>
                  <span class="font-mono text-[11px] text-muted-foreground">{{ item.action }}</span>
                </div>
              </TableCell>
              <TableCell>
                <div class="flex flex-wrap items-center gap-1.5">
                  <span class="text-foreground">
                    {{ item.target.name ?? item.target.id ?? '—' }}
                  </span>
                  <StatusBadge tone="neutral">{{ targetKindLabel(item.target.kind) }}</StatusBadge>
                </div>
              </TableCell>
              <TableCell>
                <StatusBadge :tone="item.result === 'succeeded' ? 'ok' : 'danger'">
                  {{ item.result === 'succeeded' ? '成功' : '失败' }}
                </StatusBadge>
              </TableCell>
              <TableCell class="max-w-[300px] text-[12.5px] text-muted-foreground">
                {{ item.reason ?? '—' }}
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
      </div>

      <LoadMore
        :has-more="Boolean(auditQuery.hasNextPage.value)"
        :loading="auditQuery.isFetchingNextPage.value"
        :error="auditQuery.isFetchNextPageError.value ? auditQuery.error.value : null"
        end-text="已加载全部审计记录"
        @load="auditQuery.fetchNextPage()"
      />
    </section>
  </div>
</template>
