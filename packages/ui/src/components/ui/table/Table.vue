<script setup lang="ts">
/** 通用数据表格容器组件，采用等宽数字并支持横向局部滚动。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

const props = defineProps<{
  /** 追加到 table 元素的自定义类名。 */
  class?: HTMLAttributes['class']
}>()
</script>

<template>
  <table
    data-slot="table"
    :class="cn('w-full border-collapse text-[13px] tabular-nums text-left', props.class)"
  >
    <slot />
  </table>
</template>
