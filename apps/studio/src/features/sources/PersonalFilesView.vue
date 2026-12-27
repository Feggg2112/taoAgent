<script setup lang="ts">
/**
 * 个人文件管理页（P-15）：
 * - 展示本人名下全部 `.xlsx` / `.xls` / `.csv` 文件（当前版本、最新版本、待确认疑点数、引用数、AI 开关态）；
 * - 详情区提供：文件版本历史（含核对解析、差异启用/退回与引用保护删除）、个人文件业务标识与工作表关系疑点确认
 *   （仅提供确认/拒绝，不设暂不确认 defer 按钮）、以及本人允许 AI 使用的范围配置（`dry_run` 预览 + `If-Match`）。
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
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@agent-studio/ui'
import { useQuery } from '@tanstack/vue-query'
import {
  AlertTriangle,
  CheckCircle2,
  FileSpreadsheet,
  GitBranch,
  KeyRound,
  LoaderCircle,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  XCircle,
} from '@lucide/vue'
import { computed, reactive, ref, watch } from 'vue'
import { api, call, callWithRevision, ifMatch } from '@/api/client'
import { isProblem, toProblem } from '@/api/problem'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import PageHeader from '@/components/PageHeader.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import {
  businessKeyDoubtLabel,
  businessKeyStatusMeta,
  cardinalityLabel,
  fieldTypeLabel,
  formatMatchRate,
  originLabel,
  relationDoubtLabel,
  relationStatusMeta,
  tablePhysicalLabel,
} from '@/features/catalog/format'
import FileChangesDialog from './FileChangesDialog.vue'
import FileReferencesDialog, { type DeleteFileTarget } from './FileReferencesDialog.vue'
import FileUploadDialog from './FileUploadDialog.vue'
import { formatBytes, formatDateTime, sourceKindLabel, sourceStatusMeta } from './format'

type Schemas = components['schemas']

/** 详情页签：文件版本 / 疑点确认 / 允许 AI 使用范围。 */
type DetailTab = 'versions' | 'doubts' | 'ai'

const selectedSourceId = ref<string | null>(null)
const activeTab = ref<DetailTab>('versions')

/** 我的文件列表。 */
const sourcesQuery = useQuery(
  {
    queryKey: ['my-sources'],
    queryFn: ({ signal }) => call(api.GET('/api/v1/my/sources', { signal })),
  },
  queryClient,
)

const sources = computed<Schemas['MySourceItem'][]>(() => sourcesQuery.data.value?.items ?? [])

watch(
  sources,
  (list) => {
    if (!list.length) {
      selectedSourceId.value = null
      return
    }
    if (!selectedSourceId.value || !list.some((item) => item.id === selectedSourceId.value)) {
      selectedSourceId.value = list[0]!.id
    }
  },
  { immediate: true },
)

const selectedSummary = computed<Schemas['MySourceItem'] | null>(
  () => sources.value.find((s) => s.id === selectedSourceId.value) ?? null,
)

/** 详情与乐观锁修订号（ETag）。 */
const sourceRevision = ref<string | null>(null)
const detailQuery = useQuery(
  {
    queryKey: computed(() => ['my-source-detail', selectedSourceId.value]),
    enabled: computed(() => Boolean(selectedSourceId.value)),
    queryFn: async ({ signal }) => {
      const res = await callWithRevision(
        api.GET('/api/v1/my/sources/{id}', {
          params: { path: { id: selectedSourceId.value! } },
          signal,
        }),
      )
      sourceRevision.value = res.revision
      return res.data
    },
  },
  queryClient,
)

const selectedDetail = computed<Schemas['MySourceDetail'] | null>(
  () => detailQuery.data.value ?? null,
)

/** 文件版本列表。 */
const versionsQuery = useQuery(
  {
    queryKey: computed(() => ['my-source-versions', selectedSourceId.value]),
    enabled: computed(() => Boolean(selectedSourceId.value)),
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/my/sources/{id}/file-versions', {
          params: { path: { id: selectedSourceId.value! } },
          signal,
        }),
      ),
  },
  queryClient,
)

const fileVersions = computed<Schemas['FileVersionItem'][]>(
  () => versionsQuery.data.value?.items ?? [],
)

/** 目录快照（表与字段），供业务标识、关系和 AI 范围配置使用。 */
const catalogQuery = useQuery(
  {
    queryKey: computed(() => ['source-catalog', selectedSourceId.value]),
    enabled: computed(
      () => Boolean(selectedSourceId.value) && (activeTab.value === 'doubts' || activeTab.value === 'ai'),
    ),
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/sources/{source_id}/catalog', {
          params: { path: { source_id: selectedSourceId.value! } },
          signal,
        }),
      ),
  },
  queryClient,
)

const catalogTables = computed<Schemas['CatalogTableView'][]>(
  () => catalogQuery.data.value?.tables ?? [],
)

/** 工作表关系列表（含候选与已拒绝）。 */
const relationsQuery = useQuery(
  {
    queryKey: computed(() => ['my-source-relations', selectedSourceId.value]),
    enabled: computed(() => Boolean(selectedSourceId.value) && activeTab.value === 'doubts'),
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/my/sources/{id}/relations', {
          params: { path: { id: selectedSourceId.value! } },
          signal,
        }),
      ),
  },
  queryClient,
)

const relations = computed<Schemas['RelationDetail'][]>(
  () => relationsQuery.data.value?.items ?? [],
)

/** 当前查看业务标识的表编号。 */
const selectedTableId = ref('')
watch(
  catalogTables,
  (list) => {
    if (!list.length) {
      selectedTableId.value = ''
      return
    }
    if (!selectedTableId.value || !list.some((t) => t.id === selectedTableId.value)) {
      selectedTableId.value = list[0]!.id
    }
  },
  { immediate: true },
)

/** 选中表的业务标识列表。 */
const businessKeysQuery = useQuery(
  {
    queryKey: computed(() => ['my-table-business-keys', selectedTableId.value]),
    enabled: computed(() => Boolean(selectedTableId.value) && activeTab.value === 'doubts'),
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/my/tables/{id}/business-keys', {
          params: { path: { id: selectedTableId.value } },
          signal,
        }),
      ),
  },
  queryClient,
)

const businessKeys = computed<Schemas['BusinessKeyDetail'][]>(
  () => businessKeysQuery.data.value?.items ?? [],
)

// ---------------------------------------------------------------- 上传 / 核对 / 删除弹窗状态

const uploadDialogOpen = ref(false)
const uploadMode = ref<'create' | 'replace'>('create')

const changesDialogOpen = ref(false)
const changesFileVersionId = ref<string | null>(null)
const changesVersionMeta = ref<Schemas['FileVersionItem'] | null>(null)

const referencesDialogOpen = ref(false)
const deleteTarget = ref<DeleteFileTarget | null>(null)

function openCreateUpload() {
  uploadMode.value = 'create'
  uploadDialogOpen.value = true
}

function openReplaceUpload() {
  if (!selectedSummary.value) return
  uploadMode.value = 'replace'
  uploadDialogOpen.value = true
}

function openChangesForVersion(version: Schemas['FileVersionItem']) {
  changesFileVersionId.value = version.id
  changesVersionMeta.value = version
  changesDialogOpen.value = true
}

function openReferencesForVersion(version: Schemas['FileVersionItem']) {
  if (!selectedSummary.value) return
  deleteTarget.value = {
    kind: 'version',
    sourceId: selectedSummary.value.id,
    sourceName: selectedSummary.value.name,
    fileVersion: version,
  }
  referencesDialogOpen.value = true
}

function openReferencesForSource() {
  if (!selectedSummary.value) return
  deleteTarget.value = {
    kind: 'source',
    source: selectedSummary.value,
  }
  referencesDialogOpen.value = true
}

async function refreshAll() {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: ['my-sources'] }),
    selectedSourceId.value
      ? queryClient.invalidateQueries({ queryKey: ['my-source-detail', selectedSourceId.value] })
      : Promise.resolve(),
    selectedSourceId.value
      ? queryClient.invalidateQueries({ queryKey: ['my-source-versions', selectedSourceId.value] })
      : Promise.resolve(),
    selectedSourceId.value
      ? queryClient.invalidateQueries({ queryKey: ['source-catalog', selectedSourceId.value] })
      : Promise.resolve(),
    selectedSourceId.value
      ? queryClient.invalidateQueries({ queryKey: ['my-source-relations', selectedSourceId.value] })
      : Promise.resolve(),
    selectedTableId.value
      ? queryClient.invalidateQueries({ queryKey: ['my-table-business-keys', selectedTableId.value] })
      : Promise.resolve(),
  ])
}

async function handleUploadCompleted(payload: { sourceId: string }) {
  selectedSourceId.value = payload.sourceId
  await refreshAll()
}

async function handleUploadNeedsAction(payload: { sourceId: string; fileVersionId: string }) {
  selectedSourceId.value = payload.sourceId
  await refreshAll()
  const matched = fileVersions.value.find((v) => v.id === payload.fileVersionId) ?? null
  changesFileVersionId.value = payload.fileVersionId
  changesVersionMeta.value = matched
  changesDialogOpen.value = true
}

async function handleDeleted(payload: { kind: 'version' | 'source'; id: string }) {
  if (payload.kind === 'source' && selectedSourceId.value === payload.id) {
    selectedSourceId.value = null
  }
  await refreshAll()
}

// ---------------------------------------------------------------- 业务标识与工作表关系疑点确认（不设 defer）

const bkBusyId = ref<string | null>(null)
const bkError = ref('')
const bkCreateOpen = ref(false)
const bkKind = ref<'identity' | 'reference'>('identity')
const bkSelectedFields = ref<Set<string>>(new Set())
const bkSubmitting = ref(false)

const relBusyId = ref<string | null>(null)
const relError = ref('')
const relCreateOpen = ref(false)
const relSubmitting = ref(false)
const relForm = reactive({
  replacesId: null as string | null,
  fromTable: '',
  toTable: '',
  keys: [{ from_field: '', to_field: '' }] as Schemas['RelationKeyPair'][],
})

const selectedTable = computed(
  () => catalogTables.value.find((t) => t.id === selectedTableId.value) ?? null,
)

function tableLabel(tableId: string): string {
  const found = catalogTables.value.find((t) => t.id === tableId)
  return found ? tablePhysicalLabel(found) : tableId
}

function fieldLabel(tableId: string, fieldId: string): string {
  const table = catalogTables.value.find((t) => t.id === tableId)
  const field = table?.fields.find((f) => f.id === fieldId)
  return field ? `${field.name}（${field.physical_name}）` : fieldId
}

function fieldsOfTable(tableId: string): Schemas['CatalogFieldView'][] {
  return catalogTables.value.find((t) => t.id === tableId)?.fields ?? []
}

function toggleBkField(fieldId: string, checked: boolean) {
  const next = new Set(bkSelectedFields.value)
  if (checked) next.add(fieldId)
  else next.delete(fieldId)
  bkSelectedFields.value = next
}

async function decideBusinessKey(id: string, action: 'confirm' | 'reject') {
  if (bkBusyId.value) return
  bkBusyId.value = id
  bkError.value = ''
  try {
    if (action === 'confirm') {
      await call(api.POST('/api/v1/my/business-keys/{id}/confirm', { params: { path: { id } } }))
      showToast('已确认业务标识')
    } else {
      await call(api.POST('/api/v1/my/business-keys/{id}/reject', { params: { path: { id } } }))
      showToast('已拒绝该业务标识候选')
    }
    await refreshAll()
  } catch (error) {
    bkError.value = isProblem(error) ? error.detail : '处理业务标识失败，请稍后重试'
  } finally {
    bkBusyId.value = null
  }
}

async function createBusinessKey() {
  if (!selectedTableId.value || !bkSelectedFields.value.size || bkSubmitting.value) return
  bkSubmitting.value = true
  bkError.value = ''
  try {
    await call(
      api.POST('/api/v1/my/tables/{id}/business-keys', {
        params: { path: { id: selectedTableId.value } },
        body: {
          kind: bkKind.value,
          columns: Array.from(bkSelectedFields.value).map((field_id) => ({ field_id })),
        },
      }),
    )
    bkSelectedFields.value = new Set()
    bkCreateOpen.value = false
    showToast('已补录业务标识')
    await refreshAll()
  } catch (error) {
    bkError.value = isProblem(error) ? error.detail : '补录业务标识失败，请稍后重试'
  } finally {
    bkSubmitting.value = false
  }
}

async function decideRelation(id: string, action: 'confirm' | 'reject') {
  if (relBusyId.value) return
  relBusyId.value = id
  relError.value = ''
  try {
    if (action === 'confirm') {
      await call(
        api.POST('/api/v1/my/relations/{id}/confirm', {
          params: { path: { id } },
          body: {},
        }),
      )
      showToast('已确认工作表关系')
    } else {
      await call(
        api.POST('/api/v1/my/relations/{id}/reject', {
          params: { path: { id } },
          body: {},
        }),
      )
      showToast('已拒绝该工作表关系')
    }
    await refreshAll()
  } catch (error) {
    relError.value = isProblem(error) ? error.detail : '处理工作表关系失败，请稍后重试'
  } finally {
    relBusyId.value = null
  }
}

function openCreateRelation(replaceTarget?: Schemas['RelationDetail']) {
  relError.value = ''
  if (replaceTarget) {
    relForm.replacesId = replaceTarget.id
    relForm.fromTable = replaceTarget.from_table
    relForm.toTable = replaceTarget.to_table
    relForm.keys = replaceTarget.keys.map((k) => ({ ...k }))
  } else {
    relForm.replacesId = null
    relForm.fromTable = catalogTables.value[0]?.id ?? ''
    relForm.toTable = catalogTables.value[1]?.id ?? catalogTables.value[0]?.id ?? ''
    relForm.keys = [{ from_field: '', to_field: '' }]
  }
  relCreateOpen.value = true
}

async function submitCreateRelation() {
  if (!selectedSourceId.value || relSubmitting.value) return
  const validKeys = relForm.keys.filter((k) => k.from_field && k.to_field)
  if (!relForm.fromTable || !relForm.toTable || !validKeys.length) {
    relError.value = '请选择源表、目标表与至少一对关联字段'
    return
  }
  relSubmitting.value = true
  relError.value = ''
  try {
    await call(
      api.POST('/api/v1/my/sources/{id}/relations', {
        params: { path: { id: selectedSourceId.value } },
        body: {
          from_table: relForm.fromTable,
          to_table: relForm.toTable,
          keys: validKeys,
          replaces_id: relForm.replacesId,
        },
      }),
    )
    relCreateOpen.value = false
    showToast(relForm.replacesId ? '已纠正工作表关系' : '已补录工作表关系')
    await refreshAll()
  } catch (error) {
    relError.value = isProblem(error) ? error.detail : '保存工作表关系失败，请稍后重试'
  } finally {
    relSubmitting.value = false
  }
}

// ---------------------------------------------------------------- 允许 AI 使用范围（dry_run 预览 + If-Match）

interface TableAiDraft {
  table_id: string
  ai_visible: boolean
  ai_field_ids: Set<string>
}

const aiDrafts = reactive<Record<string, TableAiDraft>>({})
const aiError = ref('')
const aiPreviewing = ref(false)
const aiPreviewOpen = ref(false)
const aiPreviewData = ref<Schemas['AccessPolicyPreview'] | null>(null)
const aiPreviewError = ref('')
const aiAck = ref(false)
const aiRequireAck = ref(false)
const aiCommitting = ref(false)
const aiAppliedResult = ref<Schemas['AccessPolicyApplied'] | null>(null)

function syncAiDraftFromCatalog() {
  for (const key of Object.keys(aiDrafts)) {
    delete aiDrafts[key]
  }
  for (const table of catalogTables.value) {
    aiDrafts[table.id] = {
      table_id: table.id,
      ai_visible: table.ai_visible,
      ai_field_ids: new Set(table.fields.filter((f) => f.ai_visible).map((f) => f.id)),
    }
  }
  aiError.value = ''
}

watch(
  () => [selectedSourceId.value, catalogTables.value],
  () => {
    syncAiDraftFromCatalog()
  },
  { immediate: true },
)

function setTableAiVisible(tableId: string, checked: boolean) {
  const draft = aiDrafts[tableId]
  const table = catalogTables.value.find((t) => t.id === tableId)
  if (!draft || !table) return
  draft.ai_visible = checked
  if (checked && draft.ai_field_ids.size === 0) {
    draft.ai_field_ids = new Set(table.fields.map((f) => f.id))
  } else if (!checked) {
    draft.ai_field_ids = new Set()
  }
}

function toggleFieldAi(tableId: string, fieldId: string, checked: boolean) {
  const draft = aiDrafts[tableId]
  if (!draft) return
  const next = new Set(draft.ai_field_ids)
  if (checked) {
    next.add(fieldId)
    draft.ai_visible = true
  } else {
    next.delete(fieldId)
  }
  draft.ai_field_ids = next
}

function setAllAi(enabled: boolean) {
  for (const table of catalogTables.value) {
    const draft = aiDrafts[table.id]
    if (!draft) continue
    draft.ai_visible = enabled
    draft.ai_field_ids = enabled ? new Set(table.fields.map((f) => f.id)) : new Set()
  }
}

const aiScopeExpanded = computed(() => {
  if (aiRequireAck.value) return true
  for (const table of catalogTables.value) {
    const draft = aiDrafts[table.id]
    if (!draft) continue
    if (draft.ai_visible && !table.ai_visible) return true
    const baseline = new Set(table.fields.filter((f) => f.ai_visible).map((f) => f.id))
    for (const fid of draft.ai_field_ids) {
      if (!baseline.has(fid)) return true
    }
  }
  return false
})

function buildAiPolicyPayload(
  dryRun: boolean,
  acknowledged: boolean,
): Schemas['MyAccessPolicyUpdate'] {
  return {
    dry_run: dryRun,
    ai_disclosure_acknowledged: acknowledged,
    tables: catalogTables.value.map((table) => {
      const draft = aiDrafts[table.id]
      if (!draft || !draft.ai_visible) {
        return { table_id: table.id, ai_visible: false, ai_field_ids: [] }
      }
      return {
        table_id: table.id,
        ai_visible: true,
        ai_field_ids: Array.from(draft.ai_field_ids),
      }
    }),
  }
}

/** 预览个人文件 AI 授权变更（`dry_run: true` + `If-Match`）。 */
async function requestAiPreview() {
  if (!selectedSourceId.value || aiPreviewing.value) return
  if (!sourceRevision.value) {
    await detailQuery.refetch()
  }
  if (!sourceRevision.value) {
    aiError.value = '缺少来源修订号，请刷新后重试'
    return
  }

  aiPreviewing.value = true
  aiError.value = ''
  aiPreviewError.value = ''
  aiAck.value = false
  aiRequireAck.value = false
  try {
    const res = await call(
      api.PUT('/api/v1/my/sources/{id}/access-policy', {
        params: {
          path: { id: selectedSourceId.value },
          header: ifMatch(sourceRevision.value),
        },
        body: buildAiPolicyPayload(true, false),
      }),
    )
    aiPreviewData.value = res as Schemas['AccessPolicyPreview']
    aiPreviewOpen.value = true
  } catch (rawError) {
    const error = toProblem(rawError)
    if (isProblem(error, 'REVISION_CONFLICT')) {
      aiError.value = '文件配置已在其他窗口更新，已为您重新加载最新修订号，请重试'
      await detailQuery.refetch()
    } else {
      aiError.value = isProblem(error) ? error.detail : '生成 AI 授权预览失败，请重试'
    }
  } finally {
    aiPreviewing.value = false
  }
}

/** 经预览确认后带 `If-Match` 正式保存个人文件 AI 范围。 */
async function commitAiPolicy() {
  if (!selectedSourceId.value || !sourceRevision.value || aiCommitting.value) return
  if (aiScopeExpanded.value && !aiAck.value) {
    aiPreviewError.value = 'AI 范围已扩大，请先勾选确认外发白名单说明'
    return
  }

  aiCommitting.value = true
  aiPreviewError.value = ''
  try {
    const { data, response } = await api.PUT('/api/v1/my/sources/{id}/access-policy', {
      params: {
        path: { id: selectedSourceId.value },
        header: ifMatch(sourceRevision.value),
      },
      body: buildAiPolicyPayload(false, aiScopeExpanded.value ? aiAck.value : true),
    })
    const nextEtag = response.headers.get('ETag')
    if (nextEtag) sourceRevision.value = nextEtag
    aiAppliedResult.value = data as Schemas['AccessPolicyApplied']
    aiPreviewOpen.value = false
    showToast('允许 AI 使用范围已保存')
    await refreshAll()
  } catch (rawError) {
    const error = toProblem(rawError)
    if (isProblem(error, 'REVISION_CONFLICT')) {
      aiPreviewError.value = '文件配置修订号已变化，已刷新最新配置，请重新预览'
      await detailQuery.refetch()
    } else if (isProblem(error, 'VALIDATION_FAILED')) {
      aiRequireAck.value = true
      aiPreviewError.value = error.detail
    } else {
      aiPreviewError.value = isProblem(error) ? error.detail : '保存 AI 授权范围失败，请重试'
    }
  } finally {
    aiCommitting.value = false
  }
}

function versionStatusMeta(status: Schemas['FileVersionItem']['status']): {
  label: string
  tone: 'ok' | 'warn' | 'danger' | 'neutral' | 'info'
} {
  switch (status) {
    case 'ready':
      return { label: '已就绪', tone: 'ok' }
    case 'needs_action':
      return { label: '待核对', tone: 'warn' }
    case 'failed':
      return { label: '解析失败', tone: 'danger' }
    case 'parsing':
    case 'uploaded':
      return { label: '解析中', tone: 'info' }
    case 'deleted':
      return { label: '内容已删', tone: 'neutral' }
  }
}
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col overflow-hidden p-5 max-[760px]:p-3.5" data-personal-files-view>
    <PageHeader
      title="个人文件"
      description="仅本人可见的 Excel（.xlsx / .xls）与 CSV 私有文件；不限数量与容量配额，单文件上限 50 MiB。"
    >
      <template #actions>
        <Button type="button" variant="outline" size="sm" @click="refreshAll">
          <RefreshCw :size="14" aria-hidden="true" />
          刷新
        </Button>
        <Button type="button" size="sm" data-open-upload-file @click="openCreateUpload">
          <Upload :size="14" aria-hidden="true" />
          上传个人文件
        </Button>
      </template>
    </PageHeader>

    <SkeletonBlock
      v-if="sourcesQuery.isPending.value && !sources.length"
      :lines="5"
      :line-height="36"
      label="正在加载个人文件列表"
    />

    <ErrorState
      v-else-if="sourcesQuery.error.value"
      :error="sourcesQuery.error.value"
      :retrying="sourcesQuery.isFetching.value"
      @retry="sourcesQuery.refetch()"
    />

    <EmptyState
      v-else-if="sources.length === 0"
      title="还没有个人文件"
      description="上传 .xlsx、.xls 或 .csv 文件后即可直接分析，允许 AI 使用默认关闭，不限数量与总容量。"
      :icon="FileSpreadsheet"
    >
      <Button type="button" size="sm" @click="openCreateUpload">
        <Upload :size="14" aria-hidden="true" />
        上传第一份文件
      </Button>
    </EmptyState>

    <!-- 左右双栏（窄屏单列上下排布） -->
    <div
      v-else
      class="grid min-h-0 flex-1 grid-cols-1 gap-4 overflow-hidden lg:grid-cols-[310px_minmax(0,1fr)]"
    >
      <!-- 左侧：我的文件清单 -->
      <aside
        class="scroll-area flex flex-col gap-2 rounded-2xl border border-border bg-card p-3 shadow-[var(--as-shadow-card)]"
        aria-label="我的文件列表"
        data-my-files-list
      >
        <button
          v-for="item in sources"
          :key="item.id"
          type="button"
          :data-my-file-card="item.id"
          class="flex flex-col gap-1.5 rounded-xl border p-3 text-left transition-colors"
          :class="
            item.id === selectedSourceId
              ? 'border-primary bg-accent/70'
              : 'border-border bg-card hover:bg-secondary/60'
          "
          @click="selectedSourceId = item.id"
        >
          <div class="flex items-start justify-between gap-2">
            <span class="truncate text-[13.5px] font-[700] text-foreground">
              {{ item.name }}
            </span>
            <StatusBadge :tone="sourceStatusMeta(item.status).tone">
              {{ sourceStatusMeta(item.status).label }}
            </StatusBadge>
          </div>

          <div class="flex flex-wrap items-center gap-1.5 text-[11.5px] text-muted-foreground">
            <span class="rounded border border-border bg-secondary px-1.5 py-0.5 font-[550]">
              {{ sourceKindLabel(item.kind) }}
            </span>
            <span>
              当前 {{ item.current_file ? `F${item.current_file.file_version_no}` : '未启用' }}
            </span>
            <span>· 最新 F{{ item.latest_file.file_version_no }}</span>
          </div>

          <div class="flex flex-wrap items-center gap-1.5 pt-0.5">
            <StatusBadge
              v-if="item.latest_file.status === 'needs_action' || item.latest_file.status === 'failed'"
              :tone="item.latest_file.status === 'failed' ? 'danger' : 'warn'"
            >
              最新 F{{ item.latest_file.file_version_no }}
              {{ item.latest_file.status === 'failed' ? '解析失败' : '待核对' }}
            </StatusBadge>
            <StatusBadge v-if="item.doubts > 0" tone="warn" :data-file-doubts="item.id">
              {{ item.doubts }} 项待确认疑点
            </StatusBadge>
            <StatusBadge :tone="item.ai_enabled ? 'primary' : 'neutral'">
              {{ item.ai_enabled ? 'AI 已开启' : 'AI 默认关' }}
            </StatusBadge>
            <span class="ml-auto text-[11.5px] text-muted-foreground">
              {{ item.reference_count }} 处引用
            </span>
          </div>
        </button>
      </aside>

      <!-- 右侧：选中文件详情与三页签 -->
      <section
        v-if="selectedSummary"
        class="flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-border bg-card shadow-[var(--as-shadow-card)]"
        data-my-file-detail
      >
        <!-- 详情固定顶条 -->
        <div
          class="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3"
        >
          <div class="flex min-w-0 flex-col gap-0.5">
            <div class="flex flex-wrap items-center gap-2">
              <h2 class="m-0 truncate text-[16px] font-[720] text-foreground">
                {{ selectedSummary.name }}
              </h2>
              <StatusBadge tone="neutral">{{ sourceKindLabel(selectedSummary.kind) }}</StatusBadge>
              <StatusBadge :tone="selectedSummary.ai_enabled ? 'primary' : 'neutral'">
                {{ selectedSummary.ai_enabled ? '允许 AI 使用' : 'AI 已关闭' }}
              </StatusBadge>
            </div>
            <span class="text-[12px] text-muted-foreground">
              当前版本：{{
                selectedSummary.current_file
                  ? `F${selectedSummary.current_file.file_version_no}（${selectedSummary.current_file.original_name}）`
                  : '暂无已启用版本'
              }}
              · 最新版本：F{{ selectedSummary.latest_file.file_version_no }} · 时区：{{
                selectedDetail?.timezone ?? 'Asia/Shanghai'
              }}
            </span>
          </div>

          <div class="flex flex-wrap items-center gap-1.5">
            <Button
              v-if="
                selectedSummary.latest_file.status === 'needs_action' ||
                  selectedSummary.latest_file.status === 'failed'
              "
              type="button"
              size="sm"
              variant="outline"
              data-open-latest-changes
              @click="openChangesForVersion(selectedSummary.latest_file)"
            >
              <AlertTriangle :size="13" aria-hidden="true" />
              核对 F{{ selectedSummary.latest_file.file_version_no }}
            </Button>

            <Button
              type="button"
              size="sm"
              variant="outline"
              data-open-replace-file
              @click="openReplaceUpload"
            >
              <Upload :size="13" aria-hidden="true" />
              上传新版
            </Button>

            <Button
              type="button"
              size="sm"
              variant="outline"
              class="text-destructive hover:text-destructive"
              data-open-delete-source
              @click="openReferencesForSource"
            >
              <Trash2 :size="13" aria-hidden="true" />
              删除来源
            </Button>
          </div>
        </div>

        <!-- 三页签导航 -->
        <nav
          role="tablist"
          aria-label="文件详情页签"
          class="flex shrink-0 items-center gap-1.5 border-b border-border bg-secondary/35 px-4 py-2"
        >
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'versions'"
            data-file-tab="versions"
            class="rounded-lg px-3 py-1.5 text-[13px] font-[600] transition-colors"
            :class="
              activeTab === 'versions'
                ? 'bg-accent text-primary'
                : 'text-muted-foreground hover:bg-secondary hover:text-foreground'
            "
            @click="activeTab = 'versions'"
          >
            文件版本（{{ fileVersions.length }}）
          </button>

          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'doubts'"
            data-file-tab="doubts"
            class="flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[13px] font-[600] transition-colors"
            :class="
              activeTab === 'doubts'
                ? 'bg-accent text-primary'
                : 'text-muted-foreground hover:bg-secondary hover:text-foreground'
            "
            @click="activeTab = 'doubts'"
          >
            业务标识与关系疑点
            <span
              v-if="selectedSummary.doubts > 0"
              class="rounded-full bg-warn px-1.5 py-0.5 text-[11px] text-warn-ink"
            >
              {{ selectedSummary.doubts }}
            </span>
          </button>

          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'ai'"
            data-file-tab="ai"
            class="rounded-lg px-3 py-1.5 text-[13px] font-[600] transition-colors"
            :class="
              activeTab === 'ai'
                ? 'bg-accent text-primary'
                : 'text-muted-foreground hover:bg-secondary hover:text-foreground'
            "
            @click="activeTab = 'ai'"
          >
            允许 AI 使用范围
          </button>
        </nav>

        <!-- 页签内容滚动区 -->
        <div class="scroll-area flex min-h-0 flex-1 flex-col gap-4 p-4">
          <!-- ==================== 页签 1：文件版本历史 ==================== -->
          <template v-if="activeTab === 'versions'">
            <SkeletonBlock
              v-if="versionsQuery.isPending.value && !fileVersions.length"
              :lines="4"
              :line-height="28"
              label="正在加载文件版本"
            />
            <ErrorState
              v-else-if="versionsQuery.error.value"
              :error="versionsQuery.error.value"
              @retry="versionsQuery.refetch()"
            />
            <div v-else class="overflow-x-auto rounded-xl border border-border">
              <Table data-file-versions-table>
                <TableHeader>
                  <TableRow>
                    <TableHead>版本</TableHead>
                    <TableHead>文件名</TableHead>
                    <TableHead>状态</TableHead>
                    <TableHead>大小 / 行数</TableHead>
                    <TableHead>上传时间</TableHead>
                    <TableHead class="text-right">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  <TableRow
                    v-for="ver in fileVersions"
                    :key="ver.id"
                    :data-file-version-row="ver.id"
                  >
                    <TableCell class="whitespace-nowrap">
                      <div class="flex items-center gap-1.5">
                        <span class="font-mono font-[700]">F{{ ver.file_version_no }}</span>
                        <StatusBadge v-if="ver.is_current" tone="primary">当前</StatusBadge>
                      </div>
                    </TableCell>
                    <TableCell class="max-w-[220px] truncate">{{ ver.original_name }}</TableCell>
                    <TableCell>
                      <StatusBadge :tone="versionStatusMeta(ver.status).tone">
                        {{ versionStatusMeta(ver.status).label }}
                      </StatusBadge>
                    </TableCell>
                    <TableCell class="whitespace-nowrap text-[12.5px] text-muted-foreground">
                      {{ formatBytes(ver.size_bytes) }}
                      <template v-if="ver.row_count != null">
                        · {{ ver.row_count }} 行
                      </template>
                    </TableCell>
                    <TableCell class="whitespace-nowrap text-[12.5px] text-muted-foreground">
                      {{ formatDateTime(ver.uploaded_at) }}
                    </TableCell>
                    <TableCell class="text-right whitespace-nowrap">
                      <div class="inline-flex items-center gap-1.5">
                        <Button
                          v-if="ver.status !== 'deleted'"
                          type="button"
                          size="mini"
                          variant="outline"
                          :data-inspect-version="ver.id"
                          @click="openChangesForVersion(ver)"
                        >
                          {{
                            ver.status === 'needs_action' || ver.status === 'failed'
                              ? '核对与配置'
                              : !ver.is_current && ver.status === 'ready'
                                ? '差异 / 启用此版'
                                : '查看差异'
                          }}
                        </Button>
                        <Button
                          v-if="ver.status !== 'deleted'"
                          type="button"
                          size="mini"
                          variant="outline"
                          :data-references-version="ver.id"
                          @click="openReferencesForVersion(ver)"
                        >
                          引用与删除
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </div>
          </template>

          <!-- ==================== 页签 2：业务标识与工作表关系疑点 ==================== -->
          <template v-else-if="activeTab === 'doubts'">
            <NoticeBar tone="info">
              个人文件的业务标识与多工作表关系由本人直接确认或拒绝（不转派管理员，也不设暂不确认）。
            </NoticeBar>

            <SkeletonBlock
              v-if="catalogQuery.isPending.value && !catalogTables.length"
              :lines="4"
              :line-height="28"
              label="正在加载文件表结构"
            />
            <ErrorState
              v-else-if="catalogQuery.error.value"
              :error="catalogQuery.error.value"
              @retry="catalogQuery.refetch()"
            />
            <template v-else>
              <!-- 业务标识区块 -->
              <section
                class="flex flex-col gap-3 rounded-xl border border-border bg-secondary/25 p-3.5"
                data-my-business-keys-section
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="flex items-center gap-2">
                    <KeyRound :size="15" class="text-primary" aria-hidden="true" />
                    <h3 class="m-0 text-[14px] font-[700]">表业务标识</h3>
                    <select
                      v-if="catalogTables.length"
                      v-model="selectedTableId"
                      data-bk-table-select
                      class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px] text-foreground"
                    >
                      <option v-for="tbl in catalogTables" :key="tbl.id" :value="tbl.id">
                        {{ tablePhysicalLabel(tbl) }}
                      </option>
                    </select>
                  </div>

                  <Button
                    v-if="selectedTable"
                    type="button"
                    size="mini"
                    variant="outline"
                    data-open-create-bk
                    @click="bkCreateOpen = true"
                  >
                    <Plus :size="12" aria-hidden="true" />
                    补录业务标识
                  </Button>
                </div>

                <NoticeBar v-if="bkError" tone="danger">{{ bkError }}</NoticeBar>

                <SkeletonBlock
                  v-if="businessKeysQuery.isPending.value && !businessKeys.length"
                  :lines="2"
                  :line-height="26"
                  label="正在加载业务标识"
                />
                <p
                  v-else-if="!businessKeys.length"
                  class="m-0 text-[12.5px] text-muted-foreground"
                >
                  当前表暂无系统识别或人工登记的业务标识候选。
                </p>
                <ul v-else class="m-0 flex list-none flex-col gap-2 p-0">
                  <li
                    v-for="bk in businessKeys"
                    :key="bk.id"
                    :data-my-bk-row="bk.id"
                    class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-card px-3.5 py-2.5"
                  >
                    <div class="flex flex-col gap-1">
                      <div class="flex flex-wrap items-center gap-1.5">
                        <StatusBadge :tone="businessKeyStatusMeta(bk.status).tone">
                          {{ businessKeyStatusMeta(bk.status).label }}
                        </StatusBadge>
                        <StatusBadge tone="neutral">
                          {{ bk.kind === 'identity' ? '主业务标识' : '关联引用键' }}
                        </StatusBadge>
                        <span class="text-[13px] font-[650]">
                          {{
                            bk.columns
                              .map((c) => fieldLabel(bk.table_id, c.field_id))
                              .join(' + ')
                          }}
                        </span>
                      </div>
                      <div class="flex flex-wrap items-center gap-2 text-[12px] text-muted-foreground">
                        <span>来历：{{ originLabel(bk.origin) }}</span>
                        <span v-if="bk.evidence.rows != null">
                          行数 {{ bk.evidence.rows }} · 空值 {{ bk.evidence.empty_rows ?? 0 }} ·
                          唯一：{{ bk.evidence.unique ? '是' : '否' }}
                        </span>
                      </div>
                      <div v-if="bk.doubts.length" class="flex flex-wrap gap-1.5">
                        <StatusBadge v-for="d in bk.doubts" :key="d" tone="warn">
                          {{ businessKeyDoubtLabel(d) }}
                        </StatusBadge>
                      </div>
                    </div>

                    <!-- 个人文件仅提供确认与拒绝，绝不提供 defer 按钮 -->
                    <div class="flex items-center gap-1.5">
                      <Button
                        type="button"
                        size="mini"
                        variant="outline"
                        :data-confirm-bk="bk.id"
                        :disabled="bkBusyId !== null || bk.status === 'confirmed'"
                        @click="decideBusinessKey(bk.id, 'confirm')"
                      >
                        <CheckCircle2 :size="12" aria-hidden="true" />
                        确认
                      </Button>
                      <Button
                        type="button"
                        size="mini"
                        variant="outline"
                        :data-reject-bk="bk.id"
                        :disabled="bkBusyId !== null || bk.status === 'rejected'"
                        @click="decideBusinessKey(bk.id, 'reject')"
                      >
                        <XCircle :size="12" aria-hidden="true" />
                        拒绝
                      </Button>
                    </div>
                  </li>
                </ul>
              </section>

              <!-- 工作表关系区块 -->
              <section
                class="flex flex-col gap-3 rounded-xl border border-border bg-secondary/25 p-3.5"
                data-my-relations-section
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="flex items-center gap-2">
                    <GitBranch :size="15" class="text-primary" aria-hidden="true" />
                    <h3 class="m-0 text-[14px] font-[700]">工作表关系</h3>
                  </div>
                  <Button
                    v-if="catalogTables.length >= 2"
                    type="button"
                    size="mini"
                    variant="outline"
                    data-open-create-rel
                    @click="openCreateRelation()"
                  >
                    <Plus :size="12" aria-hidden="true" />
                    补录关系
                  </Button>
                </div>

                <NoticeBar v-if="relError" tone="danger">{{ relError }}</NoticeBar>

                <SkeletonBlock
                  v-if="relationsQuery.isPending.value && !relations.length"
                  :lines="2"
                  :line-height="26"
                  label="正在加载工作表关系"
                />
                <p v-else-if="!relations.length" class="m-0 text-[12.5px] text-muted-foreground">
                  {{
                    catalogTables.length < 2
                      ? '单表文件（如 CSV 或单工作表 Excel）无需配置表间关系。'
                      : '暂无识别或登记的工作表关系，可按需手动补录。'
                  }}
                </p>
                <ul v-else class="m-0 flex list-none flex-col gap-2 p-0">
                  <li
                    v-for="rel in relations"
                    :key="rel.id"
                    :data-my-rel-row="rel.id"
                    class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-card px-3.5 py-2.5"
                  >
                    <div class="flex flex-col gap-1">
                      <div class="flex flex-wrap items-center gap-1.5">
                        <StatusBadge :tone="relationStatusMeta(rel.status).tone">
                          {{ relationStatusMeta(rel.status).label }}
                        </StatusBadge>
                        <span class="text-[13px] font-[650]">
                          {{ tableLabel(rel.from_table) }} → {{ tableLabel(rel.to_table) }}
                        </span>
                        <StatusBadge tone="neutral">
                          {{ cardinalityLabel(rel.cardinality) }}
                        </StatusBadge>
                      </div>
                      <div class="text-[12px] text-muted-foreground">
                        键列：
                        {{
                          rel.keys
                            .map(
                              (k) =>
                                `${fieldLabel(rel.from_table, k.from_field)} = ${fieldLabel(rel.to_table, k.to_field)}`,
                            )
                            .join('，')
                        }}
                        · 匹配率：{{
                          formatMatchRate(rel.evidence.matched_rows, rel.evidence.from_rows)
                        }}
                      </div>
                      <div v-if="rel.doubts.length" class="flex flex-wrap gap-1.5">
                        <StatusBadge v-for="d in rel.doubts" :key="d" tone="warn">
                          {{ relationDoubtLabel(d) }}
                        </StatusBadge>
                      </div>
                    </div>

                    <!-- 个人文件仅提供确认与拒绝，绝不提供 defer 按钮 -->
                    <div class="flex items-center gap-1.5">
                      <Button
                        type="button"
                        size="mini"
                        variant="outline"
                        :data-confirm-rel="rel.id"
                        :disabled="relBusyId !== null || rel.status === 'confirmed'"
                        @click="decideRelation(rel.id, 'confirm')"
                      >
                        <CheckCircle2 :size="12" aria-hidden="true" />
                        确认
                      </Button>
                      <Button
                        type="button"
                        size="mini"
                        variant="outline"
                        :data-reject-rel="rel.id"
                        :disabled="relBusyId !== null || rel.status === 'rejected'"
                        @click="decideRelation(rel.id, 'reject')"
                      >
                        <XCircle :size="12" aria-hidden="true" />
                        拒绝
                      </Button>
                    </div>
                  </li>
                </ul>
              </section>
            </template>
          </template>

          <!-- ==================== 页签 3：允许 AI 使用范围 ==================== -->
          <template v-else>
            <NoticeBar tone="info" title="个人文件对本人始终可见，AI 授权默认关闭">
              无论是否开启 AI 授权，你都可以在低代码编辑器中手动使用全部表和字段。开启后仅向模型发送勾选的表名、字段名与类型，原始明细永不外发。
            </NoticeBar>

            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex items-center gap-2">
                <Button type="button" size="sm" variant="outline" @click="setAllAi(true)">
                  <Sparkles :size="13" aria-hidden="true" />
                  全部勾选允许 AI
                </Button>
                <Button type="button" size="sm" variant="outline" @click="setAllAi(false)">
                  全部关闭 AI
                </Button>
              </div>
              <Button
                type="button"
                size="sm"
                data-preview-my-ai-policy
                :disabled="aiPreviewing || !catalogTables.length"
                @click="requestAiPreview"
              >
                <LoaderCircle
                  v-if="aiPreviewing"
                  :size="13"
                  class="animate-spin"
                  aria-hidden="true"
                />
                <ShieldCheck v-else :size="13" aria-hidden="true" />
                {{ aiPreviewing ? '正在生成预览…' : '预览并保存 AI 范围' }}
              </Button>
            </div>

            <NoticeBar v-if="aiError" tone="danger">{{ aiError }}</NoticeBar>

            <NoticeBar
              v-if="
                aiAppliedResult &&
                  (aiAppliedResult.unready_tables.length || aiAppliedResult.unusable_relations.length)
              "
              tone="warn"
              title="部分表或关系尚未就绪"
            >
              <span v-if="aiAppliedResult.unready_tables.length">
                未就绪表：{{ aiAppliedResult.unready_tables.map((t) => t.name).join('、') }}。
              </span>
              <span v-if="aiAppliedResult.unusable_relations.length">
                不可用关系：{{ aiAppliedResult.unusable_relations.length }} 条。
              </span>
            </NoticeBar>

            <SkeletonBlock
              v-if="catalogQuery.isPending.value && !catalogTables.length"
              :lines="4"
              :line-height="28"
              label="正在加载字段清单"
            />
            <ErrorState
              v-else-if="catalogQuery.error.value"
              :error="catalogQuery.error.value"
              @retry="catalogQuery.refetch()"
            />
            <div v-else class="flex flex-col gap-3" data-my-ai-policy-tables>
              <div
                v-for="table in catalogTables"
                :key="table.id"
                class="rounded-xl border border-border bg-card p-3.5"
              >
                <label class="flex items-center gap-2 text-[13.5px] font-[700]">
                  <Checkbox
                    :model-value="Boolean(aiDrafts[table.id]?.ai_visible)"
                    :data-ai-table-check="table.id"
                    @update:model-value="(val) => setTableAiVisible(table.id, Boolean(val))"
                  />
                  <span>{{ tablePhysicalLabel(table) }}</span>
                  <span class="text-[12px] font-normal text-muted-foreground">
                    （已选 {{ aiDrafts[table.id]?.ai_field_ids.size ?? 0 }} /
                    {{ table.fields.length }} 个字段）
                  </span>
                </label>

                <div class="mt-2.5 grid grid-cols-1 gap-2 sm:grid-cols-2 md:grid-cols-3">
                  <label
                    v-for="field in table.fields"
                    :key="field.id"
                    class="flex items-center gap-2 rounded-lg border border-border bg-secondary/40 px-2.5 py-1.5 text-[12.5px]"
                  >
                    <Checkbox
                      :model-value="Boolean(aiDrafts[table.id]?.ai_field_ids.has(field.id))"
                      :data-ai-field-check="field.id"
                      @update:model-value="(val) => toggleFieldAi(table.id, field.id, Boolean(val))"
                    />
                    <span class="truncate font-[550]">{{ field.name }}</span>
                    <span class="ml-auto shrink-0 text-[11px] text-muted-foreground">
                      {{ fieldTypeLabel(field.type) }}
                    </span>
                  </label>
                </div>
              </div>
            </div>
          </template>
        </div>
      </section>
    </div>

    <!-- 弹窗 1：上传 / 换版 -->
    <FileUploadDialog
      v-model:open="uploadDialogOpen"
      :mode="uploadMode"
      :source="selectedSummary"
      @completed="handleUploadCompleted"
      @needs-action="handleUploadNeedsAction"
    />

    <!-- 弹窗 2：解析核对与换版差异 -->
    <FileChangesDialog
      v-model:open="changesDialogOpen"
      :file-version-id="changesFileVersionId"
      :version-meta="changesVersionMeta"
      @activated="refreshAll"
      @reparsed="refreshAll"
    />

    <!-- 弹窗 3：引用保护与安全删除 -->
    <FileReferencesDialog
      v-model:open="referencesDialogOpen"
      :target="deleteTarget"
      @released="refreshAll"
      @deleted="handleDeleted"
    />

    <!-- 弹窗 4：AI 外发白名单预览确认 -->
    <Dialog v-model:open="aiPreviewOpen">
      <DialogContent class="max-h-[86dvh] overflow-y-auto sm:max-w-[560px]">
        <div class="flex flex-col gap-3" data-my-ai-preview-dialog>
          <DialogHeader>
            <DialogTitle>确认允许 AI 使用的范围</DialogTitle>
            <DialogDescription>
              以下仅包含将发送给模型的表名、字段名与类型白名单，绝不包含原始明细数据。
            </DialogDescription>
          </DialogHeader>

          <div v-if="aiPreviewData" class="flex flex-col gap-3">
            <div class="rounded-xl border border-border bg-secondary/35 p-3">
              <p class="m-0 mb-1.5 text-[12.5px] font-[700]">将对模型可见的结构（will_send）</p>
              <p
                v-if="!aiPreviewData.will_send.length"
                class="m-0 text-[12.5px] text-muted-foreground"
              >
                当前未向模型开放任何表或字段（全部关闭）。
              </p>
              <ul v-else class="m-0 list-disc space-y-1 pl-4 text-[12.5px]">
                <li v-for="tbl in aiPreviewData.will_send" :key="tbl.table">
                  <strong>{{ tbl.table }}</strong>：{{
                    tbl.fields.map((f) => `${f.name}(${f.type})`).join('、') || '无字段'
                  }}
                </li>
              </ul>
            </div>

            <NoticeBar
              v-if="aiPreviewData.held_back.length"
              tone="warn"
              title="以下内容暂不会发送给模型（held_back）"
            >
              <ul class="m-0 mt-1 list-disc pl-4">
                <li v-for="(hb, idx) in aiPreviewData.held_back" :key="idx">
                  {{ hb.table }}<template v-if="hb.field">.{{ hb.field }}</template>：{{ hb.reason }}
                </li>
              </ul>
            </NoticeBar>

            <label
              v-if="aiScopeExpanded"
              class="flex items-start gap-2 rounded-xl border border-primary/30 bg-accent/60 p-3 text-[12.5px]"
            >
              <Checkbox
                :model-value="aiAck"
                data-my-ai-ack
                @update:model-value="(val) => (aiAck = Boolean(val))"
              />
              <span>
                我已核对以上白名单，知晓勾选的表名、字段名和类型将发送给大模型用于生成分析计划，原始明细不会外发。
              </span>
            </label>

            <NoticeBar v-if="aiPreviewError" tone="danger">{{ aiPreviewError }}</NoticeBar>
          </div>

          <DialogFooter>
            <Button type="button" variant="outline" :disabled="aiCommitting" @click="aiPreviewOpen = false">
              取消
            </Button>
            <Button
              type="button"
              data-commit-my-ai-policy
              :disabled="aiCommitting || (aiScopeExpanded && !aiAck)"
              @click="commitAiPolicy"
            >
              <LoaderCircle v-if="aiCommitting" :size="14" class="animate-spin" aria-hidden="true" />
              确认并生效
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>

    <!-- 弹窗 5：手动补录业务标识 -->
    <Dialog v-model:open="bkCreateOpen">
      <DialogContent class="sm:max-w-[480px]">
        <DialogHeader>
          <DialogTitle>补录业务标识</DialogTitle>
          <DialogDescription>
            为「{{ selectedTable ? tablePhysicalLabel(selectedTable) : '' }}」选择可唯一标识一行的字段组合。
          </DialogDescription>
        </DialogHeader>
        <div class="flex flex-col gap-3">
          <div class="flex gap-2">
            <Button
              type="button"
              size="sm"
              :variant="bkKind === 'identity' ? 'default' : 'outline'"
              @click="bkKind = 'identity'"
            >
              主业务标识
            </Button>
            <Button
              type="button"
              size="sm"
              :variant="bkKind === 'reference' ? 'default' : 'outline'"
              @click="bkKind = 'reference'"
            >
              关联引用键
            </Button>
          </div>
          <div class="flex max-h-60 flex-col gap-1.5 overflow-y-auto rounded-xl border border-border p-2.5">
            <label
              v-for="field in selectedTable?.fields ?? []"
              :key="field.id"
              class="flex items-center gap-2 rounded-lg px-2 py-1 text-[12.5px] hover:bg-secondary"
            >
              <Checkbox
                :model-value="bkSelectedFields.has(field.id)"
                @update:model-value="(val) => toggleBkField(field.id, Boolean(val))"
              />
              <span>{{ field.name }}（{{ field.physical_name }}）</span>
            </label>
          </div>
        </div>
        <DialogFooter>
          <Button type="button" variant="outline" @click="bkCreateOpen = false">取消</Button>
          <Button
            type="button"
            :disabled="bkSubmitting || !bkSelectedFields.size"
            @click="createBusinessKey"
          >
            保存业务标识
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>

    <!-- 弹窗 6：手动补录工作表关系 -->
    <Dialog v-model:open="relCreateOpen">
      <DialogContent class="sm:max-w-[520px]">
        <DialogHeader>
          <DialogTitle>{{ relForm.replacesId ? '纠正工作表关系' : '补录工作表关系' }}</DialogTitle>
          <DialogDescription>
            方向从“多”的一侧（如明细/退款表）指向“一”的一侧（如主订单表）。
          </DialogDescription>
        </DialogHeader>
        <div class="flex flex-col gap-3">
          <div class="grid grid-cols-2 gap-2.5">
            <label class="flex flex-col gap-1 text-[12.5px]">
              <span class="font-[600]">来源表（多侧）</span>
              <select
                v-model="relForm.fromTable"
                class="h-9 rounded-md border border-input bg-card px-2 text-[13px]"
              >
                <option v-for="t in catalogTables" :key="t.id" :value="t.id">
                  {{ tablePhysicalLabel(t) }}
                </option>
              </select>
            </label>
            <label class="flex flex-col gap-1 text-[12.5px]">
              <span class="font-[600]">目标表（一侧）</span>
              <select
                v-model="relForm.toTable"
                class="h-9 rounded-md border border-input bg-card px-2 text-[13px]"
              >
                <option v-for="t in catalogTables" :key="t.id" :value="t.id">
                  {{ tablePhysicalLabel(t) }}
                </option>
              </select>
            </label>
          </div>

          <div
            v-for="(pair, idx) in relForm.keys"
            :key="idx"
            class="grid grid-cols-2 gap-2.5"
          >
            <select
              v-model="pair.from_field"
              class="h-9 rounded-md border border-input bg-card px-2 text-[12.5px]"
            >
              <option value="">选择来源字段</option>
              <option v-for="f in fieldsOfTable(relForm.fromTable)" :key="f.id" :value="f.id">
                {{ f.name }}（{{ f.physical_name }}）
              </option>
            </select>
            <select
              v-model="pair.to_field"
              class="h-9 rounded-md border border-input bg-card px-2 text-[12.5px]"
            >
              <option value="">选择目标字段</option>
              <option v-for="f in fieldsOfTable(relForm.toTable)" :key="f.id" :value="f.id">
                {{ f.name }}（{{ f.physical_name }}）
              </option>
            </select>
          </div>
        </div>
        <DialogFooter>
          <Button type="button" variant="outline" @click="relCreateOpen = false">取消</Button>
          <Button type="button" :disabled="relSubmitting" @click="submitCreateRelation">
            保存关系
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </div>
</template>
