<script setup lang="ts">
/** 卡片底部操作区容器。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

const props = defineProps<{
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}>()
</script>

<template>
  <div
    data-slot="card-footer"
    :class="
      cn('flex items-center justify-end gap-2 px-5 pt-3 pb-5 border-t border-border', props.class)
    "
  >
    <slot />
  </div>
</template>
