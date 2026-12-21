<script setup lang="ts">
/** 通用卡片容器组件，支持语义标签定制。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

/** Card 组件属性。 */
interface Props {
  /** 渲染的 HTML 标签名。 @default 'div' */
  as?: string
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = withDefaults(defineProps<Props>(), {
  as: 'div',
})
</script>

<template>
  <component
    :is="props.as"
    data-slot="card"
    :class="
      cn(
        'bg-card text-card-foreground flex flex-col rounded-2xl border border-border shadow-[var(--as-shadow-panel)] transition-colors',
        props.class,
      )
    "
  >
    <slot />
  </component>
</template>
