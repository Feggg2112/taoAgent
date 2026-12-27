<script setup lang="ts">
/**
 * 独立分段筛选组件（`segment_filter`）。
 *
 * 绑定单个成员变量，展示横向分段按钮并支持“全部”与一键清除。
 */

import { computed } from 'vue'
import type { MemberVariable, SegmentFilterWidget } from '@/protocol'
import SegmentControl from '../components/controls/SegmentControl.vue'
import { useRendererRuntime } from '../types'

/** SegmentFilterWidget 组件属性。 */
interface Props {
  /** 分段筛选组件定义。 */
  widget: SegmentFilterWidget
}

const props = defineProps<Props>()
const runtime = useRendererRuntime('SegmentFilterWidget')

const variable = computed<MemberVariable | null>(() => {
  const found = runtime.interaction.getVariable(props.widget.props.variable_id)
  return found?.type === 'member' ? found : null
})

const currentValue = computed<string[] | null>(() => {
  const val = runtime.interaction.getVariableValue(props.widget.props.variable_id)
  return Array.isArray(val) ? val : null
})
</script>

<template>
  <section
    :data-widget-id="widget.id"
    data-widget-type="segment_filter"
    tabindex="-1"
    class="rounded-[14px] border border-border bg-card px-4 py-3 text-card-foreground shadow-[var(--as-shadow-card)] outline-none focus-visible:ring-2 focus-visible:ring-ring"
  >
    <SegmentControl
      v-if="variable"
      :context="runtime.context.value"
      :variable="variable"
      :model-value="currentValue"
      :label="widget.props.label"
      :on-page-error="runtime.reportPageError"
      @update:model-value="runtime.interaction.setVariableValue(widget.props.variable_id, $event)"
    />
    <p v-else class="m-0 text-[12.5px] text-muted-foreground">未找到绑定的分段筛选变量</p>
  </section>
</template>
