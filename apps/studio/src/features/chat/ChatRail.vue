<script setup lang="ts">
/**
 * 复用对话轨（供看板编辑页 P-06/P-07/P-08 与数据源配置台助手 P-23 共用）。
 *
 * 负责加载历史消息与更早一页、接入 `useTaoChat` 消费 Vercel AI SDK UIMessageChunk 流，
 * 完整渲染 8 种 `data-*` 片段（任务进度、问题清单与本轮不处理/恢复、追问选项含计算说明与自由输入、
 * 等待管理员/文件所有者处理卡片、核对结论标记、结果引用占位、草稿刷新通知、真实上下文用量），
 * 并在 `assistant.available === false` 时清晰说明来源未授权给 AI 并隐藏输入框。
 */
import { Button, Input } from '@agent-studio/ui'
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Database,
  FileSearch,
  History,
  LoaderCircle,
  Lock,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  User,
  XCircle,
} from '@lucide/vue'
import { computed, reactive, ref, watch } from 'vue'
import type { components } from '@/api/schema'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import ModelComposer from './ModelComposer.vue'
import type { StreamFetchFn } from './taoChatTransport'
import {
  ADMIN_REQUEST_KIND_LABELS,
  ADMIN_REQUEST_STATUS_META,
  QUESTION_STATUS_META,
  TASK_STAGE_LABELS,
  TASK_STATUS_META,
  VERIFICATION_STATUS_META,
  type ReasoningEffort,
} from './types'
import { useTaoChat } from './useTaoChat'

type Schemas = components['schemas']

/** ChatRail 导出属性。 */
export interface ChatRailProps {
  /** 会话编号（业务会话或管理员数据源助手会话）。 */
  conversationId: string
  /** 会话模式：`business` 为看板业务助手，`admin` 为数据源配置台助手。 @default 'business' */
  mode?: 'business' | 'admin'
  /** 关联看板编号（业务模式可选）。 */
  boardId?: string | null
  /** 关联数据源编号（可选）。 */
  sourceId?: string | null
  /** 关联数据源名称（显示在顶部单源胶囊）。 */
  sourceName?: string | null
  /** 是否只读（例如看板已归档时禁用发送与修改）。 @default false */
  readonly?: boolean
  /** 数据源助手未授权时的快捷引导按钮文字。 @default '前往开放范围与治理' */
  openPolicyLabel?: string
  /** 可选自定义事件流 fetch（单测或特殊环境注入用）。 */
  streamFetch?: StreamFetchFn
}

const props = withDefaults(defineProps<ChatRailProps>(), {
  mode: 'business',
  boardId: null,
  sourceId: null,
  sourceName: null,
  readonly: false,
  openPolicyLabel: '前往开放范围与治理',
  streamFetch: undefined,
})

const emit = defineEmits<{
  /** 收到 `data-draft` 事件，通知外部画布刷新草稿。 */
  'draft-updated': [payload: Schemas['StreamDraft']]
  /** 收到 `data-verification` 事件，通知外部同步核对状态。 */
  'verification-updated': [payload: Schemas['StreamVerification'], executionId: string]
  /** 收到 `data-task` 事件，通知外部同步任务状态。 */
  'task-updated': [payload: { taskId: string; task: Schemas['StreamTask'] }]
  /** 用户点击消息中的结果引用占位（如跳转查看执行依据）。 */
  'open-execution': [payload: Schemas['StreamResult']]
  /** 数据源未授权给 AI 时点击前往开放范围配置。 */
  'open-policy': []
  /** 个人文件关系/数据缺失时点击前往个人文件管理。 */
  'open-files': []
}>()

const chat = useTaoChat({
  conversationId: () => props.conversationId,
  streamFetch: props.streamFetch,
  onDraftUpdated: (draft) => emit('draft-updated', draft),
  onVerificationUpdated: (verification, executionId) =>
    emit('verification-updated', verification, executionId),
  onTaskUpdated: (payload) => emit('task-updated', payload),
})

const draftText = ref('')
const questionsExpanded = ref(false)
/** 各追问卡片的自由输入文本缓冲（按 clarificationId 索引）。 */
const freeTextMap = reactive<Record<string, string>>({})

const localModelId = ref<string | null>(null)
const localReasoningEffort = ref<ReasoningEffort | null>(null)

watch(
  () => chat.conversation.value,
  (conv) => {
    if (!conv) return
    localModelId.value = conv.model_id
    localReasoningEffort.value = conv.reasoning_effort
  },
  { immediate: true },
)

/** 来源是否已授权给 AI 助手（仅在会话加载完成且明确为 false 时锁定）。 */
const assistantUnavailable = computed(
  () => chat.conversation.value != null && chat.conversation.value.assistant.available === false,
)

/** 顶部问题清单统计摘要。 */
const questionSummary = computed(() => {
  const list = chat.questions.value
  const total = list.length
  const answered = list.filter((item) => item.status === 'answered').length
  const waiting = list.filter(
    (item) => item.status === 'waiting_user' || item.status === 'waiting_admin',
  ).length
  const excluded = list.filter((item) => item.status === 'excluded').length
  return { total, answered, waiting, excluded }
})

/** 当前任务的可读状态与阶段标签。 */
const taskStatusDisplay = computed(() => {
  const current = chat.liveTask.value
  if (!current) return null
  const meta = TASK_STATUS_META[current.status]
  const stageLabel = current.stage ? TASK_STAGE_LABELS[current.stage] : null
  return { ...meta, stageLabel, status: current.status }
})

/** 仅在消息列表中没有对应 `data-clarification` 片段时，兜底展示历史返回中未回答的追问。 */
const standaloneClarifications = computed(() => {
  const renderedIds = new Set<string>()
  for (const msg of chat.messages.value) {
    for (const part of msg.parts) {
      if (part.type === 'data-clarification' && part.id) renderedIds.add(part.id)
    }
  }
  return chat.clarifications.value.filter(
    (item) => item.status === 'open' && !renderedIds.has(item.id),
  )
})

function isQuestionToggleable(status: Schemas['StreamQuestionItem']['status']): boolean {
  return status !== 'answered' && status !== 'terminated'
}

async function handleSend(text: string) {
  const ok = await chat.sendText(text)
  if (ok) draftText.value = ''
}

async function handleSelectOption(clarificationId: string, optionId: string) {
  if (props.readonly) return
  await chat.answerClarification(clarificationId, { optionId })
}

async function handleSubmitFreeText(clarificationId: string) {
  if (props.readonly) return
  const text = (freeTextMap[clarificationId] ?? '').trim()
  if (!text) return
  const ok = await chat.answerClarification(clarificationId, { text })
  if (ok) freeTextMap[clarificationId] = ''
}

async function handleModelChange(modelId: string | null) {
  await chat.updateModelSettings({ modelId })
}

async function handleReasoningChange(reasoningEffort: ReasoningEffort | null) {
  await chat.updateModelSettings({ reasoningEffort })
}

function getClarificationKindLabel(kind: Schemas['StreamClarification']['kind']): string {
  switch (kind) {
    case 'missing_input':
      return '缺少必要数据'
    case 'binding':
      return '确认数据对应'
    default:
      return '口径澄清'
  }
}

defineExpose({
  /** 主动重新加载对话历史。 */
  reload: () => chat.loadHistory(true),
  /** 主动重连对话事件流。 */
  reconnect: () => chat.reconnect(),
})
</script>

<template>
  <section
    data-chat-rail
    :data-chat-mode="mode"
    class="flex min-h-0 flex-1 flex-col overflow-hidden bg-card"
  >
    <!-- 顶部栏：来源胶囊 + 任务进度简报 -->
    <header
      class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border px-3 py-2.5"
    >
      <div class="flex min-w-0 items-center gap-1.5">
        <Bot :size="15" class="shrink-0 text-primary" aria-hidden="true" />
        <span class="truncate text-[13px] font-semibold text-foreground">
          {{ mode === 'admin' ? '数据源助手' : '分析助手' }}
        </span>
        <span
          v-if="sourceName"
          data-chat-source-pill
          class="inline-flex max-w-[150px] items-center gap-1 rounded-md border border-border bg-secondary px-1.5 py-0.5 text-[11px] text-muted-foreground"
        >
          <Database :size="11" class="shrink-0" aria-hidden="true" />
          <span class="truncate">{{ sourceName }}</span>
        </span>
      </div>

      <div class="flex items-center gap-1.5">
        <StatusBadge
          v-if="taskStatusDisplay"
          data-chat-task-status
          :tone="taskStatusDisplay.tone"
          :pulse="taskStatusDisplay.active"
        >
          {{ taskStatusDisplay.stageLabel ?? taskStatusDisplay.label }}
        </StatusBadge>
        <StatusBadge v-if="chat.reconnecting.value" data-chat-reconnecting tone="info" pulse>
          正在重连
        </StatusBadge>
        <Button
          v-if="chat.canRetryTask.value && !readonly"
          type="button"
          size="sm"
          variant="outline"
          data-chat-retry-task
          :disabled="chat.actionPending.value"
          class="h-6 px-2 text-[11px]"
          @click="chat.retryTask()"
        >
          <RotateCcw :size="11" aria-hidden="true" />
          断点重试
        </Button>
      </div>
    </header>

    <!-- 多问题跟踪折叠条（data-questions） -->
    <div
      v-if="chat.questions.value.length > 0"
      data-questions-bar
      class="shrink-0 border-b border-border bg-secondary/50 px-3 py-2 text-[12px]"
    >
      <button
        type="button"
        data-questions-toggle
        class="flex w-full items-center justify-between gap-2 text-left font-medium text-foreground"
        @click="questionsExpanded = !questionsExpanded"
      >
        <span class="truncate">
          本轮共 {{ questionSummary.total }} 个问题 · 已完成 {{ questionSummary.answered }}
          <template v-if="questionSummary.waiting > 0"> · 待确认 {{ questionSummary.waiting }}</template>
          <template v-if="questionSummary.excluded > 0"> · 不处理 {{ questionSummary.excluded }}</template>
        </span>
        <ChevronUp v-if="questionsExpanded" :size="14" class="shrink-0 text-muted-foreground" />
        <ChevronDown v-else :size="14" class="shrink-0 text-muted-foreground" />
      </button>

      <ul
        v-if="questionsExpanded"
        data-questions-list
        class="m-0 mt-2 flex list-none flex-col gap-1.5 p-0"
      >
        <li
          v-for="q in chat.questions.value"
          :key="q.id"
          :data-question-item="q.id"
          class="flex flex-col gap-1 rounded-lg border border-border bg-card px-2.5 py-2"
        >
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0">
              <p class="m-0 text-[12.5px] font-medium text-foreground">{{ q.text }}</p>
              <div class="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                <span v-if="q.window">时段：{{ q.window }}</span>
                <span v-if="q.reason">原因：{{ q.reason }}</span>
              </div>
            </div>
            <StatusBadge :tone="QUESTION_STATUS_META[q.status].tone">
              {{ QUESTION_STATUS_META[q.status].label }}
            </StatusBadge>
          </div>
          <div
            v-if="isQuestionToggleable(q.status) && !readonly"
            class="flex justify-end"
          >
            <Button
              v-if="q.status !== 'excluded'"
              type="button"
              size="sm"
              variant="ghost"
              :data-question-exclude="q.id"
              :disabled="chat.actionPending.value"
              class="h-6 px-2 text-[11px] text-muted-foreground hover:text-foreground"
              @click="chat.toggleQuestionExcluded(q.id, true)"
            >
              本轮不处理
            </Button>
            <Button
              v-else
              type="button"
              size="sm"
              variant="outline"
              :data-question-restore="q.id"
              :disabled="chat.actionPending.value"
              class="h-6 px-2 text-[11px]"
              @click="chat.toggleQuestionExcluded(q.id, false)"
            >
              恢复处理
            </Button>
          </div>
        </li>
      </ul>
    </div>

    <!-- 未授权给 AI 时的隔离锁态（隐藏输入框，不阻断手动配置/编辑） -->
    <div
      v-if="assistantUnavailable"
      data-assistant-unavailable
      class="flex flex-1 flex-col items-center justify-center gap-3 px-5 py-8 text-center"
    >
      <div class="grid size-12 place-items-center rounded-2xl bg-warn text-warn-ink">
        <Lock :size="20" aria-hidden="true" />
      </div>
      <div class="max-w-[280px] space-y-1">
        <p class="m-0 text-[14px] font-semibold text-foreground">该来源尚未授权给 AI 助手</p>
        <p class="m-0 text-[12.5px] leading-[1.6] text-muted-foreground">
          <template v-if="mode === 'admin'">
            当前数据源还没有向 AI 开放任何表或字段，因此数据源助手已锁定。你仍可正常使用左侧和中栏手动配置表结构、业务键与关系。
          </template>
          <template v-else>
            管理员尚未向 AI 开放该数据源的结构内容，因此无法发起对话分析。你仍可手动编辑看板，或联系管理员调整开放范围。
          </template>
        </p>
      </div>
      <Button
        v-if="mode === 'admin'"
        type="button"
        size="sm"
        variant="outline"
        data-open-policy-btn
        @click="emit('open-policy')"
      >
        {{ openPolicyLabel }}
      </Button>
    </div>

    <!-- 正常对话流区域 -->
    <template v-else>
      <div class="scroll-area flex flex-1 flex-col gap-3 px-3 py-3">
        <!-- 加载更早一页历史 -->
        <div v-if="chat.nextCursor.value" class="flex justify-center">
          <Button
            type="button"
            size="sm"
            variant="ghost"
            data-load-earlier-btn
            :disabled="chat.historyLoadingMore.value"
            class="h-7 gap-1 text-[12px] text-muted-foreground"
            @click="chat.loadEarlierMessages()"
          >
            <LoaderCircle
              v-if="chat.historyLoadingMore.value"
              :size="12"
              class="animate-spin"
              aria-hidden="true"
            />
            <History v-else :size="12" aria-hidden="true" />
            加载更早消息
          </Button>
        </div>

        <SkeletonBlock
          v-if="chat.historyLoading.value"
          :lines="4"
          :line-height="36"
          label="正在加载对话历史"
        />

        <ErrorState
          v-else-if="chat.historyError.value"
          compact
          :error="chat.historyError.value"
          @retry="chat.loadHistory(true)"
        />

        <template v-else>
          <p
            v-if="!chat.messages.value.length && !standaloneClarifications.length"
            class="my-auto text-center text-[12.5px] text-muted-foreground"
          >
            输入你的问题，助手将按当前授权范围为你分析。
          </p>

          <!-- 消息列表 -->
          <article
            v-for="message in chat.messages.value"
            :key="message.id"
            :data-message-id="message.id"
            :data-message-role="message.role"
            class="flex flex-col gap-1.5"
            :class="message.role === 'user' ? 'items-end' : 'items-start'"
          >
            <div class="flex items-center gap-1 text-[11px] text-muted-foreground">
              <User v-if="message.role === 'user'" :size="11" aria-hidden="true" />
              <Bot v-else :size="11" aria-hidden="true" />
              <span>{{ message.role === 'user' ? '我' : '助手' }}</span>
            </div>

            <div
              class="flex max-w-full flex-col gap-2"
              :class="message.role === 'user' ? 'items-end' : 'w-full items-start'"
            >
              <template v-for="(part, idx) in message.parts" :key="`${message.id}-${part.type}-${'id' in part && part.id ? part.id : idx}`">
                <!-- 1. 文本片段 -->
                <div
                  v-if="part.type === 'text' && part.text"
                  data-part-text
                  class="rounded-2xl px-3 py-2 text-[13px] leading-[1.6] whitespace-pre-wrap break-words"
                  :class="
                    message.role === 'user'
                      ? 'bg-[var(--as-user-bubble-bg)] text-[var(--as-user-bubble-ink)]'
                      : 'w-full border border-border bg-secondary/50 text-foreground'
                  "
                >
                  {{ part.text }}
                </div>

                <!-- 2. data-task：任务状态与阶段简报 -->
                <div
                  v-else-if="part.type === 'data-task'"
                  :data-part-task="part.id"
                  class="flex w-full items-center justify-between gap-2 rounded-xl border border-border bg-secondary/40 px-2.5 py-1.5 text-[12px]"
                >
                  <div class="flex items-center gap-1.5">
                    <StatusBadge
                      :tone="TASK_STATUS_META[part.data.status].tone"
                      :pulse="TASK_STATUS_META[part.data.status].active"
                    >
                      {{ TASK_STATUS_META[part.data.status].label }}
                    </StatusBadge>
                    <span v-if="part.data.stage" class="text-muted-foreground">
                      {{ TASK_STAGE_LABELS[part.data.stage] }}
                    </span>
                  </div>
                  <Button
                    v-if="part.data.status === 'failed' && !readonly"
                    type="button"
                    size="sm"
                    variant="outline"
                    class="h-6 px-2 text-[11px]"
                    @click="chat.retryTask(part.id)"
                  >
                    <RotateCcw :size="11" aria-hidden="true" />
                    重试
                  </Button>
                </div>

                <!-- 3. data-questions：消息内问题清单简报 -->
                <div
                  v-else-if="part.type === 'data-questions'"
                  :data-part-questions="part.id"
                  class="w-full rounded-xl border border-border bg-card p-2.5 text-[12px]"
                >
                  <div class="mb-1.5 font-semibold text-foreground">
                    问题清单（{{ part.data.items.length }}）
                  </div>
                  <ul class="m-0 flex list-none flex-col gap-1 p-0">
                    <li
                      v-for="item in part.data.items"
                      :key="item.id"
                      class="flex items-center justify-between gap-2 rounded-lg bg-secondary/60 px-2 py-1"
                    >
                      <span class="min-w-0 truncate text-foreground">
                        {{ item.text }}
                        <span v-if="item.window" class="text-[11px] text-muted-foreground">
                          （{{ item.window }}）
                        </span>
                      </span>
                      <StatusBadge :tone="QUESTION_STATUS_META[item.status].tone">
                        {{ QUESTION_STATUS_META[item.status].label }}
                      </StatusBadge>
                    </li>
                  </ul>
                </div>

                <!-- 4. data-clarification：口径/缺失数据追问卡片（含计算说明与自由输入） -->
                <div
                  v-else-if="part.type === 'data-clarification'"
                  :data-part-clarification="part.id"
                  :data-clarification-kind="part.data.kind"
                  class="flex w-full flex-col gap-2 rounded-xl border p-3 text-[12.5px]"
                  :class="
                    part.data.kind === 'missing_input'
                      ? 'border-warn-line bg-warn/40'
                      : 'border-primary/25 bg-accent/40'
                  "
                >
                  <div class="flex items-center justify-between gap-2">
                    <span class="inline-flex items-center gap-1 font-semibold text-foreground">
                      <AlertTriangle
                        v-if="part.data.kind === 'missing_input'"
                        :size="13"
                        class="text-warn-ink"
                        aria-hidden="true"
                      />
                      <Sparkles v-else :size="13" class="text-primary" aria-hidden="true" />
                      {{ getClarificationKindLabel(part.data.kind) }}
                    </span>
                    <StatusBadge
                      :tone="
                        part.data.status === 'open'
                          ? 'warn'
                          : part.data.status === 'answered'
                            ? 'ok'
                            : 'neutral'
                      "
                    >
                      {{
                        part.data.status === 'open'
                          ? '待确认'
                          : part.data.status === 'answered'
                            ? '已确认'
                            : '已取消'
                      }}
                    </StatusBadge>
                  </div>

                  <p class="m-0 font-medium text-foreground">{{ part.data.prompt }}</p>

                  <!-- 选项与计算说明 -->
                  <div v-if="part.data.options.length" class="flex flex-col gap-1.5">
                    <button
                      v-for="opt in part.data.options"
                      :key="opt.id"
                      type="button"
                      :data-clarification-option="opt.id"
                      :disabled="part.data.status !== 'open' || chat.actionPending.value || readonly"
                      class="flex flex-col gap-1 rounded-lg border border-border bg-card px-2.5 py-2 text-left transition-colors hover:border-primary/50 hover:bg-accent/50 disabled:cursor-not-allowed disabled:opacity-65"
                      @click="part.id && handleSelectOption(part.id, opt.id)"
                    >
                      <span class="font-semibold text-foreground">{{ opt.label }}</span>
                      <div
                        v-if="opt.lines.length"
                        class="flex flex-col gap-0.5 border-t border-border/60 pt-1 text-[11.5px] text-muted-foreground"
                      >
                        <div v-for="(line, lIdx) in opt.lines" :key="lIdx">
                          <span class="font-medium text-foreground">{{ line.item }}：</span>
                          <span>{{ line.text }}</span>
                          <span v-if="line.changed_from" class="ml-1 text-warn-ink">
                            （原：{{ line.changed_from }}）
                          </span>
                        </div>
                      </div>
                    </button>
                  </div>

                  <!-- 缺少必要数据时的补充引导 -->
                  <div
                    v-if="part.data.kind === 'missing_input' && part.data.status === 'open'"
                    class="flex flex-wrap gap-1.5"
                  >
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      class="h-7 text-[11.5px]"
                      @click="emit('open-files')"
                    >
                      前往补充数据
                    </Button>
                  </div>

                  <!-- 自由输入 -->
                  <form
                    v-if="part.data.free_text && part.data.status === 'open' && !readonly && part.id"
                    class="flex items-center gap-1.5 pt-1"
                    @submit.prevent="handleSubmitFreeText(part.id)"
                  >
                    <Input
                      v-model="freeTextMap[part.id]"
                      :data-clarification-free-input="part.id"
                      placeholder="或者直接补充你的口径说明…"
                      class="h-7 flex-1 text-[12px]"
                      :disabled="chat.actionPending.value"
                    />
                    <Button
                      type="submit"
                      size="sm"
                      :data-clarification-free-submit="part.id"
                      :disabled="chat.actionPending.value || !(freeTextMap[part.id] ?? '').trim()"
                      class="h-7 px-2.5 text-[11.5px]"
                    >
                      提交
                    </Button>
                  </form>
                </div>

                <!-- 5. data-admin-request（P-08 等待管理员/文件所有者处理卡片，绝不展示配置步骤） -->
                <div
                  v-else-if="part.type === 'data-admin-request'"
                  :data-part-admin-request="part.id"
                  :data-handled-by="part.data.handled_by"
                  class="flex w-full flex-col gap-1.5 rounded-xl border border-warn-line bg-warn/55 p-3 text-[12.5px] text-warn-ink"
                >
                  <div class="flex items-center justify-between gap-2">
                    <span class="inline-flex items-center gap-1 font-semibold">
                      <Clock :size="13" aria-hidden="true" />
                      {{
                        part.data.handled_by === 'owner'
                          ? '待你在个人文件管理中确认'
                          : '正在等待管理员处理'
                      }}
                    </span>
                    <StatusBadge :tone="ADMIN_REQUEST_STATUS_META[part.data.status].tone">
                      {{ ADMIN_REQUEST_STATUS_META[part.data.status].label }}
                    </StatusBadge>
                  </div>
                  <p class="m-0 text-foreground">{{ part.data.message }}</p>
                  <div class="flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-muted-foreground">
                    <span>
                      {{ ADMIN_REQUEST_KIND_LABELS[part.data.kind] }} · 请求单 #{{ part.data.ticket_no }}
                    </span>
                    <Button
                      v-if="part.data.handled_by === 'owner'"
                      type="button"
                      size="sm"
                      variant="outline"
                      data-open-files-btn
                      class="h-6 px-2 text-[11px]"
                      @click="emit('open-files')"
                    >
                      去文件管理确认
                    </Button>
                  </div>
                </div>

                <!-- 6. data-verification：独立核对结论标记 -->
                <div
                  v-else-if="part.type === 'data-verification'"
                  :data-part-verification="part.id"
                  :data-verification-status="part.data.status"
                  class="flex w-full items-center justify-between gap-2 rounded-xl border border-border bg-card px-2.5 py-2 text-[12px]"
                >
                  <span class="inline-flex items-center gap-1.5 text-foreground">
                    <CheckCircle2
                      v-if="part.data.status === 'passed'"
                      :size="14"
                      class="text-ok-ink"
                      aria-hidden="true"
                    />
                    <XCircle
                      v-else-if="part.data.status === 'failed'"
                      :size="14"
                      class="text-danger-ink"
                      aria-hidden="true"
                    />
                    <ShieldCheck v-else :size="14" class="text-warn-ink" aria-hidden="true" />
                    <span class="font-medium">计划 {{ part.data.plan_id }}</span>
                  </span>
                  <StatusBadge :tone="VERIFICATION_STATUS_META[part.data.status].tone">
                    {{ VERIFICATION_STATUS_META[part.data.status].label }}
                  </StatusBadge>
                </div>

                <!-- 7. data-result：结果引用占位（按当前权限查依据，绝不伪造未授权数字） -->
                <button
                  v-else-if="part.type === 'data-result'"
                  type="button"
                  :data-part-result="part.id"
                  class="flex w-full items-center justify-between gap-2 rounded-xl border border-primary/25 bg-accent/40 px-2.5 py-2 text-left text-[12px] transition-colors hover:border-primary/50 hover:bg-accent"
                  @click="emit('open-execution', part.data)"
                >
                  <span class="inline-flex min-w-0 items-center gap-1.5 font-medium text-primary">
                    <FileSearch :size="13" class="shrink-0" aria-hidden="true" />
                    <span class="truncate">
                      查看执行结果引用（{{ part.data.output_id }} ·
                      {{ part.data.rows === 'total' ? '汇总值' : '分组明细' }}）
                    </span>
                  </span>
                  <span class="shrink-0 font-mono text-[11px] text-muted-foreground">
                    {{ part.data.execution_id }}
                  </span>
                </button>

                <!-- 8. data-draft：草稿更新简报 -->
                <div
                  v-else-if="part.type === 'data-draft'"
                  :data-part-draft="part.id"
                  class="flex w-full items-center justify-between gap-2 rounded-xl border border-ok-line bg-ok/60 px-2.5 py-1.5 text-[12px] text-ok-ink"
                >
                  <span>已更新画布草稿（修订 #{{ part.data.revision }}）</span>
                  <span class="text-[11px]">{{ part.data.widget_ids.length }} 个组件</span>
                </div>
              </template>
            </div>
          </article>

          <!-- 兜底渲染来自历史接口但未嵌入消息体的待回答追问 -->
          <div
            v-for="clar in standaloneClarifications"
            :key="clar.id"
            :data-standalone-clarification="clar.id"
            class="flex flex-col gap-2 rounded-xl border border-primary/25 bg-accent/40 p-3 text-[12.5px]"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="font-semibold text-foreground">{{ getClarificationKindLabel(clar.kind) }}</span>
              <StatusBadge tone="warn">待确认</StatusBadge>
            </div>
            <p class="m-0 font-medium text-foreground">{{ clar.prompt }}</p>
            <div v-if="clar.options.length" class="flex flex-col gap-1.5">
              <button
                v-for="opt in clar.options"
                :key="opt.id"
                type="button"
                :data-clarification-option="opt.id"
                :disabled="chat.actionPending.value || readonly"
                class="flex flex-col gap-1 rounded-lg border border-border bg-card px-2.5 py-2 text-left transition-colors hover:border-primary/50"
                @click="handleSelectOption(clar.id, opt.id)"
              >
                <span class="font-semibold text-foreground">{{ opt.label }}</span>
                <div v-if="opt.lines.length" class="text-[11.5px] text-muted-foreground">
                  <div v-for="(line, lIdx) in opt.lines" :key="lIdx">
                    <span class="font-medium text-foreground">{{ line.item }}：</span>{{ line.text }}
                  </div>
                </div>
              </button>
            </div>
            <form
              v-if="clar.free_text && !readonly"
              class="flex items-center gap-1.5"
              @submit.prevent="handleSubmitFreeText(clar.id)"
            >
              <Input
                v-model="freeTextMap[clar.id]"
                :data-clarification-free-input="clar.id"
                placeholder="自由补充说明…"
                class="h-7 flex-1 text-[12px]"
                :disabled="chat.actionPending.value"
              />
              <Button
                type="submit"
                size="sm"
                :data-clarification-free-submit="clar.id"
                :disabled="chat.actionPending.value || !(freeTextMap[clar.id] ?? '').trim()"
                class="h-7 px-2.5 text-[11.5px]"
              >
                提交
              </Button>
            </form>
          </div>
        </template>
      </div>

      <!-- 错误与重连横幅 -->
      <div v-if="chat.displayError.value" class="shrink-0 px-3 pb-2">
        <NoticeBar data-chat-error tone="danger" title="对话遇到问题">
          <p class="m-0">
            {{
              chat.displayError.value instanceof Error
                ? chat.displayError.value.message
                : '操作未完成，请重试'
            }}
          </p>
          <template #actions>
            <Button
              v-if="chat.canRetryTask.value && !readonly"
              type="button"
              size="sm"
              variant="outline"
              @click="chat.retryTask()"
            >
              断点重试
            </Button>
            <Button
              v-else
              type="button"
              size="sm"
              variant="outline"
              data-chat-reconnect-btn
              @click="chat.reconnect()"
            >
              <RefreshCw :size="12" aria-hidden="true" />
              重连
            </Button>
          </template>
        </NoticeBar>
      </div>

      <!-- 底部输入栏（只读模式下隐藏） -->
      <div v-if="!readonly" class="shrink-0 border-t border-border p-2.5">
        <ModelComposer
          v-model="draftText"
          v-model:model-id="localModelId"
          v-model:reasoning-effort="localReasoningEffort"
          :usage="chat.latestUsage.value"
          :streaming="chat.isStreaming.value"
          :disabled="chat.historyLoading.value"
          :placeholder="mode === 'admin' ? '询问表字段含义或候选关系验证…' : '继续追问或调整图表口径…'"
          @submit="handleSend"
          @cancel="chat.cancelTask()"
          @change-model="handleModelChange"
          @change-reasoning="handleReasoningChange"
        />
      </div>
    </template>
  </section>
</template>
