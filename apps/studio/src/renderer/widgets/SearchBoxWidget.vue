<script setup lang="ts">
/**
 * 独立检索框组件（`search_box`）。
 *
 * 绑定单个检索变量，支持防抖输入、回车立即提交与一键清空。
 */

import { computed } from 'vue'
import type { SearchBoxWidget, SearchVariable } from '@/protocol'
import SearchInputControl from '../components/controls/SearchInputControl.vue'
import { useRendererRuntime } from '../types'

/** SearchBoxWidget 组件属性。 */
interface Props {
  /** 检索框组件定义。 */
  widget: SearchBoxWidget
}

const props = defineProps<Props>()
const runtime = useRendererRuntime('SearchBoxWidget')

const variable = computed<SearchVariable | null>(() => {
  const found = runtime.interaction.getVariable(props.widget.props.variable_id)
  return found?.type === 'search' ? found : null
})

const currentValue = computed<string | null>(() => {
  const val = runtime.interaction.getVariableValue(props.widget.props.variable_id)
  return typeof val === 'string' ? val : null
})
</script>

<template>
  <section
    :data-widget-id="widget.id"
    data-widget-type="search_box"
    tabindex="-1"
    class="rounded-[14px] border border-border bg-card px-4 py-3 text-card-foreground shadow-[var(--as-shadow-card)] outline-none focus-visible:ring-2 focus-visible:ring-ring"
  >
    <SearchInputControl
      v-if="variable"
      class="w-full"
      :variable="variable"
      :model-value="currentValue"
      :label="widget.props.label"
      :placeholder="widget.props.placeholder"
      @update:model-value="runtime.interaction.setVariableValue(widget.props.variable_id, $event)"
    />
    <p v-else class="m-0 text-[12.5px] text-muted-foreground">未找到绑定的检索变量</p>
  </section>
</template>
