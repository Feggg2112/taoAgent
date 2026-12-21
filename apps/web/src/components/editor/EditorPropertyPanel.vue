<script setup lang="ts">
/**
 * 编辑器右侧单页属性检查器（280px，一屏直达无多 Tab）：
 * - 顶部组件身份头（34×34 图标框 + 类型名 + 页内序号 + 复制/删除/关闭）；
 * - 通用标题 + 按类型动态切换的数据与形态配置（含文本字段选数值聚合 `.as-err-box` 实时拦截）；
 * - 12 列自由栅格快捷预设 `.as-seg` + `3~12` 连续滑块 `.as-col-slider`；
 * - 底部顺序上移/下移与单组件「恢复默认」。
 */
import {
  Button,
  Checkbox,
  FormField,
  Input,
  Label,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Textarea,
} from '@agent-studio/ui'
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  BarChart3,
  ChartLine,
  ChartPie,
  Copy,
  Filter,
  Heading,
  ListFilter,
  MousePointerClick,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Table2,
  Trash2,
  Type,
  Wallet,
  X,
} from '@lucide/vue'
import { computed, ref, watch, type Component } from 'vue'
import {
  COMPONENT_REGISTRY_MAP,
  FILTER_NODE_TYPES,
  NUMERIC_AGGREGATE_OPS,
  SPAN_PRESETS,
  type AggregateOp,
  type DashboardNode,
} from '@/protocol'
import { useDashboardEditorStore } from '@/stores/editor'

const emit = defineEmits<{
  /** 请求删除当前节点（由外层处理联动依赖阻断弹窗）。 */
  'request-delete': [nodeId: string]
  /** 请求关闭右侧属性检查器。 */
  close: []
}>()

const editor = useDashboardEditorStore()
const bindingWarning = ref('')

const node = computed<DashboardNode | null>(() => editor.selectedNode)

const nodeIndex = computed(() => {
  if (!node.value || !editor.currentPage) return -1
  return editor.currentPage.nodes.findIndex((n) => n.id === node.value?.id)
})

const totalNodesInPage = computed(() => editor.currentPage?.nodes.length ?? 0)

watch(
  () => node.value?.id,
  () => {
    bindingWarning.value = ''
  },
)

const iconMap: Record<string, Component> = {
  Heading,
  Type,
  MousePointerClick,
  ListFilter,
  Filter,
  Search,
  SlidersHorizontal,
  Wallet,
  ChartLine,
  BarChart3,
  ChartPie,
  Table2,
}

const nodeIcon = computed(() => {
  if (!node.value) return Type
  const key = COMPONENT_REGISTRY_MAP[node.value.type]?.icon || 'Type'
  return iconMap[key] || Type
})

const isSingleFilterNode = computed(
  () =>
    node.value?.type === 'select-filter' ||
    node.value?.type === 'search-input' ||
    node.value?.type === 'segment-filter',
)

const singleFilterField = computed(() =>
  node.value &&
  (node.value.type === 'select-filter' ||
    node.value.type === 'search-input' ||
    node.value.type === 'segment-filter')
    ? node.value.props.field
    : '',
)

const isDataWidgetNode = computed(
  () =>
    node.value?.type === 'metric-card' ||
    node.value?.type === 'line-chart' ||
    node.value?.type === 'bar-chart' ||
    node.value?.type === 'pie-chart' ||
    node.value?.type === 'data-table',
)

const fieldList = computed(() => editor.activeDatasetDescriptor?.schema ?? [])
const filterNodesInPage = computed(() =>
  (editor.currentPage?.nodes ?? []).filter(
    (n) => n.id !== node.value?.id && FILTER_NODE_TYPES.has(n.type),
  ),
)

const aggOptions: Array<{ value: AggregateOp; label: string }> = [
  { value: 'sum', label: '求和' },
  { value: 'avg', label: '平均值' },
  { value: 'count', label: '计数' },
  { value: 'distinct', label: '去重' },
  { value: 'min', label: '最小' },
  { value: 'max', label: '最大' },
]

function isNumericField(fieldName: string | null | undefined): boolean {
  if (!fieldName) return false
  const meta = fieldList.value.find((f) => f.name === fieldName)
  return !meta || meta.type === 'number'
}

/** 校验并更新指标卡或图表的聚合方式/字段，拦截非数值列做数值聚合。 */
function updateMetricAggregation(nextOp: AggregateOp, nextField: string | null | undefined) {
  if (!node.value) return
  if (NUMERIC_AGGREGATE_OPS.has(nextOp) && nextField && !isNumericField(nextField)) {
    bindingWarning.value = `字段「${nextField}」为文本类型，不支持「${nextOp === 'sum' ? '求和' : nextOp === 'avg' ? '平均值' : nextOp}」数值聚合；已保留原合法配置，请改选数值字段或「计数」。`
    return
  }
  bindingWarning.value = ''
  editor.mutateNode(node.value.id, (target) => {
    if (target.type === 'metric-card') {
      target.props.op = nextOp
      target.props.field =
        nextOp === 'count' && !nextField ? null : (nextField ?? target.props.field)
    } else if (
      target.type === 'line-chart' ||
      target.type === 'bar-chart' ||
      target.type === 'pie-chart'
    ) {
      target.props.metric.op = nextOp
      target.props.metric.field =
        nextOp === 'count' && !nextField ? null : (nextField ?? target.props.metric.field)
    }
  })
}

function toggleListenFilter(filterNodeId: string) {
  if (!node.value) return
  editor.mutateNode(node.value.id, (target) => {
    const list = new Set(target.interactions?.listenTo ?? [])
    if (list.has(filterNodeId)) list.delete(filterNodeId)
    else list.add(filterNodeId)
    target.interactions = {
      ...(target.interactions ?? {}),
      listenTo: Array.from(list),
    }
  })
}

function toggleTableColumn(fieldName: string) {
  if (!node.value || node.value.type !== 'data-table') return
  editor.mutateNode(node.value.id, (target) => {
    if (target.type !== 'data-table') return
    const exists = target.props.columns.some((c) => c.field === fieldName)
    if (exists) {
      if (target.props.columns.length <= 1) return
      target.props.columns = target.props.columns.filter((c) => c.field !== fieldName)
    } else {
      target.props.columns.push({ field: fieldName, label: fieldName })
    }
  })
}

function toggleAmountBold(checked: boolean) {
  if (!node.value || node.value.type !== 'data-table') return
  editor.mutateNode(node.value.id, (target) => {
    if (target.type !== 'data-table') return
    const amountCol =
      target.props.columns.find((c) => /金额|额|价|收入|利润/.test(c.field)) ??
      target.props.columns[target.props.columns.length - 1]
    if (amountCol) {
      amountCol.bold = checked
    }
  })
}

const isAmountColBold = computed(() => {
  if (!node.value || node.value.type !== 'data-table') return false
  const amountCol =
    node.value.props.columns.find((c) => /金额|额|价|收入|利润/.test(c.field)) ??
    node.value.props.columns[node.value.props.columns.length - 1]
  return Boolean(amountCol?.bold)
})

function resetCurrentNodeDefaults() {
  if (!node.value) return
  const defSpan = COMPONENT_REGISTRY_MAP[node.value.type]?.defaultSpan ?? 6
  editor.updateNodeSpan(node.value.id, defSpan)
}
</script>

<template>
  <div
    v-if="!node"
    class="flex h-full flex-col items-center justify-center p-6 text-center text-xs text-muted-foreground"
  >
    点击画布中任意组件，在此直接调整列宽、数据绑定与展示属性。
  </div>

  <div v-else class="flex h-full flex-col overflow-hidden bg-card">
    <!-- 1. 组件身份头（34×34 图标框 + 类型名 + 页内序号 + 复制/删除/关闭） -->
    <div class="flex shrink-0 items-center gap-2.5 border-b border-border px-[15px] py-3">
      <div
        class="flex size-[34px] shrink-0 items-center justify-center rounded-[9px] bg-accent text-primary"
      >
        <component :is="nodeIcon" :size="16" />
      </div>
      <div class="min-w-0 flex-1">
        <div class="truncate text-[13.5px] font-semibold text-foreground">
          {{ COMPONENT_REGISTRY_MAP[node.type].label }}
        </div>
        <div class="text-[11.5px] text-muted-foreground">当前页第 {{ nodeIndex + 1 }} 项</div>
      </div>
      <div class="flex shrink-0 items-center gap-0.5">
        <Button
          type="button"
          variant="ghost"
          size="icon"
          class="size-7"
          title="复制组件"
          aria-label="复制组件"
          @click="editor.duplicateNode(node.id)"
        >
          <Copy :size="14" />
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          class="size-7 text-destructive hover:text-destructive"
          title="删除组件"
          aria-label="删除组件"
          @click="emit('request-delete', node.id)"
        >
          <Trash2 :size="14" />
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          class="size-7"
          title="关闭属性面板"
          aria-label="关闭属性面板"
          @click="emit('close')"
        >
          <X :size="14" />
        </Button>
      </div>
    </div>

    <!-- 2. 单页属性滚动区 -->
    <div class="as-thin-scroll min-h-0 flex-1 space-y-4 overflow-y-auto px-[15px] py-3.5">
      <!-- 通用标题 -->
      <FormField v-if="node.type !== 'filter-bar'" label="组件标题" compact>
        <Input
          :model-value="node.title || ''"
          placeholder="组件显示标题"
          @update:model-value="
            (val) =>
              editor.mutateNode(node!.id, (t) => {
                t.title = val
              })
          "
        />
      </FormField>

      <!-- 实时数据绑定拦截错误框 (.as-err-box) -->
      <div v-if="bindingWarning" role="alert" class="as-err-box flex items-start gap-2">
        <AlertTriangle :size="14" class="mt-0.5 shrink-0" />
        <span>{{ bindingWarning }}</span>
      </div>

      <!-- 标题专属属性 -->
      <template v-if="node.type === 'heading'">
        <FormField label="标题文字" compact>
          <Input
            :model-value="node.props.text"
            @update:model-value="
              (val) =>
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'heading') t.props.text = val
                })
            "
          />
        </FormField>
        <FormField label="副标题说明" compact>
          <Input
            :model-value="node.props.subtitle || ''"
            @update:model-value="
              (val) =>
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'heading') t.props.subtitle = val
                })
            "
          />
        </FormField>
        <div class="space-y-1.5">
          <div class="text-xs font-medium text-muted-foreground">标题层级</div>
          <div class="as-seg">
            <button
              type="button"
              :class="{ on: node.props.level === 'h1' }"
              @click="
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'heading') t.props.level = 'h1'
                })
              "
            >
              看板主标题 H1
            </button>
            <button
              type="button"
              :class="{ on: node.props.level === 'h2' }"
              @click="
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'heading') t.props.level = 'h2'
                })
              "
            >
              分区标题 H2
            </button>
          </div>
        </div>
        <div class="space-y-1.5">
          <div class="text-xs font-medium text-muted-foreground">对齐方式</div>
          <div class="as-seg">
            <button
              type="button"
              :class="{ on: (node.props.align || 'left') === 'left' }"
              @click="
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'heading') t.props.align = 'left'
                })
              "
            >
              左对齐
            </button>
            <button
              type="button"
              :class="{ on: node.props.align === 'center' }"
              @click="
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'heading') t.props.align = 'center'
                })
              "
            >
              居中对齐
            </button>
          </div>
        </div>
      </template>

      <!-- 文本说明专属属性 -->
      <template v-else-if="node.type === 'text'">
        <div class="space-y-1.5">
          <div class="text-xs font-medium text-muted-foreground">卡片风格</div>
          <div class="as-seg">
            <button
              type="button"
              :class="{ on: (node.props.tone || 'default') === 'default' }"
              @click="
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'text') t.props.tone = 'default'
                })
              "
            >
              白底卡片
            </button>
            <button
              type="button"
              :class="{ on: node.props.tone === 'muted' || node.props.tone === 'accent' }"
              @click="
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'text') t.props.tone = 'muted'
                })
              "
            >
              浅底卡片
            </button>
          </div>
        </div>
        <FormField label="说明正文" compact>
          <Textarea
            :model-value="node.props.content"
            :rows="4"
            @update:model-value="
              (val) =>
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'text') t.props.content = val
                })
            "
          />
        </FormField>
      </template>

      <!-- 操作按钮专属属性 -->
      <template v-else-if="node.type === 'action-button'">
        <FormField label="按钮文案" compact>
          <Input
            :model-value="node.props.label"
            @update:model-value="
              (val) =>
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'action-button') t.props.label = val
                })
            "
          />
        </FormField>
        <div class="space-y-1.5">
          <div class="text-xs font-medium text-muted-foreground">触发动作</div>
          <div class="as-seg">
            <button
              type="button"
              :class="{ on: node.props.action === 'reset' }"
              @click="
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'action-button') t.props.action = 'reset'
                })
              "
            >
              重置筛选
            </button>
            <button
              type="button"
              :class="{ on: node.props.action === 'query' }"
              @click="
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'action-button') t.props.action = 'query'
                })
              "
            >
              刷新数据
            </button>
            <button
              type="button"
              :class="{ on: node.props.action === 'switchPage' }"
              @click="
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'action-button') {
                    t.props.action = 'switchPage'
                    if (!t.props.targetPageId) {
                      t.props.targetPageId = editor.schema.pages[0]?.id ?? null
                    }
                  }
                })
              "
            >
              切换页签
            </button>
          </div>
        </div>
        <FormField v-if="node.props.action === 'switchPage'" label="目标页面" compact>
          <Select
            :model-value="node.props.targetPageId || ''"
            @update:model-value="
              (val) =>
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'action-button') t.props.targetPageId = String(val)
                })
            "
          >
            <SelectTrigger><SelectValue placeholder="选择目标页" /></SelectTrigger>
            <SelectContent>
              <SelectItem v-for="p in editor.schema.pages" :key="p.id" :value="p.id">
                {{ p.name }}
              </SelectItem>
            </SelectContent>
          </Select>
        </FormField>
      </template>

      <!-- 指标卡专属属性 -->
      <template v-else-if="node.type === 'metric-card'">
        <FormField label="度量字段" compact>
          <Select
            :model-value="node.props.field || '__none__'"
            @update:model-value="
              (val) =>
                updateMetricAggregation(
                  node?.type === 'metric-card' ? node.props.op : 'count',
                  val === '__none__' ? null : String(val),
                )
            "
          >
            <SelectTrigger><SelectValue placeholder="选择字段" /></SelectTrigger>
            <SelectContent>
              <SelectItem v-if="node.props.op === 'count'" value="__none__">
                全部行 (COUNT *)
              </SelectItem>
              <SelectItem v-for="f in fieldList" :key="f.name" :value="f.name">
                {{ f.name }}（{{ f.type === 'number' ? '数值' : '文本' }}）
              </SelectItem>
            </SelectContent>
          </Select>
        </FormField>
        <div class="space-y-1.5">
          <div class="text-xs font-medium text-muted-foreground">聚合口径</div>
          <div class="as-seg">
            <button
              v-for="op in [
                { v: 'sum', l: '求和' },
                { v: 'avg', l: '平均值' },
                { v: 'count', l: '计数' },
              ]"
              :key="op.v"
              type="button"
              :class="{ on: node.props.op === op.v }"
              @click="
                updateMetricAggregation(
                  op.v as AggregateOp,
                  node?.type === 'metric-card' ? node.props.field : null,
                )
              "
            >
              {{ op.l }}
            </button>
          </div>
        </div>
        <div class="grid grid-cols-2 gap-2">
          <FormField label="前缀" compact>
            <Input
              :model-value="node.props.prefix || ''"
              placeholder="如 ¥"
              @update:model-value="
                (val) =>
                  editor.mutateNode(node!.id, (t) => {
                    if (t.type === 'metric-card') t.props.prefix = val
                  })
              "
            />
          </FormField>
          <FormField label="后缀" compact>
            <Input
              :model-value="node.props.suffix || ''"
              placeholder="如 笔"
              @update:model-value="
                (val) =>
                  editor.mutateNode(node!.id, (t) => {
                    if (t.type === 'metric-card') t.props.suffix = val
                  })
              "
            />
          </FormField>
        </div>
      </template>

      <!-- 图表专属属性 -->
      <template
        v-else-if="
          node.type === 'line-chart' || node.type === 'bar-chart' || node.type === 'pie-chart'
        "
      >
        <FormField label="分组维度" compact>
          <Select
            :model-value="node.props.dimension"
            @update:model-value="
              (val) =>
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'line-chart' || t.type === 'bar-chart' || t.type === 'pie-chart') {
                    t.props.dimension = String(val)
                  }
                })
            "
          >
            <SelectTrigger><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem v-for="f in fieldList" :key="f.name" :value="f.name">
                {{ f.name }}（{{ f.type === 'number' ? '数值' : '文本' }}）
              </SelectItem>
            </SelectContent>
          </Select>
        </FormField>
        <FormField label="指标聚合" compact>
          <Select
            :model-value="node.props.metric.op"
            @update:model-value="
              (val) => {
                if (
                  node?.type === 'line-chart' ||
                  node?.type === 'bar-chart' ||
                  node?.type === 'pie-chart'
                ) {
                  updateMetricAggregation(val as AggregateOp, node.props.metric.field)
                }
              }
            "
          >
            <SelectTrigger><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem v-for="op in aggOptions" :key="op.value" :value="op.value">
                {{ op.label }}
              </SelectItem>
            </SelectContent>
          </Select>
        </FormField>
        <FormField label="统计字段" compact>
          <Select
            :model-value="node.props.metric.field || '__none__'"
            @update:model-value="
              (val) => {
                if (
                  node?.type === 'line-chart' ||
                  node?.type === 'bar-chart' ||
                  node?.type === 'pie-chart'
                ) {
                  updateMetricAggregation(
                    node.props.metric.op,
                    val === '__none__' ? null : String(val),
                  )
                }
              }
            "
          >
            <SelectTrigger><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem v-if="node.props.metric.op === 'count'" value="__none__">
                全部行 (COUNT *)
              </SelectItem>
              <SelectItem v-for="f in fieldList" :key="f.name" :value="f.name">
                {{ f.name }}（{{ f.type === 'number' ? '数值' : '文本' }}）
              </SelectItem>
            </SelectContent>
          </Select>
        </FormField>
      </template>

      <!-- 明细表专属属性 -->
      <template v-else-if="node.type === 'data-table'">
        <div class="space-y-1.5">
          <div class="text-xs font-medium text-muted-foreground">展示列开关（至少保留 1 列）</div>
          <div class="flex flex-wrap gap-1.5">
            <button
              v-for="f in fieldList"
              :key="f.name"
              type="button"
              class="cursor-pointer rounded-[7px] border px-[9px] py-1 text-xs transition-colors"
              :class="
                node.props.columns.some((c) => c.field === f.name)
                  ? 'border-primary bg-accent font-semibold text-primary'
                  : 'border-border bg-card text-muted-foreground hover:text-foreground'
              "
              @click="toggleTableColumn(f.name)"
            >
              {{ f.name }}
            </button>
          </div>
        </div>

        <label
          class="flex cursor-pointer items-center justify-between rounded-[8px] border border-border px-[9px] py-[7px] text-[12.5px] text-foreground"
        >
          <span>金额列加粗强调</span>
          <Checkbox
            :model-value="isAmountColBold"
            @update:model-value="(v) => toggleAmountBold(Boolean(v))"
          />
        </label>

        <FormField label="每页条数" compact>
          <Input
            type="number"
            :model-value="String(node.props.pageSize ?? 20)"
            @update:model-value="
              (val) =>
                editor.mutateNode(node!.id, (t) => {
                  if (t.type === 'data-table') {
                    const n = Number(val)
                    if (Number.isFinite(n))
                      t.props.pageSize = Math.max(1, Math.min(200, Math.round(n)))
                  }
                })
            "
          />
        </FormField>
      </template>

      <!-- 独立筛选组件 -->
      <template v-else-if="isSingleFilterNode">
        <FormField label="绑定筛选字段" compact>
          <Select
            :model-value="singleFilterField"
            @update:model-value="
              (val) =>
                editor.mutateNode(node!.id, (t) => {
                  if (
                    t.type === 'select-filter' ||
                    t.type === 'search-input' ||
                    t.type === 'segment-filter'
                  ) {
                    t.props.field = String(val)
                  }
                })
            "
          >
            <SelectTrigger><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem v-for="f in fieldList" :key="f.name" :value="f.name">
                {{ f.name }}
              </SelectItem>
            </SelectContent>
          </Select>
        </FormField>
        <div v-if="node.type === 'search-input'" class="as-notice text-xs">
          输入关键词即时按「包含」规则过滤联动图表与明细表。
        </div>
      </template>

      <!-- 3. 统一 12 列自由栅格宽度控制 -->
      <div class="space-y-2 border-t border-border pt-3.5">
        <div class="flex items-center justify-between text-xs">
          <span class="font-medium text-muted-foreground">占用宽度（12 列自由栅格）</span>
          <span class="as-mono text-xs font-semibold text-primary"> {{ node.span }} / 12 列 </span>
        </div>
        <div class="as-seg">
          <button
            v-for="preset in SPAN_PRESETS"
            :key="preset.span"
            type="button"
            :aria-pressed="node.span === preset.span"
            :class="{ on: node.span === preset.span }"
            @click="editor.updateNodeSpan(node.id, preset.span)"
          >
            {{ preset.label }}
          </button>
        </div>
        <input
          type="range"
          min="3"
          max="12"
          step="1"
          :value="node.span"
          aria-label="调整组件列宽"
          class="as-col-slider"
          @input="editor.updateNodeSpan(node.id, Number(($event.target as HTMLInputElement).value))"
        />
      </div>

      <!-- 4. 受控联动筛选配置 -->
      <div
        v-if="filterNodesInPage.length > 0 && isDataWidgetNode"
        class="space-y-1.5 border-t border-border pt-3"
      >
        <Label class="text-xs font-medium text-muted-foreground">
          显式联动筛选器（留空默认全页联动）
        </Label>
        <div class="space-y-1">
          <label
            v-for="fn in filterNodesInPage"
            :key="fn.id"
            class="flex cursor-pointer items-center justify-between rounded-[8px] border border-border px-[9px] py-[6px] text-xs hover:bg-secondary/60"
          >
            <span class="truncate">{{ fn.title || fn.id }}</span>
            <Checkbox
              :model-value="Boolean(node.interactions?.listenTo?.includes(fn.id))"
              @update:model-value="toggleListenFilter(fn.id)"
            />
          </label>
        </div>
      </div>

      <!-- 5. 顺序调整与单组件恢复默认 -->
      <div class="flex items-center gap-1.5 border-t border-border pt-3.5">
        <Button
          type="button"
          variant="outline"
          size="mini"
          class="flex-1"
          :disabled="nodeIndex <= 0"
          @click="editor.stepNode(node.id, -1)"
        >
          <ArrowUp :size="12" />
          <span>上移</span>
        </Button>
        <Button
          type="button"
          variant="outline"
          size="mini"
          class="flex-1"
          :disabled="nodeIndex < 0 || nodeIndex >= totalNodesInPage - 1"
          @click="editor.stepNode(node.id, 1)"
        >
          <ArrowDown :size="12" />
          <span>下移</span>
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="mini"
          title="恢复默认列宽"
          @click="resetCurrentNodeDefaults"
        >
          <RotateCcw :size="12" />
          <span>恢复默认</span>
        </Button>
      </div>
    </div>
  </div>
</template>
