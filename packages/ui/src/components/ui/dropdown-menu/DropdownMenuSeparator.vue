<script setup lang="ts">
/** 下拉菜单分割线。 */
import { DropdownMenuSeparator, type DropdownMenuSeparatorProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends DropdownMenuSeparatorProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
</script>

<template>
  <DropdownMenuSeparator
    data-slot="dropdown-menu-separator"
    v-bind="omitKeys(props, ['class'])"
    :class="cn('-mx-1.5 my-1.5 h-px bg-border', props.class)"
  />
</template>
