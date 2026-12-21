<script setup lang="ts">
/** 业务数据表格组件，基于共享 Table 原语渲染明细查询与报表分组汇总结果。 */
import {
  Badge,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@agent-studio/ui'
import { computed, ref, watch } from 'vue'
import type { ColumnSpec, FieldMeta, ScalarValue, SortSpec } from '@/types/spec'
import { formatCellValue, passesCondition } from '@/utils/format'
import EmptyState from './EmptyState.vue'

/** DataTable 组件属性。 */
interface Props {
  /** 要展示的列配置（报表模式为分组列 + 指标列）。 */
  columns: ColumnSpec[]
  /** 原始工作表字段元数据，明细模式下用于映射单元格下标。 */
  fields: FieldMeta[]
  /** 当前页二维行数据。 */
  rows: Array<Array<ScalarValue | null>>
  /** 过滤后的总记录数（为 0 时渲染空状态提示）。 */
  total: number
  /** 当前生效排序规则。 */
  sort: SortSpec[]
  /** 是否处于报表汇总模式；为 true 时直接按列序取值并限制最大高度。 */
  isReport: boolean
  /** 是否开启斑马纹。 @default false */
  striped?: boolean
  /** 是否显示纵向边框。 @default false */
  bordered?: boolean
  /** 是否吸顶固定表头。 @default true */
  sticky?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  striped: false,
  bordered: false,
  sticky: true,
})

const emit = defineEmits<{
  /** 用户点击列头排序按钮时触发，参数为目标字段名。 */
  sort: [field: string]
}>()

const scrollEl = ref<HTMLDivElement | null>(null)

// 切换页码或重新查询导致数据引用变化时重置纵向滚动条
watch(
  () => props.rows,
  () => {
    if (scrollEl.value) scrollEl.value.scrollTop = 0
  },
)

/** 预计算每列在行数组中的下标（报表行已按维度+指标顺序排好）。 */
const columnIndices = computed(() =>
  props.columns.map((c, j) =>
    props.isReport ? j : props.fields.findIndex((f) => f.name === c.field),
  ),
)

function sortDirection(field: string) {
  return props.sort.find((s) => s.field === field)?.direction
}

function sortArrow(field: string) {
  const dir = sortDirection(field)
  return dir === 'asc' ? ' ↑' : dir === 'desc' ? ' ↓' : ' ↕'
}

function ariaSort(field: string): 'ascending' | 'descending' | 'none' {
  const dir = sortDirection(field)
  if (dir === 'asc') return 'ascending'
  if (dir === 'desc') return 'descending'
  return 'none'
}

/** 返回首个命中的条件样式规则。 */
function matchRule(value: ScalarValue | null | undefined, col: ColumnSpec) {
  return col.rules?.find((rule) => passesCondition(value, rule))
}
</script>

<template>
  <div
    id="scroll"
    ref="scrollEl"
    class="flex-1 min-h-[110px] overflow-auto rounded-lg border border-border"
    :class="props.isReport && 'max-h-[55vh]'"
  >
    <Table :class="[props.striped && 'as-striped', props.bordered && 'as-bordered']">
      <TableHeader>
        <TableRow class="hover:bg-transparent">
          <TableHead
            v-for="col in props.columns"
            :key="col.field"
            :aria-sort="ariaSort(col.field)"
            :class="props.sticky && 'sticky top-0 z-10'"
            :style="{
              textAlign: col.align || 'left',
              minWidth: col.width ? `${col.width}px` : undefined,
              width: col.width ? `${col.width}px` : undefined,
              background: 'var(--as-table-head-bg)',
              color: 'var(--as-table-head-ink, var(--foreground))',
            }"
          >
            <button
              type="button"
              class="inline border-0 bg-transparent p-0 font-[inherit] font-semibold text-inherit cursor-pointer hover:text-primary"
              @click="emit('sort', col.field)"
            >
              {{ (col.label || col.field) + sortArrow(col.field) }}
            </button>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        <TableRow
          v-for="(row, rowIdx) in props.rows"
          :key="rowIdx"
          :class="props.striped && rowIdx % 2 === 1 && 'bg-secondary/60'"
        >
          <TableCell
            v-for="(col, colIdx) in props.columns"
            :key="col.field"
            :style="{ textAlign: col.align || 'left' }"
          >
            <template
              v-for="(rule, rIdx) in [matchRule(row[columnIndices[colIdx]], col)]"
              :key="rIdx"
            >
              <Badge
                v-if="rule && rule.badge !== false"
                variant="outline"
                class="border-transparent"
                :style="{ color: rule.color, backgroundColor: `${rule.color}1a` }"
              >
                {{ formatCellValue(row[columnIndices[colIdx]], col) }}
              </Badge>
              <span
                v-else
                :class="row[columnIndices[colIdx]] == null && 'text-muted-foreground'"
                :style="rule ? { color: rule.color } : undefined"
              >
                {{ formatCellValue(row[columnIndices[colIdx]], col) }}
              </span>
            </template>
          </TableCell>
        </TableRow>
      </TableBody>
    </Table>
    <EmptyState v-if="!props.total" variant="inline" description="没有符合条件的数据" />
  </div>
</template>

<style scoped>
.as-bordered :deep(th),
.as-bordered :deep(td) {
  border-right: 1px solid var(--border);
}
</style>
