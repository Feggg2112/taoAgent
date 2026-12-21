<script setup lang="ts">
/** 模态对话框标题区容器。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

const props = defineProps<{
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}>()
</script>

<template>
  <div data-slot="dialog-header" :class="cn('flex flex-col gap-1.5 pr-6 text-left', props.class)">
    <slot />
  </div>
</template>
