<script setup lang="ts">
/** 确认弹窗标题组件。 */
import { AlertDialogTitle, type AlertDialogTitleProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends AlertDialogTitleProps {
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()
</script>

<template>
  <AlertDialogTitle
    data-slot="alert-dialog-title"
    v-bind="omitKeys(props, ['class'])"
    :class="cn('m-0 text-[17px] font-bold text-foreground', props.class)"
  >
    <slot />
  </AlertDialogTitle>
</template>
