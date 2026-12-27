<script setup lang="ts">
/**
 * 配置台页签三「授权与开放范围」：
 * - 选择授权账号名单（包含已停用账号及名下有效链接提醒）；
 * - 按表配置 `is_open` / `allow_detail` / `allow_sampling` / `ai_visible` 与字段勾选，
 *   提供「一键同步业务可见到允许 AI 使用」；
 * - 保存前严格先发 `dry_run: true` 预览弹窗（展示 `will_send`、`held_back`、`revoked_users`），
 *   范围扩大时要求勾选确认 `ai_disclosure_acknowledged` 后带 `If-Match` 正式提交，
 *   并展示返回的 `unready_tables` 与 `unusable_relations`。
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
} from '@agent-studio/ui'
import { LoaderCircle, ShieldCheck, Sparkles, Users } from '@lucide/vue'
import { computed, reactive, ref, watch } from 'vue'
import { api, call, ifMatch } from '@/api/client'
import { isProblem, toProblem } from '@/api/problem'
import type { components } from '@/api/schema'
import NoticeBar from '@/components/NoticeBar.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import { fieldTypeLabel, hasDistinctChineseName, tablePhysicalLabel } from './format'

type Schemas = components['schemas']

/** AdminAccessPolicyTab 组件属性。 */
interface Props {
  /** 数据源详情（含现有 grants）。 */
  source: Schemas['AdminSourceDetail']
  /** 来源当前乐观锁修订号（来自 ETag）。 */
  revision: string
  /** 全部表与字段配置。 */
  tables: Schemas['AdminTableDetail'][]
  /** 平台全部账号列表，用于勾选授权名单。 */
  users: Schemas['AdminUserItem'][]
}

const props = defineProps<Props>()

const emit = defineEmits<{
  /** 正式提交成功后回传新修订号（若有）并触发父级重新加载。 */
  applied: [nextRevision?: string]
  /** 遇到 412 修订号冲突时通知父级重新加载最新数据。 */
  conflict: []
}>()

/** 表级编辑草稿。 */
interface TablePolicyDraft {
  table_id: string
  is_open: boolean
  allow_detail: boolean
  allow_sampling: boolean
  ai_visible: boolean
  open_field_ids: Set<string>
  ai_field_ids: Set<string>
}

const selectedUserIds = ref<Set<string>>(new Set())
const tableDrafts = reactive<Record<string, TablePolicyDraft>>({})
const syncHint = ref('')
const submitError = ref('')
const previewing = ref(false)
const committing = ref(false)

/** 预览弹窗状态。 */
const previewOpen = ref(false)
const previewData = ref<Schemas['AccessPolicyPreview'] | null>(null)
const previewError = ref('')
const aiDisclosureAcknowledged = ref(false)
/** 服务端 422 强制要求确认时置真。 */
const serverRequireAck = ref(false)

/** 最近一次正式提交返回的尚未就绪表与不可用关系。 */
const appliedResult = ref<Schemas['AccessPolicyApplied'] | null>(null)

function initFromProps() {
  selectedUserIds.value = new Set(props.source.grants.map((g) => g.user_id))
  for (const key of Object.keys(tableDrafts)) {
    delete tableDrafts[key]
  }
  for (const table of props.tables) {
    tableDrafts[table.id] = {
      table_id: table.id,
      is_open: table.is_open,
      allow_detail: table.allow_detail,
      allow_sampling: table.allow_sampling,
      ai_visible: table.ai_visible,
      open_field_ids: new Set(table.fields.filter((f) => f.is_open).map((f) => f.id)),
      ai_field_ids: new Set(table.fields.filter((f) => f.ai_visible).map((f) => f.id)),
    }
  }
  syncHint.value = ''
  submitError.value = ''
}

watch(
  () => [props.source.id, props.revision, props.tables.length, props.source.grants.length],
  () => {
    initFromProps()
  },
  { immediate: true },
)

/** 合并用户列表与现有授权，确保已停用但仍在授权名单中的账号必现并标明有效分享数。 */
interface GrantCandidate {
  user_id: string
  login_name: string
  display_name: string
  is_active: boolean
  active_shares: number
  currently_granted: boolean
}

const grantCandidates = computed<GrantCandidate[]>(() => {
  const byId = new Map<string, GrantCandidate>()
  for (const g of props.source.grants) {
    byId.set(g.user_id, {
      user_id: g.user_id,
      login_name: g.login_name,
      display_name: g.display_name,
      is_active: g.is_active,
      active_shares: g.active_shares,
      currently_granted: true,
    })
  }
  for (const u of props.users) {
    const existing = byId.get(u.id)
    if (existing) {
      existing.display_name = u.display_name
      existing.is_active = u.is_active
      existing.active_shares = Math.max(existing.active_shares, u.active_share_count)
    } else {
      // 未授权的新账号中，已停用账号不可新授权，但仍可展示当前启用账号
      if (!u.is_active) continue
      byId.set(u.id, {
        user_id: u.id,
        login_name: u.login_name,
        display_name: u.display_name,
        is_active: u.is_active,
        active_shares: u.active_share_count,
        currently_granted: false,
      })
    }
  }
  return Array.from(byId.values())
})

function userNameById(userId: string): string {
  const found = grantCandidates.value.find((u) => u.user_id === userId)
  return found ? `${found.display_name} (@${found.login_name})` : userId
}

function toggleUser(userId: string, checked: boolean) {
  const next = new Set(selectedUserIds.value)
  if (checked) next.add(userId)
  else next.delete(userId)
  selectedUserIds.value = next
}

function setTableOpen(tableId: string, checked: boolean) {
  const draft = tableDrafts[tableId]
  if (!draft) return
  draft.is_open = checked
  if (!checked) {
    // 关闭开放时一并收回 AI 授权与字段开关
    draft.ai_visible = false
    draft.open_field_ids = new Set()
    draft.ai_field_ids = new Set()
  }
}

function setTableAiVisible(tableId: string, checked: boolean) {
  const draft = tableDrafts[tableId]
  if (!draft || !draft.is_open) return
  draft.ai_visible = checked
  if (!checked) {
    draft.ai_field_ids = new Set()
  }
}

function toggleFieldOpen(tableId: string, fieldId: string, checked: boolean) {
  const draft = tableDrafts[tableId]
  if (!draft) return
  const nextOpen = new Set(draft.open_field_ids)
  const nextAi = new Set(draft.ai_field_ids)
  if (checked) {
    nextOpen.add(fieldId)
    draft.is_open = true
  } else {
    nextOpen.delete(fieldId)
    // AI 字段必须是开放字段的子集
    nextAi.delete(fieldId)
  }
  draft.open_field_ids = nextOpen
  draft.ai_field_ids = nextAi
}

function toggleFieldAi(tableId: string, fieldId: string, checked: boolean) {
  const draft = tableDrafts[tableId]
  if (!draft || !draft.open_field_ids.has(fieldId)) return
  const nextAi = new Set(draft.ai_field_ids)
  if (checked) {
    nextAi.add(fieldId)
    draft.ai_visible = true
  } else {
    nextAi.delete(fieldId)
  }
  draft.ai_field_ids = nextAi
}

/** 一键把当前业务可见的表与字段同步到允许 AI 使用，仍需经预览和确认才生效。 */
function syncBusinessToAi() {
  for (const table of props.tables) {
    const draft = tableDrafts[table.id]
    if (!draft) continue
    if (draft.is_open) {
      draft.ai_visible = true
      draft.ai_field_ids = new Set(draft.open_field_ids)
    } else {
      draft.ai_visible = false
      draft.ai_field_ids = new Set()
    }
  }
  syncHint.value =
    '已将当前「业务可见」的表与字段同步至「允许 AI 使用」（仅含名称、类型与说明，不含明细或汇总外发权），请点击「预览并保存生效」核对后提交。'
}

/** 判断 AI 授权范围较服务端基线是否扩大，扩大时必须勾选 `ai_disclosure_acknowledged`。 */
const aiScopeExpanded = computed(() => {
  if (serverRequireAck.value) return true
  for (const table of props.tables) {
    const draft = tableDrafts[table.id]
    if (!draft) continue
    if (draft.ai_visible && !table.ai_visible) return true
    const baselineAi = new Set(table.fields.filter((f) => f.ai_visible).map((f) => f.id))
    for (const fid of draft.ai_field_ids) {
      if (!baselineAi.has(fid)) return true
    }
  }
  return false
})

function buildPayload(
  dryRun: boolean,
  acknowledged: boolean,
): Schemas['AccessPolicyUpdate'] {
  const tablesPayload: Schemas['AccessPolicyTable'][] = props.tables.map((table) => {
    const draft = tableDrafts[table.id]
    if (!draft || !draft.is_open) {
      return {
        table_id: table.id,
        is_open: false,
        allow_detail: false,
        allow_sampling: false,
        ai_visible: false,
        open_field_ids: [],
        ai_field_ids: [],
      }
    }
    const openIds = Array.from(draft.open_field_ids)
    const openSet = new Set(openIds)
    const aiIds = draft.ai_visible
      ? Array.from(draft.ai_field_ids).filter((id) => openSet.has(id))
      : []
    return {
      table_id: table.id,
      is_open: true,
      allow_detail: draft.allow_detail,
      allow_sampling: draft.allow_sampling,
      ai_visible: draft.ai_visible,
      open_field_ids: openIds,
      ai_field_ids: aiIds,
    }
  })

  return {
    user_ids: Array.from(selectedUserIds.value),
    tables: tablesPayload,
    dry_run: dryRun,
    ai_disclosure_acknowledged: acknowledged,
  }
}

/** 第一步：始终先发 `dry_run: true` 预览影响与将发送给模型的白名单。 */
async function requestPreview() {
  if (previewing.value) return
  previewing.value = true
  submitError.value = ''
  previewError.value = ''
  serverRequireAck.value = false
  aiDisclosureAcknowledged.value = false
  try {
    const res = await call(
      api.PUT('/api/v1/admin/sources/{id}/access-policy', {
        params: {
          path: { id: props.source.id },
          header: ifMatch(props.revision),
        },
        body: buildPayload(true, false),
      }),
    )
    previewData.value = res as Schemas['AccessPolicyPreview']
    previewOpen.value = true
  } catch (rawError) {
    const error = toProblem(rawError)
    if (isProblem(error, 'REVISION_CONFLICT')) {
      submitError.value = error.detail
      emit('conflict')
    } else {
      submitError.value = isProblem(error) ? error.detail : '获取开放范围预览失败，请重试'
    }
  } finally {
    previewing.value = false
  }
}

/** 第二步：经预览确认后带 `If-Match` 正式提交。 */
async function commitPolicy() {
  if (committing.value) return
  if (aiScopeExpanded.value && !aiDisclosureAcknowledged.value) {
    previewError.value = 'AI 授权范围已扩大，请先勾选确认外发白名单说明'
    return
  }
  committing.value = true
  previewError.value = ''
  try {
    const { data, response } = await api.PUT('/api/v1/admin/sources/{id}/access-policy', {
      params: {
        path: { id: props.source.id },
        header: ifMatch(props.revision),
      },
      body: buildPayload(false, aiScopeExpanded.value ? aiDisclosureAcknowledged.value : true),
    })
    const applied = data as Schemas['AccessPolicyApplied']
    const nextRevision = response.headers.get('ETag') ?? undefined
    appliedResult.value = applied
    previewOpen.value = false
    showToast('授权与开放范围已保存并生效')
    emit('applied', nextRevision)
  } catch (rawError) {
    const error = toProblem(rawError)
    if (isProblem(error, 'REVISION_CONFLICT')) {
      previewError.value = error.detail
      emit('conflict')
    } else if (isProblem(error, 'VALIDATION_FAILED')) {
      serverRequireAck.value = true
      previewError.value = error.detail
    } else {
      previewError.value = isProblem(error) ? error.detail : '保存开放范围失败，请重试'
    }
  } finally {
    committing.value = false
  }
}
</script>

<template>
  <div class="scroll-area flex min-h-0 flex-1 flex-col gap-4" data-admin-access-policy-tab>
    <!-- 顶部操作条 -->
    <div
      class="flex flex-wrap items-center justify-between gap-2.5 rounded-2xl border border-border bg-card px-4 py-3 shadow-[var(--as-shadow-card)]"
    >
      <div class="flex flex-col gap-0.5">
        <span class="text-[14px] font-[700] text-foreground">整份授权与双开关开放范围</span>
        <span class="text-[12px] text-muted-foreground">
          「业务可见」与「允许 AI 使用」分开控制，保存前将先预览外发白名单与受影响分享数。
        </span>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          variant="outline"
          data-sync-business-to-ai
          @click="syncBusinessToAi"
        >
          <Sparkles :size="13" aria-hidden="true" />
          一键同步业务可见到允许 AI 使用
        </Button>
        <Button
          type="button"
          size="sm"
          :disabled="previewing"
          data-preview-access-policy
          @click="requestPreview"
        >
          <LoaderCircle v-if="previewing" :size="13" class="animate-spin" aria-hidden="true" />
          <ShieldCheck v-else :size="13" aria-hidden="true" />
          {{ previewing ? '正在生成预览…' : '预览并保存生效' }}
        </Button>
      </div>
    </div>

    <NoticeBar v-if="syncHint" tone="info">
      <p class="m-0">{{ syncHint }}</p>
    </NoticeBar>

    <NoticeBar v-if="submitError" tone="danger" title="未能保存开放范围">
      <p class="m-0">{{ submitError }}</p>
    </NoticeBar>

    <div
      v-if="
        appliedResult &&
          (appliedResult.unready_tables.length || appliedResult.unusable_relations.length)
      "
    >
      <NoticeBar
        tone="warn"
        title="已生效，但以下内容暂不可用于计算"
        data-policy-applied-warnings
      >
        <div class="mt-1 flex flex-col gap-1.5 text-[12.5px]">
          <div v-if="appliedResult.unready_tables.length">
            <strong>业务标识未核实的表：</strong>
            {{ appliedResult.unready_tables.map((t) => t.name).join('、') }}
            （可浏览结构，核实业务标识后即可参与计算）
          </div>
          <div v-if="appliedResult.unusable_relations.length">
            <strong>键列未全部开放的关系：</strong>
            <span
              v-for="(rel, idx) in appliedResult.unusable_relations"
              :key="rel.relation_id"
            >
              <span v-if="idx > 0">；</span>
              {{ rel.from_table }} → {{ rel.to_table }}（未开放键列
              {{ rel.closed_field_ids.length }} 个）
            </span>
          </div>
        </div>
      </NoticeBar>
    </div>

    <!-- 区块 1：授权账号名单 -->
    <section
      class="flex flex-col gap-3 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)]"
    >
      <div class="flex items-center gap-2">
        <Users :size="15" class="text-primary" aria-hidden="true" />
        <h3 class="m-0 text-[14.5px] font-[700]">
          授权账号名单（已选 {{ selectedUserIds.size }} 人）
        </h3>
      </div>

      <p class="m-0 text-[12px] text-muted-foreground">
        移出已停用账号等同收回授权，其名下依赖此数据源的有效分享链接将永久失效；如需保留链接请先做资产交接。
      </p>

      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
        <div
          v-for="user in grantCandidates"
          :key="user.user_id"
          :data-grant-user="user.user_id"
          class="flex items-start justify-between gap-2 rounded-xl border border-border bg-secondary/40 px-3 py-2"
        >
          <Checkbox
            :model-value="selectedUserIds.has(user.user_id)"
            @update:model-value="toggleUser(user.user_id, $event)"
          >
            <span class="flex flex-col">
              <span class="text-[13px] font-semibold">{{ user.display_name }}</span>
              <span class="font-mono text-[11.5px] text-muted-foreground">
                @{{ user.login_name }}
              </span>
            </span>
          </Checkbox>
          <div class="flex flex-col items-end gap-1">
            <StatusBadge v-if="!user.is_active" tone="danger">已停用</StatusBadge>
            <StatusBadge v-if="user.active_shares > 0" tone="warn">
              有效链接 {{ user.active_shares }} 条
            </StatusBadge>
          </div>
        </div>
      </div>
    </section>

    <!-- 区块 2：按表与字段开放矩阵 -->
    <section class="flex flex-col gap-3">
      <article
        v-for="table in tables"
        :key="table.id"
        :data-policy-table="table.id"
        class="flex flex-col gap-3 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)]"
      >
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-mono text-[14px] font-bold">{{ tablePhysicalLabel(table) }}</span>
            <span v-if="hasDistinctChineseName(table)" class="text-[13px] text-muted-foreground">
              {{ table.name }}
            </span>
            <StatusBadge v-if="!table.ready" tone="warn">标识未核实</StatusBadge>
          </div>

          <div v-if="tableDrafts[table.id]" class="flex flex-wrap items-center gap-3.5">
            <Checkbox
              :model-value="tableDrafts[table.id]!.is_open"
              :data-table-open="table.id"
              @update:model-value="setTableOpen(table.id, $event)"
            >
              业务可见
            </Checkbox>
            <Checkbox
              :model-value="tableDrafts[table.id]!.allow_detail"
              :disabled="!tableDrafts[table.id]!.is_open"
              @update:model-value="tableDrafts[table.id]!.allow_detail = $event"
            >
              允许明细
            </Checkbox>
            <Checkbox
              :model-value="tableDrafts[table.id]!.allow_sampling"
              :disabled="!tableDrafts[table.id]!.is_open"
              @update:model-value="tableDrafts[table.id]!.allow_sampling = $event"
            >
              允许本地采样
            </Checkbox>
            <Checkbox
              :model-value="tableDrafts[table.id]!.ai_visible"
              :disabled="!tableDrafts[table.id]!.is_open"
              :data-table-ai="table.id"
              @update:model-value="setTableAiVisible(table.id, $event)"
            >
              允许 AI 使用
            </Checkbox>
          </div>
        </div>

        <div
          v-if="tableDrafts[table.id]"
          class="grid grid-cols-1 gap-1.5 sm:grid-cols-2 lg:grid-cols-3"
        >
          <div
            v-for="field in table.fields"
            :key="field.id"
            class="flex items-center justify-between gap-2 rounded-lg border border-border/80 bg-secondary/35 px-2.5 py-1.5 text-[12px]"
          >
            <div class="min-w-0">
              <div class="truncate font-mono font-semibold text-foreground">
                {{ field.physical_name }}
              </div>
              <div class="truncate text-[11px] text-muted-foreground">
                {{ field.name }} · {{ fieldTypeLabel(field.type) }}
              </div>
            </div>
            <div class="flex shrink-0 items-center gap-2.5">
              <Checkbox
                :model-value="tableDrafts[table.id]!.open_field_ids.has(field.id)"
                :disabled="!tableDrafts[table.id]!.is_open"
                :data-field-open="field.id"
                @update:model-value="toggleFieldOpen(table.id, field.id, $event)"
              >
                <span class="text-[11.5px]">业务</span>
              </Checkbox>
              <Checkbox
                :model-value="tableDrafts[table.id]!.ai_field_ids.has(field.id)"
                :disabled="
                  !tableDrafts[table.id]!.is_open ||
                    !tableDrafts[table.id]!.ai_visible ||
                    !tableDrafts[table.id]!.open_field_ids.has(field.id)
                "
                :data-field-ai="field.id"
                @update:model-value="toggleFieldAi(table.id, field.id, $event)"
              >
                <span class="text-[11.5px]">AI</span>
              </Checkbox>
            </div>
          </div>
        </div>
      </article>
    </section>

    <!-- dry_run 预览确认弹窗 -->
    <Dialog v-model:open="previewOpen">
      <DialogContent class="w-[min(94vw,640px)] max-w-[640px]">
        <div class="flex flex-col gap-3.5" data-access-policy-preview-dialog>
          <DialogHeader>
            <DialogTitle>确认保存授权与开放范围</DialogTitle>
            <DialogDescription>
              以下为本次保存后将发给 AI 模型的结构白名单与授权变更影响，请逐项核对。
            </DialogDescription>
          </DialogHeader>

          <div v-if="previewData" class="flex flex-col gap-3 text-[12.5px]">
            <!-- 被收回授权的账号与失效分享 -->
            <div
              v-if="previewData.revoked_users.length"
              class="rounded-xl border border-danger-line bg-danger p-3 text-danger-ink"
              data-preview-revoked-users
            >
              <p class="m-0 font-semibold">将被收回授权的账号（相关分享将永久失效且不可恢复）：</p>
              <ul class="m-0 mt-1.5 list-disc pl-5">
                <li v-for="rev in previewData.revoked_users" :key="rev.user_id">
                  {{ userNameById(rev.user_id) }}：将有
                  <strong>{{ rev.shares_ending }}</strong> 条分享永久失效
                </li>
              </ul>
            </div>

            <!-- 被扣下的注释原因 -->
            <div
              v-if="previewData.held_back.length"
              class="rounded-xl border border-warn-line bg-warn p-3 text-warn-ink"
              data-preview-held-back
            >
              <p class="m-0 font-semibold">以下注释已被系统扣下，不会发送给模型：</p>
              <ul class="m-0 mt-1.5 list-disc pl-5">
                <li
                  v-for="(item, idx) in previewData.held_back"
                  :key="`${item.table}-${item.field ?? 'table'}-${idx}`"
                >
                  <strong>{{ item.table }}{{ item.field ? `.${item.field}` : '' }}</strong>：{{
                    item.reason
                  }}
                </li>
              </ul>
            </div>

            <!-- 将发给模型的完整结构白名单 -->
            <div
              class="flex flex-col gap-2 rounded-xl border border-border bg-secondary/50 p-3"
              data-preview-will-send
            >
              <p class="m-0 font-semibold text-foreground">
                将发给模型的结构白名单（共 {{ previewData.will_send.length }} 张表）：
              </p>
              <p v-if="!previewData.will_send.length" class="m-0 text-muted-foreground">
                本次配置未向 AI 开放任何表与字段。
              </p>
              <div
                v-for="tbl in previewData.will_send"
                :key="`${tbl.table}-${tbl.physical_name ?? ''}`"
                class="rounded-lg border border-border bg-card p-2.5"
              >
                <div class="font-semibold text-foreground">
                  {{ tbl.table }}
                  <span
                    v-if="tbl.physical_name"
                    class="font-mono text-[11.5px] text-muted-foreground"
                  >
                    ({{ tbl.physical_name }})
                  </span>
                </div>
                <ul class="m-0 mt-1 list-disc pl-5 text-[12px] text-muted-foreground">
                  <li v-for="f in tbl.fields" :key="f.physical_name">
                    <span class="font-mono text-foreground">{{ f.physical_name }}</span>
                    （{{ f.name }} · {{ fieldTypeLabel(f.type) }}）
                    <span v-if="f.comment"> — {{ f.comment }}</span>
                  </li>
                </ul>
              </div>
            </div>

            <!-- AI 范围扩大时的显式确认勾选 -->
            <div
              v-if="aiScopeExpanded"
              class="rounded-xl border border-primary/35 bg-accent p-3"
              data-ai-disclosure-box
            >
              <Checkbox
                v-model="aiDisclosureAcknowledged"
                data-ai-disclosure-checkbox
              >
                我已核对以上将发给模型的名称、类型与说明，确认扩大允许 AI 使用的范围（原始记录与明细永不外发）
              </Checkbox>
            </div>

            <NoticeBar v-if="previewError" tone="danger">
              <p class="m-0">{{ previewError }}</p>
            </NoticeBar>
          </div>

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              :disabled="committing"
              @click="previewOpen = false"
            >
              返回修改
            </Button>
            <Button
              type="button"
              :disabled="committing || (aiScopeExpanded && !aiDisclosureAcknowledged)"
              :aria-busy="committing"
              data-confirm-access-policy
              @click="commitPolicy"
            >
              <LoaderCircle v-if="committing" :size="13" class="animate-spin" aria-hidden="true" />
              {{ committing ? '正在生效…' : '确认并生效' }}
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>
  </div>
</template>
