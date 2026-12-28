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
import { Database, FileSpreadsheet, Info, LayoutDashboard, Plus, RotateCw, X } from '@lucide/vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isNavigationFailure, NavigationFailureType, useRouter } from 'vue-router'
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
import FileUploadDialog from '@/features/sources/FileUploadDialog.vue'
import FileChangesDialog from '@/features/sources/FileChangesDialog.vue'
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

const composing = ref(false)
const userFocused = ref(false)
const mood = computed(() => {
  const hasText = Boolean(promptText.value.trim())
  if (composing.value || (hasText && inputFocused.value)) return 'writing'
  return hasText || sourceMenuOpen.value || (inputFocused.value && userFocused.value)
    ? 'attentive'
    : 'idle'
})
watch(mood, (level) =>
  stripeField.quiet(level === 'writing' ? 1 : level === 'attentive' ? 0.45 : 0),
)

const entrance = ref(0)
function replay() {
  entrance.value++
  const rect = canvasRef.value?.getBoundingClientRect()
  if (rect?.width) stripeField.wave(rect.left + rect.width / 2, rect.bottom)
}
const removeReplay = router.afterEach((to, _from, failure) => {
  if (to.name === 'home' && isNavigationFailure(failure, NavigationFailureType.duplicated)) {
    sourceMenuOpen.value = false
    replay()
    composerRef.value?.focus()
  }
})
onBeforeUnmount(removeReplay)

const uploadOpen = ref(false)
const filePicker = ref<HTMLInputElement | null>(null)
const uploadDialog = ref<InstanceType<typeof FileUploadDialog> | null>(null)

function clearFocus() {
  inputFocused.value = false
  composing.value = false
  userFocused.value = false
}

function pickUpload() {
  sourceMenuOpen.value = false
  filePicker.value?.click()
}

function onFilePicked() {
  const file = filePicker.value?.files?.[0]
  if (!file || !filePicker.value || selectedSource.value || submitting.value) return
  filePicker.value.value = ''
  uploadOpen.value = true
  uploadDialog.value?.pickFile(file)
}

const changesOpen = ref(false)
const versionMeta = ref<Schemas['FileVersionItem'] | null>(null)
const pendingFile = ref<{ sourceId: string; fileVersionId: string } | null>(null)
async function useUploadedSource({ sourceId }: { sourceId: string }) {
  await queryClient.invalidateQueries({ queryKey: ['my-sources'] })
  const result = await sourcesQuery.refetch()
  const item = result.data?.items.find((source) => source.id === sourceId)
  if (item && !selectedSource.value && !submitting.value) selectSource(item)
  else if (!item) sourceHint.value = '文件已上传，请在个人文件中检查解析与启用状态。'
}
async function reviewUpload(payload: { sourceId: string; fileVersionId: string }) {
  pendingFile.value = payload
  versionMeta.value = null
  try {
    const versions = await call(
      api.GET('/api/v1/my/sources/{id}/file-versions', {
        params: { path: { id: payload.sourceId } },
      }),
    )
    versionMeta.value =
      versions.items.find((version) => version.id === payload.fileVersionId) ?? null
  } catch {
    // 版本列表暂不可读时，核对弹窗仍能按版本编号单独读取差异。
  }
  changesOpen.value = true
}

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
  if (mood.value === 'writing' || sourceMenuOpen.value) return
  stripeField.point(event.clientX, event.clientY)
  const area = calmAreaRef.value
  if (!area) return
  const rect = area.getBoundingClientRect()
  const lean = (event.clientX - rect.left - rect.width / 2) / 420
  area.style.setProperty('--lean', String(Math.max(-1, Math.min(1, lean))))
}

function releasePointer() {
  stripeField.leave()
  calmAreaRef.value?.style.removeProperty('--lean')
}

onMounted(() => {
  // 使用 mousedown 而非 click，避免点击发送按钮触发自动弹出菜单时被同一次冒泡关闭
  document.addEventListener('mousedown', handleDocumentPointerDown)
  replay()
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
    :data-mood="mood"
    class="landing relative flex min-h-0 flex-1 flex-col overflow-hidden bg-background"
    @keydown.esc="sourceMenuOpen = false"
    @mousemove="handlePointerMove"
    @mouseleave="releasePointer"
  >
    <div class="wash pointer-events-none absolute inset-0" aria-hidden="true" />
    <canvas
      ref="canvasRef"
      aria-hidden="true"
      class="pointer-events-none absolute inset-0 size-full"
    />

    <!-- 顶部状态提醒（不阻塞查看已有看板） -->
    <div
      v-if="assistantIssue === 'worker' || showNoModelNotice"
      class="relative z-10 mx-auto flex w-full max-w-[840px] shrink-0 flex-col gap-2 px-5 pt-4"
    >
      <NoticeBar
        v-if="assistantIssue === 'worker'"
        data-worker-offline-notice
        tone="warn"
        title="助手服务暂未运行"
      >
        <p class="m-0">新发起的分析任务会先排队，恢复后自动继续；已保存的看板和分享不受影响。</p>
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
    <div class="landing-body scroll-area relative z-10 flex min-h-0 flex-1 flex-col items-center">
      <div class="flex min-h-fit w-full flex-1 flex-col items-center justify-center">
        <div ref="calmAreaRef" class="landing-center flex flex-col items-center">
          <button
            type="button"
            aria-label="重播 Tao Agent 动画"
            class="hero as-brand-hover"
            @click="replay"
          >
            <BrandMark :key="entrance" :size="150" />
          </button>
          <h1 :key="entrance" class="landing-title" aria-label="今天想分析什么？">
            <span><span>今天想</span></span
            ><span
              ><span>分析什么<i>？</i></span></span
            >
          </h1>
          <div
            v-if="!sourcesQuery.isPending.value && !sourcesQuery.isError.value && !hasAnySource"
            data-empty-sources-notice
            class="flex max-w-full flex-wrap items-center justify-center gap-1.5 rounded-2xl border border-border bg-card/85 px-3 py-1.5 text-center text-[12.5px] text-muted-foreground"
          >
            <Info :size="14" />暂无已授权数据源，请点击下方 + 上传文件或前往
            <RouterLink class="text-primary hover:underline" :to="{ name: 'files' }"
              >个人文件</RouterLink
            >
          </div>
        </div>
      </div>

      <div class="flex w-full max-w-[820px] shrink-0 flex-col gap-2.5">
        <ErrorState
          v-if="sourcesQuery.isError.value"
          compact
          :error="sourcesQuery.error.value"
          :retrying="sourcesQuery.isRefetching.value"
          @retry="sourcesQuery.refetch()"
        />

        <NoticeBar v-if="sourceHint" data-source-hint tone="warn">
          <p class="m-0">{{ sourceHint }}</p>
        </NoticeBar>

        <NoticeBar v-if="submitError" data-first-send-error tone="danger" title="发起分析失败">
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
          @retry-models="modelsQuery.refetch()"
          :model-state="
            modelsQuery.isPending.value ? 'loading' : modelsQuery.isError.value ? 'error' : 'ready'
          "
          :disabled="!hasAnySource && !sourcesQuery.isPending.value"
          :sending="submitting"
          :auto-focus="true"
          landing
          :placeholder="
            hasAnySource
              ? '输入想分析的业务问题，按 Enter 发送…'
              : '请先点左下角 + 上传个人文件（.xls / .xlsx / .csv），再输入分析问题…'
          "
          @pointerdown="userFocused = true"
          @compositionstart="composing = true"
          @compositionend="composing = false"
          submit-label="开始分析"
          @submit="submitFirstMessage"
          @focus="inputFocused = true"
          @blur="clearFocus"
        >
          <template #prefix>
            <div ref="menuWrapperRef" class="relative flex min-w-0 items-center gap-1.5">
              <!-- 单源互斥 `+` 按钮：已选来源后禁用，移除胶囊即恢复 -->
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-source-menu-trigger
                :disabled="Boolean(selectedSource) || submitting || sourcesQuery.isPending.value"
                :title="
                  selectedSource ? '一次分析只能绑定一个数据源，移除当前来源后可重选' : '选择数据源'
                "
                aria-label="选择数据源或上传个人文件"
                :aria-expanded="sourceMenuOpen"
                class="size-[26px] shrink-0 rounded-[7px] p-0"
                @click.stop="toggleSourceMenu"
              >
                <Plus :size="14" aria-hidden="true" />
              </Button>

              <!-- 已选定单源胶囊 -->
              <div
                v-if="selectedSource"
                data-selected-source-chip
                class="inline-flex h-[26px] min-w-0 max-w-[min(220px,60vw)] items-center gap-1.5 rounded-lg border border-primary/30 bg-accent px-2 text-[12px] font-medium text-primary"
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
                class="as-pop-up absolute bottom-[calc(100%+8px)] left-0 z-30 w-[258px] max-w-[82vw] rounded-xl border border-border bg-popover p-1.5 text-popover-foreground shadow-[var(--as-shadow-popover)]"
              >
                <div class="px-2 py-1 text-[11px] font-semibold text-muted-foreground">
                  选择已有数据源（单选）
                </div>
                <div class="scroll-area max-h-[min(35dvh,260px)]">
                  <p v-if="!hasAnySource" class="px-2 py-2 text-xs text-muted-foreground">
                    {{
                      sourcesQuery.isPending.value
                        ? '正在加载…'
                        : '暂无可用数据源。可联系管理员授权，或先上传个人文件。'
                    }}
                  </p>
                  <button
                    v-for="item in sources"
                    :key="item.id"
                    type="button"
                    role="menuitem"
                    :data-source-option="item.id"
                    :disabled="item.status === 'maintenance'"
                    class="source-option"
                    @click="selectSource(item)"
                  >
                    <span
                      :class="
                        item.scope === 'personal' ? 'bg-ok text-ok-ink' : 'bg-accent text-primary'
                      "
                    >
                      <FileSpreadsheet v-if="item.scope === 'personal'" :size="14" />
                      <Database v-else :size="14" />
                    </span>
                    <span class="min-w-0 flex-1">
                      <strong class="block truncate font-semibold">{{ item.name }}</strong>
                      <small
                        >{{ sourceKindLabel(item.kind)
                        }}{{ item.scope === 'personal' ? ' · 个人文件' : '' }}</small
                      >
                    </span>
                    <StatusBadge v-if="item.status === 'maintenance'" tone="warn"
                      >维护中</StatusBadge
                    >
                    <StatusBadge v-else-if="!item.ai_enabled" tone="neutral">未开 AI</StatusBadge>
                  </button>
                </div>
                <hr class="my-1 border-border" />
                <button
                  type="button"
                  role="menuitem"
                  data-pick-upload
                  class="source-option"
                  @click="pickUpload"
                >
                  <span class="bg-ok text-ok-ink"><Plus :size="14" /></span>
                  <span
                    ><strong class="block font-semibold">上传个人 Excel / CSV</strong>
                    <small>支持 .xls / .xlsx / .csv（单文件）</small></span
                  >
                </button>
              </div>
            </div>
          </template>
        </ModelComposer>
      </div>
    </div>
    <input
      ref="filePicker"
      data-landing-upload
      type="file"
      hidden
      accept=".xls,.xlsx,.csv"
      @change="onFilePicked"
    />
    <FileUploadDialog
      ref="uploadDialog"
      v-model:open="uploadOpen"
      mode="create"
      @completed="useUploadedSource"
      @needs-action="reviewUpload"
    />
    <FileChangesDialog
      v-if="pendingFile"
      v-model:open="changesOpen"
      :file-version-id="pendingFile.fileVersionId"
      :version-meta="versionMeta"
      @activated="useUploadedSource(pendingFile)"
      @reparsed="sourcesQuery.refetch()"
    />
  </div>
</template>

<style scoped>
.landing-body {
  padding: 24px 24px 28px;
  gap: 16px;
}
.wash {
  background:
    radial-gradient(
      ellipse 46% 48% at 4% 60%,
      color-mix(in srgb, var(--c1) 11%, transparent),
      transparent
    ),
    radial-gradient(
      ellipse 46% 56% at 98% 30%,
      color-mix(in srgb, var(--c3) 11%, transparent),
      transparent
    ),
    radial-gradient(
      ellipse 30% 30% at 50% 34%,
      color-mix(in srgb, var(--c2) 6%, transparent),
      transparent
    );
}
.landing-center {
  gap: 14px;
  padding-bottom: 20px;
}
.hero {
  border-radius: 50%;
  filter: drop-shadow(0 14px 20px color-mix(in srgb, var(--c1) 20%, transparent));
}
.hero :deep(svg) {
  width: min(150px, 28vw, 21vh);
  height: auto;
}
.landing-title {
  margin: 0;
  font-family: var(--font-display);
  font-size: clamp(28px, min(4.4vw, 7.4vh), 54px);
  font-weight: 500;
  letter-spacing: 0.045em;
  line-height: 1.25;
  text-align: center;
}
.landing-title > span {
  display: inline-block;
  overflow: hidden;
  vertical-align: top;
  padding: 3px 0;
  white-space: nowrap;
}
.landing-title > span > span {
  display: inline-block;
}
.landing-title > span:last-child > span {
  font-weight: 680;
  background: linear-gradient(
      100deg,
      var(--primary) 30%,
      var(--c2) 46%,
      var(--c3) 54%,
      var(--primary) 70%
    )
    100% 0 / 300% 100%;
  background-clip: text;
  color: transparent;
}
.landing-title i {
  font-style: normal;
  margin-right: -0.34em;
}
[data-mood='attentive'] .wash {
  opacity: 0.7;
}
[data-mood='writing'] .wash {
  opacity: 0.35;
}
[data-mood='writing'] .hero {
  opacity: 0.38;
  transform: translateY(12px) scale(0.82);
}
[data-mood='writing'] .landing-title {
  opacity: 0.46;
  transform: translateY(4px);
}
.source-option {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 7px 8px;
  border-radius: 8px;
  font-size: 12.5px;
  text-align: left;
}
.source-option:hover {
  background: var(--secondary);
}
.source-option:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.source-option > span:first-child {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border-radius: 7px;
}
.source-option small {
  font-size: 11px;
  color: var(--muted-foreground);
}
@media (prefers-reduced-motion: no-preference) {
  .wash,
  .hero,
  .landing-title {
    transition:
      opacity 0.5s,
      transform 0.6s;
  }
  [data-mood='writing'] :is(.wash, .hero, .landing-title) {
    transition-duration: 1.1s;
  }
  .hero :deep([data-part]) {
    transition: translate 0.5s ease-out;
    translate: calc(var(--lean, 0) * var(--weight, 0.45) * 1px) 0;
    animation: gather 0.56s cubic-bezier(0.22, 0.8, 0.2, 1) both;
  }
  [data-mood='writing'] .hero {
    --lean: 0;
  }
  .hero :deep([data-part='dome']) {
    --offset: translateY(-30px);
    animation-delay: 0.08s;
  }
  .hero :deep([data-part='r1']) {
    --weight: 2.6;
    --offset: translateX(44px);
    animation-delay: 0.17s;
  }
  .hero :deep([data-part='r2']) {
    --weight: -2.1;
    --offset: translateX(-44px);
    animation-delay: 0.225s;
  }
  .hero :deep([data-part='r3']) {
    --weight: 1.6;
    --offset: translateX(40px);
    animation-delay: 0.28s;
  }
  .hero :deep([data-part='r4']) {
    --weight: -1.1;
    --offset: translateX(-48px);
    animation-delay: 0.335s;
  }
  .landing-title > span > span {
    animation: gather 0.62s 0.25s cubic-bezier(0.22, 0.8, 0.2, 1) both;
  }
  .landing-title > span:last-child > span {
    animation:
      gather 0.62s 0.36s cubic-bezier(0.22, 0.8, 0.2, 1) both,
      shine 1.1s 0.56s ease-in-out both;
  }
}
@keyframes gather {
  from {
    transform: var(--offset, translateY(108%));
  }
}
@keyframes shine {
  from {
    background-position: 0 0;
  }
}
@media (max-width: 760px) {
  .landing-body {
    padding: 10px 12px 14px;
    gap: 8px;
  }
  .landing-center {
    gap: 6px;
    padding-bottom: 0;
  }
  .hero :deep(svg) {
    width: min(104px, 26vw, 14vh);
  }
  .landing-title {
    font-size: clamp(24px, 8vw, 40px);
  }
}
@media (max-height: 520px) {
  .hero {
    display: none;
  }
  .landing-title {
    font-size: 24px;
  }
  .landing-body {
    padding-block: 8px;
  }
}
</style>
