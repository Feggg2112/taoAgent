<script setup lang="ts">
/** 下拉菜单浮层内容容器，通过 Portal 挂载并自动继承全局主题。 */
import {
  DropdownMenuContent,
  DropdownMenuPortal,
  useForwardPropsEmits,
  type DropdownMenuContentEmits,
  type DropdownMenuContentProps,
} from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends DropdownMenuContentProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = withDefaults(defineProps<Props>(), {
  sideOffset: 6,
  align: 'end',
})
const emits = defineEmits<DropdownMenuContentEmits>()
const forwarded = useForwardPropsEmits(() => omitKeys(props, ['class']), emits)
</script>

<template>
  <DropdownMenuPortal>
    <DropdownMenuContent
      data-slot="dropdown-menu-content"
      v-bind="forwarded"
      :class="
        cn(
          'z-80 min-w-[210px] overflow-hidden rounded-[13px] border border-border bg-popover p-1.5 text-popover-foreground shadow-[var(--as-shadow-popover)] origin-(--reka-dropdown-menu-content-transform-origin) animate-[popDown_0.17s_var(--as-ease-out)]',
          props.class,
        )
      "
    >
      <slot />
    </DropdownMenuContent>
  </DropdownMenuPortal>
</template>
