<script setup lang="ts">
/** 模态对话框主体内容容器，内置遮罩层、焦点锁定、Esc 关闭与右上角关闭按钮。 */
import { X } from '@lucide/vue'
import {
  DialogClose,
  DialogContent,
  DialogOverlay,
  DialogPortal,
  useForwardPropsEmits,
  type DialogContentEmits,
  type DialogContentProps,
} from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn, omitKeys } from '../../../lib/utils'

interface Props extends DialogContentProps {
  /** 是否显示右上角关闭按钮。 @default true */
  showCloseButton?: boolean
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = withDefaults(defineProps<Props>(), {
  showCloseButton: true,
})
const emits = defineEmits<DialogContentEmits>()
const forwarded = useForwardPropsEmits(() => omitKeys(props, ['class', 'showCloseButton']), emits)
</script>

<template>
  <DialogPortal>
    <DialogOverlay
      data-slot="dialog-overlay"
      class="fixed inset-0 z-50 bg-[var(--as-backdrop)] backdrop-blur-[3px]"
    />
    <DialogContent
      data-slot="dialog-content"
      v-bind="forwarded"
      :class="
        cn(
          'fixed top-1/2 left-1/2 z-50 grid max-h-[88dvh] w-[var(--as-dialog-width)] -translate-x-1/2 -translate-y-1/2 gap-4 overflow-y-auto rounded-2xl border border-border bg-popover p-5 text-popover-foreground shadow-[var(--as-shadow-dialog)] outline-none animate-[tilePopIn_0.2s_var(--as-ease-out)]',
          props.class,
        )
      "
    >
      <slot />
      <DialogClose
        v-if="props.showCloseButton"
        aria-label="关闭"
        class="absolute top-4 right-4 inline-flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors cursor-pointer hover:bg-accent hover:text-accent-foreground focus-visible:ring-2 focus-visible:ring-ring/50"
      >
        <X :size="16" />
      </DialogClose>
    </DialogContent>
  </DialogPortal>
</template>
