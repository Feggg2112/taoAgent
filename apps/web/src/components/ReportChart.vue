<script setup lang="ts">
/** 统计报表 SVG 图表组件，支持柱状图/折线图与 Reka Select 指标切换，响应四色交响令牌。 */
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@agent-studio/ui'
import { computed, ref, watch } from 'vue'
import type { ColumnSpec, ReportSpec, ReportSummary } from '@/types/spec'
import { formatCellValue } from '@/utils/format'

/** ReportChart 组件属性。 */
interface Props {
  /** 报表定义（分组维度、图表类型与默认指标下标）。 */
  report: ReportSpec
  /** 指标列展示配置（用于格式化标签与下拉选项）。 */
  metrics: ColumnSpec[]
  /** 汇总结果与前 12 组预览行。 */
  summary: ReportSummary
  /** 过滤聚合后的总分组数。 */
  total: number
}

const props = defineProps<Props>()
const metricIndex = ref(props.report.chartIndex)

// 外部重规划更改了 chartIndex 或缩减了指标数时同步收敛本地下标
watch(
  () => [props.report.chartIndex, props.metrics.length],
  () => {
    metricIndex.value = Math.min(props.report.chartIndex, Math.max(0, props.metrics.length - 1))
  },
)

/** 将预览行映射为图表的 `{ label, value }` 序列。 */
const points = computed(() => {
  const idx = metricIndex.value
  const dimCount = props.report.groupBy.length
  return props.summary.preview.map((row) => ({
    label: row
      .slice(0, dimCount)
      .map((v) => (v == null ? '空白' : String(v)))
      .join(' / '),
    value: row[dimCount + idx] as number | null,
  }))
})

const width = computed(() => Math.max(500, points.value.length * 110))

/** 计算线性 Y 轴映射函数，确保基线始终包含 0 以便正负值对比。 */
const scale = computed(() => {
  const values = points.value.map((p) => p.value ?? 0)
  const low = Math.min(0, ...values)
  const high = Math.max(0, ...values)
  const span = high - low || 1
  return (v: number) => 106 - ((v - low) / span) * 74
})

const plotted = computed(() => {
  const y = scale.value
  const n = Math.max(1, points.value.length)
  const zeroY = y(0)
  return points.value.map((pt, j) => {
    const x = ((j + 0.5) * width.value) / n
    const top = y(pt.value ?? 0)
    return {
      ...pt,
      x,
      top,
      zeroY,
      shortLabel: pt.label.length > 8 ? `${pt.label.slice(0, 7)}…` : pt.label,
      formatted: formatCellValue(pt.value, props.metrics[metricIndex.value]),
    }
  })
})

/** 生成折线图连续线段，遇到空值时断开而不跨空值连线。 */
const lineSegments = computed(() => {
  const segments: Array<{ x1: number; y1: number; x2: number; y2: number }> = []
  let prev: { x: number; top: number } | null = null
  for (const pt of plotted.value) {
    if (pt.value != null) {
      if (prev) segments.push({ x1: prev.x, y1: prev.top, x2: pt.x, y2: pt.top })
      prev = { x: pt.x, top: pt.top }
    } else {
      prev = null
    }
  }
  return segments
})
</script>

<template>
  <div v-if="props.total && props.report.groupBy.length && props.report.chart !== 'none'">
    <div class="mb-1.5 flex items-center justify-between gap-2">
      <small class="text-xs text-muted-foreground">
        {{ props.report.groupBy.join(' / ') + (props.total > 12 ? ' · 当前排序前 12 组' : '') }}
      </small>
      <Select
        :model-value="String(metricIndex)"
        @update:model-value="(val) => (metricIndex = Number(val))"
      >
        <SelectTrigger size="sm" aria-label="图表指标" class="w-auto min-w-[120px] max-w-[50%]">
          <SelectValue placeholder="选择指标" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem
            v-for="(metric, idx) in props.metrics"
            :key="metric.field"
            :value="String(idx)"
          >
            {{ metric.field }}
          </SelectItem>
        </SelectContent>
      </Select>
    </div>
    <div class="overflow-auto rounded-lg border border-border bg-secondary/35 p-2">
      <svg
        :viewBox="`0 0 ${width} 140`"
        :style="{ minWidth: `${width}px` }"
        class="block h-[155px] w-full fill-foreground text-xs"
        style="text-anchor: middle"
        role="img"
        :aria-label="`按 ${props.report.groupBy.join(' / ')} 分组的统计图表`"
      >
        <line :x1="0" :x2="width" :y1="scale(0)" :y2="scale(0)" stroke="var(--border)" />
        <template v-if="props.report.chart === 'line'">
          <line
            v-for="(seg, idx) in lineSegments"
            :key="idx"
            :x1="seg.x1"
            :y1="seg.y1"
            :x2="seg.x2"
            :y2="seg.y2"
            stroke="var(--c1)"
            stroke-width="2.5"
          />
          <circle
            v-for="(pt, idx) in plotted"
            v-show="pt.value != null"
            :key="`dot-${idx}`"
            :cx="pt.x"
            :cy="pt.top"
            r="4.5"
            fill="var(--c2)"
          />
        </template>
        <template v-else>
          <rect
            v-for="(pt, idx) in plotted"
            v-show="pt.value != null"
            :key="`bar-${idx}`"
            :x="pt.x - 22"
            :y="Math.min(pt.top, pt.zeroY)"
            width="44"
            :height="Math.abs(pt.top - pt.zeroY)"
            rx="5"
            :fill="idx % 2 === 0 ? 'var(--c1)' : 'var(--primary)'"
          />
        </template>
        <text v-for="(pt, idx) in plotted" :key="`val-${idx}`" :x="pt.x" :y="pt.top - 9">
          {{ pt.formatted }}
        </text>
        <text
          v-for="(pt, idx) in plotted"
          :key="`lbl-${idx}`"
          :x="pt.x"
          :y="129"
          fill="var(--muted-foreground)"
        >
          {{ pt.shortLabel }}
          <title>{{ pt.label }}</title>
        </text>
      </svg>
    </div>
  </div>
</template>
