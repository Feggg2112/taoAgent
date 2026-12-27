<script setup lang="ts">
/**
 * 管理员平台数据源管理页（P-21）：
 * 展示全部平台数据源的状态、开放表数、授权人数、并发上限与排队数、待确认关系数、待处理待办数及读取一致性，
 * 支持添加数据源（P-22）、连接测试、启用/结束维护、进入维护（展示影响数）、删除保护与跳转配置台（P-23），
 * 并提供「他人个人文件元数据」隔离视图（不展示内容、结构与 AI 开关）。
 */
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@agent-studio/ui'
import { useInfiniteQuery, useQuery } from '@tanstack/vue-query'
import {
  Database,
  FileSpreadsheet,
  LoaderCircle,
  PauseCircle,
  PlayCircle,
  PlugZap,
  Plus,
  RefreshCw,
  Settings2,
  Trash2,
} from '@lucide/vue'
import { computed, ref } from 'vue'
import { api, call } from '@/api/client'
import { isProblem } from '@/api/problem'
import { queryClient } from '@/api/query-client'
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
import SourceCreateDialog from './SourceCreateDialog.vue'
import {
  connectionCodeLabel,
  consistencyMeta,
  formatBytes,
  isDatabaseKind,
  sourceKindLabel,
  sourceStatusMeta,
} from './format'

type Schemas = components['schemas']

/** 顶部视图切换：平台共享来源 / 他人个人文件元数据。 */
const activeTab = ref<'platform' | 'personal'>('platform')
const createOpen = ref(false)

/** 平台来源列表（游标分页）。 */
const sourcesQuery = useInfiniteQuery(
  {
    queryKey: ['admin-sources'],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      call(
        api.GET('/api/v1/admin/sources', {
          params: { query: pageParam ? { cursor: pageParam } : {} },
          signal,
        }),
      ),
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
  },
  queryClient,
)

const sources = computed<Schemas['AdminSourceItem'][]>(
  () => sourcesQuery.data.value?.pages.flatMap((page) => page.items) ?? [],
)

/** 待处理业务转派待办，用于在顶部提示管理员尽快前往配置台处理。 */
const requestsQuery = useQuery(
  {
    queryKey: ['admin-requests', 'open'],
    queryFn: ({ signal }) =>
      call(api.GET('/api/v1/admin/requests', { params: { query: { status: 'open' } }, signal })),
  },
  queryClient,
)

const openRequests = computed(() => requestsQuery.data.value?.items ?? [])

/** 他人个人文件元数据列表，仅在切到对应页签时按需加载。 */
const personalFilesQuery = useQuery(
  {
    queryKey: ['admin-personal-files'],
    enabled: computed(() => activeTab.value === 'personal'),
    queryFn: ({ signal }) => call(api.GET('/api/v1/admin/personal-files', { signal })),
  },
  queryClient,
)

const personalFiles = computed(() => personalFilesQuery.data.value?.items ?? [])

/** 启用 / 结束维护中的来源编号，防止重复点击。 */
const activatingId = ref<string | null>(null)
const actionError = ref('')

/** 进入维护确认弹窗状态。 */
const maintenanceDialogOpen = ref(false)
const maintenanceTarget = ref<Schemas['AdminSourceItem'] | null>(null)
const maintenanceImpact = ref<Schemas['SourceImpact'] | null>(null)
const maintenanceImpactError = ref('')
const maintenanceLoadingImpact = ref(false)
const maintenanceSubmitting = ref(false)

/** 删除保护确认弹窗状态。 */
const deleteDialogOpen = ref(false)
const deleteTarget = ref<Schemas['AdminSourceItem'] | null>(null)
const deleteImpact = ref<Schemas['SourceImpact'] | null>(null)
const deleteError = ref('')
const deleteLoadingImpact = ref(false)
const deleteSubmitting = ref(false)

/** 快捷连接测试弹窗状态。 */
const testDialogOpen = ref(false)
const testTarget = ref<Schemas['AdminSourceItem'] | null>(null)
const testLoading = ref(false)
const testResult = ref<Schemas['ConnectionTestResult'] | null>(null)
const testError = ref('')

async function refreshAll() {
  actionError.value = ''
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: ['admin-sources'] }),
    queryClient.invalidateQueries({ queryKey: ['admin-requests', 'open'] }),
    activeTab.value === 'personal'
      ? queryClient.invalidateQueries({ queryKey: ['admin-personal-files'] })
      : Promise.resolve(),
  ])
}

async function handleCreated() {
  await queryClient.invalidateQueries({ queryKey: ['admin-sources'] })
}

async function handleActivate(source: Schemas['AdminSourceItem']) {
  if (activatingId.value) return
  activatingId.value = source.id
  actionError.value = ''
  try {
    await call(
      api.POST('/api/v1/admin/sources/{id}/activate', {
        params: { path: { id: source.id } },
      }),
    )
    showToast(source.status === 'maintenance' ? `已结束「${source.name}」的维护` : `已启用「${source.name}」`)
    await queryClient.invalidateQueries({ queryKey: ['admin-sources'] })
  } catch (error) {
    actionError.value = isProblem(error) ? error.detail : '操作未能完成，请稍后重试'
  } finally {
    activatingId.value = null
  }
}

async function openMaintenanceConfirm(source: Schemas['AdminSourceItem']) {
  maintenanceTarget.value = source
  maintenanceImpact.value = null
  maintenanceImpactError.value = ''
  maintenanceLoadingImpact.value = true
  maintenanceDialogOpen.value = true
  try {
    maintenanceImpact.value = await call(
      api.GET('/api/v1/admin/sources/{id}/impact', {
        params: { path: { id: source.id } },
      }),
    )
  } catch (error) {
    maintenanceImpactError.value = isProblem(error)
      ? error.detail
      : '未能读取受影响范围，仍可谨慎确认'
  } finally {
    maintenanceLoadingImpact.value = false
  }
}

const maintenanceImpacts = computed<string[]>(() => {
  if (!maintenanceImpact.value) return []
  return [
    `${maintenanceImpact.value.boards} 个看板将暂停取数与对话（页面定义仍可查看）`,
    `${maintenanceImpact.value.versions} 个已保存版本将暂停实时查询`,
    `${maintenanceImpact.value.shares} 条只读分享将进入维护暂停页，维护结束后自动恢复`,
  ]
})

async function confirmMaintenance() {
  if (!maintenanceTarget.value || maintenanceSubmitting.value) return
  maintenanceSubmitting.value = true
  maintenanceImpactError.value = ''
  try {
    await call(
      api.POST('/api/v1/admin/sources/{id}/maintenance', {
        params: { path: { id: maintenanceTarget.value.id } },
      }),
    )
    showToast(`「${maintenanceTarget.value.name}」已进入维护模式`)
    maintenanceDialogOpen.value = false
    await queryClient.invalidateQueries({ queryKey: ['admin-sources'] })
  } catch (error) {
    maintenanceImpactError.value = isProblem(error) ? error.detail : '进入维护失败，请稍后重试'
  } finally {
    maintenanceSubmitting.value = false
  }
}

async function openDeleteConfirm(source: Schemas['AdminSourceItem']) {
  deleteTarget.value = source
  deleteImpact.value = null
  deleteError.value = ''
  deleteLoadingImpact.value = true
  deleteDialogOpen.value = true
  try {
    deleteImpact.value = await call(
      api.GET('/api/v1/admin/sources/{id}/impact', {
        params: { path: { id: source.id } },
      }),
    )
  } catch {
    // 即使影响数查询失败，真正删除保护仍由服务端 DELETE 接口强校验
    deleteImpact.value = null
  } finally {
    deleteLoadingImpact.value = false
  }
}

const deleteImpacts = computed<string[]>(() => {
  if (!deleteImpact.value) return []
  const list: string[] = []
  if (deleteImpact.value.boards > 0) {
    list.push(`仍有 ${deleteImpact.value.boards} 个看板引用该数据源（含已归档看板）`)
  }
  if (deleteImpact.value.versions > 0) {
    list.push(`仍有 ${deleteImpact.value.versions} 个历史版本关联该数据源`)
  }
  if (deleteImpact.value.shares > 0) {
    list.push(`仍有 ${deleteImpact.value.shares} 条分享依赖该数据源`)
  }
  if (!list.length) {
    list.push('当前未检测到看板引用，确认后将永久删除该来源及其目录配置')
  }
  return list
})

async function confirmDelete() {
  if (!deleteTarget.value || deleteSubmitting.value) return
  deleteSubmitting.value = true
  deleteError.value = ''
  try {
    await call(
      api.DELETE('/api/v1/admin/sources/{id}', {
        params: { path: { id: deleteTarget.value.id } },
      }),
    )
    showToast(`已删除数据源「${deleteTarget.value.name}」`)
    deleteDialogOpen.value = false
    await queryClient.invalidateQueries({ queryKey: ['admin-sources'] })
  } catch (error) {
    deleteError.value = isProblem(error) ? error.detail : '删除数据源失败，请稍后重试'
  } finally {
    deleteSubmitting.value = false
  }
}

async function openQuickTest(source: Schemas['AdminSourceItem']) {
  testTarget.value = source
  testResult.value = null
  testError.value = ''
  testLoading.value = true
  testDialogOpen.value = true
  try {
    testResult.value = await call(
      api.POST('/api/v1/admin/sources/{id}/connection-tests', {
        params: { path: { id: source.id } },
      }),
    )
    await queryClient.invalidateQueries({ queryKey: ['admin-sources'] })
  } catch (error) {
    testError.value = isProblem(error) ? error.detail : '连接测试失败，请稍后重试'
  } finally {
    testLoading.value = false
  }
}
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col overflow-hidden px-5 pt-4 pb-5 max-[760px]:px-3">
    <PageHeader
      title="数据源管理"
      description="统一接入只读数据库与平台共享文件，治理开放范围、并发上限与临时维护。"
    >
      <template #aside>
        <div
          role="tablist"
          aria-label="数据源管理视图"
          class="inline-flex rounded-xl border border-border bg-secondary p-0.5"
        >
          <button
            type="button"
            role="tab"
            data-sources-tab="platform"
            :aria-selected="activeTab === 'platform'"
            class="rounded-lg px-3 py-1 text-[12.5px] font-semibold transition-colors"
            :class="
              activeTab === 'platform'
                ? 'bg-card text-primary shadow-xs'
                : 'text-muted-foreground hover:text-foreground'
            "
            @click="activeTab = 'platform'"
          >
            平台共享来源
          </button>
          <button
            type="button"
            role="tab"
            data-sources-tab="personal"
            :aria-selected="activeTab === 'personal'"
            class="rounded-lg px-3 py-1 text-[12.5px] font-semibold transition-colors"
            :class="
              activeTab === 'personal'
                ? 'bg-card text-primary shadow-xs'
                : 'text-muted-foreground hover:text-foreground'
            "
            @click="activeTab = 'personal'"
          >
            他人个人文件元数据
          </button>
        </div>
      </template>

      <template #actions>
        <Button type="button" variant="outline" size="sm" @click="refreshAll">
          <RefreshCw :size="14" aria-hidden="true" />
          刷新
        </Button>
        <Button
          v-if="activeTab === 'platform'"
          type="button"
          size="sm"
          data-open-create-source
          @click="createOpen = true"
        >
          <Plus :size="14" aria-hidden="true" />
          添加数据源
        </Button>
      </template>
    </PageHeader>

    <div class="scroll-area flex min-h-0 flex-1 flex-col gap-3">
      <!-- 平台来源页签 -->
      <template v-if="activeTab === 'platform'">
        <NoticeBar
          v-if="openRequests.length"
          tone="warn"
          :title="`有 ${openRequests.length} 条业务待办待处理`"
          data-open-requests-banner
        >
          <div class="mt-1 flex flex-col gap-1">
            <div
              v-for="req in openRequests.slice(0, 3)"
              :key="req.id"
              class="flex flex-wrap items-center justify-between gap-2 text-[12px]"
            >
              <span>
                #{{ req.ticket_no }} · <strong>{{ req.source.name }}</strong>：{{ req.reason }}
              </span>
              <RouterLink
                :to="{ name: 'admin-source-config', params: { sourceId: req.source.id } }"
                class="font-semibold text-primary underline-offset-2 hover:underline"
              >
                前往配置台处理
              </RouterLink>
            </div>
          </div>
        </NoticeBar>

        <NoticeBar v-if="actionError" tone="danger" title="操作未能完成" data-source-action-error>
          <p class="m-0">{{ actionError }}</p>
        </NoticeBar>

        <SkeletonBlock
          v-if="sourcesQuery.isPending.value"
          :lines="5"
          :line-height="44"
          label="正在加载平台数据源列表"
        />

        <ErrorState
          v-else-if="sourcesQuery.isError.value"
          :error="sourcesQuery.error.value"
          :retrying="sourcesQuery.isRefetching.value"
          @retry="sourcesQuery.refetch()"
        />

        <EmptyState
          v-else-if="!sources.length"
          title="还没有平台数据源"
          description="添加只读数据库（MySQL、PostgreSQL、SQL Server、Doris）或平台文件来源后，再前往配置台开放表与字段。"
          :icon="Database"
        >
          <Button type="button" size="sm" @click="createOpen = true">
            <Plus :size="14" aria-hidden="true" />
            添加数据源
          </Button>
        </EmptyState>

        <section
          v-else
          class="overflow-hidden rounded-2xl border border-border bg-card shadow-[var(--as-shadow-card)]"
        >
          <div class="overflow-x-auto">
            <Table class="min-w-[960px]">
              <TableHeader class="sticky top-0 z-10 bg-[var(--as-table-head-bg)]">
                <TableRow>
                  <TableHead>名称与类型</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead class="text-right">开放表</TableHead>
                  <TableHead class="text-right">授权人</TableHead>
                  <TableHead class="text-right">排队 / 并发上限</TableHead>
                  <TableHead class="text-right">待确认关系</TableHead>
                  <TableHead class="text-right">待处理待办</TableHead>
                  <TableHead>读取一致性</TableHead>
                  <TableHead class="text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                <TableRow
                  v-for="source in sources"
                  :key="source.id"
                  :data-source-row="source.id"
                  class="hover:bg-[var(--as-table-hover)]"
                >
                  <TableCell>
                    <div class="flex flex-col gap-0.5">
                      <div class="flex flex-wrap items-center gap-1.5">
                        <span class="font-semibold text-foreground">{{ source.name }}</span>
                        <StatusBadge v-if="source.ai_enabled" tone="primary">AI 已授权</StatusBadge>
                      </div>
                      <span class="text-[12px] text-muted-foreground">
                        {{ sourceKindLabel(source.kind) }}
                      </span>
                    </div>
                  </TableCell>

                  <TableCell>
                    <StatusBadge :tone="sourceStatusMeta(source.status).tone">
                      {{ sourceStatusMeta(source.status).label }}
                    </StatusBadge>
                  </TableCell>

                  <TableCell class="text-right font-mono text-[13px]">
                    {{ source.open_tables }}
                  </TableCell>

                  <TableCell class="text-right font-mono text-[13px]">
                    {{ source.granted_users }}
                  </TableCell>

                  <TableCell class="text-right font-mono text-[13px]">
                    {{ source.queued }} / {{ source.max_concurrency }}
                  </TableCell>

                  <TableCell class="text-right">
                    <StatusBadge :tone="source.pending_relations > 0 ? 'warn' : 'neutral'">
                      {{ source.pending_relations }}
                    </StatusBadge>
                  </TableCell>

                  <TableCell class="text-right">
                    <StatusBadge :tone="source.open_requests > 0 ? 'warn' : 'neutral'">
                      {{ source.open_requests }}
                    </StatusBadge>
                  </TableCell>

                  <TableCell>
                    <StatusBadge :tone="consistencyMeta(source.read_consistency).tone">
                      {{ consistencyMeta(source.read_consistency).label }}
                    </StatusBadge>
                  </TableCell>

                  <TableCell class="text-right">
                    <div class="flex flex-wrap justify-end gap-1.5">
                      <Button
                        as-child
                        variant="outline"
                        size="sm"
                        :data-config-source="source.id"
                      >
                        <RouterLink
                          :to="{ name: 'admin-source-config', params: { sourceId: source.id } }"
                        >
                          <Settings2 :size="13" aria-hidden="true" />
                          配置台
                        </RouterLink>
                      </Button>

                      <Button
                        v-if="isDatabaseKind(source.kind)"
                        type="button"
                        variant="ghost"
                        size="sm"
                        :data-test-source="source.id"
                        @click="openQuickTest(source)"
                      >
                        <PlugZap :size="13" aria-hidden="true" />
                        测连接
                      </Button>

                      <Button
                        v-if="source.status === 'active'"
                        type="button"
                        variant="ghost"
                        size="sm"
                        :data-maintain-source="source.id"
                        @click="openMaintenanceConfirm(source)"
                      >
                        <PauseCircle :size="13" aria-hidden="true" />
                        进入维护
                      </Button>

                      <Button
                        v-else
                        type="button"
                        variant="ghost"
                        size="sm"
                        :disabled="activatingId === source.id"
                        :data-activate-source="source.id"
                        @click="handleActivate(source)"
                      >
                        <LoaderCircle
                          v-if="activatingId === source.id"
                          :size="13"
                          class="animate-spin"
                          aria-hidden="true"
                        />
                        <PlayCircle v-else :size="13" aria-hidden="true" />
                        {{ source.status === 'maintenance' ? '结束维护' : '启用' }}
                      </Button>

                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        class="text-destructive hover:text-destructive"
                        :data-delete-source="source.id"
                        @click="openDeleteConfirm(source)"
                      >
                        <Trash2 :size="13" aria-hidden="true" />
                        删除
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              </TableBody>
            </Table>
          </div>
          <LoadMore
            :has-more="Boolean(sourcesQuery.hasNextPage.value)"
            :loading="sourcesQuery.isFetchingNextPage.value"
            :error="sourcesQuery.isFetchNextPageError.value ? sourcesQuery.error.value : null"
            @load="sourcesQuery.fetchNextPage()"
          />
        </section>
      </template>

      <!-- 他人个人文件元数据页签 -->
      <template v-else>
        <NoticeBar tone="info" title="隐私隔离说明">
          仅展示平台内个人文件的名称、所有者、大小与引用数，用于安全治理与引用排查；严禁查看任何文件内容、表结构及 AI 开关状态。
        </NoticeBar>

        <SkeletonBlock
          v-if="personalFilesQuery.isPending.value"
          :lines="4"
          :line-height="42"
          label="正在加载个人文件元数据"
        />

        <ErrorState
          v-else-if="personalFilesQuery.isError.value"
          :error="personalFilesQuery.error.value"
          :retrying="personalFilesQuery.isRefetching.value"
          @retry="personalFilesQuery.refetch()"
        />

        <EmptyState
          v-else-if="!personalFiles.length"
          title="暂无个人文件记录"
          description="业务人员或管理员上传的私有文件元数据会在此列出。"
          :icon="FileSpreadsheet"
        />

        <section
          v-else
          class="overflow-hidden rounded-2xl border border-border bg-card shadow-[var(--as-shadow-card)]"
        >
          <div class="overflow-x-auto">
            <Table class="min-w-[680px]">
              <TableHeader class="sticky top-0 z-10 bg-[var(--as-table-head-bg)]">
                <TableRow>
                  <TableHead>文件来源名称</TableHead>
                  <TableHead>所有者</TableHead>
                  <TableHead class="text-right">占用大小</TableHead>
                  <TableHead class="text-right">文件版本数</TableHead>
                  <TableHead class="text-right">当前引用数</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                <TableRow v-for="file in personalFiles" :key="file.source_id">
                  <TableCell class="font-semibold">{{ file.name }}</TableCell>
                  <TableCell>
                    <div class="flex flex-wrap items-center gap-1.5">
                      <span>{{ file.owner.display_name }}</span>
                      <span class="font-mono text-[12px] text-muted-foreground">
                        @{{ file.owner.login_name }}
                      </span>
                      <StatusBadge v-if="!file.owner.is_active" tone="danger">已停用</StatusBadge>
                    </div>
                  </TableCell>
                  <TableCell class="text-right font-mono text-[12.5px]">
                    {{ formatBytes(file.size_bytes) }}
                  </TableCell>
                  <TableCell class="text-right font-mono text-[12.5px]">
                    {{ file.files.length }}
                  </TableCell>
                  <TableCell class="text-right">
                    <StatusBadge :tone="file.reference_count > 0 ? 'warn' : 'neutral'">
                      {{ file.reference_count }}
                    </StatusBadge>
                  </TableCell>
                </TableRow>
              </TableBody>
            </Table>
          </div>
        </section>
      </template>
    </div>

    <!-- 新建数据源弹窗（P-22） -->
    <SourceCreateDialog v-model:open="createOpen" @created="handleCreated" />

    <!-- 进入维护确认弹窗 -->
    <ConfirmDialog
      v-model:open="maintenanceDialogOpen"
      :title="`将「${maintenanceTarget?.name ?? ''}」切入维护模式？`"
      description="进入维护后不会修改授权与分享链接，结束维护后自动恢复可用。"
      :impacts="maintenanceImpacts"
      confirm-text="确认进入维护"
      :pending="maintenanceSubmitting"
      :disabled="maintenanceLoadingImpact"
      @confirm="confirmMaintenance"
    >
      <p v-if="maintenanceLoadingImpact" class="m-0 text-[12.5px] text-muted-foreground">
        正在统计受影响的看板、版本与分享数量…
      </p>
      <NoticeBar v-if="maintenanceImpactError" tone="danger">
        <p class="m-0">{{ maintenanceImpactError }}</p>
      </NoticeBar>
    </ConfirmDialog>

    <!-- 删除保护确认弹窗 -->
    <ConfirmDialog
      v-model:open="deleteDialogOpen"
      tone="danger"
      :title="`删除数据源「${deleteTarget?.name ?? ''}」？`"
      description="仅允许删除没有任何看板（含已归档看板）引用的平台数据源。"
      :impacts="deleteImpacts"
      confirm-text="确认删除"
      :pending="deleteSubmitting"
      :disabled="deleteLoadingImpact"
      @confirm="confirmDelete"
    >
      <p v-if="deleteLoadingImpact" class="m-0 text-[12.5px] text-muted-foreground">
        正在检查该数据源的引用情况…
      </p>
      <NoticeBar v-if="deleteError" tone="danger" title="无法删除该数据源" data-delete-error>
        <p class="m-0">{{ deleteError }}</p>
      </NoticeBar>
    </ConfirmDialog>

    <!-- 快捷连接测试弹窗 -->
    <Dialog v-model:open="testDialogOpen">
      <DialogContent class="w-[min(94vw,520px)]">
        <div class="flex flex-col gap-3" data-quick-test-dialog>
          <DialogHeader>
            <DialogTitle>连接测试 · {{ testTarget?.name ?? '' }}</DialogTitle>
            <DialogDescription>
              使用已保存的连接参数测试只读权限与一致读取能力，上限 10 秒。
            </DialogDescription>
          </DialogHeader>

          <div
            v-if="testLoading"
            class="flex items-center gap-2 py-6 text-[13px] text-muted-foreground"
          >
            <LoaderCircle :size="16" class="animate-spin" aria-hidden="true" />
            正在测试数据库连接并检查只读权限…
          </div>

          <NoticeBar v-else-if="testError" tone="danger" title="测试失败">
            <p class="m-0">{{ testError }}</p>
          </NoticeBar>

          <div v-else-if="testResult" class="flex flex-col gap-3 text-[13px]" data-quick-test-result>
            <div class="flex items-center justify-between">
              <span class="font-semibold">测试结论</span>
              <StatusBadge :tone="testResult.ok ? 'ok' : 'danger'">
                {{ testResult.ok ? '测试通过' : '测试未通过' }}
              </StatusBadge>
            </div>
            <div
              class="grid grid-cols-1 gap-1.5 rounded-xl border border-border bg-secondary p-3 text-[12.5px]"
            >
              <div>数据库版本：<span class="font-mono">{{ testResult.server_version ?? '—' }}</span></div>
              <div>
                账号权限：
                <strong>
                  {{
                    testResult.read_only === true
                      ? '只读账号'
                      : testResult.read_only === false
                        ? '可写账号（阻止启用）'
                        : '未能确认'
                  }}
                </strong>
              </div>
              <div>
                读取一致性：{{ consistencyMeta(testResult.consistency).label }} —
                {{ consistencyMeta(testResult.consistency).detail }}
              </div>
            </div>

            <NoticeBar
              v-if="testResult.read_only === false || testResult.code === 'NOT_READ_ONLY'"
              tone="danger"
              title="可写账号禁止启用"
            >
              <p class="m-0">
                检测到该账号具有写入权限，请在配置台「连接与设置」更换只读账号。
              </p>
            </NoticeBar>

            <NoticeBar
              v-else-if="!testResult.ok && testResult.code"
              tone="danger"
              :title="connectionCodeLabel(testResult.code)"
            >
              <p class="m-0">{{ testResult.detail ?? '连接未通过，请核对参数' }}</p>
            </NoticeBar>

            <ul
              v-if="testResult.warnings.length"
              class="m-0 list-disc rounded-lg border border-warn-line bg-warn py-2 pr-3 pl-6 text-[12.5px] text-warn-ink"
            >
              <li v-for="warning in testResult.warnings" :key="warning">{{ warning }}</li>
            </ul>
          </div>

          <DialogFooter>
            <Button type="button" variant="outline" @click="testDialogOpen = false">关闭</Button>
            <Button
              v-if="testTarget"
              type="button"
              :disabled="testLoading"
              @click="openQuickTest(testTarget)"
            >
              重新测试
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>
  </div>
</template>
