<script setup lang="ts">
/**
 * 低代码编辑器中央画布：
 * - 多页签栏：仅 1 页时严格隐藏页签栏，始终保留「+ 新增页签」按钮；>= 2 页展示页签栏，支持切换、重命名与删除；
 * - 支持一键切换编辑态（12 列可编排网格：上移/下移/拖拽排序、调整 3–12 列跨度、选中、删除）与实时只读预览态（复用 `@/renderer` 的 `BoardRenderer`）。
 */
import { Button, Input } from '@agent-studio/ui'
import {
  AlertCircle,
  Sparkles,
  ArrowDown,
  ArrowUp,
  Check,
  GripVertical,
  Layers,
  Pencil,
  Plus,
  Trash2,
  X,
} from '@lucide/vue'
import { computed, ref } from 'vue'
import WidgetRenderer from '@/renderer/WidgetRenderer.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { ChartVariant, Widget, WidgetType } from '@/protocol'
import { BoardRenderer, type CaliberInfo } from '@/renderer'
import { clampSpan, widgetDisplayTitle, widgetTypeLabel } from './helpers'
import { DRAG_REORDER_MIME, DRAG_WIDGET_MIME } from './types'
import { useEditorStore } from './useEditorStore'

defineProps<{ renderKey?: number }>()
const store = useEditorStore()
const emit = defineEmits<{ pageError: [code: string]; confirmCaliber: []; openChat: [] }>()
const pending = computed(() => store.blockers.find(item => item.code !== 'EMPTY_PAGE'))
const needsConfirmation = computed(() => store.explanations.some(item => !item.confirmed))

const renamingPageId = ref<string | null>(null)
const renameDraft = ref('')
const dragOverIndex = ref<number | null>(null)
const canvasDropActive = ref(false)

/** 将草稿口径说明转换为 `BoardRenderer` 可读格式，供实时预览态展开查看口径。 */
const previewCalibers = computed<CaliberInfo[]>(() =>
  store.explanations.map((exp) => {
    const meta = store.analysis.calibers?.find((c) => c.id === exp.caliber_id)
    return {
      caliber_id: exp.caliber_id,
      term: meta?.term ?? exp.caliber_id,
      statement: meta?.statement,
      lines: exp.lines,
    }
  }),
)

function startRenamePage(pageId: string, currentTitle: string) {
  renamingPageId.value = pageId
  renameDraft.value = currentTitle
}

function commitRenamePage() {
  if (renamingPageId.value && renameDraft.value.trim()) {
    store.renamePage(renamingPageId.value, renameDraft.value)
  }
  renamingPageId.value = null
}

function cancelRenamePage() {
  renamingPageId.value = null
}

function onWidgetDragStart(event: DragEvent, index: number) {
  if (!event.dataTransfer) return
  event.dataTransfer.effectAllowed = 'move'
  event.dataTransfer.setData(DRAG_REORDER_MIME, String(index))
}

function onCardDragOver(event: DragEvent, index: number) {
  event.preventDefault()
  dragOverIndex.value = index
}

function onCardDrop(event: DragEvent, targetIndex: number) {
  event.preventDefault()
  dragOverIndex.value = null
  canvasDropActive.value = false
  if (!event.dataTransfer) return

  const reorderRaw = event.dataTransfer.getData(DRAG_REORDER_MIME)
  if (reorderRaw !== '') {
    const fromIndex = Number(reorderRaw)
    if (Number.isInteger(fromIndex)) {
      store.reorderWidget(fromIndex, targetIndex)
    }
    return
  }

  const paletteRaw = event.dataTransfer.getData(DRAG_WIDGET_MIME)
  if (paletteRaw) {
    try {
      const parsed = JSON.parse(paletteRaw) as { type: WidgetType; chartVariant?: ChartVariant }
      store.addWidget(parsed.type, {
        chartVariant: parsed.chartVariant,
        insertIndex: targetIndex,
      })
    } catch {
      // 忽略外部非本编辑器拖拽载荷
    }
  }
}

function onCanvasDrop(event: DragEvent) {
  event.preventDefault()
  dragOverIndex.value = null
  canvasDropActive.value = false
  if (!event.dataTransfer) return

  const paletteRaw = event.dataTransfer.getData(DRAG_WIDGET_MIME)
  if (paletteRaw) {
    try {
      const parsed = JSON.parse(paletteRaw) as { type: WidgetType; chartVariant?: ChartVariant }
      store.addWidget(parsed.type, { chartVariant: parsed.chartVariant })
    } catch {
      // 忽略无效载荷
    }
  }
}

function widgetBindingSummary(widget: Widget): string {
  if (widget.type === 'kpi') {
    if (!widget.binding) return '未绑定数据 · 请在右侧选择计划或生成计划'
    return `${widget.binding.plan_id} → ${widget.binding.value}`
  }
  if (widget.type === 'chart' || widget.type === 'donut') {
    if (!widget.binding) return '未绑定数据 · 请在右侧选择维度与指标'
    return `${widget.binding.plan_id} · 分类 ${widget.binding.category} / 值 ${widget.binding.values.join(', ')}`
  }
  if (widget.type === 'table') {
    if (!widget.binding) return '未绑定数据 · 请在右侧选择表格输出列'
    return `${widget.binding.plan_id} · ${widget.binding.columns.length} 列`
  }
  if (widget.type === 'filter_bar') {
    return `${widget.props.controls.length} 个筛选控件`
  }
  if (
    widget.type === 'select_filter' ||
    widget.type === 'segment_filter' ||
    widget.type === 'search_box'
  ) {
    return `绑定变量：${widget.props.variable_id}`
  }
  if (widget.type === 'action') {
    return widget.props.kind === 'next_page' ? '动作：跳转下一页' : '动作：刷新数据'
  }
  return widget.type === 'heading' ? widget.props.text : widget.props.text.slice(0, 48)
}

function accentBarStyle(widget: Widget): Record<string, string> | undefined {
  if ((widget.type === 'kpi' || widget.type === 'chart') && widget.props.accent) {
    return { backgroundColor: `var(--${widget.props.accent})` }
  }
  return undefined
}
</script>

<template>
  <main class="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-background" data-editor-canvas>
    <!-- 实时预览态：完整复用只读 BoardRenderer -->
    <div v-if="store.mode === 'preview'" class="flex min-h-0 flex-1 flex-col" data-editor-preview-host>
      <div
        class="flex shrink-0 items-center justify-between border-b border-border bg-info/60 px-4 py-1.5 text-[12px] text-info-ink"
      >
        <span>窗体内全屏预览 · Esc 退出</span>
        <Button type="button" size="mini" variant="outline" @click="store.setMode('edit')">
          退出预览
        </Button>
      </div>
      <div class="min-h-0 flex-1">
        <BoardRenderer
          :key="`${store.revision}-${renderKey}`"
          @page-error="emit('pageError', $event)"
          :context="{ kind: 'draft', boardId: store.boardId }"
          :page="store.page"
          :interaction="store.interaction"
          :calibers="previewCalibers"
        />
      </div>
    </div>

    <!-- 画布编辑态 -->
    <BoardRenderer v-else :key="`${store.revision}-${renderKey}`" :editor-page-id="store.activePageId"
      @page-error="emit('pageError', $event)" @change-page="store.selectPage"
      :context="{ kind: 'draft', boardId: store.boardId }"
      :page="store.page" :interaction="store.interaction" :calibers="previewCalibers">
      <template #editor>
      <!-- 页签条：仅 1 页时隐藏页签栏，仅留紧凑的「+ 新增页签」入口；>= 2 页显示完整页签栏 -->
      <div
        class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border bg-card px-3.5 py-2"
        data-editor-page-bar
      >
        <div class="flex min-w-0 flex-wrap items-center gap-1.5">
          <nav
            v-if="store.showPageTabs"
            role="tablist"
            aria-label="看板多页签"
            data-editor-page-tabs
            class="flex flex-wrap items-center gap-1"
          >
            <div
              v-for="tab in store.pages"
              :key="tab.id"
              :data-editor-page-tab="tab.id"
              class="flex items-center gap-1 rounded-lg border px-2 py-1 text-[12.5px] transition-colors"
              :class="
                store.activeContainer.kind === 'page' && store.activeContainer.id === tab.id
                  ? 'border-primary/35 bg-accent font-[650] text-primary'
                  : 'border-transparent bg-secondary/50 text-muted-foreground hover:bg-secondary hover:text-foreground'
              "
            >
              <template v-if="renamingPageId === tab.id">
                <Input
                  v-model="renameDraft"
                  data-rename-page-input
                  class="h-6 w-28 px-1.5 text-[12px]"
                  maxlength="60"
                  @keyup.enter="commitRenamePage"
                  @keyup.esc="cancelRenamePage"
                />
                <button
                  type="button"
                  class="p-0.5 text-primary"
                  aria-label="确认重命名页签"
                  @click="commitRenamePage"
                >
                  <Check :size="12" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  class="p-0.5 text-muted-foreground"
                  aria-label="取消重命名页签"
                  @click="cancelRenamePage"
                >
                  <X :size="12" aria-hidden="true" />
                </button>
              </template>
              <template v-else>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="
                    store.activeContainer.kind === 'page' && store.activeContainer.id === tab.id
                  "
                  class="bg-transparent text-left text-inherit"
                  @click="store.selectPage(tab.id)"
                  @dblclick="startRenamePage(tab.id, tab.title)"
                >
                  {{ tab.title }}
                </button>
                <button
                  type="button"
                  class="rounded p-0.5 opacity-70 hover:opacity-100"
                  :aria-label="`重命名页签 ${tab.title}`"
                  :data-rename-page-btn="tab.id"
                  @click.stop="startRenamePage(tab.id, tab.title)"
                >
                  <Pencil :size="11" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  class="rounded p-0.5 opacity-70 hover:text-destructive hover:opacity-100"
                  :aria-label="`删除页签 ${tab.title}`"
                  :data-delete-page-btn="tab.id"
                  @click.stop="store.deletePage(tab.id)"
                >
                  <X :size="11" aria-hidden="true" />
                </button>
              </template>
            </div>
          </nav>

          <Button
            type="button"
            size="mini"
            variant="outline"
            data-add-page-btn
            @click="store.addPage()"
          >
            <Plus :size="12" aria-hidden="true" />
            新增页签
          </Button>
          <span v-if="!store.showPageTabs" data-single-page-hint class="hidden text-[11.5px] text-muted-foreground xl:inline">
            单页自动隐藏页签栏 · 点击组件展开属性配置
          </span>
        </div>

        <!-- 下钻面板快捷切换 -->
        <div class="flex flex-wrap items-center gap-1.5">
          <template v-for="pn in store.panels" :key="pn.id">
            <div
              class="flex items-center gap-1 rounded-lg border px-2 py-0.5 text-[11.5px]"
              :class="
                store.activeContainer.kind === 'panel' && store.activeContainer.id === pn.id
                  ? 'border-primary/40 bg-accent font-[650] text-primary'
                  : 'border-border bg-secondary/40 text-muted-foreground'
              "
            >
              <button
                type="button"
                class="flex items-center gap-1 bg-transparent text-inherit"
                :data-editor-panel-tab="pn.id"
                @click="store.selectPanel(pn.id)"
              >
                <Layers :size="11" aria-hidden="true" />
                面板：{{ pn.title }}
              </button>
              <button
                type="button"
                class="opacity-70 hover:text-destructive hover:opacity-100"
                :aria-label="`删除面板 ${pn.title}`"
                @click.stop="store.deletePanel(pn.id)"
              >
                <X :size="11" aria-hidden="true" />
              </button>
            </div>
          </template>
          <Button
            type="button"
            size="mini"
            variant="ghost"
            data-add-panel-btn
            @click="store.addPanel()"
          >
            <Plus :size="12" aria-hidden="true" />
            下钻面板
          </Button>
        </div>
      </div>

      <!-- 12 列自由栅格可编排画布 -->
      <div
        class="scroll-area min-h-0 flex-1 p-4 transition-colors"
        :class="canvasDropActive ? 'bg-accent/35' : ''"
        data-editor-grid-dropzone
        @click.self="store.selectWidget(null)"
        @dragover.prevent="canvasDropActive = true"
        @dragleave.self="canvasDropActive = false"
        @drop="onCanvasDrop"
      >
        <div
          v-if="store.activeContainer.kind === 'panel' && store.activeHolder"
          class="mb-3 flex items-center justify-between rounded-xl border border-info-line bg-info px-3 py-2 text-[12px] text-info-ink"
        >
          <span>
            正在编辑下钻面板「{{ store.activeHolder.title }}」（{{ store.activeHolder.id }}）
          </span>
          <Button
            v-if="store.pages[0]"
            type="button"
            size="mini"
            variant="outline"
            @click="store.selectPage(store.pages[0].id)"
          >
            返回主页签
          </Button>
        </div>

        <div
          v-if="store.activeWidgets.length > 0"
          class="tao-editor-grid"
          data-editor-grid
          @click.self="store.selectWidget(null)"
        >
          <article
            v-for="(widget, idx) in store.activeWidgets"
            :key="widget.id"
            draggable="true"
            tabindex="0"
            @keydown.enter.self="store.selectWidget(widget.id)"
            :data-editor-widget-card="widget.id"
            :data-widget-span="clampSpan(widget.span)"
            class="tao-editor-cell group flex min-w-0 flex-col rounded-[14px] border bg-card transition-all"
            :class="[
              store.selectedWidgetId === widget.id
                ? 'border-primary ring-2 ring-primary/20'
                : 'border-border hover:border-primary/40',
              dragOverIndex === idx ? 'border-dashed border-primary bg-accent/40' : '',
            ]"
            :style="{ '--widget-span': String(clampSpan(widget.span)) }"
            @click.stop="store.selectWidget(widget.id)"
            @dragstart="(e) => onWidgetDragStart(e, idx)"
            @dragover="(e) => onCardDragOver(e, idx)"
            @dragleave="dragOverIndex = null"
            @drop.stop="(e) => onCardDrop(e, idx)"
          >
            <!-- 顶部装饰色条 -->
            <div
              v-if="accentBarStyle(widget)"
              class="h-1 w-full rounded-t-[13px]"
              :style="accentBarStyle(widget)"
            />

            <!-- 选中后显示编辑工具，避免重复展示组件自身的标题。 -->
            <header
              v-show="store.selectedWidgetId === widget.id || store.activeContainer.kind === 'panel' || (store.dirty && store.issuesForWidget(widget.id).length)"
              class="flex flex-wrap items-center justify-between gap-1.5 border-b border-border/70 px-3 py-2"
            >
              <div class="flex min-w-0 items-center gap-1.5">
                <GripVertical
                  :size="14"
                  class="shrink-0 cursor-grab text-muted-foreground"
                  aria-hidden="true"
                />
                <StatusBadge tone="neutral">{{ widgetTypeLabel(widget.type) }}</StatusBadge>
                <span class="truncate text-[13px] font-[680] text-foreground">
                  {{ widgetDisplayTitle(widget) }}
                </span>
              </div>

              <div class="flex shrink-0 items-center gap-1" @click.stop>
                <select
                  :value="clampSpan(widget.span)"
                  :data-widget-span-select="widget.id"
                  aria-label="组件列宽"
                  class="h-6 rounded border border-input bg-secondary px-1 text-[11px] text-foreground"
                  @change="
                    store.setWidgetSpan(
                      widget.id,
                      Number(($event.target as HTMLSelectElement).value),
                    )
                  "
                >
                  <option v-for="col in [3, 4, 5, 6, 7, 8, 9, 10, 11, 12]" :key="col" :value="col">
                    {{ col }}列
                  </option>
                </select>

                <button
                  type="button"
                  class="grid size-6 place-items-center rounded text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-35"
                  :disabled="idx === 0"
                  :data-move-up="widget.id"
                  aria-label="上移组件"
                  @click="store.moveWidget(widget.id, 'up')"
                >
                  <ArrowUp :size="12" aria-hidden="true" />
                </button>

                <button
                  type="button"
                  class="grid size-6 place-items-center rounded text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-35"
                  :disabled="idx === store.activeWidgets.length - 1"
                  :data-move-down="widget.id"
                  aria-label="下移组件"
                  @click="store.moveWidget(widget.id, 'down')"
                >
                  <ArrowDown :size="12" aria-hidden="true" />
                </button>

                <button
                  type="button"
                  class="grid size-6 place-items-center rounded text-muted-foreground hover:bg-danger hover:text-danger-ink"
                  :data-delete-widget="widget.id"
                  aria-label="删除组件"
                  @click="store.removeWidget(widget.id)"
                >
                  <Trash2 :size="12" aria-hidden="true" />
                </button>
              </div>
            </header>

            <div v-if="store.activeContainer.kind === 'page' && (!store.dirty || !store.issuesForWidget(widget.id).length)"
              class="min-w-0 flex-1 overflow-hidden rounded-[14px]">
              <WidgetRenderer :widget="widget" :page-id="store.activePageId" />
            </div>
            <div v-else class="flex flex-1 flex-col justify-between gap-2 p-3">
              <div class="flex flex-col gap-1">
                <p class="m-0 font-mono text-[11px] text-muted-foreground">{{ widget.id }}</p>
                <p class="m-0 text-[12.5px] text-foreground/90">
                  {{ widgetBindingSummary(widget) }}
                </p>
              </div>

              <!-- 该组件命中的实时协议校验问题 -->
              <div
                v-if="store.issuesForWidget(widget.id).length > 0"
                class="flex flex-col gap-1 rounded-lg border border-warn-line bg-warn/60 px-2.5 py-1.5 text-[11.5px] text-warn-ink"
                :data-widget-issues="widget.id"
              >
                <div
                  v-for="(issue, iIdx) in store.issuesForWidget(widget.id).slice(0, 2)"
                  :key="iIdx"
                  class="flex items-start gap-1.5"
                >
                  <AlertCircle :size="13" class="mt-0.5 shrink-0" aria-hidden="true" />
                  <span>{{ issue.message }}</span>
                </div>
              </div>
            </div>
          </article>
        </div>

        <div
          v-else
          data-editor-empty-canvas
          class="flex flex-col items-center justify-center gap-3 rounded-2xl border border-border bg-card px-6 py-9 text-center shadow-[var(--as-shadow-card)]"
        >
          <span class="grid size-[52px] place-items-center rounded-2xl bg-accent text-primary"><Sparkles :size="24" /></span>
          <h2 class="m-0 text-lg font-bold">
            {{ needsConfirmation ? '等待确认分析口径' : pending ? '分析暂未完成' : '开始编排看板' }}
          </h2>
          <p class="m-0 max-w-[520px] text-[13.5px] text-muted-foreground">
            {{ needsConfirmation ? '请先核对计算方式和参与字段，确认后继续分析。' : pending?.message || '在对话中提出分析问题，或从组件库点击、拖入组件。' }}
          </p>
          <Button v-if="needsConfirmation" size="sm" @click="emit('confirmCaliber')">查看并确认口径</Button>
          <Button v-else size="sm" variant="outline" @click="emit('openChat')">继续创作</Button>
        </div>
      </div>
      </template>
    </BoardRenderer>
  </main>
</template>

<style scoped>
.tao-editor-grid {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  gap: 14px;
  align-items: stretch;
}

.tao-editor-cell {
  grid-column: span var(--widget-span, 12) / span var(--widget-span, 12);
}

.tao-editor-cell :deep([data-widget-state]) {
  border: none;
  box-shadow: none;
}

@media (max-width: 1023px) {
  .tao-editor-cell {
    grid-column: span 12 / span 12;
  }
}
</style>
