<script setup lang="ts">
/**
 * 低代码编辑器左侧栏：
 * - 页签一「组件库」：展示全部 11 种协议组件，支持点击插入或拖拽到 12 列画布；
 * - 页签二「数据目录」：展示 `GET /api/v1/sources/{sourceId}/catalog` 返回的开放表与字段，
 *   未勾选「允许 AI 使用」的字段照常可供人工手动选用。
 */
import { Input } from '@agent-studio/ui'
import {
  BarChart3,
  Database,
  Filter,
  Heading,
  LayoutGrid,
  ListFilter,
  MousePointerClick,
  PieChart,
  Search,
  SlidersHorizontal,
  Table2,
  Text,
  TrendingUp,
} from '@lucide/vue'
import { computed, ref, type Component } from 'vue'
import type { components } from '@/api/schema'
import ErrorState from '@/components/ErrorState.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { fieldTypeLabel, tablePhysicalLabel } from '@/features/catalog/format'
import type { ChartVariant, WidgetType } from '@/protocol'
import { DRAG_WIDGET_MIME, WIDGET_LIBRARY, type WidgetLibraryItem } from './types'

type Schemas = components['schemas']

/** EditorLeftSidebar 组件属性。 */
interface Props {
  panel?: 'palette' | 'catalog'
  /** 数据目录快照（来自 `GET /sources/{sourceId}/catalog`）。 */
  catalog: Schemas['CatalogView'] | null
  /** 目录是否正在加载。 */
  catalogLoading?: boolean
  /** 目录加载失败错误对象。 */
  catalogError?: unknown
}

const props = withDefaults(defineProps<Props>(), {
  catalogLoading: false,
})

const emit = defineEmits<{
  /** 用户点击某个组件条目将其添加到当前页。 */
  addWidget: [type: WidgetType, chartVariant?: ChartVariant]
  /** 用户点击数据目录中的字段以快捷带入右侧绑定表单。 */
  pickField: [payload: { tableId: string; field: Schemas['CatalogFieldView'] }]
  /** 重试加载数据目录。 */
  retryCatalog: []
}>()

const activeTab = ref<'palette' | 'catalog'>('palette')
const catalogSearch = ref('')

const WIDGET_ICONS: Record<WidgetType, Component> = {
  heading: Heading,
  text: Text,
  action: MousePointerClick,
  kpi: TrendingUp,
  chart: BarChart3,
  donut: PieChart,
  table: Table2,
  filter_bar: SlidersHorizontal,
  select_filter: ListFilter,
  segment_filter: Filter,
  search_box: Search,
}

const GROUPS: ReadonlyArray<{
  key: WidgetLibraryItem['group']
  label: string
}> = [
  { key: 'display', label: '基础展示' },
  { key: 'data', label: '数据图表' },
  { key: 'filter', label: '筛选控件' },
]

function itemsOfGroup(group: WidgetLibraryItem['group']): WidgetLibraryItem[] {
  return WIDGET_LIBRARY.filter((item) => item.group === group)
}

function onDragStart(event: DragEvent, item: WidgetLibraryItem) {
  if (!event.dataTransfer) return
  event.dataTransfer.effectAllowed = 'copy'
  event.dataTransfer.setData(
    DRAG_WIDGET_MIME,
    JSON.stringify({ type: item.type, chartVariant: item.chartVariant }),
  )
}

const filteredTables = computed<Schemas['CatalogTableView'][]>(() => {
  const tables = props.catalog?.tables ?? []
  const q = catalogSearch.value.trim().toLowerCase()
  if (!q) return tables
  return tables
    .map((table) => {
      const tableMatched =
        table.name.toLowerCase().includes(q) ||
        (table.physical_name?.toLowerCase().includes(q) ?? false)
      if (tableMatched) return table
      const matchedFields = table.fields.filter(
        (f) => f.name.toLowerCase().includes(q) || f.physical_name.toLowerCase().includes(q),
      )
      return matchedFields.length ? { ...table, fields: matchedFields } : null
    })
    .filter((t): t is Schemas['CatalogTableView'] => t !== null)
})
</script>

<template>
  <aside
    class="flex min-h-0 flex-col overflow-hidden border-r border-border bg-card"
    data-editor-left-sidebar
  >
    <!-- 左侧栏双页签切换 -->
    <nav v-if="!panel"
      role="tablist"
      aria-label="左侧编辑器工具面板"
      class="grid shrink-0 grid-cols-2 border-b border-border bg-secondary/40 p-1.5"
    >
      <button
        type="button"
        role="tab"
        :aria-selected="activeTab === 'palette'"
        data-left-tab="palette"
        class="flex items-center justify-center gap-1.5 rounded-lg py-1.5 text-[12.5px] font-[620] transition-colors"
        :class="
          activeTab === 'palette'
            ? 'bg-card text-primary shadow-[var(--as-shadow-card)]'
            : 'text-muted-foreground hover:text-foreground'
        "
        @click="activeTab = 'palette'"
      >
        <LayoutGrid :size="14" aria-hidden="true" />
        组件库 (11)
      </button>

      <button
        type="button"
        role="tab"
        :aria-selected="activeTab === 'catalog'"
        data-left-tab="catalog"
        class="flex items-center justify-center gap-1.5 rounded-lg py-1.5 text-[12.5px] font-[620] transition-colors"
        :class="
          activeTab === 'catalog'
            ? 'bg-card text-primary shadow-[var(--as-shadow-card)]'
            : 'text-muted-foreground hover:text-foreground'
        "
        @click="activeTab = 'catalog'"
      >
        <Database :size="14" aria-hidden="true" />
        数据目录
      </button>
    </nav>

    <div v-if="panel" class="flex h-11 shrink-0 items-center justify-between border-b border-border px-3 text-[13px] font-semibold">
      {{ panel === 'palette' ? '组件库' : '数据目录' }}
      <slot />
    </div>
    <!-- 页签 1：11 种协议组件库 -->
    <div v-if="(panel ?? activeTab) === 'palette'" class="scroll-area flex flex-1 flex-col gap-4 p-3" data-widget-palette>
      <p class="m-0 text-[11.5px] text-muted-foreground">
        点击或拖拽组件至中间 12 列画布；无需调用 AI 即可完整编排页面。
      </p>

      <section v-for="group in GROUPS" :key="group.key" class="flex flex-col gap-1.5">
        <h3 class="m-0 text-[11.5px] font-[700] tracking-wide text-muted-foreground">
          {{ group.label }}
        </h3>
        <div class="flex flex-col gap-1.5">
          <button
            v-for="item in itemsOfGroup(group.key)"
            :key="item.type"
            type="button"
            draggable="true"
            :data-palette-widget="item.type"
            class="flex items-start gap-2.5 rounded-xl border border-border bg-secondary/35 px-2.5 py-2 text-left transition-colors hover:border-primary/40 hover:bg-accent/60"
            @click="emit('addWidget', item.type, item.chartVariant)"
            @dragstart="(e) => onDragStart(e, item)"
          >
            <span
              class="mt-0.5 grid size-7 shrink-0 place-items-center rounded-lg bg-accent text-primary"
            >
              <component :is="WIDGET_ICONS[item.type]" :size="15" aria-hidden="true" />
            </span>
            <span class="flex min-w-0 flex-1 flex-col gap-0.5">
              <span class="text-[12.5px] font-[650] text-foreground">{{ item.label }}</span>
              <span class="text-[11px] leading-[1.35] text-muted-foreground">
                {{ item.description }}
              </span>
            </span>
          </button>
        </div>
      </section>
    </div>

    <!-- 页签 2：已开放表与字段数据目录（含未给 AI 的手动可用字段） -->
    <div v-else class="flex min-h-0 flex-1 flex-col overflow-hidden p-3" data-editor-catalog-panel>
      <div class="mb-2.5 shrink-0">
        <Input
          v-model="catalogSearch"
          data-catalog-search
          placeholder="搜索表名或字段…"
          class="h-8 text-[12.5px]"
        />
        <p class="m-0 mt-1.5 text-[11px] text-muted-foreground">
          标有「仅手动」的字段未开放给 AI，仍可在低代码编辑器中直接绑定使用。
        </p>
      </div>

      <SkeletonBlock
        v-if="catalogLoading && !catalog"
        :lines="5"
        :line-height="22"
        label="正在加载数据目录"
      />

      <ErrorState
        v-else-if="catalogError"
        :error="catalogError"
        compact
        @retry="emit('retryCatalog')"
      />

      <div v-else-if="filteredTables.length === 0" class="py-6 text-center text-[12px] text-muted-foreground">
        暂无匹配的表或字段
      </div>

      <div v-else class="scroll-area flex flex-1 flex-col gap-2.5">
        <div
          v-for="table in filteredTables"
          :key="table.id"
          :data-catalog-table="table.id"
          class="rounded-xl border border-border bg-secondary/25 p-2.5"
        >
          <div class="mb-1.5 flex flex-wrap items-center justify-between gap-1">
            <span class="truncate text-[12.5px] font-[700] text-foreground">
              {{ table.name }}
            </span>
            <div class="flex items-center gap-1">
              <StatusBadge v-if="!table.ai_visible" tone="neutral">仅手动</StatusBadge>
              <StatusBadge v-if="table.allow_detail" tone="info">可明细</StatusBadge>
            </div>
          </div>
          <p class="m-0 mb-2 truncate font-mono text-[11px] text-muted-foreground">
            {{ tablePhysicalLabel(table) }}
          </p>

          <ul class="m-0 flex list-none flex-col gap-1 p-0">
            <li v-for="field in table.fields" :key="field.id">
              <button
                type="button"
                :data-catalog-field="field.id"
                class="flex w-full items-center justify-between gap-1.5 rounded-lg border border-transparent bg-card px-2 py-1 text-left text-[12px] transition-colors hover:border-primary/40 hover:bg-accent/50"
                @click="emit('pickField', { tableId: table.id, field })"
              >
                <span class="min-w-0 truncate font-[550] text-foreground">
                  {{ field.name }}
                </span>
                <span class="flex shrink-0 items-center gap-1 text-[10.5px] text-muted-foreground">
                  <span
                    v-if="!field.ai_visible"
                    class="rounded border border-border bg-secondary px-1 py-0.2"
                  >
                    仅手动
                  </span>
                  <span>{{ fieldTypeLabel(field.type) }}</span>
                </span>
              </button>
            </li>
          </ul>
        </div>
      </div>
    </div>
  </aside>
</template>
