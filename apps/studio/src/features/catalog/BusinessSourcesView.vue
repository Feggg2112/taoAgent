<script setup lang="ts">
/**
 * 业务端数据源只读目录与全局关系图页（P-18 / T-26）：
 * - 左侧（窄屏顶部）展示当前用户可用的平台授权来源与本人个人文件；
 * - 表结构视图以真实物理名为主、中文释义为辅，点击表名原位展开/收起字段，零卡片与零实际数据预览；
 * - 只读全局关系图不先选表直接展示权限内全部表（含孤立表）与已确认且键列全开放的关系。
 */
import {
  Button,
  Input,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@agent-studio/ui'
import { useQuery } from '@tanstack/vue-query'
import {
  ChevronDown,
  ChevronRight,
  Database,
  FileSpreadsheet,
  FolderUp,
  GitBranch,
  Plus,
  Search,
  Table2,
} from '@lucide/vue'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, call } from '@/api/client'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import PageHeader from '@/components/PageHeader.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { sourceKindLabel } from '@/features/sources/format'
import RelationGraph from './RelationGraph.vue'
import {
  cardinalityLabel,
  fieldTypeLabel,
  hasDistinctChineseName,
  originLabel,
  tablePhysicalLabel,
} from './format'

type Schemas = components['schemas']

const route = useRoute()
const router = useRouter()

/** 当前展示视图：表结构列表 或 只读全局关系图。 */
const activeView = ref<'tables' | 'graph'>('tables')
const searchInput = ref('')
const appliedSearch = ref('')
const expandedTableIds = ref<Set<string>>(new Set())
const selectedRelationId = ref<string | null>(null)

let searchTimer: ReturnType<typeof setTimeout> | undefined
watch(searchInput, (value) => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    appliedSearch.value = value.trim()
  }, 160)
})

/** 获取当前登录用户可用的全部来源（平台授权 + 个人文件）。 */
const sourcesQuery = useQuery(
  {
    queryKey: ['business-sources'],
    queryFn: ({ signal }) => call(api.GET('/api/v1/sources', { signal })),
  },
  queryClient,
)

const sources = computed<Schemas['CatalogSourceItem'][]>(() => sourcesQuery.data.value?.items ?? [])
const platformSources = computed(() => sources.value.filter((item) => item.scope === 'platform'))
const personalSources = computed(() => sources.value.filter((item) => item.scope === 'personal'))

/** 当前选中的来源编号：优先匹配地址栏参数，否则默认选第一个可用来源。 */
const activeSourceId = computed<string | null>(() => {
  const fromRoute = typeof route.params.sourceId === 'string' ? route.params.sourceId : ''
  if (fromRoute && sources.value.some((item) => item.id === fromRoute)) return fromRoute
  return sources.value[0]?.id ?? null
})

const activeSource = computed(
  () => sources.value.find((item) => item.id === activeSourceId.value) ?? null,
)

/** 切换来源时清空展开状态与选中关系。 */
watch(activeSourceId, () => {
  expandedTableIds.value = new Set()
  selectedRelationId.value = null
})

/** 读取选中来源的权限内目录（表、字段与已确认关系，不含任何实际数据）。 */
const catalogQuery = useQuery(
  {
    queryKey: computed(() => ['source-catalog', activeSourceId.value, appliedSearch.value]),
    enabled: computed(() => activeSourceId.value !== null),
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/sources/{source_id}/catalog', {
          params: {
            path: { source_id: activeSourceId.value! },
            query: appliedSearch.value ? { q: appliedSearch.value } : {},
          },
          signal,
        }),
      ),
  },
  queryClient,
)

const catalog = computed(() => catalogQuery.data.value ?? null)
const tables = computed<Schemas['CatalogTableView'][]>(() => catalog.value?.tables ?? [])
const relations = computed<Schemas['CatalogRelationView'][]>(() => catalog.value?.relations ?? [])

const selectedRelation = computed(
  () => relations.value.find((rel) => rel.id === selectedRelationId.value) ?? null,
)

function selectSource(sourceId: string) {
  if (sourceId === activeSourceId.value) return
  void router.replace({ name: 'sources', params: { sourceId } })
}

function toggleTable(tableId: string) {
  const next = new Set(expandedTableIds.value)
  if (next.has(tableId)) next.delete(tableId)
  else next.add(tableId)
  expandedTableIds.value = next
}

function expandAll() {
  expandedTableIds.value = new Set(tables.value.map((t) => t.id))
}

function collapseAll() {
  expandedTableIds.value = new Set()
}

function tableNameById(tableId: string): string {
  const found = tables.value.find((t) => t.id === tableId)
  return found ? tablePhysicalLabel(found) : tableId
}

function fieldNameById(tableId: string, fieldId: string): string {
  const table = tables.value.find((t) => t.id === tableId)
  const field = table?.fields.find((f) => f.id === fieldId)
  return field ? field.physical_name : fieldId
}
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col overflow-hidden px-5 pt-4 pb-5 max-[760px]:px-3">
    <PageHeader
      title="数据源"
      description="查阅已授权的表结构与已确认的全局表间关系（仅展示结构元数据，不预览实际业务数据）。"
    />

    <SkeletonBlock
      v-if="sourcesQuery.isPending.value"
      :lines="5"
      :line-height="42"
      label="正在加载可用数据源"
    />

    <ErrorState
      v-else-if="sourcesQuery.isError.value"
      :error="sourcesQuery.error.value"
      :retrying="sourcesQuery.isRefetching.value"
      @retry="sourcesQuery.refetch()"
    />

    <EmptyState
      v-else-if="!sources.length"
      title="当前还没有可用的数据源"
      description="新注册账号默认没有平台数据源权限。你可以联系平台管理员为你授权，或直接上传自己的 Excel / CSV 个人文件开始分析。"
      :icon="Database"
      data-no-sources-empty
    >
      <Button as-child size="sm">
        <RouterLink :to="{ name: 'files' }">
          <FolderUp :size="14" aria-hidden="true" />
          上传个人文件
        </RouterLink>
      </Button>
    </EmptyState>

    <!-- 左右分栏（窄屏上下堆叠） -->
    <div
      v-else
      class="grid min-h-0 flex-1 grid-cols-[276px_minmax(0,1fr)] gap-4 max-[900px]:grid-cols-1"
    >
      <!-- 左侧：可用数据源列表 -->
      <aside
        aria-label="可用数据源列表"
        class="scroll-area flex flex-col gap-3 rounded-2xl border border-border bg-card p-3 shadow-[var(--as-shadow-card)] max-[900px]:max-h-[210px]"
      >
        <div v-if="platformSources.length" class="flex flex-col gap-1.5">
          <p class="m-0 px-1.5 text-[11.5px] font-semibold tracking-wide text-muted-foreground">
            平台授权来源（{{ platformSources.length }}）
          </p>
          <button
            v-for="item in platformSources"
            :key="item.id"
            type="button"
            :data-source-item="item.id"
            :aria-current="item.id === activeSourceId ? 'true' : undefined"
            class="flex flex-col gap-1 rounded-xl border px-3 py-2 text-left transition-colors"
            :class="
              item.id === activeSourceId
                ? 'border-primary/45 bg-accent text-foreground'
                : 'border-transparent bg-secondary/50 text-foreground hover:border-border hover:bg-secondary'
            "
            @click="selectSource(item.id)"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="truncate text-[13px] font-semibold">{{ item.name }}</span>
              <span class="shrink-0 text-[11px] text-muted-foreground">
                {{ sourceKindLabel(item.kind) }}
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              <StatusBadge v-if="item.status === 'maintenance'" tone="warn">维护中</StatusBadge>
              <StatusBadge :tone="item.ai_enabled ? 'primary' : 'neutral'">
                {{ item.ai_enabled ? 'AI 可用' : 'AI 未开启' }}
              </StatusBadge>
            </div>
          </button>
        </div>

        <div v-if="personalSources.length" class="flex flex-col gap-1.5">
          <p class="m-0 px-1.5 text-[11.5px] font-semibold tracking-wide text-muted-foreground">
            我的个人文件（{{ personalSources.length }}）
          </p>
          <button
            v-for="item in personalSources"
            :key="item.id"
            type="button"
            :data-source-item="item.id"
            :aria-current="item.id === activeSourceId ? 'true' : undefined"
            class="flex flex-col gap-1 rounded-xl border px-3 py-2 text-left transition-colors"
            :class="
              item.id === activeSourceId
                ? 'border-primary/45 bg-accent text-foreground'
                : 'border-transparent bg-secondary/50 text-foreground hover:border-border hover:bg-secondary'
            "
            @click="selectSource(item.id)"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="inline-flex min-w-0 items-center gap-1.5 truncate text-[13px] font-semibold">
                <FileSpreadsheet :size="13" class="shrink-0 text-primary" aria-hidden="true" />
                <span class="truncate">{{ item.name }}</span>
              </span>
              <span class="shrink-0 text-[11px] text-muted-foreground">
                {{ sourceKindLabel(item.kind) }}
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              <StatusBadge :tone="item.ai_enabled ? 'primary' : 'neutral'">
                {{ item.ai_enabled ? 'AI 可用' : 'AI 未开启' }}
              </StatusBadge>
            </div>
          </button>
        </div>
      </aside>

      <!-- 右侧：目录结构与只读全局关系图 -->
      <section class="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden">
        <div
          v-if="activeSource"
          class="flex flex-wrap items-center justify-between gap-2.5 rounded-2xl border border-border bg-card px-4 py-3 shadow-[var(--as-shadow-card)]"
        >
          <div class="flex flex-wrap items-center gap-2">
            <h2 class="m-0 text-[16px] font-[700] text-foreground">{{ activeSource.name }}</h2>
            <StatusBadge tone="neutral">{{ sourceKindLabel(activeSource.kind) }}</StatusBadge>
            <StatusBadge v-if="catalog?.source.file_version_no" tone="info">
              文件 F{{ catalog.source.file_version_no }}
            </StatusBadge>
            <StatusBadge v-else-if="catalog" tone="neutral">
              结构 V{{ catalog.source.structure_no }}
            </StatusBadge>
          </div>

          <div class="flex flex-wrap items-center gap-2">
            <div class="relative w-[200px] max-[640px]:w-full">
              <Search
                :size="14"
                aria-hidden="true"
                class="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted-foreground"
              />
              <Input
                v-model="searchInput"
                aria-label="搜索表名或字段名"
                placeholder="搜索表名或字段名…"
                class="h-8 pl-8 text-[12.5px]"
                data-catalog-search
              />
            </div>

            <div
              role="tablist"
              aria-label="目录展示视图"
              class="inline-flex rounded-xl border border-border bg-secondary p-0.5"
            >
              <button
                type="button"
                role="tab"
                data-catalog-view="tables"
                :aria-selected="activeView === 'tables'"
                class="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-[12.5px] font-semibold transition-colors"
                :class="
                  activeView === 'tables'
                    ? 'bg-card text-primary shadow-xs'
                    : 'text-muted-foreground hover:text-foreground'
                "
                @click="activeView = 'tables'"
              >
                <Table2 :size="13" aria-hidden="true" />
                表结构
              </button>
              <button
                type="button"
                role="tab"
                data-catalog-view="graph"
                :aria-selected="activeView === 'graph'"
                class="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-[12.5px] font-semibold transition-colors"
                :class="
                  activeView === 'graph'
                    ? 'bg-card text-primary shadow-xs'
                    : 'text-muted-foreground hover:text-foreground'
                "
                @click="activeView = 'graph'"
              >
                <GitBranch :size="13" aria-hidden="true" />
                全局关系图
              </button>
            </div>

            <Button as-child size="sm" variant="outline">
              <RouterLink :to="{ name: 'home', query: { source: activeSource.id } }">
                <Plus :size="13" aria-hidden="true" />
                以此源新建看板
              </RouterLink>
            </Button>
          </div>
        </div>

        <NoticeBar
          v-if="activeSource?.status === 'maintenance'"
          tone="warn"
          title="数据源维护中"
        >
          该数据源当前处于维护状态，暂不可取数或发起分析；你仍可查阅已授权的表结构与关系图。
        </NoticeBar>

        <SkeletonBlock
          v-if="catalogQuery.isPending.value"
          :lines="6"
          :line-height="38"
          label="正在加载数据目录"
        />

        <ErrorState
          v-else-if="catalogQuery.isError.value"
          :error="catalogQuery.error.value"
          :retrying="catalogQuery.isRefetching.value"
          @retry="catalogQuery.refetch()"
        />

        <EmptyState
          v-else-if="!tables.length"
          :title="appliedSearch ? '没有匹配的表或字段' : '该数据源暂无已开放的表'"
          :description="
            appliedSearch
              ? '请换个关键词，或清空搜索查看全部已开放表结构。'
              : '管理员尚未开放此数据源的表结构。'
          "
          :icon="Table2"
        >
          <Button v-if="appliedSearch" type="button" size="sm" variant="outline" @click="searchInput = ''">
            清空搜索
          </Button>
        </EmptyState>

        <!-- 视图一：平铺可展开表结构（零卡片、零实际数据预览） -->
        <div
          v-else-if="activeView === 'tables'"
          class="scroll-area flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-border bg-card shadow-[var(--as-shadow-card)]"
        >
          <div
            class="flex shrink-0 items-center justify-between border-b border-border bg-secondary/50 px-4 py-2 text-[12px] text-muted-foreground"
          >
            <span>共 {{ tables.length }} 张已开放表，点击表名原位展开字段结构</span>
            <div class="flex items-center gap-2">
              <button
                type="button"
                class="font-medium text-primary hover:underline"
                @click="expandAll"
              >
                全部展开
              </button>
              <span aria-hidden="true">·</span>
              <button
                type="button"
                class="font-medium text-muted-foreground hover:text-foreground hover:underline"
                @click="collapseAll"
              >
                全部收起
              </button>
            </div>
          </div>

          <div class="scroll-area divide-y divide-border">
            <div
              v-for="table in tables"
              :key="table.id"
              :data-catalog-table="table.id"
              class="flex flex-col"
            >
              <button
                type="button"
                :data-toggle-table="table.id"
                :aria-expanded="expandedTableIds.has(table.id)"
                class="flex w-full flex-wrap items-center justify-between gap-2 px-4 py-3 text-left transition-colors hover:bg-[var(--as-table-hover)]"
                @click="toggleTable(table.id)"
              >
                <div class="flex min-w-0 items-center gap-2.5">
                  <ChevronDown
                    v-if="expandedTableIds.has(table.id)"
                    :size="15"
                    class="shrink-0 text-primary"
                    aria-hidden="true"
                  />
                  <ChevronRight
                    v-else
                    :size="15"
                    class="shrink-0 text-muted-foreground"
                    aria-hidden="true"
                  />
                  <span class="font-mono text-[13.5px] font-bold text-foreground">
                    {{ tablePhysicalLabel(table) }}
                  </span>
                  <span
                    v-if="hasDistinctChineseName(table)"
                    class="text-[13px] text-muted-foreground"
                  >
                    {{ table.name }}
                  </span>
                  <span
                    v-if="table.row_meaning"
                    class="hidden text-[12px] text-muted-foreground md:inline"
                  >
                    · {{ table.row_meaning }}
                  </span>
                </div>

                <div class="flex flex-wrap items-center gap-1.5">
                  <StatusBadge v-if="!table.ready" tone="warn" data-table-unready>
                    业务标识未就绪
                  </StatusBadge>
                  <StatusBadge v-if="!table.ai_visible" tone="neutral" data-table-ai-hidden>
                    AI 不可用
                  </StatusBadge>
                  <span class="text-[12px] text-muted-foreground">
                    {{ table.fields.length }} 个字段
                  </span>
                </div>
              </button>

              <!-- 原位展开字段列表（严格只展示结构，无任何实际数据预览） -->
              <div
                v-if="expandedTableIds.has(table.id)"
                :data-table-fields="table.id"
                class="border-t border-border bg-secondary/30 px-4 py-2.5"
              >
                <div class="overflow-x-auto">
                  <Table class="min-w-[580px]">
                    <TableHeader>
                      <TableRow>
                        <TableHead>真实字段名</TableHead>
                        <TableHead>中文释义</TableHead>
                        <TableHead>类型</TableHead>
                        <TableHead>标识与权限</TableHead>
                        <TableHead>说明</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      <TableRow v-for="field in table.fields" :key="field.id">
                        <TableCell class="font-mono text-[12.5px] font-semibold">
                          {{ field.physical_name }}
                        </TableCell>
                        <TableCell class="text-[13px]">{{ field.name }}</TableCell>
                        <TableCell class="text-[12.5px] text-muted-foreground">
                          {{ fieldTypeLabel(field.type) }}
                        </TableCell>
                        <TableCell>
                          <div class="flex flex-wrap items-center gap-1">
                            <StatusBadge v-if="field.key === 'primary'" tone="primary">
                              主键
                            </StatusBadge>
                            <StatusBadge v-else-if="field.key === 'foreign'" tone="info">
                              外键
                            </StatusBadge>
                            <StatusBadge v-if="!field.ai_visible" tone="neutral">
                              AI 不可用
                            </StatusBadge>
                          </div>
                        </TableCell>
                        <TableCell class="text-[12.5px] text-muted-foreground">
                          {{ field.comment ?? '—' }}
                        </TableCell>
                      </TableRow>
                    </TableBody>
                  </Table>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- 视图二：只读全局关系图（不先选表直接展示权限内全部表，含孤立表） -->
        <div v-else class="flex min-h-0 flex-1 flex-col gap-2.5">
          <RelationGraph
            :tables="tables"
            :relations="relations"
            mode="business"
            :selected-relation-id="selectedRelationId"
            @select-relation="selectedRelationId = $event"
          />

          <div
            v-if="selectedRelation"
            class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-card px-4 py-2.5 text-[12.5px]"
            data-selected-relation-bar
          >
            <div class="flex flex-wrap items-center gap-2">
              <strong class="text-foreground">已选关系：</strong>
              <span
                v-for="(pair, index) in selectedRelation.keys"
                :key="`${pair.from_field}-${pair.to_field}`"
                class="font-mono"
              >
                <span v-if="index > 0">、</span>
                {{ tableNameById(selectedRelation.from_table) }}.{{
                  fieldNameById(selectedRelation.from_table, pair.from_field)
                }}
                →
                {{ tableNameById(selectedRelation.to_table) }}.{{
                  fieldNameById(selectedRelation.to_table, pair.to_field)
                }}
              </span>
            </div>
            <div class="flex items-center gap-1.5">
              <StatusBadge tone="ok">{{ cardinalityLabel(selectedRelation.cardinality) }}</StatusBadge>
              <StatusBadge tone="neutral">{{ originLabel(selectedRelation.origin) }}</StatusBadge>
            </div>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>
