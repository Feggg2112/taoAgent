<script setup lang="ts">
/**
 * 通用图表组件（`chart`）。
 *
 * 支持柱状图（`column`）、横条图（`bar`）与折线图（`line`）三种形态及 1～4 个数值序列；
 * 颜色实时读取 `tokens.css` 变量、支持 `show_values` 原始字符串标签、
 * `highlight_variable_id` 联动高亮（未选中项降不透明度）以及点击触发 `select` 交互。
 */

import { computed } from 'vue'
import type { EChartsCoreOption } from 'echarts/core'
import type { ChartWidget } from '@/protocol'
import WidgetFrame from '../components/WidgetFrame.vue'
import SvgPlot from '../components/SvgPlot.vue'
import { escapeTooltipText } from '../echarts'
import { formatCell, rowToRecord, toChartNumber } from '../format'
import { orderedChords, readChartThemePalette } from '../theme'
import { useRendererRuntime, type ParamMap, type PlanDataColumn } from '../types'
import { usePlanQuery } from '../usePlanQuery'

/** ChartWidget 组件属性。 */
interface Props {
  /** 图表组件定义。 */
  widget: ChartWidget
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

const runtime = useRendererRuntime('ChartWidget')

const resolvedParams = computed(() =>
  runtime.interaction.resolveWidgetParams(props.widget.id, props.pageId, props.paramOverride),
)

const query = usePlanQuery({
  context: runtime.context,
  planId: () => props.widget.binding?.plan_id,
  params: resolvedParams,
  purpose: () => props.purpose,
  enabled: () => Boolean(props.widget.binding?.plan_id) && !runtime.pageErrorCode.value,
  onPageError: (code) => runtime.reportPageError(code),
})

const highlightedValues = computed(() =>
  runtime.interaction.getHighlightValues(props.widget.props.highlight_variable_id),
)

/** 抽取分类列与 1～4 个数值列元信息。 */
const chartMeta = computed(() => {
  const data = query.data.value
  const binding = props.widget.binding
  if (!data || !binding) return null

  const catIdx = data.columns.findIndex((c) => c.id === binding.category)
  if (catIdx < 0) return null
  const catCol = data.columns[catIdx]!

  const valueCols: Array<{ index: number; column: PlanDataColumn }> = []
  for (const valId of binding.values) {
    const idx = data.columns.findIndex((c) => c.id === valId)
    if (idx >= 0) {
      valueCols.push({ index: idx, column: data.columns[idx]! })
    }
  }
  if (!valueCols.length) return null

  return { data, catIdx, catCol, valueCols }
})

/** 分类标签列表（供图表轴与无障碍交互共用）。 */
const categoryItems = computed(() => {
  const meta = chartMeta.value
  if (!meta) return []
  return meta.data.rows.map((row, index) => {
    const raw = row[meta.catIdx]
    const key = raw === null || raw === undefined ? '' : String(raw)
    return {
      index,
      key,
      label: formatCell(raw, meta.catCol),
    }
  })
})

function handleSelectRow(rowIndex: number): void {
  const meta = chartMeta.value
  if (!meta) return
  const row = meta.data.rows[rowIndex]
  if (!row) return
  runtime.interaction.dispatchEvent(props.widget.id, 'select', {
    row: rowToRecord(row, meta.data.columns),
    currentParams: resolvedParams.value,
    columns: meta.data.columns,
  })
}

const plots = computed(() => {
  const groups = new Map<string, number[]>()
  chartMeta.value?.valueCols.forEach(({ column }, index) => {
    const unit =
      column.unit?.trim() || (/订单(笔数|数|量)$|计数$/.test(column.label) ? 'count' : column.type)
    const indices = groups.get(unit) ?? []
    indices.push(index)
    groups.set(unit, indices)
  })
  return Array.from(groups, ([unit, indices]) => ({
    unit,
    label: indices.map((index) => chartMeta.value?.valueCols[index]?.column.label).join('、'),
    buildOption: (el: HTMLElement) => buildOption(el, indices),
  }))
})

function buildOption(el: HTMLElement, indices: number[]): EChartsCoreOption | null {
  const meta = chartMeta.value
  if (!meta) return null

  const palette = readChartThemePalette(el)
  const chords = orderedChords(palette, props.widget.props.accent)
  const variant = props.widget.props.variant
  const isHorizontal = variant === 'bar'
  const isLine = variant === 'line'
  const showValues = Boolean(props.widget.props.show_values)
  const activeHighlights = highlightedValues.value
  const hasHighlight = activeHighlights.length > 0

  const categories = categoryItems.value.map((c) => c.label)
  const categoryKeys = categoryItems.value.map((c) => c.key)

  let labelSpace = 0
  const series = indices.map((seriesIdx) => {
    const entry = meta.valueCols[seriesIdx]!
    const baseColor = chords[seriesIdx % Math.max(chords.length, 1)] || undefined
    const seriesData = meta.data.rows.map((row, rowIdx) => {
      const rawCell = row[entry.index]
      const rawFormatted = formatCell(rawCell, entry.column)
      if (isHorizontal && showValues) labelSpace = Math.max(labelSpace, rawFormatted.length * 6.5)
      const catKey = categoryKeys[rowIdx] ?? ''
      const isSelected = !hasHighlight || activeHighlights.includes(catKey)
      return {
        value: toChartNumber(rawCell),
        rawFormatted,
        itemStyle: {
          color: baseColor,
          opacity: isSelected ? 1 : 0.32,
          ...(hasHighlight && isSelected && palette.foreground
            ? { borderColor: palette.foreground, borderWidth: 1.5 }
            : {}),
        },
      }
    })

    return {
      name: entry.column.label,
      type: isLine ? 'line' : 'bar',
      data: seriesData,
      smooth: false,
      symbol: isLine ? 'circle' : undefined,
      symbolSize: isLine ? 7 : undefined,
      barMaxWidth: 38,
      itemStyle: {
        color: baseColor,
        borderRadius: isLine ? 0 : isHorizontal ? [0, 6, 6, 0] : [6, 6, 0, 0],
      },
      lineStyle: isLine ? { width: 2.2, color: baseColor } : undefined,
      labelLayout: { hideOverlap: true },
      label: {
        show: showValues,
        position: isHorizontal ? 'right' : 'top',
        color: palette.mutedForeground || undefined,
        fontSize: 11,
        formatter: (params: { data?: { rawFormatted?: string } }) => {
          const text = params.data?.rawFormatted ?? ''
          const room = isHorizontal
            ? 110
            : (el.clientWidth - 80) / (categories.length * indices.length)
          return text.length * 6.5 <= room ? text : ''
        },
      },
    }
  })

  const axisLineStyle = palette.border ? { lineStyle: { color: palette.border } } : undefined
  const axisLabelStyle = { color: palette.mutedForeground || undefined, fontSize: 11 }
  const splitLineStyle = palette.border
    ? { lineStyle: { color: palette.border, type: 'dashed' as const } }
    : undefined

  const categoryAxis = {
    type: 'category' as const,
    data: categories,
    axisLine: axisLineStyle,
    axisTick: { show: false },
    axisLabel: {
      ...axisLabelStyle,
      interval: categories.length <= 6 && categories.every((c) => c.length <= 3) ? 0 : 'auto',
    },
  }

  const valueAxis = {
    type: 'value' as const,
    axisLine: { show: false },
    axisTick: { show: false },
    axisLabel: {
      ...axisLabelStyle,
      formatter: (v: number) =>
        Math.abs(v) >= 10000 && v % 1000 === 0 ? v / 10000 + '万' : String(v),
    },
    splitLine: splitLineStyle,
  }

  return {
    animationDuration: 260,
    color: chords.length ? chords : undefined,
    legend:
      meta.valueCols.length > 1
        ? {
            top: 0,
            left: 0,
            textStyle: { color: palette.mutedForeground || undefined, fontSize: 11.5 },
          }
        : undefined,
    grid: {
      top: meta.valueCols.length > 1 ? 32 : showValues ? 26 : 14,
      right: Math.min(labelSpace, 110) + 16,
      bottom: 24,
      left: 12,
      containLabel: true,
    },
    tooltip: {
      trigger: 'axis',
      confine: true,
      axisPointer: { type: isLine ? 'line' : 'shadow' },
      backgroundColor: palette.popover || undefined,
      borderColor: palette.border || undefined,
      textStyle: { color: palette.popoverForeground || undefined, fontSize: 12 },
      formatter: (rawParams: unknown) => {
        const list = Array.isArray(rawParams) ? rawParams : [rawParams]
        const first = list[0] as { dataIndex?: number; name?: string } | undefined
        const title = escapeTooltipText(first?.name ?? '')
        const lines = list.map((item) => {
          const entry = item as {
            marker?: string
            seriesName?: string
            data?: { rawFormatted?: string }
          }
          const name = escapeTooltipText(entry.seriesName ?? '')
          const val = escapeTooltipText(entry.data?.rawFormatted ?? '—')
          return `${entry.marker ?? ''}${name}：<strong>${val}</strong>`
        })
        return `<div style="line-height:1.6"><div>${title}</div>${lines.join('<br/>')}</div>`
      },
    },
    xAxis: isHorizontal ? valueAxis : categoryAxis,
    yAxis: isHorizontal ? categoryAxis : valueAxis,
    series,
  }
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
    :skeleton-lines="4"
    :widget-id="widget.id"
    data-widget-type="chart"
    :data-chart-variant="widget.props.variant"
    @retry="query.refetch()"
    @open-evidence="runtime.openEvidence($event)"
  >
    <template #headerActions>
      <span
        v-if="highlightedValues.length"
        data-testid="chart-highlight-indicator"
        class="inline-flex items-center rounded-full border border-primary/30 bg-accent px-2 py-0.5 text-[11px] font-medium text-primary"
      >
        已联动：{{ highlightedValues.join('、') }}
      </span>
    </template>

    <div class="relative flex flex-col">
      <SvgPlot
        v-for="plot in plots"
        :key="plot.unit"
        :build-option="plot.buildOption"
        data-testid="chart-container"
        :aria-label="
          plots.length > 1 ? widget.props.title + ' · ' + plot.label : widget.props.title
        "
        @select-row="handleSelectRow"
      />
      <!-- 键盘与读屏无障碍点选入口（保持视觉完全由 ECharts 呈现） -->
      <div v-if="categoryItems.length" class="sr-only">
        <button
          v-for="item in categoryItems"
          :key="item.index"
          type="button"
          :data-testid="`chart-select-item-${item.index}`"
          @click="handleSelectRow(item.index)"
        >
          选择 {{ item.label }}
        </button>
      </div>
    </div>
  </WidgetFrame>
</template>
