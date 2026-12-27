<script setup lang="ts">
/**
 * 属性面板「数据绑定」分节（适用于 `kpi` / `chart` / `donut` / `table`）：
 * - 支持直接绑定草稿中已有查询计划的输出；
 * - 支持基于开放数据目录（含未开放给 AI 的字段）选择基表、维度/时间归并、指标（已确认口径或直接字段聚合 `sum`/`avg`/`count`/`count_distinct`）、
 *   明细列、时间窗与筛选字段，调用 `POST /api/v1/boards/{boardId}/draft/plans`（带 `If-Match`）生成或复用查询计划；
 * - 遇到 409 `STATE_CONFLICT` 且返回 `details.paths` 时弹出多路径选择弹窗并重提，生成后自动回写 `category` / `values` 等绑定。
 */
import {
  Button,
  Checkbox,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
} from '@agent-studio/ui'
import { LoaderCircle, Plus, Sparkles, Trash2 } from '@lucide/vue'
import { computed, reactive, ref, watch } from 'vue'
import { api, call, ifMatch } from '@/api/client'
import { isProblem } from '@/api/problem'
import type { components } from '@/api/schema'
import NoticeBar from '@/components/NoticeBar.vue'
import { showToast } from '@/composables/toast'
import type {
  ChartWidget,
  DonutWidget,
  KpiWidget,
  Plan,
  TableWidget,
  TimeUnit,
} from '@/protocol'
import { dimensionOutputs, numericMetricOutputs } from './helpers'
import type { DraftUpdatedPayload, PathCandidateOption } from './types'
import { useEditorStore } from './useEditorStore'

type Schemas = components['schemas']
type DataWidget = KpiWidget | ChartWidget | DonutWidget | TableWidget

/** EditorDataBindingSection 组件属性。 */
interface Props {
  /** 当前选中的数据组件。 */
  widget: DataWidget
  /** 当前来源的数据目录快照。 */
  catalog: Schemas['CatalogView'] | null
  /** 从左侧目录点选的快捷字段（若不为空，自动预填到对应槽位）。 */
  pickedField?: { tableId: string; field: Schemas['CatalogFieldView'] } | null
}

const props = withDefaults(defineProps<Props>(), {
  pickedField: null,
})

const emit = defineEmits<{
  /** 生成查询计划更新草稿修订号后通知宿主。 */
  planUpdated: [payload: DraftUpdatedPayload]
}>()

const store = useEditorStore()

/** 绑定模式：选择已有计划输出 或 从目录生成/更新查询计划。 */
const bindMode = ref<'existing' | 'generate'>('generate')

// ---------------------------------------------------------------- 模式 A：直接绑定已有计划

const boundPlanId = computed(() => props.widget.binding?.plan_id ?? '')
const boundPlan = computed<Plan | null>(
  () => store.plans.find((p) => p.id === boundPlanId.value) ?? null,
)
const availableDims = computed(() => dimensionOutputs(boundPlan.value))
const availableMetrics = computed(() => numericMetricOutputs(boundPlan.value))

function selectExistingPlan(planId: string) {
  if (!planId) {
    store.updateWidgetBinding(props.widget.id, null)
    return
  }
  const plan = store.plans.find((p) => p.id === planId)
  if (!plan) return
  const dims = dimensionOutputs(plan)
  const metrics = numericMetricOutputs(plan)

  if (props.widget.type === 'kpi') {
    const val = metrics[0]?.id ?? plan.outputs[0]?.id
    if (val) store.updateWidgetBinding(props.widget.id, { plan_id: plan.id, rows: 'total', value: val })
  } else if (props.widget.type === 'chart') {
    const cat = dims[0]?.id ?? plan.outputs[0]?.id
    const val = metrics[0]?.id ?? plan.outputs[0]?.id
    if (cat && val) {
      store.updateWidgetBinding(props.widget.id, {
        plan_id: plan.id,
        rows: 'groups',
        category: cat,
        values: [val],
      })
    }
  } else if (props.widget.type === 'donut') {
    const cat = dims[0]?.id ?? plan.outputs[0]?.id
    const val = metrics[0]?.id ?? plan.outputs[0]?.id
    if (cat && val) {
      store.updateWidgetBinding(props.widget.id, {
        plan_id: plan.id,
        rows: 'groups',
        category: cat,
        values: [val],
      })
    }
  } else if (props.widget.type === 'table') {
    const cols = plan.outputs.map((o) => o.id)
    if (cols.length) {
      store.updateWidgetBinding(props.widget.id, { plan_id: plan.id, rows: 'groups', columns: cols })
    }
  }
}

function setKpiValue(outputId: string) {
  if (props.widget.type !== 'kpi' || !boundPlanId.value || !outputId) return
  store.updateWidgetBinding(props.widget.id, {
    plan_id: boundPlanId.value,
    rows: 'total',
    value: outputId,
  })
}

function setChartCategory(outputId: string) {
  if ((props.widget.type !== 'chart' && props.widget.type !== 'donut') || !props.widget.binding) {
    return
  }
  store.updateWidgetBinding(props.widget.id, {
    ...props.widget.binding,
    category: outputId,
  })
}

function toggleChartValue(outputId: string, checked: boolean) {
  if ((props.widget.type !== 'chart' && props.widget.type !== 'donut') || !props.widget.binding) {
    return
  }
  if (props.widget.type === 'donut') {
    if (checked) {
      store.updateWidgetBinding(props.widget.id, { ...props.widget.binding, values: [outputId] })
    }
    return
  }
  const current = new Set(props.widget.binding.values)
  if (checked) {
    if (current.size >= 4) return
    current.add(outputId)
  } else if (current.size > 1) {
    current.delete(outputId)
  }
  store.updateWidgetBinding(props.widget.id, {
    ...props.widget.binding,
    values: Array.from(current),
  })
}

function toggleTableColumn(outputId: string, checked: boolean) {
  if (props.widget.type !== 'table' || !props.widget.binding) return
  const current = new Set(props.widget.binding.columns)
  if (checked) current.add(outputId)
  else if (current.size > 1) current.delete(outputId)
  store.updateWidgetBinding(props.widget.id, {
    ...props.widget.binding,
    columns: Array.from(current),
  })
}

// ---------------------------------------------------------------- 模式 B：生成 / 更新查询计划

const tables = computed<Schemas['CatalogTableView'][]>(() => props.catalog?.tables ?? [])
const allCatalogFields = computed<
  Array<{ tableId: string; tableName: string; field: Schemas['CatalogFieldView'] }>
>(() => {
  const out: Array<{ tableId: string; tableName: string; field: Schemas['CatalogFieldView'] }> = []
  for (const tbl of tables.value) {
    for (const field of tbl.fields) {
      out.push({ tableId: tbl.id, tableName: tbl.name, field })
    }
  }
  return out
})

const dateFields = computed(() =>
  allCatalogFields.value.filter(
    (item) => item.field.type === 'date' || item.field.type === 'datetime',
  ),
)

const planForm = reactive({
  baseTable: '',
  tableMode: 'aggregate' as 'aggregate' | 'detail',
  dimensionField: '',
  dimensionBucket: '' as '' | TimeUnit,
  metricKind: 'field' as 'caliber' | 'field',
  caliberId: '',
  metricField: '',
  metricAgg: 'sum' as Schemas['FieldMetricChoice']['agg'],
  detailColumns: [] as string[],
  timeField: '',
  timeUnit: 'month' as TimeUnit,
  timeOffset: 0,
  timeLength: 1,
  filters: [] as Array<{ field: string; type: 'member' | 'search' }>,
})

const generating = ref(false)
const planError = ref('')

/** 409 多路径歧义选择弹窗状态。 */
const pathDialogOpen = ref(false)
const pathCandidates = ref<PathCandidateOption[]>([])
const selectedPathIdx = ref(0)

// 初次加载目录或切换组件时自动设定合理默认选项
watch(
  () => [props.widget.id, tables.value.length] as const,
  () => {
    planError.value = ''
    if (props.widget.binding) {
      bindMode.value = 'existing'
    } else {
      bindMode.value = 'generate'
    }
    if (!planForm.baseTable && tables.value.length > 0) {
      planForm.baseTable = tables.value[0]!.id
    }
    if (!planForm.caliberId && (store.analysis.calibers?.length ?? 0) > 0) {
      planForm.caliberId = store.analysis.calibers![0]!.id
    }
  },
  { immediate: true },
)

// 从左侧数据目录点击字段时，按字段类型智能填入生成器表单
watch(
  () => props.pickedField,
  (picked) => {
    if (!picked) return
    bindMode.value = 'generate'
    if (!planForm.baseTable) planForm.baseTable = picked.tableId
    const t = picked.field.type
    if (props.widget.type === 'table' && planForm.tableMode === 'detail') {
      if (!planForm.detailColumns.includes(picked.field.id)) {
        planForm.detailColumns.push(picked.field.id)
      }
    } else if (t === 'decimal' || t === 'integer') {
      planForm.metricKind = 'field'
      planForm.metricField = picked.field.id
    } else if (t === 'date' || t === 'datetime') {
      planForm.timeField = picked.field.id
      if (!planForm.dimensionField) planForm.dimensionField = picked.field.id
    } else {
      planForm.dimensionField = picked.field.id
    }
  },
)

/** 若用户对文本字段选求和/平均，给出明确提前提醒（仍可提交由服务端 422 终审）。 */
const numericAggWarning = computed(() => {
  if (planForm.metricKind !== 'field' || !planForm.metricField) return ''
  if (planForm.metricAgg !== 'sum' && planForm.metricAgg !== 'avg') return ''
  const target = allCatalogFields.value.find((f) => f.field.id === planForm.metricField)
  if (!target) return ''
  if (target.field.type !== 'integer' && target.field.type !== 'decimal') {
    return `字段「${target.field.name}」不是数值类型，无法做求和或平均，请改选计数或数值字段。`
  }
  return ''
})

function toggleDetailColumn(fieldId: string, checked: boolean) {
  if (checked) {
    if (!planForm.detailColumns.includes(fieldId)) {
      planForm.detailColumns.push(fieldId)
    }
  } else {
    planForm.detailColumns = planForm.detailColumns.filter((id) => id !== fieldId)
  }
}

function addPlanFilter() {
  const firstField = allCatalogFields.value[0]?.field.id ?? ''
  planForm.filters.push({ field: firstField, type: 'member' })
}

function buildPlanRequest(chosenPaths?: Schemas['PlanPathChoice'][]): Schemas['DraftPlanRequest'] {
  const isDetail = props.widget.type === 'table' && planForm.tableMode === 'detail'
  const body: Schemas['DraftPlanRequest'] = {
    base_table: planForm.baseTable,
    chart_only: props.widget.type === 'chart' || props.widget.type === 'donut',
  }

  if (isDetail) {
    body.columns = [...planForm.detailColumns]
  } else {
    if (planForm.dimensionField && props.widget.type !== 'kpi') {
      body.dimension = {
        field: planForm.dimensionField,
        bucket: planForm.dimensionBucket || null,
      }
    }
    if (planForm.metricKind === 'caliber' && planForm.caliberId) {
      body.metric = { kind: 'caliber', caliber_id: planForm.caliberId }
    } else if (planForm.metricField) {
      body.metric = {
        kind: 'field',
        field: planForm.metricField,
        agg: planForm.metricAgg,
      }
    }
  }

  if (planForm.timeField) {
    body.time = {
      field: planForm.timeField,
      window: {
        unit: planForm.timeUnit,
        offset: Number(planForm.timeOffset) || 0,
        length: Math.max(1, Number(planForm.timeLength) || 1),
      },
    }
  }

  const validFilters = planForm.filters.filter((f) => f.field)
  if (validFilters.length) {
    body.filters = validFilters
  }
  if (chosenPaths && chosenPaths.length) {
    body.paths = chosenPaths
  }
  return body
}

function parseConflictPaths(raw: unknown): PathCandidateOption[] {
  if (!Array.isArray(raw)) return []
  return raw
    .map((item, idx) => {
      if (typeof item !== 'object' || item === null) return null
      const obj = item as Record<string, unknown>
      const relationIds = Array.isArray(obj.relation_ids)
        ? obj.relation_ids.map(String)
        : Array.isArray(obj.relations)
          ? obj.relations.map(String)
          : []
      const field = typeof obj.field === 'string' ? obj.field : planForm.dimensionField
      const label =
        typeof obj.label === 'string' && obj.label
          ? obj.label
          : relationIds.length
            ? `路径 ${idx + 1}：${relationIds.join(' → ')}`
            : `候选路径 #${idx + 1}`
      return { field, label, relation_ids: relationIds }
    })
    .filter((x): x is PathCandidateOption => x !== null)
}

/** 调用 `POST /boards/{boardId}/draft/plans` 生成或复用计划，并自动写入组件绑定。 */
async function submitGeneratePlan(chosenPaths?: Schemas['PlanPathChoice'][]) {
  if (generating.value) return
  if (!planForm.baseTable) {
    planError.value = '请先选择基表'
    return
  }
  const isDetail = props.widget.type === 'table' && planForm.tableMode === 'detail'
  if (isDetail && planForm.detailColumns.length === 0) {
    planError.value = '明细表至少选择一列输出字段'
    return
  }
  if (!isDetail) {
    if (planForm.metricKind === 'caliber' && !planForm.caliberId) {
      planError.value = '请选择一条已确认口径，或切换为直接选字段聚合'
      return
    }
    if (planForm.metricKind === 'field' && !planForm.metricField) {
      planError.value = '请选择要聚合的指标字段'
      return
    }
  }

  generating.value = true
  planError.value = ''
  try {
    const body = buildPlanRequest(chosenPaths)
    const created = await call(
      api.POST('/api/v1/boards/{board_id}/draft/plans', {
        params: {
          path: { board_id: store.boardId },
          header: ifMatch(store.etag),
        },
        body,
      }),
    )
    pathDialogOpen.value = false
    store.applyGeneratedPlan(props.widget.id, created)
    showToast(`已生成并绑定查询计划 ${created.plan.id}`)
    emit('planUpdated', {
      revision: created.revision,
      etag: `"${created.revision}"`,
      draft: store.draftSnapshot,
    })
  } catch (error) {
    if (isProblem(error, 'STATE_CONFLICT')) {
      const candidates = parseConflictPaths(error.details.paths)
      if (candidates.length > 0) {
        pathCandidates.value = candidates
        selectedPathIdx.value = 0
        pathDialogOpen.value = true
        return
      }
    }
    if (isProblem(error, 'REVISION_CONFLICT')) {
      store.setConflict({
        detail: error.detail,
        latestRevision:
          typeof error.details.revision === 'number' ? error.details.revision : null,
        updatedBy:
          typeof error.details.updated_by === 'string' ? error.details.updated_by : null,
      })
    }
    planError.value = isProblem(error) ? error.detail : '生成查询计划失败，请检查选项后重试'
  } finally {
    generating.value = false
  }
}

async function confirmSelectedPath() {
  const picked = pathCandidates.value[selectedPathIdx.value]
  if (!picked) return
  await submitGeneratePlan([
    {
      field: picked.field,
      label: picked.label,
      relation_ids: picked.relation_ids,
    },
  ])
}
</script>

<template>
  <div class="flex flex-col gap-3" data-editor-data-binding>
    <!-- 绑定方式切换 -->
    <div class="grid grid-cols-2 gap-1 rounded-lg border border-border bg-secondary/40 p-1">
      <button
        type="button"
        data-bind-mode="generate"
        class="rounded-md py-1 text-[12px] font-[600] transition-colors"
        :class="
          bindMode === 'generate'
            ? 'bg-card text-primary shadow-[var(--as-shadow-card)]'
            : 'text-muted-foreground hover:text-foreground'
        "
        @click="bindMode = 'generate'"
      >
        生成/更新计划
      </button>
      <button
        type="button"
        data-bind-mode="existing"
        class="rounded-md py-1 text-[12px] font-[600] transition-colors"
        :class="
          bindMode === 'existing'
            ? 'bg-card text-primary shadow-[var(--as-shadow-card)]'
            : 'text-muted-foreground hover:text-foreground'
        "
        @click="bindMode = 'existing'"
      >
        绑定已有计划 ({{ store.plans.length }})
      </button>
    </div>

    <!-- 模式 A：直接绑定已有计划输出 -->
    <div v-if="bindMode === 'existing'" class="flex flex-col gap-2.5">
      <label class="flex flex-col gap-1 text-[12px]">
        <span class="font-[600]">选择已有查询计划</span>
        <select
          :value="boundPlanId"
          data-existing-plan-select
          class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
          @change="selectExistingPlan(($event.target as HTMLSelectElement).value)"
        >
          <option value="">暂不绑定</option>
          <option v-for="plan in store.plans" :key="plan.id" :value="plan.id">
            {{ plan.title }} ({{ plan.id }})
          </option>
        </select>
      </label>

      <template v-if="boundPlan">
        <!-- KPI 输出 -->
        <template v-if="widget.type === 'kpi'">
          <NoticeBar v-if="!boundPlan.totals" tone="warn">
            该计划未开启总计行（`totals: true`），绑定到指标卡将无法通过保存校验。
          </NoticeBar>
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">总计数值输出</span>
            <select
              :value="widget.binding?.value ?? ''"
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
              @change="setKpiValue(($event.target as HTMLSelectElement).value)"
            >
              <option v-for="o in availableMetrics" :key="o.id" :value="o.id">
                {{ o.label }} ({{ o.id }})
              </option>
            </select>
          </label>
        </template>

        <!-- Chart / Donut 输出 -->
        <template v-else-if="widget.type === 'chart' || widget.type === 'donut'">
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">分类维度输出（category）</span>
            <select
              :value="widget.binding?.category ?? ''"
              data-binding-category-select
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
              @change="setChartCategory(($event.target as HTMLSelectElement).value)"
            >
              <option v-for="o in availableDims" :key="o.id" :value="o.id">
                {{ o.label }} ({{ o.id }})
              </option>
            </select>
          </label>

          <div class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">
              数值指标输出（values{{ widget.type === 'donut' ? '，单选' : '，1–4 项' }}）
            </span>
            <label
              v-for="o in availableMetrics"
              :key="o.id"
              class="flex items-center gap-2 rounded-lg border border-border bg-secondary/40 px-2.5 py-1.5"
            >
              <Checkbox
                :model-value="Boolean(widget.binding?.values.includes(o.id))"
                @update:model-value="(v) => toggleChartValue(o.id, Boolean(v))"
              />
              <span>{{ o.label }}</span>
              <span class="ml-auto font-mono text-[11px] text-muted-foreground">{{ o.id }}</span>
            </label>
          </div>
        </template>

        <!-- Table 输出列 -->
        <template v-else-if="widget.type === 'table'">
          <div class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">展示列（columns）</span>
            <label
              v-for="o in boundPlan.outputs"
              :key="o.id"
              class="flex items-center gap-2 rounded-lg border border-border bg-secondary/40 px-2.5 py-1.5"
            >
              <Checkbox
                :model-value="Boolean(widget.binding?.columns.includes(o.id))"
                @update:model-value="(v) => toggleTableColumn(o.id, Boolean(v))"
              />
              <span>{{ o.label }}</span>
              <span class="ml-auto font-mono text-[11px] text-muted-foreground">{{ o.id }}</span>
            </label>
          </div>
        </template>
      </template>
    </div>

    <!-- 模式 B：从数据目录生成 / 更新查询计划 -->
    <div v-else class="flex flex-col gap-2.5" data-plan-generator-form>
      <label class="flex flex-col gap-1 text-[12px]">
        <span class="font-[600]">基表（base_table）</span>
        <select
          v-model="planForm.baseTable"
          data-plan-base-table
          class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
        >
          <option value="">请选择基表</option>
          <option v-for="t in tables" :key="t.id" :value="t.id">
            {{ t.name }}{{ !t.ai_visible ? '（仅手动）' : '' }}
          </option>
        </select>
      </label>

      <!-- 表格组件可切换聚合统计 / 逐行明细 -->
      <div v-if="widget.type === 'table'" class="grid grid-cols-2 gap-1.5">
        <Button
          type="button"
          size="mini"
          :variant="planForm.tableMode === 'aggregate' ? 'default' : 'outline'"
          @click="planForm.tableMode = 'aggregate'"
        >
          分组汇总表
        </Button>
        <Button
          type="button"
          size="mini"
          :variant="planForm.tableMode === 'detail' ? 'default' : 'outline'"
          @click="planForm.tableMode = 'detail'"
        >
          逐行明细表
        </Button>
      </div>

      <!-- 明细列选择 -->
      <template v-if="widget.type === 'table' && planForm.tableMode === 'detail'">
        <div class="flex flex-col gap-1 text-[12px]">
          <span class="font-[600]">明细列（columns）</span>
          <div class="flex max-h-40 flex-col gap-1 overflow-y-auto rounded-lg border border-border p-2">
            <label
              v-for="item in allCatalogFields"
              :key="item.field.id"
              class="flex items-center gap-2 text-[12px]"
            >
              <Checkbox
                :model-value="planForm.detailColumns.includes(item.field.id)"
                @update:model-value="(v) => toggleDetailColumn(item.field.id, Boolean(v))"
              />
              <span class="truncate">{{ item.tableName }}.{{ item.field.name }}</span>
            </label>
          </div>
        </div>
      </template>

      <!-- 聚合维度 + 指标 -->
      <template v-else>
        <div v-if="widget.type !== 'kpi'" class="grid grid-cols-1 gap-2">
          <label class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">分组维度字段</span>
            <select
              v-model="planForm.dimensionField"
              data-plan-dimension-field
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
            >
              <option value="">不分组</option>
              <option
                v-for="item in allCatalogFields"
                :key="item.field.id"
                :value="item.field.id"
              >
                {{ item.tableName }}.{{ item.field.name }}
              </option>
            </select>
          </label>

          <label v-if="planForm.dimensionField" class="flex flex-col gap-1 text-[12px]">
            <span class="font-[600]">时间周期归并（可选）</span>
            <select
              v-model="planForm.dimensionBucket"
              data-plan-dimension-bucket
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
            >
              <option value="">按原值分组</option>
              <option value="day">按日</option>
              <option value="week">按周</option>
              <option value="month">按月</option>
              <option value="quarter">按季</option>
              <option value="year">按年</option>
            </select>
          </label>
        </div>

        <!-- 指标来源切换：已确认口径 / 直接选字段聚合 -->
        <div class="flex flex-col gap-2 rounded-xl border border-border bg-secondary/25 p-2.5">
          <div class="grid grid-cols-2 gap-1">
            <Button
              type="button"
              size="mini"
              :variant="planForm.metricKind === 'field' ? 'default' : 'outline'"
              data-metric-kind-field
              @click="planForm.metricKind = 'field'"
            >
              选字段聚合
            </Button>
            <Button
              type="button"
              size="mini"
              :variant="planForm.metricKind === 'caliber' ? 'default' : 'outline'"
              data-metric-kind-caliber
              @click="planForm.metricKind = 'caliber'"
            >
              用已确认口径
            </Button>
          </div>

          <template v-if="planForm.metricKind === 'caliber'">
            <select
              v-model="planForm.caliberId"
              data-plan-caliber-select
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
            >
              <option value="">请选择口径</option>
              <option
                v-for="cb in store.analysis.calibers ?? []"
                :key="cb.id"
                :value="cb.id"
              >
                {{ cb.term }} ({{ cb.id }})
              </option>
            </select>
          </template>
          <template v-else>
            <select
              v-model="planForm.metricField"
              data-plan-metric-field
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
            >
              <option value="">请选择指标字段</option>
              <option
                v-for="item in allCatalogFields"
                :key="item.field.id"
                :value="item.field.id"
              >
                {{ item.tableName }}.{{ item.field.name }} ({{ item.field.type }})
              </option>
            </select>
            <select
              v-model="planForm.metricAgg"
              data-plan-metric-agg
              class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
            >
              <option value="sum">求和（sum）</option>
              <option value="avg">平均值（avg）</option>
              <option value="count">计数（count）</option>
              <option value="count_distinct">去重计数（count_distinct）</option>
            </select>
          </template>

          <NoticeBar v-if="numericAggWarning" tone="warn">{{ numericAggWarning }}</NoticeBar>
        </div>
      </template>

      <!-- 归期时间窗（可选） -->
      <div class="flex flex-col gap-1.5 rounded-xl border border-border bg-secondary/25 p-2.5">
        <span class="text-[12px] font-[600]">归期时间窗（可选）</span>
        <select
          v-model="planForm.timeField"
          data-plan-time-field
          class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
        >
          <option value="">不限定时间窗</option>
          <option v-for="item in dateFields" :key="item.field.id" :value="item.field.id">
            {{ item.tableName }}.{{ item.field.name }}
          </option>
        </select>

        <div v-if="planForm.timeField" class="grid grid-cols-3 gap-1.5">
          <select
            v-model="planForm.timeUnit"
            class="h-8 rounded-md border border-input bg-card px-1.5 text-[12px]"
          >
            <option value="day">日</option>
            <option value="week">周</option>
            <option value="month">月</option>
            <option value="quarter">季</option>
            <option value="year">年</option>
          </select>
          <Input
            v-model.number="planForm.timeOffset"
            type="number"
            placeholder="偏移"
            title="相对当前周期偏移量，0 表示本周期，-1 表示上周期"
            class="h-8 text-[12px]"
          />
          <Input
            v-model.number="planForm.timeLength"
            type="number"
            min="1"
            placeholder="长度"
            title="向前跨越周期数"
            class="h-8 text-[12px]"
          />
        </div>
      </div>

      <!-- 筛选参数字段（可选） -->
      <div class="flex flex-col gap-1.5">
        <div class="flex items-center justify-between">
          <span class="text-[12px] font-[600]">页面筛选参数（可选）</span>
          <Button type="button" size="mini" variant="outline" @click="addPlanFilter">
            <Plus :size="11" aria-hidden="true" />
            加筛选字段
          </Button>
        </div>
        <div
          v-for="(flt, idx) in planForm.filters"
          :key="idx"
          class="flex items-center gap-1.5"
        >
          <select
            v-model="flt.field"
            class="h-8 min-w-0 flex-1 rounded-md border border-input bg-card px-1.5 text-[12px]"
          >
            <option v-for="item in allCatalogFields" :key="item.field.id" :value="item.field.id">
              {{ item.tableName }}.{{ item.field.name }}
            </option>
          </select>
          <select
            v-model="flt.type"
            class="h-8 w-20 rounded-md border border-input bg-card px-1.5 text-[12px]"
          >
            <option value="member">成员</option>
            <option value="search">检索</option>
          </select>
          <Button
            type="button"
            size="icon"
            variant="ghost"
            class="size-7"
            aria-label="移除筛选字段"
            @click="planForm.filters.splice(idx, 1)"
          >
            <Trash2 :size="12" aria-hidden="true" />
          </Button>
        </div>
      </div>

      <NoticeBar v-if="planError" tone="danger" data-plan-error>{{ planError }}</NoticeBar>

      <Button
        type="button"
        size="sm"
        data-generate-plan-btn
        :disabled="generating || !planForm.baseTable"
        @click="submitGeneratePlan()"
      >
        <LoaderCircle v-if="generating" :size="13" class="animate-spin" aria-hidden="true" />
        <Sparkles v-else :size="13" aria-hidden="true" />
        {{ generating ? '正在生成计划…' : '生成/更新查询计划' }}
      </Button>
    </div>

    <!-- 409 多路径歧义选择弹窗 -->
    <Dialog v-model:open="pathDialogOpen">
      <DialogContent class="sm:max-w-[480px]">
        <div class="flex flex-col gap-3.5" data-path-picker-dialog>
          <DialogHeader>
            <DialogTitle>选择关联路径</DialogTitle>
            <DialogDescription>
              所选表之间存在多条已确认关联路径，请明确指定本次统计采用的业务路径后重新提交。
            </DialogDescription>
          </DialogHeader>

          <div class="flex flex-col gap-2">
            <label
              v-for="(option, idx) in pathCandidates"
              :key="idx"
              :data-path-option="idx"
              class="flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 text-[12.5px] transition-colors"
              :class="
                selectedPathIdx === idx
                  ? 'border-primary bg-accent/60'
                  : 'border-border bg-card hover:bg-secondary/50'
              "
            >
              <input
                v-model="selectedPathIdx"
                type="radio"
                :value="idx"
                name="plan_path_choice"
                class="mt-0.5"
              />
              <div class="flex flex-col gap-0.5">
                <span class="font-[650] text-foreground">{{ option.label }}</span>
                <span class="font-mono text-[11px] text-muted-foreground">
                  {{ option.relation_ids.join(' → ') }}
                </span>
              </div>
            </label>
          </div>

          <DialogFooter>
            <Button type="button" variant="outline" :disabled="generating" @click="pathDialogOpen = false">
              取消
            </Button>
            <Button
              type="button"
              data-confirm-path-choice
              :disabled="generating"
              @click="confirmSelectedPath"
            >
              <LoaderCircle v-if="generating" :size="13" class="animate-spin" aria-hidden="true" />
              按此路径生成计划
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>
  </div>
</template>
