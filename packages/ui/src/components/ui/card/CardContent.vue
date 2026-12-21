<script setup lang="ts">
/** 卡片主体内容容器。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

const props = defineProps<{
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}>()
</script>

<template>
  <div data-slot="card-content" :class="cn('px-5 pb-5', props.class)">
    <slot />
  </div>
</template>
