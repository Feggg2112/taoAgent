<script setup lang="ts">
/** 模态对话框标题组件。 */
import { DialogTitle, type DialogTitleProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends DialogTitleProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
</script>

<template>
  <DialogTitle
    data-slot="dialog-title"
    v-bind="omitKeys(props, ['class'])"
    :class="cn('m-0 text-lg leading-none font-bold text-foreground', props.class)"
  >
    <slot />
  </DialogTitle>
</template>
