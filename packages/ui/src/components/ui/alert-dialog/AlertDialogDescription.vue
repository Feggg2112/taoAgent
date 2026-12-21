<script setup lang="ts">
/** 确认弹窗说明文案组件。 */
import { AlertDialogDescription, type AlertDialogDescriptionProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends AlertDialogDescriptionProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
</script>

<template>
  <AlertDialogDescription
    data-slot="alert-dialog-description"
    v-bind="omitKeys(props, ['class'])"
    :class="cn('m-0 text-sm text-muted-foreground break-words', props.class)"
  >
    <slot />
  </AlertDialogDescription>
</template>
