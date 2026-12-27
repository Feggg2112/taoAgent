<script setup lang="ts">
/**
 * 说明文字组件（`text`）。
 *
 * 严格使用纯文本插值渲染，绝不使用 `v-html`，保证协议无可执行内容。
 */

import type { TextWidget } from '@/protocol'

/** TextWidget 组件属性。 */
interface Props {
  /** 说明文字组件定义。 */
  widget: TextWidget
}

defineProps<Props>()
</script>

<template>
  <section
    :data-widget-id="widget.id"
    data-widget-type="text"
    tabindex="-1"
    class="rounded-[14px] border border-border bg-card px-4 py-3 text-[13.5px] leading-[1.6] text-muted-foreground shadow-[var(--as-shadow-card)] outline-none focus-visible:ring-2 focus-visible:ring-ring"
  >
    <p class="m-0 break-words whitespace-pre-wrap">{{ widget.props.text }}</p>
  </section>
</template>
