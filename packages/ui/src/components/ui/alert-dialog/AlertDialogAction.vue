<script setup lang="ts">
/** 确认弹窗主操作按钮，默认使用 default 变体，可传入 destructive。 */
import { AlertDialogAction, type AlertDialogActionProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'
import { buttonVariants, type ButtonVariants } from '../button'

interface Props extends AlertDialogActionProps {
  /** 按钮视觉变体。 @default 'default' */
  variant?: ButtonVariants['variant']
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = withDefaults(defineProps<Props>(), {
  variant: 'default',
})
</script>

<template>
  <AlertDialogAction
    data-slot="alert-dialog-action"
    v-bind="omitKeys(props, ['class', 'variant'])"
    :class="cn(buttonVariants({ variant: props.variant }), props.class)"
  >
    <slot />
  </AlertDialogAction>
</template>
