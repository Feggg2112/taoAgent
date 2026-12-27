<script setup lang="ts">
/**
 * 指标卡组件（`kpi`）。
 *
 * 绑定计划总计行（`rows: 'total'`）的单个数值输出，采用纯字符串十进制格式化
 * 避免 JS 浮点丢精度；支持 `prefix`/`suffix`/`accent`/`tone`，非访客点击可查看执行依据。
 */

import { computed } from 'vue'
import type { KpiWidget } from '@/protocol'
import WidgetFrame from '../components/WidgetFrame.vue'
import { formatCell } from '../format'
import { accentCssVar } from '../theme'
import { useRendererRuntime, type ParamMap } from '../types'
import { usePlanQuery } from '../usePlanQuery'

/** KpiWidget 组件属性。 */
interface Props {
  /** 指标卡组件定义。 */
  widget: KpiWidget
  /** 所在页签编号（下钻面板内为 `null`）。 */
  pageId?: string | null
  /** 下钻面板传入的参数覆盖。 */
  paramOverride?: ParamMap | null
  /** 取数目的。 @default 'render' */
  purpose?: 'render' | 'drill'
}

const props = withDefaults(defineProps<Props>(), {
  pageId: null,
  paramOverride: null,
  purpose: 'render',
})

const runtime = useRendererRuntime('KpiWidget')

const resolvedParams = computed(() =>
  runtime.interaction.resolveWidgetParams(props.widget.id, props.pageId, props.paramOverride),
)

const query = usePlanQuery({
  context: runtime.context,
  planId: () => props.widget.binding?.plan_id,
  params: resolvedParams,
  purpose: () => props.purpose,
  enabled: () => Boolean(props.widget.binding?.plan_id) && !runtime.pageErrorCode.value,
  onPageError: (code) => runtime.reportPageError(code),
})

const accentColor = computed(() => accentCssVar(props.widget.props.accent))

/** `tone === 'soft'` 时用强调色混入卡片底色，纯 CSS 变量表达。 */
const cardStyle = computed<Record<string, string>>((): Record<string, string> => {
  if (props.widget.props.tone !== 'soft') return {}
  return {
    background: `color-mix(in srgb, ${accentColor.value} 8%, var(--card))`,
    borderColor: `color-mix(in srgb, ${accentColor.value} 28%, var(--border))`,
  }
})

/** 查找绑定输出对应的列索引与列元信息。 */
const targetColumn = computed(() => {
  const data = query.data.value
  const outputId = props.widget.binding?.value
  if (!data || !outputId) return null
  const index = data.columns.findIndex((c) => c.id === outputId)
  if (index < 0) return null
  return { index, column: data.columns[index]! }
})

/** 格式化后的总计值文案（原始字符串直出，空值为 `—` 绝不显示 `0`）。 */
const formattedValue = computed(() => {
  const data = query.data.value
  const target = targetColumn.value
  if (!data || !target) return '—'
  const raw = data.totals ? data.totals[target.index] : null
  return formatCell(raw, target.column, {
    prefix: props.widget.props.prefix,
    suffix: props.widget.props.suffix,
    includeUnit: !props.widget.props.prefix,
  })
})

const canOpenEvidence = computed(
  () => !runtime.readonlyGuest.value && Boolean(query.data.value?.execution_id),
)

function onClickValue(): void {
  const execId = query.data.value?.execution_id
  if (canOpenEvidence.value && execId) {
    runtime.openEvidence(execId)
  }
}
</script>

<template>
  <WidgetFrame
    :title="widget.props.title"
    :context="runtime.context.value"
    :bound="Boolean(widget.binding?.plan_id)"
    :data="query.data.value"
    :error="query.error.value"
    :is-loading="query.isLoading.value"
    :is-fetching="query.isFetching.value"
    :is-slow="query.isSlow.value"
    :is-error="query.isError.value"
    :page-blocked="Boolean(runtime.pageErrorCode.value)"
    :readonly-guest="runtime.readonlyGuest.value"
    :skeleton-lines="2"
    :card-style="cardStyle"
    :widget-id="widget.id"
    data-widget-type="kpi"
    @retry="query.refetch()"
    @open-evidence="runtime.openEvidence($event)"
  >
    <div class="flex h-full flex-col justify-center gap-1.5 py-1">
      <button
        v-if="canOpenEvidence"
        type="button"
        data-testid="kpi-value-trigger"
        class="group inline-flex w-fit max-w-full items-baseline gap-1 rounded-lg text-left transition-opacity hover:opacity-85 focus-visible:ring-2 focus-visible:ring-ring"
        title="点击查看本次执行依据"
        @click="onClickValue"
      >
        <span
          class="truncate text-[clamp(22px,2vw,28px)] leading-[1.15] font-[720] tracking-[-0.025em] tabular-nums"
          :style="{ color: accentColor }"
          data-testid="kpi-value"
        >
          {{ formattedValue }}
        </span>
      </button>
      <div
        v-else
        class="truncate text-[clamp(22px,2vw,28px)] leading-[1.15] font-[720] tracking-[-0.025em] tabular-nums"
        :style="{ color: accentColor }"
        data-testid="kpi-value"
      >
        {{ formattedValue }}
      </div>
      <p
        v-if="targetColumn?.column.label && targetColumn.column.label !== widget.props.title"
        class="m-0 text-[12px] text-muted-foreground"
      >
        {{ targetColumn.column.label }}
      </p>
    </div>
  </WidgetFrame>
</template>
