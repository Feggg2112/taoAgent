<script setup lang="ts">
/** 分页按钮列表容器。 */
import { PaginationList, type PaginationListProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends PaginationListProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
</script>

<template>
  <PaginationList
    v-slot="slotProps"
    data-slot="pagination-content"
    v-bind="omitKeys(props, ['class'])"
    :class="cn('flex flex-row items-center gap-1.5', props.class)"
  >
    <slot v-bind="slotProps" />
  </PaginationList>
</template>
