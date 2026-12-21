<script setup lang="ts">
/**
 * 自研轻量多页看板动态渲染器（DashboardRenderer）：
 * - 设计态（design）、窗体内预览态（preview）、正式展示态（present）、只读分享态（share）共用同一渲染内核；
 * - 按 12 列自由栅格（CSS Grid，`span: 3~12`，`gap: 14px`，`row dense`）平权渲染全部 12 类已注册组件；
 * - 内置 Ajv 协议结构与语义复验：拒绝未知组件与脚本，将节点级绑定异常安全降级为清晰提示；
 * - 筛选状态、分页与持久化 Schema 完全解耦，支持多页方向感知切页与重置保留固定过滤。
 */
import { AlertTriangle, Layers } from '@lucide/vue'
import { computed, provide, ref, toRef, watch } from 'vue'
import {
  validateDashboardSchema,
  type DashboardDataAdapter,
  type DashboardNode,
  type DashboardSchema,
  type DatasetDescriptor,
  type FilterCondition,
  type ProtocolIssue,
  type RendererMode,
} from '@/protocol'
import {
  createApiDataAdapter,
  DASHBOARD_RUNTIME_KEY,
  type DashboardRuntimeContext,
} from './runtime'
import ActionButtonWidget from './widgets/ActionButtonWidget.vue'
import ChartWidget from './widgets/ChartWidget.vue'
import DataTableWidget from './widgets/DataTableWidget.vue'
import FilterBarWidget from './widgets/FilterBarWidget.vue'
import HeadingWidget from './widgets/HeadingWidget.vue'
import MetricCardWidget from './widgets/MetricCardWidget.vue'
import SearchInputWidget from './widgets/SearchInputWidget.vue'
import SegmentFilterWidget from './widgets/SegmentFilterWidget.vue'
import SelectFilterWidget from './widgets/SelectFilterWidget.vue'
import TextWidget from './widgets/TextWidget.vue'
import UnknownWidget from './widgets/UnknownWidget.vue'

interface Props {
  /** 待渲染的多页看板协议 JSON 对象。 */
  schema: DashboardSchema
  /** 运行模式：design 显示点选框与覆盖插槽；其余模式隐藏编辑控件。 @default 'preview' */
  mode?: RendererMode
  /** 受控激活页签 ID；未传时默认渲染首页并在内部维护切换。 */
  activePageId?: string
  /** 设计态下当前选中的组件 ID。 */
  selectedNodeId?: string | null
  /** 设计态 AI 变更定位触发双次光晕脉冲的组件 ID。 */
  flashingNodeId?: string | null
  /** 数据查询适配器；未传时默认直连后端 `/api/datasets/{id}/query`。 */
  dataAdapter?: DashboardDataAdapter
  /** 可选数据集元信息映射，用于前端同步检查列白名单与数值聚合语义。 */
  datasets?: Record<string, DatasetDescriptor>
  /** 是否在渲染器顶部显示多页页签切换条（单页时默认自动隐藏）。 @default true */
  showPageTabs?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  mode: 'preview',
  activePageId: '',
  selectedNodeId: null,
  flashingNodeId: null,
  showPageTabs: true,
})

const emit = defineEmits<{
  /** 页签切换时抛出新的页面 ID。 */
  'update:activePageId': [pageId: string]
  /** 设计态点击某组件时抛出组件 ID。 */
  'select-node': [nodeId: string]
  /** 每次协议校验完成时同步校验结果供外层工具栏展示。 */
  validated: [result: ReturnType<typeof validateDashboardSchema>]
}>()

const modeRef = toRef(props, 'mode')
const schemaRef = toRef(props, 'schema')
const selectedNodeRef = toRef(props, 'selectedNodeId')
const adapterRef = computed<DashboardDataAdapter>(() => props.dataAdapter ?? createApiDataAdapter())

// 前端 Ajv + 语义实时复验
const validationResult = computed(() => validateDashboardSchema(props.schema, props.datasets))

watch(
  validationResult,
  (res) => {
    emit('validated', res)
  },
  { immediate: true },
)

const issuesByNode = computed(() => {
  const map = new Map<string, ProtocolIssue[]>()
  for (const issue of validationResult.value.issues) {
    if (!issue.nodeId) continue
    const list = map.get(issue.nodeId)
    if (list) list.push(issue)
    else map.set(issue.nodeId, [issue])
  }
  return map
})

const globalStructuralErrors = computed(() =>
  validationResult.value.issues.filter((issue) => !issue.nodeId),
)

const internalPageId = ref<string>(props.activePageId || props.schema.pages?.[0]?.id || '')
const pageSlideDir = ref<'r' | 'l' | ''>('')
const lastPageIdx = ref(0)

watch(
  () => [props.activePageId, props.schema.pages],
  () => {
    const pages = props.schema.pages ?? []
    if (props.activePageId && pages.some((p) => p.id === props.activePageId)) {
      internalPageId.value = props.activePageId
      return
    }
    if (!pages.some((p) => p.id === internalPageId.value)) {
      internalPageId.value = pages[0]?.id ?? ''
    }
  },
  { immediate: true, deep: true },
)

const currentPage = computed(
  () =>
    props.schema.pages?.find((p) => p.id === internalPageId.value) ??
    props.schema.pages?.[0] ??
    null,
)

// 运行时筛选状态（按筛选节点 ID 隔离，与持久化 Schema 完全解耦）
const draftFilters = ref<Record<string, FilterCondition[]>>({})
const appliedFilters = ref<Record<string, FilterCondition[]>>({})
const queryEpoch = ref(0)
const resetEpoch = ref(0)
const distinctCache = new Map<string, Promise<string[]>>()

watch(
  () => [props.schema.defaultDatasetId, props.dataAdapter],
  () => {
    distinctCache.clear()
    queryEpoch.value += 1
  },
)

function setNodeFilters(sourceNodeId: string, conditions: FilterCondition[], immediate = false) {
  draftFilters.value = {
    ...draftFilters.value,
    [sourceNodeId]: conditions,
  }
  if (immediate) {
    appliedFilters.value = {
      ...appliedFilters.value,
      [sourceNodeId]: conditions,
    }
    queryEpoch.value += 1
  }
}

function commitQuery() {
  appliedFilters.value = { ...draftFilters.value }
  queryEpoch.value += 1
}

function resetFilters() {
  draftFilters.value = {}
  appliedFilters.value = {}
  resetEpoch.value += 1
  queryEpoch.value += 1
}

function switchPage(targetPageId: string) {
  const pages = props.schema.pages ?? []
  const nextIdx = pages.findIndex((p) => p.id === targetPageId)
  if (nextIdx < 0) return
  if (nextIdx !== lastPageIdx.value) {
    pageSlideDir.value = nextIdx > lastPageIdx.value ? 'r' : 'l'
    lastPageIdx.value = nextIdx
  }
  internalPageId.value = targetPageId
  emit('update:activePageId', targetPageId)
}

function getEffectiveFilters(
  node: DashboardNode,
  nodeFixedFilters?: FilterCondition[],
): FilterCondition[] {
  const merged: FilterCondition[] = [
    ...(props.schema.fixedFilters ?? []),
    ...(nodeFixedFilters ?? []),
  ]
  const listenIds = node.interactions?.listenTo
  const currentPageNodeIds = new Set((currentPage.value?.nodes ?? []).map((n) => n.id))

  for (const [sourceId, conds] of Object.entries(appliedFilters.value)) {
    if (!currentPageNodeIds.has(sourceId)) continue
    if (listenIds && listenIds.length > 0 && !listenIds.includes(sourceId)) continue
    merged.push(...conds)
  }
  return merged
}

function resolveDatasetId(node: DashboardNode): string | null {
  return node.datasetId ?? props.schema.defaultDatasetId ?? null
}

function getDatasetDescriptor(datasetId: string | null): DatasetDescriptor | undefined {
  if (!datasetId || !props.datasets) return undefined
  return props.datasets[datasetId]
}

async function fetchDistinctOptions(datasetId: string, field: string): Promise<string[]> {
  const key = `${datasetId}::${field}`
  let pending = distinctCache.get(key)
  if (!pending) {
    pending = adapterRef.value.distinctValues
      ? adapterRef.value.distinctValues(datasetId, field).catch(() => [])
      : Promise.resolve([])
    distinctCache.set(key, pending)
  }
  return pending
}

function selectNode(nodeId: string) {
  if (props.mode !== 'design') return
  emit('select-node', nodeId)
}

const runtime: DashboardRuntimeContext = {
  mode: modeRef,
  schema: schemaRef,
  activePageId: internalPageId,
  selectedNodeId: selectedNodeRef,
  queryEpoch,
  resetEpoch,
  dataAdapter: adapterRef,
  issuesByNode,
  setNodeFilters,
  commitQuery,
  resetFilters,
  switchPage,
  getEffectiveFilters,
  resolveDatasetId,
  getDatasetDescriptor,
  fetchDistinctOptions,
  selectNode,
}

provide(DASHBOARD_RUNTIME_KEY, runtime)

function clampSpan(span: unknown): number {
  const n = Number(span)
  if (!Number.isFinite(n)) return 12
  return Math.max(3, Math.min(12, Math.round(n)))
}

function unknownNodeType(node: unknown): string {
  if (node && typeof node === 'object' && 'type' in node) {
    return String((node as { type?: unknown }).type ?? 'unknown')
  }
  return 'unknown'
}

function cellClasses(node: DashboardNode): string[] {
  const list: string[] = []
  const isDesign = props.mode === 'design'
  const isSelected = isDesign && props.selectedNodeId === node.id
  const isTitle = node.type === 'heading'

  if (isSelected) list.push('as-tile-selected')
  if (props.flashingNodeId === node.id) list.push('as-tile-flash')

  if (isDesign) {
    list.push('cursor-pointer')
    if (isTitle) {
      if (isSelected) {
        list.push(
          'rounded-[14px] border border-solid border-primary bg-card shadow-[0_0_0_2px_color-mix(in_srgb,var(--primary)_28%,transparent)]',
        )
      } else {
        list.push(
          'rounded-[14px] border border-dashed border-[color-mix(in_srgb,var(--border)_65%,transparent)] bg-transparent hover:border-solid hover:border-[color-mix(in_srgb,var(--primary)_55%,var(--border))] hover:bg-card',
        )
      }
    } else if (isSelected) {
      list.push(
        'rounded-[14px] ring-1 ring-primary shadow-[0_0_0_2px_color-mix(in_srgb,var(--primary)_28%,transparent)]',
      )
    } else {
      list.push(
        'rounded-[14px] hover:-translate-y-[1.5px] hover:shadow-[0_8px_22px_rgba(18,24,54,0.06)]',
      )
    }
  }
  return list
}
</script>

<template>
  <div class="dashboard-renderer flex flex-col gap-3.5" :data-renderer-mode="props.mode">
    <!-- 严重协议结构错误安全横幅 -->
    <div v-if="globalStructuralErrors.length > 0" role="alert" class="as-err-box">
      <div class="mb-1.5 flex items-center gap-2 font-semibold">
        <AlertTriangle :size="15" class="shrink-0" />
        <span>页面协议存在 {{ globalStructuralErrors.length }} 项结构或语义异常</span>
      </div>
      <ul class="list-disc space-y-1 pl-5">
        <li v-for="(err, idx) in globalStructuralErrors" :key="idx">
          <code class="rounded bg-destructive/10 px-1 py-0.5 text-[11px]">{{ err.path }}</code>
          {{ err.message }}
        </li>
      </ul>
    </div>

    <!-- 多页页签切换栏（预览/展示/分享共用，单页自动隐藏） -->
    <div
      v-if="props.showPageTabs && (props.schema.pages?.length ?? 0) > 1"
      role="tablist"
      aria-label="看板页面切换"
      class="flex flex-wrap items-center gap-1.5 rounded-[12px] border border-border bg-card px-3.5 py-2 shadow-[var(--as-shadow-card)]"
    >
      <button
        v-for="p in props.schema.pages"
        :key="p.id"
        type="button"
        role="tab"
        :aria-selected="p.id === internalPageId"
        class="inline-flex cursor-pointer items-center gap-1.5 rounded-[8px] border px-3 py-1.5 text-[13px] font-medium transition-colors"
        :class="
          p.id === internalPageId
            ? 'border-[color-mix(in_srgb,var(--primary)_24%,transparent)] bg-accent font-semibold text-primary'
            : 'border-transparent text-muted-foreground hover:bg-secondary hover:text-foreground'
        "
        @click="switchPage(p.id)"
      >
        <Layers :size="14" />
        <span>{{ p.name }}</span>
      </button>
    </div>

    <!-- 空页提示 -->
    <div
      v-if="!currentPage || currentPage.nodes.length === 0"
      class="flex min-h-[240px] flex-col items-center justify-center gap-2 rounded-[14px] border border-dashed border-border bg-card/50 p-8 text-center text-sm text-muted-foreground"
    >
      <span>当前页面暂无组件</span>
      <span v-if="props.mode === 'design'" class="text-xs">
        可从左侧组件库按住组件拖入画布，或在对话栏描述需求自动生成
      </span>
    </div>

    <!-- 12 列自由栅格平权画布（grid-auto-flow: row dense） -->
    <div
      v-else
      :key="props.showPageTabs ? internalPageId : 'editor-board'"
      class="renderer-grid grid min-h-[160px] grid-flow-row-dense grid-cols-1 items-stretch gap-[14px] min-[861px]:grid-cols-12"
      :class="
        props.showPageTabs && pageSlideDir === 'r'
          ? 'as-anim-page-r'
          : props.showPageTabs && pageSlideDir === 'l'
            ? 'as-anim-page-l'
            : ''
      "
    >
      <div
        v-for="node in currentPage.nodes"
        :key="node.id"
        :data-node-id="node.id"
        :data-node-type="node.type"
        :style="{ '--node-span': String(clampSpan(node.span)) }"
        class="group/tile renderer-cell relative min-w-0 transition-all duration-200"
        :class="cellClasses(node)"
        @click="selectNode(node.id)"
      >
        <slot v-if="props.mode === 'design'" name="node-overlay" :node="node" />

        <HeadingWidget v-if="node.type === 'heading'" :node="node" />
        <TextWidget v-else-if="node.type === 'text'" :node="node" />
        <ActionButtonWidget v-else-if="node.type === 'action-button'" :node="node" />
        <FilterBarWidget v-else-if="node.type === 'filter-bar'" :node="node" />
        <SelectFilterWidget v-else-if="node.type === 'select-filter'" :node="node" />
        <SearchInputWidget v-else-if="node.type === 'search-input'" :node="node" />
        <SegmentFilterWidget v-else-if="node.type === 'segment-filter'" :node="node" />
        <MetricCardWidget v-else-if="node.type === 'metric-card'" :node="node" />
        <ChartWidget
          v-else-if="
            node.type === 'line-chart' || node.type === 'bar-chart' || node.type === 'pie-chart'
          "
          :node="node"
        />
        <DataTableWidget v-else-if="node.type === 'data-table'" :node="node" />
        <UnknownWidget v-else :node-type="unknownNodeType(node)" />
      </div>
    </div>
  </div>
</template>

<style scoped>
@media (min-width: 861px) {
  .renderer-cell {
    grid-column: span var(--node-span, 12) / span var(--node-span, 12);
  }
}
</style>
