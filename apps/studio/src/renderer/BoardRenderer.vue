<script setup lang="ts">
/**
 * 看板只读渲染器主入口（`BoardRenderer`）。
 *
 * 严格按 `tao.page/1.0` 与 `tao.interaction/1.0` 渲染多页签、12 列自由栅格
 * （窄屏自动单列）、11 类只读组件、下钻抽屉与执行依据抽屉，
 * 并通过 TanStack Query 键对齐实现同计划同参数请求自动去重。
 */

import { useQueryClient } from '@tanstack/vue-query'
import { computed, provide, ref, watch } from 'vue'
import DrillPanel from './DrillPanel.vue'
import EvidenceDrawer from './EvidenceDrawer.vue'
import WidgetRenderer from './WidgetRenderer.vue'
import {
  RENDERER_CONTEXT_KEY,
  type BoardRendererProps,
  type CaliberInfo,
  type QueryContext,
} from './types'
import { useInteraction } from './useInteraction'
import { contextQueryPrefix } from './usePlanQuery'

const props = withDefaults(defineProps<BoardRendererProps>(), {
  calibers: () => [],
  readonlyGuest: false,
})

const emit = defineEmits<{ changePage: [pageId: string] }>()
const queryClient = useQueryClient()
const canvasScrollEl = ref<HTMLElement | null>(null)

const contextRef = computed<QueryContext>(() => props.context)
const calibersRef = computed<CaliberInfo[]>(() => props.calibers ?? [])
const readonlyGuestRef = computed<boolean>(() => Boolean(props.readonlyGuest))

const pageErrorCode = ref<string | null>(null)
const evidenceExecutionId = ref<string | null>(null)
const evidenceOpen = ref(false)

// 切换上下文（如版本重载或切换看板）时清理整页级阻断态与已打开的抽屉
watch(
  () => contextQueryPrefix(props.context),
  () => {
    pageErrorCode.value = null
    evidenceOpen.value = false
    evidenceExecutionId.value = null
  },
  { deep: true },
)

function reportPageError(code: string): void {
  if (pageErrorCode.value === code) return
  pageErrorCode.value = code
  evidenceOpen.value = false
  interaction.closePanel()
  props.onPageError?.(code)
}

function openEvidence(executionId: string): void {
  if (readonlyGuestRef.value || !executionId) return
  evidenceExecutionId.value = executionId
  evidenceOpen.value = true
}

function invalidateBoardQueries(): void {
  void queryClient.invalidateQueries({
    queryKey: ['tao-plan-data', ...contextQueryPrefix(props.context)],
  })
}

const interaction = useInteraction(
  () => props.page,
  () => props.interaction,
  {
    getScrollTop: () => canvasScrollEl.value?.scrollTop ?? 0,
    restoreScrollTop: (top) => {
      if (canvasScrollEl.value) {
        canvasScrollEl.value.scrollTop = top
      }
    },
    focusWidget: (widgetId) => {
      const container = canvasScrollEl.value ?? document
      const target = container.querySelector<HTMLElement>(`[data-widget-id="${widgetId}"]`)
      target?.focus()
    },
  },
)

watch(() => props.editorPageId, (id) => {
  if (id) interaction.setActivePage(id)
}, { immediate: true })
watch(interaction.activePageId, (id) => {
  if (id && props.editorPageId && id !== props.editorPageId) emit('changePage', id)
})

// 规则触发或独立刷新按钮递增 refreshVersion 时统一刷新当前看板全部计划（避免重复触发）
watch(
  () => interaction.refreshVersion.value,
  (val, prev) => {
    if (val > prev) {
      invalidateBoardQueries()
    }
  },
)

provide(RENDERER_CONTEXT_KEY, {
  context: contextRef,
  interaction,
  calibers: calibersRef,
  readonlyGuest: readonlyGuestRef,
  pageErrorCode,
  reportPageError,
  openEvidence,
})

function clampSpan(span: number): number {
  return Math.min(12, Math.max(3, Math.round(span)))
}

defineExpose({
  /** 当前交互引擎实例，供外层运行页读取页签或触发刷新。 */
  interaction,
  /** 主动触发当前看板全部计划重新取数。 */
  refresh: invalidateBoardQueries,
})
</script>

<template>
  <div class="flex h-full min-h-0 flex-col bg-background text-foreground" data-testid="board-renderer">
    <slot v-if="$slots.editor" name="editor" />
    <template v-else>
    <!-- 页签栏：仅 1 页时隐藏，>= 2 页时显示 -->
    <nav
      v-if="interaction.showTabs.value"
      role="tablist"
      aria-label="看板页签"
      data-testid="board-tabs"
      class="flex shrink-0 items-center gap-1.5 overflow-x-auto border-b border-border bg-card px-4 py-2"
    >
      <button
        v-for="tab in interaction.pages.value"
        :key="tab.id"
        type="button"
        role="tab"
        :aria-selected="tab.id === interaction.activePageId.value"
        :data-page-id="tab.id"
        class="shrink-0 rounded-lg px-3 py-1.5 text-[13px] font-medium transition-colors"
        :class="
          tab.id === interaction.activePageId.value
            ? 'bg-accent font-[650] text-primary'
            : 'text-muted-foreground hover:bg-secondary hover:text-foreground'
        "
        @click="interaction.setActivePage(tab.id)"
      >
        {{ tab.title }}
      </button>
    </nav>

    <!-- 12 列自由栅格画布 -->
    <div ref="canvasScrollEl" class="scroll-area flex-1 p-4" data-testid="board-canvas-scroll">
      <div
        v-if="interaction.activePage.value && (interaction.activePage.value.widgets?.length ?? 0) > 0"
        class="tao-board-grid"
        data-testid="board-grid"
      >
        <div
          v-for="widget in interaction.activePage.value.widgets"
          :key="widget.id"
          class="tao-board-cell min-w-0"
          :style="{ '--widget-span': String(clampSpan(widget.span)) }"
        >
          <WidgetRenderer
            :widget="widget"
            :page-id="interaction.activePage.value.id"
            purpose="render"
          />
        </div>
      </div>

      <div
        v-else
        data-testid="board-empty-page"
        class="flex flex-col items-center justify-center rounded-[14px] border border-dashed border-border bg-card/60 px-6 py-14 text-center text-[13px] text-muted-foreground"
      >
        当前页签暂无组件
      </div>
    </div>

    </template>
    <!-- 下钻面板抽屉（桌面右抽屉 / 窄屏底部抽屉） -->
    <DrillPanel
      :panel-state="interaction.activePanel.value"
      @close="interaction.closePanel()"
    />

    <!-- 执行依据抽屉（访客只读模式下不渲染） -->
    <EvidenceDrawer
      v-if="!readonlyGuest"
      v-model:open="evidenceOpen"
      :execution-id="evidenceExecutionId"
    />
  </div>
</template>

<style scoped>
.tao-board-grid {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  gap: 14px;
  align-items: stretch;
}

.tao-board-cell {
  grid-column: span var(--widget-span, 12) / span var(--widget-span, 12);
}

@media (max-width: 860px) {
  .tao-board-cell {
    grid-column: span 12 / span 12;
  }
}
</style>
