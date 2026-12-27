<script setup lang="ts">
/**
 * 助手统一提问输入框底栏（P-03 新建看板首页 / P-06 看板业务助手 / P-23 数据源助手共用）。
 *
 * 底栏严格单行排列：模型选择（仅列 `GET /api/v1/models` 启用模型）、推理强度（模型不支持时隐藏）、
 * 上下文用量圆环（悬停或聚焦显示进度条与单列缓存命中；无真实用量时不伪造、不显示）、发送/取消按钮。
 */
import { Button } from '@agent-studio/ui'
import { useQuery } from '@tanstack/vue-query'
import { ArrowUp, ChevronDown, LoaderCircle, Sparkles, Square } from '@lucide/vue'
import { computed, onMounted, ref, watch } from 'vue'
import { api, call } from '@/api/client'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import {
  formatTokenCount,
  hasRenderableUsage,
  REASONING_EFFORT_LABELS,
  type ReasoningEffort,
} from './types'

type Schemas = components['schemas']

/** ModelComposer 组件属性。 */
export interface ModelComposerProps {
  /** 可选由父级直接传入的启用模型列表；省略时自动调用 `GET /api/v1/models` 加载。 */
  models?: Schemas['ModelOption'][]
  /** 最近一次真实上下文用量；缺失或总量为 0 时隐藏用量圆环，不伪造。 */
  usage?: Schemas['StreamUsage'] | null
  /** 输入框占位提示。 @default '输入你想分析的问题…' */
  placeholder?: string
  /** 是否整体禁用输入与发送。 @default false */
  disabled?: boolean
  /** 正在提交请求（如首发创建看板中）。 @default false */
  sending?: boolean
  /** 是否正在流式回复中，此时主按钮切换为取消。 @default false */
  streaming?: boolean
  /** 正在回复时是否允许取消任务。 @default true */
  canCancel?: boolean
  /** 发送按钮无障碍与提示文案。 @default '发送' */
  submitLabel?: string
  /** 是否挂载后自动聚焦输入框。 @default false */
  autoFocus?: boolean
  /** 当未选模型列表为空时是否允许继续发送（例如首发允许创建排队任务）。 @default true */
  allowSubmitWithoutModel?: boolean
}

const props = withDefaults(defineProps<ModelComposerProps>(), {
  models: undefined,
  usage: null,
  placeholder: '输入你想分析的问题…',
  disabled: false,
  sending: false,
  streaming: false,
  canCancel: true,
  submitLabel: '发送',
  autoFocus: false,
  allowSubmitWithoutModel: true,
})

/** 输入正文双向绑定。 */
const text = defineModel<string>({ default: '' })
/** 当前选中的模型编号；为 `null` 时使用平台默认模型。 */
const selectedModelId = defineModel<string | null>('modelId', { default: null })
/** 当前选中的推理强度；模型不支持时自动隐藏。 */
const selectedReasoningEffort = defineModel<ReasoningEffort | null>('reasoningEffort', {
  default: null,
})

const emit = defineEmits<{
  /** 用户确认发送非空文本（Enter 或点击发送按钮）。 */
  submit: [text: string]
  /** 用户在流式回复期间点击取消。 */
  cancel: []
  /** 用户手动切换模型。 */
  'change-model': [modelId: string | null]
  /** 用户手动切换推理强度。 */
  'change-reasoning': [effort: ReasoningEffort | null]
  /** 输入框获得焦点。 */
  focus: []
  /** 输入框失去焦点。 */
  blur: []
}>()

defineSlots<{
  /** 输入框上方扩展区（如已选来源胶囊提示）。 */
  header?: () => unknown
  /** 底栏左侧扩展区（如首页 `+` 单源选择菜单）。 */
  prefix?: () => unknown
}>()

const textareaRef = ref<HTMLTextAreaElement | null>(null)
const usageTooltipOpen = ref(false)
const isComposing = ref(false)

/** 未由父级注入模型列表时，通过 TanStack Query 读取全平台已启用模型。 */
const modelsQuery = useQuery(
  {
    queryKey: ['models'],
    enabled: computed(() => props.models === undefined),
    queryFn: ({ signal }) => call(api.GET('/api/v1/models', { signal })),
  },
  queryClient,
)

const availableModels = computed<Schemas['ModelOption'][]>(
  () => props.models ?? modelsQuery.data.value?.items ?? [],
)

/** 当前实际生效的模型对象（显式选中优先，否则落到默认模型或首项）。 */
const activeModel = computed<Schemas['ModelOption'] | null>(() => {
  const list = availableModels.value
  if (!list.length) return null
  if (selectedModelId.value) {
    const matched = list.find((item) => item.id === selectedModelId.value)
    if (matched) return matched
  }
  return list.find((item) => item.is_default) ?? list[0] ?? null
})

/** 当前所选模型支持的推理档位列表；为空时界面必须隐藏推理强度控件。 */
const availableReasoningLevels = computed<ReasoningEffort[]>(
  () => activeModel.value?.reasoning_levels ?? [],
)

/** 展示用模型下拉值（空列表时为空串）。 */
const effectiveModelValue = computed(() => activeModel.value?.id ?? '')

/** 展示用推理强度下拉值。 */
const effectiveReasoningValue = computed<ReasoningEffort | ''>(() => {
  const levels = availableReasoningLevels.value
  if (!levels.length) return ''
  if (selectedReasoningEffort.value && levels.includes(selectedReasoningEffort.value)) {
    return selectedReasoningEffort.value
  }
  if (activeModel.value && levels.includes(activeModel.value.default_effort)) {
    return activeModel.value.default_effort
  }
  return levels[0] ?? ''
})

// 当模型切换导致当前推理档位不被支持时，及时纠正为新模型默认档位或空
watch(
  activeModel,
  (model) => {
    if (!model) return
    if (!model.reasoning_levels.length) {
      if (selectedReasoningEffort.value !== null) {
        selectedReasoningEffort.value = null
      }
      return
    }
    if (
      selectedReasoningEffort.value !== null &&
      !model.reasoning_levels.includes(selectedReasoningEffort.value)
    ) {
      selectedReasoningEffort.value = model.default_effort
    }
  },
  { immediate: true },
)

/** 上下文用量派生统计（缺失时不渲染圆环，不编造估算值）。 */
const usageStats = computed(() => {
  if (!hasRenderableUsage(props.usage)) return null
  const used = Math.max(0, props.usage.used_tokens)
  const total = props.usage.total_tokens
  const remaining = Math.max(0, total - used)
  const ratio = Math.min(1, used / total)
  const percent = Math.round(ratio * 100)
  const cached =
    typeof props.usage.cached_tokens === 'number' && Number.isFinite(props.usage.cached_tokens)
      ? Math.max(0, props.usage.cached_tokens)
      : null
  const cacheHitRate =
    cached !== null && used > 0 ? `${Math.min(100, (cached / used) * 100).toFixed(1)}%` : null

  const toneColor =
    percent >= 90
      ? 'var(--destructive)'
      : percent >= 75
        ? 'var(--warning)'
        : 'var(--primary)'

  // SVG 圆环半径 6.5，周长约 40.84
  const circumference = 2 * Math.PI * 6.5
  const dashOffset = circumference * (1 - ratio)

  return {
    used,
    total,
    remaining,
    percent,
    cached,
    cacheHitRate,
    toneColor,
    circumference,
    dashOffset,
  }
})

const canSubmit = computed(() => {
  if (props.disabled || props.sending || props.streaming) return false
  if (!text.value.trim()) return false
  if (!props.allowSubmitWithoutModel && !availableModels.value.length) return false
  return true
})

function handleModelSelect(event: Event) {
  const nextId = (event.target as HTMLSelectElement).value || null
  selectedModelId.value = nextId
  emit('change-model', nextId)
}

function handleReasoningSelect(event: Event) {
  const raw = (event.target as HTMLSelectElement).value
  const nextEffort = (raw || null) as ReasoningEffort | null
  selectedReasoningEffort.value = nextEffort
  emit('change-reasoning', nextEffort)
}

function handleSubmit() {
  if (!canSubmit.value) return
  emit('submit', text.value.trim())
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || isComposing.value) return
  event.preventDefault()
  handleSubmit()
}

function focusInput() {
  textareaRef.value?.focus()
}

onMounted(() => {
  if (props.autoFocus) focusInput()
})

defineExpose({
  /** 聚焦提问输入框。 */
  focus: focusInput,
})
</script>

<template>
  <div
    data-model-composer
    class="flex flex-col rounded-2xl border border-border bg-card shadow-[var(--as-shadow-panel)] transition-colors focus-within:border-primary/60 focus-within:ring-2 focus-within:ring-primary/15"
  >
    <div v-if="$slots.header" class="border-b border-border/70 px-3 pt-2.5 pb-2">
      <slot name="header" />
    </div>

    <div class="px-3.5 pt-3 pb-1.5">
      <textarea
        ref="textareaRef"
        v-model="text"
        rows="2"
        data-composer-input
        :placeholder="placeholder"
        :disabled="disabled || sending"
        class="w-full resize-none border-0 bg-transparent text-[14px] leading-[1.55] text-foreground outline-none placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:opacity-60"
        @keydown="handleKeydown"
        @compositionstart="isComposing = true"
        @compositionend="isComposing = false"
        @focus="emit('focus')"
        @blur="emit('blur')"
      />
    </div>

    <!-- 单行底栏：左前缀 + 右（模型、推理强度、上下文用量圆环、发送/取消） -->
    <div
      data-composer-footer
      class="flex flex-nowrap items-center justify-between gap-2 px-2.5 pt-1 pb-2.5 max-[760px]:flex-wrap"
    >
      <div class="flex min-w-0 items-center gap-1.5">
        <slot name="prefix" />
      </div>

      <div class="flex min-w-0 flex-nowrap items-center gap-1.5 max-[760px]:flex-wrap">
        <!-- 模型选择：仅列出 GET /api/v1/models 启用模型 -->
        <div
          v-if="availableModels.length"
          class="relative inline-flex items-center"
        >
          <Sparkles
            :size="13"
            class="pointer-events-none absolute left-2 text-primary"
            aria-hidden="true"
          />
          <select
            aria-label="选择模型"
            data-model-select
            :value="effectiveModelValue"
            :disabled="disabled || sending"
            class="h-7 max-w-[176px] appearance-none truncate rounded-lg border border-border bg-secondary pr-6 pl-6 text-[12px] font-medium text-foreground transition-colors hover:border-primary/40 focus-visible:outline-2 focus-visible:outline-ring disabled:opacity-60 max-[760px]:max-w-[140px]"
            @change="handleModelSelect"
          >
            <option v-for="model in availableModels" :key="model.id" :value="model.id">
              {{ model.display_name }}{{ model.is_default ? '（默认）' : '' }}
            </option>
          </select>
          <ChevronDown
            :size="12"
            class="pointer-events-none absolute right-1.5 text-muted-foreground"
            aria-hidden="true"
          />
        </div>
        <span
          v-else
          data-no-model-badge
          class="inline-flex h-7 items-center rounded-lg border border-danger-line bg-danger px-2 text-[11.5px] font-medium text-danger-ink"
        >
          无可用模型
        </span>

        <!-- 推理强度：仅展示所选模型支持的 reasoning_levels，为空时完全隐藏 -->
        <div
          v-if="availableReasoningLevels.length > 0"
          data-reasoning-wrapper
          class="relative inline-flex items-center"
        >
          <select
            aria-label="推理强度"
            data-reasoning-select
            :value="effectiveReasoningValue"
            :disabled="disabled || sending"
            class="h-7 appearance-none rounded-lg border border-border bg-secondary pr-6 pl-2.5 text-[12px] font-medium text-foreground transition-colors hover:border-primary/40 focus-visible:outline-2 focus-visible:outline-ring disabled:opacity-60"
            @change="handleReasoningSelect"
          >
            <option v-for="level in availableReasoningLevels" :key="level" :value="level">
              推理：{{ REASONING_EFFORT_LABELS[level] }}
            </option>
          </select>
          <ChevronDown
            :size="12"
            class="pointer-events-none absolute right-1.5 text-muted-foreground"
            aria-hidden="true"
          />
        </div>

        <!-- 上下文用量圆环：有真实用量时才显示，悬停或聚焦展示进度条与缓存命中 -->
        <div
          v-if="usageStats"
          data-usage-ring
          class="relative inline-flex items-center"
          @mouseenter="usageTooltipOpen = true"
          @mouseleave="usageTooltipOpen = false"
        >
          <button
            type="button"
            data-usage-trigger
            :aria-label="`上下文已用 ${usageStats.percent}%`"
            class="grid size-7 place-items-center rounded-lg border border-transparent text-muted-foreground transition-colors hover:border-border hover:bg-secondary focus-visible:outline-2 focus-visible:outline-ring"
            @focus="usageTooltipOpen = true"
            @blur="usageTooltipOpen = false"
          >
            <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
              <circle
                cx="9"
                cy="9"
                r="6.5"
                fill="none"
                stroke="var(--border)"
                stroke-width="2"
              />
              <circle
                cx="9"
                cy="9"
                r="6.5"
                fill="none"
                :stroke="usageStats.toneColor"
                stroke-width="2"
                stroke-linecap="round"
                :stroke-dasharray="usageStats.circumference"
                :stroke-dashoffset="usageStats.dashOffset"
                transform="rotate(-90 9 9)"
              />
            </svg>
          </button>

          <div
            v-if="usageTooltipOpen"
            role="tooltip"
            data-usage-tooltip
            class="as-pop-up absolute right-0 bottom-9 z-30 w-[236px] rounded-xl border border-border bg-popover p-3 text-[12px] text-popover-foreground shadow-[var(--as-shadow-popover)]"
          >
            <div class="mb-1.5 flex items-center justify-between font-semibold">
              <span>上下文用量</span>
              <span :style="{ color: usageStats.toneColor }">{{ usageStats.percent }}%</span>
            </div>
            <div class="mb-2.5 h-1.5 w-full overflow-hidden rounded-full bg-secondary">
              <div
                class="h-full rounded-full transition-all"
                :style="{
                  width: `${usageStats.percent}%`,
                  backgroundColor: usageStats.toneColor,
                }"
              />
            </div>
            <div class="grid grid-cols-3 gap-1.5 text-center">
              <div class="rounded-lg bg-secondary px-1.5 py-1">
                <div class="text-[10.5px] text-muted-foreground">已用</div>
                <div class="font-mono text-[11.5px] font-semibold">
                  {{ formatTokenCount(usageStats.used) }}
                </div>
              </div>
              <div class="rounded-lg bg-secondary px-1.5 py-1">
                <div class="text-[10.5px] text-muted-foreground">总量</div>
                <div class="font-mono text-[11.5px] font-semibold">
                  {{ formatTokenCount(usageStats.total) }}
                </div>
              </div>
              <div class="rounded-lg bg-secondary px-1.5 py-1">
                <div class="text-[10.5px] text-muted-foreground">剩余</div>
                <div class="font-mono text-[11.5px] font-semibold">
                  {{ formatTokenCount(usageStats.remaining) }}
                </div>
              </div>
            </div>
            <div
              v-if="usageStats.cached !== null"
              data-usage-cache
              class="mt-2 flex items-center justify-between border-t border-border pt-2 text-[11.5px] text-muted-foreground"
            >
              <span>缓存命中</span>
              <span class="font-mono font-semibold text-foreground">
                {{ formatTokenCount(usageStats.cached) }}
                <template v-if="usageStats.cacheHitRate">（{{ usageStats.cacheHitRate }}）</template>
              </span>
            </div>
          </div>
        </div>

        <!-- 发送 / 取消按钮 -->
        <Button
          v-if="streaming && canCancel"
          type="button"
          size="sm"
          variant="destructive"
          data-composer-cancel
          class="h-7 gap-1 rounded-lg px-2.5 text-[12px]"
          @click="emit('cancel')"
        >
          <Square :size="12" aria-hidden="true" />
          取消
        </Button>
        <Button
          v-else
          type="button"
          size="sm"
          data-composer-submit
          :disabled="!canSubmit"
          :aria-label="submitLabel"
          :aria-busy="sending"
          class="h-7 gap-1 rounded-lg px-2.5 text-[12px]"
          @click="handleSubmit"
        >
          <LoaderCircle v-if="sending" :size="13" class="animate-spin" aria-hidden="true" />
          <ArrowUp v-else :size="14" aria-hidden="true" />
          {{ sending ? '创建中…' : submitLabel }}
        </Button>
      </div>
    </div>
  </div>
</template>
