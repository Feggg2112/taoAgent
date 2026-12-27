<script setup lang="ts">
/**
 * 数据组件五态隔离容器（P-10）。
 *
 * 统一承载：未绑定提示、加载骨架屏与 >3s 排队提示、无数据覆盖（绝不显示 0）、
 * 无符合条件数据、单组件错误隔离（隐藏旧数据，按错误码呈现不同文案与操作），
 * 以及正常态的数据截至提示、核对复核标识、草稿预览提示条与“查看依据”入口。
 */

import { Button } from '@agent-studio/ui'
import {
  CalendarOff,
  CircleAlert,
  Clock,
  FileSearch,
  Info,
  RotateCw,
  SearchX,
  ShieldAlert,
  TriangleAlert,
  Wrench,
} from '@lucide/vue'
import { computed, watch } from 'vue'
import { clientProblem, isProblem } from '@/api/problem'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { errorGuide } from '@/components/error-guide'
import { useCountdown } from '@/composables/countdown'
import { formatDuration } from '@/lib/duration'
import { formatDateOnly } from '../format'
import type { PlanDataResponse, QueryContext, VerificationDiff } from '../types'

/** WidgetFrame 组件属性。 */
interface Props {
  /** 组件标题。 */
  title: string
  /** 当前取数上下文（用于判断草稿预览提示条可见性）。 */
  context: QueryContext
  /** 是否已完成数据绑定。 */
  bound: boolean
  /** 核对通过的安全数据（出错或触发整页级错误时恒为 `null`）。 */
  data: PlanDataResponse | null
  /** 原始请求错误对象。 */
  error: unknown
  /** 是否处于首次加载中。 */
  isLoading: boolean
  /** 是否处于请求进行中（含后台刷新）。 */
  isFetching: boolean
  /** 是否已超过 3 秒排队阈值。 */
  isSlow: boolean
  /** 是否处于错误态。 */
  isError: boolean
  /** 是否已触发整页级阻断错误（清空全部组件数据）。 @default false */
  pageBlocked?: boolean
  /** 访客只读模式：隐藏“查看依据”按钮与核对差异细节。 @default false */
  readonlyGuest?: boolean
  /** 加载骨架行数。 @default 3 */
  skeletonLines?: number
  /** 额外卡片样式类（例如指标卡强调底色）。 */
  cardClass?: string
  /** 额外内联样式（仅限 CSS 变量表达式）。 */
  cardStyle?: Record<string, string>
  /** 组件编号，用于焦点恢复定位。 */
  widgetId?: string
  /** 结果截断时的自定义提示文案（如环形图提示改用柱状图）。 */
  truncatedHint?: string
}

const props = withDefaults(defineProps<Props>(), {
  pageBlocked: false,
  readonlyGuest: false,
  skeletonLines: 3,
  cardClass: '',
})

const emit = defineEmits<{
  /** 用户点击重试或重新核对。 */
  retry: []
  /** 用户点击打开执行依据抽屉。 */
  openEvidence: [executionId: string]
}>()

defineSlots<{
  /** 正常态下的组件主体内容。 */
  default: () => unknown
  /** 标题栏右侧追加操作插槽。 */
  headerActions?: () => unknown
}>()

const problem = computed(() =>
  props.isError ? (isProblem(props.error) ? props.error : clientProblem('BAD_RESPONSE')) : null,
)
const guide = computed(() =>
  problem.value ? errorGuide(problem.value.code, problem.value.retryable) : null,
)

const { remaining, start } = useCountdown()
watch(problem, (val) => start(val?.retryAfter ?? null), { immediate: true })

/** 判定当前应渲染的五态视图。 */
const viewState = computed<
  'blocked' | 'unbound' | 'loading' | 'error' | 'no_coverage' | 'empty' | 'ready'
>(() => {
  if (props.pageBlocked) return 'blocked'
  if (!props.bound) return 'unbound'
  if (props.isError) return 'error'
  if (!props.data && (props.isLoading || props.isFetching)) return 'loading'
  if (!props.data) return 'loading'
  // 严格先判断无覆盖，绝不以 0 或空图表替代
  if (props.data.coverage?.state === 'none') return 'no_coverage'
  if (props.data.rows.length === 0) return 'empty'
  return 'ready'
})

/** 未核实场景下后端标记两次差异相同时给出额外排查建议。 */
const hasIdenticalDiffHint = computed(() => {
  const details = problem.value?.details
  if (!details) return false
  return Boolean(details.same_diff || details.identical_diff || details.diff_unchanged)
})

/** 非访客在核对失败错误中可预览的前几组差异。 */
const errorDiffPreview = computed<VerificationDiff[]>(() => {
  if (props.readonlyGuest || problem.value?.code !== 'VERIFICATION_FAILED') return []
  const raw = problem.value.details?.diff
  if (!Array.isArray(raw)) return []
  return (raw as VerificationDiff[]).slice(0, 5)
})

/** 核对失败或未核实错误附带的执行编号（用于打开完整核对依据）。 */
const errorExecutionId = computed<string | null>(() => {
  if (props.readonlyGuest || !problem.value) return null
  const id = problem.value.details?.execution_id
  return typeof id === 'string' && id ? id : null
})

/** 缺少核对依据时列出的未验证检查项。 */
const unverifiedItems = computed<string[]>(() => {
  if (problem.value?.code !== 'VERIFICATION_INSUFFICIENT') return []
  const raw = problem.value.details?.unverified
  if (!Array.isArray(raw)) return []
  return raw.map((item) => String(item)).filter(Boolean)
})

/** 是否展示重试/重新核对按钮。 */
const canRetry = computed(() => {
  if (!problem.value || !guide.value) return false
  if (
    problem.value.code === 'ACCESS_REVOKED' ||
    problem.value.code === 'VERIFICATION_FAILED' ||
    problem.value.code === 'VERIFICATION_INSUFFICIENT'
  ) {
    return false
  }
  return guide.value.action === 'retry' || problem.value.retryable
})

const retryLabel = computed(() => {
  if (remaining.value > 0) return `${formatDuration(remaining.value)}后可重试`
  if (props.isFetching) return '正在重新查询…'
  if (problem.value?.code === 'VERIFICATION_INCONCLUSIVE') return '重新核对'
  return '重试'
})

/** 仅草稿预览且非访客展示的非阻断数据提示（孤儿行 / 空输入行）。 */
const draftNotices = computed(() => {
  if (props.context.kind !== 'draft' || props.readonlyGuest || !props.data) return []
  return props.data.notices ?? []
})

/** 部分覆盖时的“数据截至”提示日期。 */
const partialLatestDate = computed(() => {
  if (props.data?.coverage?.state !== 'partial' || !props.data.coverage.latest) return null
  return formatDateOnly(props.data.coverage.latest)
})

/** 错误态对应语义图标。 */
const errorIcon = computed(() => {
  const code = problem.value?.code
  if (code === 'ACCESS_REVOKED') return ShieldAlert
  if (code === 'SOURCE_PAUSED') return Wrench
  if (guide.value?.tone === 'warn') return TriangleAlert
  return CircleAlert
})

/** 错误态是否采用琥珀警示风格（区别于红色失败风格）。 */
const isWarnError = computed(() => guide.value?.tone === 'warn')

const errorDetail = computed(() => {
  if (!problem.value || !guide.value) return ''
  return problem.value.detail === guide.value.title ? '' : problem.value.detail
})
</script>

<template>
  <section
    :data-widget-id="widgetId"
    :data-widget-state="viewState"
    tabindex="-1"
    class="flex h-full flex-col rounded-[14px] border border-border bg-card p-4 text-card-foreground shadow-[var(--as-shadow-card)] transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring"
    :class="cardClass"
    :style="cardStyle"
  >
    <header class="mb-3 flex flex-wrap items-center justify-between gap-2">
      <div class="flex min-w-0 flex-wrap items-center gap-2">
        <h3 class="m-0 truncate text-[13.5px] font-[660] text-foreground">
          {{ title }}
        </h3>
        <StatusBadge v-if="partialLatestDate" tone="info" :icon="Info">
          数据截至 {{ partialLatestDate }}
        </StatusBadge>
        <StatusBadge
          v-if="viewState === 'ready' && data?.rounds === 2"
          tone="info"
          title="首次核对不一致，已按最新数据完整重算并通过复核"
        >
          已复核
        </StatusBadge>
        <StatusBadge
          v-if="viewState === 'ready' && data?.read_mode === 'live'"
          tone="neutral"
          title="数据库依次读取最新数据，不保证两侧为同一时点"
        >
          实时直读
        </StatusBadge>
        <StatusBadge
          v-if="viewState === 'ready' && isFetching && isSlow"
          tone="info"
          :icon="Clock"
        >
          来源较忙，正在排队
        </StatusBadge>
      </div>
      <div class="flex shrink-0 items-center gap-1.5">
        <slot name="headerActions" />
        <Button
          v-if="viewState === 'ready' && !readonlyGuest && data?.execution_id"
          variant="ghost"
          size="mini"
          type="button"
          class="text-muted-foreground hover:text-primary"
          data-testid="open-evidence-btn"
          @click="emit('openEvidence', data.execution_id)"
        >
          <FileSearch :size="13" aria-hidden="true" />
          查看依据
        </Button>
      </div>
    </header>

    <!-- 整页级错误已触发：清空数据，等待外层整页拦截处理 -->
    <div
      v-if="viewState === 'blocked'"
      class="flex flex-1 flex-col items-center justify-center gap-1.5 rounded-[12px] border border-dashed border-border bg-secondary/50 px-4 py-6 text-center text-[12.5px] text-muted-foreground"
    >
      <Info :size="18" aria-hidden="true" />
      <span>页面状态已更新，原数据已清空</span>
    </div>

    <!-- 草稿中尚未绑定数据的组件占位 -->
    <div
      v-else-if="viewState === 'unbound'"
      class="flex flex-1 flex-col items-center justify-center gap-1.5 rounded-[12px] border border-dashed border-border bg-secondary/50 px-4 py-6 text-center text-[12.5px] text-muted-foreground"
    >
      <Info :size="18" aria-hidden="true" />
      <span>尚未绑定查询数据</span>
    </div>

    <!-- 状态 1：加载中（骨架屏 + >3s 来源排队提示） -->
    <div v-else-if="viewState === 'loading'" class="flex flex-1 flex-col justify-center gap-2.5">
      <div
        v-if="isSlow"
        role="status"
        data-testid="slow-queue-notice"
        class="flex items-center gap-2 rounded-[10px] border border-info-line bg-info px-3 py-2 text-[12px] text-info-ink"
      >
        <Clock :size="14" class="shrink-0" aria-hidden="true" />
        <span>来源较忙，正在排队</span>
      </div>
      <SkeletonBlock :lines="skeletonLines" :line-height="14" label="正在查询数据" />
    </div>

    <!-- 状态 2：组件级错误隔离（严禁展示旧数据） -->
    <div
      v-else-if="viewState === 'error' && problem && guide"
      role="alert"
      :data-error-code="problem.code"
      class="flex flex-1 flex-col items-center justify-center gap-2 rounded-[12px] border px-4 py-5 text-center"
      :class="
        isWarnError
          ? 'border-warn-line bg-warn text-warn-ink'
          : 'border-danger-line bg-danger text-danger-ink'
      "
    >
      <component :is="errorIcon" :size="20" :stroke-width="1.8" aria-hidden="true" />
      <p class="m-0 text-[13.5px] font-[680]">{{ guide.title }}</p>
      <p v-if="errorDetail" class="m-0 max-w-[420px] text-[12px] leading-[1.55]">
        {{ errorDetail }}
      </p>
      <p
        v-if="problem.code === 'VERIFICATION_INCONCLUSIVE' && hasIdenticalDiffHint"
        class="m-0 max-w-[420px] text-[12px] font-medium"
      >
        两次差异相同，建议先检查关联关系和计算口径
      </p>

      <!-- 缺少核对依据（GAP-04）：逐条列出未验证项，不显示数字 -->
      <ul
        v-if="unverifiedItems.length"
        class="m-0 mt-1 flex w-full max-w-[420px] list-disc flex-col gap-1 rounded-[8px] border border-warn-line bg-card/80 py-2 pr-3 pl-6 text-left text-[12px] text-foreground"
      >
        <li v-for="(item, idx) in unverifiedItems" :key="idx">{{ item }}</li>
      </ul>

      <!-- 非访客核对失败差异摘要 -->
      <div
        v-if="errorDiffPreview.length"
        class="mt-1 w-full max-w-[480px] overflow-x-auto rounded-[8px] border border-danger-line bg-card/90 text-left text-[11.5px] text-foreground"
      >
        <table class="w-full border-collapse">
          <thead>
            <tr class="border-b border-border bg-secondary text-muted-foreground">
              <th class="px-2.5 py-1.5 font-medium">分组</th>
              <th class="px-2.5 py-1.5 font-medium">指标</th>
              <th class="px-2.5 py-1.5 text-right font-medium">独立基准</th>
              <th class="px-2.5 py-1.5 text-right font-medium">主查询</th>
              <th class="px-2.5 py-1.5 text-right font-medium">差额</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="(row, rIdx) in errorDiffPreview" :key="rIdx">
              <tr
                v-for="(val, vIdx) in row.values"
                :key="`${rIdx}-${vIdx}`"
                class="border-b border-border last:border-b-0"
              >
                <td class="px-2.5 py-1.5">{{ row.group.length ? row.group.join(' / ') : '总计' }}</td>
                <td class="px-2.5 py-1.5">{{ val.label }}</td>
                <td class="px-2.5 py-1.5 text-right tabular-nums">{{ val.baseline ?? '—' }}</td>
                <td class="px-2.5 py-1.5 text-right tabular-nums">{{ val.actual ?? '—' }}</td>
                <td class="px-2.5 py-1.5 text-right font-medium text-danger-ink tabular-nums">
                  {{ val.delta ?? '—' }}
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>

      <div class="mt-1 flex flex-wrap items-center justify-center gap-2 empty:hidden">
        <Button
          v-if="canRetry"
          variant="outline"
          size="sm"
          type="button"
          :disabled="isFetching || remaining > 0"
          data-testid="widget-retry-btn"
          @click="emit('retry')"
        >
          <RotateCw :size="13" :class="isFetching && 'animate-spin'" aria-hidden="true" />
          {{ retryLabel }}
        </Button>
        <Button
          v-if="errorExecutionId"
          variant="outline"
          size="sm"
          type="button"
          @click="emit('openEvidence', errorExecutionId)"
        >
          <FileSearch :size="13" aria-hidden="true" />
          查看核对依据
        </Button>
      </div>
    </div>

    <!-- 状态 3：无数据覆盖（coverage.state === 'none'），严禁展示 0 -->
    <div
      v-else-if="viewState === 'no_coverage'"
      role="status"
      data-testid="widget-no-coverage"
      class="flex flex-1 flex-col items-center justify-center gap-1.5 rounded-[12px] border border-dashed border-border bg-secondary/55 px-4 py-6 text-center"
    >
      <CalendarOff :size="20" class="text-muted-foreground" aria-hidden="true" />
      <p class="m-0 text-[13px] font-[620] text-foreground">该时段暂无数据</p>
      <p v-if="data?.coverage?.latest" class="m-0 text-[12px] text-muted-foreground">
        最新数据截至 {{ formatDateOnly(data.coverage.latest) }}
      </p>
    </div>

    <!-- 状态 4：无符合条件数据（rows.length === 0 且非无覆盖），区别于 0 -->
    <div
      v-else-if="viewState === 'empty'"
      role="status"
      data-testid="widget-empty-rows"
      class="flex flex-1 flex-col items-center justify-center gap-1.5 rounded-[12px] border border-dashed border-border bg-secondary/55 px-4 py-6 text-center"
    >
      <SearchX :size="20" class="text-muted-foreground" aria-hidden="true" />
      <p class="m-0 text-[13px] font-[620] text-foreground">没有符合条件的数据</p>
    </div>

    <!-- 状态 5：正常态 -->
    <div v-else class="flex min-h-0 flex-1 flex-col gap-2.5">
      <!-- 截断提示 -->
      <div
        v-if="data?.truncated"
        role="status"
        class="flex items-center gap-1.5 rounded-[9px] border border-warn-line bg-warn px-2.5 py-1.5 text-[12px] text-warn-ink"
      >
        <TriangleAlert :size="14" class="shrink-0" aria-hidden="true" />
        <span>{{ truncatedHint || '结果仅展示前若干组，总计按全部数据计算' }}</span>
      </div>

      <!-- 草稿预览非阻断提示（孤儿行 / 空输入行） -->
      <div v-if="draftNotices.length" class="flex flex-col gap-1.5" data-testid="draft-notices">
        <div
          v-for="(notice, idx) in draftNotices"
          :key="`${notice.kind}-${idx}`"
          role="status"
          class="flex items-start gap-1.5 rounded-[9px] border border-warn-line bg-warn px-2.5 py-1.5 text-[12px] text-warn-ink"
        >
          <Info :size="14" class="mt-0.5 shrink-0" aria-hidden="true" />
          <div class="min-w-0 flex-1">
            <span>{{ notice.message }}</span>
            <span class="ml-1.5 opacity-85">
              （{{ notice.rows }} 行<template v-if="notice.amount">，金额 {{ notice.amount }}</template>）
            </span>
          </div>
        </div>
      </div>

      <div class="min-h-0 flex-1">
        <slot />
      </div>
    </div>
  </section>
</template>
