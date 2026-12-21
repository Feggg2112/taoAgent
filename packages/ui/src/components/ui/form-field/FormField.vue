<script setup lang="ts">
/** 表单项组合组件，基于 Label 统一渲染标签、控件插槽与底部提示/错误文案。 */
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'
import { Label } from '../label'

/** FormField 组件属性。 */
interface Props {
  /** 控件上方标签文本。 */
  label?: string
  /** 关联控件 ID（可选）。 */
  forId?: string
  /** 控件下方辅助说明。 */
  hint?: string
  /** 校验错误提示文案。 */
  error?: string
  /** 是否使用紧凑间距（用于查询条件栏）。 @default false */
  compact?: boolean
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = withDefaults(defineProps<Props>(), {
  compact: false,
})
</script>

<template>
  <div
    data-slot="form-field"
    :class="cn('flex flex-col min-w-0', !props.compact && 'gap-1.5', props.class)"
  >
    <Label
      v-if="props.label"
      :for="props.forId"
      :class="props.compact ? 'mb-1.5 text-[12.5px]' : ''"
    >
      {{ props.label }}
    </Label>
    <slot />
    <p v-if="props.error" role="alert" class="m-0 text-xs text-destructive">
      {{ props.error }}
    </p>
    <p v-else-if="props.hint" class="m-0 text-xs text-muted-foreground">
      {{ props.hint }}
    </p>
  </div>
</template>
