<script setup lang="ts">
/** 确认弹窗取消按钮，自动使用 outline 变体。 */
import { AlertDialogCancel, type AlertDialogCancelProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'
import { buttonVariants } from '../button'

interface Props extends AlertDialogCancelProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
</script>

<template>
  <AlertDialogCancel
    data-slot="alert-dialog-cancel"
    v-bind="omitKeys(props, ['class'])"
    :class="cn(buttonVariants({ variant: 'outline' }), props.class)"
  >
    <slot />
  </AlertDialogCancel>
</template>
