<script setup lang="ts">
/**
 * 数据明细表平权组件（高保真 DataTableTile）：
 * - 基于 `@tanstack/vue-table` 管理列定义、受控排序与分页；
 * - 表头 `--secondary` 底、行悬停 `--accent`、加粗列 `750` 字重与 `tabular-nums` 等宽数字；
 * - 翻页绝不影响上方指标卡与图表汇总；空匹配态居中友好提示并附「重置筛选条件」。
 */
import {
  Badge,
  Button,
  Pagination,
  PaginationContent,
  PaginationItem,
  PaginationNext,
  PaginationPrevious,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@agent-studio/ui'
import {
  createColumnHelper,
  FlexRender,
  rowPaginationFeature,
  rowSortingFeature,
  tableFeatures,
  useTable,
  type ColumnDef,
  type SortingState,
  type Updater,
} from '@tanstack/vue-table'
import { AlertTriangle, ArrowDown, ArrowUp, ArrowUpDown, RefreshCw, RotateCcw } from '@lucide/vue'
import { computed, h, inject, ref, shallowRef, watch } from 'vue'
import type { DataTableNode, TableBadgeRule, TableColumnSpec } from '@/protocol'
import { DASHBOARD_RUNTIME_KEY, formatMetricNumber } from '../runtime'

type RowRecord = Record<string, string | number | boolean | null>

interface Props {
  /** 数据明细表节点配置。 */
  node: DataTableNode
}

const props = defineProps<Props>()
const runtime = inject(DASHBOARD_RUNTIME_KEY)

const loading = ref(false)
const errorMessage = ref('')
const rows = ref<RowRecord[]>([])
const total = ref(0)
const page = ref(1)
const sorting = ref<SortingState>(
  (props.node.props.defaultSort ?? []).map((s) => ({
    id: s.field,
    desc: s.direction === 'desc',
  })),
)

const isDesign = computed(() => runtime?.mode.value === 'design')
const datasetId = computed(() => runtime?.resolveDatasetId(props.node) ?? null)
const bindingIssues = computed(() => runtime?.issuesByNode.value.get(props.node.id) ?? [])
const pageSize = computed(() => props.node.props.pageSize ?? 20)
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))

function passesBadgeRule(val: unknown, rule: TableBadgeRule): boolean {
  if (val === null || val === undefined) return false
  switch (rule.op) {
    case 'eq':
      return String(val) === String(rule.value)
    case 'ne':
      return String(val) !== String(rule.value)
    case 'contains':
      return String(val).toLowerCase().includes(String(rule.value).toLowerCase())
    case 'gt':
      return Number(val) > Number(rule.value)
    case 'gte':
      return Number(val) >= Number(rule.value)
    case 'lt':
      return Number(val) < Number(rule.value)
    case 'lte':
      return Number(val) <= Number(rule.value)
  }
}

function formatTableCell(val: unknown, col: TableColumnSpec): string {
  if (val === null || val === undefined || val === '') return '—'
  if (typeof val === 'boolean') return val ? '是' : '否'
  if (
    typeof val === 'number' ||
    (col.decimals !== null && col.decimals !== undefined) ||
    col.thousands ||
    col.currency
  ) {
    const num = Number(val)
    if (Number.isFinite(num)) {
      return formatMetricNumber(num, {
        decimals: col.decimals ?? (Number.isInteger(num) ? 0 : 2),
        prefix: col.currency ?? '',
        thousands: col.thousands ?? false,
      })
    }
  }
  return String(val)
}

const features = tableFeatures({
  rowSortingFeature,
  rowPaginationFeature,
})

const columnHelper = createColumnHelper<typeof features, RowRecord>()

function buildColumnDefs(cols: TableColumnSpec[]): ColumnDef<typeof features, RowRecord, any>[] {
  return cols.map((col) =>
    columnHelper.accessor((row) => row[col.field], {
      id: col.field,
      header: col.label || col.field,
      meta: { spec: col },
      cell: (info) => {
        const val = info.getValue()
        const text = formatTableCell(val, col)
        const matched = col.rules?.find((rule) => passesBadgeRule(val, rule))
        if (matched && matched.badge !== false) {
          return h(
            Badge,
            {
              variant: 'outline',
              class: 'border-transparent font-medium',
              style: { color: matched.color, backgroundColor: `${matched.color}1a` },
            },
            () => text,
          )
        }
        return h(
          'span',
          {
            class: [
              col.bold && 'font-[750] text-foreground',
              val === null || val === undefined ? 'text-muted-foreground' : '',
            ],
            style: matched ? { color: matched.color } : undefined,
          },
          text,
        )
      },
    }),
  )
}

const columnDefs = shallowRef<ColumnDef<typeof features, RowRecord, any>[]>(
  buildColumnDefs(props.node.props.columns),
)

watch(
  () => props.node.props.columns,
  (cols) => {
    columnDefs.value = buildColumnDefs(cols)
  },
  { deep: true },
)

const pageCountRef = ref(totalPages.value)
watch(totalPages, (val) => {
  pageCountRef.value = val
})

const tableState = ref({
  sorting: sorting.value,
  pagination: { pageIndex: page.value - 1, pageSize: pageSize.value },
})

watch(
  () => [sorting.value, page.value, pageSize.value] as const,
  ([nextSort, nextPage, nextSize]) => {
    tableState.value = {
      sorting: nextSort,
      pagination: { pageIndex: nextPage - 1, pageSize: nextSize },
    }
  },
)

const table = useTable<typeof features, RowRecord>({
  features,
  data: rows,
  columns: columnDefs,
  manualSorting: true,
  manualPagination: true,
  pageCount: pageCountRef,
  state: tableState,
  onSortingChange: (updater: Updater<SortingState>) => {
    sorting.value = typeof updater === 'function' ? updater(sorting.value) : updater
    page.value = 1
    void fetchPage()
  },
})

function columnSpecOf(meta: unknown): TableColumnSpec | undefined {
  if (meta && typeof meta === 'object' && 'spec' in meta) {
    return (meta as { spec?: TableColumnSpec }).spec
  }
  return undefined
}

async function fetchPage() {
  if (!runtime) return
  if (bindingIssues.value.length > 0) {
    errorMessage.value = bindingIssues.value[0].message
    return
  }
  if (!datasetId.value) {
    errorMessage.value = '尚未绑定有效数据集'
    return
  }

  loading.value = true
  errorMessage.value = ''
  try {
    const filters = runtime.getEffectiveFilters(props.node, props.node.props.fixedFilters)
    const selectedColumns = props.node.props.columns.map((c) => c.field)
    const sortPayload = sorting.value.map((s) => ({
      field: s.id,
      direction: (s.desc ? 'desc' : 'asc') as 'asc' | 'desc',
    }))
    const res = await runtime.dataAdapter.value.query(datasetId.value, {
      columns: selectedColumns,
      filters,
      sort: sortPayload,
      page: page.value,
      pageSize: pageSize.value,
    })
    rows.value = res.rows.map((arr) => {
      const rec: RowRecord = {}
      res.columns.forEach((colName, idx) => {
        rec[colName] = arr[idx] ?? null
      })
      return rec
    })
    total.value = res.total
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : '明细查询失败'
  } finally {
    loading.value = false
  }
}

function goToPage(nextPage: number) {
  const clamped = Math.max(1, Math.min(totalPages.value, nextPage))
  if (clamped === page.value) return
  page.value = clamped
  void fetchPage()
}

watch(
  () => [
    runtime?.queryEpoch.value,
    datasetId.value,
    props.node.props.columns,
    props.node.props.pageSize,
    props.node.props.fixedFilters,
    bindingIssues.value,
  ],
  () => {
    page.value = 1
    void fetchPage()
  },
  { immediate: true, deep: true },
)

const visiblePageNumbers = computed(() => {
  const max = totalPages.value
  const cur = page.value
  const start = Math.max(1, cur - 2)
  const end = Math.min(max, start + 4)
  const adjustedStart = Math.max(1, end - 4)
  const list: number[] = []
  for (let i = adjustedStart; i <= end; i++) list.push(i)
  return list
})
</script>

<template>
  <div
    class="flex h-full flex-col rounded-[14px] border border-border bg-card px-[17px] py-[15px] shadow-[var(--as-shadow-card)]"
  >
    <div class="mb-2.5 flex items-center justify-between gap-2" :class="isDesign && 'pl-5 pr-6'">
      <h3 class="truncate text-[14px] font-[680] text-foreground">
        {{ props.node.title || '数据明细' }}
      </h3>
      <span v-if="!errorMessage" class="shrink-0 text-xs text-muted-foreground tabular-nums">
        共 {{ total.toLocaleString('zh-CN') }} 条 · 当前展示
        {{ props.node.props.columns.length }} 个字段
      </span>
    </div>

    <div
      v-if="errorMessage"
      class="as-err-box flex min-h-[160px] flex-col items-center justify-center gap-2.5 text-center"
    >
      <AlertTriangle :size="18" />
      <p class="max-w-md break-words">{{ errorMessage }}</p>
      <Button
        v-if="bindingIssues.length === 0"
        type="button"
        variant="outline"
        size="mini"
        @click.stop="fetchPage"
      >
        <RefreshCw :size="12" />
        <span>重试查询</span>
      </Button>
    </div>

    <template v-else>
      <div
        class="as-thin-scroll relative overflow-x-auto rounded-[10px] border border-border"
        :class="loading && 'opacity-60 transition-opacity'"
        @click.stop
      >
        <Table :class="[props.node.props.bordered && 'dt-bordered']">
          <TableHeader>
            <TableRow
              v-for="headerGroup in table.getHeaderGroups()"
              :key="headerGroup.id"
              class="hover:bg-transparent"
            >
              <TableHead
                v-for="header in headerGroup.headers"
                :key="header.id"
                class="bg-secondary px-3 py-2.5 text-xs font-[550] text-muted-foreground"
                :style="{
                  textAlign: columnSpecOf(header.column.columnDef.meta)?.align || 'left',
                  minWidth: columnSpecOf(header.column.columnDef.meta)?.width
                    ? `${columnSpecOf(header.column.columnDef.meta)?.width}px`
                    : undefined,
                }"
              >
                <button
                  type="button"
                  class="inline-flex cursor-pointer items-center gap-1 border-0 bg-transparent p-0 font-[550] text-inherit transition-colors hover:text-primary"
                  @click="header.column.getToggleSortingHandler()?.($event)"
                >
                  <FlexRender v-if="!header.isPlaceholder" :header="header" />
                  <ArrowUp
                    v-if="header.column.getIsSorted() === 'asc'"
                    :size="13"
                    class="text-primary"
                  />
                  <ArrowDown
                    v-else-if="header.column.getIsSorted() === 'desc'"
                    :size="13"
                    class="text-primary"
                  />
                  <ArrowUpDown v-else :size="12" class="opacity-40" />
                </button>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            <TableRow
              v-for="(row, rowIdx) in table.getRowModel().rows"
              :key="row.id"
              class="transition-colors duration-100 hover:bg-accent/70"
              :class="props.node.props.striped && rowIdx % 2 === 1 && 'bg-secondary/45'"
            >
              <TableCell
                v-for="cell in row.getAllCells()"
                :key="cell.id"
                class="px-3 py-2.5 text-[13px] whitespace-nowrap tabular-nums"
                :style="{
                  textAlign: columnSpecOf(cell.column.columnDef.meta)?.align || 'left',
                }"
              >
                <FlexRender :cell="cell" />
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>

        <div
          v-if="!loading && rows.length === 0"
          class="flex flex-col items-center justify-center gap-2.5 py-10 text-xs text-muted-foreground"
        >
          <span>没有符合当前筛选条件的明细记录</span>
          <Button type="button" variant="outline" size="mini" @click="runtime?.resetFilters()">
            <RotateCcw :size="12" />
            <span>重置筛选条件</span>
          </Button>
        </div>
      </div>

      <div
        v-if="total > pageSize"
        class="mt-3.5 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground"
        @click.stop
      >
        <span>第 {{ page }} / {{ totalPages }} 页（翻页不影响上方汇总口径）</span>
        <Pagination :items-per-page="pageSize" :total="total" :page="page" @update:page="goToPage">
          <PaginationContent>
            <PaginationPrevious :disabled="page <= 1" @click="goToPage(page - 1)" />
            <PaginationItem
              v-for="p in visiblePageNumbers"
              :key="p"
              :value="p"
              :is-active="p === page"
              @click="goToPage(p)"
            >
              {{ p }}
            </PaginationItem>
            <PaginationNext :disabled="page >= totalPages" @click="goToPage(page + 1)" />
          </PaginationContent>
        </Pagination>
      </div>
    </template>
  </div>
</template>

<style scoped>
.dt-bordered :deep(th),
.dt-bordered :deep(td) {
  border-right: 1px solid var(--border);
}
</style>
