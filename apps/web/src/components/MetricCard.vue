<script setup lang="ts">
/** 报表模式顶部的全表汇总指标卡网格组件。 */
import type { ColumnSpec } from '@/types/spec'
import { formatCellValue } from '@/utils/format'

/** MetricCard 组件属性。 */
interface Props {
  /** 指标列定义（含 label 与小数位数）。 */
  metrics: ColumnSpec[]
  /** 与 metrics 下标一一对应的全表聚合结果。 */
  totals: Array<number | null>
}

const props = defineProps<Props>()
</script>

<template>
  <div class="mb-3 grid grid-cols-[repeat(auto-fit,minmax(145px,1fr))] gap-2.5">
    <div
      v-for="(metric, idx) in props.metrics"
      :key="metric.field"
      class="overflow-auto rounded-xl border border-border bg-secondary px-4 py-2.5 transition-colors"
    >
      <small class="block text-xs text-muted-foreground">{{ metric.field }}</small>
      <b class="text-[21px] font-bold tabular-nums text-foreground">
        {{ formatCellValue(props.totals[idx], metric) }}
      </b>
    </div>
  </div>
</template>
