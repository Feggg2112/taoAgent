<script setup lang="ts">
/**
 * 配置台页签二「业务标识与关系」：
 * - 上半区查看、手动补录并确认/拒绝每张表的业务标识（`GET/POST /admin/tables/{id}/business-keys`）；
 * - 下半区提供全局关系图 / 单表关系图（复用 `RelationGraph.vue`）与关系列表，
 *   支持一键确认全部无疑点关系（`confirm-verified`）、单条受限验证（`probe` 显示匹配率与最多 5 个示例键）、
 *   确认 / 暂不确认 / 拒绝，以及手动新建或纠正关系（带 `replaces_id`）。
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
  FormField,
} from '@agent-studio/ui'
import { useQuery } from '@tanstack/vue-query'
import {
  CheckCheck,
  CheckCircle2,
  Clock,
  FlaskConical,
  GitBranch,
  KeyRound,
  LoaderCircle,
  Pencil,
  Plus,
  XCircle,
} from '@lucide/vue'
import { computed, reactive, ref, watch } from 'vue'
import { api, call } from '@/api/client'
import { isProblem } from '@/api/problem'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import EmptyState from '@/components/EmptyState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import RelationGraph from './RelationGraph.vue'
import {
  businessKeyDoubtLabel,
  businessKeyStatusMeta,
  cardinalityLabel,
  formatMatchRate,
  originLabel,
  relationDoubtLabel,
  relationStatusMeta,
  tablePhysicalLabel,
} from './format'

type Schemas = components['schemas']

/** AdminRelationsTab 组件属性。 */
interface Props {
  /** 当前数据源编号。 */
  sourceId: string
  /** 全部表清单。 */
  tables: Schemas['AdminTableDetail'][]
  /** 全部关系清单。 */
  relations: Schemas['RelationDetail'][]
}

const props = defineProps<Props>()

const emit = defineEmits<{
  /** 业务标识或关系结论变更后刷新来源、表与关系列表。 */
  updated: []
}>()

/** 当前查看业务标识的表编号。 */
const bkTableId = ref<string>(props.tables[0]?.id ?? '')
watch(
  () => props.tables,
  (list) => {
    if (!bkTableId.value || !list.some((t) => t.id === bkTableId.value)) {
      bkTableId.value = list[0]?.id ?? ''
    }
  },
  { immediate: true },
)

const bkTable = computed(() => props.tables.find((t) => t.id === bkTableId.value) ?? null)

/** 加载选中表的业务标识候选与结论。 */
const businessKeysQuery = useQuery(
  {
    queryKey: computed(() => ['admin-business-keys', bkTableId.value]),
    enabled: computed(() => Boolean(bkTableId.value)),
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/admin/tables/{id}/business-keys', {
          params: { path: { id: bkTableId.value } },
          signal,
        }),
      ),
  },
  queryClient,
)

const businessKeys = computed<Schemas['BusinessKeyDetail'][]>(
  () => businessKeysQuery.data.value?.items ?? [],
)

/** 手动补录业务标识表单状态。 */
const createBkOpen = ref(false)
const bkKind = ref<'identity' | 'reference'>('identity')
const bkSelectedFields = ref<Set<string>>(new Set())
const bkActionError = ref('')
const bkBusyId = ref<string | null>(null)
const bkSubmitting = ref(false)

/** 关系图视图模式：全局关系图 或 单表关系图。 */
const graphScope = ref<'global' | 'single'>('global')
const focusTableId = ref<string>(props.tables[0]?.id ?? '')
const selectedRelationId = ref<string | null>(null)

watch(
  () => props.tables,
  (list) => {
    if (!focusTableId.value || !list.some((t) => t.id === focusTableId.value)) {
      focusTableId.value = list[0]?.id ?? ''
    }
  },
  { immediate: true },
)

/** 关系动作反馈与受限验证结果（仅当次展示，不持久化示例键）。 */
const relationError = ref('')
const confirmVerifiedBusy = ref(false)
const confirmVerifiedSummary = ref('')
const relationBusyId = ref<string | null>(null)
const probeBusyId = ref<string | null>(null)
const probeResults = reactive<Record<string, Schemas['RelationProbeResult']>>({})

/** 手动新建 / 纠正关系弹窗状态。 */
const relDialogOpen = ref(false)
const relForm = reactive({
  replacesId: null as string | null,
  fromTable: '',
  toTable: '',
  keys: [{ from_field: '', to_field: '' }] as Schemas['RelationKeyPair'][],
})
const relFormError = ref('')
const relSubmitting = ref(false)

const pendingNoDoubtCount = computed(
  () => props.relations.filter((r) => r.status === 'pending' && r.doubts.length === 0).length,
)

function tableLabel(tableId: string): string {
  const found = props.tables.find((t) => t.id === tableId)
  return found ? tablePhysicalLabel(found) : tableId
}

function fieldLabel(tableId: string, fieldId: string): string {
  const table = props.tables.find((t) => t.id === tableId)
  const field = table?.fields.find((f) => f.id === fieldId)
  return field ? `${field.physical_name}（${field.name}）` : fieldId
}

function fieldsOfTable(tableId: string): Schemas['AdminFieldDetail'][] {
  return props.tables.find((t) => t.id === tableId)?.fields ?? []
}

function toggleBkField(fieldId: string, checked: boolean) {
  const next = new Set(bkSelectedFields.value)
  if (checked) next.add(fieldId)
  else next.delete(fieldId)
  bkSelectedFields.value = next
}

async function createBusinessKey() {
  if (!bkTableId.value || !bkSelectedFields.value.size || bkSubmitting.value) return
  bkSubmitting.value = true
  bkActionError.value = ''
  try {
    await call(
      api.POST('/api/v1/admin/tables/{id}/business-keys', {
        params: { path: { id: bkTableId.value } },
        body: {
          kind: bkKind.value,
          columns: Array.from(bkSelectedFields.value).map((field_id) => ({ field_id })),
        },
      }),
    )
    bkSelectedFields.value = new Set()
    createBkOpen.value = false
    showToast('已补录业务标识')
    await queryClient.invalidateQueries({ queryKey: ['admin-business-keys', bkTableId.value] })
    emit('updated')
  } catch (error) {
    bkActionError.value = isProblem(error) ? error.detail : '新增业务标识失败，请重试'
  } finally {
    bkSubmitting.value = false
  }
}

async function decideBusinessKey(id: string, action: 'confirm' | 'reject') {
  if (bkBusyId.value) return
  bkBusyId.value = id
  bkActionError.value = ''
  try {
    if (action === 'confirm') {
      await call(
        api.POST('/api/v1/admin/business-keys/{id}/confirm', { params: { path: { id } } }),
      )
      showToast('已确认业务标识')
    } else {
      await call(
        api.POST('/api/v1/admin/business-keys/{id}/reject', { params: { path: { id } } }),
      )
      showToast('已拒绝该业务标识候选')
    }
    await queryClient.invalidateQueries({ queryKey: ['admin-business-keys', bkTableId.value] })
    emit('updated')
  } catch (error) {
    bkActionError.value = isProblem(error) ? error.detail : '处理业务标识失败，请重试'
  } finally {
    bkBusyId.value = null
  }
}

async function confirmAllVerifiedRelations() {
  if (confirmVerifiedBusy.value) return
  confirmVerifiedBusy.value = true
  relationError.value = ''
  confirmVerifiedSummary.value = ''
  try {
    const res = await call(
      api.POST('/api/v1/admin/sources/{id}/relations/confirm-verified', {
        params: { path: { id: props.sourceId } },
      }),
    )
    confirmVerifiedSummary.value = `已一次确认 ${res.confirmed_ids.length} 条无疑点关系，剩余 ${res.remaining} 条待逐项核实。`
    showToast(`已确认 ${res.confirmed_ids.length} 条无疑点关系`)
    emit('updated')
  } catch (error) {
    relationError.value = isProblem(error) ? error.detail : '一键确认失败，请稍后重试'
  } finally {
    confirmVerifiedBusy.value = false
  }
}

async function probeRelation(relationId: string) {
  if (probeBusyId.value) return
  probeBusyId.value = relationId
  relationError.value = ''
  try {
    probeResults[relationId] = await call(
      api.POST('/api/v1/admin/relations/{id}/probe', {
        params: { path: { id: relationId } },
      }),
    )
    showToast('受限验证完成')
  } catch (error) {
    relationError.value = isProblem(error) ? error.detail : '受限验证失败，请确认两张表已允许采样'
  } finally {
    probeBusyId.value = null
  }
}

async function decideRelation(relationId: string, action: 'confirm' | 'defer' | 'reject') {
  if (relationBusyId.value) return
  relationBusyId.value = relationId
  relationError.value = ''
  try {
    if (action === 'confirm') {
      await call(
        api.POST('/api/v1/admin/relations/{id}/confirm', {
          params: { path: { id: relationId } },
          body: {},
        }),
      )
      showToast('已确认关系')
    } else if (action === 'defer') {
      await call(
        api.POST('/api/v1/admin/relations/{id}/defer', {
          params: { path: { id: relationId } },
          body: {},
        }),
      )
      showToast('已标记暂不确认')
    } else {
      await call(
        api.POST('/api/v1/admin/relations/{id}/reject', {
          params: { path: { id: relationId } },
          body: {},
        }),
      )
      showToast('已拒绝关系候选')
    }
    emit('updated')
  } catch (error) {
    relationError.value = isProblem(error) ? error.detail : '更新关系状态失败，请重试'
  } finally {
    relationBusyId.value = null
  }
}

function openCreateRelation(replaceTarget?: Schemas['RelationDetail']) {
  relFormError.value = ''
  if (replaceTarget) {
    relForm.replacesId = replaceTarget.id
    relForm.fromTable = replaceTarget.from_table
    relForm.toTable = replaceTarget.to_table
    relForm.keys = replaceTarget.keys.length
      ? replaceTarget.keys.map((k) => ({ ...k }))
      : [{ from_field: '', to_field: '' }]
  } else {
    relForm.replacesId = null
    relForm.fromTable = props.tables[0]?.id ?? ''
    relForm.toTable = props.tables[1]?.id ?? props.tables[0]?.id ?? ''
    relForm.keys = [{ from_field: '', to_field: '' }]
  }
  relDialogOpen.value = true
}

function addKeyPair() {
  relForm.keys.push({ from_field: '', to_field: '' })
}

function removeKeyPair(index: number) {
  if (relForm.keys.length <= 1) return
  relForm.keys.splice(index, 1)
}

async function submitRelation() {
  if (relSubmitting.value) return
  relFormError.value = ''
  const validKeys = relForm.keys.filter((k) => k.from_field && k.to_field)
  if (!relForm.fromTable || !relForm.toTable) {
    relFormError.value = '请选择来源表与目标表'
    return
  }
  if (!validKeys.length) {
    relFormError.value = '请至少选择一对关联字段'
    return
  }
  relSubmitting.value = true
  try {
    await call(
      api.POST('/api/v1/admin/sources/{id}/relations', {
        params: { path: { id: props.sourceId } },
        body: {
          from_table: relForm.fromTable,
          to_table: relForm.toTable,
          keys: validKeys,
          replaces_id: relForm.replacesId,
        },
      }),
    )
    relDialogOpen.value = false
    showToast(relForm.replacesId ? '已登记纠正后的新关系（待确认）' : '已登记手动关系（待确认）')
    emit('updated')
  } catch (error) {
    relFormError.value = isProblem(error) ? error.detail : '提交关系失败，请检查键列选择'
  } finally {
    relSubmitting.value = false
  }
}
</script>

<template>
  <div class="scroll-area flex min-h-0 flex-1 flex-col gap-4" data-admin-relations-tab>
    <!-- 区块 A：业务标识核实 -->
    <section
      class="flex flex-col gap-3 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)]"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <KeyRound :size="16" class="text-primary" aria-hidden="true" />
          <h3 class="m-0 text-[15px] font-[700]">业务标识核实</h3>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <select
            v-if="tables.length"
            v-model="bkTableId"
            aria-label="选择查看业务标识的表"
            class="h-8 rounded-md border border-input bg-card px-2.5 text-[12.5px] text-foreground outline-none focus-visible:border-primary"
            data-bk-table-select
          >
            <option v-for="t in tables" :key="t.id" :value="t.id">
              {{ tablePhysicalLabel(t) }}（{{ t.name }}）
            </option>
          </select>
          <Button
            v-if="bkTable"
            type="button"
            size="sm"
            variant="outline"
            data-open-create-bk
            @click="createBkOpen = !createBkOpen"
          >
            <Plus :size="13" aria-hidden="true" />
            补录业务标识
          </Button>
        </div>
      </div>

      <NoticeBar v-if="bkActionError" tone="danger">
        <p class="m-0">{{ bkActionError }}</p>
      </NoticeBar>

      <!-- 手动补录业务标识面板 -->
      <div
        v-if="createBkOpen && bkTable"
        class="flex flex-col gap-2.5 rounded-xl border border-border bg-secondary/50 p-3"
      >
        <div class="flex flex-wrap items-center gap-3">
          <span class="text-[12.5px] font-semibold">标识类型：</span>
          <select
            v-model="bkKind"
            aria-label="业务标识类型"
            class="h-8 rounded-md border border-input bg-card px-2 text-[12.5px]"
          >
            <option value="identity">主业务标识（identity）</option>
            <option value="reference">引用标识（reference）</option>
          </select>
        </div>
        <div class="flex flex-wrap gap-3">
          <Checkbox
            v-for="field in bkTable.fields"
            :key="field.id"
            :model-value="bkSelectedFields.has(field.id)"
            @update:model-value="toggleBkField(field.id, $event)"
          >
            <span class="font-mono text-[12px]">{{ field.physical_name }}</span>
          </Checkbox>
        </div>
        <div class="flex justify-end gap-2">
          <Button type="button" size="sm" variant="ghost" @click="createBkOpen = false">
            取消
          </Button>
          <Button
            type="button"
            size="sm"
            :disabled="!bkSelectedFields.size || bkSubmitting"
            @click="createBusinessKey"
          >
            提交补录
          </Button>
        </div>
      </div>

      <SkeletonBlock
        v-if="businessKeysQuery.isPending.value"
        :lines="2"
        :line-height="32"
        label="正在加载业务标识"
      />

      <p
        v-else-if="!businessKeys.length"
        class="m-0 rounded-xl border border-dashed border-border px-3.5 py-3 text-[12.5px] text-muted-foreground"
      >
        当前表尚无已登记的业务标识候选。可在「表与字段」勾选表触发自动识别，或点击右上角「补录业务标识」。
      </p>

      <div v-else class="flex flex-col gap-2">
        <div
          v-for="bk in businessKeys"
          :key="bk.id"
          class="flex flex-wrap items-center justify-between gap-2.5 rounded-xl border border-border bg-secondary/35 px-3.5 py-2.5 text-[12.5px]"
          :data-business-key="bk.id"
        >
          <div class="flex flex-col gap-1">
            <div class="flex flex-wrap items-center gap-1.5">
              <StatusBadge :tone="businessKeyStatusMeta(bk.status).tone">
                {{ businessKeyStatusMeta(bk.status).label }}
              </StatusBadge>
              <StatusBadge tone="neutral">
                {{ bk.kind === 'identity' ? '主标识' : '引用标识' }}
              </StatusBadge>
              <StatusBadge tone="info">{{ originLabel(bk.origin) }}</StatusBadge>
              <span class="font-mono font-semibold text-foreground">
                {{ bk.columns.map((c) => fieldLabel(bk.table_id, c.field_id)).join(' + ') }}
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-3 text-[11.5px] text-muted-foreground">
              <span v-if="bk.evidence.rows != null">总行数：{{ bk.evidence.rows }}</span>
              <span v-if="bk.evidence.unique != null">
                唯一性：{{ bk.evidence.unique ? '唯一' : '存在重复' }}
              </span>
              <span v-if="bk.evidence.empty_rows != null">空值行：{{ bk.evidence.empty_rows }}</span>
            </div>
            <div v-if="bk.doubts.length" class="flex flex-wrap gap-1">
              <StatusBadge v-for="d in bk.doubts" :key="d" tone="warn">
                {{ businessKeyDoubtLabel(d) }}
              </StatusBadge>
            </div>
          </div>

          <div v-if="bk.status === 'pending'" class="flex items-center gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="outline"
              :disabled="bkBusyId === bk.id"
              :data-confirm-bk="bk.id"
              @click="decideBusinessKey(bk.id, 'confirm')"
            >
              确认
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              class="text-destructive hover:text-destructive"
              :disabled="bkBusyId === bk.id"
              :data-reject-bk="bk.id"
              @click="decideBusinessKey(bk.id, 'reject')"
            >
              拒绝
            </Button>
          </div>
        </div>
      </div>
    </section>

    <!-- 区块 B：关系图与关系治理 -->
    <section class="flex flex-col gap-3">
      <div
        class="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-border bg-card px-4 py-3 shadow-[var(--as-shadow-card)]"
      >
        <div class="flex flex-wrap items-center gap-2">
          <GitBranch :size="16" class="text-primary" aria-hidden="true" />
          <h3 class="m-0 text-[15px] font-[700]">表间关系图与核实</h3>
          <div
            role="tablist"
            aria-label="关系图范围"
            class="inline-flex rounded-xl border border-border bg-secondary p-0.5"
          >
            <button
              type="button"
              role="tab"
              :aria-selected="graphScope === 'global'"
              class="rounded-lg px-2.5 py-1 text-[12px] font-semibold"
              :class="
                graphScope === 'global'
                  ? 'bg-card text-primary shadow-xs'
                  : 'text-muted-foreground hover:text-foreground'
              "
              @click="graphScope = 'global'"
            >
              全局关系图
            </button>
            <button
              type="button"
              role="tab"
              :aria-selected="graphScope === 'single'"
              class="rounded-lg px-2.5 py-1 text-[12px] font-semibold"
              :class="
                graphScope === 'single'
                  ? 'bg-card text-primary shadow-xs'
                  : 'text-muted-foreground hover:text-foreground'
              "
              @click="graphScope = 'single'"
            >
              单表关系图
            </button>
          </div>
          <select
            v-if="graphScope === 'single' && tables.length"
            v-model="focusTableId"
            aria-label="选择单表聚焦对象"
            class="h-8 rounded-md border border-input bg-card px-2 text-[12px]"
          >
            <option v-for="t in tables" :key="t.id" :value="t.id">
              {{ tablePhysicalLabel(t) }}
            </option>
          </select>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            :disabled="confirmVerifiedBusy"
            data-confirm-verified-relations
            @click="confirmAllVerifiedRelations"
          >
            <LoaderCircle
              v-if="confirmVerifiedBusy"
              :size="13"
              class="animate-spin"
              aria-hidden="true"
            />
            <CheckCheck v-else :size="13" aria-hidden="true" />
            一键确认全部无疑点关系{{ pendingNoDoubtCount > 0 ? `（${pendingNoDoubtCount}）` : '' }}
          </Button>
          <Button
            type="button"
            size="sm"
            :disabled="!tables.length"
            data-open-create-relation
            @click="openCreateRelation()"
          >
            <Plus :size="13" aria-hidden="true" />
            手动新建关系
          </Button>
        </div>
      </div>

      <NoticeBar v-if="relationError" tone="danger" title="关系操作未完成">
        <p class="m-0">{{ relationError }}</p>
      </NoticeBar>

      <NoticeBar v-if="confirmVerifiedSummary" tone="ok" data-confirm-verified-result>
        <p class="m-0">{{ confirmVerifiedSummary }}</p>
      </NoticeBar>

      <RelationGraph
        v-if="tables.length"
        :tables="tables"
        :relations="relations"
        mode="admin"
        :focus-table-id="graphScope === 'single' ? focusTableId : null"
        :selected-relation-id="selectedRelationId"
        :min-height="360"
        @select-relation="selectedRelationId = $event"
      />

      <!-- 关系清单 -->
      <EmptyState
        v-if="!relations.length"
        title="暂无表间关系记录"
        description="可先在「表与字段」勾选表执行自动识别，或点击「手动新建关系」补充表间关联。"
        :icon="GitBranch"
      />

      <div v-else class="flex flex-col gap-2.5">
        <article
          v-for="rel in relations"
          :key="rel.id"
          :data-relation-card="rel.id"
          class="flex flex-col gap-2.5 rounded-2xl border bg-card p-3.5 text-[12.5px] shadow-[var(--as-shadow-card)] transition-colors"
          :class="selectedRelationId === rel.id ? 'border-primary' : 'border-border'"
        >
          <div class="flex flex-wrap items-start justify-between gap-2">
            <div class="flex flex-col gap-1">
              <div class="flex flex-wrap items-center gap-1.5">
                <StatusBadge :tone="relationStatusMeta(rel.status).tone">
                  {{ relationStatusMeta(rel.status).label }}
                </StatusBadge>
                <StatusBadge tone="neutral">{{ originLabel(rel.origin) }}</StatusBadge>
                <StatusBadge tone="info">{{ cardinalityLabel(rel.cardinality) }}</StatusBadge>
                <span class="font-mono font-semibold text-foreground">
                  {{ tableLabel(rel.from_table) }} → {{ tableLabel(rel.to_table) }}
                </span>
              </div>
              <div class="flex flex-wrap items-center gap-2 font-mono text-[12px] text-muted-foreground">
                <span v-for="(pair, idx) in rel.keys" :key="`${pair.from_field}-${pair.to_field}`">
                  <span v-if="idx > 0">；</span>
                  {{ fieldLabel(rel.from_table, pair.from_field) }} =
                  {{ fieldLabel(rel.to_table, pair.to_field) }}
                </span>
              </div>
              <div class="flex flex-wrap items-center gap-3 text-[11.5px] text-muted-foreground">
                <span>类型匹配：{{ rel.evidence.types_match ? '一致' : '不一致' }}</span>
                <span v-if="rel.evidence.target_unique != null">
                  目标键唯一：{{ rel.evidence.target_unique ? '是' : '否' }}
                </span>
                <span v-if="rel.evidence.from_rows != null">
                  匹配率：{{ formatMatchRate(rel.evidence.matched_rows, rel.evidence.from_rows) }}
                  （{{ rel.evidence.matched_rows ?? 0 }} / {{ rel.evidence.from_rows }}）
                </span>
                <span v-if="rel.evidence.null_keys != null">空键行数：{{ rel.evidence.null_keys }}</span>
              </div>
              <div v-if="rel.doubts.length" class="flex flex-wrap gap-1">
                <StatusBadge v-for="doubt in rel.doubts" :key="doubt" tone="warn">
                  {{ relationDoubtLabel(doubt) }}
                </StatusBadge>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-1.5">
              <Button
                type="button"
                size="sm"
                variant="outline"
                :disabled="probeBusyId === rel.id"
                :data-probe-relation="rel.id"
                @click="probeRelation(rel.id)"
              >
                <LoaderCircle
                  v-if="probeBusyId === rel.id"
                  :size="13"
                  class="animate-spin"
                  aria-hidden="true"
                />
                <FlaskConical v-else :size="13" aria-hidden="true" />
                受限验证
              </Button>

              <template v-if="rel.status === 'pending' || rel.status === 'deferred'">
                <Button
                  type="button"
                  size="sm"
                  :disabled="relationBusyId === rel.id"
                  :data-confirm-relation="rel.id"
                  @click="decideRelation(rel.id, 'confirm')"
                >
                  <CheckCircle2 :size="13" aria-hidden="true" />
                  确认
                </Button>
                <Button
                  v-if="rel.status === 'pending'"
                  type="button"
                  size="sm"
                  variant="outline"
                  :disabled="relationBusyId === rel.id"
                  :data-defer-relation="rel.id"
                  @click="decideRelation(rel.id, 'defer')"
                >
                  <Clock :size="13" aria-hidden="true" />
                  暂不确认
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  class="text-destructive hover:text-destructive"
                  :disabled="relationBusyId === rel.id"
                  :data-reject-relation="rel.id"
                  @click="decideRelation(rel.id, 'reject')"
                >
                  <XCircle :size="13" aria-hidden="true" />
                  拒绝
                </Button>
              </template>

              <Button
                type="button"
                size="sm"
                variant="ghost"
                :data-replace-relation="rel.id"
                @click="openCreateRelation(rel)"
              >
                <Pencil :size="13" aria-hidden="true" />
                纠正
              </Button>
            </div>
          </div>

          <!-- 受限验证结果（当次返回，最多显示 5 个示例键，不持久写入） -->
          <div
            v-if="probeResults[rel.id]"
            class="rounded-xl border border-info-line bg-info p-3 text-[12px] text-info-ink"
            :data-probe-result="rel.id"
          >
            <div class="flex flex-wrap items-center gap-3 font-semibold">
              <span>
                受限验证匹配率：
                {{
                  formatMatchRate(
                    probeResults[rel.id]!.matched_rows,
                    probeResults[rel.id]!.from_rows,
                  )
                }}
                （{{ probeResults[rel.id]!.matched_rows }} /
                {{ probeResults[rel.id]!.from_rows }}）
              </span>
              <span>空键：{{ probeResults[rel.id]!.null_keys }}</span>
              <span>
                类型匹配：{{ probeResults[rel.id]!.types_match ? '一致' : '不一致' }}
              </span>
              <span>
                目标唯一：{{ probeResults[rel.id]!.target_unique ? '是' : '否' }}
              </span>
            </div>
            <div v-if="probeResults[rel.id]!.samples.length" class="mt-2">
              <span class="font-medium">示例键对（最多 5 条，仅当次查看）：</span>
              <div class="mt-1 flex flex-wrap gap-1.5">
                <span
                  v-for="(sample, sIdx) in probeResults[rel.id]!.samples.slice(0, 5)"
                  :key="`${sample.from}-${sample.to}-${sIdx}`"
                  class="rounded-md border border-info-line bg-card px-2 py-0.5 font-mono text-[11.5px] text-foreground"
                >
                  {{ sample.from }} → {{ sample.to }}
                </span>
              </div>
            </div>
          </div>
        </article>
      </div>
    </section>

    <!-- 手动新建 / 纠正关系弹窗 -->
    <Dialog v-model:open="relDialogOpen">
      <DialogContent class="w-[min(94vw,560px)]">
        <div class="flex flex-col gap-3.5" data-relation-form-dialog>
          <DialogHeader>
            <DialogTitle>{{ relForm.replacesId ? '纠正表间关系' : '手动新建表间关系' }}</DialogTitle>
            <DialogDescription>
              登记后进入「待确认」状态，核实无误后可点击确认生效。纠正关系将保留原记录依据。
            </DialogDescription>
          </DialogHeader>

          <NoticeBar v-if="relFormError" tone="danger">
            <p class="m-0">{{ relFormError }}</p>
          </NoticeBar>

          <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <FormField label="来源表（多侧 / 外键表）" for-id="rel-from-table">
              <select
                id="rel-from-table"
                v-model="relForm.fromTable"
                class="h-9 rounded-md border border-input bg-card px-2.5 text-[13px]"
              >
                <option v-for="t in tables" :key="t.id" :value="t.id">
                  {{ tablePhysicalLabel(t) }}
                </option>
              </select>
            </FormField>
            <FormField label="目标表（一侧 / 主键表）" for-id="rel-to-table">
              <select
                id="rel-to-table"
                v-model="relForm.toTable"
                class="h-9 rounded-md border border-input bg-card px-2.5 text-[13px]"
              >
                <option v-for="t in tables" :key="t.id" :value="t.id">
                  {{ tablePhysicalLabel(t) }}
                </option>
              </select>
            </FormField>
          </div>

          <div class="flex flex-col gap-2">
            <div class="flex items-center justify-between">
              <span class="text-[13px] font-medium">关联字段对</span>
              <Button type="button" size="sm" variant="ghost" @click="addKeyPair">
                <Plus :size="13" aria-hidden="true" />
                添加复合键
              </Button>
            </div>
            <div
              v-for="(pair, idx) in relForm.keys"
              :key="idx"
              class="grid grid-cols-[1fr_1fr_auto] items-center gap-2"
            >
              <select
                v-model="pair.from_field"
                aria-label="来源字段"
                class="h-9 rounded-md border border-input bg-card px-2 text-[12.5px]"
              >
                <option value="">选择来源字段</option>
                <option v-for="f in fieldsOfTable(relForm.fromTable)" :key="f.id" :value="f.id">
                  {{ f.physical_name }}（{{ f.name }}）
                </option>
              </select>
              <select
                v-model="pair.to_field"
                aria-label="目标字段"
                class="h-9 rounded-md border border-input bg-card px-2 text-[12.5px]"
              >
                <option value="">选择目标字段</option>
                <option v-for="f in fieldsOfTable(relForm.toTable)" :key="f.id" :value="f.id">
                  {{ f.physical_name }}（{{ f.name }}）
                </option>
              </select>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                :disabled="relForm.keys.length <= 1"
                @click="removeKeyPair(idx)"
              >
                移除
              </Button>
            </div>
          </div>

          <DialogFooter>
            <Button type="button" variant="outline" @click="relDialogOpen = false">取消</Button>
            <Button type="button" :disabled="relSubmitting" @click="submitRelation">
              {{ relSubmitting ? '正在提交…' : '登记关系' }}
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>
  </div>
</template>
