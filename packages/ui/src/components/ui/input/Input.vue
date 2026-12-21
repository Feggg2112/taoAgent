<script setup lang="ts">
/** 单行文本输入框组件，遵循 shadcn-vue 语义样式与键盘焦点规范。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

/** Input 组件属性。 */
interface Props {
  /** 输入值，null/undefined 渲染为空字符串。 */
  modelValue?: string | number | null
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
const emit = defineEmits<{
  /** 输入内容变更时触发。 */
  'update:modelValue': [value: string]
}>()

function onInput(event: Event) {
  emit('update:modelValue', (event.target as HTMLInputElement).value)
}
</script>

<template>
  <input
    data-slot="input"
    :value="props.modelValue ?? ''"
    :class="
      cn(
        'flex h-9 w-full min-w-0 rounded-md border border-input bg-card px-3 py-1.5 text-[13.5px] text-foreground transition-colors outline-none placeholder:text-muted-foreground focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring/40 disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50',
        props.class,
      )
    "
    @input="onInput"
  />
</template>
