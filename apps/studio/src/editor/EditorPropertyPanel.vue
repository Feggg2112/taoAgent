<script setup lang="ts">
/**
 * 低代码编辑器右侧属性面板：
 * - 页签一「基础与样式」：列宽（3–12）、标题、文案、前缀/后缀、accent `c1..c4`、tone、图表形态、表格密度/金额加粗/行内下钻按钮文案、筛选控件与操作按钮类型；
 * - 页签二「数据绑定」：托管 `EditorDataBindingSection`；
 * - 页签三「交互联动」：托管 `EditorInteractionSection`。
 */
import { Button, Checkbox, Input, Textarea } from '@agent-studio/ui'
import { Plus, Trash2 } from '@lucide/vue'
import { computed, ref, watch } from 'vue'
import type { components } from '@/api/schema'
import StatusBadge from '@/components/StatusBadge.vue'
import type {
  Accent,
  ActionKind,
  ChartVariant,
  Density,
  FilterControlKind,
  Tone,
} from '@/protocol'
import EditorDataBindingSection from './EditorDataBindingSection.vue'
import EditorInteractionSection from './EditorInteractionSection.vue'
import { clampSpan, widgetTypeLabel } from './helpers'
import { ACCENT_SLOTS, type DraftUpdatedPayload } from './types'
import { useEditorStore } from './useEditorStore'

type Schemas = components['schemas']

/** EditorPropertyPanel 组件属性。 */
interface Props {
  /** 数据目录快照。 */
  catalog: Schemas['CatalogView'] | null
  /** 左侧目录点选的快捷字段。 */
  pickedField?: { tableId: string; field: Schemas['CatalogFieldView'] } | null
}

const props = withDefaults(defineProps<Props>(), {
  pickedField: null,
})

const emit = defineEmits<{
  /** 生成计划后通知宿主更新修订号。 */
  planUpdated: [payload: DraftUpdatedPayload]
}>()

const store = useEditorStore()
const activeTab = ref<'style' | 'data' | 'interaction'>('style')

const widget = computed(() => store.selectedWidget)
const isDataWidget = computed(() => {
  const t = widget.value?.type
  return t === 'kpi' || t === 'chart' || t === 'donut' || t === 'table'
})

// 选中非数据组件时，若停留在「数据绑定」页签则切回「基础与样式」
watch(
  () => widget.value?.id,
  () => {
    if (activeTab.value === 'data' && !isDataWidget.value) {
      activeTab.value = 'style'
    }
  },
)

// 从左侧目录点击字段时，自动切到「数据绑定」页签
watch(
  () => props.pickedField,
  (picked) => {
    if (picked && isDataWidget.value) {
      activeTab.value = 'data'
    }
  },
)

function updateProp(key: string, value: unknown) {
  if (!widget.value) return
  store.updateWidgetProps(widget.value.id, { [key]: value })
}

function otherVariables(currentId: string) {
  return store.variables.filter((x) => x.id !== currentId)
}

function addFilterBarControl() {
  if (!widget.value || widget.value.type !== 'filter_bar') return
  const firstVar = store.variables[0]
  if (!firstVar) return
  const kind: FilterControlKind =
    firstVar.type === 'search' ? 'search' : firstVar.type === 'time_window' ? 'month' : 'select'
  const next = [...widget.value.props.controls, { kind, variable_id: firstVar.id }]
  store.updateWidgetProps(widget.value.id, { controls: next })
}

function updateFilterBarControl(
  idx: number,
  patch: Partial<{ kind: FilterControlKind; variable_id: string }>,
) {
  if (!widget.value || widget.value.type !== 'filter_bar') return
  const next = widget.value.props.controls.map((c, i) => (i === idx ? { ...c, ...patch } : c))
  store.updateWidgetProps(widget.value.id, { controls: next })
}

function removeFilterBarControl(idx: number) {
  if (!widget.value || widget.value.type !== 'filter_bar') return
  if (widget.value.props.controls.length <= 1) return
  const next = widget.value.props.controls.filter((_, i) => i !== idx)
  store.updateWidgetProps(widget.value.id, { controls: next })
}
</script>

<template>
  <aside
    class="flex min-h-0 flex-col overflow-hidden border-l border-border bg-card"
    data-editor-property-panel
  >
    <!-- 属性面板三页签 -->
    <nav
      role="tablist"
      aria-label="组件属性与交互配置"
      class="grid shrink-0 grid-cols-3 border-b border-border bg-secondary/40 p-1.5"
    >
      <button
        type="button"
        role="tab"
        :aria-selected="activeTab === 'style'"
        data-prop-tab="style"
        class="rounded-lg py-1.5 text-[12px] font-[620] transition-colors"
        :class="
          activeTab === 'style'
            ? 'bg-card text-primary shadow-[var(--as-shadow-card)]'
            : 'text-muted-foreground hover:text-foreground'
        "
        @click="activeTab = 'style'"
      >
        基础样式
      </button>

      <button
        type="button"
        role="tab"
        :aria-selected="activeTab === 'data'"
        data-prop-tab="data"
        class="rounded-lg py-1.5 text-[12px] font-[620] transition-colors disabled:opacity-45"
        :disabled="!isDataWidget"
        :class="
          activeTab === 'data'
            ? 'bg-card text-primary shadow-[var(--as-shadow-card)]'
            : 'text-muted-foreground hover:text-foreground'
        "
        @click="activeTab = 'data'"
      >
        数据绑定
      </button>

      <button
        type="button"
        role="tab"
        :aria-selected="activeTab === 'interaction'"
        data-prop-tab="interaction"
        class="rounded-lg py-1.5 text-[12px] font-[620] transition-colors"
        :class="
          activeTab === 'interaction'
            ? 'bg-card text-primary shadow-[var(--as-shadow-card)]'
            : 'text-muted-foreground hover:text-foreground'
        "
        @click="activeTab = 'interaction'"
      >
        交互联动
      </button>
    </nav>

    <div class="scroll-area flex flex-1 flex-col gap-3.5 p-3.5">
      <!-- 页签 3：交互联动（未选组件也可全局配置） -->
      <EditorInteractionSection v-if="activeTab === 'interaction'" />

      <!-- 未选中组件时的提示 -->
      <div
        v-else-if="!widget"
        class="flex flex-col items-center justify-center gap-1.5 py-12 text-center text-[12.5px] text-muted-foreground"
        data-prop-no-selection
      >
        <p class="m-0 font-[650] text-foreground">未选中组件</p>
        <p class="m-0">点击画布中的任意组件即可编辑样式与数据绑定，或切至「交互联动」配置变量与规则。</p>
      </div>

      <!-- 页签 2：数据绑定 -->
      <EditorDataBindingSection
        v-else-if="
          activeTab === 'data' &&
            (widget.type === 'kpi' ||
              widget.type === 'chart' ||
              widget.type === 'donut' ||
              widget.type === 'table')
        "
        :widget="widget"
        :catalog="catalog"
        :picked-field="pickedField"
        @plan-updated="emit('planUpdated', $event)"
      />

      <!-- 页签 1：基础与样式属性 -->
      <div v-else class="flex flex-col gap-3" data-editor-style-props>
        <div class="flex items-center justify-between gap-2">
          <StatusBadge tone="primary">{{ widgetTypeLabel(widget.type) }}</StatusBadge>
          <span class="font-mono text-[11px] text-muted-foreground">{{ widget.id }}</span>
        </div>

        <!-- 12 列网格跨度 -->
        <div class="flex flex-col gap-1.5">
          <div class="flex items-center justify-between text-[12px]">
            <span class="font-[600]">列宽（span 3–12）</span>
            <span class="font-mono text-primary">{{ clampSpan(widget.span) }} / 12</span>
          </div>
          <div class="flex flex-wrap gap-1">
            <Button
              v-for="preset in [3, 4, 6, 8, 12]"
              :key="preset"
              type="button"
              size="mini"
              :variant="clampSpan(widget.span) === preset ? 'default' : 'outline'"
              @click="store.setWidgetSpan(widget.id, preset)"
            >
              {{ preset }}列
            </Button>
          </div>
          <input
            type="range"
            min="3"
            max="12"
            :value="clampSpan(widget.span)"
            class="w-full accent-[var(--primary)]"
            @input="store.setWidgetSpan(widget.id, Number(($event.target as HTMLInputElement).value))"
          />
        </div>

        <!-- heading 属性 -->
        <template v-if="widget.type === 'heading'">
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">标题文案</span>
            <Input
              :model-value="widget.props.text"
              data-prop-text
              @update:model-value="(v) => updateProp('text', String(v))"
            />
          </label>
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">关联口径说明（可选）</span>
            <select
              :value="widget.props.caliber_id ?? ''"
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
              @change="
                updateProp('caliber_id', ($event.target as HTMLSelectElement).value || null)
              "
            >
              <option value="">不关联</option>
              <option v-for="cb in store.analysis.calibers ?? []" :key="cb.id" :value="cb.id">
                {{ cb.term }} ({{ cb.id }})
              </option>
            </select>
          </label>
        </template>

        <!-- text 属性 -->
        <template v-else-if="widget.type === 'text'">
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">说明文字</span>
            <Textarea
              :model-value="widget.props.text"
              rows="4"
              data-prop-text
              @update:model-value="(v) => updateProp('text', String(v))"
            />
          </label>
        </template>

        <!-- kpi 属性 -->
        <template v-else-if="widget.type === 'kpi'">
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">卡片标题</span>
            <Input
              :model-value="widget.props.title"
              data-prop-title
              @update:model-value="(v) => updateProp('title', String(v))"
            />
          </label>

          <div class="grid grid-cols-2 gap-2">
            <label class="flex flex-col gap-1 text-[12px]">
              <span class="font-[600]">前缀</span>
              <Input
                :model-value="widget.props.prefix ?? ''"
                placeholder="如 ¥"
                data-prop-prefix
                @update:model-value="(v) => updateProp('prefix', String(v) || null)"
              />
            </label>
            <label class="flex flex-col gap-1 text-[12px]">
              <span class="font-[600]">后缀</span>
              <Input
                :model-value="widget.props.suffix ?? ''"
                placeholder="如 单"
                data-prop-suffix
                @update:model-value="(v) => updateProp('suffix', String(v) || null)"
              />
            </label>
          </div>

          <div class="flex flex-col gap-1.5 text-[12px]">
            <span class="font-[600]">强调色（accent）</span>
            <div class="flex items-center gap-2">
              <button
                v-for="slot in ACCENT_SLOTS"
                :key="slot.value"
                type="button"
                :title="slot.label"
                :data-prop-accent="slot.value"
                class="size-7 rounded-full border-2 transition-transform"
                :class="
                  widget.props.accent === slot.value
                    ? 'scale-110 border-foreground'
                    : 'border-transparent'
                "
                :style="{ backgroundColor: slot.cssVar }"
                @click="updateProp('accent', slot.value as Accent)"
              />
            </div>
          </div>

          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">底色风格（tone）</span>
            <select
              :value="widget.props.tone ?? 'default'"
              data-prop-tone
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
              @change="updateProp('tone', ($event.target as HTMLSelectElement).value as Tone)"
            >
              <option value="default">标准卡片（default）</option>
              <option value="soft">柔光强调（soft）</option>
            </select>
          </label>
        </template>

        <!-- chart 属性 -->
        <template v-else-if="widget.type === 'chart'">
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">图表标题</span>
            <Input
              :model-value="widget.props.title"
              data-prop-title
              @update:model-value="(v) => updateProp('title', String(v))"
            />
          </label>

          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">图表形态（variant）</span>
            <select
              :value="widget.props.variant"
              data-prop-chart-variant
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
              @change="
                updateProp('variant', ($event.target as HTMLSelectElement).value as ChartVariant)
              "
            >
              <option value="column">纵向柱状图（column）</option>
              <option value="bar">横向条形图（bar）</option>
              <option value="line">趋势折线图（line）</option>
            </select>
          </label>

          <div class="flex flex-col gap-1.5 text-[12px]">
            <span class="font-[600]">主序列强调色（accent）</span>
            <div class="flex items-center gap-2">
              <button
                v-for="slot in ACCENT_SLOTS"
                :key="slot.value"
                type="button"
                :title="slot.label"
                class="size-7 rounded-full border-2 transition-transform"
                :class="
                  widget.props.accent === slot.value
                    ? 'scale-110 border-foreground'
                    : 'border-transparent'
                "
                :style="{ backgroundColor: slot.cssVar }"
                @click="updateProp('accent', slot.value as Accent)"
              />
            </div>
          </div>

          <label class="flex items-center gap-2 text-[12px]">
            <Checkbox
              :model-value="Boolean(widget.props.show_values)"
              @update:model-value="(v) => updateProp('show_values', Boolean(v))"
            />
            <span>在图形上展示数值标签</span>
          </label>

          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">高亮联动变量（可选）</span>
            <select
              :value="widget.props.highlight_variable_id ?? ''"
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
              @change="
                updateProp(
                  'highlight_variable_id',
                  ($event.target as HTMLSelectElement).value || null,
                )
              "
            >
              <option value="">无</option>
              <option v-for="v in store.variables" :key="v.id" :value="v.id">
                {{ v.label }} ({{ v.id }})
              </option>
            </select>
          </label>
        </template>

        <!-- donut 属性 -->
        <template v-else-if="widget.type === 'donut'">
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">环形图标题</span>
            <Input
              :model-value="widget.props.title"
              data-prop-title
              @update:model-value="(v) => updateProp('title', String(v))"
            />
          </label>
          <label class="flex items-center gap-2 text-[12px]">
            <Checkbox
              :model-value="Boolean(widget.props.show_values)"
              @update:model-value="(v) => updateProp('show_values', Boolean(v))"
            />
            <span>展示占比标签</span>
          </label>
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">高亮联动变量（可选）</span>
            <select
              :value="widget.props.highlight_variable_id ?? ''"
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
              @change="
                updateProp(
                  'highlight_variable_id',
                  ($event.target as HTMLSelectElement).value || null,
                )
              "
            >
              <option value="">无</option>
              <option v-for="v in store.variables" :key="v.id" :value="v.id">
                {{ v.label }} ({{ v.id }})
              </option>
            </select>
          </label>
        </template>

        <!-- table 属性 -->
        <template v-else-if="widget.type === 'table'">
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">表格标题</span>
            <Input
              :model-value="widget.props.title"
              data-prop-title
              @update:model-value="(v) => updateProp('title', String(v))"
            />
          </label>

          <div class="grid grid-cols-2 gap-2">
            <label class="flex flex-col gap-1 text-[12px]">
              <span class="font-[600]">行高密度</span>
              <select
                :value="widget.props.density ?? 'cozy'"
                data-prop-density
                class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
                @change="updateProp('density', ($event.target as HTMLSelectElement).value as Density)"
              >
                <option value="cozy">舒适（cozy）</option>
                <option value="compact">紧凑（compact）</option>
              </select>
            </label>
            <label class="flex flex-col gap-1 text-[12px]">
              <span class="font-[600]">每页行数</span>
              <Input
                type="number"
                min="1"
                max="200"
                :model-value="widget.props.page_size ?? 50"
                @update:model-value="
                  (v) => updateProp('page_size', Math.min(200, Math.max(1, Number(v) || 50)))
                "
              />
            </label>
          </div>

          <label class="flex items-center gap-2 text-[12px]">
            <Checkbox
              :model-value="Boolean(widget.props.amount_bold)"
              data-prop-amount-bold
              @update:model-value="(v) => updateProp('amount_bold', Boolean(v))"
            />
            <span>金额数值列加粗显示</span>
          </label>

          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">行内下钻按钮文案（留空不显示按钮）</span>
            <Input
              :model-value="widget.props.row_action_label ?? ''"
              placeholder="如：查看订单明细"
              data-prop-row-action-label
              @update:model-value="(v) => updateProp('row_action_label', String(v) || null)"
            />
          </label>

          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">高亮联动变量（可选）</span>
            <select
              :value="widget.props.highlight_variable_id ?? ''"
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
              @change="
                updateProp(
                  'highlight_variable_id',
                  ($event.target as HTMLSelectElement).value || null,
                )
              "
            >
              <option value="">无</option>
              <option v-for="v in store.variables" :key="v.id" :value="v.id">
                {{ v.label }} ({{ v.id }})
              </option>
            </select>
          </label>
        </template>

        <!-- filter_bar 属性 -->
        <template v-else-if="widget.type === 'filter_bar'">
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">筛选栏标题（可选）</span>
            <Input
              :model-value="widget.props.title ?? ''"
              @update:model-value="(v) => updateProp('title', String(v) || null)"
            />
          </label>
          <div class="flex flex-col gap-1.5">
            <div class="flex items-center justify-between">
              <span class="text-[12px] font-[600]">内含筛选控件</span>
              <Button
                type="button"
                size="mini"
                variant="outline"
                :disabled="store.variables.length === 0"
                @click="addFilterBarControl"
              >
                <Plus :size="11" aria-hidden="true" />
                添加
              </Button>
            </div>
            <div
              v-for="(ctrl, idx) in widget.props.controls"
              :key="idx"
              class="flex items-center gap-1.5"
            >
              <select
                :value="ctrl.kind"
                class="h-8 w-20 rounded-md border border-input bg-card px-1.5 text-[12px]"
                @change="
                  updateFilterBarControl(idx, {
                    kind: ($event.target as HTMLSelectElement).value as FilterControlKind,
                  })
                "
              >
                <option value="select">下拉</option>
                <option value="segment">分段</option>
                <option value="search">检索</option>
                <option value="month">月份</option>
              </select>
              <select
                :value="ctrl.variable_id"
                class="h-8 min-w-0 flex-1 rounded-md border border-input bg-card px-1.5 text-[12px]"
                @change="
                  updateFilterBarControl(idx, {
                    variable_id: ($event.target as HTMLSelectElement).value,
                  })
                "
              >
                <option v-for="v in store.variables" :key="v.id" :value="v.id">
                  {{ v.label }} ({{ v.id }})
                </option>
              </select>
              <Button
                type="button"
                size="icon"
                variant="ghost"
                class="size-7"
                :disabled="widget.props.controls.length <= 1"
                aria-label="移除控件"
                @click="removeFilterBarControl(idx)"
              >
                <Trash2 :size="12" aria-hidden="true" />
              </Button>
            </div>
          </div>
        </template>

        <!-- 单变量筛选控件属性 -->
        <template
          v-else-if="
            widget.type === 'select_filter' ||
              widget.type === 'segment_filter' ||
              widget.type === 'search_box'
          "
        >
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">标签文案</span>
            <Input
              :model-value="widget.props.label ?? ''"
              @update:model-value="(v) => updateProp('label', String(v) || null)"
            />
          </label>
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">占位提示</span>
            <Input
              :model-value="widget.props.placeholder ?? ''"
              @update:model-value="(v) => updateProp('placeholder', String(v) || null)"
            />
          </label>
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">绑定变量</span>
            <select
              :value="widget.props.variable_id"
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
              @change="updateProp('variable_id', ($event.target as HTMLSelectElement).value)"
            >
              <option :value="widget.props.variable_id">{{ widget.props.variable_id }}</option>
              <option
                v-for="v in otherVariables(widget.props.variable_id)"
                :key="v.id"
                :value="v.id"
              >
                {{ v.label }} ({{ v.id }})
              </option>
            </select>
          </label>
        </template>

        <!-- action 属性（严禁出现保存，仅允许刷新与下一页） -->
        <template v-else-if="widget.type === 'action'">
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">按钮文案</span>
            <Input
              :model-value="widget.props.label"
              data-prop-label
              @update:model-value="(v) => updateProp('label', String(v))"
            />
          </label>
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">按钮类型</span>
            <select
              :value="widget.props.kind ?? 'refresh'"
              data-prop-action-kind
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
              @change="updateProp('kind', ($event.target as HTMLSelectElement).value as ActionKind)"
            >
              <option value="refresh">刷新数据（refresh）</option>
              <option value="next_page">跳转下一页（next_page）</option>
            </select>
          </label>
        </template>
      </div>
    </div>
  </aside>
</template>
