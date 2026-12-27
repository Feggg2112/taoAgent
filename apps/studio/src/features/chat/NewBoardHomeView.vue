<script setup lang="ts">
/**
 * 新建看板首页（P-03）。
 *
 * 严格遵循「斜纹聚拢极简首页」与单源互斥首发规则：
 * - 进入首页或切换来源、输入空白都不创建看板；
 * - 只有选定单个数据源并发送首条非空消息时，才调用 `POST /api/v1/boards` 一次性创建看板、草稿、会话与任务；
 * - 防重复点击并在失败重试时沿用同一个 `client_message_id`；
 * - 助手离线或无可用模型时给出清晰提示，但不阻塞用户前往「我的看板」查看已有页面。
 */
import { Button } from '@agent-studio/ui'
import { useQuery } from '@tanstack/vue-query'
import {
  Database,
  FileSpreadsheet,
  FolderOpen,
  LayoutDashboard,
  Plus,
  RotateCw,
  X,
} from '@lucide/vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, call } from '@/api/client'
import { createIdempotencyKey } from '@/api/idempotency'
import { isProblem } from '@/api/problem'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import BrandMark from '@/components/BrandMark.vue'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useStripeField } from '@/composables/stripe-field'
import { useSystemStatus } from '@/composables/system-status'
import { showToast } from '@/composables/toast'
import ModelComposer from './ModelComposer.vue'
import type { ReasoningEffort } from './types'

type Schemas = components['schemas']

const router = useRouter()
const { assistantIssue } = useSystemStatus()

const canvasRef = ref<HTMLCanvasElement | null>(null)
const calmAreaRef = ref<HTMLElement | null>(null)
const menuWrapperRef = ref<HTMLElement | null>(null)
const composerRef = ref<InstanceType<typeof ModelComposer> | null>(null)

const stripeField = useStripeField(canvasRef, calmAreaRef)

/** 读取当前用户已授权的平台数据源与个人文件。 */
const sourcesQuery = useQuery(
  {
    queryKey: ['sources'],
    queryFn: ({ signal }) => call(api.GET('/api/v1/sources', { signal })),
  },
  queryClient,
)

/** 读取当前全平台已启用模型列表。 */
const modelsQuery = useQuery(
  {
    queryKey: ['models'],
    queryFn: ({ signal }) => call(api.GET('/api/v1/models', { signal })),
  },
  queryClient,
)

const sources = computed<Schemas['CatalogSourceItem'][]>(() => sourcesQuery.data.value?.items ?? [])
const platformSources = computed(() => sources.value.filter((item) => item.scope === 'platform'))
const personalSources = computed(() => sources.value.filter((item) => item.scope === 'personal'))
const models = computed<Schemas['ModelOption'][]>(() => modelsQuery.data.value?.items ?? [])

const selectedSourceId = ref<string | null>(null)
const sourceMenuOpen = ref(false)
const sourceHint = ref('')
const promptText = ref('')
const selectedModelId = ref<string | null>(null)
const selectedReasoningEffort = ref<ReasoningEffort | null>(null)
const inputFocused = ref(false)
const submitting = ref(false)
const submitError = ref<unknown>(null)

/**
 * 首发幂等缓存：
 * 当同一来源、同一正文、同一模型设置的 `POST /api/v1/boards` 请求失败（断网/超时/503 等）时，
 * 重试沿用同一个 `client_message_id`，防止服务端重复创建多个看板。
 */
const pendingFirstSend = ref<{ signature: string; clientMessageId: string } | null>(null)

const selectedSource = computed(
  () => sources.value.find((item) => item.id === selectedSourceId.value) ?? null,
)

/** 是否有任何可用数据源（区分「新注册无源空态」）。 */
const hasAnySource = computed(() => sources.value.length > 0)

/** 用户开始输入或聚焦时让斜纹背景与标题温和退让。 */
const isQuiet = computed(() => inputFocused.value || promptText.value.trim().length > 0)

watch(
  isQuiet,
  (quiet) => {
    stripeField.quiet(quiet ? 1 : 0)
  },
  { immediate: true },
)

const sourceKindLabel = (kind: Schemas['CatalogSourceItem']['kind']): string => {
  switch (kind) {
    case 'postgresql':
      return 'PostgreSQL'
    case 'mysql':
      return 'MySQL'
    case 'sqlserver':
      return 'SQL Server'
    case 'doris':
      return 'Apache Doris'
    case 'excel':
      return 'Excel'
    case 'csv':
      return 'CSV'
  }
}

function selectSource(item: Schemas['CatalogSourceItem']) {
  if (item.status === 'maintenance') {
    sourceHint.value = `「${item.name}」正在维护，维护结束后再发起分析`
    return
  }
  selectedSourceId.value = item.id
  sourceMenuOpen.value = false
  sourceHint.value = ''
  submitError.value = null
  composerRef.value?.focus()
}

function clearSelectedSource() {
  selectedSourceId.value = null
  sourceHint.value = ''
  submitError.value = null
}

function toggleSourceMenu() {
  if (selectedSource.value || submitting.value) return
  sourceMenuOpen.value = !sourceMenuOpen.value
}

function buildSendSignature(text: string): string {
  return JSON.stringify({
    source_id: selectedSourceId.value,
    text,
    model_id: selectedModelId.value,
    reasoning_effort: selectedReasoningEffort.value,
  })
}

function resolveClientMessageId(text: string): string {
  const signature = buildSendSignature(text)
  if (pendingFirstSend.value && pendingFirstSend.value.signature === signature) {
    return pendingFirstSend.value.clientMessageId
  }
  const clientMessageId = createIdempotencyKey()
  pendingFirstSend.value = { signature, clientMessageId }
  return clientMessageId
}

async function submitFirstMessage(rawText?: string) {
  if (submitting.value) return
  const text = (rawText ?? promptText.value).trim()
  if (!text) return

  if (!hasAnySource.value) {
    sourceHint.value = '当前没有可用数据源，请先上传个人文件或联系管理员授权平台来源'
    return
  }

  // 未选数据源直接点发送：弹出数据源菜单，绝不发起 POST /boards 创建空看板
  if (!selectedSource.value) {
    sourceMenuOpen.value = true
    sourceHint.value = '请先选择一个单一数据源，再发送分析问题'
    return
  }

  if (selectedSource.value.status === 'maintenance') {
    sourceHint.value = `「${selectedSource.value.name}」正在维护中，请更换来源或稍后再试`
    return
  }

  const clientMessageId = resolveClientMessageId(text)
  submitting.value = true
  submitError.value = null
  sourceHint.value = ''

  try {
    const created = await call(
      api.POST('/api/v1/boards', {
        body: {
          source_id: selectedSource.value.id,
          client_message_id: clientMessageId,
          text,
          model_id: selectedModelId.value ?? null,
          reasoning_effort: selectedReasoningEffort.value ?? null,
        },
      }),
    )
    pendingFirstSend.value = null
    promptText.value = ''
    await queryClient.invalidateQueries({ queryKey: ['boards'] })
    showToast('已创建看板与分析任务')
    await router.push({
      name: 'board-editor',
      params: { boardId: created.board_id },
      query: { conversationId: created.conversation_id },
    })
  } catch (error) {
    // 保留原文与 pendingFirstSend，支持用户点击重试时沿用同一个 client_message_id
    submitError.value = error
  } finally {
    submitting.value = false
  }
}

function handleDocumentPointerDown(event: MouseEvent) {
  if (!sourceMenuOpen.value) return
  const target = event.target as Node | null
  if (target && menuWrapperRef.value?.contains(target)) return
  sourceMenuOpen.value = false
}

function handlePointerMove(event: MouseEvent) {
  stripeField.point(event.clientX, event.clientY)
}

onMounted(() => {
  // 使用 mousedown 而非 click，避免点击发送按钮触发自动弹出菜单时被同一次冒泡关闭
  document.addEventListener('mousedown', handleDocumentPointerDown)
})

onBeforeUnmount(() => {
  document.removeEventListener('mousedown', handleDocumentPointerDown)
})

const submitErrorDetail = computed(() => {
  if (!submitError.value) return ''
  if (isProblem(submitError.value)) return submitError.value.detail
  return '发起分析失败，请稍后重试'
})

const showNoModelNotice = computed(
  () =>
    assistantIssue.value === 'model' ||
    (!modelsQuery.isPending.value && !modelsQuery.isError.value && models.value.length === 0),
)
</script>

<template>
  <div
    data-new-board-home
    class="stage-wash relative flex min-h-0 flex-1 flex-col overflow-hidden"
    @mousemove="handlePointerMove"
    @mouseleave="stripeField.leave()"
  >
    <canvas
      ref="canvasRef"
      aria-hidden="true"
      class="pointer-events-none absolute inset-0 size-full"
    />

    <!-- 顶部状态提醒（不阻塞查看已有看板） -->
    <div class="relative z-10 mx-auto flex w-full max-w-[840px] shrink-0 flex-col gap-2 px-5 pt-4">
      <NoticeBar
        v-if="assistantIssue === 'worker'"
        data-worker-offline-notice
        tone="warn"
        title="助手服务暂未运行"
      >
        <p class="m-0">
          新发起的分析任务会先排队，恢复后自动继续；已保存的看板和分享不受影响。
        </p>
        <template #actions>
          <Button as-child size="sm" variant="outline">
            <RouterLink :to="{ name: 'boards' }">
              <LayoutDashboard :size="13" aria-hidden="true" />
              查看我的看板
            </RouterLink>
          </Button>
        </template>
      </NoticeBar>

      <NoticeBar
        v-if="showNoModelNotice"
        data-no-model-notice
        tone="warn"
        title="当前没有可用的 AI 模型"
      >
        <p class="m-0">
          请联系管理员在「AI 配置」中检测并启用模型；你仍可随时查看已有看板或管理个人文件。
        </p>
        <template #actions>
          <Button as-child size="sm" variant="outline">
            <RouterLink :to="{ name: 'boards' }">
              <LayoutDashboard :size="13" aria-hidden="true" />
              我的看板
            </RouterLink>
          </Button>
        </template>
      </NoticeBar>
    </div>

    <!-- 中央舞台 + 底部锚定统一提问框 -->
    <div
      class="scroll-area relative z-10 mx-auto flex w-full max-w-[860px] flex-1 flex-col items-center justify-between px-5 pt-6 pb-8 max-[760px]:px-3.5 max-[760px]:pb-5"
    >
      <div
        ref="calmAreaRef"
        class="my-auto flex flex-col items-center text-center transition-all duration-300"
        :class="isQuiet ? 'scale-[0.94] opacity-75' : 'opacity-100'"
      >
        <div
          class="as-brand-hover mb-4 grid size-[84px] place-items-center rounded-[24px] border border-border/80 bg-card/85 shadow-[var(--as-shadow-panel)] backdrop-blur-sm max-[760px]:size-[64px]"
        >
          <BrandMark :size="54" />
        </div>
        <p class="m-0 text-[13px] font-medium tracking-[0.04em] text-muted-foreground">
          Tao Agent · 真实取数与独立核对
        </p>
        <h1
          class="m-0 mt-1.5 text-[30px] leading-[1.22] font-[760] tracking-[-0.03em] text-foreground max-[760px]:text-[24px]"
          style="font-family: var(--font-display)"
        >
          今天想分析什么？
        </h1>
        <p class="m-0 mt-2 max-w-[500px] text-[13px] leading-[1.6] text-muted-foreground">
          选定一个平台数据源或个人文件，输入你的问题。支持一次提出多个问题与各自时段，助手会先澄清口径再执行核对。
        </p>
      </div>

      <!-- 底部提问容器 -->
      <div class="mt-6 flex w-full max-w-[820px] shrink-0 flex-col gap-2.5">
        <ErrorState
          v-if="sourcesQuery.isError.value"
          compact
          :error="sourcesQuery.error.value"
          :retrying="sourcesQuery.isRefetching.value"
          @retry="sourcesQuery.refetch()"
        />

        <!-- 新注册无数据源空态 -->
        <NoticeBar
          v-else-if="!sourcesQuery.isPending.value && !hasAnySource"
          data-empty-sources-notice
          tone="info"
          title="还没有可用的数据源"
        >
          <p class="m-0">
            你可以联系管理员为你授权平台数据源，或前往「个人文件」上传自己的 Excel / CSV 文件开始分析。
          </p>
          <template #actions>
            <Button as-child size="sm" variant="outline">
              <RouterLink :to="{ name: 'files' }">
                <FolderOpen :size="13" aria-hidden="true" />
                上传个人文件
              </RouterLink>
            </Button>
          </template>
        </NoticeBar>

        <NoticeBar v-if="sourceHint" data-source-hint tone="warn">
          <p class="m-0">{{ sourceHint }}</p>
        </NoticeBar>

        <NoticeBar
          v-if="submitError"
          data-first-send-error
          tone="danger"
          title="发起分析失败"
        >
          <p class="m-0">{{ submitErrorDetail }}</p>
          <template #actions>
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-retry-first-send
              :disabled="submitting"
              @click="submitFirstMessage()"
            >
              <RotateCw :size="13" aria-hidden="true" />
              重试发送
            </Button>
          </template>
        </NoticeBar>

        <ModelComposer
          ref="composerRef"
          v-model="promptText"
          v-model:model-id="selectedModelId"
          v-model:reasoning-effort="selectedReasoningEffort"
          :models="models"
          :disabled="!hasAnySource && !sourcesQuery.isPending.value"
          :sending="submitting"
          :auto-focus="true"
          placeholder="例如：本月各区销售额是多少，上上月退订单多少？"
          submit-label="开始分析"
          @submit="submitFirstMessage"
          @focus="inputFocused = true"
          @blur="inputFocused = false"
        >
          <template #prefix>
            <div ref="menuWrapperRef" class="relative flex items-center gap-1.5">
              <!-- 单源互斥 `+` 按钮：已选来源后禁用，移除胶囊即恢复 -->
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-source-menu-trigger
                :disabled="Boolean(selectedSource) || submitting || !hasAnySource"
                :title="selectedSource ? '一次分析只能绑定一个数据源，移除当前来源后可重选' : '选择数据源'"
                class="h-7 gap-1 rounded-lg px-2 text-[12px]"
                @click.stop="toggleSourceMenu"
              >
                <Plus :size="14" aria-hidden="true" />
                <span v-if="!selectedSource">数据源</span>
              </Button>

              <!-- 已选定单源胶囊 -->
              <div
                v-if="selectedSource"
                data-selected-source-chip
                class="inline-flex h-7 max-w-[240px] items-center gap-1.5 rounded-lg border border-primary/30 bg-accent px-2 text-[12px] font-medium text-primary"
              >
                <FileSpreadsheet
                  v-if="selectedSource.scope === 'personal'"
                  :size="13"
                  class="shrink-0"
                  aria-hidden="true"
                />
                <Database v-else :size="13" class="shrink-0" aria-hidden="true" />
                <span class="truncate">{{ selectedSource.name }}</span>
                <button
                  type="button"
                  data-clear-source-btn
                  aria-label="移除已选数据源"
                  :disabled="submitting"
                  class="grid size-4 shrink-0 place-items-center rounded hover:bg-primary/15"
                  @click="clearSelectedSource"
                >
                  <X :size="11" aria-hidden="true" />
                </button>
              </div>

              <!-- 单源下拉菜单 -->
              <div
                v-if="sourceMenuOpen"
                role="menu"
                data-source-menu
                class="as-pop-up absolute bottom-9 left-0 z-30 w-[320px] max-w-[85vw] overflow-hidden rounded-xl border border-border bg-popover p-2 text-popover-foreground shadow-[var(--as-shadow-popover)]"
              >
                <div class="mb-1 flex items-center justify-between px-2 py-1 text-[11.5px] text-muted-foreground">
                  <span>选择单一数据源</span>
                  <RouterLink
                    :to="{ name: 'files' }"
                    class="font-medium text-primary hover:underline"
                  >
                    上传个人文件
                  </RouterLink>
                </div>

                <div class="scroll-area max-h-[260px] space-y-2">
                  <div v-if="platformSources.length">
                    <div class="px-2 py-0.5 text-[11px] font-semibold text-muted-foreground">
                      已授权平台数据源
                    </div>
                    <button
                      v-for="item in platformSources"
                      :key="item.id"
                      type="button"
                      role="menuitem"
                      :data-source-option="item.id"
                      :disabled="item.status === 'maintenance'"
                      class="flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-[12.5px] transition-colors hover:bg-secondary disabled:cursor-not-allowed disabled:opacity-55"
                      @click="selectSource(item)"
                    >
                      <span class="flex min-w-0 items-center gap-1.5">
                        <Database :size="13" class="shrink-0 text-primary" aria-hidden="true" />
                        <span class="truncate font-medium text-foreground">{{ item.name }}</span>
                      </span>
                      <span class="flex shrink-0 items-center gap-1">
                        <StatusBadge v-if="item.status === 'maintenance'" tone="warn">
                          维护中
                        </StatusBadge>
                        <StatusBadge v-else-if="!item.ai_enabled" tone="neutral">
                          未开 AI
                        </StatusBadge>
                        <span class="text-[11px] text-muted-foreground">
                          {{ sourceKindLabel(item.kind) }}
                        </span>
                      </span>
                    </button>
                  </div>

                  <div v-if="personalSources.length">
                    <div class="px-2 py-0.5 text-[11px] font-semibold text-muted-foreground">
                      我的个人文件
                    </div>
                    <button
                      v-for="item in personalSources"
                      :key="item.id"
                      type="button"
                      role="menuitem"
                      :data-source-option="item.id"
                      :disabled="item.status === 'maintenance'"
                      class="flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-[12.5px] transition-colors hover:bg-secondary disabled:cursor-not-allowed disabled:opacity-55"
                      @click="selectSource(item)"
                    >
                      <span class="flex min-w-0 items-center gap-1.5">
                        <FileSpreadsheet :size="13" class="shrink-0 text-primary" aria-hidden="true" />
                        <span class="truncate font-medium text-foreground">{{ item.name }}</span>
                      </span>
                      <span class="flex shrink-0 items-center gap-1">
                        <StatusBadge v-if="!item.ai_enabled" tone="neutral">未开 AI</StatusBadge>
                        <span class="text-[11px] text-muted-foreground">
                          {{ sourceKindLabel(item.kind) }}
                        </span>
                      </span>
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </template>
        </ModelComposer>
      </div>
    </div>
  </div>
</template>
