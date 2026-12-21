<script setup lang="ts">
/** 表单标签组件，基于 Reka UI Label。 */
import { Label as RekaLabel, type LabelProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

/** Label 组件属性。 */
interface Props extends LabelProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
</script>

<template>
  <RekaLabel
    data-slot="label"
    v-bind="omitKeys(props, ['class'])"
    :class="
      cn(
        'flex items-center gap-2 text-[13px] leading-none font-medium text-foreground select-none peer-disabled:cursor-not-allowed peer-disabled:opacity-50',
        props.class,
      )
    "
  >
    <slot />
  </RekaLabel>
</template>
