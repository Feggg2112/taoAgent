<script setup lang="ts">
/**
 * 表格组件（`table`）。
 *
 * 同时支持分组汇总表（底部展示服务端计算的总计行）与逐行明细表（支持基于
 * `next_cursor` 的游标翻页）；金额/数值列右对齐与等宽排版，支持 `amount_bold`、
 * `density`、`highlight_variable_id` 行高亮、行点击触发 `select` 与行内按钮触发 `row_action`。
 */

import { Button } from '@agent-studio/ui'
import { ChevronLeft, ChevronRight } from '@lucide/vue'
import { computed, ref, watch } from 'vue'
import type { TableWidget } from '@/protocol'
import WidgetFrame from '../components/WidgetFrame.vue'
import { formatCell, isAmountColumn, isNumericColumn, rowToRecord } from '../format'
import { useRendererRuntime, type CellValue, type ParamMap, type PlanDataColumn } from '../types'
import { canonicalizeParams, DEFAULT_PAGE_SIZE, usePlanQuery } from '../usePlanQuery'

/** TableWidget 组件属性。 */
interface Props {
  /** 表格组件定义。 */
  widget: TableWidget
  /** 所在页签编号（下钻面板内为 `null`）。 */
  pageId?: string | null
  /** 下钻面板传入的参数覆盖。 */
  paramOverride?: ParamMap | null
  /** 取数目的。 @default 'render' */
  purpose?: 'render' | 'drill'
}

const props = withDefaults(defineProps<Props>(), {
  pageId: null,
  paramOverride: null,
  purpose: 'render',
})

const runtime = useRendererRuntime('TableWidget')

const pageSize = computed(() => props.widget.props.page_size ?? DEFAULT_PAGE_SIZE)
const resolvedParams = computed(() =>
  runtime.interaction.resolveWidgetParams(props.widget.id, props.pageId, props.paramOverride),
)

// 游标翻页栈：索引 0 恒为第一页（cursor = null）
const cursorStack = ref<(string | null)[]>([null])
const currentPageIndex = ref(0)
const currentCursor = computed(() => cursorStack.value[currentPageIndex.value] ?? null)

// 筛选参数变化时自动回到第 1 页，避免旧游标与新筛选条件错配
const canonicalParamFingerprint = computed(() => JSON.stringify(canonicalizeParams(resolvedParams.value)))
watch(canonicalParamFingerprint, () => {
  cursorStack.value = [null]
  currentPageIndex.value = 0
})

const query = usePlanQuery({
  context: runtime.context,
  planId: () => props.widget.binding?.plan_id,
  params: resolvedParams,
  purpose: () => props.purpose,
  pageSize,
  cursor: currentCursor,
  enabled: () => Boolean(props.widget.binding?.plan_id) && !runtime.pageErrorCode.value,
  onPageError: (code) => runtime.reportPageError(code),
})

/** 按 `binding.columns` 顺序映射结果列索引与列元信息。 */
const visibleColumns = computed<Array<{ index: number; column: PlanDataColumn }>>(() => {
  const data = query.data.value
  const colIds = props.widget.binding?.columns ?? []
  if (!data) return []
  if (!colIds.length) {
    return data.columns.map((column, index) => ({ index, column }))
  }
  const result: Array<{ index: number; column: PlanDataColumn }> = []
  for (const id of colIds) {
    const index = data.columns.findIndex((c) => c.id === id)
    if (index >= 0) {
      result.push({ index, column: data.columns[index]! })
    }
  }
  return result
})

const highlightedValues = computed(() =>
  runtime.interaction.getHighlightValues(props.widget.props.highlight_variable_id),
)

const isCompact = computed(() => props.widget.props.density === 'compact')
const amountBold = computed(() => Boolean(props.widget.props.amount_bold))
const rowActionLabel = computed(() => props.widget.props.row_action_label?.trim() || '')
const hasSelectRule = computed(() => runtime.interaction.hasRuleFor(props.widget.id, 'select'))

const cellPadClass = computed(() => (isCompact.value ? 'px-2.5 py-1.5 text-[12px]' : 'px-3 py-2.5 text-[13px]'))
const headPadClass = computed(() => (isCompact.value ? 'px-2.5 py-2 text-[11.5px]' : 'px-3 py-2.5 text-[12px]'))

function isRowHighlighted(row: readonly CellValue[]): boolean {
  if (!highlightedValues.value.length) return false
  return visibleColumns.value.some(({ index, column }) => {
    if (isNumericColumn(column)) return false
    const val = row[index]
    return val !== null && val !== undefined && highlightedValues.value.includes(String(val))
  })
}

function cellAlignmentClass(col: PlanDataColumn): string {
  const numeric = isNumericColumn(col)
  const bold = amountBold.value && isAmountColumn(col)
  return [
    numeric ? 'text-right tabular-nums' : 'text-left',
    bold ? 'font-semibold text-foreground' : '',
  ]
    .filter(Boolean)
    .join(' ')
}

function onRowClick(row: readonly CellValue[]): void {
  const data = query.data.value
  if (!data) return
  runtime.interaction.dispatchEvent(props.widget.id, 'select', {
    row: rowToRecord(row, data.columns),
    currentParams: resolvedParams.value,
    columns: data.columns,
  })
}

function onRowAction(row: readonly CellValue[]): void {
  const data = query.data.value
  if (!data) return
  runtime.interaction.dispatchEvent(props.widget.id, 'row_action', {
    row: rowToRecord(row, data.columns),
    currentParams: resolvedParams.value,
    columns: data.columns,
  })
}

const hasPrevPage = computed(() => currentPageIndex.value > 0)
const hasNextPage = computed(() => Boolean(query.data.value?.next_cursor))

function goPrevPage(): void {
  if (!hasPrevPage.value) return
  currentPageIndex.value -= 1
}

function goNextPage(): void {
  const nextCursor = query.data.value?.next_cursor
  if (!nextCursor) return
  const nextIndex = currentPageIndex.value + 1
  if (cursorStack.value[nextIndex] !== nextCursor) {
    cursorStack.value = [...cursorStack.value.slice(0, nextIndex), nextCursor]
  }
  currentPageIndex.value = nextIndex
}
</script>

<template>
  <WidgetFrame
    :title="widget.props.title"
    :context="runtime.context.value"
    :bound="Boolean(widget.binding?.plan_id)"
    :data="query.data.value"
    :error="query.error.value"
    :is-loading="query.isLoading.value"
    :is-fetching="query.isFetching.value"
    :is-slow="query.isSlow.value"
    :is-error="query.isError.value"
    :page-blocked="Boolean(runtime.pageErrorCode.value)"
    :readonly-guest="runtime.readonlyGuest.value"
    :skeleton-lines="5"
    :widget-id="widget.id"
    data-widget-type="table"
    @retry="query.refetch()"
    @open-evidence="runtime.openEvidence($event)"
  >
    <div v-if="query.data.value" class="flex flex-col gap-2.5">
      <div class="scroll-area max-h-[420px] rounded-[10px] border border-border">
        <table class="w-full border-collapse">
          <thead class="sticky top-0 z-10 bg-[var(--as-table-head-bg)]">
            <tr class="border-b border-border">
              <th
                v-for="entry in visibleColumns"
                :key="entry.column.id"
                scope="col"
                class="font-[620] whitespace-nowrap text-muted-foreground"
                :class="[headPadClass, isNumericColumn(entry.column) ? 'text-right' : 'text-left']"
              >
                {{ entry.column.label }}
              </th>
              <th
                v-if="rowActionLabel"
                scope="col"
                class="text-right font-[620] whitespace-nowrap text-muted-foreground"
                :class="headPadClass"
              >
                操作
              </th>
            </tr>
          </thead>

          <tbody>
            <tr
              v-for="(row, rowIdx) in query.data.value.rows"
              :key="rowIdx"
              data-testid="table-data-row"
              :data-highlighted="isRowHighlighted(row) ? 'true' : 'false'"
              class="border-b border-border transition-colors last:border-b-0 hover:bg-[var(--as-table-hover)]"
              :class="[
                isRowHighlighted(row) && 'bg-accent',
                hasSelectRule && 'cursor-pointer',
              ]"
              @click="onRowClick(row)"
            >
              <td
                v-for="entry in visibleColumns"
                :key="entry.column.id"
                class="whitespace-nowrap"
                :class="[cellPadClass, cellAlignmentClass(entry.column)]"
              >
                {{ formatCell(row[entry.index], entry.column) }}
              </td>
              <td
                v-if="rowActionLabel"
                class="text-right whitespace-nowrap"
                :class="cellPadClass"
              >
                <Button
                  variant="ghost"
                  size="mini"
                  type="button"
                  data-testid="table-row-action-btn"
                  class="text-primary hover:bg-accent"
                  @click.stop="onRowAction(row)"
                >
                  {{ rowActionLabel }}
                </Button>
              </td>
            </tr>
          </tbody>

          <tfoot
            v-if="query.data.value.totals"
            data-testid="table-totals-footer"
            class="border-t-2 border-border bg-secondary/80 font-[660]"
          >
            <tr>
              <td
                v-for="(entry, colIdx) in visibleColumns"
                :key="entry.column.id"
                class="whitespace-nowrap"
                :class="[cellPadClass, cellAlignmentClass(entry.column)]"
              >
                <template v-if="colIdx === 0 && (query.data.value.totals[entry.index] === null || query.data.value.totals[entry.index] === undefined)">
                  合计
                </template>
                <template v-else>
                  {{ formatCell(query.data.value.totals[entry.index], entry.column) }}
                </template>
              </td>
              <td v-if="rowActionLabel" :class="cellPadClass" />
            </tr>
          </tfoot>
        </table>
      </div>

      <!-- 明细游标翻页栏 -->
      <div
        v-if="hasPrevPage || hasNextPage"
        data-testid="table-pagination"
        class="flex items-center justify-between gap-2 text-[12px] text-muted-foreground"
      >
        <span>第 {{ currentPageIndex + 1 }} 页（本页 {{ query.data.value.rows.length }} 条）</span>
        <div class="flex items-center gap-1.5">
          <Button
            variant="outline"
            size="mini"
            type="button"
            :disabled="!hasPrevPage || query.isFetching.value"
            data-testid="table-prev-page"
            @click="goPrevPage"
          >
            <ChevronLeft :size="13" aria-hidden="true" />
            上一页
          </Button>
          <Button
            variant="outline"
            size="mini"
            type="button"
            :disabled="!hasNextPage || query.isFetching.value"
            data-testid="table-next-page"
            @click="goNextPage"
          >
            下一页
            <ChevronRight :size="13" aria-hidden="true" />
          </Button>
        </div>
      </div>
    </div>
  </WidgetFrame>
</template>
