<script setup lang="ts">
/** 模态对话框描述文本组件。 */
import { DialogDescription, type DialogDescriptionProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends DialogDescriptionProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
</script>

<template>
  <DialogDescription
    data-slot="dialog-description"
    v-bind="omitKeys(props, ['class'])"
    :class="cn('m-0 text-[13px] text-muted-foreground', props.class)"
  >
    <slot />
  </DialogDescription>
</template>
