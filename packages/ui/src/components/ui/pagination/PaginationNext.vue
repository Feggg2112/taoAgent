<script setup lang="ts">
/** 分页下一页按钮。 */
import { ChevronRight } from '@lucide/vue'
import { PaginationNext, useForwardProps, type PaginationNextProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'
import { buttonVariants } from '../button'

interface Props extends PaginationNextProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
const forwarded = useForwardProps(() => omitKeys(props, ['class']))
</script>

<template>
  <PaginationNext
    data-slot="pagination-next"
    v-bind="forwarded"
    aria-label="下一页"
    :class="cn(buttonVariants({ variant: 'outline', size: 'sm' }), 'gap-1 px-2', props.class)"
  >
    <slot>
      <ChevronRight :size="15" />
    </slot>
  </PaginationNext>
</template>
