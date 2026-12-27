<script setup lang="ts">
/**
 * 管理员数据源配置台（P-23）：
 * 并行加载来源详情（含 `ETag` 修订号）、表与字段（兼容可选 `ETag`）、表间关系与平台用户清单，
 * 以四个页签分别承担「表与字段」「业务标识与关系」「授权与开放范围」「连接与设置」。
 */
import { Button } from '@agent-studio/ui'
import { useQuery } from '@tanstack/vue-query'
import {
  ArrowLeft,
  Bot,
  GitBranch,
  RefreshCw,
  Settings2,
  ShieldCheck,
  Table2,
  X,
} from '@lucide/vue'
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, call, callWithRevision } from '@/api/client'
import { toProblem } from '@/api/problem'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import ChatRail from '@/features/chat/ChatRail.vue'
import { sourceKindLabel, sourceStatusMeta } from '@/features/sources/format'
import AdminAccessPolicyTab from './AdminAccessPolicyTab.vue'
import AdminRelationsTab from './AdminRelationsTab.vue'
import AdminSettingsTab from './AdminSettingsTab.vue'
import AdminTablesTab from './AdminTablesTab.vue'

type Schemas = components['schemas']
type ConsoleTab = 'tables' | 'relations' | 'policy' | 'settings'

const route = useRoute()

const sourceId = computed(() => String(route.params.sourceId ?? ''))
const activeTab = ref<ConsoleTab>('tables')
const assistantOpen = ref(false)
const revisionConflictNotice = ref(false)
/** 从写接口响应头即时同步的最新 ETag，刷新前避免重复冲突。 */
const latestRevisionOverride = ref<string | null>(null)

/** 读取来源详情及强制乐观锁 ETag。 */
const sourceQuery = useQuery(
  {
    queryKey: computed(() => ['admin-source-detail', sourceId.value]),
    enabled: computed(() => Boolean(sourceId.value)),
    queryFn: async ({ signal }) => {
      const result = await callWithRevision(
        api.GET('/api/v1/admin/sources/{id}', {
          params: { path: { id: sourceId.value } },
          signal,
        }),
      )
      latestRevisionOverride.value = null
      return result
    },
  },
  queryClient,
)

/** 读取表与字段列表，顺带捕获响应头中的 ETag（若服务端或模拟层未附带也不阻塞）。 */
const tablesQuery = useQuery(
  {
    queryKey: computed(() => ['admin-source-tables', sourceId.value]),
    enabled: computed(() => Boolean(sourceId.value)),
    queryFn: async ({ signal }) => {
      try {
        const { data, response } = await api.GET('/api/v1/admin/sources/{id}/tables', {
          params: { path: { id: sourceId.value } },
          signal,
        })
        return {
          items: (data as Schemas['Page_AdminTableDetail_']).items,
          revision: response.headers.get('ETag'),
        }
      } catch (error) {
        throw toProblem(error)
      }
    },
  },
  queryClient,
)

/** 读取全部表间关系。 */
const relationsQuery = useQuery(
  {
    queryKey: computed(() => ['admin-source-relations', sourceId.value]),
    enabled: computed(() => Boolean(sourceId.value)),
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/admin/sources/{id}/relations', {
          params: { path: { id: sourceId.value } },
          signal,
        }),
      ),
  },
  queryClient,
)

/** 读取平台全部用户清单供「授权与开放范围」勾选。 */
const usersQuery = useQuery(
  {
    queryKey: ['admin-users-for-policy'],
    queryFn: ({ signal }) => call(api.GET('/api/v1/admin/users', { signal })),
  },
  queryClient,
)

/** 按需获取本人在该数据源的数据源助手会话（首次打开时由后端自动创建）。 */
const adminConversationQuery = useQuery(
  {
    queryKey: computed(() => ['admin-source-conversation', sourceId.value]),
    enabled: computed(() => assistantOpen.value && Boolean(sourceId.value)),
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/admin/sources/{id}/conversation', {
          params: { path: { id: sourceId.value } },
          signal,
        }),
      ),
  },
  queryClient,
)

const adminConversation = computed(() => adminConversationQuery.data.value ?? null)

const source = computed(() => sourceQuery.data.value?.data ?? null)
const revision = computed(
  () =>
    latestRevisionOverride.value ??
    sourceQuery.data.value?.revision ??
    tablesQuery.data.value?.revision ??
    '"1"',
)
const tables = computed<Schemas['AdminTableDetail'][]>(() => tablesQuery.data.value?.items ?? [])
const relations = computed<Schemas['RelationDetail'][]>(() => relationsQuery.data.value?.items ?? [])
const users = computed<Schemas['AdminUserItem'][]>(() => usersQuery.data.value?.items ?? [])

const loadingInitial = computed(
  () => sourceQuery.isPending.value || tablesQuery.isPending.value || relationsQuery.isPending.value,
)
const fatalError = computed(
  () => sourceQuery.error.value ?? tablesQuery.error.value ?? relationsQuery.error.value ?? null,
)

const TABS: readonly { id: ConsoleTab; label: string; icon: typeof Table2 }[] = [
  { id: 'tables', label: '表与字段', icon: Table2 },
  { id: 'relations', label: '业务标识与关系', icon: GitBranch },
  { id: 'policy', label: '授权与开放范围', icon: ShieldCheck },
  { id: 'settings', label: '连接与设置', icon: Settings2 },
]

async function reloadAll(nextRevision?: string) {
  if (nextRevision) latestRevisionOverride.value = nextRevision
  revisionConflictNotice.value = false
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: ['admin-source-detail', sourceId.value] }),
    queryClient.invalidateQueries({ queryKey: ['admin-source-tables', sourceId.value] }),
    queryClient.invalidateQueries({ queryKey: ['admin-source-relations', sourceId.value] }),
    queryClient.invalidateQueries({ queryKey: ['admin-users-for-policy'] }),
  ])
}

async function handleConflict() {
  revisionConflictNotice.value = true
  await reloadAll()
}
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col overflow-hidden px-5 pt-4 pb-5 max-[760px]:px-3">
    <!-- 顶部配置台标题条 -->
    <header class="mb-3 flex shrink-0 flex-wrap items-center justify-between gap-3">
      <div class="flex min-w-0 flex-wrap items-center gap-2.5">
        <Button as-child variant="outline" size="sm">
          <RouterLink :to="{ name: 'admin-sources' }">
            <ArrowLeft :size="14" aria-hidden="true" />
            返回列表
          </RouterLink>
        </Button>
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <h1 class="m-0 truncate text-[19px] leading-[1.3] font-[740] tracking-[-0.02em]">
              {{ source?.name ?? '数据源配置台' }}
            </h1>
            <StatusBadge v-if="source" tone="neutral">
              {{ sourceKindLabel(source.kind) }}
            </StatusBadge>
            <StatusBadge v-if="source" :tone="sourceStatusMeta(source.status).tone">
              {{ sourceStatusMeta(source.status).label }}
            </StatusBadge>
          </div>
        </div>
      </div>

      <div class="flex items-center gap-2">
        <Button
          type="button"
          :variant="assistantOpen ? 'default' : 'outline'"
          size="sm"
          data-toggle-source-assistant
          @click="assistantOpen = !assistantOpen"
        >
          <Bot :size="14" aria-hidden="true" />
          数据源助手
        </Button>
        <Button type="button" variant="outline" size="sm" @click="reloadAll()">
          <RefreshCw :size="14" aria-hidden="true" />
          刷新配置
        </Button>
      </div>
    </header>

    <!-- 四页签切换栏 -->
    <div
      role="tablist"
      aria-label="数据源配置台页签"
      class="mb-3 flex shrink-0 flex-wrap gap-1.5 rounded-2xl border border-border bg-card p-1.5 shadow-[var(--as-shadow-card)]"
    >
      <button
        v-for="tab in TABS"
        :key="tab.id"
        type="button"
        role="tab"
        :data-console-tab="tab.id"
        :aria-selected="activeTab === tab.id"
        class="inline-flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-[13px] font-semibold transition-colors"
        :class="
          activeTab === tab.id
            ? 'bg-accent text-primary'
            : 'text-muted-foreground hover:bg-secondary hover:text-foreground'
        "
        @click="activeTab = tab.id"
      >
        <component :is="tab.icon" :size="14" aria-hidden="true" />
        {{ tab.label }}
      </button>
    </div>

    <NoticeBar
      v-if="revisionConflictNotice"
      class="mb-3 shrink-0"
      tone="warn"
      title="配置修订号已更新"
    >
      该数据源刚被其他操作修改，页面已自动加载最新状态，请核对后重新提交。
    </NoticeBar>

    <SkeletonBlock
      v-if="loadingInitial"
      :lines="6"
      :line-height="42"
      label="正在加载数据源配置台"
    />

    <ErrorState
      v-else-if="fatalError"
      :error="fatalError"
      @retry="reloadAll()"
    />

    <div v-else-if="source" class="flex min-h-0 flex-1 gap-3 overflow-hidden">
      <div class="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <AdminTablesTab
          v-if="activeTab === 'tables'"
          :source-id="source.id"
          :tables="tables"
          @updated="reloadAll()"
        />

        <AdminRelationsTab
          v-else-if="activeTab === 'relations'"
          :source-id="source.id"
          :tables="tables"
          :relations="relations"
          @updated="reloadAll()"
        />

        <AdminAccessPolicyTab
          v-else-if="activeTab === 'policy'"
          :source="source"
          :revision="revision"
          :tables="tables"
          :users="users"
          @applied="reloadAll($event)"
          @conflict="handleConflict"
        />

        <AdminSettingsTab
          v-else
          :source="source"
          :revision="revision"
          @updated="reloadAll()"
          @conflict="handleConflict"
        />
      </div>

      <!-- 右侧数据源助手侧栏 -->
      <aside
        v-if="assistantOpen"
        data-source-assistant-panel
        class="flex min-h-0 w-[360px] shrink-0 flex-col overflow-hidden rounded-2xl border border-border bg-card shadow-[var(--as-shadow-card)] max-[1080px]:fixed max-[1080px]:inset-y-14 max-[1080px]:right-3 max-[1080px]:z-40 max-[1080px]:w-[min(92vw,380px)]"
      >
        <div class="flex shrink-0 items-center justify-between border-b border-border px-3 py-2">
          <span class="text-[12.5px] font-semibold text-foreground">数据源助手</span>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            class="size-6"
            aria-label="收起数据源助手"
            @click="assistantOpen = false"
          >
            <X :size="14" aria-hidden="true" />
          </Button>
        </div>

        <div v-if="adminConversationQuery.isPending.value" class="p-3">
          <SkeletonBlock :lines="4" :line-height="36" label="正在连接数据源助手" />
        </div>
        <div v-else-if="adminConversationQuery.error.value" class="p-3">
          <ErrorState
            compact
            :error="adminConversationQuery.error.value"
            @retry="adminConversationQuery.refetch()"
          />
        </div>
        <ChatRail
          v-else-if="adminConversation"
          :conversation-id="adminConversation.id"
          mode="admin"
          :source-id="source.id"
          :source-name="source.name"
          @open-policy="activeTab = 'policy'"
        />
      </aside>
    </div>
  </div>
</template>
