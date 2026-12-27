<script setup lang="ts">
/**
 * 环形图组件（`donut`）。
 *
 * 绑定 1 个分类输出与 1 个数值输出，基于 ECharts 渲染环形占比；
 * 当服务端返回 `truncated = true` 时按协议提示占比不完整、建议改用柱状图；
 * 支持 `highlight_variable_id` 联动高亮与点击触发 `select` 交互。
 */

import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import type { ECElementEvent, EChartsCoreOption } from 'echarts/core'
import type { DonutWidget } from '@/protocol'
import WidgetFrame from '../components/WidgetFrame.vue'
import { echarts, escapeTooltipText, initSvgChart } from '../echarts'
import { formatCell, rowToRecord, toChartNumber } from '../format'
import { orderedChords, readChartThemePalette, useThemeRevision } from '../theme'
import { useRendererRuntime, type ParamMap } from '../types'
import { usePlanQuery } from '../usePlanQuery'

/** DonutWidget 组件属性。 */
interface Props {
  /** 环形图组件定义。 */
  widget: DonutWidget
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

const runtime = useRendererRuntime('DonutWidget')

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

const themeRevision = useThemeRevision()
const chartEl = ref<HTMLElement | null>(null)
let chartInstance: echarts.ECharts | null = null
let resizeObserver: ResizeObserver | null = null

const donutMeta = computed(() => {
  const data = query.data.value
  const binding = props.widget.binding
  if (!data || !binding) return null

  const catIdx = data.columns.findIndex((c) => c.id === binding.category)
  const valId = binding.values[0]
  const valIdx = valId ? data.columns.findIndex((c) => c.id === valId) : -1
  if (catIdx < 0 || valIdx < 0) return null

  return {
    data,
    catIdx,
    catCol: data.columns[catIdx]!,
    valIdx,
    valCol: data.columns[valIdx]!,
  }
})

const sliceItems = computed(() => {
  const meta = donutMeta.value
  if (!meta) return []
  return meta.data.rows.map((row, index) => {
    const rawCat = row[meta.catIdx]
    const rawVal = row[meta.valIdx]
    const key = rawCat === null || rawCat === undefined ? '' : String(rawCat)
    return {
      index,
      key,
      name: formatCell(rawCat, meta.catCol),
      value: toChartNumber(rawVal) ?? 0,
      rawFormatted: formatCell(rawVal, meta.valCol),
    }
  })
})

function handleSelectRow(rowIndex: number): void {
  const meta = donutMeta.value
  if (!meta) return
  const row = meta.data.rows[rowIndex]
  if (!row) return
  runtime.interaction.dispatchEvent(props.widget.id, 'select', {
    row: rowToRecord(row, meta.data.columns),
    currentParams: resolvedParams.value,
    columns: meta.data.columns,
  })
}

function buildOption(): EChartsCoreOption | null {
  const meta = donutMeta.value
  if (!meta) return null

  const palette = readChartThemePalette(chartEl.value)
  const chords = orderedChords(palette, 'c1')
  const activeHighlights = highlightedValues.value
  const hasHighlight = activeHighlights.length > 0
  const showValues = Boolean(props.widget.props.show_values)

  const pieData = sliceItems.value.map((slice, idx) => {
    const isSelected = !hasHighlight || activeHighlights.includes(slice.key)
    const sliceColor = chords[idx % Math.max(chords.length, 1)] || undefined
    return {
      name: slice.name,
      value: slice.value,
      rawFormatted: slice.rawFormatted,
      selected: hasHighlight && isSelected,
      itemStyle: {
        color: sliceColor,
        opacity: isSelected ? 1 : 0.32,
        borderColor: palette.card || undefined,
        borderWidth: 2,
      },
    }
  })

  return {
    animationDuration: 260,
    color: chords.length ? chords : undefined,
    legend: {
      bottom: 0,
      left: 'center',
      icon: 'circle',
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { color: palette.mutedForeground || undefined, fontSize: 11.5 },
    },
    tooltip: {
      trigger: 'item',
      backgroundColor: palette.popover || undefined,
      borderColor: palette.border || undefined,
      textStyle: { color: palette.popoverForeground || undefined, fontSize: 12 },
      formatter: (raw: unknown) => {
        const params = raw as {
          marker?: string
          name?: string
          percent?: number
          data?: { rawFormatted?: string }
        }
        const name = escapeTooltipText(params.name ?? '')
        const val = escapeTooltipText(params.data?.rawFormatted ?? '—')
        const pct = typeof params.percent === 'number' ? `（${params.percent}%）` : ''
        return `${params.marker ?? ''}${name}：<strong>${val}</strong>${pct}`
      },
    },
    series: [
      {
        name: meta.valCol.label,
        type: 'pie',
        radius: ['48%', '74%'],
        center: ['50%', '44%'],
        avoidLabelOverlap: true,
        selectedMode: false,
        selectedOffset: 6,
        label: {
          show: showValues,
          color: palette.foreground || undefined,
          fontSize: 11,
          formatter: (params: { name?: string; percent?: number }) =>
            `${params.name ?? ''} ${params.percent ?? 0}%`,
        },
        data: pieData,
      },
    ],
  }
}

function disposeChart(): void {
  resizeObserver?.disconnect()
  resizeObserver = null
  chartInstance?.dispose()
  chartInstance = null
}

function syncChart(): void {
  const el = chartEl.value
  const option = buildOption()
  if (!el || !option) {
    disposeChart()
    return
  }

  if (!chartInstance) {
    chartInstance = initSvgChart(el, 260)
    chartInstance.on('click', (params: ECElementEvent) => {
      if (typeof params.dataIndex === 'number') {
        handleSelectRow(params.dataIndex)
      }
    })
    if (typeof ResizeObserver !== 'undefined') {
      resizeObserver = new ResizeObserver(() => {
        if (chartInstance && el.clientWidth > 0 && el.clientHeight > 0) {
          chartInstance.resize()
        }
      })
      resizeObserver.observe(el)
    }
  }
  chartInstance.setOption(option, true)
}

watch(
  [chartEl, donutMeta, highlightedValues, themeRevision, () => props.widget.props],
  () => {
    void nextTick(() => syncChart())
  },
  { immediate: true, deep: true },
)

onBeforeUnmount(() => {
  disposeChart()
})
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
    truncated-hint="结果已被截断，环形占比不完整，建议改用柱状图"
    data-widget-type="donut"
    @retry="query.refetch()"
    @open-evidence="runtime.openEvidence($event)"
  >
    <template #headerActions>
      <span
        v-if="highlightedValues.length"
        data-testid="donut-highlight-indicator"
        class="inline-flex items-center rounded-full border border-primary/30 bg-accent px-2 py-0.5 text-[11px] font-medium text-primary"
      >
        已联动：{{ highlightedValues.join('、') }}
      </span>
    </template>

    <div class="relative flex flex-col">
      <div
        ref="chartEl"
        data-testid="donut-container"
        class="h-[260px] w-full"
        role="img"
        :aria-label="widget.props.title"
      />
      <div v-if="sliceItems.length" class="sr-only">
        <button
          v-for="item in sliceItems"
          :key="item.index"
          type="button"
          :data-testid="`donut-select-item-${item.index}`"
          @click="handleSelectRow(item.index)"
        >
          选择 {{ item.name }}
        </button>
      </div>
    </div>
  </WidgetFrame>
</template>
