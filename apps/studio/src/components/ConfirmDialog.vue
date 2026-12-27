<script setup lang="ts">
/** 确认弹窗，用于影响较大或不能撤销的操作。确认后不自动关闭，由调用方在成功后关闭，失败时可以留在原处重试。 */
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  Button,
} from '@agent-studio/ui'
import { LoaderCircle } from '@lucide/vue'

/** ConfirmDialog 组件属性。 */
interface Props {
  /** 标题，写成问句或动作，例如“归档这个看板？”。 */
  title: string
  /** 一两句话说明后果。 */
  description: string
  /** 逐条列出的影响，写清数量，例如“2 条分享链接将永久失效”。 */
  impacts?: string[]
  /** 确认按钮文字，写具体动作。 @default '确认' */
  confirmText?: string
  /** 取消按钮文字。 @default '取消' */
  cancelText?: string
  /** 不能撤销的操作用 `danger`。 @default 'default' */
  tone?: 'default' | 'danger'
  /** 是否正在提交。提交期间两个按钮都不可点，也不能按 Esc 关闭。 @default false */
  pending?: boolean
  /** 是否禁止确认，例如还没有勾选必选项。 @default false */
  disabled?: boolean
}

const {
  impacts = [],
  confirmText = '确认',
  cancelText = '取消',
  tone = 'default',
  pending = false,
  disabled = false,
} = defineProps<Props>()

/** 是否打开。 */
const open = defineModel<boolean>('open', { required: true })

const emit = defineEmits<{
  /** 用户点了确认。 */
  confirm: []
}>()

defineSlots<{
  /** 说明下方的补充内容，例如勾选项或提交失败的提示。 */
  default?: () => unknown
}>()

function keepWhilePending(event: Event) {
  if (pending) event.preventDefault()
}
</script>

<template>
  <AlertDialog v-model:open="open">
    <AlertDialogContent class="max-h-[86dvh] overflow-y-auto" @escape-key-down="keepWhilePending">
      <AlertDialogHeader>
        <AlertDialogTitle>{{ title }}</AlertDialogTitle>
        <AlertDialogDescription>{{ description }}</AlertDialogDescription>
      </AlertDialogHeader>
      <ul
        v-if="impacts.length"
        class="m-0 flex list-disc flex-col gap-1 rounded-[10px] border border-border bg-secondary py-2.5 pr-3 pl-[26px] text-[12.5px]"
      >
        <li v-for="impact in impacts" :key="impact">{{ impact }}</li>
      </ul>
      <slot />
      <AlertDialogFooter>
        <AlertDialogCancel :disabled="pending">{{ cancelText }}</AlertDialogCancel>
        <Button
          :variant="tone === 'danger' ? 'destructive' : 'default'"
          :disabled="pending || disabled"
          :aria-busy="pending"
          @click="emit('confirm')"
        >
          <LoaderCircle v-if="pending" :size="14" class="animate-spin" aria-hidden="true" />
          {{ confirmText }}
        </Button>
      </AlertDialogFooter>
    </AlertDialogContent>
  </AlertDialog>
</template>
