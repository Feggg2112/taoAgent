<script setup lang="ts">
/** 基于 Reka UI 的复选框组件，右侧默认插槽作为可点击标签文本。 */
import { Check } from '@lucide/vue'
import { CheckboxIndicator, CheckboxRoot } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'

/** Checkbox 组件属性。 */
interface Props {
  /** 选中状态。 @default false */
  modelValue?: boolean
  /** 是否禁用。 @default false */
  disabled?: boolean
  /** 控件关联 ID。 */
  id?: string
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = withDefaults(defineProps<Props>(), {
  modelValue: false,
  disabled: false,
})

const emit = defineEmits<{
  /** 勾选状态变更时触发，将不确定态收敛为布尔值。 */
  'update:modelValue': [value: boolean]
}>()

function onUpdate(val: boolean | 'indeterminate') {
  emit('update:modelValue', val === true)
}
</script>

<template>
  <label
    data-slot="checkbox-field"
    :class="
      cn(
        'inline-flex items-center gap-2 text-[13px] font-medium text-foreground cursor-pointer select-none',
        props.disabled && 'opacity-50 cursor-not-allowed',
        props.class,
      )
    "
  >
    <CheckboxRoot
      :id="props.id"
      data-slot="checkbox"
      :model-value="props.modelValue"
      :disabled="props.disabled"
      class="inline-flex size-4 shrink-0 items-center justify-center rounded-[4px] border border-input bg-card text-primary-foreground shadow-xs transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring/50 data-[state=checked]:border-primary data-[state=checked]:bg-primary"
      @update:model-value="onUpdate"
    >
      <CheckboxIndicator class="flex items-center justify-center text-current">
        <Check :size="12" :stroke-width="2.5" />
      </CheckboxIndicator>
    </CheckboxRoot>
    <slot />
  </label>
</template>
