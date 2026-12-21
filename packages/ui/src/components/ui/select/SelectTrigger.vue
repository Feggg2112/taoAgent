<script setup lang="ts">
/** 下拉选择触发按钮组件，支持 default 与 sm 尺寸。 */
import { ChevronDown } from '@lucide/vue'
import { SelectIcon, SelectTrigger, useForwardProps, type SelectTriggerProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

/** SelectTrigger 组件属性。 */
interface Props extends SelectTriggerProps {
  /** 尺寸规格。 @default 'default' */
  size?: 'default' | 'sm'
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = withDefaults(defineProps<Props>(), {
  size: 'default',
})
const forwarded = useForwardProps(() => omitKeys(props, ['class', 'size']))
</script>

<template>
  <SelectTrigger
    data-slot="select-trigger"
    v-bind="forwarded"
    :class="
      cn(
        'flex w-full min-w-0 items-center justify-between gap-2 rounded-md border border-input bg-card text-foreground whitespace-nowrap transition-colors outline-none cursor-pointer data-[placeholder]:text-muted-foreground hover:border-primary/50 focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring/40 disabled:cursor-not-allowed disabled:opacity-50 [&>span]:truncate',
        props.size === 'sm' ? 'h-8 px-2.5 text-[12.5px]' : 'h-9 px-3 text-[13.5px]',
        props.class,
      )
    "
  >
    <slot />
    <SelectIcon as-child>
      <ChevronDown :size="15" class="shrink-0 text-muted-foreground" />
    </SelectIcon>
  </SelectTrigger>
</template>
