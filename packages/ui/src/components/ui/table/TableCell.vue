<script setup lang="ts">
/** 表格数据单元格组件，行高由 --as-row-height 控制。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

const props = defineProps<{
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}>()
</script>

<template>
  <td
    data-slot="table-cell"
    :class="cn('h-[var(--as-row-height,42px)] px-3.5 align-middle whitespace-nowrap', props.class)"
  >
    <slot />
  </td>
</template>
