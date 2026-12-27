<script setup lang="ts">
/** 分享设置与管理浮层（P-19）：供看板草稿页、版本页和「我的分享」页复用。 */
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
  Input,
} from '@agent-studio/ui'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  Copy,
  Eye,
  EyeOff,
  Link2,
  LoaderCircle,
  Lock,
  Plus,
  RefreshCw,
  ShieldAlert,
  SlidersHorizontal,
  Trash2,
} from '@lucide/vue'
import { computed, ref, watch } from 'vue'
import { api, call, ifMatch, isProblem } from '@/api/client'
import { IdempotentSubmission } from '@/api/idempotency'
import type { components } from '@/api/schema'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import CopyButton from '@/components/CopyButton.vue'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import { copyText } from '@/lib/clipboard'
import { useThemeStore } from '@/stores/theme'
import {
  ACCENT_LABELS,
  endReasonLabel,
  formatDateTime,
  formatExpiry,
  formatRowScope,
  parseRowScopeDrafts,
  SHARE_STATE_META,
  toRowScopeDrafts,
  validateOptionalSharePassword,
  type RowScopeDraft,
} from './helpers'

type ShareBindingResult = components['schemas']['ShareBindingResult']
type ShareLinkResult = components['schemas']['ShareLinkResult']
type ShareCreate = components['schemas']['ShareCreate']

/** ShareDialog 组件属性。 */
interface Props {
  /** 看板编号。 */
  boardId: string
  /** 看板标题，用于弹窗展示。 */
  boardTitle?: string
  /** 默认选中的正式版本编号（如在特定版本页打开时传入）。 */
  defaultVersionId?: string | null
  /** 打开时直接进入「更新绑定范围」视图（仅在已有有效链接时生效）。 @default false */
  startInUpdate?: boolean
}

const {
  boardId,
  boardTitle,
  defaultVersionId = null,
  startInUpdate = false,
} = defineProps<Props>()

/** 弹窗是否打开。 */
const open = defineModel<boolean>('open', { required: true })

const emit = defineEmits<{
  /** 创建、更新范围或取消分享后通知外部刷新列表或看板状态。 */
  changed: []
}>()

const queryClient = useQueryClient()
const themeStore = useThemeStore()

/** 复制已有链接与创建新链接各自维护幂等提交实例。 */
const copySubmission = new IdempotentSubmission()
const createSubmission = new IdempotentSubmission()

const EXPIRY_OPTIONS: readonly { label: string; value: number | null }[] = [
  { label: '1 天', value: 1 },
  { label: '7 天（默认）', value: 7 },
  { label: '30 天', value: 30 },
  { label: '不过期', value: null },
]

// ---------------------------------------------------------------- 服务端查询

const shareQuery = useQuery({
  queryKey: computed(() => ['board-share', boardId]),
  enabled: computed(() => open.value && Boolean(boardId)),
  queryFn: () =>
    call(
      api.GET('/api/v1/boards/{board_id}/share', {
        params: { path: { board_id: boardId } },
      }),
    ),
})

const versionsQuery = useQuery({
  queryKey: computed(() => ['board-versions', boardId]),
  enabled: computed(() => open.value && Boolean(boardId)),
  queryFn: () =>
    call(
      api.GET('/api/v1/boards/{board_id}/versions', {
        params: { path: { board_id: boardId }, query: { limit: 50 } },
      }),
    ),
})

const currentShare = computed(() => shareQuery.data.value?.current ?? null)
const previousShare = computed(() => shareQuery.data.value?.previous ?? null)
const versions = computed(() => versionsQuery.data.value?.items ?? [])
const updateVersionOptions = computed(() => {
  const list = versions.value.map((ver) => ({
    id: ver.id,
    label: `V${ver.version_no} · ${formatDateTime(ver.created_at)}`,
  }))
  const cur = currentShare.value?.version
  if (cur && !list.some((item) => item.id === cur.id)) {
    list.unshift({ id: cur.id, label: `V${cur.version_no}（当前绑定）` })
  }
  return list
})

// ---------------------------------------------------------------- 创建表单状态

const createVersionId = ref('')
const createExpiresInDays = ref<number | null>(7)
const createPassword = ref('')
const showPassword = ref(false)
const createAllowDetail = ref(false)
const createRowScopes = ref<RowScopeDraft[]>([])
const riskAcknowledged = ref(false)
const createSubmitting = ref(false)
const createError = ref<string | null>(null)
const createBlockedWidgets = ref<string[]>([])
/** 本次创建成功后的一次性展示结果（含用户刚填写的密码提醒，关闭弹窗即清除）。 */
const lastLinkResult = ref<{ result: ShareLinkResult; enteredPassword: string | null } | null>(null)

// ---------------------------------------------------------------- 已有链接操作状态

const copyingLink = ref(false)
const copiedUrl = ref<string | null>(null)
const activeError = ref<string | null>(null)

// 更新绑定范围
const editingBinding = ref(false)
const updateVersionId = ref('')
const updateAllowDetail = ref(false)
const updateRowScopes = ref<RowScopeDraft[]>([])
const bindingRevision = ref<number | null>(null)
const previewPending = ref(false)
const applyPending = ref(false)
const bindingPreview = ref<ShareBindingResult | null>(null)
const bindingError = ref<string | null>(null)
const bindingBlockedWidgets = ref<string[]>([])

// 取消分享二次确认
const revokeConfirmOpen = ref(false)
const revoking = ref(false)

/** 重置弹窗内临时状态。 */
function resetTransientState() {
  createExpiresInDays.value = 7
  createPassword.value = ''
  showPassword.value = false
  createAllowDetail.value = false
  createRowScopes.value = []
  riskAcknowledged.value = false
  createError.value = null
  createBlockedWidgets.value = []
  lastLinkResult.value = null
  copiedUrl.value = null
  activeError.value = null
  editingBinding.value = startInUpdate
  bindingPreview.value = null
  bindingError.value = null
  bindingBlockedWidgets.value = []
  revokeConfirmOpen.value = false
}

watch(open, (isOpen) => {
  if (isOpen && boardId) {
    resetTransientState()
    void shareQuery.refetch()
    void versionsQuery.refetch()
  } else if (!isOpen) {
    // 关闭弹窗时立即清理明文密码与一次性链接缓存
    createPassword.value = ''
    lastLinkResult.value = null
    copiedUrl.value = null
  }
})

// 同步当前链接信息到更新范围表单
watch(
  currentShare,
  (share) => {
    if (!share) {
      editingBinding.value = false
      bindingRevision.value = null
      return
    }
    bindingRevision.value = share.revision
    updateVersionId.value = share.version.id
    updateAllowDetail.value = share.allow_detail
    updateRowScopes.value = toRowScopeDrafts(share.row_scope)
    if (open.value && startInUpdate) {
      editingBinding.value = true
    }
    bindingPreview.value = null
    bindingError.value = null
    bindingBlockedWidgets.value = []
  },
  { immediate: true },
)

// 版本列表到达后补齐默认版本选择
watch(
  [versions, () => defaultVersionId],
  ([list, preferred]) => {
    if (!list.length) {
      createVersionId.value = ''
      return
    }
    if (preferred && list.some((v) => v.id === preferred)) {
      createVersionId.value = preferred
    } else if (!createVersionId.value || !list.some((v) => v.id === createVersionId.value)) {
      createVersionId.value = list[0]!.id
    }
  },
  { immediate: true },
)

const passwordError = computed(() => validateOptionalSharePassword(createPassword.value))

const publishTheme = computed(() => ({
  accent: themeStore.active.accent,
  mode: themeStore.resolvedMode,
}))

const publishThemeText = computed(
  () =>
    `${ACCENT_LABELS[publishTheme.value.accent] ?? publishTheme.value.accent} · ${publishTheme.value.mode === 'dark' ? '深色' : '浅色'}`,
)

const canSubmitCreate = computed(
  () =>
    Boolean(createVersionId.value) &&
    riskAcknowledged.value &&
    !passwordError.value &&
    !createSubmitting.value,
)

/** 从 422 VALIDATION_FAILED 错误的 `details.widgets` 提取无法受行范围限制的组件说明。 */
function extractBlockedWidgets(details: Record<string, unknown>): string[] {
  const raw = details.widgets
  if (!Array.isArray(raw)) return []
  return raw.map((item) => {
    if (typeof item === 'string') return item
    if (typeof item === 'object' && item !== null) {
      const rec = item as Record<string, unknown>
      const title = typeof rec.title === 'string' && rec.title ? rec.title : null
      const id = typeof rec.widget_id === 'string' ? rec.widget_id : null
      return title ?? id ?? JSON.stringify(item)
    }
    return String(item)
  })
}

function addRowScope(target: RowScopeDraft[]) {
  if (target.length >= 10) return
  target.push({ field: '', valuesText: '' })
  bindingPreview.value = null
}

function removeRowScope(target: RowScopeDraft[], index: number) {
  target.splice(index, 1)
  bindingPreview.value = null
}

/** 已有有效链接时一键复制原链接（带 Idempotency-Key，不带正文或传 null）。 */
async function copyExistingShare() {
  if (copyingLink.value || !boardId) return
  copyingLink.value = true
  activeError.value = null
  try {
    const payload = null
    const result = await call(
      api.POST('/api/v1/boards/{board_id}/share', {
        params: {
          path: { board_id: boardId },
          header: copySubmission.headers({ kind: 'copy', boardId }),
        },
        body: payload,
      }),
    )
    copySubmission.done()
    copiedUrl.value = result.url
    const ok = await copyText(result.url)
    showToast(ok ? '已复制原来的链接' : '链接已取出，请手动复制')
  } catch (error) {
    if (isProblem(error, 'SHARE_SETTINGS_REQUIRED')) {
      // 链接在刚才失效，重新加载以进入创建设置态
      await shareQuery.refetch()
      showToast('原链接已失效，请重新确认分享设置', 'error')
      return
    }
    activeError.value = isProblem(error) ? error.detail : '获取链接失败，请稍后重试'
  } finally {
    copyingLink.value = false
  }
}

/** 无有效链接时提交新分享设置。 */
async function submitCreateShare() {
  if (!canSubmitCreate.value || !boardId) return
  createSubmitting.value = true
  createError.value = null
  createBlockedWidgets.value = []

  const trimmedPassword = createPassword.value.trim()
  const body: ShareCreate = {
    version_id: createVersionId.value,
    row_scope: parseRowScopeDrafts(createRowScopes.value),
    allow_detail: createAllowDetail.value,
    expires_in_days: createExpiresInDays.value,
    password: trimmedPassword ? trimmedPassword : null,
    theme: publishTheme.value,
    risk_acknowledged: true,
  }

  try {
    const result = await call(
      api.POST('/api/v1/boards/{board_id}/share', {
        params: {
          path: { board_id: boardId },
          header: createSubmission.headers(body),
        },
        body,
      }),
    )
    createSubmission.done()
    lastLinkResult.value = {
      result,
      enteredPassword: result.created && trimmedPassword ? trimmedPassword : null,
    }
    copiedUrl.value = result.url
    const copied = await copyText(result.url)
    if (result.created) {
      showToast(copied ? '分享链接已创建并复制到剪贴板' : '分享链接已创建')
    } else {
      showToast(copied ? '已有有效链接，已复制原链接' : '已有有效链接，返回原链接')
    }
    await shareQuery.refetch()
    await queryClient.invalidateQueries({ queryKey: ['shares'] })
    emit('changed')
  } catch (error) {
    if (isProblem(error)) {
      createError.value = error.detail
      createBlockedWidgets.value = extractBlockedWidgets(error.details)
    } else {
      createError.value = '创建分享失败，请稍后重试'
    }
  } finally {
    createSubmitting.value = false
  }
}

/** 更新绑定范围第 1 步：dry_run 预览新增暴露的字段、组件和明细表。 */
async function previewBindingChange() {
  const share = currentShare.value
  if (!share || !updateVersionId.value || previewPending.value) return
  previewPending.value = true
  bindingError.value = null
  bindingBlockedWidgets.value = []
  bindingPreview.value = null

  const revision = bindingRevision.value ?? share.revision
  try {
    const result = await call(
      api.PUT('/api/v1/shares/{share_id}/binding', {
        params: {
          path: { share_id: share.share_id },
          header: ifMatch(revision),
        },
        body: {
          version_id: updateVersionId.value,
          allow_detail: updateAllowDetail.value,
          row_scope: parseRowScopeDrafts(updateRowScopes.value),
          dry_run: true,
          confirmed: false,
        },
      }),
    )
    bindingPreview.value = result
    bindingRevision.value = result.revision
  } catch (error) {
    if (isProblem(error, 'REVISION_CONFLICT')) {
      bindingError.value = '分享配置已被更新，已重新加载最新状态，请再次预览'
      await shareQuery.refetch()
      return
    }
    if (isProblem(error)) {
      bindingError.value = error.detail
      bindingBlockedWidgets.value = extractBlockedWidgets(error.details)
    } else {
      bindingError.value = '预览范围变更失败，请稍后重试'
    }
  } finally {
    previewPending.value = false
  }
}

/** 更新绑定范围第 2 步：带 If-Match 正式提交。 */
async function confirmBindingChange() {
  const share = currentShare.value
  if (!share || !updateVersionId.value || applyPending.value) return
  applyPending.value = true
  bindingError.value = null
  bindingBlockedWidgets.value = []

  const revision = bindingRevision.value ?? share.revision
  try {
    const result = await call(
      api.PUT('/api/v1/shares/{share_id}/binding', {
        params: {
          path: { share_id: share.share_id },
          header: ifMatch(revision),
        },
        body: {
          version_id: updateVersionId.value,
          allow_detail: updateAllowDetail.value,
          row_scope: parseRowScopeDrafts(updateRowScopes.value),
          dry_run: false,
          confirmed: true,
        },
      }),
    )
    bindingRevision.value = result.revision
    bindingPreview.value = null
    editingBinding.value = false
    showToast('分享绑定范围已更新，原链接保持不变')
    await shareQuery.refetch()
    await queryClient.invalidateQueries({ queryKey: ['shares'] })
    emit('changed')
  } catch (error) {
    if (isProblem(error, 'REVISION_CONFLICT')) {
      bindingError.value = '分享配置已被他人修改，已重新加载最新状态，请重新预览确认'
      bindingPreview.value = null
      await shareQuery.refetch()
      return
    }
    if (isProblem(error)) {
      bindingError.value = error.detail
      bindingBlockedWidgets.value = extractBlockedWidgets(error.details)
    } else {
      bindingError.value = '更新范围失败，请稍后重试'
    }
  } finally {
    applyPending.value = false
  }
}

/** 取消当前有效分享（永久失效，不可恢复）。 */
async function confirmRevokeShare() {
  const share = currentShare.value
  if (!share || revoking.value) return
  revoking.value = true
  activeError.value = null
  try {
    await call(
      api.POST('/api/v1/shares/{share_id}/revoke', {
        params: { path: { share_id: share.share_id } },
      }),
    )
    revokeConfirmOpen.value = false
    lastLinkResult.value = null
    copiedUrl.value = null
    editingBinding.value = false
    showToast('分享已取消，原链接永久失效')
    await shareQuery.refetch()
    await queryClient.invalidateQueries({ queryKey: ['shares'] })
    emit('changed')
  } catch (error) {
    activeError.value = isProblem(error) ? error.detail : '取消分享失败，请稍后重试'
  } finally {
    revoking.value = false
  }
}

const previewHasExposure = computed(() => {
  const added = bindingPreview.value?.added
  if (!added) return false
  return added.fields.length > 0 || added.widgets.length > 0 || added.detail_tables.length > 0
})
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent class="w-[min(94vw,600px)] max-h-[88dvh] overflow-y-auto">
      <div data-share-dialog class="flex flex-col gap-4">
        <DialogHeader>
          <DialogTitle class="flex items-center gap-2">
            <Link2 :size="17" class="text-primary" aria-hidden="true" />
            只读分享
          </DialogTitle>
          <DialogDescription>
            <template v-if="boardTitle">{{ boardTitle }} · </template>
            每个看板最多保留一条有效分享链接，固定页面版本与范围，每次打开实时查询最新数据。
          </DialogDescription>
        </DialogHeader>

        <SkeletonBlock
          v-if="shareQuery.isPending.value"
          :lines="4"
          :line-height="22"
          label="正在加载分享状态"
        />

        <ErrorState
          v-else-if="shareQuery.error.value"
          compact
          :error="shareQuery.error.value"
          :retrying="shareQuery.isFetching.value"
          @retry="shareQuery.refetch()"
        />

        <!-- ============================================================== -->
        <!-- 分支 A：已有有效链接（ok / paused / detached）                   -->
        <!-- ============================================================== -->
        <div v-else-if="currentShare" class="flex flex-col gap-4" data-share-mode="active">
          <!-- 刚刚创建或并发复用原链接后的提示 -->
          <NoticeBar
            v-if="lastLinkResult && !lastLinkResult.result.created"
            tone="warn"
            title="已返回原有的有效链接"
          >
            该看板已存在有效分享链接，本次填写的密码和有效期未生效。
          </NoticeBar>

          <NoticeBar
            v-else-if="lastLinkResult && lastLinkResult.result.created"
            tone="ok"
            title="新分享链接已创建"
          >
            <p class="m-0">链接已生成，可复制后发送给访客。</p>
            <p v-if="lastLinkResult.enteredPassword" class="m-0 mt-1 font-medium">
              访问密码（仅本次展示，关闭后不可再次查看）：
              <code class="rounded bg-card px-1.5 py-0.5 font-mono text-[12px]">
                {{ lastLinkResult.enteredPassword }}
              </code>
            </p>
          </NoticeBar>

          <NoticeBar v-if="activeError" tone="danger">{{ activeError }}</NoticeBar>

          <!-- 当前链接摘要 -->
          <div class="flex flex-col gap-3 rounded-xl border border-border bg-secondary/60 p-4">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-2">
                <StatusBadge :tone="SHARE_STATE_META[currentShare.state].tone">
                  {{ SHARE_STATE_META[currentShare.state].label }}
                </StatusBadge>
                <StatusBadge tone="primary">绑定 V{{ currentShare.version.version_no }}</StatusBadge>
                <StatusBadge :tone="currentShare.allow_detail ? 'info' : 'neutral'">
                  {{ currentShare.allow_detail ? '允许明细' : '仅汇总' }}
                </StatusBadge>
                <StatusBadge :tone="currentShare.has_password ? 'warn' : 'neutral'">
                  <Lock v-if="currentShare.has_password" :size="11" aria-hidden="true" />
                  {{ currentShare.has_password ? '已设密码' : '无密码' }}
                </StatusBadge>
              </div>
              <span class="text-[12px] text-muted-foreground">
                有效期至：{{ formatExpiry(currentShare.expires_at) }}
              </span>
            </div>

            <div class="grid gap-1.5 text-[12.5px] text-muted-foreground">
              <div>
                <span class="text-foreground/80">行范围：</span>
                <span>{{ formatRowScope(currentShare.row_scope) }}</span>
              </div>
              <div>
                <span class="text-foreground/80">创建时间：</span>
                <span>{{ formatDateTime(currentShare.created_at) }}</span>
              </div>
              <p class="m-0 text-[12px]">
                密码与有效期创建后不可查看、修改或延期；如需更换，请先取消分享后重新创建。
              </p>
            </div>

            <!-- 复制链接动作与回显 -->
            <div class="flex flex-wrap items-center gap-2 pt-1">
              <Button
                type="button"
                data-share-copy-btn
                :disabled="copyingLink"
                @click="copyExistingShare"
              >
                <LoaderCircle v-if="copyingLink" :size="14" class="animate-spin" aria-hidden="true" />
                <Copy v-else :size="14" aria-hidden="true" />
                {{ copyingLink ? '正在获取链接…' : '一键复制原链接' }}
              </Button>
              <Button
                type="button"
                variant="outline"
                data-share-toggle-binding
                @click="editingBinding = !editingBinding"
              >
                <SlidersHorizontal :size="14" aria-hidden="true" />
                {{ editingBinding ? '收起范围设置' : '更新绑定范围' }}
              </Button>
              <Button
                type="button"
                variant="outline"
                class="text-destructive hover:text-destructive"
                data-share-revoke-btn
                @click="revokeConfirmOpen = true"
              >
                <Trash2 :size="14" aria-hidden="true" />
                取消分享
              </Button>
            </div>

            <div
              v-if="copiedUrl"
              data-share-url-box
              class="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2"
            >
              <code class="min-w-0 flex-1 truncate font-mono text-[12px] text-foreground">
                {{ copiedUrl }}
              </code>
              <CopyButton :text="copiedUrl" label="复制" message="已复制原来的链接" />
            </div>
          </div>

          <!-- 更新绑定范围子面板（严禁出现密码与有效期框） -->
          <div
            v-if="editingBinding"
            data-share-binding-panel
            class="flex flex-col gap-3 rounded-xl border border-border bg-card p-4"
          >
            <div class="flex items-center justify-between gap-2">
              <h3 class="m-0 text-[14px] font-[650]">更新绑定版本与范围</h3>
              <span class="text-[12px] text-muted-foreground">原链接不变，先预览影响再确认</span>
            </div>

            <FormField label="绑定正式版本" for-id="share-update-version">
              <select
                id="share-update-version"
                v-model="updateVersionId"
                class="flex h-9 w-full rounded-md border border-input bg-card px-3 py-1.5 text-[13.5px] text-foreground outline-none focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring/40"
                @change="bindingPreview = null"
              >
                <option v-for="ver in updateVersionOptions" :key="ver.id" :value="ver.id">
                  {{ ver.label }}
                </option>
              </select>
            </FormField>

            <Checkbox
              v-model="updateAllowDetail"
              @update:model-value="bindingPreview = null"
            >
              允许访客查看明细数据
            </Checkbox>

            <div class="flex flex-col gap-2">
              <div class="flex items-center justify-between">
                <span class="text-[13px] font-medium">行范围限制（选填，最多 10 个字段）</span>
                <Button
                  type="button"
                  variant="ghost"
                  size="mini"
                  :disabled="updateRowScopes.length >= 10"
                  @click="addRowScope(updateRowScopes)"
                >
                  <Plus :size="13" aria-hidden="true" />
                  添加范围
                </Button>
              </div>
              <p v-if="updateRowScopes.length === 0" class="m-0 text-[12px] text-muted-foreground">
                不添加表示按所选版本的全部允许数据展示。
              </p>
              <div
                v-for="(row, idx) in updateRowScopes"
                :key="idx"
                class="flex flex-wrap items-center gap-2 sm:flex-nowrap"
              >
                <Input
                  v-model="row.field"
                  placeholder="字段编号（如 fd_region）"
                  class="sm:w-44"
                  @update:model-value="bindingPreview = null"
                />
                <Input
                  v-model="row.valuesText"
                  placeholder="允许取值，多个用逗号分隔（如 华东, 华南）"
                  class="flex-1"
                  @update:model-value="bindingPreview = null"
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label="删除行范围"
                  @click="removeRowScope(updateRowScopes, idx)"
                >
                  <Trash2 :size="14" aria-hidden="true" />
                </Button>
              </div>
            </div>

            <NoticeBar v-if="bindingError" tone="danger" :title="bindingError">
              <ul v-if="bindingBlockedWidgets.length" class="m-0 mt-1 list-disc pl-4">
                <li v-for="widget in bindingBlockedWidgets" :key="widget">
                  无法按所选范围限制组件：{{ widget }}
                </li>
              </ul>
            </NoticeBar>

            <!-- dry_run 预览结果 -->
            <div
              v-if="bindingPreview"
              data-share-binding-preview
              class="flex flex-col gap-2 rounded-lg border border-warn-line bg-warn p-3 text-[12.5px] text-warn-ink"
            >
              <p class="m-0 font-[650]">变更影响预览（尚未生效）</p>
              <p v-if="!previewHasExposure" class="m-0">
                本次调整不会新增暴露任何字段、组件或明细表。
              </p>
              <template v-else>
                <div v-if="bindingPreview.added.fields.length">
                  <p class="m-0 font-medium">新增暴露字段：</p>
                  <ul class="m-0 mt-0.5 list-disc pl-4">
                    <li v-for="f in bindingPreview.added.fields" :key="f.field_id">
                      {{ f.table_name }}.{{ f.name }}
                    </li>
                  </ul>
                </div>
                <div v-if="bindingPreview.added.widgets.length">
                  <p class="m-0 font-medium">新增暴露组件：</p>
                  <ul class="m-0 mt-0.5 list-disc pl-4">
                    <li v-for="w in bindingPreview.added.widgets" :key="w.widget_id">
                      {{ w.page_title }} / {{ w.title || w.widget_id }}
                    </li>
                  </ul>
                </div>
                <div v-if="bindingPreview.added.detail_tables.length">
                  <p class="m-0 font-medium">新增暴露明细表：</p>
                  <ul class="m-0 mt-0.5 list-disc pl-4">
                    <li v-for="t in bindingPreview.added.detail_tables" :key="t.table_id">
                      {{ t.name }}
                    </li>
                  </ul>
                </div>
              </template>
            </div>

            <div class="flex flex-wrap items-center justify-end gap-2 pt-1">
              <Button
                type="button"
                variant="outline"
                data-share-binding-preview-btn
                :disabled="previewPending || applyPending || !updateVersionId"
                @click="previewBindingChange"
              >
                <LoaderCircle
                  v-if="previewPending"
                  :size="14"
                  class="animate-spin"
                  aria-hidden="true"
                />
                <RefreshCw v-else :size="14" aria-hidden="true" />
                预览变更影响
              </Button>
              <Button
                v-if="bindingPreview"
                type="button"
                data-share-binding-confirm-btn
                :disabled="applyPending"
                @click="confirmBindingChange"
              >
                <LoaderCircle
                  v-if="applyPending"
                  :size="14"
                  class="animate-spin"
                  aria-hidden="true"
                />
                确认更新范围
              </Button>
            </div>
          </div>
        </div>

        <!-- ============================================================== -->
        <!-- 分支 B：无有效链接（创建新分享）                                -->
        <!-- ============================================================== -->
        <form
          v-else
          class="flex flex-col gap-4"
          data-share-mode="create"
          @submit.prevent="submitCreateShare"
        >
          <NoticeBar
            v-if="previousShare"
            tone="warn"
            title="上一条分享已永久失效"
            data-share-previous-notice
          >
            失效原因：{{ endReasonLabel(previousShare.end_reason) }}（{{
              formatDateTime(previousShare.ended_at)
            }}）。重新分享将生成全新的只读链接，旧链接不会恢复。
          </NoticeBar>

          <NoticeBar
            v-if="!versionsQuery.isPending.value && versions.length === 0"
            tone="warn"
            title="尚未保存正式版本"
          >
            只能对已保存的正式版本创建分享。请先在草稿页完成核对并保存版本。
          </NoticeBar>

          <NoticeBar v-else tone="info" title="请确认分享设置">
            密码与有效期仅在本次创建时设定，创建后无法查看密码、修改有效期或延期。发布时将锁定当前主题（{{
              publishThemeText
            }}）。
          </NoticeBar>

          <FormField label="绑定正式版本" for-id="share-create-version">
            <select
              id="share-create-version"
              v-model="createVersionId"
              :disabled="versions.length === 0"
              class="flex h-9 w-full rounded-md border border-input bg-card px-3 py-1.5 text-[13.5px] text-foreground outline-none focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring/40 disabled:opacity-50"
            >
              <option v-if="versions.length === 0" value="">暂无可用版本</option>
              <option v-for="ver in versions" :key="ver.id" :value="ver.id">
                V{{ ver.version_no }} · {{ formatDateTime(ver.created_at) }}
              </option>
            </select>
          </FormField>

          <div class="grid gap-4 sm:grid-cols-2">
            <FormField label="有效期" for-id="share-create-expiry">
              <select
                id="share-create-expiry"
                :value="createExpiresInDays === null ? 'never' : String(createExpiresInDays)"
                class="flex h-9 w-full rounded-md border border-input bg-card px-3 py-1.5 text-[13.5px] text-foreground outline-none focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring/40"
                @change="
                  (event) => {
                    const raw = (event.target as HTMLSelectElement).value
                    createExpiresInDays = raw === 'never' ? null : Number(raw)
                  }
                "
              >
                <option
                  v-for="opt in EXPIRY_OPTIONS"
                  :key="opt.label"
                  :value="opt.value === null ? 'never' : String(opt.value)"
                >
                  {{ opt.label }}
                </option>
              </select>
            </FormField>

            <FormField
              label="访问密码（选填）"
              for-id="share-create-password"
              :error="passwordError || undefined"
              hint="留空表示无需密码；填写须 ≥ 8 位且拒绝常见弱密码"
            >
              <div class="relative">
                <Input
                  id="share-create-password"
                  v-model="createPassword"
                  :type="showPassword ? 'text' : 'password'"
                  autocomplete="new-password"
                  placeholder="留空则不设密码"
                  class="pr-9"
                />
                <button
                  type="button"
                  :aria-label="showPassword ? '隐藏密码' : '显示密码'"
                  class="absolute top-1/2 right-2 -translate-y-1/2 rounded p-1 text-muted-foreground hover:text-foreground"
                  @click="showPassword = !showPassword"
                >
                  <EyeOff v-if="showPassword" :size="15" aria-hidden="true" />
                  <Eye v-else :size="15" aria-hidden="true" />
                </button>
              </div>
            </FormField>
          </div>

          <Checkbox v-model="createAllowDetail" data-share-allow-detail>
            允许访客查看明细数据（默认仅展示汇总结果）
          </Checkbox>

          <!-- 行范围 -->
          <div class="flex flex-col gap-2 rounded-xl border border-border bg-secondary/40 p-3">
            <div class="flex items-center justify-between">
              <span class="text-[13px] font-medium">行范围限制（选填）</span>
              <Button
                type="button"
                variant="ghost"
                size="mini"
                :disabled="createRowScopes.length >= 10"
                @click="addRowScope(createRowScopes)"
              >
                <Plus :size="13" aria-hidden="true" />
                添加条件
              </Button>
            </div>
            <p v-if="createRowScopes.length === 0" class="m-0 text-[12px] text-muted-foreground">
              例如限定仅查看「华东、华南」大区；添加后服务端会校验全部组件是否均支持按该字段过滤。
            </p>
            <div
              v-for="(row, idx) in createRowScopes"
              :key="idx"
              class="flex flex-wrap items-center gap-2 sm:flex-nowrap"
            >
              <Input
                v-model="row.field"
                placeholder="字段编号（如 fd_region）"
                class="sm:w-44"
              />
              <Input
                v-model="row.valuesText"
                placeholder="允许取值，多个用逗号分隔"
                class="flex-1"
              />
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label="删除行范围"
                @click="removeRowScope(createRowScopes, idx)"
              >
                <Trash2 :size="14" aria-hidden="true" />
              </Button>
            </div>
          </div>

          <!-- 转发风险勾选 -->
          <div class="rounded-xl border border-warn-line bg-warn/60 p-3">
            <Checkbox v-model="riskAcknowledged" data-share-risk-checkbox>
              <span class="flex items-start gap-1.5 text-[12.5px] leading-[1.5]">
                <ShieldAlert :size="14" class="mt-0.5 shrink-0 text-warn-ink" aria-hidden="true" />
                我已确认分享版本与范围，知晓链接被转发后任何持有链接（及密码）的人员均可只读访问对应数据。
              </span>
            </Checkbox>
          </div>

          <NoticeBar v-if="createError" tone="danger" :title="createError">
            <ul v-if="createBlockedWidgets.length" class="m-0 mt-1 list-disc pl-4">
              <li v-for="widget in createBlockedWidgets" :key="widget">
                无法按行范围限制组件：{{ widget }}
              </li>
            </ul>
          </NoticeBar>

          <DialogFooter>
            <Button type="button" variant="outline" @click="open = false">取消</Button>
            <Button
              type="submit"
              data-share-create-submit
              :disabled="!canSubmitCreate"
              :aria-busy="createSubmitting"
            >
              <LoaderCircle
                v-if="createSubmitting"
                :size="14"
                class="animate-spin"
                aria-hidden="true"
              />
              {{ createSubmitting ? '正在创建…' : '确认创建分享链接' }}
            </Button>
          </DialogFooter>
        </form>
      </div>
    </DialogContent>
  </Dialog>

  <ConfirmDialog
    v-model:open="revokeConfirmOpen"
    tone="danger"
    title="取消这个分享链接？"
    description="取消后该链接会立即永久失效，所有已打开该页面的访客在下一次操作时将清空数据并提示失效。"
    :impacts="[
      '原链接永久失效，无法恢复或延期',
      '后续如需继续分享，必须重新创建一条全新链接',
    ]"
    confirm-text="确认取消分享"
    :pending="revoking"
    @confirm="confirmRevokeShare"
  />
</template>
