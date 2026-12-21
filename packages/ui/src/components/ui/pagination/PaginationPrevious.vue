<script setup lang="ts">
/** 分页上一页按钮。 */
import { ChevronLeft } from '@lucide/vue'
import { PaginationPrev, useForwardProps, type PaginationPrevProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'
import { buttonVariants } from '../button'

interface Props extends PaginationPrevProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
const forwarded = useForwardProps(() => omitKeys(props, ['class']))
</script>

<template>
  <PaginationPrev
    data-slot="pagination-previous"
    v-bind="forwarded"
    aria-label="上一页"
    :class="cn(buttonVariants({ variant: 'outline', size: 'sm' }), 'gap-1 px-2', props.class)"
  >
    <slot>
      <ChevronLeft :size="15" />
    </slot>
  </PaginationPrev>
</template>
