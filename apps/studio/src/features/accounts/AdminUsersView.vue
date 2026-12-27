<script setup lang="ts">
/**
 * 用户与权限管理页（P-25 + P-26 停用账号有效链接撤销基础）：
 * - 页签一「账号管理」：支持按姓名/账号名搜索与启用/停用筛选，展示角色、来源、资产数与交接可用标记，
 *   支持添加账号、改角色、重置密码、启用/停用（停用后展示名下资产与有效链接数，并可展开逐条撤销有效链接）；
 * - 页签二「治理审计」：嵌入只读分页的 `AdminAuditTab`。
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
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@agent-studio/ui'
import { useInfiniteQuery, useQuery } from '@tanstack/vue-query'
import {
  ArrowRightLeft,
  ChevronDown,
  ChevronRight,
  KeyRound,
  Link2Off,
  LoaderCircle,
  RefreshCw,
  Search,
  ShieldAlert,
  UserCheck,
  UserPlus,
  Users,
  UserX,
} from '@lucide/vue'
import { computed, reactive, ref, watch } from 'vue'
import { api, call } from '@/api/client'
import { isProblem } from '@/api/problem'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadMore from '@/components/LoadMore.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import PageHeader from '@/components/PageHeader.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import HandoverDialog from '@/features/handover/HandoverDialog.vue'
import { formatDateTime } from '@/features/sources/format'
import AdminAuditTab from './AdminAuditTab.vue'
import { checkDisplayName, checkLoginName, checkNewPassword } from './rules'

type Schemas = components['schemas']
type StatusFilter = 'all' | 'active' | 'disabled'

/** 兼容真实后端 `AdminShareItem` 与本地模拟层 `ShareItem` 字段形态的分享项。 */
interface NormalizedUserShare {
  share_id: string
  board_title: string
  state: 'ok' | 'paused' | 'detached' | 'ended'
  created_at: string
  expires_at: string | null
}

const activeTab = ref<'users' | 'audit'>('users')
const searchInput = ref('')
const appliedSearch = ref('')
const statusFilter = ref<StatusFilter>('all')

let searchTimer: ReturnType<typeof setTimeout> | undefined
watch(searchInput, (value) => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    appliedSearch.value = value.trim()
  }, 150)
})

/** 游标分页读取平台账号列表。 */
const usersQuery = useInfiniteQuery(
  {
    queryKey: computed(() => ['admin-users', appliedSearch.value, statusFilter.value]),
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      call(
        api.GET('/api/v1/admin/users', {
          params: {
            query: {
              ...(appliedSearch.value ? { q: appliedSearch.value } : {}),
              ...(statusFilter.value !== 'all' ? { status: statusFilter.value } : {}),
              ...(pageParam ? { cursor: pageParam } : {}),
            },
          },
          signal,
        }),
      ),
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
  },
  queryClient,
)

const users = computed<Schemas['AdminUserItem'][]>(
  () => usersQuery.data.value?.pages.flatMap((page) => page.items) ?? [],
)

const actionError = ref('')
const busyUserId = ref<string | null>(null)
/** 刚刚完成停用的账号快照，用于展示名下资产提醒与一键展开撤销链接。 */
const disabledSummary = ref<Schemas['AdminUserItem'] | null>(null)

/** 展开查看有效链接的停用账号编号。 */
const expandedSharesUserId = ref<string | null>(null)
const revokingShareId = ref<string | null>(null)
const shareActionError = ref('')

/** 按需加载停用账号名下的有效分享列表。 */
const userSharesQuery = useQuery(
  {
    queryKey: computed(() => ['admin-user-shares', expandedSharesUserId.value]),
    enabled: computed(() => expandedSharesUserId.value !== null),
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/admin/users/{id}/shares', {
          params: { path: { id: expandedSharesUserId.value! } },
          signal,
        }),
      ),
  },
  queryClient,
)

/** 归一化服务端 `AdminShareItem` 与模拟层返回的 `ShareItem`，统一读取看板标题与状态。 */
const expandedShares = computed<NormalizedUserShare[]>(() => {
  const rawItems = (userSharesQuery.data.value?.items ?? []) as Array<
    Partial<Schemas['AdminShareItem']> & {
      board?: { title?: string }
      state?: 'ok' | 'paused' | 'detached' | 'ended'
    }
  >
  return rawItems.map((item) => ({
    share_id: item.share_id ?? '',
    board_title: item.board_title ?? item.board?.title ?? item.share_id ?? '未命名看板',
    state: item.state ?? 'ok',
    created_at: item.created_at ?? '',
    expires_at: item.expires_at ?? null,
  }))
})

/** 添加账号弹窗状态。 */
const createOpen = ref(false)
const createSubmitting = ref(false)
const createError = ref('')
const createForm = reactive({
  display_name: '',
  login_name: '',
  password: '',
  role: 'member' as 'member' | 'admin',
})
const createFieldErrors = reactive({
  display_name: '',
  login_name: '',
  password: '',
})

/** 重置密码弹窗状态。 */
const resetOpen = ref(false)
const resetTarget = ref<Schemas['AdminUserItem'] | null>(null)
const resetPassword = ref('')
const resetError = ref('')
const resetSubmitting = ref(false)

/** 停用账号二次确认弹窗状态。 */
const disableDialogOpen = ref(false)
const disableTarget = ref<Schemas['AdminUserItem'] | null>(null)
const disableError = ref('')
const disableSubmitting = ref(false)

/** 角色切换二次确认弹窗状态。 */
const roleDialogOpen = ref(false)
const roleTarget = ref<Schemas['AdminUserItem'] | null>(null)
const roleError = ref('')
const roleSubmitting = ref(false)

/** 一键资产交接弹窗状态。 */
const handoverDialogOpen = ref(false)
const handoverTarget = ref<Schemas['AdminUserItem'] | null>(null)

function openHandoverDialog(user: Schemas['AdminUserItem']) {
  handoverTarget.value = user
  handoverDialogOpen.value = true
}

async function refreshAll() {
  actionError.value = ''
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: ['admin-users'] }),
    queryClient.invalidateQueries({ queryKey: ['admin-audit-logs'] }),
    expandedSharesUserId.value
      ? queryClient.invalidateQueries({
          queryKey: ['admin-user-shares', expandedSharesUserId.value],
        })
      : Promise.resolve(),
  ])
}

function openCreateDialog() {
  createForm.display_name = ''
  createForm.login_name = ''
  createForm.password = ''
  createForm.role = 'member'
  createFieldErrors.display_name = ''
  createFieldErrors.login_name = ''
  createFieldErrors.password = ''
  createError.value = ''
  createOpen.value = true
}

async function submitCreateUser() {
  if (createSubmitting.value) return
  createFieldErrors.display_name = checkDisplayName(createForm.display_name)
  createFieldErrors.login_name = checkLoginName(createForm.login_name)
  createFieldErrors.password = checkNewPassword(createForm.password)
  createError.value = ''
  if (createFieldErrors.display_name || createFieldErrors.login_name || createFieldErrors.password) {
    return
  }

  createSubmitting.value = true
  try {
    const created = await call(
      api.POST('/api/v1/admin/users', {
        body: {
          display_name: createForm.display_name.trim(),
          login_name: createForm.login_name.trim(),
          password: createForm.password,
          role: createForm.role,
        },
      }),
    )
    createForm.password = ''
    createOpen.value = false
    showToast(`已添加账号「${created.display_name}」`)
    await refreshAll()
  } catch (error) {
    createError.value = isProblem(error) ? error.detail : '添加账号失败，请重试'
  } finally {
    createSubmitting.value = false
  }
}

function openDisableDialog(user: Schemas['AdminUserItem']) {
  disableTarget.value = user
  disableError.value = ''
  disableDialogOpen.value = true
}

const disableImpacts = computed<string[]>(() => {
  const target = disableTarget.value
  if (!target) return []
  return [
    '停用后该账号将无法登录，已建立的登录会话立即失效',
    `名下共有 ${target.board_count} 个看板、${target.file_count} 份个人文件、${target.source_grant_count} 项来源授权，停用不会改动或删除这些资产`,
    `名下现有 ${target.active_share_count} 条有效分享链接将继续保持可用；停用后可逐条撤销链接或进行一键资产交接`,
  ]
})

async function confirmDisableUser() {
  if (!disableTarget.value || disableSubmitting.value) return
  disableSubmitting.value = true
  disableError.value = ''
  try {
    const updated = await call(
      api.PATCH('/api/v1/admin/users/{id}', {
        params: { path: { id: disableTarget.value.id } },
        body: { is_active: false },
      }),
    )
    disableDialogOpen.value = false
    disabledSummary.value = updated
    // 停用后若名下存在有效链接，自动展开链接清单便于管理员逐条核对或撤销
    if (updated.active_share_count > 0) {
      expandedSharesUserId.value = updated.id
    }
    showToast(`已停用账号「${updated.display_name}」`)
    await refreshAll()
  } catch (error) {
    disableError.value = isProblem(error) ? error.detail : '停用账号失败，请重试'
  } finally {
    disableSubmitting.value = false
  }
}

async function enableUser(user: Schemas['AdminUserItem']) {
  if (busyUserId.value) return
  busyUserId.value = user.id
  actionError.value = ''
  try {
    await call(
      api.PATCH('/api/v1/admin/users/{id}', {
        params: { path: { id: user.id } },
        body: { is_active: true },
      }),
    )
    if (disabledSummary.value?.id === user.id) disabledSummary.value = null
    if (expandedSharesUserId.value === user.id) expandedSharesUserId.value = null
    showToast(`已重新启用「${user.display_name}」`)
    await refreshAll()
  } catch (error) {
    actionError.value = isProblem(error) ? error.detail : '启用账号失败，请重试'
  } finally {
    busyUserId.value = null
  }
}

function openRoleDialog(user: Schemas['AdminUserItem']) {
  roleTarget.value = user
  roleError.value = ''
  roleDialogOpen.value = true
}

async function confirmRoleChange() {
  if (!roleTarget.value || roleSubmitting.value) return
  roleSubmitting.value = true
  roleError.value = ''
  const nextRole: 'admin' | 'member' = roleTarget.value.role === 'admin' ? 'member' : 'admin'
  try {
    await call(
      api.PATCH('/api/v1/admin/users/{id}', {
        params: { path: { id: roleTarget.value.id } },
        body: { role: nextRole },
      }),
    )
    roleDialogOpen.value = false
    showToast(
      `已将「${roleTarget.value.display_name}」调整为${nextRole === 'admin' ? '平台管理员' : '普通业务员'}`,
    )
    await refreshAll()
  } catch (error) {
    roleError.value = isProblem(error) ? error.detail : '修改角色失败，请重试'
  } finally {
    roleSubmitting.value = false
  }
}

function openResetDialog(user: Schemas['AdminUserItem']) {
  resetTarget.value = user
  resetPassword.value = ''
  resetError.value = ''
  resetOpen.value = true
}

async function submitResetPassword() {
  if (!resetTarget.value || resetSubmitting.value) return
  const checkMsg = checkNewPassword(resetPassword.value)
  if (checkMsg) {
    resetError.value = checkMsg
    return
  }
  resetSubmitting.value = true
  resetError.value = ''
  try {
    await call(
      api.PATCH('/api/v1/admin/users/{id}', {
        params: { path: { id: resetTarget.value.id } },
        body: { password: resetPassword.value },
      }),
    )
    resetPassword.value = ''
    resetOpen.value = false
    showToast(`已重置「${resetTarget.value.display_name}」的登录密码`)
    await refreshAll()
  } catch (error) {
    resetError.value = isProblem(error) ? error.detail : '重置密码失败，请重试'
  } finally {
    resetSubmitting.value = false
  }
}

function toggleUserShares(userId: string) {
  shareActionError.value = ''
  expandedSharesUserId.value = expandedSharesUserId.value === userId ? null : userId
}

async function revokeUserShare(shareId: string) {
  if (revokingShareId.value) return
  revokingShareId.value = shareId
  shareActionError.value = ''
  try {
    await call(
      api.POST('/api/v1/admin/shares/{share_id}/revoke', {
        params: { path: { share_id: shareId } },
      }),
    )
    showToast('已撤销该分享链接（永久失效）')
    await refreshAll()
  } catch (error) {
    shareActionError.value = isProblem(error) ? error.detail : '撤销分享链接失败，请重试'
  } finally {
    revokingShareId.value = null
  }
}

function shareStateMeta(state: NormalizedUserShare['state']): {
  label: string
  tone: 'ok' | 'warn' | 'danger' | 'neutral'
} {
  switch (state) {
    case 'ok':
      return { label: '有效', tone: 'ok' }
    case 'paused':
      return { label: '维护暂停', tone: 'warn' }
    case 'detached':
      return { label: '已解绑数据', tone: 'warn' }
    case 'ended':
      return { label: '已永久失效', tone: 'neutral' }
  }
}

function resetFilters() {
  searchInput.value = ''
  appliedSearch.value = ''
  statusFilter.value = 'all'
}
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col overflow-hidden px-5 pt-4 pb-5 max-[760px]:px-3">
    <PageHeader
      title="用户与权限"
      description="管理平台账号、角色边界与停用处置，只读查阅治理审计日志。"
    >
      <template #aside>
        <div
          role="tablist"
          aria-label="用户与权限页签"
          class="inline-flex rounded-xl border border-border bg-secondary p-0.5"
        >
          <button
            type="button"
            role="tab"
            data-users-tab="users"
            :aria-selected="activeTab === 'users'"
            class="rounded-lg px-3 py-1 text-[12.5px] font-semibold transition-colors"
            :class="
              activeTab === 'users'
                ? 'bg-card text-primary shadow-xs'
                : 'text-muted-foreground hover:text-foreground'
            "
            @click="activeTab = 'users'"
          >
            账号管理
          </button>
          <button
            type="button"
            role="tab"
            data-users-tab="audit"
            :aria-selected="activeTab === 'audit'"
            class="rounded-lg px-3 py-1 text-[12.5px] font-semibold transition-colors"
            :class="
              activeTab === 'audit'
                ? 'bg-card text-primary shadow-xs'
                : 'text-muted-foreground hover:text-foreground'
            "
            @click="activeTab = 'audit'"
          >
            治理审计
          </button>
        </div>
      </template>

      <template #actions>
        <Button type="button" variant="outline" size="sm" @click="refreshAll">
          <RefreshCw :size="14" aria-hidden="true" />
          刷新
        </Button>
        <Button
          v-if="activeTab === 'users'"
          type="button"
          size="sm"
          data-open-create-user
          @click="openCreateDialog"
        >
          <UserPlus :size="14" aria-hidden="true" />
          添加账号
        </Button>
      </template>
    </PageHeader>

    <div class="scroll-area flex min-h-0 flex-1 flex-col gap-3">
      <!-- 页签一：账号管理 -->
      <template v-if="activeTab === 'users'">
        <!-- 搜索与状态筛选栏 -->
        <div
          class="flex flex-wrap items-center justify-between gap-2.5 rounded-2xl border border-border bg-card px-4 py-3 shadow-[var(--as-shadow-card)]"
        >
          <div class="relative w-full max-w-[300px]">
            <Search
              :size="14"
              aria-hidden="true"
              class="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted-foreground"
            />
            <Input
              v-model="searchInput"
              aria-label="按姓名或账号名搜索"
              placeholder="按姓名或账号名搜索…"
              class="h-8 pl-8 text-[12.5px]"
              data-users-search
            />
          </div>

          <div
            role="group"
            aria-label="账号状态筛选"
            class="inline-flex rounded-xl border border-border bg-secondary p-0.5"
          >
            <button
              v-for="opt in [
                { id: 'all', label: '全部状态' },
                { id: 'active', label: '启用中' },
                { id: 'disabled', label: '已停用' },
              ] as const"
              :key="opt.id"
              type="button"
              :data-status-filter="opt.id"
              :aria-pressed="statusFilter === opt.id"
              class="rounded-lg px-2.5 py-1 text-[12px] font-semibold transition-colors"
              :class="
                statusFilter === opt.id
                  ? 'bg-card text-primary shadow-xs'
                  : 'text-muted-foreground hover:text-foreground'
              "
              @click="statusFilter = opt.id"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>

        <!-- 停用后名下资产与有效链接处置提示 -->
        <NoticeBar
          v-if="disabledSummary"
          tone="warn"
          :title="`已停用账号「${disabledSummary.display_name}」`"
          data-disabled-summary-banner
        >
          <p class="m-0">
            停用仅阻止登录，原有分享不受影响。该账号名下仍有
            <strong>{{ disabledSummary.board_count }}</strong> 个看板、
            <strong>{{ disabledSummary.file_count }}</strong> 份个人文件、
            <strong>{{ disabledSummary.source_grant_count }}</strong> 项来源授权与
            <strong>{{ disabledSummary.active_share_count }}</strong> 条有效链接。
          </p>
          <template #actions>
            <Button
              type="button"
              size="sm"
              variant="outline"
              @click="expandedSharesUserId = disabledSummary.id"
            >
              查看有效链接
            </Button>
            <Button
              v-if="disabledSummary.handover_available"
              as-child
              size="sm"
              variant="outline"
            >
              <RouterLink
                :to="{ name: 'admin-user-handover', params: { userId: disabledSummary.id } }"
              >
                去一键交接
              </RouterLink>
            </Button>
          </template>
        </NoticeBar>

        <NoticeBar v-if="actionError" tone="danger" title="操作未完成">
          <p class="m-0">{{ actionError }}</p>
        </NoticeBar>

        <SkeletonBlock
          v-if="usersQuery.isPending.value"
          :lines="5"
          :line-height="44"
          label="正在加载账号列表"
        />

        <ErrorState
          v-else-if="usersQuery.isError.value"
          :error="usersQuery.error.value"
          :retrying="usersQuery.isRefetching.value"
          @retry="usersQuery.refetch()"
        />

        <EmptyState
          v-else-if="!users.length"
          title="没有符合条件的账号"
          description="请尝试调整搜索词或状态筛选条件。"
          :icon="Users"
        >
          <Button type="button" size="sm" variant="outline" @click="resetFilters">重置筛选</Button>
        </EmptyState>

        <section
          v-else
          class="overflow-hidden rounded-2xl border border-border bg-card shadow-[var(--as-shadow-card)]"
        >
          <div class="overflow-x-auto">
            <Table class="min-w-[1020px]">
              <TableHeader class="sticky top-0 z-10 bg-[var(--as-table-head-bg)]">
                <TableRow>
                  <TableHead>账号与来源</TableHead>
                  <TableHead>角色</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead>名下资产与有效链接</TableHead>
                  <TableHead>资产交接</TableHead>
                  <TableHead class="text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                <template v-for="user in users" :key="user.id">
                  <TableRow
                    :data-user-row="user.id"
                    class="hover:bg-[var(--as-table-hover)]"
                  >
                    <TableCell>
                      <div class="flex flex-col gap-0.5">
                        <div class="flex flex-wrap items-center gap-1.5">
                          <span class="font-semibold text-foreground">{{ user.display_name }}</span>
                          <span class="font-mono text-[12px] text-muted-foreground">
                            @{{ user.login_name }}
                          </span>
                        </div>
                        <span class="text-[11.5px] text-muted-foreground">
                          {{ user.registered_via === 'self' ? '自行注册' : '管理员添加' }} · 创建于
                          {{ formatDateTime(user.created_at) }}
                        </span>
                      </div>
                    </TableCell>

                    <TableCell>
                      <StatusBadge :tone="user.role === 'admin' ? 'primary' : 'neutral'">
                        {{ user.role === 'admin' ? '平台管理员' : '普通业务员' }}
                      </StatusBadge>
                    </TableCell>

                    <TableCell>
                      <StatusBadge :tone="user.is_active ? 'ok' : 'danger'">
                        {{ user.is_active ? '启用中' : '已停用' }}
                      </StatusBadge>
                    </TableCell>

                    <TableCell>
                      <div class="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px]">
                        <span>看板 <strong>{{ user.board_count }}</strong></span>
                        <span>文件 <strong>{{ user.file_count }}</strong></span>
                        <span>授权 <strong>{{ user.source_grant_count }}</strong></span>
                        <span>
                          有效链接
                          <strong :class="user.active_share_count > 0 ? 'text-warn-ink' : ''">
                            {{ user.active_share_count }}
                          </strong>
                        </span>
                      </div>
                    </TableCell>

                    <TableCell>
                      <div class="flex flex-wrap items-center gap-1.5">
                        <StatusBadge :tone="user.handover_available ? 'info' : 'neutral'">
                          {{ user.handover_available ? '可交接' : '无可交接资产' }}
                        </StatusBadge>
                        <button
                          v-if="user.handover_available"
                          type="button"
                          :data-open-handover="user.id"
                          class="inline-flex items-center gap-0.5 text-[12px] font-semibold text-primary hover:underline"
                          @click="openHandoverDialog(user)"
                        >
                          <ArrowRightLeft :size="12" aria-hidden="true" />
                          一键交接
                        </button>
                        <RouterLink
                          v-if="user.handover_available"
                          :to="{ name: 'admin-user-handover', params: { userId: user.id } }"
                          class="text-[11.5px] text-muted-foreground hover:text-foreground hover:underline"
                        >
                          交接页
                        </RouterLink>
                      </div>
                    </TableCell>

                    <TableCell class="text-right">
                      <div class="flex flex-wrap justify-end gap-1">
                        <Button
                          v-if="!user.is_active"
                          type="button"
                          size="sm"
                          variant="outline"
                          :data-toggle-user-shares="user.id"
                          @click="toggleUserShares(user.id)"
                        >
                          <ChevronDown
                            v-if="expandedSharesUserId === user.id"
                            :size="13"
                            aria-hidden="true"
                          />
                          <ChevronRight v-else :size="13" aria-hidden="true" />
                          有效链接（{{ user.active_share_count }}）
                        </Button>

                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          :data-change-role="user.id"
                          @click="openRoleDialog(user)"
                        >
                          <ShieldAlert :size="13" aria-hidden="true" />
                          改角色
                        </Button>

                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          :data-reset-password="user.id"
                          @click="openResetDialog(user)"
                        >
                          <KeyRound :size="13" aria-hidden="true" />
                          重置密码
                        </Button>

                        <Button
                          v-if="user.is_active"
                          type="button"
                          size="sm"
                          variant="ghost"
                          class="text-destructive hover:text-destructive"
                          :data-disable-user="user.id"
                          @click="openDisableDialog(user)"
                        >
                          <UserX :size="13" aria-hidden="true" />
                          停用
                        </Button>

                        <Button
                          v-else
                          type="button"
                          size="sm"
                          variant="ghost"
                          :disabled="busyUserId === user.id"
                          :data-enable-user="user.id"
                          @click="enableUser(user)"
                        >
                          <LoaderCircle
                            v-if="busyUserId === user.id"
                            :size="13"
                            class="animate-spin"
                            aria-hidden="true"
                          />
                          <UserCheck v-else :size="13" aria-hidden="true" />
                          启用
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>

                  <!-- 停用账号名下有效链接展开行（支持管理员逐条撤销） -->
                  <TableRow
                    v-if="expandedSharesUserId === user.id"
                    :data-user-shares-panel="user.id"
                    class="bg-secondary/40"
                  >
                    <TableCell :colspan="6" class="px-5 py-3">
                      <div class="flex flex-col gap-2.5">
                        <div class="flex flex-wrap items-center justify-between gap-2">
                          <span class="text-[12.5px] font-semibold text-foreground">
                            已停用账号「{{ user.display_name }}」名下的分享链接（可直接撤销，不影响其他资产）
                          </span>
                          <RouterLink
                            :to="{ name: 'admin-user-detail', params: { userId: user.id } }"
                            class="text-[12px] font-semibold text-primary hover:underline"
                          >
                            打开账号详情页
                          </RouterLink>
                        </div>

                        <NoticeBar v-if="shareActionError" tone="danger">
                          <p class="m-0">{{ shareActionError }}</p>
                        </NoticeBar>

                        <SkeletonBlock
                          v-if="userSharesQuery.isPending.value"
                          :lines="2"
                          :line-height="28"
                          label="正在加载有效分享链接"
                        />

                        <p
                          v-else-if="!expandedShares.length"
                          class="m-0 text-[12.5px] text-muted-foreground"
                        >
                          该账号名下当前没有分享链接。
                        </p>

                        <div v-else class="flex flex-col gap-1.5">
                          <div
                            v-for="share in expandedShares"
                            :key="share.share_id"
                            :data-user-share-item="share.share_id"
                            class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-card px-3 py-2 text-[12.5px]"
                          >
                            <div class="flex flex-wrap items-center gap-2">
                              <span class="font-semibold text-foreground">
                                {{ share.board_title }}
                              </span>
                              <StatusBadge :tone="shareStateMeta(share.state).tone">
                                {{ shareStateMeta(share.state).label }}
                              </StatusBadge>
                              <span class="text-[11.5px] text-muted-foreground">
                                创建于 {{ formatDateTime(share.created_at) }}
                                <template v-if="share.expires_at">
                                  · 到期 {{ formatDateTime(share.expires_at) }}
                                </template>
                              </span>
                            </div>

                            <Button
                              v-if="share.state !== 'ended'"
                              type="button"
                              size="sm"
                              variant="outline"
                              class="text-destructive hover:text-destructive"
                              :disabled="revokingShareId === share.share_id"
                              :data-revoke-share="share.share_id"
                              @click="revokeUserShare(share.share_id)"
                            >
                              <LoaderCircle
                                v-if="revokingShareId === share.share_id"
                                :size="13"
                                class="animate-spin"
                                aria-hidden="true"
                              />
                              <Link2Off v-else :size="13" aria-hidden="true" />
                              撤销链接
                            </Button>
                          </div>
                        </div>
                      </div>
                    </TableCell>
                  </TableRow>
                </template>
              </TableBody>
            </Table>
          </div>

          <LoadMore
            :has-more="Boolean(usersQuery.hasNextPage.value)"
            :loading="usersQuery.isFetchingNextPage.value"
            :error="usersQuery.isFetchNextPageError.value ? usersQuery.error.value : null"
            end-text="已加载全部账号"
            @load="usersQuery.fetchNextPage()"
          />
        </section>
      </template>

      <!-- 页签二：治理审计只读分页列表 -->
      <AdminAuditTab v-else />
    </div>

    <!-- 添加账号弹窗 -->
    <Dialog v-model:open="createOpen">
      <DialogContent class="w-[min(94vw,480px)]">
        <div class="flex flex-col gap-3.5" data-create-user-dialog>
          <DialogHeader>
            <DialogTitle>添加平台账号</DialogTitle>
            <DialogDescription>
              使用唯一账号名和初始密码创建账号（无需邮箱）。新账号默认没有任何平台数据源权限。
            </DialogDescription>
          </DialogHeader>

          <NoticeBar v-if="createError" tone="danger">
            <p class="m-0">{{ createError }}</p>
          </NoticeBar>

          <form class="flex flex-col gap-3" novalidate @submit.prevent="submitCreateUser">
            <FormField label="姓名" for-id="new-user-name" :error="createFieldErrors.display_name">
              <Input
                id="new-user-name"
                v-model="createForm.display_name"
                name="display_name"
                placeholder="例如：陈晨（最多 20 个字）"
              />
            </FormField>

            <FormField
              label="唯一账号名"
              for-id="new-user-login"
              hint="以字母开头，3–20 位字母、数字或下划线"
              :error="createFieldErrors.login_name"
            >
              <Input
                id="new-user-login"
                v-model="createForm.login_name"
                name="login_name"
                placeholder="例如：chenchen"
                autocomplete="off"
              />
            </FormField>

            <FormField
              label="初始密码"
              for-id="new-user-pass"
              hint="至少 8 位，同时包含字母和数字"
              :error="createFieldErrors.password"
            >
              <Input
                id="new-user-pass"
                v-model="createForm.password"
                name="password"
                type="password"
                placeholder="设置初始密码"
                autocomplete="new-password"
              />
            </FormField>

            <FormField label="账号角色" for-id="new-user-role">
              <select
                id="new-user-role"
                v-model="createForm.role"
                name="role"
                class="h-9 rounded-md border border-input bg-card px-2.5 text-[13px]"
              >
                <option value="member">普通业务员</option>
                <option value="admin">平台管理员</option>
              </select>
            </FormField>

            <DialogFooter class="mt-1">
              <Button
                type="button"
                variant="outline"
                :disabled="createSubmitting"
                @click="createOpen = false"
              >
                取消
              </Button>
              <Button type="submit" :disabled="createSubmitting" data-submit-create-user>
                <LoaderCircle
                  v-if="createSubmitting"
                  :size="13"
                  class="animate-spin"
                  aria-hidden="true"
                />
                创建账号
              </Button>
            </DialogFooter>
          </form>
        </div>
      </DialogContent>
    </Dialog>

    <!-- 重置密码弹窗 -->
    <Dialog v-model:open="resetOpen">
      <DialogContent class="w-[min(94vw,440px)]">
        <div class="flex flex-col gap-3.5" data-reset-password-dialog>
          <DialogHeader>
            <DialogTitle>重置登录密码 · {{ resetTarget?.display_name ?? '' }}</DialogTitle>
            <DialogDescription>
              重置密码后，该账号现有的全部登录会话将立即失效，须使用新密码重新登录。
            </DialogDescription>
          </DialogHeader>

          <NoticeBar v-if="resetError" tone="danger">
            <p class="m-0">{{ resetError }}</p>
          </NoticeBar>

          <form class="flex flex-col gap-3" @submit.prevent="submitResetPassword">
            <FormField label="新密码" for-id="reset-pass" hint="至少 8 位，同时包含字母和数字">
              <Input
                id="reset-pass"
                v-model="resetPassword"
                type="password"
                placeholder="输入新密码"
                autocomplete="new-password"
              />
            </FormField>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                :disabled="resetSubmitting"
                @click="resetOpen = false"
              >
                取消
              </Button>
              <Button type="submit" :disabled="resetSubmitting" data-submit-reset-password>
                确认重置
              </Button>
            </DialogFooter>
          </form>
        </div>
      </DialogContent>
    </Dialog>

    <!-- 停用账号二次确认弹窗 -->
    <ConfirmDialog
      v-model:open="disableDialogOpen"
      tone="danger"
      :title="`停用账号「${disableTarget?.display_name ?? ''}」？`"
      description="停用仅阻止登录，不会删除资产，也不会自动撤销已有有效分享。"
      :impacts="disableImpacts"
      confirm-text="确认停用"
      :pending="disableSubmitting"
      @confirm="confirmDisableUser"
    >
      <NoticeBar v-if="disableError" tone="danger" data-disable-error>
        <p class="m-0">{{ disableError }}</p>
      </NoticeBar>
    </ConfirmDialog>

    <!-- 调整角色二次确认弹窗 -->
    <ConfirmDialog
      v-model:open="roleDialogOpen"
      :title="`调整「${roleTarget?.display_name ?? ''}」的角色？`"
      :description="
        roleTarget?.role === 'admin'
          ? '将把该账号降级为普通业务员；若为平台唯一启用的管理员则会被拒绝。'
          : '将授予该账号平台管理员身份，允许其访问数据源管理、用户治理与模型配置。'
      "
      :confirm-text="roleTarget?.role === 'admin' ? '改为普通业务员' : '授予管理员'"
      :pending="roleSubmitting"
      @confirm="confirmRoleChange"
    >
      <NoticeBar v-if="roleError" tone="danger">
        <p class="m-0">{{ roleError }}</p>
      </NoticeBar>
    </ConfirmDialog>

    <!-- 一键资产交接弹窗 -->
    <HandoverDialog
      v-if="handoverTarget"
      v-model:open="handoverDialogOpen"
      :source-user="handoverTarget"
      @completed="refreshAll"
    />
  </div>
</template>
