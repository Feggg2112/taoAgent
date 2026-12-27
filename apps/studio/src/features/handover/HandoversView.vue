<script setup lang="ts">
/**
 * 账号详情、停用账号分享管理与资产交接记录页（P-26 / P-27）。
 *
 * - 兼容 `admin-user-detail`（P-26 详情与直接撤销分享 + 弹窗式一键交接）与
 *   `admin-user-handover`（P-27 嵌入式一键交接主操作区）两条路由；
 * - 完整展示 `GET /api/v1/admin/users/{id}/handovers` 的转出/转入历史记录
 *   （含看板、个人文件、来源名称清单与会话数量，方便选错接收人时人工核对）。
 */
import { Button } from '@agent-studio/ui'
import { useQuery } from '@tanstack/vue-query'
import {
  ArrowDownLeft,
  ArrowLeft,
  ArrowRightLeft,
  ArrowUpRight,
  Link2Off,
  RefreshCw,
} from '@lucide/vue'
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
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
import HandoverDialog from './HandoverDialog.vue'

type Schemas = components['schemas']

/** HandoversView 路由属性。 */
interface Props {
  /** 页面入口焦点：`detail` 为停用账号详情与记录，`handover` 为一键交接工作区。 @default 'detail' */
  mode?: 'detail' | 'handover'
}

const props = withDefaults(defineProps<Props>(), {
  mode: 'detail',
})

const route = useRoute()
const userId = computed(() => String(route.params.userId ?? ''))

/** 读取用户清单以定位当前账号摘要。 */
const usersQuery = useQuery(
  {
    queryKey: ['admin-users'],
    queryFn: ({ signal }) => call(api.GET('/api/v1/admin/users', { signal })),
  },
  queryClient,
)

const targetUser = computed<Schemas['AdminUserItem'] | null>(
  () => (usersQuery.data.value?.items ?? []).find((item) => item.id === userId.value) ?? null,
)

/** 读取目标账号名下仍处于有效/暂停/解绑状态的分享链接（P-26）。 */
const sharesQuery = useQuery(
  {
    queryKey: computed(() => ['admin-user-shares', userId.value]),
    enabled: computed(() => Boolean(userId.value)),
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/admin/users/{id}/shares', {
          params: { path: { id: userId.value } },
          signal,
        }),
      ),
  },
  queryClient,
)

/** 读取第一页资产交接记录（转出/转入，新的在前）。 */
const handoversQuery = useQuery(
  {
    queryKey: computed(() => ['admin-user-handovers', userId.value]),
    enabled: computed(() => Boolean(userId.value)),
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/admin/users/{id}/handovers', {
          params: { path: { id: userId.value } },
          signal,
        }),
      ),
  },
  queryClient,
)

/** 额外分页加载的更多交接记录。 */
const extraHandovers = ref<Schemas['HandoverRecord'][]>([])
const extraCursor = ref<string | null>(null)
const loadingMore = ref(false)
const loadMoreError = ref<unknown>(null)

watch(
  () => handoversQuery.data.value,
  (page) => {
    extraHandovers.value = []
    extraCursor.value = page?.next_cursor ?? null
    loadMoreError.value = null
  },
  { immediate: true },
)

const handoverRecords = computed<Schemas['HandoverRecord'][]>(() => [
  ...(handoversQuery.data.value?.items ?? []),
  ...extraHandovers.value,
])

const shares = computed<Schemas['AdminShareItem'][]>(() => sharesQuery.data.value?.items ?? [])

const handoverModalOpen = ref(false)
const revokingShare = ref<Schemas['AdminShareItem'] | null>(null)
const revokeDialogOpen = ref(false)
const revokePending = ref(false)
const shareError = ref('')

function formatDateTime(value: string | null): string {
  if (!value) return '无期限'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

function shareStateMeta(state: Schemas['AdminShareItem']['state']) {
  switch (state) {
    case 'ok':
      return { label: '有效', tone: 'ok' as const }
    case 'paused':
      return { label: '维护暂停', tone: 'warn' as const }
    case 'detached':
      return { label: '已解绑数据', tone: 'neutral' as const }
  }
}

async function loadMoreHandovers() {
  if (!extraCursor.value || loadingMore.value || !userId.value) return
  loadingMore.value = true
  loadMoreError.value = null
  try {
    const page = await call(
      api.GET('/api/v1/admin/users/{id}/handovers', {
        params: {
          path: { id: userId.value },
          query: { cursor: extraCursor.value },
        },
      }),
    )
    extraHandovers.value = [...extraHandovers.value, ...page.items]
    extraCursor.value = page.next_cursor ?? null
  } catch (error) {
    loadMoreError.value = error
  } finally {
    loadingMore.value = false
  }
}

function openRevokeConfirm(share: Schemas['AdminShareItem']) {
  revokingShare.value = share
  shareError.value = ''
  revokeDialogOpen.value = true
}

async function confirmRevokeShare() {
  if (!revokingShare.value || revokePending.value) return
  revokePending.value = true
  shareError.value = ''
  try {
    await call(
      api.POST('/api/v1/admin/shares/{share_id}/revoke', {
        params: { path: { share_id: revokingShare.value.share_id } },
      }),
    )
    revokeDialogOpen.value = false
    revokingShare.value = null
    showToast('已撤销该分享链接，链接将永久失效')
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['admin-user-shares', userId.value] }),
      queryClient.invalidateQueries({ queryKey: ['admin-users'] }),
    ])
  } catch (error) {
    shareError.value = isProblem(error) ? error.detail : '撤销分享失败，请重试'
  } finally {
    revokePending.value = false
  }
}

async function reloadAll() {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: ['admin-users'] }),
    queryClient.invalidateQueries({ queryKey: ['admin-user-shares', userId.value] }),
    queryClient.invalidateQueries({ queryKey: ['admin-user-handovers', userId.value] }),
  ])
}
</script>

<template>
  <div
    data-handovers-view
    class="flex min-h-0 flex-1 flex-col overflow-hidden px-5 pt-4 pb-5 max-[760px]:px-3"
  >
    <PageHeader
      :title="props.mode === 'handover' ? '一键资产交接' : '账号详情与资产交接'"
      :description="
        targetUser
          ? `${targetUser.display_name}（@${targetUser.login_name}）· 交接记录可逐项核对看板、个人文件、数据源与会话数量。`
          : '查看账号分享状态、执行一键资产交接并核对转出/转入清单。'
      "
    >
      <template #aside>
        <StatusBadge
          v-if="targetUser"
          :tone="targetUser.is_active ? 'ok' : 'danger'"
        >
          {{ targetUser.is_active ? '启用中' : '已停用' }}
        </StatusBadge>
      </template>
      <template #actions>
        <Button as-child size="sm" variant="outline">
          <RouterLink :to="{ name: 'admin-users' }">
            <ArrowLeft :size="14" aria-hidden="true" />
            返回用户列表
          </RouterLink>
        </Button>
        <Button type="button" size="sm" variant="outline" @click="reloadAll()">
          <RefreshCw :size="14" aria-hidden="true" />
          刷新
        </Button>
        <Button
          v-if="props.mode === 'detail' && targetUser"
          type="button"
          size="sm"
          data-open-handover-modal-btn
          @click="handoverModalOpen = true"
        >
          <ArrowRightLeft :size="14" aria-hidden="true" />
          一键资产交接
        </Button>
      </template>
    </PageHeader>

    <div class="scroll-area flex flex-1 flex-col gap-4 pr-0.5">
      <SkeletonBlock
        v-if="usersQuery.isPending.value"
        :lines="4"
        :line-height="40"
        label="正在加载账号信息"
      />

      <ErrorState
        v-else-if="usersQuery.isError.value"
        :error="usersQuery.error.value"
        @retry="usersQuery.refetch()"
      />

      <EmptyState
        v-else-if="!targetUser"
        title="未找到该账号"
        description="该账号不存在或当前无权查看，请返回用户列表确认。"
      />

      <template v-else>
        <!-- P-27 独立路由下直接展示嵌入式一键交接工作区 -->
        <HandoverDialog
          v-if="props.mode === 'handover'"
          :source-user="targetUser"
          :inline="true"
          @completed="reloadAll()"
        />

        <!-- P-26 名下分享链接（账号已停用时开放管理员直接撤销，不授予查看个人文件内容权限） -->
        <section
          data-user-shares-section
          class="flex flex-col gap-3 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)]"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 class="m-0 text-[15px] font-bold text-foreground">
                名下有效 / 暂停分享链接（{{ shares.length }}）
              </h2>
              <p class="m-0 mt-0.5 text-[12px] text-muted-foreground">
                {{
                  targetUser.is_active
                    ? '账号启用期间仅展示汇总元数据；停用后管理员可在交接前直接撤销分享，且严禁查看他人个人文件内容。'
                    : '账号已停用，可直接撤销其名下分享链接（撤销即永久失效，后续交接不复活）；本操作不授予查看个人文件内容权限。'
                }}
              </p>
            </div>
          </div>

          <NoticeBar v-if="shareError" tone="danger">
            <p class="m-0">{{ shareError }}</p>
          </NoticeBar>

          <SkeletonBlock
            v-if="sharesQuery.isPending.value"
            :lines="2"
            :line-height="32"
            label="正在加载名下分享"
          />

          <ErrorState
            v-else-if="sharesQuery.isError.value"
            compact
            :error="sharesQuery.error.value"
            @retry="sharesQuery.refetch()"
          />

          <p
            v-else-if="!shares.length"
            class="m-0 text-[12.5px] text-muted-foreground"
          >
            该账号名下当前没有未失效的分享链接。
          </p>

          <div v-else class="flex flex-col gap-2">
            <div
              v-for="share in shares"
              :key="share.share_id"
              :data-detail-share-row="share.share_id"
              class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-secondary/40 px-3 py-2.5 text-[12.5px]"
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-semibold text-foreground">{{ share.board_title }}</span>
                <StatusBadge :tone="shareStateMeta(share.state).tone">
                  {{ shareStateMeta(share.state).label }}
                </StatusBadge>
                <span class="text-[11.5px] text-muted-foreground">
                  到期：{{ formatDateTime(share.expires_at) }}
                </span>
              </div>
              <Button
                v-if="!targetUser.is_active"
                type="button"
                size="sm"
                variant="destructive"
                :data-detail-revoke-share="share.share_id"
                @click="openRevokeConfirm(share)"
              >
                <Link2Off :size="13" aria-hidden="true" />
                直接撤销分享
              </Button>
            </div>
          </div>
        </section>

        <!-- 转出 / 转入交接记录清单（GET /api/v1/admin/users/{id}/handovers） -->
        <section
          data-handover-records-section
          class="flex flex-col gap-3 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)]"
        >
          <div>
            <h2 class="m-0 text-[15px] font-bold text-foreground">
              资产交接记录（{{ handoverRecords.length }}）
            </h2>
            <p class="m-0 mt-0.5 text-[12px] text-muted-foreground">
              列出该账号全部成功的转出与转入明细，含看板、个人文件、数据源名称及会话数量，方便选错接收人时逐项核对。
            </p>
          </div>

          <SkeletonBlock
            v-if="handoversQuery.isPending.value"
            :lines="3"
            :line-height="44"
            label="正在加载交接记录"
          />

          <ErrorState
            v-else-if="handoversQuery.isError.value"
            compact
            :error="handoversQuery.error.value"
            @retry="handoversQuery.refetch()"
          />

          <EmptyState
            v-else-if="!handoverRecords.length"
            title="暂无资产交接记录"
            description="该账号目前没有成功转出或转入记录；失败回退记录可在「用户与权限 → 治理审计日志」中查看。"
            :icon="ArrowRightLeft"
          />

          <div v-else class="flex flex-col gap-3">
            <article
              v-for="record in handoverRecords"
              :key="record.handover_id"
              :data-handover-record="record.handover_id"
              class="flex flex-col gap-2.5 rounded-xl border border-border bg-secondary/30 p-3.5 text-[12.5px]"
            >
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="flex flex-wrap items-center gap-2">
                  <StatusBadge
                    :tone="record.direction === 'out' ? 'warn' : 'ok'"
                    :icon="record.direction === 'out' ? ArrowUpRight : ArrowDownLeft"
                  >
                    {{ record.direction === 'out' ? '转出' : '转入' }}
                  </StatusBadge>
                  <span class="font-semibold text-foreground">
                    {{ record.from.name }} → {{ record.to.name }}
                  </span>
                  <StatusBadge v-if="record.with_admin" tone="primary">
                    含管理员身份
                  </StatusBadge>
                </div>
                <div class="flex flex-wrap items-center gap-2 text-[11.5px] text-muted-foreground">
                  <span class="font-mono">{{ record.handover_id }}</span>
                  <span>·</span>
                  <span>操作人：{{ record.requested_by.name }}</span>
                  <span>·</span>
                  <span>{{ formatDateTime(record.created_at) }}</span>
                </div>
              </div>

              <!-- 详细清单：看板、个人文件、数据源名称与会话数 -->
              <div class="grid grid-cols-2 gap-2.5 max-[760px]:grid-cols-1">
                <div class="rounded-lg border border-border bg-card p-2.5">
                  <div class="mb-1 text-[11.5px] font-semibold text-muted-foreground">
                    看板清单（{{ record.items.boards.length }}）
                  </div>
                  <p v-if="!record.items.boards.length" class="m-0 text-[12px] text-muted-foreground">
                    无
                  </p>
                  <ul v-else class="m-0 flex list-disc flex-col gap-0.5 pl-4 text-[12px]">
                    <li v-for="board in record.items.boards" :key="board.id">
                      {{ board.name ?? board.id }}
                      <span class="font-mono text-[11px] text-muted-foreground">({{ board.id }})</span>
                    </li>
                  </ul>
                </div>

                <div class="rounded-lg border border-border bg-card p-2.5">
                  <div class="mb-1 text-[11.5px] font-semibold text-muted-foreground">
                    个人文件清单（{{ record.items.personal_files.length }}）
                  </div>
                  <p
                    v-if="!record.items.personal_files.length"
                    class="m-0 text-[12px] text-muted-foreground"
                  >
                    无
                  </p>
                  <ul v-else class="m-0 flex list-disc flex-col gap-0.5 pl-4 text-[12px]">
                    <li v-for="file in record.items.personal_files" :key="file.id">
                      {{ file.name ?? file.id }}
                      <span class="font-mono text-[11px] text-muted-foreground">({{ file.id }})</span>
                    </li>
                  </ul>
                </div>

                <div class="rounded-lg border border-border bg-card p-2.5">
                  <div class="mb-1 text-[11.5px] font-semibold text-muted-foreground">
                    转交数据源授权（{{ record.items.sources.length }}）
                  </div>
                  <p v-if="!record.items.sources.length" class="m-0 text-[12px] text-muted-foreground">
                    无
                  </p>
                  <ul v-else class="m-0 flex list-disc flex-col gap-0.5 pl-4 text-[12px]">
                    <li v-for="src in record.items.sources" :key="src.id">
                      {{ src.name ?? src.id }}
                      <span class="font-mono text-[11px] text-muted-foreground">({{ src.id }})</span>
                    </li>
                  </ul>
                </div>

                <div class="rounded-lg border border-border bg-card p-2.5">
                  <div class="mb-1 text-[11.5px] font-semibold text-muted-foreground">
                    转交会话数量
                  </div>
                  <div class="text-[16px] font-bold text-foreground">
                    {{ record.items.conversations }} 个会话
                  </div>
                </div>
              </div>
            </article>

            <LoadMore
              :has-more="Boolean(extraCursor)"
              :loading="loadingMore"
              :error="loadMoreError"
              @more="loadMoreHandovers"
            />
          </div>
        </section>

        <!-- 弹窗式交接入口（detail 模式） -->
        <HandoverDialog
          v-if="props.mode === 'detail'"
          v-model:open="handoverModalOpen"
          :source-user="targetUser"
          @completed="reloadAll()"
        />
      </template>
    </div>

    <ConfirmDialog
      v-model:open="revokeDialogOpen"
      title="直接撤销这条分享链接？"
      :description="
        revokingShare
          ? `撤销「${revokingShare.board_title}」的只读分享后，原链接将永久失效且后续交接也不会恢复。`
          : ''
      "
      :impacts="[
        '访客立即无法再通过原链接访问',
        '该操作不会暴露原账号个人文件的任何内容',
        '操作将写入治理审计日志',
      ]"
      confirm-text="确认撤销"
      tone="danger"
      :pending="revokePending"
      @confirm="confirmRevokeShare"
    />
  </div>
</template>
