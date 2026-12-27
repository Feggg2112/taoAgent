<script setup lang="ts">
/** 页面内的提示条，用来说明限制、风险或当前状态。短暂的操作结果用 `showToast`。 */
import { CircleAlert, CircleCheck, Info, TriangleAlert } from '@lucide/vue'

/** NoticeBar 组件属性。 */
interface Props {
  /** 语气。`warn` 和 `danger` 会立即播报给读屏软件。 @default 'info' */
  tone?: 'info' | 'ok' | 'warn' | 'danger'
  /** 加粗的标题，没有时只显示正文。 */
  title?: string
}

const { tone = 'info' } = defineProps<Props>()

defineSlots<{
  /** 正文。 */
  default?: () => unknown
  /** 右侧操作。 */
  actions?: () => unknown
}>()

const TONES = {
  info: { icon: Info, class: 'border-info-line bg-info text-info-ink' },
  ok: { icon: CircleCheck, class: 'border-ok-line bg-ok text-ok-ink' },
  warn: { icon: TriangleAlert, class: 'border-warn-line bg-warn text-warn-ink' },
  danger: { icon: CircleAlert, class: 'border-danger-line bg-danger text-danger-ink' },
}
</script>

<template>
  <div
    :role="tone === 'warn' || tone === 'danger' ? 'alert' : 'status'"
    class="flex items-start gap-2 rounded-xl border px-3.5 py-2.5 text-[12.5px] leading-[1.55]"
    :class="TONES[tone].class"
  >
    <component
      :is="TONES[tone].icon"
      :size="15"
      :stroke-width="1.8"
      class="mt-0.5 shrink-0"
      aria-hidden="true"
    />
    <div class="min-w-0 flex-1">
      <p v-if="title" class="m-0 font-[650]">{{ title }}</p>
      <slot />
    </div>
    <div v-if="$slots.actions" class="flex shrink-0 items-center gap-2">
      <slot name="actions" />
    </div>
  </div>
</template>
