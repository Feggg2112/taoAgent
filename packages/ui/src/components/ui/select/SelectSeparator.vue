<script setup lang="ts">
/** 下拉选项分割线。 */
import { SelectSeparator, type SelectSeparatorProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends SelectSeparatorProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
</script>

<template>
  <SelectSeparator
    data-slot="select-separator"
    v-bind="omitKeys(props, ['class'])"
    :class="cn('-mx-1 my-1 h-px bg-border', props.class)"
  />
</template>
