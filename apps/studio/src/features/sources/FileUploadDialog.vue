<script setup lang="ts">
/**
 * 个人文件上传与更新换版弹窗（P-16）：
 * - 新建模式调用 `POST /api/v1/my/sources`，更新换版模式调用 `POST /api/v1/my/sources/{id}/file-versions`；
 * - 提交前在浏览器端严格预检 50 MiB 上限与扩展名（换版禁止 CSV 与 Excel 互换）；
 * - 携带 `Idempotency-Key` 提交，随后轮询 `GET /api/v1/tasks/{id}`，解析停在 `needs_action` 或 `failed` 时立即通知父级打开核对弹窗。
 */
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  FormField,
  Input,
} from '@agent-studio/ui'
import { FileSpreadsheet, LoaderCircle, Upload } from '@lucide/vue'
import { computed, onUnmounted, ref, watch } from 'vue'
import { api, call, withTimeout } from '@/api/client'
import { IdempotentSubmission } from '@/api/idempotency'
import { isProblem } from '@/api/problem'
import type { components } from '@/api/schema'
import NoticeBar from '@/components/NoticeBar.vue'
import { showToast } from '@/composables/toast'
import { formatBytes } from './format'

type Schemas = components['schemas']

/** 单文件大小上限：50 MiB。 */
const MAX_FILE_BYTES = 50 * 1024 * 1024
/** 上传与文件解析轮询超时设置。 */
const UPLOAD_TIMEOUT_MS = 60_000
/** 任务轮询最大次数，防止异常任务无限轮询。 */
const MAX_POLL_ATTEMPTS = 120

/** FileUploadDialog 组件属性。 */
interface Props {
  /** 弹窗操作模式：`create` 新建个人文件，`replace` 整份替换更新版本。 */
  mode: 'create' | 'replace'
  /** 换版模式下的目标个人来源。 */
  source?: Schemas['MySourceItem'] | null
  /** 轮询解析任务的间隔毫秒数，默认 400ms。 @default 400 */
  pollIntervalMs?: number
}

const props = withDefaults(defineProps<Props>(), {
  source: null,
  pollIntervalMs: 400,
})

/** 控制弹窗显示。 */
const open = defineModel<boolean>('open', { required: true })

const emit = defineEmits<{
  /** 解析完成且无需额外人工干预时触发。 */
  completed: [
    payload: {
      sourceId: string
      fileVersionId: string
      fileVersionNo: number
      sameAsVersionNo: number | null
      task: Schemas['TaskDetail']
    },
  ]
  /** 解析停在 `needs_action` 或 `failed` 时触发，交由父级打开差异/核对弹窗。 */
  needsAction: [
    payload: {
      sourceId: string
      fileVersionId: string
      fileVersionNo: number
    },
  ]
}>()

const submission = new IdempotentSubmission()
const fileInputRef = ref<HTMLInputElement | null>(null)
const selectedFile = ref<File | null>(null)
const customName = ref('')
const dragging = ref(false)
const clientError = ref('')
const submitError = ref('')
const uploading = ref(false)
const polling = ref(false)
const accepted = ref<Schemas['FileUploadAccepted'] | null>(null)
const pollTask = ref<Schemas['TaskDetail'] | null>(null)

let pollCancelled = false
let pollTimer: ReturnType<typeof setTimeout> | null = null

const isReplace = computed(() => props.mode === 'replace')

const acceptAttr = computed(() => {
  if (!isReplace.value || !props.source) return '.xlsx,.xls,.csv'
  return props.source.kind === 'csv' ? '.csv' : '.xlsx,.xls'
})

const formatHint = computed(() => {
  if (!isReplace.value || !props.source) {
    return '支持 .xlsx、.xls、.csv 格式，单文件不超过 50 MiB'
  }
  return props.source.kind === 'csv'
    ? '当前来源为 CSV，只能使用 .csv 文件更新（不可换为 Excel），上限 50 MiB'
    : '当前来源为 Excel，可使用 .xlsx 或 .xls 文件更新（不可换为 CSV），上限 50 MiB'
})

function stopPolling() {
  pollCancelled = true
  if (pollTimer !== null) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
  polling.value = false
}

function resetState() {
  stopPolling()
  selectedFile.value = null
  customName.value = ''
  dragging.value = false
  clientError.value = ''
  submitError.value = ''
  uploading.value = false
  accepted.value = null
  pollTask.value = null
  submission.done()
  if (fileInputRef.value) fileInputRef.value.value = ''
}

watch(open, (visible) => {
  if (!visible) {
    resetState()
  }
})

onUnmounted(() => {
  stopPolling()
})

/** 校验文件扩展名与 50 MiB 大小限制，不通过时返回中文提示。 */
function validateSelectedFile(file: File): string {
  const lower = file.name.toLowerCase()
  const isCsv = lower.endsWith('.csv')
  const isExcel = lower.endsWith('.xlsx') || lower.endsWith('.xls')

  if (!isCsv && !isExcel) {
    return '仅支持 .xlsx、.xls 或 .csv 文件'
  }
  if (isReplace.value && props.source) {
    if (props.source.kind === 'csv' && !isCsv) {
      return 'CSV 来源只能使用 .csv 文件换版，不能与 Excel 互换'
    }
    if (props.source.kind === 'excel' && !isExcel) {
      return 'Excel 来源只能使用 .xlsx 或 .xls 文件换版，不能与 CSV 互换'
    }
  }
  if (file.size > MAX_FILE_BYTES) {
    return `文件大小为 ${formatBytes(file.size)}，超出 50 MiB 上限，请精简后再上传`
  }
  if (file.size === 0) {
    return '所选文件为空，请选择包含表头与数据的文件'
  }
  return ''
}

function pickFile(file: File | null | undefined) {
  clientError.value = ''
  submitError.value = ''
  if (!file) {
    selectedFile.value = null
    return
  }
  const err = validateSelectedFile(file)
  if (err) {
    selectedFile.value = null
    clientError.value = err
    return
  }
  selectedFile.value = file
  if (!isReplace.value && !customName.value.trim()) {
    customName.value = file.name.replace(/\.(xlsx|xls|csv)$/i, '')
  }
}

function onInputChange(event: Event) {
  const input = event.target as HTMLInputElement
  pickFile(input.files?.[0])
}

function onDrop(event: DragEvent) {
  dragging.value = false
  pickFile(event.dataTransfer?.files?.[0])
}

/** 根据任务终态与 result 字段判断是否需要打开核对弹窗。 */
function taskRequiresAction(task: Schemas['TaskDetail']): boolean {
  if (task.status === 'waiting_user' || task.status === 'failed') return true
  const result = task.result
  if (!result) return false
  const fileStatus = result.status ?? result.file_status
  return fileStatus === 'needs_action' || fileStatus === 'failed'
}

/** 轮询解析任务状态直至结束或停在人工核对环节。 */
async function pollParseTask(info: Schemas['FileUploadAccepted']) {
  pollCancelled = false
  polling.value = true
  let attempts = 0

  while (!pollCancelled && attempts < MAX_POLL_ATTEMPTS) {
    attempts += 1
    try {
      const task = await call(
        api.GET('/api/v1/tasks/{id}', {
          params: { path: { id: info.task_id } },
        }),
      )
      if (pollCancelled) return
      pollTask.value = task

      if (task.status === 'queued' || task.status === 'running') {
        await new Promise<void>((resolve) => {
          pollTimer = setTimeout(resolve, props.pollIntervalMs)
        })
        continue
      }

      polling.value = false
      if (taskRequiresAction(task)) {
        open.value = false
        emit('needsAction', {
          sourceId: info.source_id,
          fileVersionId: info.file_version_id,
          fileVersionNo: info.file_version_no,
        })
        return
      }

      if (task.status === 'cancelled') {
        submitError.value = '文件解析任务已取消，可重新上传'
        return
      }

      showToast(
        info.same_as_version_no != null
          ? `文件已登记为 F${info.file_version_no}（与 F${info.same_as_version_no} 内容一致）`
          : `文件 F${info.file_version_no} 已解析就绪`,
      )
      open.value = false
      emit('completed', {
        sourceId: info.source_id,
        fileVersionId: info.file_version_id,
        fileVersionNo: info.file_version_no,
        sameAsVersionNo: info.same_as_version_no,
        task,
      })
      return
    } catch (error) {
      if (pollCancelled) return
      polling.value = false
      submitError.value = isProblem(error)
        ? error.detail
        : '查询文件解析状态失败，请关闭后在版本列表中查看'
      return
    }
  }

  if (!pollCancelled) {
    polling.value = false
    submitError.value = '解析耗时较长，任务仍在后台运行，请稍后在版本列表刷新查看'
  }
}

async function handleSubmit() {
  if (uploading.value || polling.value) return
  if (!selectedFile.value) {
    clientError.value = '请先选择要上传的文件'
    return
  }
  const err = validateSelectedFile(selectedFile.value)
  if (err) {
    clientError.value = err
    return
  }

  uploading.value = true
  submitError.value = ''

  const file = selectedFile.value
  const trimmedName = customName.value.trim()
  const fingerprint = {
    mode: props.mode,
    sourceId: props.source?.id ?? null,
    name: trimmedName || null,
    fileName: file.name,
    size: file.size,
    lastModified: file.lastModified,
  }
  const headers = submission.headers(fingerprint)

  const formData = new FormData()
  formData.append('file', file)
  if (!isReplace.value && trimmedName) {
    formData.append('name', trimmedName)
  }

  try {
    let result: Schemas['FileUploadAccepted']
    if (isReplace.value && props.source) {
      result = await call(
        api.POST('/api/v1/my/sources/{id}/file-versions', {
          params: {
            path: { id: props.source.id },
            header: headers,
          },
          body: { file: file.name },
          bodySerializer: () => formData,
          fetch: withTimeout(UPLOAD_TIMEOUT_MS),
        }),
      )
    } else {
      result = await call(
        api.POST('/api/v1/my/sources', {
          params: { header: headers },
          body: { file: file.name, name: trimmedName || null },
          bodySerializer: () => formData,
          fetch: withTimeout(UPLOAD_TIMEOUT_MS),
        }),
      )
    }

    submission.done()
    accepted.value = result
    uploading.value = false
    await pollParseTask(result)
  } catch (error) {
    uploading.value = false
    submitError.value = isProblem(error) ? error.detail : '上传文件失败，请稍后重试'
  }
}

function openChangesNow() {
  if (!accepted.value) return
  const info = accepted.value
  stopPolling()
  open.value = false
  emit('needsAction', {
    sourceId: info.source_id,
    fileVersionId: info.file_version_id,
    fileVersionNo: info.file_version_no,
  })
}
// 首页从单源菜单选取的文件也走相同的格式、大小和空文件校验。
defineExpose({ pickFile })
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent class="max-h-[88dvh] overflow-y-auto sm:max-w-[520px]">
      <div class="flex flex-col gap-3.5" data-file-upload-dialog>
        <DialogHeader>
          <DialogTitle>
            {{ isReplace ? `上传新版文件 · ${source?.name ?? ''}` : '上传个人文件' }}
          </DialogTitle>
          <DialogDescription>
            {{
              isReplace
                ? '上传新版本将产生独立不可变文件版本 Fn，兼容变化自动切换，不兼容时停在旧版待确认。'
                : '个人文件仅本人可用，上传后表结构与明细立即可用，允许 AI 使用默认关闭。'
            }}
          </DialogDescription>
        </DialogHeader>

        <div class="flex flex-col gap-3.5">
          <NoticeBar
            v-if="isReplace"
            tone="warn"
            title="整份替换，不自动拼接历史数据"
            data-replace-notice
          >
            新上传的文件将整份替换当前数据版本（不会把本月与上月自动合并）。历史文件版本仍会保留，可随时核对差异或退回。
          </NoticeBar>

          <!-- 文件拖放与选择区 -->
          <div
            class="flex flex-col items-center justify-center gap-2 rounded-xl border-[1.5px] border-dashed px-4 py-6 text-center transition-colors"
            :class="
              dragging
                ? 'border-primary bg-accent'
                : 'border-[var(--as-upload-border)] bg-[var(--as-upload-bg)]'
            "
            @dragover.prevent="dragging = true"
            @dragleave.prevent="dragging = false"
            @drop.prevent="onDrop"
          >
            <div class="grid size-10 place-items-center rounded-xl bg-accent text-primary">
              <FileSpreadsheet v-if="selectedFile" :size="20" aria-hidden="true" />
              <Upload v-else :size="20" aria-hidden="true" />
            </div>

            <template v-if="selectedFile">
              <p class="m-0 text-[13.5px] font-[650] text-foreground" data-selected-file-name>
                {{ selectedFile.name }}
              </p>
              <p class="m-0 text-[12px] text-muted-foreground">
                {{ formatBytes(selectedFile.size) }}
              </p>
            </template>
            <template v-else>
              <p class="m-0 text-[13.5px] font-[600] text-foreground">
                拖拽文件到此处，或点击选择本地文件
              </p>
              <p class="m-0 text-[12px] text-muted-foreground">{{ formatHint }}</p>
            </template>

            <input
              ref="fileInputRef"
              type="file"
              class="sr-only"
              data-file-input
              :accept="acceptAttr"
              :disabled="uploading || polling"
              @change="onInputChange"
            />
            <Button
              type="button"
              size="sm"
              variant="outline"
              :disabled="uploading || polling"
              @click="fileInputRef?.click()"
            >
              {{ selectedFile ? '重新选择文件' : '选择文件' }}
            </Button>
          </div>

          <FormField
            v-if="!isReplace"
            label="文件显示名称（可选）"
            hint="留空时默认使用去除扩展名后的文件名，不能与已有个人文件重名"
          >
            <Input
              v-model="customName"
              name="source_name"
              placeholder="例如：华东 Q4 销售台账"
              maxlength="80"
              :disabled="uploading || polling"
            />
          </FormField>

          <NoticeBar v-if="clientError" tone="danger" data-file-client-error>
            {{ clientError }}
          </NoticeBar>

          <NoticeBar v-if="submitError" tone="danger" data-file-submit-error>
            {{ submitError }}
          </NoticeBar>

          <!-- 解析进度条 -->
          <NoticeBar
            v-if="polling && accepted"
            tone="info"
            title="文件已接收，正在后台解析与检查结构…"
            data-upload-polling
          >
            版本 F{{ accepted.file_version_no }} · 任务编号 {{ accepted.task_id }}
            <span v-if="pollTask?.stage">（阶段：{{ pollTask.stage }}）</span>
            <template #actions>
              <Button type="button" size="mini" variant="outline" @click="openChangesNow">
                查看核对页
              </Button>
            </template>
          </NoticeBar>
        </div>

        <DialogFooter>
          <Button type="button" variant="outline" :disabled="uploading" @click="open = false">
            取消
          </Button>
          <Button
            type="button"
            data-file-upload-submit
            :disabled="uploading || polling || !selectedFile"
            @click="handleSubmit"
          >
            <LoaderCircle
              v-if="uploading || polling"
              :size="14"
              class="animate-spin"
              aria-hidden="true"
            />
            {{
              uploading
                ? '正在上传…'
                : polling
                  ? '正在解析…'
                  : isReplace
                    ? '上传并解析新版'
                    : '上传并解析'
            }}
          </Button>
        </DialogFooter>
      </div>
    </DialogContent>
  </Dialog>
</template>
