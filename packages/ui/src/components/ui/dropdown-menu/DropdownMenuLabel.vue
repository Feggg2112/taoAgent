<script setup lang="ts">
/** 下拉菜单分组标题。 */
import { DropdownMenuLabel, type DropdownMenuLabelProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends DropdownMenuLabelProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
</script>

<template>
  <DropdownMenuLabel
    data-slot="dropdown-menu-label"
    v-bind="omitKeys(props, ['class'])"
    :class="cn('px-2.5 py-1.5 text-[11.5px] font-semibold text-muted-foreground', props.class)"
  >
    <slot />
  </DropdownMenuLabel>
</template>
