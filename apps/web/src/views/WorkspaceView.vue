<script setup lang="ts">
/** 智能体工作台主视图：左侧负责数据源上传、字段插入与自然语言对话，右侧实时预览查询页或报表。 */
import {
  Badge,
  Button,
  Card,
  Pagination,
  PaginationContent,
  PaginationEllipsis,
  PaginationItem,
  PaginationNext,
  PaginationPrevious,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@agent-studio/ui'
import { Bot, Sparkles, Table } from '@lucide/vue'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import ChatBubble from '@/components/ChatBubble.vue'
import ChatComposer from '@/components/ChatComposer.vue'
import DataTable from '@/components/DataTable.vue'
import EmptyState from '@/components/EmptyState.vue'
import FieldPanel from '@/components/FieldPanel.vue'
import FileDropzone from '@/components/FileDropzone.vue'
import MetricCard from '@/components/MetricCard.vue'
import PreviewToolbar from '@/components/PreviewToolbar.vue'
import ReportChart from '@/components/ReportChart.vue'
import SearchForm from '@/components/SearchForm.vue'
import { useConfigStore } from '@/stores/config'
import { useWorkspaceStore } from '@/stores/workspace'
import type { ColumnSpec } from '@/types/spec'
import { resolveHeaderTextColor, resolveRowHeight } from '@/utils/format'

const config = useConfigStore()
const ws = useWorkspaceStore()

const dropzoneRef = ref<InstanceType<typeof FileDropzone> | null>(null)
const composerRef = ref<InstanceType<typeof ChatComposer> | null>(null)
const sidebarScrollEl = ref<HTMLDivElement | null>(null)

/** 将报表指标定义映射为统一的右对齐数值列配置（count / distinct 固定 0 位小数）。 */
const reportMetrics = computed<ColumnSpec[]>(() => {
  const r = ws.spec?.report
  if (!r) return []
  return r.metrics.map((m) => ({
    field: m.label,
    align: 'right' as const,
    thousands: true,
    decimals: m.op === 'count' || m.op === 'distinct' ? 0 : m.decimals,
  }))
})

/** 表格实际展示列：报表模式为分组列 + 指标列，明细模式直接取 PageSpec.columns。 */
const displayColumns = computed<ColumnSpec[]>(() => {
  if (!ws.spec) return []
  if (ws.spec.report && ws.summary) {
    return [...ws.spec.report.groupBy.map((field) => ({ field })), ...reportMetrics.value]
  }
  return ws.spec.columns
})

const lastPage = computed(() => {
  const size = ws.spec?.pagination.pageSize || 20
  return Math.max(1, Math.ceil(ws.total / size))
})

/** 业务层分页摘要文案（基础 Pagination 组件不耦合业务语义）。 */
const paginationSummary = computed(() => {
  const prefix = ws.summary ? `${ws.summary.count} 条明细 · ${ws.total} 组` : `共 ${ws.total} 条`
  return `${prefix} · 第 ${ws.page} / ${lastPage.value} 页`
})

/** 将行高与自定义表头色注入为预览区 CSS 自定义属性。 */
const viewStyle = computed(() => {
  const st = ws.spec?.style
  if (!st) return undefined
  return {
    '--as-row-height': resolveRowHeight(st),
    '--as-table-head-bg': st.headerColor || undefined,
    '--as-table-head-ink': resolveHeaderTextColor(st.headerColor) || undefined,
  }
})

// 发送消息进入 loading 态时同步把左侧滚动容器滚至底部
watch(
  () => ws.messages.length,
  () => {
    if (sidebarScrollEl.value && ws.busy) {
      sidebarScrollEl.value.scrollTop = sidebarScrollEl.value.scrollHeight
    }
  },
)

watch(
  () => ws.formal,
  (isFormal) => {
    document.body.classList.toggle('formal', isFormal)
  },
  { immediate: true },
)

/** 页面隐藏/离开前释放 Worker 与内存中的表格数据。 */
function handlePageHide() {
  ws.clearFile()
}

onMounted(() => {
  ws.init()
  window.addEventListener('pagehide', handlePageHide)
})

onUnmounted(() => {
  document.body.classList.remove('formal')
  window.removeEventListener('pagehide', handlePageHide)
})

function onClear() {
  composerRef.value?.clear()
  if (sidebarScrollEl.value) sidebarScrollEl.value.scrollTop = 0
  ws.clearFile()
}

function onSelectFile(file: File) {
  composerRef.value?.clear()
  ws.loadFile(file)
}

function onLoadSample() {
  composerRef.value?.clear()
  ws.loadFile()
}
</script>

<template>
  <main
    class="grid gap-4 p-4 transition-colors max-[820px]:flex max-[820px]:flex-col max-[820px]:h-auto max-[820px]:p-2.5 max-[800px]:p-3"
    :class="
      ws.formal
        ? 'grid-cols-1 h-dvh'
        : 'grid-cols-[var(--as-sidebar-width)_minmax(0,1fr)] h-[calc(100dvh-var(--as-header-height))]'
    "
  >
    <Card
      v-show="!ws.formal"
      as="aside"
      class="flex min-h-0 min-w-0 flex-col overflow-hidden max-[820px]:h-[83dvh] max-[820px]:shrink-0"
    >
      <div
        id="sidebarScroll"
        ref="sidebarScrollEl"
        class="flex flex-1 min-h-0 flex-col gap-3 overflow-y-auto overflow-x-hidden p-4 overscroll-y-contain [scrollbar-gutter:stable] max-[820px]:overscroll-y-auto"
      >
        <div class="flex shrink-0 items-center justify-between gap-2">
          <b class="flex items-center gap-2 text-[14.5px] font-semibold text-foreground">
            <Bot :size="16" class="text-primary" />
            <span>当前智能体</span>
          </b>
          <Badge id="mode" variant="secondary" class="max-w-[52%]" :title="ws.modeLabel">
            {{ ws.modeLabel }}
          </Badge>
        </div>

        <Select
          :model-value="ws.selectedAgentId || undefined"
          @update:model-value="(val) => val && ws.switchAgent(String(val))"
        >
          <SelectTrigger id="agent" aria-label="选择智能体" class="shrink-0">
            <SelectValue placeholder="请选择智能体" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem v-for="item in config.agents" :key="item.id" :value="item.id">
              {{ item.name }}
            </SelectItem>
          </SelectContent>
        </Select>

        <section class="grid shrink-0 gap-2.5 border-y border-border py-3.5">
          <div class="flex items-center justify-between gap-2">
            <b class="flex items-center gap-2 text-[14.5px] font-semibold text-foreground">
              <Table :size="16" class="text-primary" />
              <span>数据源</span>
            </b>
            <Button
              v-if="ws.dropState !== 'idle'"
              id="clear"
              variant="ghost"
              size="sm"
              class="h-6 px-2 text-xs text-muted-foreground hover:text-destructive"
              @click="onClear"
            >
              清空
            </Button>
          </div>
          <FileDropzone
            ref="dropzoneRef"
            :state="ws.dropState"
            :file-name="ws.fileName"
            :hint="ws.hint"
            @select="onSelectFile"
          />
          <Select
            v-if="ws.sheets.length"
            :model-value="ws.currentSheet || undefined"
            @update:model-value="(val) => val && ws.switchSheet(String(val))"
          >
            <SelectTrigger id="sheet" aria-label="工作表">
              <SelectValue placeholder="选择工作表" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem v-for="sheet in ws.sheets" :key="sheet" :value="sheet">
                {{ sheet }}
              </SelectItem>
            </SelectContent>
          </Select>
          <FieldPanel :fields="ws.fields" @insert="(name) => composerRef?.insertField(name)" />
        </section>

        <div class="flex shrink-0 items-center justify-between gap-2">
          <b class="flex items-center gap-2 text-[14.5px] font-semibold text-foreground">
            <Sparkles :size="16" class="text-primary" />
            <span>智能体对话</span>
          </b>
        </div>
        <ChatBubble :messages="ws.messages" />
      </div>

      <ChatComposer
        ref="composerRef"
        :show-suggest="ws.showSuggest"
        :disabled="ws.busy || !ws.spec || !ws.currentAgent"
        :fields="ws.fields"
        :spec="ws.spec"
        @send="ws.sendQuestion"
      />
    </Card>

    <Card
      as="article"
      class="flex min-h-0 min-w-0 flex-col overflow-hidden"
      :class="ws.formal ? 'h-full' : 'max-[820px]:h-[80dvh]'"
    >
      <PreviewToolbar
        v-show="!ws.formal"
        :can-undo="ws.canUndo"
        :can-operate="ws.canOperatePreview"
        @undo="ws.undo"
        @restore="ws.restoreDefaultStyle"
        @confirm="ws.formal = true"
      />

      <EmptyState
        v-if="!ws.spec"
        variant="hero"
        @upload="dropzoneRef?.openPicker()"
        @sample="onLoadSample"
      />

      <div
        v-else
        id="view"
        class="flex-1 min-h-0 min-w-0 gap-3 p-5 text-foreground max-[820px]:p-3"
        :class="ws.summary ? 'block overflow-auto space-y-3' : 'flex flex-col'"
        :style="viewStyle"
      >
        <div class="flex items-center justify-between gap-2">
          <h2 id="title" class="m-0 text-lg font-bold text-foreground break-words">
            {{ ws.spec.title }}
          </h2>
          <Button v-if="ws.formal" id="back" variant="outline" size="sm" @click="ws.formal = false">
            ← 返回设计
          </Button>
        </div>

        <SearchForm
          :spec="ws.spec"
          :dropdown-options="ws.dropdownOptions"
          :reset-tick="ws.searchResetTick"
          @search="ws.applySearch"
          @reset="ws.resetSearch"
        />

        <div v-if="ws.summary && ws.spec.report" id="reportPanel" class="shrink-0">
          <MetricCard :metrics="reportMetrics" :totals="ws.summary.totals" />
          <ReportChart
            :report="ws.spec.report"
            :metrics="reportMetrics"
            :summary="ws.summary"
            :total="ws.total"
          />
        </div>

        <DataTable
          :columns="displayColumns"
          :fields="ws.fields"
          :rows="ws.rows"
          :total="ws.total"
          :sort="ws.sort"
          :is-report="Boolean(ws.summary)"
          :striped="ws.spec.style.striped"
          :bordered="ws.spec.style.bordered"
          :sticky="ws.spec.style.sticky"
          @sort="ws.toggleSort"
        />

        <!-- 业务层组合统计摘要与纯净 Reka UI Pagination -->
        <div
          id="pages"
          class="flex flex-wrap items-center justify-between gap-2 text-[13px] text-muted-foreground"
        >
          <span class="tabular-nums">{{ paginationSummary }}</span>
          <Pagination
            v-slot="{ page: currentPage }"
            :total="ws.total"
            :items-per-page="ws.spec.pagination.pageSize"
            :sibling-count="1"
            :page="ws.page"
            show-edges
            @update:page="ws.goToPage"
          >
            <PaginationContent v-slot="{ items }">
              <PaginationPrevious />
              <template v-for="(item, index) in items">
                <PaginationItem
                  v-if="item.type === 'page'"
                  :key="index"
                  :value="item.value"
                  :is-active="item.value === currentPage"
                >
                  {{ item.value }}
                </PaginationItem>
                <PaginationEllipsis v-else :key="item.type" :index="index" />
              </template>
              <PaginationNext />
            </PaginationContent>
          </Pagination>
        </div>
      </div>
    </Card>
  </main>
</template>
