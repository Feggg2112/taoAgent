<script setup lang="ts">
/** 动态查询条件栏组件，依据 PageSpec 渲染输入框、Reka Select 下拉、区间控件与配置摘要。 */
import {
  Button,
  FormField,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@agent-studio/ui'
import { computed, reactive, watch } from 'vue'
import type { FilterSpec, PageSpec, ScalarValue, SearchSpec } from '@/types/spec'
import { OP_LABELS } from '@/utils/format'

/** Reka SelectItem 不接受空字符串 value，使用内部哨兵映射「全部」选项。 */
const ALL_OPTION = '__as_all__'

/** SearchForm 组件属性。 */
interface Props {
  /** 当前页面规范，决定展示哪些搜索项、列布局及固定过滤摘要。 */
  spec: PageSpec
  /** 下拉筛选字段对应的去重候选项映射。 */
  dropdownOptions: Record<string, ScalarValue[]>
  /** 由外部 Store 递增的重置信号，变化时清空本地草稿值。 */
  resetTick: number
}

const props = defineProps<Props>()
const emit = defineEmits<{
  /** 提交查询时触发，参数为已填写的运行时过滤条件数组。 */
  search: [conditions: FilterSpec[]]
  /** 点击重置按钮时触发。 */
  reset: []
}>()

// 每个搜索项统一存为 [主值/起始值, 结束值] 二元组
const values = reactive<Record<string, [string, string]>>({})

/** 同步 values 的键集合，保证新增字段已初始化且已移除字段被清理。 */
function ensureKeys() {
  const active = new Set<string>()
  for (const field of props.spec.searchFields) {
    active.add(field.field)
    if (!values[field.field]) {
      values[field.field] = ['', '']
    }
  }
  for (const key of Object.keys(values)) {
    if (!active.has(key)) delete values[key]
  }
}

watch(
  () => [props.spec.searchFields, props.resetTick],
  () => {
    for (const key of Object.keys(values)) delete values[key]
    ensureKeys()
  },
  { immediate: true, deep: true },
)

/** 生成展示字段数、搜索项数、分页及固定条件摘要文案。 */
const summaryText = computed(() => {
  const s = props.spec
  const visibleCount = s.report
    ? s.report.groupBy.length + s.report.metrics.length
    : s.columns.length
  const filterSuffix = s.filters
    .map((f) => `  ·  固定条件 ${f.field} ${OP_LABELS[f.op]} ${f.value}`)
    .join('')
  return `${visibleCount} 个展示字段  ·  ${s.searchFields.length} 个搜索项  ·  每页 ${s.pagination.pageSize} 条${filterSuffix}`
})

function isRange(field: SearchSpec) {
  return (
    field.operator === 'between' || field.component === 'range' || field.component === 'dateRange'
  )
}

function inputType(field: SearchSpec) {
  if (field.component === 'dateRange') return 'date'
  if (isRange(field)) return 'number'
  return 'text'
}

/** 组装非空条件：区间拆分为 gte / lte 两条独立规则。 */
function onSubmit() {
  const next: FilterSpec[] = []
  for (const field of props.spec.searchFields) {
    const pair = values[field.field] ?? ['', '']
    if (isRange(field)) {
      if (pair[0] !== '') next.push({ field: field.field, op: 'gte', value: pair[0] })
      if (pair[1] !== '') next.push({ field: field.field, op: 'lte', value: pair[1] })
    } else if (pair[0] !== '') {
      const op = field.operator === 'contains' ? 'contains' : 'eq'
      next.push({ field: field.field, op, value: pair[0] })
    }
  }
  emit('search', next)
}

function onReset() {
  for (const field of props.spec.searchFields) {
    values[field.field] = ['', '']
  }
  emit('reset')
}
</script>

<template>
  <div>
    <div id="summary" class="mb-2.5 text-[13px] text-muted-foreground break-words">
      {{ summaryText }}
    </div>
    <form
      v-if="props.spec.searchFields.length"
      id="search"
      class="search-grid grid max-h-[32vh] items-end gap-3 overflow-auto p-1"
      :style="{ gridTemplateColumns: `repeat(${props.spec.style.perRow}, minmax(0, 1fr))` }"
      autocomplete="off"
      @submit.prevent="onSubmit"
    >
      <FormField
        v-for="field in props.spec.searchFields"
        :key="field.field"
        :label="field.label || field.field"
        compact
      >
        <div :style="field.width ? { maxWidth: `${field.width}px` } : undefined">
          <Select
            v-if="field.component === 'select'"
            :model-value="values[field.field]?.[0] || ALL_OPTION"
            @update:model-value="
              (val) => (values[field.field] = [val === ALL_OPTION ? '' : String(val ?? ''), ''])
            "
          >
            <SelectTrigger :data-field="field.field" :aria-label="field.label || field.field">
              <SelectValue placeholder="全部" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem :value="ALL_OPTION">全部</SelectItem>
              <SelectItem
                v-for="opt in props.dropdownOptions[field.field] ?? []"
                :key="String(opt)"
                :value="String(opt)"
              >
                {{ typeof opt === 'boolean' ? (opt ? '是' : '否') : opt }}
              </SelectItem>
            </SelectContent>
          </Select>
          <div v-else-if="isRange(field)" class="flex items-center gap-2">
            <Input
              :model-value="values[field.field]?.[0] ?? ''"
              :type="inputType(field)"
              step="any"
              placeholder="最小值"
              :aria-label="`${field.label || field.field}起始`"
              @update:model-value="
                (val) => (values[field.field] = [val, values[field.field]?.[1] ?? ''])
              "
            />
            <span class="shrink-0 text-xs text-muted-foreground">至</span>
            <Input
              :model-value="values[field.field]?.[1] ?? ''"
              :type="inputType(field)"
              step="any"
              placeholder="最大值"
              :aria-label="`${field.label || field.field}结束`"
              @update:model-value="
                (val) => (values[field.field] = [values[field.field]?.[0] ?? '', val])
              "
            />
          </div>
          <Input
            v-else
            :model-value="values[field.field]?.[0] ?? ''"
            type="text"
            :placeholder="field.placeholder || `请输入${field.label || field.field}`"
            :aria-label="field.label || field.field"
            @update:model-value="(val) => (values[field.field] = [val, ''])"
          />
        </div>
      </FormField>
      <div class="flex items-center gap-2">
        <Button type="submit" variant="default">查询</Button>
        <Button type="button" variant="outline" @click="onReset">重置</Button>
      </div>
    </form>
  </div>
</template>

<style scoped>
@media (max-width: 970px) {
  .search-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
  }
}

@media (max-width: 820px) {
  .search-grid {
    grid-template-columns: 1fr !important;
  }
}
</style>
