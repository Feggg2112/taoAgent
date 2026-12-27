<script setup lang="ts">
/**
 * 防抖检索输入控件（供 `search_box` 与 `filter_bar` 的 `search` 控件复用）。
 *
 * 输入时按防抖延迟更新绑定变量，回车立即生效，外部重置变量时自动同步清空输入框。
 */

import { Input } from '@agent-studio/ui'
import { Search, X } from '@lucide/vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { SearchVariable } from '@/protocol'

/** SearchInputControl 组件属性。 */
interface Props {
  /** 绑定的检索变量定义。 */
  variable: SearchVariable
  /** 当前变量值。 */
  modelValue: string | null
  /** 可选显示标签，省略时取变量名。 */
  label?: string | null
  /** 占位提示语。 */
  placeholder?: string | null
  /** 防抖毫秒数。 @default 300 */
  debounceMs?: number
}

const props = withDefaults(defineProps<Props>(), {
  debounceMs: 300,
})

const emit = defineEmits<{
  /** 防抖后提交的新检索词，空白时为 `null`。 */
  'update:modelValue': [value: string | null]
}>()

const draft = ref<string>(props.modelValue ?? '')
let timer: ReturnType<typeof setTimeout> | null = null

function clearTimer(): void {
  if (timer !== null) {
    clearTimeout(timer)
    timer = null
  }
}

// 外部执行 reset_variables 等动作时同步输入框内容
watch(
  () => props.modelValue,
  (next) => {
    const normalized = next ?? ''
    if (normalized !== draft.value) {
      clearTimer()
      draft.value = normalized
    }
  },
)

function commit(raw: string): void {
  clearTimer()
  const trimmed = raw.trim()
  emit('update:modelValue', trimmed || null)
}

function onInput(value: string): void {
  draft.value = value
  clearTimer()
  timer = setTimeout(() => {
    const trimmed = value.trim()
    emit('update:modelValue', trimmed || null)
  }, props.debounceMs)
}

function onClear(): void {
  draft.value = ''
  commit('')
}

onBeforeUnmount(() => {
  clearTimer()
})

const displayLabel = computed(() => props.label || props.variable.label)
const resolvedPlaceholder = computed(() => props.placeholder || `搜索${displayLabel.value}…`)
</script>

<template>
  <div class="flex min-w-[180px] flex-col gap-1">
    <span class="text-[11.5px] font-medium text-muted-foreground">{{ displayLabel }}</span>
    <div class="relative flex items-center">
      <Search
        :size="14"
        class="pointer-events-none absolute left-2.5 text-muted-foreground"
        aria-hidden="true"
      />
      <Input
        :model-value="draft"
        type="text"
        :placeholder="resolvedPlaceholder"
        class="h-8.5 pr-7 pl-8 text-[12.5px]"
        data-testid="search-box-input"
        @update:model-value="onInput"
        @keydown.enter="commit(draft)"
      />
      <button
        v-if="draft"
        type="button"
        aria-label="清空检索词"
        data-testid="search-box-clear"
        class="absolute right-1.5 inline-flex size-6 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-primary"
        @click="onClear"
      >
        <X :size="13" aria-hidden="true" />
      </button>
    </div>
  </div>
</template>
