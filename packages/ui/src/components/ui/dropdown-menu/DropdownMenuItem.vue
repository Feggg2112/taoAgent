<script setup lang="ts">
/** 下拉菜单单项组件，支持 default 与 destructive 变体。 */
import { DropdownMenuItem, useForwardProps, type DropdownMenuItemProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends DropdownMenuItemProps {
  /** 视觉变体。 @default 'default' */
  variant?: 'default' | 'destructive'
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = withDefaults(defineProps<Props>(), {
  variant: 'default',
})
const forwarded = useForwardProps(() => omitKeys(props, ['class', 'variant']))
</script>

<template>
  <DropdownMenuItem
    data-slot="dropdown-menu-item"
    v-bind="forwarded"
    :class="
      cn(
        'relative flex w-full cursor-pointer select-none items-center gap-2 rounded-lg px-2.5 py-1.5 text-[13px] outline-none transition-colors data-[disabled]:pointer-events-none data-[disabled]:opacity-50',
        props.variant === 'destructive'
          ? 'text-destructive data-[highlighted]:bg-[var(--as-danger-soft-bg)] data-[highlighted]:text-[var(--as-danger-soft-ink)]'
          : 'text-popover-foreground data-[highlighted]:bg-accent data-[highlighted]:text-accent-foreground',
        props.class,
      )
    "
  >
    <slot />
  </DropdownMenuItem>
</template>
