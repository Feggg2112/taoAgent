<script setup lang="ts">
/** 通用分页导航根组件，基于 Reka UI PaginationRoot（不含业务统计文案）。 */
import {
  PaginationRoot,
  useForwardPropsEmits,
  type PaginationRootEmits,
  type PaginationRootProps,
} from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends PaginationRootProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
const emits = defineEmits<PaginationRootEmits>()
const forwarded = useForwardPropsEmits(() => omitKeys(props, ['class']), emits)
</script>

<template>
  <PaginationRoot
    v-slot="slotProps"
    data-slot="pagination"
    v-bind="forwarded"
    :class="cn('flex items-center justify-center', props.class)"
  >
    <slot v-bind="slotProps" />
  </PaginationRoot>
</template>
