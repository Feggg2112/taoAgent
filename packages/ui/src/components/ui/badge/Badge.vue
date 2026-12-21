<script setup lang="ts">
/** 通用徽章/标签组件，遵循 shadcn-vue 语义变体。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'
import { badgeVariants, type BadgeVariants } from './index'

/** Badge 组件属性。 */
interface Props {
  /** 徽章样式变体。 @default 'default' */
  variant?: BadgeVariants['variant']
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
</script>

<template>
  <span data-slot="badge" :class="cn(badgeVariants({ variant: props.variant }), props.class)">
    <slot />
  </span>
</template>
