<script setup lang="ts">
/**
 * 下钻面板组件（`open_panel`）。
 *
 * 桌面端呈右侧滑出抽屉，窄屏（≤ 760px）自动切为底部抽屉；
 * 内部以 `purpose: 'drill'` 与映射后的 `widgetParams` 渲染面板组件，
 * 关闭时通过交互引擎保留原筛选状态并恢复画布滚动与触发组件焦点。
 */

import { Button } from '@agent-studio/ui'
import { ArrowLeft, X } from '@lucide/vue'
import { onBeforeUnmount, onMounted } from 'vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { OpenPanelState } from './types'
import WidgetRenderer from './WidgetRenderer.vue'

/** DrillPanel 组件属性。 */
interface Props {
  /** 当前打开的下钻面板状态，为 `null` 时隐藏。 */
  panelState: OpenPanelState | null
}

const props = defineProps<Props>()

const emit = defineEmits<{
  /** 请求关闭下钻面板。 */
  close: []
}>()

function clampSpan(span: number): number {
  return Math.min(12, Math.max(3, Math.round(span)))
}

function onKeyDown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && props.panelState) {
    event.stopPropagation()
    emit('close')
  }
}

onMounted(() => {
  document.addEventListener('keydown', onKeyDown)
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeyDown)
})
</script>

<template>
  <div
    v-if="panelState"
    role="dialog"
    aria-modal="true"
    :aria-label="panelState.title"
    data-testid="drill-panel"
    class="fixed inset-0 z-[110] flex justify-end max-[760px]:items-end"
  >
    <div
      class="fixed inset-0 bg-[var(--as-backdrop)] backdrop-blur-[2px]"
      aria-hidden="true"
      data-testid="drill-panel-backdrop"
      @click="emit('close')"
    />

    <aside
      class="as-drawer-enter relative z-10 flex h-full w-[min(92vw,760px)] flex-col border-l border-border bg-card text-card-foreground shadow-[var(--as-shadow-dialog)] max-[760px]:h-auto max-[760px]:max-h-[84dvh] max-[760px]:w-full max-[760px]:rounded-t-2xl max-[760px]:border-t max-[760px]:border-l-0"
    >
      <header
        class="flex shrink-0 items-center justify-between gap-3 border-b border-border px-4 py-3"
      >
        <div class="flex min-w-0 items-center gap-2">
          <Button
            variant="ghost"
            size="sm"
            type="button"
            data-testid="drill-panel-back"
            @click="emit('close')"
          >
            <ArrowLeft :size="15" aria-hidden="true" />
            返回
          </Button>
          <h2 class="m-0 truncate text-[15px] font-[700] text-foreground" data-testid="drill-panel-title">
            {{ panelState.title }}
          </h2>
          <StatusBadge v-if="panelState.subtitle" tone="primary" data-testid="drill-panel-subtitle">
            {{ panelState.subtitle }}
          </StatusBadge>
        </div>
        <Button
          variant="ghost"
          size="icon"
          type="button"
          aria-label="关闭下钻面板"
          data-testid="drill-panel-close"
          @click="emit('close')"
        >
          <X :size="16" aria-hidden="true" />
        </Button>
      </header>

      <div class="scroll-area flex-1 p-4">
        <div class="tao-panel-grid">
          <div
            v-for="widget in panelState.panel.widgets ?? []"
            :key="widget.id"
            class="tao-panel-cell min-w-0"
            :style="{ '--widget-span': String(clampSpan(widget.span)) }"
          >
            <WidgetRenderer
              :widget="widget"
              :page-id="null"
              :param-override="panelState.widgetParams[widget.id] ?? null"
              purpose="drill"
            />
          </div>
        </div>
      </div>
    </aside>
  </div>
</template>

<style scoped>
.tao-panel-grid {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  gap: 14px;
}

.tao-panel-cell {
  grid-column: span var(--widget-span, 12) / span var(--widget-span, 12);
}

@media (max-width: 860px) {
  .tao-panel-cell {
    grid-column: span 12 / span 12;
  }
}
</style>
