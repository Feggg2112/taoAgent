<script setup lang="ts">
/**
 * 一键资产交接弹窗 / 嵌入式流程组件（P-27，导出供用户管理页 P-25 与交接页复用）。
 *
 * 完整实现《09 资产交接》双步安全闭环：
 * 1. 加载启用中的候选接收人（`GET /api/v1/admin/users?status=active`）；
 * 2. 先调用 `dry_run: true`（`callWithRevision` 捕获 `ETag`）展示 6 项转交数量、新增授权、
 *    重名文件改名清单与各状态分享链接数（强调交接不改变链接状态与地址）；
 * 3. 原账号是管理员时才显示「同时转交平台管理员身份」复选框，且 `admin_role_required` 为真时强制要求勾选；
 * 4. 一次确认携带 `If-Match` 与 `Idempotency-Key` 提交，中途失败（`HANDOVER_FAILED`）保留同一幂等键一键重试，
 *    成功后展示交接编号与实际转交数量。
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
  Label,
} from '@agent-studio/ui'
import { useQuery } from '@tanstack/vue-query'
import {
  ArrowRight,
  ArrowRightLeft,
  CheckCircle2,
  FileWarning,
  Link2,
  LoaderCircle,
  RotateCw,
  ShieldAlert,
} from '@lucide/vue'
import { computed, ref, watch } from 'vue'
import { api, call, callWithRevision, ifMatch } from '@/api/client'
import { IdempotentSubmission } from '@/api/idempotency'
import { isAbort, isProblem } from '@/api/problem'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'

type Schemas = components['schemas']

/** 被交接源账号的最小必要信息。 */
export interface HandoverSourceUser {
  /** 账号编号。 */
  id: string
  /** 展示姓名。 */
  display_name: string
  /** 唯一登录名。 */
  login_name: string
  /** 当前角色。 */
  role: 'admin' | 'member'
  /** 是否处于启用状态。 */
  is_active: boolean
}

/** HandoverDialog 导出属性。 */
export interface HandoverDialogProps {
  /** 待交接的源账号。 */
  sourceUser: HandoverSourceUser
  /** 是否以嵌入式卡片展示（用于独立交接路由页），默认作为居中弹窗展示。 @default false */
  inline?: boolean
}

const props = withDefaults(defineProps<HandoverDialogProps>(), {
  inline: false,
})

/** 弹窗打开状态（`inline` 模式下忽略关闭状态）。 */
const open = defineModel<boolean>('open', { default: true })

const emit = defineEmits<{
  /** 资产交接原子提交成功后回传结果。 */
  completed: [result: Schemas['HandoverResult']]
  /** 用户关闭弹窗或点击取消。 */
  close: []
}>()

const activePanel = computed(() => props.inline || open.value)

/** 加载全部启用中的候选接收人（自动排除原账号自身）。 */
const candidatesQuery = useQuery(
  {
    queryKey: ['admin-active-users-for-handover'],
    enabled: activePanel,
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/admin/users', {
          params: { query: { status: 'active' } },
          signal,
        }),
      ),
  },
  queryClient,
)

const candidateUsers = computed<Schemas['AdminUserItem'][]>(() =>
  (candidatesQuery.data.value?.items ?? []).filter(
    (user) => user.is_active && user.id !== props.sourceUser.id,
  ),
)

const selectedToUserId = ref('')
const withAdmin = ref(false)
const previewLoading = ref(false)
const previewError = ref<unknown>(null)
const preview = ref<Schemas['HandoverPreview'] | null>(null)
/** Dry-Run 预览返回的 `ETag`，确认提交时经 `If-Match` 原样带回。 */
const previewRevision = ref<string | null>(null)

const submitting = ref(false)
const submitError = ref<unknown>(null)
const handoverFailedCode = ref(false)
const completedResult = ref<Schemas['HandoverResult'] | null>(null)

/** 同一次交接确认共用的幂等键容器，失败重试沿用同键，换接收人或改选项自动换新键。 */
const submission = new IdempotentSubmission()
const currentIdempotencyKey = ref<string | null>(null)
let previewGeneration = 0

/** 是否显示「同时转交平台管理员身份」复选框（仅原账号为管理员时显示）。 */
const showAdminRoleCheckbox = computed(() => {
  if (props.sourceUser.role === 'admin') return true
  return Boolean(preview.value?.admin_role_available || preview.value?.admin_role_required)
})

/** 是否因唯一启用管理员规则而必须勾选管理员转交。 */
const adminRoleBlocked = computed(
  () => Boolean(preview.value?.admin_role_required && !withAdmin.value),
)

const canConfirm = computed(() => {
  if (!selectedToUserId.value || !preview.value || !previewRevision.value) return false
  if (previewLoading.value || submitting.value || completedResult.value) return false
  if (adminRoleBlocked.value) return false
  return true
})

const submitErrorDetail = computed(() => {
  if (!submitError.value) return ''
  if (isProblem(submitError.value)) return submitError.value.detail
  return '资产交接未完成，请重试'
})

function resetState() {
  previewGeneration += 1
  selectedToUserId.value = ''
  withAdmin.value = false
  preview.value = null
  previewRevision.value = null
  previewError.value = null
  submitError.value = null
  handoverFailedCode.value = false
  completedResult.value = null
  currentIdempotencyKey.value = null
  submission.done()
}

// 源账号变化或弹窗重新打开时重置状态
watch(
  [() => props.sourceUser.id, activePanel],
  ([, isOpen], [, prevOpen]) => {
    if (isOpen && !prevOpen) {
      resetState()
    } else if (!isOpen) {
      previewGeneration += 1
    }
  },
)

// 切换接收人或管理员身份选项时自动发起 Dry-Run 预览并更新 ETag
watch([selectedToUserId, withAdmin, () => props.sourceUser.id], ([toId]) => {
  submitError.value = null
  handoverFailedCode.value = false
  completedResult.value = null
  if (!toId || !activePanel.value) {
    preview.value = null
    previewRevision.value = null
    previewError.value = null
    currentIdempotencyKey.value = null
    return
  }
  void runDryRunPreview()
})

/** 调用 `POST /api/v1/admin/users/{id}/handover`（`dry_run: true`）并记录 `ETag`。 */
async function runDryRunPreview() {
  const toUserId = selectedToUserId.value
  if (!toUserId) return
  const gen = ++previewGeneration
  previewLoading.value = true
  previewError.value = null
  preview.value = null
  previewRevision.value = null

  try {
    const { data, revision } = await callWithRevision(
      api.POST('/api/v1/admin/users/{id}/handover', {
        params: { path: { id: props.sourceUser.id } },
        body: {
          to_user_id: toUserId,
          with_admin: withAdmin.value,
          dry_run: true,
          confirmed: false,
        },
      }),
    )
    if (gen !== previewGeneration) return
    preview.value = data as Schemas['HandoverPreview']
    previewRevision.value = revision
    // 预先展示当前提交内容对应的幂等键，失败重试期间保持一致
    currentIdempotencyKey.value = submission.headers({
      from_user_id: props.sourceUser.id,
      to_user_id: toUserId,
      with_admin: withAdmin.value,
    })['Idempotency-Key']
  } catch (error) {
    if (gen !== previewGeneration || isAbort(error)) return
    previewError.value = error
  } finally {
    if (gen === previewGeneration) previewLoading.value = false
  }
}

/** 一次确认执行单事务原子交接，带 `If-Match` 与 `Idempotency-Key`；失败保留同键支持重试。 */
async function confirmHandover() {
  if (!canConfirm.value || !previewRevision.value) return
  const toUserId = selectedToUserId.value
  const idempotencyHeaders = submission.headers({
    from_user_id: props.sourceUser.id,
    to_user_id: toUserId,
    with_admin: withAdmin.value,
  })
  currentIdempotencyKey.value = idempotencyHeaders['Idempotency-Key']

  submitting.value = true
  submitError.value = null
  handoverFailedCode.value = false

  try {
    const result = (await call(
      api.POST('/api/v1/admin/users/{id}/handover', {
        params: { path: { id: props.sourceUser.id } },
        headers: {
          ...ifMatch(previewRevision.value),
          ...idempotencyHeaders,
        },
        body: {
          to_user_id: toUserId,
          with_admin: withAdmin.value,
          dry_run: false,
          confirmed: true,
        },
      }),
    )) as Schemas['HandoverResult']

    submission.done()
    completedResult.value = result
    showToast('资产交接已完成，原有效分享链接保持不变')
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['admin-users'] }),
      queryClient.invalidateQueries({ queryKey: ['admin-active-users-for-handover'] }),
      queryClient.invalidateQueries({ queryKey: ['admin-user-handovers', props.sourceUser.id] }),
      queryClient.invalidateQueries({ queryKey: ['admin-user-shares', props.sourceUser.id] }),
    ])
    emit('completed', result)
  } catch (error) {
    if (isAbort(error)) return
    submitError.value = error
    if (isProblem(error, 'HANDOVER_FAILED')) {
      // 中途失败已整体回退，保留同一幂等键支持一键重试
      handoverFailedCode.value = true
    } else if (isProblem(error, 'REVISION_CONFLICT')) {
      // 清单变动导致 ETag 过期，自动刷新最新预览
      void runDryRunPreview()
    }
  } finally {
    submitting.value = false
  }
}

function handleClose() {
  if (submitting.value) return
  open.value = false
  emit('close')
}
</script>

<template>
  <!-- 嵌入式渲染模式（用于独立交接路由页 P-27） -->
  <section
    v-if="inline"
    data-handover-panel
    class="flex flex-col gap-4 rounded-2xl border border-border bg-card p-5 shadow-[var(--as-shadow-card)]"
  >
    <div class="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
      <div>
        <h2 class="m-0 flex items-center gap-2 text-[16px] font-bold text-foreground">
          <ArrowRightLeft :size="16" class="text-primary" aria-hidden="true" />
          一键资产交接
        </h2>
        <p class="m-0 mt-0.5 text-[12.5px] text-muted-foreground">
          单事务原子转交全部资产与有效授权，不改动任何分享链接；任一步异常将整体回退。
        </p>
      </div>
      <span
        v-if="currentIdempotencyKey"
        data-handover-idempotency-key
        class="rounded-lg border border-border bg-secondary px-2 py-1 font-mono text-[11px] text-muted-foreground"
      >
        幂等键：{{ currentIdempotencyKey }}
      </span>
    </div>

    <!-- 交接完成结果态 -->
    <div v-if="completedResult" data-handover-success class="flex flex-col gap-3">
      <NoticeBar tone="ok" title="资产交接已完成">
        <p class="m-0">
          交接编号 <strong class="font-mono">{{ completedResult.handover_id }}</strong>。
          原账号已停用且名下资产已清空，原有分享链接状态、地址与范围均未改变。
        </p>
      </NoticeBar>

      <div class="grid grid-cols-3 gap-2.5 max-[640px]:grid-cols-2">
        <div class="rounded-xl border border-border bg-secondary/50 p-3">
          <div class="text-[11.5px] text-muted-foreground">已转交看板</div>
          <div class="mt-0.5 text-[20px] font-bold">{{ completedResult.moves.boards }}</div>
          <div class="text-[11px] text-muted-foreground">
            其中已归档 {{ completedResult.moves.archived_boards }}
          </div>
        </div>
        <div class="rounded-xl border border-border bg-secondary/50 p-3">
          <div class="text-[11.5px] text-muted-foreground">已转交会话</div>
          <div class="mt-0.5 text-[20px] font-bold">{{ completedResult.moves.conversations }}</div>
          <div class="text-[11px] text-muted-foreground">
            其中管理会话 {{ completedResult.moves.admin_conversations }}
          </div>
        </div>
        <div class="rounded-xl border border-border bg-secondary/50 p-3">
          <div class="text-[11.5px] text-muted-foreground">个人文件与授权</div>
          <div class="mt-0.5 text-[20px] font-bold">
            {{ completedResult.moves.personal_files }} / {{ completedResult.moves.source_grants }}
          </div>
          <div class="text-[11px] text-muted-foreground">个人文件 / 数据源授权</div>
        </div>
      </div>
    </div>

    <!-- 预览与确认流程态 -->
    <template v-else>
      <div class="grid grid-cols-2 gap-3 max-[680px]:grid-cols-1">
        <div class="flex flex-col gap-1 rounded-xl border border-border bg-secondary/50 p-3">
          <span class="text-[11.5px] font-semibold text-muted-foreground">转出账号（同事务停用）</span>
          <div class="flex flex-wrap items-center gap-1.5">
            <span class="text-[14px] font-bold text-foreground">{{ sourceUser.display_name }}</span>
            <span class="font-mono text-[12px] text-muted-foreground">@{{ sourceUser.login_name }}</span>
            <StatusBadge :tone="sourceUser.role === 'admin' ? 'primary' : 'neutral'">
              {{ sourceUser.role === 'admin' ? '平台管理员' : '普通业务员' }}
            </StatusBadge>
            <StatusBadge :tone="sourceUser.is_active ? 'ok' : 'danger'">
              {{ sourceUser.is_active ? '启用中' : '已停用' }}
            </StatusBadge>
          </div>
        </div>

        <div class="flex flex-col gap-1.5 rounded-xl border border-border bg-secondary/50 p-3">
          <Label for="handover-receiver-inline" class="text-[11.5px] font-semibold text-muted-foreground">
            选择接收人（仅启用中账号）
          </Label>
          <select
            id="handover-receiver-inline"
            v-model="selectedToUserId"
            data-handover-receiver-select
            :disabled="candidatesQuery.isPending.value || submitting"
            class="h-9 w-full rounded-md border border-input bg-card px-2.5 text-[13px] text-foreground focus-visible:outline-2 focus-visible:outline-ring"
          >
            <option value="">请选择接收人…</option>
            <option v-for="user in candidateUsers" :key="user.id" :value="user.id">
              {{ user.display_name }} (@{{ user.login_name }}){{ user.role === 'admin' ? ' · 管理员' : '' }}
            </option>
          </select>
        </div>
      </div>

      <ErrorState
        v-if="candidatesQuery.isError.value"
        compact
        :error="candidatesQuery.error.value"
        @retry="candidatesQuery.refetch()"
      />

      <SkeletonBlock
        v-else-if="previewLoading"
        :lines="4"
        :line-height="36"
        label="正在计算交接预览清单"
      />

      <ErrorState
        v-else-if="previewError"
        compact
        :error="previewError"
        @retry="runDryRunPreview()"
      />

      <!-- Dry-Run 预览结果 -->
      <template v-else-if="preview">
        <div data-handover-preview class="flex flex-col gap-3">
          <!-- 6 格数量预览 -->
          <div class="grid grid-cols-3 gap-2.5 max-[680px]:grid-cols-2">
            <div class="rounded-xl border border-border bg-secondary/40 p-3" data-move-boards>
              <div class="text-[11.5px] text-muted-foreground">看板（含已归档）</div>
              <div class="mt-0.5 text-[18px] font-bold">{{ preview.moves.boards }}</div>
              <div class="text-[11px] text-muted-foreground">
                其中已归档 {{ preview.moves.archived_boards }}
              </div>
            </div>
            <div class="rounded-xl border border-border bg-secondary/40 p-3" data-move-conversations>
              <div class="text-[11.5px] text-muted-foreground">全部会话</div>
              <div class="mt-0.5 text-[18px] font-bold">{{ preview.moves.conversations }}</div>
              <div class="text-[11px] text-muted-foreground">
                其中管理会话 {{ preview.moves.admin_conversations }}
              </div>
            </div>
            <div class="rounded-xl border border-border bg-secondary/40 p-3" data-move-files>
              <div class="text-[11.5px] text-muted-foreground">个人文件</div>
              <div class="mt-0.5 text-[18px] font-bold">{{ preview.moves.personal_files }}</div>
              <div class="text-[11px] text-muted-foreground">允许 AI 使用设置保持原值</div>
            </div>
            <div class="rounded-xl border border-border bg-secondary/40 p-3" data-move-grants>
              <div class="text-[11.5px] text-muted-foreground">有效数据源授权</div>
              <div class="mt-0.5 text-[18px] font-bold">{{ preview.moves.source_grants }}</div>
              <div class="text-[11px] text-muted-foreground">
                为接收人新增 {{ preview.grants_added.length }} 项
              </div>
            </div>
            <div class="col-span-2 rounded-xl border border-border bg-secondary/40 p-3 max-[680px]:col-span-2" data-move-shares>
              <div class="flex items-center justify-between gap-2 text-[11.5px] text-muted-foreground">
                <span class="inline-flex items-center gap-1 font-medium text-foreground">
                  <Link2 :size="12" aria-hidden="true" />
                  各状态分享链接数（交接不改变链接状态与地址）
                </span>
              </div>
              <div class="mt-1.5 flex flex-wrap items-center gap-2 text-[12px]">
                <StatusBadge tone="ok">有效 {{ preview.shares.ok }}</StatusBadge>
                <StatusBadge tone="warn">维护暂停 {{ preview.shares.paused }}</StatusBadge>
                <StatusBadge tone="neutral">已解绑数据 {{ preview.shares.detached }}</StatusBadge>
                <StatusBadge tone="neutral">已失效 {{ preview.shares.ended }}</StatusBadge>
              </div>
            </div>
          </div>

          <!-- 新增授权列表 -->
          <div
            v-if="preview.grants_added.length"
            data-grants-added
            class="rounded-xl border border-border bg-secondary/30 px-3 py-2 text-[12px]"
          >
            <span class="font-semibold text-foreground">将自动为接收人补充数据源授权：</span>
            <span class="text-muted-foreground">{{ preview.grants_added.join('、') }}</span>
          </div>

          <!-- 重名文件改名清单 -->
          <div
            v-if="preview.files_renamed.length"
            data-files-renamed
            class="flex flex-col gap-1 rounded-xl border border-warn-line bg-warn/40 px-3 py-2 text-[12px]"
          >
            <span class="inline-flex items-center gap-1 font-semibold text-warn-ink">
              <FileWarning :size="13" aria-hidden="true" />
              以下个人文件与接收人已有文件重名，交接时将自动加后缀改名：
            </span>
            <ul class="m-0 flex list-none flex-col gap-0.5 p-0">
              <li
                v-for="(item, idx) in preview.files_renamed"
                :key="idx"
                class="inline-flex items-center gap-1.5 text-foreground"
              >
                <span>{{ item.from }}</span>
                <ArrowRight :size="12" class="text-muted-foreground" aria-hidden="true" />
                <span class="font-semibold">{{ item.to }}</span>
              </li>
            </ul>
          </div>

          <!-- 管理会话受控提醒 -->
          <NoticeBar
            v-if="preview.moves.admin_conversations > 0 && !preview.admin_conversations_readable"
            tone="info"
          >
            <p class="m-0">
              接收人当前不是平台管理员。{{ preview.moves.admin_conversations }} 条管理会话将转入其名下但暂不可读取，成为管理员后才可查看。
            </p>
          </NoticeBar>

          <!-- 平台管理员身份勾选（仅原账号为管理员时显示） -->
          <div
            v-if="showAdminRoleCheckbox"
            data-admin-role-box
            class="flex flex-col gap-2 rounded-xl border p-3"
            :class="
              preview.admin_role_required
                ? 'border-warn-line bg-warn/50'
                : 'border-border bg-secondary/40'
            "
          >
            <label class="flex cursor-pointer items-start gap-2 text-[13px]">
              <Checkbox
                id="handover-with-admin-inline"
                data-with-admin-checkbox
                :model-value="withAdmin"
                :disabled="submitting"
                @update:model-value="withAdmin = Boolean($event)"
              />
              <span class="font-semibold text-foreground">同时转交平台管理员身份</span>
            </label>
            <p
              v-if="preview.admin_role_required"
              data-admin-role-required-hint
              class="m-0 flex items-center gap-1 text-[12px] font-medium text-warn-ink"
            >
              <ShieldAlert :size="13" class="shrink-0" aria-hidden="true" />
              原账号是平台唯一启用的管理员，必须勾选「同时转交平台管理员身份」后才能执行交接。
            </p>
            <p v-else class="m-0 text-[12px] text-muted-foreground">
              勾选后接收人将成为平台管理员，原账号降为普通账号并停用。
            </p>
          </div>

          <p class="m-0 text-[12px] text-muted-foreground">
            登录密码、接口密钥和登录会话不会转交；交接为单事务执行，不可一键撤回，完整清单会记入交接记录与治理审计。
          </p>
        </div>
      </template>

      <!-- 提交失败与整体回退提示 -->
      <NoticeBar
        v-if="submitError"
        data-handover-submit-error
        tone="danger"
        :title="handoverFailedCode ? '资产交接中途失败，已全部回退' : '提交交接失败'"
      >
        <p class="m-0">
          <template v-if="handoverFailedCode">
            没有任何内容被转交，原账号、资产与全部分享链接均保持原样。{{ submitErrorDetail }}
          </template>
          <template v-else>{{ submitErrorDetail }}</template>
        </p>
        <template v-if="handoverFailedCode" #actions>
          <Button
            type="button"
            size="sm"
            variant="outline"
            data-handover-retry-btn
            :disabled="submitting"
            @click="confirmHandover"
          >
            <RotateCw :size="13" aria-hidden="true" />
            用同一幂等键重试
          </Button>
        </template>
      </NoticeBar>

      <div class="flex flex-wrap items-center justify-end gap-2 border-t border-border pt-3">
        <Button
          type="button"
          data-handover-confirm-btn
          :disabled="!canConfirm"
          :aria-busy="submitting"
          @click="confirmHandover"
        >
          <LoaderCircle v-if="submitting" :size="14" class="animate-spin" aria-hidden="true" />
          <CheckCircle2 v-else :size="14" aria-hidden="true" />
          {{ submitting ? '正在执行原子交接…' : '确认并执行一键交接' }}
        </Button>
      </div>
    </template>
  </section>

  <!-- 居中弹窗模式（供 P-25 用户管理页与 P-26 账号详情页复用） -->
  <Dialog v-else v-model:open="open">
    <DialogContent class="max-h-[86dvh] overflow-y-auto sm:max-w-[740px]">
      <div data-handover-dialog class="flex flex-col gap-4">
        <DialogHeader>
          <DialogTitle class="flex items-center gap-2">
            <ArrowRightLeft :size="16" class="text-primary" aria-hidden="true" />
            一键资产交接 · {{ sourceUser.display_name }}
          </DialogTitle>
          <DialogDescription>
            先预览待转交数量、新增授权、重名改名清单与分享状态，再一次确认原子执行；交接不改变任何分享链接状态与地址。
          </DialogDescription>
        </DialogHeader>

        <div
          v-if="currentIdempotencyKey"
          data-handover-idempotency-key
          class="rounded-lg border border-border bg-secondary/60 px-2.5 py-1.5 font-mono text-[11px] text-muted-foreground"
        >
          本次交接幂等键：{{ currentIdempotencyKey }}
        </div>

        <!-- 成功结果 -->
        <div v-if="completedResult" data-handover-success class="flex flex-col gap-3">
          <NoticeBar tone="ok" title="资产交接已完成">
            <p class="m-0">
              交接编号 <strong class="font-mono">{{ completedResult.handover_id }}</strong>，原有效分享链接保持不变。
            </p>
          </NoticeBar>
          <div class="grid grid-cols-3 gap-2.5 max-[600px]:grid-cols-2">
            <div class="rounded-xl border border-border bg-secondary/50 p-3">
              <div class="text-[11.5px] text-muted-foreground">实际转交看板</div>
              <div class="text-[18px] font-bold">{{ completedResult.moves.boards }}</div>
              <div class="text-[11px] text-muted-foreground">
                含已归档 {{ completedResult.moves.archived_boards }}
              </div>
            </div>
            <div class="rounded-xl border border-border bg-secondary/50 p-3">
              <div class="text-[11.5px] text-muted-foreground">实际转交会话</div>
              <div class="text-[18px] font-bold">{{ completedResult.moves.conversations }}</div>
              <div class="text-[11px] text-muted-foreground">
                含管理会话 {{ completedResult.moves.admin_conversations }}
              </div>
            </div>
            <div class="rounded-xl border border-border bg-secondary/50 p-3">
              <div class="text-[11.5px] text-muted-foreground">个人文件 / 授权</div>
              <div class="text-[18px] font-bold">
                {{ completedResult.moves.personal_files }} / {{ completedResult.moves.source_grants }}
              </div>
            </div>
          </div>
        </div>

        <template v-else>
          <div class="grid grid-cols-2 gap-3 max-[600px]:grid-cols-1">
            <div class="flex flex-col gap-1 rounded-xl border border-border bg-secondary/50 p-3">
              <span class="text-[11.5px] font-semibold text-muted-foreground">转出账号</span>
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="font-bold text-foreground">{{ sourceUser.display_name }}</span>
                <span class="font-mono text-[12px] text-muted-foreground">@{{ sourceUser.login_name }}</span>
                <StatusBadge :tone="sourceUser.role === 'admin' ? 'primary' : 'neutral'">
                  {{ sourceUser.role === 'admin' ? '平台管理员' : '普通业务员' }}
                </StatusBadge>
              </div>
            </div>

            <div class="flex flex-col gap-1.5 rounded-xl border border-border bg-secondary/50 p-3">
              <Label for="handover-receiver-modal" class="text-[11.5px] font-semibold text-muted-foreground">
                接收人（仅启用中账号）
              </Label>
              <select
                id="handover-receiver-modal"
                v-model="selectedToUserId"
                data-handover-receiver-select
                :disabled="candidatesQuery.isPending.value || submitting"
                class="h-9 w-full rounded-md border border-input bg-card px-2.5 text-[13px] text-foreground focus-visible:outline-2 focus-visible:outline-ring"
              >
                <option value="">请选择接收人…</option>
                <option v-for="user in candidateUsers" :key="user.id" :value="user.id">
                  {{ user.display_name }} (@{{ user.login_name }}){{ user.role === 'admin' ? ' · 管理员' : '' }}
                </option>
              </select>
            </div>
          </div>

          <SkeletonBlock
            v-if="previewLoading"
            :lines="3"
            :line-height="34"
            label="正在生成交接预览"
          />

          <ErrorState
            v-else-if="previewError"
            compact
            :error="previewError"
            @retry="runDryRunPreview()"
          />

          <div v-else-if="preview" data-handover-preview class="flex flex-col gap-3">
            <div class="grid grid-cols-3 gap-2 max-[600px]:grid-cols-2">
              <div class="rounded-xl border border-border bg-secondary/40 p-2.5">
                <div class="text-[11px] text-muted-foreground">看板（含归档）</div>
                <div class="text-[16px] font-bold">
                  {{ preview.moves.boards }}（归档 {{ preview.moves.archived_boards }}）
                </div>
              </div>
              <div class="rounded-xl border border-border bg-secondary/40 p-2.5">
                <div class="text-[11px] text-muted-foreground">会话（含管理）</div>
                <div class="text-[16px] font-bold">
                  {{ preview.moves.conversations }}（管理 {{ preview.moves.admin_conversations }}）
                </div>
              </div>
              <div class="rounded-xl border border-border bg-secondary/40 p-2.5">
                <div class="text-[11px] text-muted-foreground">个人文件 / 授权</div>
                <div class="text-[16px] font-bold">
                  {{ preview.moves.personal_files }} / {{ preview.moves.source_grants }}
                </div>
              </div>
            </div>

            <div class="rounded-xl border border-border bg-secondary/35 p-2.5 text-[12px]">
              <div class="font-semibold text-foreground">
                各状态分享链接数（交接不改变链接状态与地址）
              </div>
              <div class="mt-1.5 flex flex-wrap gap-1.5">
                <StatusBadge tone="ok">有效 {{ preview.shares.ok }}</StatusBadge>
                <StatusBadge tone="warn">维护暂停 {{ preview.shares.paused }}</StatusBadge>
                <StatusBadge tone="neutral">已解绑 {{ preview.shares.detached }}</StatusBadge>
                <StatusBadge tone="neutral">已失效 {{ preview.shares.ended }}</StatusBadge>
              </div>
            </div>

            <div
              v-if="preview.grants_added.length"
              data-grants-added
              class="rounded-xl border border-border bg-secondary/30 px-3 py-2 text-[12px]"
            >
              <span class="font-semibold text-foreground">新增授权：</span>
              {{ preview.grants_added.join('、') }}
            </div>

            <div
              v-if="preview.files_renamed.length"
              data-files-renamed
              class="rounded-xl border border-warn-line bg-warn/40 px-3 py-2 text-[12px]"
            >
              <div class="font-semibold text-warn-ink">重名文件改名清单：</div>
              <div v-for="(item, idx) in preview.files_renamed" :key="idx">
                {{ item.from }} → <strong>{{ item.to }}</strong>
              </div>
            </div>

            <div
              v-if="showAdminRoleCheckbox"
              data-admin-role-box
              class="flex flex-col gap-1.5 rounded-xl border p-3"
              :class="
                preview.admin_role_required
                  ? 'border-warn-line bg-warn/50'
                  : 'border-border bg-secondary/40'
              "
            >
              <label class="flex cursor-pointer items-center gap-2 text-[13px]">
                <Checkbox
                  data-with-admin-checkbox
                  :model-value="withAdmin"
                  :disabled="submitting"
                  @update:model-value="withAdmin = Boolean($event)"
                />
                <span class="font-semibold text-foreground">同时转交平台管理员身份</span>
              </label>
              <p
                v-if="preview.admin_role_required"
                data-admin-role-required-hint
                class="m-0 text-[12px] font-medium text-warn-ink"
              >
                原账号是平台唯一启用的管理员，必须勾选此项才能继续交接。
              </p>
            </div>
          </div>

          <NoticeBar
            v-if="submitError"
            data-handover-submit-error
            tone="danger"
            :title="handoverFailedCode ? '资产交接中途失败，已全部回退' : '提交交接失败'"
          >
            <p class="m-0">
              <template v-if="handoverFailedCode">
                没有任何内容被转交。{{ submitErrorDetail }}
              </template>
              <template v-else>{{ submitErrorDetail }}</template>
            </p>
            <template v-if="handoverFailedCode" #actions>
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-handover-retry-btn
                :disabled="submitting"
                @click="confirmHandover"
              >
                <RotateCw :size="13" aria-hidden="true" />
                用同一幂等键重试
              </Button>
            </template>
          </NoticeBar>
        </template>

        <DialogFooter>
          <Button type="button" variant="outline" :disabled="submitting" @click="handleClose">
            {{ completedResult ? '完成' : '取消' }}
          </Button>
          <Button
            v-if="!completedResult"
            type="button"
            data-handover-confirm-btn
            :disabled="!canConfirm"
            :aria-busy="submitting"
            @click="confirmHandover"
          >
            <LoaderCircle v-if="submitting" :size="14" class="animate-spin" aria-hidden="true" />
            {{ submitting ? '正在交接…' : '确认并执行一键交接' }}
          </Button>
        </DialogFooter>
      </div>
    </DialogContent>
  </Dialog>
</template>
