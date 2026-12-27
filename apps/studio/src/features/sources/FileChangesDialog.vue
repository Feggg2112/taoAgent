<script setup lang="ts">
/**
 * 个人文件解析核对与换版差异弹窗（P-16）：
 * - 调用 `GET /api/v1/my/file-versions/{id}/changes` 加载解析错误、警告、前 5 行纯文本预览、换版差异、金额合计与时间覆盖对比；
 * - 支持 CSV 编码/分隔符/日期顺序/列类型与 Excel 表头行重新配置（`PUT /api/v1/my/file-versions/{id}/parse-config`），CSV 首行无列名仅提示补齐重传；
 * - 支持改名映射（含 `keep_ai_visible`）、缺失列确认及启用/退回旧版本（`POST /api/v1/my/file-versions/{id}/activate`）。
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
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@agent-studio/ui'
import { AlertTriangle, CheckCircle2, LoaderCircle, Plus, RefreshCw, Trash2 } from '@lucide/vue'
import { computed, onUnmounted, reactive, ref, watch } from 'vue'
import { api, call } from '@/api/client'
import { isProblem } from '@/api/problem'
import type { components } from '@/api/schema'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import { formatDateTime } from './format'

type Schemas = components['schemas']
type FileChanges = Schemas['FileChanges']
type FailureCode = NonNullable<FileChanges['failure_code']>

/** FileChangesDialog 组件属性。 */
interface Props {
  /** 待查看的文件版本编号。 */
  fileVersionId: string | null
  /** 可选版本元信息（用于判断格式、是否当前版与原文件名）。 */
  versionMeta?: Schemas['FileVersionItem'] | null
  /** 重新解析任务轮询间隔毫秒数。 @default 400 */
  pollIntervalMs?: number
}

const props = withDefaults(defineProps<Props>(), {
  versionMeta: null,
  pollIntervalMs: 400,
})

/** 控制弹窗显示。 */
const open = defineModel<boolean>('open', { required: true })

const emit = defineEmits<{
  /** 版本启用或退回成功后通知父级刷新。 */
  activated: [version: Schemas['FileVersionItem']]
  /** 重新解析完成后通知父级刷新。 */
  reparsed: []
}>()

const loading = ref(false)
const loadError = ref<unknown>(null)
const changes = ref<FileChanges | null>(null)

/** CSV / Excel 解析配置草稿。 */
const parseForm = reactive({
  encoding: '' as '' | 'utf-8' | 'gb18030' | 'utf-16',
  delimiter: '' as '' | ',' | '\t' | ';' | '|',
  dateOrder: '' as '' | 'ymd' | 'dmy' | 'mdy',
  headerRows: [] as Array<{ sheet: string; row: number }>,
  columnTypes: [] as Array<{
    sheet: string
    column: string
    type: Schemas['ParseColumnType']['type']
  }>,
})

const reparsing = ref(false)
const reparseError = ref('')
const reparseTaskId = ref<string | null>(null)

/** 改名映射草稿：键为 `field_id`。 */
const renameMappings = reactive<
  Record<string, { new_physical_name: string; keep_ai_visible: boolean }>
>({})
/** 已确认缺失的字段编号集合。 */
const acceptedMissing = ref<Set<string>>(new Set())

const activating = ref(false)
const activateError = ref('')

let pollCancelled = false
let pollTimer: ReturnType<typeof setTimeout> | null = null

const isCsv = computed(() => {
  if (props.versionMeta) return props.versionMeta.format === 'csv'
  return changes.value?.csv != null
})

const FAILURE_LABELS: Record<FailureCode, { title: string; advice: string }> = {
  FILE_UNREADABLE: {
    title: '文件无法读取（FILE_UNREADABLE）',
    advice: '文件可能已损坏、加密或内容与扩展名不符，请检查后重新上传。',
  },
  ENCODING_UNKNOWN: {
    title: '无法自动识别 CSV 编码（ENCODING_UNKNOWN）',
    advice: '请在下方手动指定文件编码（如 UTF-8 或 GB18030）后重新解析。',
  },
  DELIMITER_UNKNOWN: {
    title: '无法确定 CSV 分隔符（DELIMITER_UNKNOWN）',
    advice: '存在多种可能或无成立分隔符，请在下方明确指定分隔符后重新解析。',
  },
  HEADER_INVALID: {
    title: '表头列名不合法（HEADER_INVALID）',
    advice:
      '存在空列名、重复列名或首行疑似数据行。CSV 首行必须是完整列名，请在原文件补齐列名后重新上传（平台不猜测列名）；Excel 可在下方指定表头所在行号后重新解析。',
  },
  ROW_WIDTH: {
    title: '部分行列数与表头不一致（ROW_WIDTH）',
    advice: '请按下方列出的行号修正原文件后重新上传，平台不会自动补空或截断。',
  },
  QUOTE_UNCLOSED: {
    title: 'CSV 引号未闭合（QUOTE_UNCLOSED）',
    advice: '请检查下方起始行附近的双引号配对，修正后重新上传。',
  },
  DATE_AMBIGUOUS: {
    title: '日期日月顺序存在歧义（DATE_AMBIGUOUS）',
    advice: '例如 01/02/2026 无法区分日月，请在下方指定日期顺序后重新解析。',
  },
  TYPE_CONFLICT: {
    title: '单元格值与已确认类型冲突（TYPE_CONFLICT）',
    advice: '请修正原文件中不兼容的单元格，或调整列类型后重新解析。',
  },
}

const NOTICE_LABELS: Record<Schemas['FileNotice']['code'], string> = {
  PRECISION_LOST: '长编号按数字存储已丢失精度（PRECISION_LOST）',
  NUMBER_AS_TEXT: '列内混有非数字内容，已按文本保留（NUMBER_AS_TEXT）',
}

const COLUMN_TYPE_OPTIONS: ReadonlyArray<{
  value: Schemas['ParseColumnType']['type']
  label: string
}> = [
  { value: 'text', label: '文本' },
  { value: 'decimal', label: '小数/金额' },
  { value: 'date', label: '日期' },
  { value: 'datetime', label: '日期时间' },
  { value: 'boolean', label: '布尔' },
]

const renamedChanges = computed(() =>
  (changes.value?.changes ?? []).filter(
    (c): c is Schemas['StructureRenamed'] => c.kind === 'renamed',
  ),
)
const missingChanges = computed(() =>
  (changes.value?.changes ?? []).filter(
    (c): c is Schemas['StructureMissing'] => c.kind === 'missing',
  ),
)
const retypedChanges = computed(() =>
  (changes.value?.changes ?? []).filter(
    (c): c is Schemas['StructureRetyped'] => c.kind === 'type_changed',
  ),
)
const addedChanges = computed(() =>
  (changes.value?.changes ?? []).filter(
    (c): c is Schemas['StructureAdded'] => c.kind === 'added',
  ),
)

const canReconfigure = computed(() => {
  if (!changes.value) return false
  if (props.versionMeta?.is_current) return false
  return changes.value.status === 'needs_action' || changes.value.status === 'failed'
})

const canActivate = computed(() => {
  if (!changes.value) return false
  if (props.versionMeta?.is_current) return false
  return changes.value.status === 'needs_action' || changes.value.status === 'ready'
})

function stopPoll() {
  pollCancelled = true
  if (pollTimer !== null) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

onUnmounted(stopPoll)

function hydrateForms(data: FileChanges) {
  parseForm.encoding = data.csv?.encoding ?? ''
  parseForm.delimiter = data.csv?.delimiter ?? ''
  parseForm.dateOrder = data.csv?.date_order ?? ''
  parseForm.headerRows =
    !isCsv.value && data.preview.length > 0
      ? data.preview
          .filter((p) => Boolean(p.sheet))
          .map((p) => ({ sheet: p.sheet ?? 'Sheet1', row: 1 }))
      : []
  parseForm.columnTypes = []

  for (const key of Object.keys(renameMappings)) {
    delete renameMappings[key]
  }
  for (const item of data.changes) {
    if (item.kind === 'renamed') {
      renameMappings[item.field_id] = {
        new_physical_name: item.candidates[0] ?? '',
        keep_ai_visible: false,
      }
    }
  }
  acceptedMissing.value = new Set()
}

async function fetchChanges() {
  if (!props.fileVersionId) return
  loading.value = true
  loadError.value = null
  reparseError.value = ''
  activateError.value = ''
  try {
    const data = await call(
      api.GET('/api/v1/my/file-versions/{id}/changes', {
        params: { path: { id: props.fileVersionId } },
      }),
    )
    changes.value = data
    hydrateForms(data)
  } catch (error) {
    loadError.value = error
  } finally {
    loading.value = false
  }
}

watch(
  () => [open.value, props.fileVersionId] as const,
  ([visible, id]) => {
    stopPoll()
    if (visible && id) {
      void fetchChanges()
    }
    if (!visible) {
      reparseTaskId.value = null
      reparseError.value = ''
      activateError.value = ''
    }
  },
  { immediate: true },
)

function addHeaderRow() {
  parseForm.headerRows.push({ sheet: `Sheet${parseForm.headerRows.length + 1}`, row: 1 })
}

function removeHeaderRow(idx: number) {
  parseForm.headerRows.splice(idx, 1)
}

function addColumnType() {
  const firstSheet = changes.value?.preview[0]?.sheet ?? ''
  const firstCol = changes.value?.preview[0]?.columns[0] ?? ''
  parseForm.columnTypes.push({ sheet: firstSheet, column: firstCol, type: 'text' })
}

function removeColumnType(idx: number) {
  parseForm.columnTypes.splice(idx, 1)
}

function toggleMissing(fieldId: string, checked: boolean) {
  const next = new Set(acceptedMissing.value)
  if (checked) next.add(fieldId)
  else next.delete(fieldId)
  acceptedMissing.value = next
}

/** 提交新的解析配置并轮询重新解析任务。 */
async function submitParseConfig() {
  if (!props.fileVersionId || reparsing.value) return
  reparsing.value = true
  reparseError.value = ''
  reparseTaskId.value = null

  const body: Schemas['ParseConfig'] = {}
  if (isCsv.value) {
    if (parseForm.encoding) body.encoding = parseForm.encoding
    if (parseForm.delimiter) body.delimiter = parseForm.delimiter
  } else {
    const validHeaders = parseForm.headerRows
      .filter((h) => h.sheet.trim() && Number.isInteger(Number(h.row)) && Number(h.row) >= 1)
      .map((h) => ({ sheet: h.sheet.trim(), row: Number(h.row) }))
    if (validHeaders.length) body.header_rows = validHeaders
  }
  if (parseForm.dateOrder) body.date_order = parseForm.dateOrder
  const validTypes = parseForm.columnTypes
    .filter((c) => c.column.trim())
    .map((c) => ({
      sheet: isCsv.value ? null : c.sheet.trim() || null,
      column: c.column.trim(),
      type: c.type,
    }))
  if (validTypes.length) body.column_types = validTypes

  try {
    const refTask = await call(
      api.PUT('/api/v1/my/file-versions/{id}/parse-config', {
        params: { path: { id: props.fileVersionId } },
        body,
      }),
    )
    reparseTaskId.value = refTask.task_id
    showToast('已提交重新解析配置')
    pollCancelled = false
    for (let i = 0; i < 60 && !pollCancelled; i += 1) {
      const task = await call(
        api.GET('/api/v1/tasks/{id}', {
          params: { path: { id: refTask.task_id } },
        }),
      )
      if (pollCancelled) return
      if (task.status === 'queued' || task.status === 'running') {
        await new Promise<void>((resolve) => {
          pollTimer = setTimeout(resolve, props.pollIntervalMs)
        })
        continue
      }
      break
    }
    if (!pollCancelled) {
      await fetchChanges()
      emit('reparsed')
    }
  } catch (error) {
    reparseError.value = isProblem(error) ? error.detail : '更新解析配置失败，请重试'
  } finally {
    reparsing.value = false
  }
}

/** 确认差异并启用该版本（或将当前版本退回至此版本）。 */
async function submitActivate() {
  if (!props.fileVersionId || activating.value) return
  activating.value = true
  activateError.value = ''

  const mappings: Schemas['StructureMapping'][] = []
  const missingList = new Set<string>(acceptedMissing.value)

  for (const item of renamedChanges.value) {
    const choice = renameMappings[item.field_id]
    if (choice && choice.new_physical_name.trim()) {
      mappings.push({
        field_id: item.field_id,
        new_physical_name: choice.new_physical_name.trim(),
        keep_ai_visible: Boolean(choice.keep_ai_visible),
      })
    } else {
      // 未指定改名映射时按缺失确认，避免服务端遗漏
      missingList.add(item.field_id)
    }
  }

  try {
    const activated = await call(
      api.POST('/api/v1/my/file-versions/{id}/activate', {
        params: { path: { id: props.fileVersionId } },
        body: {
          mappings,
          accept_missing: Array.from(missingList),
        },
      }),
    )
    showToast(`已启用文件版本 F${activated.file_version_no}`)
    open.value = false
    emit('activated', activated)
  } catch (error) {
    activateError.value = isProblem(error) ? error.detail : '启用文件版本失败，请稍后重试'
  } finally {
    activating.value = false
  }
}

function delimiterDisplay(d: Schemas['CsvFormat']['delimiter']): string {
  switch (d) {
    case ',':
      return '逗号（,）'
    case '\t':
      return '制表符（Tab）'
    case ';':
      return '分号（;）'
    case '|':
      return '竖线（|）'
    default:
      return '未识别'
  }
}

function dateOrderDisplay(order: Schemas['CsvFormat']['date_order']): string {
  switch (order) {
    case 'ymd':
      return '年-月-日（YMD）'
    case 'dmy':
      return '日/月/年（DMY）'
    case 'mdy':
      return '月/日/年（MDY）'
    default:
      return '自动识别'
  }
}

function statusBadgeTone(status: FileChanges['status']): 'ok' | 'warn' | 'danger' | 'neutral' {
  switch (status) {
    case 'ready':
      return 'ok'
    case 'needs_action':
      return 'warn'
    case 'failed':
      return 'danger'
    default:
      return 'neutral'
  }
}

function statusBadgeLabel(status: FileChanges['status']): string {
  switch (status) {
    case 'ready':
      return '已就绪'
    case 'needs_action':
      return '待确认处理'
    case 'failed':
      return '解析失败'
    case 'parsing':
      return '解析中'
    case 'uploaded':
      return '待解析'
    case 'deleted':
      return '内容已删除'
  }
}
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent class="max-h-[90dvh] overflow-y-auto sm:max-w-[760px]">
      <div class="flex flex-col gap-4" data-file-changes-dialog>
        <DialogHeader>
          <DialogTitle class="flex flex-wrap items-center gap-2">
            <span>
              文件版本核对与差异
              <template v-if="changes">· F{{ changes.file_version_no }}</template>
            </span>
            <StatusBadge v-if="changes" :tone="statusBadgeTone(changes.status)">
              {{ statusBadgeLabel(changes.status) }}
            </StatusBadge>
            <StatusBadge v-if="versionMeta?.is_current" tone="primary">当前版本</StatusBadge>
          </DialogTitle>
          <DialogDescription>
            {{ versionMeta?.original_name ?? '查看解析结果、前 5 行纯文本预览、换版差异与金额对比。' }}
          </DialogDescription>
        </DialogHeader>

        <SkeletonBlock v-if="loading" :lines="5" :line-height="26" label="正在加载文件差异" />

        <ErrorState v-else-if="loadError" :error="loadError" @retry="fetchChanges" />

        <div v-else-if="changes" class="flex flex-col gap-4">
          <!-- 1. 解析失败原因与出错行号 -->
          <section v-if="changes.failure_code" class="flex flex-col gap-2" data-parse-failure-section>
            <NoticeBar tone="danger" :title="FAILURE_LABELS[changes.failure_code].title">
              <p class="m-0">{{ FAILURE_LABELS[changes.failure_code].advice }}</p>
              <p
                v-if="changes.failure_code === 'HEADER_INVALID' && isCsv"
                class="m-0 mt-1 font-[650]"
                data-csv-no-header-warning
              >
                CSV 必须具备完整首行列名，无法跳过表头或由系统自动命名，请补齐后重新上传。
              </p>
            </NoticeBar>

            <div
              v-if="changes.problems.length"
              class="rounded-xl border border-danger-line bg-danger/40 p-3 text-[12.5px]"
            >
              <p class="m-0 mb-1.5 font-[650] text-danger-ink">定位到的异常位置：</p>
              <ul class="m-0 list-disc space-y-1 pl-4 text-danger-ink">
                <li v-for="(prob, idx) in changes.problems" :key="idx">
                  <span v-if="prob.sheet">工作表「{{ prob.sheet }}」· </span>
                  <span v-if="prob.column">列「{{ prob.column }}」· </span>
                  共 {{ prob.row_count }} 行（示例行号：{{ prob.rows.join('、') || '—' }}）
                </li>
              </ul>
            </div>
          </section>

          <!-- 2. 解析警告（PRECISION_LOST / NUMBER_AS_TEXT） -->
          <section v-if="changes.notices.length" class="flex flex-col gap-2" data-parse-notices>
            <NoticeBar
              v-for="(notice, idx) in changes.notices"
              :key="idx"
              tone="warn"
              :title="NOTICE_LABELS[notice.code]"
            >
              <span v-if="notice.sheet">工作表「{{ notice.sheet }}」· </span>
              <span v-if="notice.column">列「{{ notice.column }}」· </span>
              涉及 {{ notice.row_count }} 行（示例行号：{{ notice.rows.join('、') || '—' }}）
            </NoticeBar>
          </section>

          <!-- 3. CSV 自动识别摘要 -->
          <section
            v-if="changes.csv"
            class="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-secondary/50 px-3.5 py-2.5 text-[12.5px]"
            data-csv-detected-summary
          >
            <span class="font-[650] text-foreground">当前识别：</span>
            <span>编码 {{ changes.csv.encoding ?? '未识别' }}</span>
            <StatusBadge v-if="changes.csv.encoding_guessed" tone="warn">
              推断编码 · 请核对下方样例无乱码
            </StatusBadge>
            <span>· 分隔符 {{ delimiterDisplay(changes.csv.delimiter) }}</span>
            <span>· 日期序 {{ dateOrderDisplay(changes.csv.date_order) }}</span>
          </section>

          <!-- 4. 前 5 行纯文本预览 -->
          <section v-if="changes.preview.length" class="flex flex-col gap-2.5" data-file-preview>
            <h3 class="m-0 text-[13.5px] font-[700] text-foreground">
              前 5 行纯文本预览（原样展示，不执行公式）
            </h3>
            <div
              v-for="(sheet, sIdx) in changes.preview"
              :key="sIdx"
              class="overflow-x-auto rounded-xl border border-border bg-card"
            >
              <div
                v-if="sheet.sheet"
                class="border-b border-border bg-secondary/60 px-3 py-1.5 text-[12px] font-[650] text-foreground"
              >
                工作表：{{ sheet.sheet }}
              </div>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead v-for="(col, cIdx) in sheet.columns" :key="cIdx" class="whitespace-nowrap">
                      {{ col || `(空列名 #${cIdx + 1})` }}
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  <TableRow v-for="(row, rIdx) in sheet.rows.slice(0, 5)" :key="rIdx">
                    <TableCell
                      v-for="(cell, cellIdx) in row"
                      :key="cellIdx"
                      class="max-w-[200px] truncate font-mono text-[12px]"
                    >
                      <span v-if="cell === null" class="text-muted-foreground">(空)</span>
                      <template v-else>{{ cell }}</template>
                    </TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </div>
          </section>

          <!-- 5. 重新指定解析配置（CSV 编码/分隔符/日期序/列类型；Excel 表头行/日期序/列类型） -->
          <section
            v-if="canReconfigure"
            class="flex flex-col gap-3 rounded-xl border border-border bg-secondary/35 p-3.5"
            data-parse-config-section
          >
            <div class="flex items-center justify-between gap-2">
              <div>
                <h3 class="m-0 text-[13.5px] font-[700] text-foreground">调整解析配置并重新解析</h3>
                <p class="m-0 mt-0.5 text-[12px] text-muted-foreground">
                  {{
                    isCsv
                      ? '可指定 CSV 编码、分隔符、日期顺序与列类型（CSV 首行固定为列名）。'
                      : '可指定各工作表表头所在行号、日期顺序与列类型。'
                  }}
                </p>
              </div>
            </div>

            <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <label v-if="isCsv" class="flex flex-col gap-1 text-[12.5px]">
                <span class="font-[600] text-foreground">文件编码</span>
                <select
                  v-model="parseForm.encoding"
                  data-parse-encoding
                  class="h-9 rounded-md border border-input bg-card px-2.5 text-[13px] text-foreground"
                >
                  <option value="">自动识别</option>
                  <option value="utf-8">UTF-8</option>
                  <option value="gb18030">GB18030（中文常见）</option>
                  <option value="utf-16">UTF-16</option>
                </select>
              </label>

              <label v-if="isCsv" class="flex flex-col gap-1 text-[12.5px]">
                <span class="font-[600] text-foreground">分隔符</span>
                <select
                  v-model="parseForm.delimiter"
                  data-parse-delimiter
                  class="h-9 rounded-md border border-input bg-card px-2.5 text-[13px] text-foreground"
                >
                  <option value="">自动识别</option>
                  <option value=",">逗号（,）</option>
                  <option value="&#9;">制表符（Tab）</option>
                  <option value=";">分号（;）</option>
                  <option value="|">竖线（|）</option>
                </select>
              </label>

              <label class="flex flex-col gap-1 text-[12.5px]">
                <span class="font-[600] text-foreground">日期顺序</span>
                <select
                  v-model="parseForm.dateOrder"
                  data-parse-date-order
                  class="h-9 rounded-md border border-input bg-card px-2.5 text-[13px] text-foreground"
                >
                  <option value="">自动识别</option>
                  <option value="ymd">年-月-日（YMD）</option>
                  <option value="dmy">日/月/年（DMY）</option>
                  <option value="mdy">月/日/年（MDY）</option>
                </select>
              </label>
            </div>

            <!-- Excel 工作表表头行设置（GAP-08，CSV 不显示） -->
            <div v-if="!isCsv" class="flex flex-col gap-2" data-excel-header-rows>
              <div class="flex items-center justify-between">
                <span class="text-[12.5px] font-[600] text-foreground">Excel 表头所在行号</span>
                <Button type="button" size="mini" variant="outline" @click="addHeaderRow">
                  <Plus :size="12" aria-hidden="true" />
                  指定工作表表头行
                </Button>
              </div>
              <div
                v-for="(hr, idx) in parseForm.headerRows"
                :key="idx"
                class="flex flex-wrap items-center gap-2"
              >
                <Input
                  v-model="hr.sheet"
                  placeholder="工作表名"
                  class="h-8 w-44 text-[12.5px]"
                />
                <Input
                  v-model.number="hr.row"
                  type="number"
                  min="1"
                  placeholder="表头行号"
                  class="h-8 w-28 text-[12.5px]"
                />
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  class="size-7"
                  aria-label="移除表头行配置"
                  @click="removeHeaderRow(idx)"
                >
                  <Trash2 :size="13" aria-hidden="true" />
                </Button>
              </div>
            </div>

            <!-- 列类型覆盖 -->
            <div class="flex flex-col gap-2">
              <div class="flex items-center justify-between">
                <span class="text-[12.5px] font-[600] text-foreground">指定列类型（可选）</span>
                <Button type="button" size="mini" variant="outline" @click="addColumnType">
                  <Plus :size="12" aria-hidden="true" />
                  添加列类型覆盖
                </Button>
              </div>
              <div
                v-for="(ct, idx) in parseForm.columnTypes"
                :key="idx"
                class="flex flex-wrap items-center gap-2"
              >
                <Input
                  v-if="!isCsv"
                  v-model="ct.sheet"
                  placeholder="工作表名"
                  class="h-8 w-32 text-[12.5px]"
                />
                <Input
                  v-model="ct.column"
                  placeholder="列名"
                  class="h-8 w-40 text-[12.5px]"
                />
                <select
                  v-model="ct.type"
                  class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px] text-foreground"
                >
                  <option v-for="opt in COLUMN_TYPE_OPTIONS" :key="opt.value" :value="opt.value">
                    {{ opt.label }}
                  </option>
                </select>
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  class="size-7"
                  aria-label="移除列类型覆盖"
                  @click="removeColumnType(idx)"
                >
                  <Trash2 :size="13" aria-hidden="true" />
                </Button>
              </div>
            </div>

            <NoticeBar v-if="reparseError" tone="danger">{{ reparseError }}</NoticeBar>

            <div class="flex items-center justify-between gap-2">
              <span v-if="reparseTaskId" class="text-[12px] text-muted-foreground">
                最近重新解析任务：{{ reparseTaskId }}
              </span>
              <span v-else />
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-submit-parse-config
                :disabled="reparsing"
                @click="submitParseConfig"
              >
                <LoaderCircle v-if="reparsing" :size="13" class="animate-spin" aria-hidden="true" />
                <RefreshCw v-else :size="13" aria-hidden="true" />
                {{ reparsing ? '正在重新解析…' : '按此配置重新解析' }}
              </Button>
            </div>
          </section>

          <!-- 6. 受影响范围与金额合计/时间覆盖前后对比 -->
          <section
            v-if="
              changes.affected.boards > 0 ||
                changes.affected.shares > 0 ||
                changes.totals.length > 0 ||
                changes.coverage.length > 0
            "
            class="flex flex-col gap-3"
            data-diff-impact-section
          >
            <NoticeBar tone="info" title="启用影响范围">
              本次换版涉及 <strong>{{ changes.affected.boards }}</strong> 个看板与
              <strong>{{ changes.affected.shares }}</strong> 条只读分享；兼容看板将在打开时自动切换，不兼容将停在旧版。
            </NoticeBar>

            <!-- 金额合计前后对比 -->
            <div v-if="changes.totals.length" class="flex flex-col gap-1.5">
              <h3 class="m-0 text-[13.5px] font-[700] text-foreground">金额列合计前后对比</h3>
              <div class="overflow-x-auto rounded-xl border border-border bg-card">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>表</TableHead>
                      <TableHead>金额列</TableHead>
                      <TableHead class="text-right">换版前合计</TableHead>
                      <TableHead class="text-right">新版合计</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    <TableRow v-for="(item, idx) in changes.totals" :key="idx">
                      <TableCell>{{ item.table }}</TableCell>
                      <TableCell class="font-[550]">{{ item.field }}</TableCell>
                      <TableCell class="text-right font-mono">{{ item.before ?? '—' }}</TableCell>
                      <TableCell class="text-right font-mono font-[650]">
                        {{ item.now ?? '—' }}
                      </TableCell>
                    </TableRow>
                  </TableBody>
                </Table>
              </div>
            </div>

            <!-- 时间覆盖范围变化 -->
            <div v-if="changes.coverage.length" class="flex flex-col gap-1.5">
              <h3 class="m-0 text-[13.5px] font-[700] text-foreground">时间覆盖范围变化</h3>
              <div class="overflow-x-auto rounded-xl border border-border bg-card">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>表 / 时间列</TableHead>
                      <TableHead>旧版覆盖范围</TableHead>
                      <TableHead>新版覆盖范围</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    <TableRow v-for="(cov, idx) in changes.coverage" :key="idx">
                      <TableCell>{{ cov.table }} · {{ cov.field }}</TableCell>
                      <TableCell class="text-[12.5px] text-muted-foreground">
                        <template v-if="cov.before">
                          {{ formatDateTime(cov.before.earliest) }} 至
                          {{ formatDateTime(cov.before.latest) }}
                        </template>
                        <template v-else>—</template>
                      </TableCell>
                      <TableCell class="text-[12.5px]">
                        <template v-if="cov.now">
                          {{ formatDateTime(cov.now.earliest) }} 至
                          {{ formatDateTime(cov.now.latest) }}
                        </template>
                        <template v-else>无覆盖数据</template>
                      </TableCell>
                    </TableRow>
                  </TableBody>
                </Table>
              </div>
            </div>
          </section>

          <!-- 7. 结构变化处理（改名映射 / 缺失确认 / 类型变化 / 新增列） -->
          <section
            v-if="changes.changes.length"
            class="flex flex-col gap-3 rounded-xl border border-border bg-card p-3.5"
            data-structure-changes
          >
            <h3 class="m-0 text-[13.5px] font-[700] text-foreground">结构变化与映射确认</h3>

            <!-- 改名列映射 -->
            <div v-if="renamedChanges.length" class="flex flex-col gap-2">
              <p class="m-0 text-[12.5px] font-[600] text-foreground">可能改名的列</p>
              <div
                v-for="item in renamedChanges"
                :key="item.field_id"
                class="flex flex-col gap-2 rounded-lg border border-border bg-secondary/40 p-2.5"
              >
                <div class="flex flex-wrap items-center justify-between gap-2 text-[12.5px]">
                  <span>
                    表「{{ item.table }}」原列 <strong>{{ item.from }}</strong>
                  </span>
                  <select
                    v-if="renameMappings[item.field_id]"
                    v-model="renameMappings[item.field_id]!.new_physical_name"
                    :data-rename-select="item.field_id"
                    class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px] text-foreground"
                  >
                    <option value="">不映射（按缺失处理）</option>
                    <option v-for="cand in item.candidates" :key="cand" :value="cand">
                      映射到新列：{{ cand }}
                    </option>
                  </select>
                </div>
                <label
                  v-if="renameMappings[item.field_id]?.new_physical_name"
                  class="flex items-center gap-2 text-[12px] text-muted-foreground"
                >
                  <Checkbox
                    :model-value="renameMappings[item.field_id]!.keep_ai_visible"
                    :data-keep-ai="item.field_id"
                    @update:model-value="
                      (val) => {
                        if (renameMappings[item.field_id]) {
                          renameMappings[item.field_id]!.keep_ai_visible = Boolean(val)
                        }
                      }
                    "
                  />
                  <span>改名后的新列名继续允许 AI 使用（keep_ai_visible，默认关闭）</span>
                </label>
              </div>
            </div>

            <!-- 缺失列确认 -->
            <div v-if="missingChanges.length" class="flex flex-col gap-1.5">
              <p class="m-0 text-[12.5px] font-[600] text-foreground">已缺失的列</p>
              <label
                v-for="item in missingChanges"
                :key="item.field_id"
                class="flex items-center gap-2 rounded-lg border border-warn-line bg-warn/50 px-3 py-2 text-[12.5px]"
              >
                <Checkbox
                  :model-value="acceptedMissing.has(item.field_id)"
                  :data-accept-missing="item.field_id"
                  @update:model-value="(val) => toggleMissing(item.field_id, Boolean(val))"
                />
                <span>
                  表「{{ item.table }}」缺少列 <strong>{{ item.name }}</strong>
                  （确认不再提供；用到此列的页面将停在旧版）
                </span>
              </label>
            </div>

            <!-- 类型不兼容 -->
            <div v-if="retypedChanges.length" class="flex flex-col gap-1.5">
              <p class="m-0 text-[12.5px] font-[600] text-foreground">类型变化</p>
              <div
                v-for="item in retypedChanges"
                :key="item.field_id"
                class="flex items-center gap-2 rounded-lg border border-danger-line bg-danger/40 px-3 py-2 text-[12.5px] text-danger-ink"
              >
                <AlertTriangle :size="14" aria-hidden="true" />
                <span>
                  表「{{ item.table }}」列「{{ item.name }}」类型由 {{ item.before }} 变为
                  {{ item.now }}
                </span>
              </div>
            </div>

            <!-- 新增列 -->
            <div v-if="addedChanges.length" class="flex flex-col gap-1">
              <p class="m-0 text-[12.5px] font-[600] text-foreground">新增列</p>
              <div class="flex flex-wrap gap-1.5">
                <StatusBadge v-for="(item, idx) in addedChanges" :key="idx" tone="info">
                  {{ item.table }}.{{ item.name }}
                </StatusBadge>
              </div>
            </div>
          </section>

          <!-- 8. 业务键与关系检查结果 -->
          <section
            v-if="changes.keys.length || changes.relations.length"
            class="grid grid-cols-1 gap-3 sm:grid-cols-2"
          >
            <div v-if="changes.keys.length" class="rounded-xl border border-border bg-card p-3">
              <h4 class="m-0 mb-2 text-[12.5px] font-[700]">业务标识检查</h4>
              <ul class="m-0 list-none space-y-1.5 p-0 text-[12.5px]">
                <li
                  v-for="(k, idx) in changes.keys"
                  :key="idx"
                  class="flex items-center justify-between gap-2"
                >
                  <span>{{ k.table }}</span>
                  <StatusBadge :tone="k.unique && k.empty_rows === 0 ? 'ok' : 'warn'">
                    {{
                      k.unique && k.empty_rows === 0
                        ? '唯一且无空值'
                        : `唯一:${k.unique ? '是' : '否'} · 空值:${k.empty_rows}`
                    }}
                  </StatusBadge>
                </li>
              </ul>
            </div>

            <div v-if="changes.relations.length" class="rounded-xl border border-border bg-card p-3">
              <h4 class="m-0 mb-2 text-[12.5px] font-[700]">关联关系匹配度</h4>
              <ul class="m-0 list-none space-y-1.5 p-0 text-[12.5px]">
                <li
                  v-for="rel in changes.relations"
                  :key="rel.id"
                  class="flex items-center justify-between gap-2"
                >
                  <span class="font-mono text-[12px]">{{ rel.id }}</span>
                  <StatusBadge :tone="rel.ok ? 'ok' : 'warn'">
                    {{ rel.matched_before ?? '—' }}% → {{ rel.matched_now ?? '—' }}%
                  </StatusBadge>
                </li>
              </ul>
            </div>
          </section>

          <NoticeBar v-if="activateError" tone="danger">{{ activateError }}</NoticeBar>
        </div>

        <DialogFooter>
          <Button type="button" variant="outline" @click="open = false">关闭</Button>
          <Button
            v-if="canActivate"
            type="button"
            data-activate-file-version
            :disabled="activating || reparsing"
            @click="submitActivate"
          >
            <LoaderCircle v-if="activating" :size="14" class="animate-spin" aria-hidden="true" />
            <CheckCircle2 v-else :size="14" aria-hidden="true" />
            {{
              changes?.status === 'ready'
                ? `启用 F${changes.file_version_no}（退回此版本）`
                : `确认并启用 F${changes?.file_version_no ?? ''}`
            }}
          </Button>
        </DialogFooter>
      </div>
    </DialogContent>
  </Dialog>
</template>
