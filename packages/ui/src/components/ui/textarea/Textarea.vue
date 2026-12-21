<script setup lang="ts">
/** 多行文本域组件，bare 变体用于无边框对话输入卡片内部。 */
import type { HTMLAttributes } from 'vue'
import { ref } from 'vue'
import { cn } from '../../../lib/utils'

/** Textarea 组件属性。 */
interface Props {
  /** 文本域内容。 */
  modelValue?: string
  /** 外观变体：default 带边框，bare 透明无边框融入父容器。 @default 'default' */
  variant?: 'default' | 'bare'
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = withDefaults(defineProps<Props>(), {
  variant: 'default',
})

const emit = defineEmits<{
  /** 输入内容变化时触发。 */
  'update:modelValue': [value: string]
}>()

const el = ref<HTMLTextAreaElement | null>(null)

function onInput(event: Event) {
  emit('update:modelValue', (event.target as HTMLTextAreaElement).value)
}

/** 暴露底层 textarea DOM 引用，供父组件执行聚焦或光标处插入。 */
defineExpose({ el })
</script>

<template>
  <textarea
    ref="el"
    data-slot="textarea"
    :value="props.modelValue ?? ''"
    :class="
      cn(
        'flex w-full min-w-0 resize-y bg-card text-foreground font-[inherit] transition-colors placeholder:text-muted-foreground disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50',
        props.variant === 'bare'
          ? 'min-h-[48px] max-h-[32dvh] border-0 bg-transparent p-0 text-sm outline-none focus-visible:outline-none'
          : 'min-h-20 rounded-md border border-input px-3 py-2 text-[13.5px] outline-none focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring/40',
        props.class,
      )
    "
    @input="onInput"
  />
</template>
