<script setup lang="ts">
/**
 * 统计图表平权组件（高保真折线图 / 柱状图 / 四色环形占比图）：
 * - 基于 Apache ECharts 实时响应双维四色和弦主题与深浅外观；
 * - 折线图：3px 强调主线 + 白心强调节点 + 0.28→0.01 渐变面积；
 * - 柱状图：rx=4 圆角矩形柱 + 递增韵律 / 四色和弦 + 万级刻度；
 * - 环形占比图：严格按 --c1 / --c3 / --c4 / --c2 冷暖高区分顺序着色 + 居中总计 + 双列图例百分比。
 */
import { Button } from '@agent-studio/ui'
import { AlertTriangle, RefreshCw, RotateCcw } from '@lucide/vue'
import type { ECharts } from 'echarts/core'
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { BarChartNode, LineChartNode, PieChartNode } from '@/protocol'
import { useThemeStore } from '@/stores/theme'
import { echarts, readChartThemePalette } from '../echarts'
import { DASHBOARD_RUNTIME_KEY, formatMetricNumber } from '../runtime'

type ChartNodeUnion = LineChartNode | BarChartNode | PieChartNode

interface Props {
  /** 图表组件节点配置（折线、柱状或环形占比）。 */
  node: ChartNodeUnion
}

const props = defineProps<Props>()
const runtime = inject(DASHBOARD_RUNTIME_KEY)
const themeStore = useThemeStore()

const chartContainer = ref<HTMLDivElement | null>(null)
let chartInstance: ECharts | null = null
let resizeObserver: ResizeObserver | null = null

const loading = ref(false)
const errorMessage = ref('')
const seriesData = ref<Array<{ name: string; value: number }>>([])

const isDesign = computed(() => runtime?.mode.value === 'design')
const datasetId = computed(() => runtime?.resolveDatasetId(props.node) ?? null)
const bindingIssues = computed(() => runtime?.issuesByNode.value.get(props.node.id) ?? [])

const metricLabel = computed(
  () =>
    props.node.props.metric.label ||
    `${props.node.props.metric.field || '记录'}(${props.node.props.metric.op})`,
)

const pieTotal = computed(() => seriesData.value.reduce((acc, item) => acc + item.value, 0))

// 环形占比图严格按 --c1 / --c3 / --c4 / --c2 冷暖高区分顺序
const donutColorVars = ['var(--c1)', 'var(--c3)', 'var(--c4)', 'var(--c2)'] as const

const pieLegendItems = computed(() => {
  const total = pieTotal.value
  return seriesData.value.slice(0, 6).map((item, idx) => ({
    name: item.name,
    value: item.value,
    percent: total > 0 ? `${((item.value / total) * 100).toFixed(1)}%` : '0.0%',
    color: donutColorVars[idx % donutColorVars.length],
  }))
})

function buildOption() {
  const palette = readChartThemePalette()
  const decimals = props.node.props.metric.decimals ?? 2
  const categories = seriesData.value.map((d) => d.name)
  const values = seriesData.value.map((d) => d.value)
  // 环图冷暖顺序：c1, c3, c4, c2
  const donutColors = [palette.chord[0], palette.chord[2], palette.chord[3], palette.chord[1]]

  const commonTooltip = {
    backgroundColor: palette.popover,
    borderColor: palette.border,
    borderWidth: 1,
    textStyle: { color: palette.popoverForeground, fontSize: 12 },
  }

  if (props.node.type === 'pie-chart') {
    const isDonut = props.node.props.donut !== false
    return {
      color: donutColors,
      animationDuration: 420,
      tooltip: {
        ...commonTooltip,
        trigger: 'item',
        formatter: (params: { name: string; value: number; percent: number }) =>
          `${params.name}<br/>${metricLabel.value}：<b>${formatMetricNumber(params.value, { decimals })}</b>（${params.percent}%）`,
      },
      series: [
        {
          name: metricLabel.value,
          type: 'pie',
          radius: isDonut ? ['58%', '84%'] : '78%',
          center: ['50%', '50%'],
          avoidLabelOverlap: true,
          itemStyle: {
            borderRadius: 4,
            borderColor: palette.popover,
            borderWidth: 2,
          },
          label: { show: false },
          emphasis: { scaleSize: 4 },
          data: seriesData.value,
        },
      ],
    }
  }

  const isHorizontal = props.node.type === 'bar-chart' && Boolean(props.node.props.horizontal)
  const categoryAxis = {
    type: 'category' as const,
    data: categories,
    axisLine: { lineStyle: { color: palette.border } },
    axisLabel: { color: palette.mutedForeground, fontSize: 11 },
    axisTick: { show: false },
  }
  const valueAxis = {
    type: 'value' as const,
    splitLine: { lineStyle: { color: palette.border, type: 'dashed' as const } },
    axisLabel: {
      color: palette.mutedForeground,
      fontSize: 11,
      formatter: (val: number) =>
        Math.abs(val) >= 10000 ? `${(val / 10000).toFixed(1)}万` : String(val),
    },
  }

  const seriesItem =
    props.node.type === 'line-chart'
      ? {
          name: metricLabel.value,
          type: 'line' as const,
          smooth: props.node.props.smooth !== false,
          symbol: 'circle',
          symbolSize: 8,
          lineStyle: { width: 3, color: palette.chord[0] },
          itemStyle: {
            color: palette.popover,
            borderColor: palette.chord[0],
            borderWidth: 2,
          },
          areaStyle:
            props.node.props.area !== false
              ? {
                  color: {
                    type: 'linear' as const,
                    x: 0,
                    y: 0,
                    x2: 0,
                    y2: 1,
                    colorStops: [
                      { offset: 0, color: `${palette.chord[0]}48` },
                      { offset: 1, color: `${palette.chord[0]}04` },
                    ],
                  },
                }
              : undefined,
          data: values,
        }
      : {
          name: metricLabel.value,
          type: 'bar' as const,
          barMaxWidth: 34,
          itemStyle: {
            borderRadius: isHorizontal ? [0, 4, 4, 0] : [4, 4, 0, 0],
            color: (params: { dataIndex: number }) => {
              const totalCount = Math.max(values.length - 1, 1)
              const alpha = 0.56 + (params.dataIndex / totalCount) * 0.44
              return {
                type: 'linear' as const,
                x: 0,
                y: 0,
                x2: 0,
                y2: 1,
                colorStops: [
                  { offset: 0, color: palette.chord[0] },
                  { offset: 1, color: palette.chord[0] },
                ],
                global: false,
                opacity: alpha,
              }
            },
          },
          data: values,
        }

  return {
    color: palette.chord,
    animationDuration: 480,
    grid: { top: 18, right: 14, bottom: 26, left: isHorizontal ? 72 : 48, containLabel: false },
    tooltip: {
      ...commonTooltip,
      trigger: 'axis',
      valueFormatter: (val: unknown) => formatMetricNumber(val, { decimals }),
    },
    xAxis: isHorizontal ? valueAxis : categoryAxis,
    yAxis: isHorizontal ? categoryAxis : valueAxis,
    series: [seriesItem],
  }
}

function renderChart() {
  if (
    !chartContainer.value ||
    seriesData.value.length === 0 ||
    errorMessage.value ||
    loading.value
  ) {
    return
  }
  if (!chartInstance) {
    chartInstance = echarts.init(chartContainer.value, undefined, { renderer: 'canvas' })
  }
  chartInstance.setOption(buildOption(), true)
  chartInstance.resize()
}

function disposeChart() {
  if (chartInstance) {
    chartInstance.dispose()
    chartInstance = null
  }
}

async function fetchChartData() {
  if (!runtime) return
  if (bindingIssues.value.length > 0) {
    errorMessage.value = bindingIssues.value[0].message
    disposeChart()
    return
  }
  if (!datasetId.value) {
    errorMessage.value = '尚未绑定有效数据集'
    disposeChart()
    return
  }

  loading.value = true
  errorMessage.value = ''
  try {
    const filters = runtime.getEffectiveFilters(props.node, props.node.props.fixedFilters)
    const dim = props.node.props.dimension
    const label = metricLabel.value
    const sortField = props.node.type === 'line-chart' ? dim : label
    const sortDirection =
      props.node.type === 'pie-chart'
        ? 'desc'
        : props.node.props.sortDirection || (props.node.type === 'line-chart' ? 'asc' : 'desc')
    const limit = props.node.props.limit ?? (props.node.type === 'pie-chart' ? 8 : 12)

    const res = await runtime.dataAdapter.value.query(datasetId.value, {
      filters,
      groupBy: [dim],
      metrics: [
        { op: props.node.props.metric.op, field: props.node.props.metric.field ?? null, label },
      ],
      sort: [{ field: sortField, direction: sortDirection }],
      page: 1,
      pageSize: limit,
    })

    seriesData.value = res.rows.map((row) => ({
      name: row[0] === null || row[0] === undefined || row[0] === '' ? '未分类' : String(row[0]),
      value: Number(row[1] ?? 0),
    }))
    if (seriesData.value.length === 0) {
      disposeChart()
    } else {
      await nextTick()
      renderChart()
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : '图表数据加载失败'
    disposeChart()
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  if (typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => {
      chartInstance?.resize()
    })
    if (chartContainer.value) resizeObserver.observe(chartContainer.value)
  }
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
  disposeChart()
})

watch(
  () => chartContainer.value,
  (el) => {
    if (el && resizeObserver) resizeObserver.observe(el)
    if (el && seriesData.value.length > 0 && !loading.value && !errorMessage.value) {
      renderChart()
    }
  },
)

watch(
  () => [
    runtime?.queryEpoch.value,
    datasetId.value,
    props.node.type,
    props.node.props,
    bindingIssues.value,
  ],
  () => {
    void fetchChartData()
  },
  { immediate: true, deep: true },
)

watch(
  () => [themeStore.activeAccent, themeStore.resolvedMode],
  async () => {
    await nextTick()
    renderChart()
  },
)
</script>

<template>
  <div
    class="flex h-full flex-col rounded-[14px] border border-border bg-card px-[17px] py-[15px] shadow-[var(--as-shadow-card)]"
  >
    <div class="flex items-center justify-between gap-2" :class="isDesign && 'pl-5 pr-6'">
      <h3 class="truncate text-[14px] font-[680] text-foreground">
        {{ props.node.title || metricLabel }}
      </h3>
      <span class="shrink-0 text-[11.5px] text-muted-foreground">
        {{ props.node.props.dimension }} · {{ metricLabel }}
      </span>
    </div>

    <div class="mt-2.5 flex min-h-[214px] flex-1 flex-col justify-center">
      <div
        v-if="loading"
        class="flex h-[214px] items-center justify-center rounded-[10px] bg-secondary/50 text-xs text-muted-foreground"
      >
        图表数据加载中…
      </div>

      <div
        v-else-if="errorMessage"
        class="as-err-box flex h-[214px] flex-col items-center justify-center gap-2.5 text-center"
      >
        <AlertTriangle :size="18" />
        <p class="max-w-sm break-words">{{ errorMessage }}</p>
        <Button
          v-if="bindingIssues.length === 0"
          type="button"
          variant="outline"
          size="mini"
          @click.stop="fetchChartData"
        >
          <RefreshCw :size="12" />
          <span>重新加载</span>
        </Button>
      </div>

      <div
        v-else-if="seriesData.length === 0"
        class="flex h-[214px] flex-col items-center justify-center gap-2 rounded-[10px] border border-dashed border-border text-xs text-muted-foreground"
      >
        <span>当前筛选条件下暂无图表数据</span>
        <Button type="button" variant="outline" size="mini" @click.stop="runtime?.resetFilters()">
          <RotateCcw :size="12" />
          <span>重置筛选</span>
        </Button>
      </div>

      <!-- 环形占比图：中央总计环 + 双列百分比图例 -->
      <div
        v-else-if="props.node.type === 'pie-chart'"
        class="flex flex-1 flex-col justify-between gap-2"
      >
        <div class="relative mx-auto h-[156px] w-[156px]">
          <div ref="chartContainer" class="h-full w-full" />
          <div
            class="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center"
          >
            <span class="text-[11px] text-muted-foreground">占比汇总</span>
            <b class="mt-0.5 text-[16px] font-bold text-foreground tabular-nums">
              {{
                pieTotal >= 10000
                  ? `${(pieTotal / 10000).toFixed(1)}万`
                  : formatMetricNumber(pieTotal, { decimals: 0 })
              }}
            </b>
          </div>
        </div>
        <div class="grid grid-cols-2 gap-x-3.5 gap-y-1.5 text-xs">
          <div
            v-for="item in pieLegendItems"
            :key="item.name"
            class="flex items-center justify-between gap-1.5 min-w-0"
          >
            <span class="flex min-w-0 items-center gap-1.5 truncate text-muted-foreground">
              <i
                class="inline-block size-2 shrink-0 rounded-full"
                :style="{ backgroundColor: item.color }"
              />
              <span class="truncate">{{ item.name }}</span>
            </span>
            <b class="shrink-0 font-semibold text-foreground tabular-nums">{{ item.percent }}</b>
          </div>
        </div>
      </div>

      <!-- 折线图 / 柱状图 -->
      <div v-else ref="chartContainer" class="h-[214px] w-full" />
    </div>
  </div>
</template>
