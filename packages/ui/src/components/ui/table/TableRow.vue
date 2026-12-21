<script setup lang="ts">
/** 表格行容器，内置全局主题悬停态。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

const props = defineProps<{
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}>()
</script>

<template>
  <tr
    data-slot="table-row"
    :class="
      cn('border-b border-border transition-colors hover:bg-[var(--as-table-hover)]', props.class)
    "
  >
    <slot />
  </tr>
</template>
