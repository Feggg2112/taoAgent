<script setup lang="ts">
/** 状态徽标。颜色之外一定有文字，不单靠颜色区分。 */
import type { Component } from 'vue'

/** StatusBadge 组件属性。 */
interface Props {
  /**
   * 状态语义：`ok` 通过、`warn` 等待处理、`danger` 失败、`info` 提示、
   * `primary` 强调、`neutral` 普通。
   * @default 'neutral'
   */
  tone?: 'ok' | 'warn' | 'danger' | 'info' | 'primary' | 'neutral'
  /** 文字前的图标，与 `pulse` 二选一。 */
  icon?: Component
  /** 是否显示呼吸圆点，表示正在进行。 @default false */
  pulse?: boolean
}

const { tone = 'neutral', pulse = false } = defineProps<Props>()

defineSlots<{
  /** 徽标文字。 */
  default: () => unknown
}>()

const TONES: Record<NonNullable<Props['tone']>, string> = {
  ok: 'border-ok-line bg-ok text-ok-ink',
  warn: 'border-warn-line bg-warn text-warn-ink',
  danger: 'border-danger-line bg-danger text-danger-ink',
  info: 'border-info-line bg-info text-info-ink',
  primary: 'border-primary/25 bg-accent text-primary',
  neutral: 'border-border bg-secondary text-muted-foreground',
}
</script>

<template>
  <span
    class="inline-flex w-fit shrink-0 items-center gap-[5px] rounded-full border px-2 py-0.5 text-[11.5px] leading-[1.45] font-[550] whitespace-nowrap"
    :class="TONES[tone]"
  >
    <i
      v-if="pulse"
      aria-hidden="true"
      class="size-[7px] animate-[livePulse_1.6s_ease-in-out_infinite] rounded-full bg-current"
    />
    <component :is="icon" v-else-if="icon" :size="13" :stroke-width="1.8" aria-hidden="true" />
    <slot />
  </span>
</template>
