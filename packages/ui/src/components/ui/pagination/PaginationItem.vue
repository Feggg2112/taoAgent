<script setup lang="ts">
/** 分页页码单项按钮，当前页使用 primary 高亮且不降低透明度。 */
import { PaginationListItem, type PaginationListItemProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'
import { buttonVariants } from '../button'

interface Props extends PaginationListItemProps {
  /** 是否为当前激活页。 @default false */
  isActive?: boolean
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = withDefaults(defineProps<Props>(), {
  isActive: false,
})
</script>

<template>
  <PaginationListItem
    data-slot="pagination-item"
    v-bind="omitKeys(props, ['class', 'isActive'])"
    :aria-current="props.isActive ? 'page' : undefined"
    :class="
      cn(
        buttonVariants({
          variant: props.isActive ? 'default' : 'outline',
          size: 'sm',
        }),
        'min-w-7.5 px-2 tabular-nums',
        props.isActive && 'disabled:opacity-100',
        props.class,
      )
    "
  >
    <slot>{{ props.value }}</slot>
  </PaginationListItem>
</template>
