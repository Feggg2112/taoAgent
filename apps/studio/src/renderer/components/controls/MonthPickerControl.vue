<script setup lang="ts">
/**
 * 月份/时间范围筛选控件（供 `filter_bar` 的 `month` 控件使用）。
 *
 * 支持常用相对月份预设（默认、本月、上月、上上月、近 3 个月、近 6 个月）
 * 与指定自然月选择（写入 `AbsoluteWindow`）。
 */

import { Calendar, X } from '@lucide/vue'
import { computed } from 'vue'
import type { TimeVariable, TimeWindow } from '@/protocol'

/** MonthPickerControl 组件属性。 */
interface Props {
  /** 绑定的时间变量定义。 */
  variable: TimeVariable
  /** 当前时间范围取值。 */
  modelValue: TimeWindow | null
  /** 可选显示标签，省略时取变量名。 */
  label?: string | null
}

const props = defineProps<Props>()

const emit = defineEmits<{
  /** 选择新时间范围时触发，恢复计划默认时传 `null`。 */
  'update:modelValue': [value: TimeWindow | null]
}>()

interface PresetOption {
  key: string
  label: string
  window: TimeWindow | null
}

const PRESETS: PresetOption[] = [
  { key: 'default', label: '默认时段', window: null },
  { key: 'this_month', label: '本月', window: { unit: 'month', offset: 0, length: 1 } },
  { key: 'last_month', label: '上月', window: { unit: 'month', offset: -1, length: 1 } },
  { key: 'prev2_month', label: '上上月', window: { unit: 'month', offset: -2, length: 1 } },
  { key: 'last_3m', label: '近 3 个月', window: { unit: 'month', offset: 0, length: 3 } },
  { key: 'last_6m', label: '近 6 个月', window: { unit: 'month', offset: 0, length: 6 } },
]

const displayLabel = computed(() => props.label || props.variable.label)

/** 当前若是指定自然月，提取 `YYYY-MM` 用于原生月份选择器同步。 */
const absoluteMonth = computed(() => {
  const win = props.modelValue
  if (!win || !('at' in win) || win.unit !== 'month') return ''
  return /^\d{4}-\d{2}$/.test(win.at) ? win.at : ''
})

/** 当前匹配的预设键。 */
const activePresetKey = computed(() => {
  const win = props.modelValue
  if (!win) return 'default'
  if ('at' in win) return 'custom'
  const found = PRESETS.find(
    (p) =>
      p.window &&
      'offset' in p.window &&
      p.window.unit === win.unit &&
      p.window.offset === win.offset &&
      p.window.length === win.length,
  )
  return found?.key ?? 'custom'
})

function onPresetChange(event: Event): void {
  const key = (event.target as HTMLSelectElement).value
  const found = PRESETS.find((p) => p.key === key)
  if (!found) return
  emit('update:modelValue', found.window ? { ...found.window } : null)
}

function onMonthInput(event: Event): void {
  const raw = (event.target as HTMLInputElement).value.trim()
  if (!raw) {
    emit('update:modelValue', null)
    return
  }
  emit('update:modelValue', { unit: 'month', at: raw, length: 1 })
}

function clearMonth(): void {
  emit('update:modelValue', null)
}
</script>

<template>
  <div class="flex min-w-[200px] flex-col gap-1">
    <span class="text-[11.5px] font-medium text-muted-foreground">{{ displayLabel }}</span>
    <div class="flex flex-wrap items-center gap-1.5">
      <div class="relative flex items-center">
        <Calendar
          :size="13"
          class="pointer-events-none absolute left-2.5 text-muted-foreground"
          aria-hidden="true"
        />
        <select
          :aria-label="`${displayLabel}快捷时段`"
          :value="activePresetKey"
          data-testid="month-preset-select"
          class="h-8.5 rounded-lg border border-input bg-card pr-2.5 pl-7.5 text-[12.5px] text-foreground outline-none focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring"
          @change="onPresetChange"
        >
          <option v-for="preset in PRESETS" :key="preset.key" :value="preset.key">
            {{ preset.label }}
          </option>
          <option v-if="activePresetKey === 'custom'" value="custom" disabled>
            指定月份
          </option>
        </select>
      </div>
      <input
        type="month"
        :aria-label="`${displayLabel}指定月份`"
        :value="absoluteMonth"
        data-testid="month-native-input"
        class="h-8.5 rounded-lg border border-input bg-card px-2 text-[12.5px] text-foreground outline-none focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring"
        @input="onMonthInput"
      />
      <button
        v-if="modelValue"
        type="button"
        aria-label="重置月份"
        class="inline-flex size-7 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-primary"
        @click="clearMonth"
      >
        <X :size="13" aria-hidden="true" />
      </button>
    </div>
  </div>
</template>
