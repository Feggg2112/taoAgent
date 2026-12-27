<script setup lang="ts">
/**
 * 配置台页签一「表与字段」：
 * - 左侧对象树支持按表名/字段名搜索，并可勾选准备开放的表触发自动识别（`POST /admin/sources/{id}/identify`）；
 * - 右侧编辑表显示名与 `row_meaning`（`PATCH /admin/tables/{id}`），以及字段显示名、`time_basis`、`unit_code`、`unit_exponent`（`PATCH /admin/fields/{id}`）。
 */
import {
  Button,
  Checkbox,
  FormField,
  Input,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@agent-studio/ui'
import { LoaderCircle, Save, Search, Sparkles, Table2 } from '@lucide/vue'
import { computed, reactive, ref, watch } from 'vue'
import { api, call } from '@/api/client'
import { isProblem } from '@/api/problem'
import type { components } from '@/api/schema'
import EmptyState from '@/components/EmptyState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import {
  fieldTypeLabel,
  hasDistinctChineseName,
  tablePhysicalLabel,
  timeBasisLabel,
} from './format'

type Schemas = components['schemas']

/** AdminTablesTab 组件属性。 */
interface Props {
  /** 当前数据源编号。 */
  sourceId: string
  /** 全部表与字段清单。 */
  tables: Schemas['AdminTableDetail'][]
}

const props = defineProps<Props>()

const emit = defineEmits<{
  /** 表或字段信息修改后通知父级刷新目录。 */
  updated: []
}>()

const treeQuery = ref('')
const selectedTableId = ref<string | null>(props.tables[0]?.id ?? null)
/** 勾选准备开放并触发自动识别的表编号集合。 */
const identifyCheckedIds = ref<Set<string>>(new Set())
const identifying = ref(false)
const identifyTaskId = ref<string | null>(null)
const identifyError = ref('')

const filteredTables = computed(() => {
  const q = treeQuery.value.trim().toLowerCase()
  if (!q) return props.tables
  return props.tables.filter(
    (t) =>
      t.name.toLowerCase().includes(q) ||
      (t.physical_name?.toLowerCase().includes(q) ?? false) ||
      t.fields.some(
        (f) => f.name.toLowerCase().includes(q) || f.physical_name.toLowerCase().includes(q),
      ),
  )
})

watch(
  () => props.tables,
  (list) => {
    if (!selectedTableId.value || !list.some((t) => t.id === selectedTableId.value)) {
      selectedTableId.value = list[0]?.id ?? null
    }
  },
  { immediate: true },
)

const activeTable = computed(
  () => props.tables.find((t) => t.id === selectedTableId.value) ?? null,
)

/** 表元数据编辑表单。 */
const tableForm = reactive({
  name: '',
  rowMeaning: '',
})
const savingTable = ref(false)
const tableSaveError = ref('')

/** 当前正在行内编辑的字段编号及其草稿值。 */
const editingFieldId = ref<string | null>(null)
const fieldForm = reactive({
  name: '',
  timeBasis: '' as '' | 'business' | 'utc' | 'offset',
  unitCode: '',
  unitExponent: '',
})
const savingField = ref(false)
const fieldSaveError = ref('')

watch(
  activeTable,
  (table) => {
    tableForm.name = table?.name ?? ''
    tableForm.rowMeaning = table?.row_meaning ?? ''
    tableSaveError.value = ''
    editingFieldId.value = null
    fieldSaveError.value = ''
  },
  { immediate: true },
)

function toggleIdentifyTable(tableId: string, checked: boolean) {
  const next = new Set(identifyCheckedIds.value)
  if (checked) next.add(tableId)
  else next.delete(tableId)
  identifyCheckedIds.value = next
}

async function runIdentify() {
  const tableIds = Array.from(identifyCheckedIds.value)
  if (!tableIds.length || identifying.value) return
  identifying.value = true
  identifyError.value = ''
  identifyTaskId.value = null
  try {
    const task = await call(
      api.POST('/api/v1/admin/sources/{id}/identify', {
        params: { path: { id: props.sourceId } },
        body: { table_ids: tableIds },
      }),
    )
    identifyTaskId.value = task.task_id
    showToast(`已提交 ${tableIds.length} 张表的自动识别任务`)
  } catch (error) {
    identifyError.value = isProblem(error) ? error.detail : '触发自动识别失败，请稍后重试'
  } finally {
    identifying.value = false
  }
}

async function saveTableMeta() {
  if (!activeTable.value || savingTable.value) return
  savingTable.value = true
  tableSaveError.value = ''
  try {
    await call(
      api.PATCH('/api/v1/admin/tables/{id}', {
        params: { path: { id: activeTable.value.id } },
        body: {
          name: tableForm.name.trim() || null,
          row_meaning: tableForm.rowMeaning.trim() || null,
        },
      }),
    )
    showToast('表信息已保存')
    emit('updated')
  } catch (error) {
    tableSaveError.value = isProblem(error) ? error.detail : '保存表信息失败，请重试'
  } finally {
    savingTable.value = false
  }
}

function beginEditField(field: Schemas['AdminFieldDetail']) {
  editingFieldId.value = field.id
  fieldForm.name = field.name
  fieldForm.timeBasis = field.time_basis ?? ''
  fieldForm.unitCode = field.unit_code ?? ''
  fieldForm.unitExponent = field.unit_exponent === null ? '' : String(field.unit_exponent)
  fieldSaveError.value = ''
}

async function saveFieldMeta(fieldId: string) {
  if (savingField.value) return
  const parsedExponent =
    fieldForm.unitExponent.trim() === '' ? null : Number(fieldForm.unitExponent.trim())
  if (parsedExponent !== null && !Number.isInteger(parsedExponent)) {
    fieldSaveError.value = '单位指数须为整数（如元填 0，万元填 4，分填 -2）'
    return
  }

  savingField.value = true
  fieldSaveError.value = ''
  try {
    await call(
      api.PATCH('/api/v1/admin/fields/{id}', {
        params: { path: { id: fieldId } },
        body: {
          name: fieldForm.name.trim() || null,
          time_basis: fieldForm.timeBasis || null,
          unit_code: fieldForm.unitCode.trim() || null,
          unit_exponent: parsedExponent,
        },
      }),
    )
    editingFieldId.value = null
    showToast('字段信息已保存')
    emit('updated')
  } catch (error) {
    fieldSaveError.value = isProblem(error) ? error.detail : '保存字段信息失败，请重试'
  } finally {
    savingField.value = false
  }
}
</script>

<template>
  <EmptyState
    v-if="!tables.length"
    title="尚未读取到表结构"
    description="请先在「连接与设置」中测试连接并触发读取结构，或上传文件版本后再配置表与字段。"
    :icon="Table2"
  />

  <div
    v-else
    class="grid min-h-0 flex-1 grid-cols-[276px_minmax(0,1fr)] gap-4 max-[960px]:grid-cols-1"
    data-admin-tables-tab
  >
    <!-- 左侧对象树与自动识别勾选 -->
    <aside
      class="flex min-h-0 flex-col gap-2.5 rounded-2xl border border-border bg-card p-3 shadow-[var(--as-shadow-card)] max-[960px]:max-h-[260px]"
    >
      <div class="relative">
        <Search
          :size="14"
          aria-hidden="true"
          class="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted-foreground"
        />
        <Input
          v-model="treeQuery"
          aria-label="筛选表或字段"
          placeholder="搜索表名、字段名…"
          class="h-8 pl-8 text-[12.5px]"
        />
      </div>

      <div class="flex items-center justify-between gap-2 text-[12px]">
        <span class="text-muted-foreground">已选识别 {{ identifyCheckedIds.size }} 张</span>
        <Button
          type="button"
          size="sm"
          variant="outline"
          :disabled="!identifyCheckedIds.size || identifying"
          data-trigger-identify
          @click="runIdentify"
        >
          <LoaderCircle v-if="identifying" :size="13" class="animate-spin" aria-hidden="true" />
          <Sparkles v-else :size="13" aria-hidden="true" />
          自动识别
        </Button>
      </div>

      <NoticeBar v-if="identifyError" tone="danger">
        <p class="m-0 text-[12px]">{{ identifyError }}</p>
      </NoticeBar>

      <NoticeBar v-if="identifyTaskId" tone="ok" data-identify-task>
        <p class="m-0 text-[12px]">
          识别任务已排队（<code class="font-mono">{{ identifyTaskId }}</code>）
        </p>
      </NoticeBar>

      <div class="scroll-area flex flex-1 flex-col gap-1">
        <div
          v-for="table in filteredTables"
          :key="table.id"
          class="flex items-start gap-2 rounded-xl border px-2.5 py-2 transition-colors"
          :class="
            table.id === selectedTableId
              ? 'border-primary/45 bg-accent'
              : 'border-transparent hover:bg-secondary'
          "
        >
          <Checkbox
            class="mt-0.5"
            :model-value="identifyCheckedIds.has(table.id)"
            :aria-label="`勾选 ${tablePhysicalLabel(table)} 参与自动识别`"
            @update:model-value="toggleIdentifyTable(table.id, $event)"
          />
          <button
            type="button"
            class="flex min-w-0 flex-1 flex-col gap-0.5 text-left"
            :data-tree-table="table.id"
            @click="selectedTableId = table.id"
          >
            <span class="truncate font-mono text-[12.5px] font-bold text-foreground">
              {{ tablePhysicalLabel(table) }}
            </span>
            <span v-if="hasDistinctChineseName(table)" class="truncate text-[11.5px] text-muted-foreground">
              {{ table.name }}
            </span>
            <div class="mt-0.5 flex flex-wrap gap-1">
              <StatusBadge :tone="table.is_open ? 'ok' : 'neutral'">
                {{ table.is_open ? '已开放' : '未开放' }}
              </StatusBadge>
              <StatusBadge v-if="!table.ready" tone="warn">标识未核实</StatusBadge>
            </div>
          </button>
        </div>
      </div>
    </aside>

    <!-- 右侧表信息与字段列表 -->
    <section
      v-if="activeTable"
      class="scroll-area flex min-h-0 flex-1 flex-col gap-3.5 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)]"
    >
      <div class="flex flex-wrap items-start justify-between gap-2 border-b border-border pb-3">
        <div>
          <h3 class="m-0 font-mono text-[16px] font-bold text-foreground">
            {{ tablePhysicalLabel(activeTable) }}
          </h3>
          <p v-if="activeTable.comment" class="m-0 mt-0.5 text-[12.5px] text-muted-foreground">
            源库注释：{{ activeTable.comment }}
          </p>
        </div>
        <div class="flex flex-wrap gap-1.5">
          <StatusBadge :tone="activeTable.ready ? 'ok' : 'warn'">
            {{ activeTable.ready ? '业务标识已就绪' : '业务标识未就绪' }}
          </StatusBadge>
          <StatusBadge :tone="activeTable.is_open ? 'ok' : 'neutral'">
            {{ activeTable.is_open ? '业务可见' : '未开放' }}
          </StatusBadge>
          <StatusBadge :tone="activeTable.ai_visible ? 'primary' : 'neutral'">
            {{ activeTable.ai_visible ? '允许 AI' : 'AI 不可见' }}
          </StatusBadge>
        </div>
      </div>

      <!-- 表级显示名与每行含义编辑 -->
      <form
        class="grid grid-cols-1 gap-3 rounded-xl border border-border bg-secondary/40 p-3 md:grid-cols-[1fr_1.4fr_auto] md:items-end"
        @submit.prevent="saveTableMeta"
      >
        <FormField label="表中文显示名" for-id="edit-table-name">
          <Input id="edit-table-name" v-model="tableForm.name" placeholder="例如：订单主表" />
        </FormField>
        <FormField label="每行含义（row_meaning）" for-id="edit-table-meaning">
          <Input
            id="edit-table-meaning"
            v-model="tableForm.rowMeaning"
            placeholder="例如：每行代表一笔已支付或待支付订单"
          />
        </FormField>
        <Button type="submit" size="sm" :disabled="savingTable" data-save-table-meta>
          <LoaderCircle v-if="savingTable" :size="13" class="animate-spin" aria-hidden="true" />
          <Save v-else :size="13" aria-hidden="true" />
          保存表信息
        </Button>
      </form>

      <NoticeBar v-if="tableSaveError" tone="danger">
        <p class="m-0">{{ tableSaveError }}</p>
      </NoticeBar>

      <NoticeBar v-if="fieldSaveError" tone="danger">
        <p class="m-0">{{ fieldSaveError }}</p>
      </NoticeBar>

      <!-- 字段列表与行内编辑 -->
      <div class="overflow-x-auto rounded-xl border border-border">
        <Table class="min-w-[820px]">
          <TableHeader class="bg-[var(--as-table-head-bg)]">
            <TableRow>
              <TableHead>真实字段名</TableHead>
              <TableHead>中文显示名</TableHead>
              <TableHead>类型 / 物理类型</TableHead>
              <TableHead>时间基准</TableHead>
              <TableHead>金额/度量单位</TableHead>
              <TableHead>开放与 AI</TableHead>
              <TableHead class="text-right">操作</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            <TableRow v-for="field in activeTable.fields" :key="field.id">
              <TableCell>
                <div class="flex flex-col gap-0.5">
                  <div class="flex items-center gap-1.5">
                    <span class="font-mono text-[12.5px] font-semibold">
                      {{ field.physical_name }}
                    </span>
                    <StatusBadge v-if="field.key === 'primary'" tone="primary">PK</StatusBadge>
                    <StatusBadge v-else-if="field.key === 'foreign'" tone="info">FK</StatusBadge>
                  </div>
                  <span v-if="field.comment" class="text-[11.5px] text-muted-foreground">
                    {{ field.comment }}
                  </span>
                </div>
              </TableCell>

              <TableCell>
                <Input
                  v-if="editingFieldId === field.id"
                  v-model="fieldForm.name"
                  aria-label="字段显示名"
                  class="h-8 text-[12.5px]"
                />
                <span v-else class="text-[13px]">{{ field.name }}</span>
              </TableCell>

              <TableCell class="text-[12px]">
                <div>{{ fieldTypeLabel(field.type) }}</div>
                <div class="font-mono text-[11px] text-muted-foreground">
                  {{ field.physical_type }}
                </div>
              </TableCell>

              <TableCell>
                <select
                  v-if="editingFieldId === field.id"
                  v-model="fieldForm.timeBasis"
                  aria-label="时间基准"
                  class="h-8 rounded-md border border-input bg-card px-2 text-[12px] text-foreground outline-none focus-visible:border-primary"
                >
                  <option value="">未指定</option>
                  <option value="business">业务时区</option>
                  <option value="utc">UTC</option>
                  <option value="offset">带时区偏移</option>
                </select>
                <span v-else class="text-[12.5px] text-muted-foreground">
                  {{ timeBasisLabel(field.time_basis) }}
                </span>
              </TableCell>

              <TableCell>
                <div v-if="editingFieldId === field.id" class="flex items-center gap-1.5">
                  <Input
                    v-model="fieldForm.unitCode"
                    aria-label="单位代码"
                    placeholder="如 CNY"
                    class="h-8 w-[84px] text-[12px]"
                  />
                  <Input
                    v-model="fieldForm.unitExponent"
                    aria-label="单位指数"
                    placeholder="指数"
                    class="h-8 w-[64px] text-[12px]"
                  />
                </div>
                <span v-else class="font-mono text-[12px] text-muted-foreground">
                  {{
                    field.unit_code
                      ? `${field.unit_code}${field.unit_exponent !== null ? ` (10^${field.unit_exponent})` : ''}`
                      : '—'
                  }}
                </span>
              </TableCell>

              <TableCell>
                <div class="flex flex-wrap gap-1">
                  <StatusBadge :tone="field.is_open ? 'ok' : 'neutral'">
                    {{ field.is_open ? '开放' : '关闭' }}
                  </StatusBadge>
                  <StatusBadge v-if="field.ai_visible" tone="primary">AI</StatusBadge>
                </div>
              </TableCell>

              <TableCell class="text-right">
                <div v-if="editingFieldId === field.id" class="flex justify-end gap-1">
                  <Button
                    type="button"
                    size="sm"
                    :disabled="savingField"
                    :data-save-field="field.id"
                    @click="saveFieldMeta(field.id)"
                  >
                    保存
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    :disabled="savingField"
                    @click="editingFieldId = null"
                  >
                    取消
                  </Button>
                </div>
                <Button
                  v-else
                  type="button"
                  size="sm"
                  variant="outline"
                  :data-edit-field="field.id"
                  @click="beginEditField(field)"
                >
                  编辑
                </Button>
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
      </div>
    </section>
  </div>
</template>
