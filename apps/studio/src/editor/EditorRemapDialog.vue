<script setup lang="ts">
/**
 * 换绑字段与更换数据源弹窗：
 * 调用 `POST /api/v1/boards/{board_id}/draft/remap`（携带 `If-Match`），
 * 替换草稿计划中引用的表与字段或切换至另一数据源/文件版本，遇到 409 `STRUCTURE_CHANGED` 时逐项展示未映射冲突。
 */
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
} from '@agent-studio/ui'
import { LoaderCircle, Plus, Trash2 } from '@lucide/vue'
import { computed, reactive, ref, watch } from 'vue'
import { api, call, ifMatch } from '@/api/client'
import { isProblem } from '@/api/problem'
import type { components } from '@/api/schema'
import NoticeBar from '@/components/NoticeBar.vue'
import { showToast } from '@/composables/toast'
import { useEditorStore } from './useEditorStore'

type Schemas = components['schemas']

/** 控制弹窗显示。 */
const open = defineModel<boolean>('open', { required: true })

const emit = defineEmits<{
  /** 换绑成功后回传最新修订号，通知宿主重新加载最新草稿。 */
  remapped: [payload: { revision: number; etag: string }]
}>()

const store = useEditorStore()

const loadingSources = ref(false)
const availableSources = ref<Schemas['CatalogSourceItem'][]>([])
const targetCatalog = ref<Schemas['CatalogView'] | null>(null)
const targetFileVersions = ref<Schemas['FileVersionItem'][]>([])

const form = reactive({
  toSourceId: '',
  toFileVersionId: '',
  tables: [] as Array<{ from: string; to: string }>,
  fields: [] as Array<{ from: string; to: string }>,
})

const submitting = ref(false)
const submitError = ref('')
const structureIssues = ref<string[]>([])

const targetFields = computed<Array<{ id: string; label: string }>>(() => {
  const out: Array<{ id: string; label: string }> = []
  for (const tbl of targetCatalog.value?.tables ?? []) {
    for (const f of tbl.fields) {
      out.push({ id: f.id, label: `${tbl.name}.${f.name} (${f.id})` })
    }
  }
  return out
})

/** 从草稿现有计划中提取涉及的表与字段编号，方便一键预填待换绑项。 */
function collectUsedIds() {
  const tableIds = new Set<string>()
  const fieldIds = new Set<string>()
  for (const plan of store.plans) {
    tableIds.add(plan.base.table)
    plan.base.grain.forEach((f) => fieldIds.add(f))
    plan.lookups?.forEach((lk) => tableIds.add(lk.table))
    plan.rollups?.forEach((ru) => {
      tableIds.add(ru.table)
      ru.measures.forEach((m) => {
        if (m.field) fieldIds.add(m.field)
      })
    })
    plan.dimensions?.forEach((d) => fieldIds.add(d.field))
    plan.columns?.forEach((c) => {
      if ('field' in c) fieldIds.add(c.field)
    })
    plan.filters?.forEach((flt) => {
      if ('field' in flt) fieldIds.add(flt.field)
    })
  }
  return { tables: Array.from(tableIds), fields: Array.from(fieldIds) }
}

async function loadTargetMeta(sourceId: string) {
  targetCatalog.value = null
  targetFileVersions.value = []
  if (!sourceId) return
  try {
    targetCatalog.value = await call(
      api.GET('/api/v1/sources/{source_id}/catalog', {
        params: { path: { source_id: sourceId } },
      }),
    )
  } catch {
    // 忽略目录加载失败，用户仍可手填编号
  }
  const sourceMeta = availableSources.value.find((s) => s.id === sourceId)
  if (sourceMeta && sourceMeta.scope === 'personal') {
    try {
      const page = await call(
        api.GET('/api/v1/my/sources/{id}/file-versions', {
          params: { path: { id: sourceId } },
        }),
      )
      targetFileVersions.value = page.items.filter((v) => v.status !== 'deleted')
    } catch {
      // 忽略版本列表加载失败
    }
  }
}

async function initDialog() {
  submitError.value = ''
  structureIssues.value = []
  form.toSourceId = store.sourceId
  form.toFileVersionId = ''
  const used = collectUsedIds()
  form.tables = used.tables.map((id) => ({ from: id, to: '' }))
  form.fields = used.fields.slice(0, 8).map((id) => ({ from: id, to: '' }))

  loadingSources.value = true
  try {
    const res = await call(api.GET('/api/v1/sources'))
    availableSources.value = res.items
  } catch {
    availableSources.value = []
  } finally {
    loadingSources.value = false
  }
  await loadTargetMeta(form.toSourceId)
}

watch(open, (visible) => {
  if (visible) void initDialog()
})

watch(
  () => form.toSourceId,
  (next) => {
    if (open.value && next) {
      form.toFileVersionId = ''
      void loadTargetMeta(next)
    }
  },
)

function addTablePair() {
  form.tables.push({ from: '', to: '' })
}

function addFieldPair() {
  form.fields.push({ from: '', to: '' })
}

async function submitRemap() {
  if (submitting.value || !form.toSourceId) return
  submitting.value = true
  submitError.value = ''
  structureIssues.value = []

  const body: Schemas['DraftRemap'] = {
    to_source_id: form.toSourceId,
    to_file_version_id: form.toFileVersionId || null,
    tables: form.tables
      .filter((t) => t.from.trim() && t.to.trim())
      .map((t) => ({ from: t.from.trim(), to: t.to.trim() })),
    fields: form.fields
      .filter((f) => f.from.trim() && f.to.trim())
      .map((f) => ({ from: f.from.trim(), to: f.to.trim() })),
  }

  try {
    const res = await call(
      api.POST('/api/v1/boards/{board_id}/draft/remap', {
        params: {
          path: { board_id: store.boardId },
          header: ifMatch(store.etag),
        },
        body,
      }),
    )
    const nextEtag = `"${res.revision}"`
    store.updateRevision(res.revision, nextEtag)
    showToast('字段/数据源换绑已完成，请重新确认口径与预览')
    open.value = false
    emit('remapped', { revision: res.revision, etag: nextEtag })
  } catch (error) {
    if (isProblem(error, 'REVISION_CONFLICT')) {
      store.setConflict({
        detail: error.detail,
        latestRevision:
          typeof error.details.revision === 'number' ? error.details.revision : null,
        updatedBy:
          typeof error.details.updated_by === 'string' ? error.details.updated_by : null,
      })
      submitError.value = error.detail
      return
    }
    if (isProblem(error, 'STRUCTURE_CHANGED')) {
      submitError.value = error.detail
      const raw = error.details.issues
      if (Array.isArray(raw)) {
        structureIssues.value = raw.map((item) =>
          typeof item === 'string' ? item : JSON.stringify(item),
        )
      }
      return
    }
    submitError.value = isProblem(error) ? error.detail : '换绑失败，请检查映射后重试'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent class="max-h-[88dvh] overflow-y-auto sm:max-w-[640px]">
      <div class="flex flex-col gap-3.5" data-editor-remap-dialog>
        <DialogHeader>
          <DialogTitle>换绑字段 / 更换数据源</DialogTitle>
          <DialogDescription>
            仅替换草稿中引用的表和字段编号，布局、组件、口径公式与交互保持不变；换绑后需重新确认计算说明并核对预览。
          </DialogDescription>
        </DialogHeader>

        <div class="flex flex-col gap-3.5">
          <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label class="flex flex-col gap-1 text-[12.5px]">
              <span class="font-[600]">目标数据源</span>
              <select
                v-model="form.toSourceId"
                data-remap-source-select
                class="h-9 rounded-md border border-input bg-card px-2.5 text-[13px]"
                :disabled="loadingSources || submitting"
              >
                <option :value="store.sourceId">当前来源（{{ store.sourceId }}）</option>
                <option
                  v-for="src in availableSources.filter((s) => s.id !== store.sourceId)"
                  :key="src.id"
                  :value="src.id"
                >
                  {{ src.name }}（{{ src.kind }}）
                </option>
              </select>
            </label>

            <label v-if="targetFileVersions.length" class="flex flex-col gap-1 text-[12.5px]">
              <span class="font-[600]">目标文件版本（可选）</span>
              <select
                v-model="form.toFileVersionId"
                data-remap-file-version-select
                class="h-9 rounded-md border border-input bg-card px-2.5 text-[13px]"
                :disabled="submitting"
              >
                <option value="">沿用来源当前文件版本</option>
                <option v-for="fv in targetFileVersions" :key="fv.id" :value="fv.id">
                  F{{ fv.file_version_no }} · {{ fv.original_name }}
                </option>
              </select>
            </label>
          </div>

          <!-- 表映射 -->
          <div class="flex flex-col gap-2">
            <div class="flex items-center justify-between">
              <span class="text-[12.5px] font-[650]">表映射（更换数据源时填写）</span>
              <Button type="button" size="mini" variant="outline" @click="addTablePair">
                <Plus :size="12" aria-hidden="true" />
                添加表映射
              </Button>
            </div>
            <div v-for="(pair, idx) in form.tables" :key="idx" class="flex items-center gap-2">
              <Input v-model="pair.from" placeholder="原表 ID（tb_...）" class="h-8 text-[12px]" />
              <span class="text-muted-foreground">→</span>
              <select
                v-if="targetCatalog?.tables.length"
                v-model="pair.to"
                class="h-8 flex-1 rounded-md border border-input bg-card px-2 text-[12px]"
              >
                <option value="">不更换该表</option>
                <option v-for="t in targetCatalog.tables" :key="t.id" :value="t.id">
                  {{ t.name }} ({{ t.id }})
                </option>
              </select>
              <Input
                v-else
                v-model="pair.to"
                placeholder="新表 ID（tb_...）"
                class="h-8 text-[12px]"
              />
              <Button
                type="button"
                size="icon"
                variant="ghost"
                class="size-7"
                aria-label="删除表映射行"
                @click="form.tables.splice(idx, 1)"
              >
                <Trash2 :size="12" aria-hidden="true" />
              </Button>
            </div>
          </div>

          <!-- 字段映射 -->
          <div class="flex flex-col gap-2">
            <div class="flex items-center justify-between">
              <span class="text-[12.5px] font-[650]">字段换绑映射</span>
              <Button type="button" size="mini" variant="outline" @click="addFieldPair">
                <Plus :size="12" aria-hidden="true" />
                添加字段映射
              </Button>
            </div>
            <div v-for="(pair, idx) in form.fields" :key="idx" class="flex items-center gap-2">
              <Input v-model="pair.from" placeholder="原字段 ID（fd_...）" class="h-8 text-[12px]" />
              <span class="text-muted-foreground">→</span>
              <select
                v-if="targetFields.length"
                v-model="pair.to"
                class="h-8 flex-1 rounded-md border border-input bg-card px-2 text-[12px]"
              >
                <option value="">保持原字段</option>
                <option v-for="f in targetFields" :key="f.id" :value="f.id">
                  {{ f.label }}
                </option>
              </select>
              <Input
                v-else
                v-model="pair.to"
                placeholder="新字段 ID（fd_...）"
                class="h-8 text-[12px]"
              />
              <Button
                type="button"
                size="icon"
                variant="ghost"
                class="size-7"
                aria-label="删除字段映射行"
                @click="form.fields.splice(idx, 1)"
              >
                <Trash2 :size="12" aria-hidden="true" />
              </Button>
            </div>
          </div>

          <NoticeBar v-if="submitError" tone="danger" data-remap-error>
            <p class="m-0">{{ submitError }}</p>
            <ul v-if="structureIssues.length" class="m-0 mt-1 list-disc pl-4">
              <li v-for="(issue, idx) in structureIssues" :key="idx">{{ issue }}</li>
            </ul>
          </NoticeBar>
        </div>

        <DialogFooter>
          <Button type="button" variant="outline" :disabled="submitting" @click="open = false">
            取消
          </Button>
          <Button
            type="button"
            data-submit-remap
            :disabled="submitting || !form.toSourceId"
            @click="submitRemap"
          >
            <LoaderCircle v-if="submitting" :size="14" class="animate-spin" aria-hidden="true" />
            确认换绑
          </Button>
        </DialogFooter>
      </div>
    </DialogContent>
  </Dialog>
</template>
