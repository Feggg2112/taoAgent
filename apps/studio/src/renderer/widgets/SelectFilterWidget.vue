<script setup lang="ts">
/**
 * 独立下拉筛选组件（`select_filter`）。
 *
 * 绑定单个成员变量，经由 `MemberSelectControl` 调用 `members` 接口并支持关键词筛选与截断提示。
 */

import { computed } from 'vue'
import type { MemberVariable, SelectFilterWidget } from '@/protocol'
import MemberSelectControl from '../components/controls/MemberSelectControl.vue'
import { useRendererRuntime } from '../types'

/** SelectFilterWidget 组件属性。 */
interface Props {
  /** 下拉筛选组件定义。 */
  widget: SelectFilterWidget
}

const props = defineProps<Props>()
const runtime = useRendererRuntime('SelectFilterWidget')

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
    data-widget-type="select_filter"
    tabindex="-1"
    class="rounded-[14px] border border-border bg-card px-4 py-3 text-card-foreground shadow-[var(--as-shadow-card)] outline-none focus-visible:ring-2 focus-visible:ring-ring"
  >
    <MemberSelectControl
      v-if="variable"
      class="w-full"
      :context="runtime.context.value"
      :variable="variable"
      :model-value="currentValue"
      :label="widget.props.label"
      :placeholder="widget.props.placeholder"
      :on-page-error="runtime.reportPageError"
      @update:model-value="runtime.interaction.setVariableValue(widget.props.variable_id, $event)"
    />
    <p v-else class="m-0 text-[12.5px] text-muted-foreground">未找到绑定的筛选变量</p>
  </section>
</template>
