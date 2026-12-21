<script setup lang="ts">
/** 表格说明文案组件。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

const props = defineProps<{
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}>()
</script>

<template>
  <caption
    data-slot="table-caption"
    :class="cn('mt-3 text-[13px] text-muted-foreground', props.class)"
  >
    <slot />
  </caption>
</template>
