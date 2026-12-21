<script setup lang="ts">
/** 表格文件拖拽/点击上传区组件，支持 `.xlsx` 与 `.csv`。 */
import { Table, Upload } from '@lucide/vue'
import { ref } from 'vue'
import type { DropState } from '@/stores/workspace'

/** FileDropzone 组件属性。 */
interface Props {
  /** 当前文件加载状态。 */
  state: DropState
  /** 已选文件名（空字符串显示默认引导文案）。 */
  fileName: string
  /** 副文案提示（如行列统计或错误信息）。 */
  hint: string
}

const props = defineProps<Props>()
const emit = defineEmits<{
  /** 用户通过点击或拖拽选定文件后触发。 */
  select: [file: File]
}>()

const inputEl = ref<HTMLInputElement | null>(null)
const dragging = ref(false)

/** 主动唤起系统文件选择框。 */
function openPicker() {
  inputEl.value?.click()
}

function onChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (file) emit('select', file)
  // 清空 value 以保证重复选择同一文件仍能触发 change 事件
  input.value = ''
}

function onDragOver(event: DragEvent) {
  event.preventDefault()
  dragging.value = true
}

function onDragLeave() {
  dragging.value = false
}

function onDrop(event: DragEvent) {
  event.preventDefault()
  dragging.value = false
  const file = event.dataTransfer?.files?.[0]
  if (file) emit('select', file)
}

/** 暴露给父组件，用于从空状态按钮触发文件选择。 */
defineExpose({ openPicker })
</script>

<template>
  <div>
    <input
      id="file"
      ref="inputEl"
      hidden
      type="file"
      accept=".xlsx,.csv"
      autocomplete="off"
      @change="onChange"
    />
    <button
      id="drop"
      type="button"
      class="grid w-full justify-items-center gap-1 rounded-xl border border-dashed px-2 py-3.5 text-primary font-[inherit] cursor-pointer whitespace-normal transition-colors focus-visible:ring-2 focus-visible:ring-ring/50 max-[800px]:py-2"
      :class="
        dragging
          ? 'border-solid border-primary bg-accent'
          : 'border-[var(--as-upload-border)] bg-[var(--as-upload-bg)] hover:border-solid hover:border-primary hover:bg-accent'
      "
      @click="openPicker"
      @dragenter.prevent="dragging = true"
      @dragover="onDragOver"
      @dragleave="onDragLeave"
      @drop="onDrop"
    >
      <span
        id="filename"
        class="flex items-center justify-center gap-2 text-[13px] font-semibold break-words"
      >
        <Upload v-if="props.state === 'idle'" :size="16" />
        <Table v-else :size="16" />
        <span>{{ props.fileName || '点击上传或拖入表格' }}</span>
      </span>
      <small id="hint" class="text-xs text-muted-foreground">
        {{ dragging ? '松开即可上传' : props.hint }}
      </small>
    </button>
  </div>
</template>
