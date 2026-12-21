<script setup lang="ts">
/** 下拉选项浮层容器，通过 Portal 挂载并自动继承根节点全局主题。 */
import { ChevronDown, ChevronUp } from '@lucide/vue'
import {
  SelectContent,
  SelectPortal,
  SelectScrollDownButton,
  SelectScrollUpButton,
  SelectViewport,
  useForwardPropsEmits,
  type SelectContentEmits,
  type SelectContentProps,
} from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

defineOptions({ inheritAttrs: false })

/** SelectContent 组件属性。 */
interface Props extends SelectContentProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = withDefaults(defineProps<Props>(), {
  position: 'popper',
  sideOffset: 5,
})
const emits = defineEmits<SelectContentEmits>()
const forwarded = useForwardPropsEmits(() => omitKeys(props, ['class']), emits)
</script>

<template>
  <SelectPortal>
    <SelectContent
      data-slot="select-content"
      v-bind="{ ...$attrs, ...forwarded }"
      :class="
        cn(
          'relative z-50 max-h-(--reka-select-content-available-height) min-w-[8rem] overflow-hidden rounded-xl border border-border bg-popover text-popover-foreground shadow-[var(--as-shadow-popover)] origin-(--reka-select-content-transform-origin)',
          props.position === 'popper' &&
            'min-w-[var(--reka-select-trigger-width)] max-w-[min(92vw,28rem)]',
          props.class,
        )
      "
    >
      <SelectScrollUpButton class="flex items-center justify-center py-1 text-muted-foreground">
        <ChevronUp :size="14" />
      </SelectScrollUpButton>
      <SelectViewport class="p-1.5">
        <slot />
      </SelectViewport>
      <SelectScrollDownButton class="flex items-center justify-center py-1 text-muted-foreground">
        <ChevronDown :size="14" />
      </SelectScrollDownButton>
    </SelectContent>
  </SelectPortal>
</template>
