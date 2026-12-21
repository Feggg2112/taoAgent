<script setup lang="ts">
/** 预览面板顶部操作栏，提供撤销、恢复默认样式与进入正式展示模式入口。 */
import { Button } from '@agent-studio/ui'
import { Check, LayoutGrid, RotateCcw, Undo2 } from '@lucide/vue'

/** PreviewToolbar 组件属性。 */
interface Props {
  /** 撤销栈非空且非请求中时为 true。 */
  canUndo: boolean
  /** 已有页面规范且非请求中时为 true。 */
  canOperate: boolean
}

const props = defineProps<Props>()
const emit = defineEmits<{
  /** 点击“撤销”时触发。 */
  undo: []
  /** 点击“恢复默认样式”时触发。 */
  restore: []
  /** 点击“确认”进入正式展示模式时触发。 */
  confirm: []
}>()
</script>

<template>
  <div
    class="flex items-center justify-between gap-2 border-b border-border px-5 py-3.5 max-[970px]:flex-wrap max-[970px]:gap-1.5 max-[970px]:p-2.5"
    role="toolbar"
    aria-label="预览操作"
  >
    <b class="flex items-center gap-2 text-[15px] font-semibold text-foreground">
      <LayoutGrid :size="16" class="text-primary max-[820px]:hidden" />
      <span>页面预览</span>
    </b>
    <div class="flex items-center gap-1.5">
      <Button id="undo" variant="ghost" size="sm" :disabled="!props.canUndo" @click="emit('undo')">
        <Undo2 :size="15" class="max-[820px]:hidden" />
        <span>撤销</span>
      </Button>
      <Button
        id="restore"
        variant="ghost"
        size="sm"
        :disabled="!props.canOperate"
        @click="emit('restore')"
      >
        <RotateCcw :size="15" class="max-[820px]:hidden" />
        <span>恢复默认样式</span>
      </Button>
      <Button
        id="confirm"
        variant="default"
        size="sm"
        :disabled="!props.canOperate"
        @click="emit('confirm')"
      >
        <Check :size="15" class="max-[820px]:hidden" />
        <span>确认</span>
      </Button>
    </div>
  </div>
</template>
