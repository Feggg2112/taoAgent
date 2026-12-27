<script setup lang="ts">
/**
 * 操作按钮组件（`action`）。
 *
 * 仅支持协议允许的 `refresh`（刷新）与 `next_page`（下一页）两类操作，
 * 点击派发 `click` 事件由交互规则执行（无显式规则且为刷新按钮时兜底触发刷新）。
 */

import { Button } from '@agent-studio/ui'
import { ArrowRight, RefreshCw } from '@lucide/vue'
import { computed } from 'vue'
import type { ActionWidget } from '@/protocol'
import { useRendererRuntime } from '../types'

/** ActionWidget 组件属性。 */
interface Props {
  /** 操作按钮组件定义。 */
  widget: ActionWidget
}

const props = defineProps<Props>()
const runtime = useRendererRuntime('ActionWidget')

const kind = computed(() => props.widget.props.kind ?? 'refresh')

function onClick(): void {
  if (runtime.interaction.hasRuleFor(props.widget.id, 'click')) {
    runtime.interaction.dispatchEvent(props.widget.id, 'click')
    return
  }
  if (kind.value === 'refresh') {
    runtime.interaction.refreshVersion.value += 1
  }
}
</script>

<template>
  <section
    :data-widget-id="widget.id"
    data-widget-type="action"
    tabindex="-1"
    class="flex items-center rounded-[14px] border border-border bg-card px-4 py-3 shadow-[var(--as-shadow-card)] outline-none focus-visible:ring-2 focus-visible:ring-ring"
  >
    <Button
      :variant="kind === 'next_page' ? 'default' : 'outline'"
      size="sm"
      type="button"
      data-testid="action-widget-btn"
      @click="onClick"
    >
      <RefreshCw v-if="kind === 'refresh'" :size="14" aria-hidden="true" />
      <span>{{ widget.props.label }}</span>
      <ArrowRight v-if="kind === 'next_page'" :size="14" aria-hidden="true" />
    </Button>
  </section>
</template>
