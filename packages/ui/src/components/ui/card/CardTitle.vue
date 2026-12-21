<script setup lang="ts">
/** 卡片标题文本容器。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

const props = defineProps<{
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}>()
</script>

<template>
  <h3 data-slot="card-title" :class="cn('leading-snug font-semibold text-base', props.class)">
    <slot />
  </h3>
</template>
