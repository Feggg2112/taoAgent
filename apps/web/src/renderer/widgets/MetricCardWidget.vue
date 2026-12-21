<script setup lang="ts">
/**
 * 指标卡平权组件（高保真 MetricCard）：
 * - 按全部命中明细计算核心 KPI，不受明细表分页影响；
 * - 语义图标（销售额 Wallet / 订单数 ShoppingBag / 其它 Target）+ 大号等宽数字 + 口径副标签；
 * - 右下角四色交响迷你趋势面积图（.spark），按节点稳定取 --c1 / --c3 / --c4。
 */
import { Button } from '@agent-studio/ui'
import { AlertTriangle, RefreshCw, ShoppingBag, Target, Wallet } from '@lucide/vue'
import { computed, inject, ref, useId, watch } from 'vue'
import type { MetricCardNode } from '@/protocol'
import { DASHBOARD_RUNTIME_KEY, formatMetricNumber } from '../runtime'

interface Props {
  /** 指标卡节点配置。 */
  node: MetricCardNode
}

const props = defineProps<Props>()
const runtime = inject(DASHBOARD_RUNTIME_KEY)
const uid = useId()

const loading = ref(false)
const errorMessage = ref('')
const rawValue = ref<number | string | boolean | null>(null)
const matchedRows = ref<number>(0)

const isDesign = computed(() => runtime?.mode.value === 'design')
const datasetId = computed(() => runtime?.resolveDatasetId(props.node) ?? null)
const bindingIssues = computed(() => runtime?.issuesByNode.value.get(props.node.id) ?? [])

const displayTitle = computed(() => props.node.props.label || props.node.title || '指标汇总')

const semanticIcon = computed(() => {
  const t = `${displayTitle.value}${props.node.props.field || ''}`
  if (/销售|金额|收入|营收|利润/.test(t)) return Wallet
  if (/订单|笔数|数量|单量/.test(t)) return ShoppingBag
  return Target
})

const opLabelMap: Record<string, string> = {
  sum: '求和',
  avg: '平均值',
  count: '计数',
  distinct: '去重计数',
  min: '最小值',
  max: '最大值',
}

const subtitleCaption = computed(() => {
  const field = props.node.props.field || '全部记录'
  const opText = opLabelMap[props.node.props.op] || props.node.props.op
  return `${field} · ${opText} · ${matchedRows.value.toLocaleString('zh-CN')} 笔`
})

// 按节点 ID 哈希稳定映射到 --c1 / --c3 / --c4 与 3 套曲线形态
const sparkVisual = computed(() => {
  let hash = 0
  for (let i = 0; i < props.node.id.length; i++) {
    hash = (hash * 31 + props.node.id.charCodeAt(i)) % 97
  }
  const presets = [
    {
      color: 'var(--c1)',
      line: 'M12 136 C82 118, 128 86, 196 94 C264 102, 326 42, 400 54 C446 62, 472 28, 492 22',
      area: 'M12 136 C82 118, 128 86, 196 94 C264 102, 326 42, 400 54 C446 62, 472 28, 492 22 L492 178 L12 178 Z',
    },
    {
      color: 'var(--c3)',
      line: 'M12 122 C90 144, 152 68, 232 76 C308 84, 360 112, 424 58 C456 32, 476 42, 492 30',
      area: 'M12 122 C90 144, 152 68, 232 76 C308 84, 360 112, 424 58 C456 32, 476 42, 492 30 L492 178 L12 178 Z',
    },
    {
      color: 'var(--c4)',
      line: 'M12 142 C88 106, 146 124, 214 82 C292 36, 356 88, 424 44 C454 26, 476 34, 492 18',
      area: 'M12 142 C88 106, 146 124, 214 82 C292 36, 356 88, 424 44 C454 26, 476 34, 492 18 L492 178 L12 178 Z',
    },
  ]
  return presets[hash % presets.length]
})

const formattedValue = computed(() =>
  formatMetricNumber(rawValue.value, {
    decimals: props.node.props.decimals ?? 2,
    prefix: props.node.props.prefix ?? '',
    suffix: props.node.props.suffix ?? '',
  }),
)

async function fetchMetric() {
  if (!runtime) return
  if (bindingIssues.value.length > 0) {
    errorMessage.value = bindingIssues.value[0].message
    return
  }
  if (!datasetId.value) {
    errorMessage.value = '尚未绑定有效数据集'
    return
  }
  loading.value = true
  errorMessage.value = ''
  try {
    const filters = runtime.getEffectiveFilters(props.node, props.node.props.fixedFilters)
    const label = displayTitle.value
    const res = await runtime.dataAdapter.value.query(datasetId.value, {
      filters,
      groupBy: [],
      metrics: [{ op: props.node.props.op, field: props.node.props.field ?? null, label }],
      page: 1,
      pageSize: 1,
    })
    rawValue.value = res.summary?.totals?.[0] ?? res.rows?.[0]?.[0] ?? null
    matchedRows.value = res.summary?.count ?? 0
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : '指标查询失败'
  } finally {
    loading.value = false
  }
}

watch(
  () => [
    runtime?.queryEpoch.value,
    datasetId.value,
    props.node.props.op,
    props.node.props.field,
    props.node.props.fixedFilters,
    bindingIssues.value,
  ],
  () => {
    void fetchMetric()
  },
  { immediate: true, deep: true },
)
</script>

<template>
  <div
    class="relative flex h-full flex-col justify-between overflow-hidden rounded-[14px] border border-border bg-card px-[17px] py-[15px] shadow-[var(--as-shadow-card)]"
  >
    <div class="flex items-center gap-1.5" :class="isDesign && 'pl-5 pr-6'">
      <component :is="semanticIcon" :size="15" class="shrink-0 text-primary" />
      <span class="truncate text-[13.5px] font-medium text-muted-foreground">
        {{ displayTitle }}
      </span>
      <span
        v-if="props.node.props.trendText && !errorMessage"
        class="ml-auto shrink-0 rounded-[6px] bg-accent px-1.5 py-0.5 text-[11px] font-medium text-primary"
      >
        {{ props.node.props.trendText }}
      </span>
    </div>

    <div v-if="loading" class="my-3 h-8 w-2/3 animate-pulse rounded-md bg-secondary" />

    <div v-else-if="errorMessage" class="as-err-box mt-2.5 flex flex-col gap-2">
      <div class="flex items-start gap-1.5">
        <AlertTriangle :size="14" class="mt-0.5 shrink-0" />
        <span class="break-words">{{ errorMessage }}</span>
      </div>
      <div v-if="bindingIssues.length === 0">
        <Button type="button" variant="outline" size="mini" @click.stop="fetchMetric">
          <RefreshCw :size="12" />
          <span>重试</span>
        </Button>
      </div>
    </div>

    <div v-else class="relative z-[1] flex flex-col">
      <div
        class="my-2.5 truncate text-[clamp(20px,1.85vw,29px)] leading-[1.28] font-[660] tracking-[-0.8px] text-foreground tabular-nums"
      >
        {{ formattedValue }}
      </div>
      <div class="truncate text-xs text-muted-foreground">
        {{ subtitleCaption }}
      </div>
    </div>

    <!-- 右下角四色交响迷你趋势图 (.spark) -->
    <svg
      v-if="!loading && !errorMessage"
      viewBox="0 0 500 180"
      class="pointer-events-none absolute right-3 bottom-[11px] w-[34%] max-w-[116px]"
      aria-hidden="true"
    >
      <defs>
        <linearGradient :id="`spark-grad-${uid}`" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" :style="{ stopColor: sparkVisual.color, stopOpacity: 0.28 }" />
          <stop offset="100%" :style="{ stopColor: sparkVisual.color, stopOpacity: 0.01 }" />
        </linearGradient>
      </defs>
      <path :d="sparkVisual.area" :fill="`url(#spark-grad-${uid})`" />
      <path
        :d="sparkVisual.line"
        fill="none"
        :style="{ stroke: sparkVisual.color }"
        stroke-width="8"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </svg>
  </div>
</template>
