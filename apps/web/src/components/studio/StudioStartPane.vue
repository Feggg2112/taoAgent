<script setup lang="ts">
/**
 * Bento-Weave 06-F 开始创作台子视图（`/studio` 默认视图）：
 * - 严格锁定一屏容器 + 48px 径向网格与双极光柔光背景；
 * - 左侧 7 份：四色斜切光栅导语 + `1+2` 多色动态 SVG 情景卡片；
 * - 右侧 5 份：06-F 就绪数据上下文仪器舱 + 瑞士编号最近工作台账；
 * - 底部锚定四色光栅指令舱：支持拖拽上传、置顶固定+局部滚动附件浮层与智能体切换。
 */
import { Button } from '@agent-studio/ui'
import {
  ArrowRight,
  ArrowUp,
  ArrowUpRight,
  Bot,
  Check,
  ChevronDown,
  Database,
  FileSpreadsheet,
  Paperclip,
  Sparkles,
  Upload,
} from '@lucide/vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import type { DashboardRecord, PlatformAgentRecord, PlatformDatasetRecord } from '@/api/client'
import BrandMark from '@/components/BrandMark.vue'
import { SAMPLE_DATASET_DESCRIPTOR, SAMPLE_DATASET_ID } from '@/protocol'

interface Props {
  /** 当前已选数据集 ID（含内置示例 ID）。 */
  selectedDatasetId: string
  /** 当前已选智能体 ID（空表示默认）。 */
  selectedAgentId: string
  /** 用户可用的全部数据集列表（个人文件 + 系统开放数据集）。 */
  datasets: PlatformDatasetRecord[]
  /** 可用智能体列表（个人 + 系统内置）。 */
  agents: PlatformAgentRecord[]
  /** 个人看板列表（用于最近工作台账）。 */
  dashboards: DashboardRecord[]
  /** 是否已登录。 */
  isAuthenticated: boolean
  /** 文件是否正在上传解析中。 */
  uploading: boolean
}

const props = defineProps<Props>()

const emit = defineEmits<{
  /** 切换当前挂载的数据集 ID。 */
  'update:selectedDatasetId': [id: string]
  /** 切换当前选用的智能体 ID。 */
  'update:selectedAgentId': [id: string]
  /** 发起创作或打开空白画布。 */
  startDashboard: [prompt: string, blank: boolean]
  /** 打开指定看板编辑器。 */
  openDashboard: [id: string]
  /** 切换 Studio 左侧导航页签。 */
  switchTab: [tab: 'dashboards' | 'files']
  /** 触发选择文件上传。 */
  triggerUpload: []
  /** 直接拖入文件到指令舱上传。 */
  dropFile: [file: File]
}>()

const promptText = ref('')
const isComposing = ref(false)
const dragOver = ref(false)
const openPop = ref<'' | 'attach' | 'agent'>('')
const dockRef = ref<HTMLElement | null>(null)

const quickPrompts = [
  '按月分析销售经营总览，展示核心指标与月度趋势图',
  '新增按地区环形占比图，增加客户搜索框并加粗金额列',
  '拆解各渠道毛利与订单分布，生成双页复盘看板',
] as const

const fieldDotColors = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c4)'] as const

const activeDatasetSummary = computed(() => {
  if (props.selectedDatasetId === SAMPLE_DATASET_ID) {
    return {
      id: SAMPLE_DATASET_ID,
      name: SAMPLE_DATASET_DESCRIPTOR.name,
      badge: '示例就绪',
      isSystem: false,
      fieldCount: SAMPLE_DATASET_DESCRIPTOR.allowedColumns.length,
      fields: SAMPLE_DATASET_DESCRIPTOR.allowedColumns,
    }
  }
  const found = props.datasets.find((d) => d.id === props.selectedDatasetId)
  if (!found) {
    return {
      id: SAMPLE_DATASET_ID,
      name: SAMPLE_DATASET_DESCRIPTOR.name,
      badge: '示例就绪',
      isSystem: false,
      fieldCount: SAMPLE_DATASET_DESCRIPTOR.allowedColumns.length,
      fields: SAMPLE_DATASET_DESCRIPTOR.allowedColumns,
    }
  }
  return {
    id: found.id,
    name: found.name,
    badge: found.isSystem ? '开放库' : '就绪',
    isSystem: found.isSystem,
    fieldCount: found.allowedColumns.length,
    fields: found.allowedColumns,
  }
})

const activeAgentName = computed(() => {
  if (!props.selectedAgentId) {
    return props.agents[0]?.name || '默认分析助手'
  }
  return props.agents.find((a) => a.id === props.selectedAgentId)?.name || '默认分析助手'
})

const personalDatasets = computed(() => props.datasets.filter((d) => !d.isSystem))
const systemDatasets = computed(() => props.datasets.filter((d) => d.isSystem))

function formatShortTime(iso: string) {
  return iso.slice(5, 16).replace('T', ' ')
}

function statusPillInfo(item: DashboardRecord) {
  if (item.publishStatus === 'published') return { text: `V${item.revision} 已发布`, cls: 'pub' }
  if (item.publishStatus === 'published_with_draft') {
    return { text: `V${item.revision} · 有修改`, cls: 'dirty-dot' }
  }
  return { text: '草稿', cls: '' }
}

function submitPrompt() {
  const text = promptText.value.trim()
  if (!text) return
  promptText.value = ''
  openPop.value = ''
  emit('startDashboard', text, false)
}

function onTextareaKeydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !isComposing.value) {
    event.preventDefault()
    submitPrompt()
  }
}

function onComposerDrop(event: DragEvent) {
  dragOver.value = false
  const file = event.dataTransfer?.files?.[0]
  if (file) emit('dropFile', file)
}

function handleDocumentClick(event: MouseEvent) {
  if (!openPop.value) return
  const target = event.target as Node | null
  if (dockRef.value && target && !dockRef.value.contains(target)) {
    openPop.value = ''
  }
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && openPop.value) {
    openPop.value = ''
  }
}

onMounted(() => {
  document.addEventListener('click', handleDocumentClick)
  document.addEventListener('keydown', handleKeydown)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', handleDocumentClick)
  document.removeEventListener('keydown', handleKeydown)
})
</script>

<template>
  <section
    class="as-anim-view relative flex h-full min-h-0 flex-col justify-between overflow-hidden"
  >
    <!-- 环境网格与四色双极光柔光背景 -->
    <div class="as-studio-ambient" aria-hidden="true">
      <div class="as-aurora-orb" />
      <div class="as-aurora-orb secondary" />
    </div>

    <!-- 上部垂直居中 7:5 非对称创作舞台（局部细滚动条） -->
    <div
      class="as-thin-scroll relative z-[1] mx-auto flex min-h-0 w-[min(100%,1120px)] flex-1 flex-col justify-center overflow-y-auto px-[clamp(18px,3.2vw,36px)] pt-[clamp(12px,2vh,22px)] pb-1.5"
    >
      <div
        class="grid grid-cols-[minmax(0,1.35fr)_minmax(296px,0.95fr)] items-stretch gap-[clamp(16px,2.2vw,26px)] max-[1040px]:grid-cols-1"
      >
        <!-- 左侧 7 份：四色光栅导语 + 1+2 多色动态情景矩阵 -->
        <div class="flex min-w-0 flex-col justify-between gap-3.5">
          <div class="group flex flex-col items-start gap-[7px]">
            <div
              class="inline-flex items-center gap-[9px] text-[11.5px] font-bold tracking-[0.08em] uppercase text-muted-foreground"
            >
              <span class="as-louver-bars" aria-hidden="true"> <i /><i /><i /><i /> </span>
              <span>BENTO-WEAVE STUDIO · 语义建模与 12 列平权画布</span>
            </div>
            <h1
              class="text-[clamp(22px,2.35vw,29px)] leading-[1.24] font-[760] tracking-[-0.035em] text-foreground"
            >
              把业务表格编织为
              <span
                class="bg-[linear-gradient(112deg,var(--c1)_0%,var(--c2)_52%,var(--c3)_100%)] bg-clip-text text-transparent"
              >
                可交互经营看板
              </span>
            </h1>
            <p class="text-[13.2px] leading-[1.55] text-muted-foreground">
              原地挂载 Excel / CSV 或开放数据集，自然语言生成多页看板并在 12 列栅格中自由微调。
            </p>
          </div>

          <!-- 1 + 2 非对称 Bento 多色动态场景卡片 -->
          <div class="grid grid-cols-2 gap-[11px] max-[1040px]:grid-cols-1">
            <!-- 卡片 01（Wide · 跨 2 列） -->
            <button
              type="button"
              class="group/card relative col-span-2 flex cursor-pointer items-center justify-between gap-4 overflow-hidden rounded-[14px] border border-border bg-[color-mix(in_srgb,var(--card)_90%,transparent)] px-4 py-3.5 text-left backdrop-blur-[8px] transition-all duration-200 hover:-translate-y-[2.5px] hover:border-[color-mix(in_srgb,var(--c1)_52%,var(--border))] hover:bg-card hover:shadow-[0_12px_28px_color-mix(in_srgb,var(--c1)_11%,transparent)] max-[1040px]:col-span-1 max-[1040px]:flex-col max-[1040px]:items-stretch"
              @click="emit('startDashboard', quickPrompts[0], false)"
            >
              <div class="flex min-w-0 flex-1 flex-col gap-[5px]">
                <div
                  class="inline-flex items-center gap-1.5 text-[11px] font-bold tracking-[0.05em] text-muted-foreground"
                >
                  <b class="as-mono text-[var(--c1)]">01</b>
                  <span>KPI · 时间序列</span>
                  <ArrowUpRight
                    :size="14"
                    class="ml-auto opacity-35 -translate-x-[3px] transition-all duration-200 group-hover/card:translate-x-0 group-hover/card:opacity-100 group-hover/card:text-[var(--c1)]"
                  />
                </div>
                <strong class="text-[14px] font-semibold text-foreground">
                  趋势建模与经营总览
                </strong>
                <p class="text-[12.2px] leading-[1.48] text-muted-foreground">
                  自动编排主标题、组合筛选栏、核心 KPI 指标卡、月度销售趋势与订单明细表。
                </p>
              </div>
              <!-- 四色动态柱线复合微图（208×68） -->
              <div
                class="relative flex h-[68px] w-[208px] shrink-0 items-center justify-center overflow-hidden rounded-[10px] border border-[color-mix(in_srgb,var(--border)_78%,transparent)] bg-secondary px-2.5 py-1.5 max-[1040px]:w-full"
                aria-hidden="true"
              >
                <svg viewBox="0 0 188 54" class="h-full w-full overflow-visible">
                  <rect
                    v-for="(bar, bIdx) in [
                      { x: 6, y: 26, h: 24, c: 'var(--c1)', d: '0s' },
                      { x: 26, y: 20, h: 30, c: 'var(--c2)', d: '.22s' },
                      { x: 46, y: 28, h: 22, c: 'var(--c3)', d: '.44s' },
                      { x: 66, y: 14, h: 36, c: 'var(--c1)', d: '.66s' },
                      { x: 86, y: 18, h: 32, c: 'var(--c4)', d: '.88s' },
                      { x: 106, y: 10, h: 40, c: 'var(--c1)', d: '1.1s' },
                      { x: 126, y: 16, h: 34, c: 'var(--c2)', d: '1.32s' },
                      { x: 146, y: 8, h: 42, c: 'var(--c3)', d: '1.54s' },
                      { x: 166, y: 12, h: 38, c: 'var(--c4)', d: '1.76s' },
                    ]"
                    :key="bIdx"
                    :x="bar.x"
                    :y="bar.y"
                    width="12"
                    :height="bar.h"
                    rx="3"
                    :fill="bar.c"
                    opacity="0.32"
                    class="as-bp-wave-bar"
                    :style="{ animationDelay: bar.d }"
                  />
                  <path
                    d="M12 24 L32 18 L52 25 L72 13 L92 16 L112 9 L132 14 L152 6 L172 10"
                    fill="none"
                    stroke="var(--c1)"
                    stroke-width="2.2"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                  <circle cx="72" cy="13" r="3.2" fill="var(--c2)" />
                  <circle cx="152" cy="6" r="3.2" fill="var(--c4)" />
                </svg>
              </div>
            </button>

            <!-- 卡片 02 -->
            <button
              type="button"
              class="group/card relative flex cursor-pointer flex-col items-stretch gap-2 overflow-hidden rounded-[14px] border border-border bg-[color-mix(in_srgb,var(--card)_90%,transparent)] px-3.5 py-[13px] text-left backdrop-blur-[8px] transition-all duration-200 hover:-translate-y-[2.5px] hover:border-[color-mix(in_srgb,var(--c1)_52%,var(--border))] hover:bg-card hover:shadow-[0_12px_28px_color-mix(in_srgb,var(--c1)_11%,transparent)]"
              @click="emit('startDashboard', quickPrompts[1], false)"
            >
              <div
                class="relative flex h-[54px] shrink-0 items-center justify-center overflow-hidden rounded-[10px] border border-[color-mix(in_srgb,var(--border)_78%,transparent)] bg-secondary px-2.5 py-1.5"
                aria-hidden="true"
              >
                <svg viewBox="0 0 180 42" class="h-full w-full overflow-visible">
                  <g class="as-bp-orbit">
                    <circle
                      cx="24"
                      cy="21"
                      r="14"
                      fill="none"
                      stroke="var(--c1)"
                      stroke-width="5"
                      stroke-dasharray="34 56"
                    />
                    <circle
                      cx="24"
                      cy="21"
                      r="14"
                      fill="none"
                      stroke="var(--c3)"
                      stroke-width="5"
                      stroke-dasharray="24 66"
                      stroke-dashoffset="-36"
                    />
                    <circle
                      cx="24"
                      cy="21"
                      r="14"
                      fill="none"
                      stroke="var(--c4)"
                      stroke-width="5"
                      stroke-dasharray="18 72"
                      stroke-dashoffset="-62"
                    />
                  </g>
                  <rect x="52" y="8" width="66" height="6" rx="3" fill="var(--c1)" opacity="0.72" />
                  <rect
                    x="122"
                    y="8"
                    width="44"
                    height="6"
                    rx="3"
                    fill="var(--c2)"
                    opacity="0.55"
                  />
                  <rect
                    x="52"
                    y="19"
                    width="48"
                    height="6"
                    rx="3"
                    fill="var(--c3)"
                    opacity="0.72"
                  />
                  <rect
                    x="104"
                    y="19"
                    width="54"
                    height="6"
                    rx="3"
                    fill="var(--c4)"
                    opacity="0.55"
                  />
                  <rect x="52" y="30" width="84" height="5" rx="2.5" fill="var(--border)" />
                </svg>
              </div>
              <div class="flex min-w-0 flex-1 flex-col gap-[5px]">
                <div
                  class="inline-flex items-center gap-1.5 text-[11px] font-bold tracking-[0.05em] text-muted-foreground"
                >
                  <b class="as-mono text-[var(--c1)]">02</b>
                  <span>多维归因 · 实时检索</span>
                  <ArrowUpRight
                    :size="14"
                    class="ml-auto opacity-35 -translate-x-[3px] transition-all duration-200 group-hover/card:translate-x-0 group-hover/card:opacity-100 group-hover/card:text-[var(--c1)]"
                  />
                </div>
                <strong class="text-[14px] font-semibold text-foreground">
                  大区占比与客户检索
                </strong>
                <p class="text-[12.2px] leading-[1.48] text-muted-foreground">
                  拆解大区贡献占比，装配客户关键词搜索并加粗金额列。
                </p>
              </div>
            </button>

            <!-- 卡片 03 -->
            <button
              type="button"
              class="group/card relative flex cursor-pointer flex-col items-stretch gap-2 overflow-hidden rounded-[14px] border border-border bg-[color-mix(in_srgb,var(--card)_90%,transparent)] px-3.5 py-[13px] text-left backdrop-blur-[8px] transition-all duration-200 hover:-translate-y-[2.5px] hover:border-[color-mix(in_srgb,var(--c1)_52%,var(--border))] hover:bg-card hover:shadow-[0_12px_28px_color-mix(in_srgb,var(--c1)_11%,transparent)]"
              @click="emit('startDashboard', '', true)"
            >
              <div
                class="relative flex h-[54px] shrink-0 items-center justify-center overflow-hidden rounded-[10px] border border-[color-mix(in_srgb,var(--border)_78%,transparent)] bg-secondary px-2.5 py-1.5"
                aria-hidden="true"
              >
                <svg viewBox="0 0 180 42" class="h-full w-full overflow-visible">
                  <g class="as-bp-bento-shift">
                    <rect
                      x="6"
                      y="4"
                      width="52"
                      height="15"
                      rx="4"
                      fill="var(--c1)"
                      opacity="0.28"
                    />
                    <rect
                      x="64"
                      y="4"
                      width="106"
                      height="15"
                      rx="4"
                      fill="none"
                      stroke="var(--c2)"
                      stroke-width="1.5"
                      stroke-dasharray="4 3"
                    />
                  </g>
                  <g class="as-bp-bento-counter">
                    <rect
                      x="6"
                      y="23"
                      width="96"
                      height="15"
                      rx="4"
                      fill="var(--c3)"
                      opacity="0.28"
                    />
                    <rect
                      x="108"
                      y="23"
                      width="62"
                      height="15"
                      rx="4"
                      fill="var(--c4)"
                      opacity="0.32"
                    />
                  </g>
                </svg>
              </div>
              <div class="flex min-w-0 flex-1 flex-col gap-[5px]">
                <div
                  class="inline-flex items-center gap-1.5 text-[11px] font-bold tracking-[0.05em] text-muted-foreground"
                >
                  <b class="as-mono text-[var(--c1)]">03</b>
                  <span>12 列自由栅格</span>
                  <ArrowUpRight
                    :size="14"
                    class="ml-auto opacity-35 -translate-x-[3px] transition-all duration-200 group-hover/card:translate-x-0 group-hover/card:opacity-100 group-hover/card:text-[var(--c1)]"
                  />
                </div>
                <strong class="text-[14px] font-semibold text-foreground">
                  空白画布自由拼装
                </strong>
                <p class="text-[12.2px] leading-[1.48] text-muted-foreground">
                  进入纯净 12 列画布，按住左侧 12 类组件库直接拖入任意位置。
                </p>
              </div>
            </button>
          </div>
        </div>

        <!-- 右侧 5 份：06-F 就绪数据上下文仪器舱 + 瑞士编号最近工作台账 -->
        <div class="flex min-w-0 flex-col justify-between gap-[11px]">
          <!-- 06-F 就绪数据上下文仪器舱 -->
          <div
            class="as-brand-hover relative flex flex-col gap-2.5 overflow-hidden rounded-[15px] border border-border bg-card px-[15px] py-[13px] shadow-[0_4px_18px_rgba(18,24,52,0.035)] transition-all duration-200 hover:border-[color-mix(in_srgb,var(--c1)_42%,var(--border))] hover:shadow-[0_10px_26px_color-mix(in_srgb,var(--c1)_9%,transparent)]"
          >
            <div class="flex items-center gap-3">
              <BrandMark :size="38" />
              <div class="min-w-0 flex-1">
                <div class="flex items-center gap-1.5">
                  <span class="truncate text-[14px] font-semibold text-foreground">
                    {{ activeDatasetSummary.name }}
                  </span>
                  <span
                    class="inline-flex shrink-0 items-center rounded-[6px] bg-accent px-1.5 py-0.5 text-[11px] font-semibold text-primary"
                  >
                    {{ activeDatasetSummary.badge }}
                  </span>
                </div>
                <p class="mt-0.5 truncate text-[12px] text-muted-foreground">
                  {{ activeDatasetSummary.fieldCount }} 个预检字段 · {{ activeAgentName }}
                </p>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="mini"
                class="shrink-0"
                @click="emit('switchTab', 'files')"
              >
                预览表
              </Button>
            </div>

            <div class="flex flex-wrap gap-[5px]">
              <span
                v-for="(field, fIdx) in activeDatasetSummary.fields.slice(0, 10)"
                :key="field"
                class="inline-flex items-center gap-1 rounded-[6px] border border-border bg-secondary px-2 py-0.5 text-[11.5px] text-muted-foreground"
              >
                <i
                  class="inline-block size-1.5 rounded-full"
                  :style="{ backgroundColor: fieldDotColors[fIdx % fieldDotColors.length] }"
                />
                {{ field }}
              </span>
            </div>
          </div>

          <!-- 瑞士编号最近工作台账 -->
          <div
            class="flex min-h-0 flex-1 flex-col gap-[7px] rounded-[15px] border border-border bg-[color-mix(in_srgb,var(--card)_92%,transparent)] px-3.5 py-3"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="text-xs font-semibold text-muted-foreground">最近工作看板</span>
              <button
                type="button"
                class="inline-flex cursor-pointer items-center gap-1 text-xs font-medium text-primary hover:underline"
                @click="emit('switchTab', 'dashboards')"
              >
                <span>全部（{{ dashboards.length }}）</span>
                <ArrowRight :size="12" />
              </button>
            </div>

            <div class="flex flex-1 flex-col gap-1.5">
              <!-- 未登录或暂无个人看板时提供一键体验内置示例 -->
              <button
                v-if="!isAuthenticated || dashboards.length === 0"
                type="button"
                class="flex w-full cursor-pointer items-center gap-2.5 rounded-[10px] border border-transparent bg-secondary px-2.5 py-2 text-left transition-all duration-150 hover:translate-x-[3px] hover:border-[color-mix(in_srgb,var(--c1)_48%,var(--border))] hover:bg-card"
                @click="emit('openDashboard', 'demo')"
              >
                <span
                  class="as-mono shrink-0 rounded-[6px] bg-accent px-1.5 py-[3px] text-[11.5px] font-bold text-[var(--c1)]"
                >
                  01
                </span>
                <div class="min-w-0 flex-1">
                  <div class="truncate text-[13px] font-semibold text-foreground">
                    2026 年度销售经营看板
                  </div>
                  <div class="truncate text-[11.5px] text-muted-foreground">
                    内置多页示例 · 支持全部 12 类组件体验
                  </div>
                </div>
                <span class="as-status-badge pub">示例</span>
              </button>

              <button
                v-for="(item, idx) in dashboards.slice(0, 3)"
                :key="item.id"
                type="button"
                class="flex w-full cursor-pointer items-center gap-2.5 rounded-[10px] border border-transparent bg-secondary px-2.5 py-2 text-left transition-all duration-150 hover:translate-x-[3px] hover:border-[color-mix(in_srgb,var(--c1)_48%,var(--border))] hover:bg-card"
                @click="emit('openDashboard', item.id)"
              >
                <span
                  class="as-mono shrink-0 rounded-[6px] bg-accent px-1.5 py-[3px] text-[11.5px] font-bold text-[var(--c1)]"
                >
                  {{ String(idx + 1).padStart(2, '0') }}
                </span>
                <div class="min-w-0 flex-1">
                  <div class="truncate text-[13px] font-semibold text-foreground">
                    {{ item.title }}
                  </div>
                  <div class="truncate text-[11.5px] text-muted-foreground">
                    {{ formatShortTime(item.updatedAt) }} · 修订 v{{ item.revision }}
                  </div>
                </div>
                <span class="as-status-badge" :class="statusPillInfo(item).cls">
                  {{ statusPillInfo(item).text }}
                </span>
              </button>

              <p
                v-if="isAuthenticated && dashboards.length === 0"
                class="mt-auto pt-1 text-center text-[11.5px] text-muted-foreground"
              >
                在下方输入自然语言指令即可创建你的首个看板
              </p>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 底部锚定四色光栅指令舱（Bento-Weave Prism Dock） -->
    <div
      ref="dockRef"
      class="relative z-10 mx-auto w-[min(100%,1120px)] flex-none px-[clamp(18px,3.2vw,36px)] pt-1 pb-[15px]"
      @dragover.prevent="dragOver = true"
      @dragleave.self="dragOver = false"
      @drop.prevent="onComposerDrop"
    >
      <!-- 快捷指令条 -->
      <div class="mb-[7px] flex flex-wrap items-center gap-1.5">
        <span class="text-xs text-muted-foreground">快捷指令：</span>
        <button
          v-for="q in quickPrompts"
          :key="q"
          type="button"
          class="inline-flex cursor-pointer items-center gap-1 rounded-[7px] border border-border bg-card px-2 py-1 text-xs text-foreground transition-all hover:border-primary/55 hover:bg-accent hover:text-primary"
          @click="emit('startDashboard', q, false)"
        >
          <Sparkles :size="12" class="text-primary" />
          <span class="max-w-[230px] truncate">{{ q }}</span>
        </button>
      </div>

      <!-- 主指令输入舱 -->
      <div class="as-dock-composer px-[13px] py-[11px]" :class="{ 'drag-over': dragOver }">
        <textarea
          v-model="promptText"
          rows="2"
          placeholder="描述你想要的看板（例如：按地区和月份筛选，展示销售额 KPI、月度趋势与客户明细；或直接拖入 .xlsx / .csv 文件）"
          class="block max-h-[104px] min-h-[42px] w-full resize-none border-0 bg-transparent px-1 py-0.5 text-[14.2px] leading-[1.55] text-foreground placeholder:text-muted-foreground focus:outline-none"
          @compositionstart="isComposing = true"
          @compositionend="isComposing = false"
          @keydown="onTextareaKeydown"
        />

        <!-- 底栏：附件浮层 + 智能体浮层 + 生成主按钮 -->
        <div class="mt-2 flex flex-wrap items-center justify-between gap-2">
          <div class="flex flex-wrap items-center gap-1.5">
            <!-- 数据源附件胶囊与向上展开浮层（置顶固定上传 + 局部滚动列表） -->
            <div class="relative inline-flex">
              <button
                type="button"
                class="inline-flex max-w-[240px] cursor-pointer items-center gap-1.5 rounded-[8px] border border-[color-mix(in_srgb,var(--primary)_24%,transparent)] bg-accent px-[9px] py-1 text-[12.5px] font-medium text-primary transition-colors hover:border-primary/50"
                @click.stop="openPop = openPop === 'attach' ? '' : 'attach'"
              >
                <Paperclip :size="14" class="shrink-0" />
                <span class="truncate">{{ activeDatasetSummary.name }}</span>
                <ChevronDown :size="13" class="shrink-0 opacity-75" />
              </button>

              <div
                v-if="openPop === 'attach'"
                class="as-pop-layer as-pop-up absolute bottom-[calc(100%+8px)] left-0 w-[280px] p-1.5"
              >
                <!-- 置顶固定：永不滚走 -->
                <div class="as-pop-fixed">
                  <button
                    type="button"
                    class="as-pop-upload"
                    :disabled="uploading"
                    @click="
                      () => {
                        openPop = ''
                        emit('triggerUpload')
                      }
                    "
                  >
                    <Upload :size="14" />
                    <span>{{ uploading ? '上传并解析中…' : '上传 Excel / CSV' }}</span>
                  </button>
                  <div
                    class="px-2.5 pt-1.5 pb-0.5 text-[11px] font-semibold tracking-[0.03em] text-muted-foreground"
                  >
                    选择已有数据源
                  </div>
                </div>

                <!-- 局部滚动列表 -->
                <div class="as-pop-scroll">
                  <button
                    type="button"
                    class="flex w-full cursor-pointer items-center gap-2 rounded-[8px] px-2.5 py-[7px] text-left text-[13px] transition-colors hover:bg-accent hover:text-primary"
                    :class="
                      selectedDatasetId === SAMPLE_DATASET_ID
                        ? 'bg-accent font-semibold text-primary'
                        : 'text-foreground'
                    "
                    @click="
                      () => {
                        emit('update:selectedDatasetId', SAMPLE_DATASET_ID)
                        openPop = ''
                      }
                    "
                  >
                    <FileSpreadsheet :size="14" class="shrink-0" />
                    <span class="truncate">{{ SAMPLE_DATASET_DESCRIPTOR.name }}</span>
                    <span class="ml-auto text-[11px] text-muted-foreground">示例</span>
                    <Check
                      v-if="selectedDatasetId === SAMPLE_DATASET_ID"
                      :size="14"
                      class="shrink-0 text-primary"
                    />
                  </button>

                  <template v-if="personalDatasets.length > 0">
                    <div class="px-2.5 pt-2 pb-0.5 text-[11px] font-semibold text-muted-foreground">
                      个人文件
                    </div>
                    <button
                      v-for="ds in personalDatasets"
                      :key="ds.id"
                      type="button"
                      class="flex w-full cursor-pointer items-center gap-2 rounded-[8px] px-2.5 py-[7px] text-left text-[13px] transition-colors hover:bg-accent hover:text-primary"
                      :class="
                        selectedDatasetId === ds.id
                          ? 'bg-accent font-semibold text-primary'
                          : 'text-foreground'
                      "
                      @click="
                        () => {
                          emit('update:selectedDatasetId', ds.id)
                          openPop = ''
                        }
                      "
                    >
                      <FileSpreadsheet :size="14" class="shrink-0" />
                      <span class="truncate">{{ ds.name }}</span>
                      <Check
                        v-if="selectedDatasetId === ds.id"
                        :size="14"
                        class="ml-auto shrink-0 text-primary"
                      />
                    </button>
                  </template>

                  <template v-if="systemDatasets.length > 0">
                    <div class="px-2.5 pt-2 pb-0.5 text-[11px] font-semibold text-muted-foreground">
                      系统开放数据集
                    </div>
                    <button
                      v-for="ds in systemDatasets"
                      :key="ds.id"
                      type="button"
                      class="flex w-full cursor-pointer items-center gap-2 rounded-[8px] px-2.5 py-[7px] text-left text-[13px] transition-colors hover:bg-accent hover:text-primary"
                      :class="
                        selectedDatasetId === ds.id
                          ? 'bg-accent font-semibold text-primary'
                          : 'text-foreground'
                      "
                      @click="
                        () => {
                          emit('update:selectedDatasetId', ds.id)
                          openPop = ''
                        }
                      "
                    >
                      <Database :size="14" class="shrink-0" />
                      <span class="truncate">{{ ds.name }}</span>
                      <Check
                        v-if="selectedDatasetId === ds.id"
                        :size="14"
                        class="ml-auto shrink-0 text-primary"
                      />
                    </button>
                  </template>
                </div>
              </div>
            </div>

            <!-- 智能体选择浮层 -->
            <div class="relative inline-flex">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                class="h-7.5 gap-1.5 text-xs"
                @click.stop="openPop = openPop === 'agent' ? '' : 'agent'"
              >
                <Bot :size="14" />
                <span class="max-w-[130px] truncate">{{ activeAgentName }}</span>
                <ChevronDown :size="13" class="opacity-70" />
              </Button>

              <div
                v-if="openPop === 'agent'"
                class="as-pop-layer as-pop-up absolute bottom-[calc(100%+8px)] left-0 w-[248px] p-1.5"
              >
                <div class="as-pop-fixed">
                  <div
                    class="px-2.5 pt-1 pb-1 text-[11px] font-semibold tracking-[0.03em] text-muted-foreground"
                  >
                    选择协作智能体
                  </div>
                </div>
                <div class="as-pop-scroll">
                  <button
                    v-if="agents.length === 0"
                    type="button"
                    class="flex w-full cursor-pointer items-center gap-2 rounded-[8px] bg-accent px-2.5 py-[7px] text-left text-[13px] font-semibold text-primary"
                    @click="openPop = ''"
                  >
                    <Bot :size="14" />
                    <span>默认分析助手</span>
                    <Check :size="14" class="ml-auto" />
                  </button>
                  <button
                    v-for="ag in agents"
                    :key="ag.id"
                    type="button"
                    class="flex w-full cursor-pointer items-center gap-2 rounded-[8px] px-2.5 py-[7px] text-left text-[13px] transition-colors hover:bg-accent hover:text-primary"
                    :class="
                      (selectedAgentId || agents[0]?.id) === ag.id
                        ? 'bg-accent font-semibold text-primary'
                        : 'text-foreground'
                    "
                    @click="
                      () => {
                        emit('update:selectedAgentId', ag.id)
                        openPop = ''
                      }
                    "
                  >
                    <Bot :size="14" class="shrink-0" />
                    <span class="truncate">{{ ag.name }}</span>
                    <span class="ml-auto text-[10.5px] text-muted-foreground">
                      {{ ag.isBuiltin ? '内置' : '个人' }}
                    </span>
                  </button>
                </div>
              </div>
            </div>
          </div>

          <Button
            type="button"
            size="sm"
            class="h-8 gap-1.5 px-3.5"
            :disabled="!promptText.trim()"
            @click="submitPrompt"
          >
            <span>生成看板</span>
            <ArrowUp :size="14" />
          </Button>
        </div>
      </div>
    </div>
  </section>
</template>
