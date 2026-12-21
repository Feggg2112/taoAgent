<script setup lang="ts">
/** 表格表头单元格组件，默认引用主题表头背景令牌。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

const props = defineProps<{
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}>()
</script>

<template>
  <th
    data-slot="table-head"
    scope="col"
    :class="
      cn(
        'h-[42px] px-3.5 text-left align-middle font-semibold whitespace-nowrap bg-[var(--as-table-head-bg)] text-foreground',
        props.class,
      )
    "
  >
    <slot />
  </th>
</template>
