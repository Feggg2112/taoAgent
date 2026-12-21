<script setup lang="ts">
/** 确认弹窗标题区容器。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

const props = defineProps<{
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}>()
</script>

<template>
  <div data-slot="alert-dialog-header" :class="cn('flex flex-col gap-2 text-left', props.class)">
    <slot />
  </div>
</template>
