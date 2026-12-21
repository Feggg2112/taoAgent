<script setup lang="ts">
/** 分页省略号指示器。 */
import { MoreHorizontal } from '@lucide/vue'
import { PaginationEllipsis, type PaginationEllipsisProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends PaginationEllipsisProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
</script>

<template>
  <PaginationEllipsis
    data-slot="pagination-ellipsis"
    v-bind="omitKeys(props, ['class'])"
    :class="cn('flex size-7.5 items-center justify-center text-muted-foreground', props.class)"
  >
    <slot>
      <MoreHorizontal :size="15" />
      <span class="sr-only">更多页码</span>
    </slot>
  </PaginationEllipsis>
</template>
