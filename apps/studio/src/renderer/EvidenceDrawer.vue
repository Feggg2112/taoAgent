<script setup lang="ts">
/**
 * 可复用的执行依据抽屉（`EvidenceDrawer`）。
 *
 * 按 `executionId` 调用 `GET /api/v1/executions/{execution_id}`，完整呈现：
 * 来源与文件版本、读取时间、读取模式、复核轮次、口径说明、参与字段（真实名 + 中文名）、
 * 各项独立核对结论（含总额巧合相等提示）、未验证项与最多 20 组核对差异表。
 * 桌面端呈右侧抽屉，窄屏（≤ 760px）切为底部抽屉。
 */

import { Button } from '@agent-studio/ui'
import { useQuery } from '@tanstack/vue-query'
import {
  CheckCircle2,
  CircleAlert,
  Database,
  FileSpreadsheet,
  Info,
  RotateCw,
  ShieldCheck,
  TriangleAlert,
  X,
} from '@lucide/vue'
import { computed, onBeforeUnmount, onMounted } from 'vue'
import { api, call, isProblem } from '@/api/client'
import { clientProblem } from '@/api/problem'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { errorGuide } from '@/components/error-guide'
import ExecutionResult from './ExecutionResult.vue'
import { formatExecutionTime, formatWindow } from './format'
import type { ExecutionDetail, VerificationCheck, VerificationDiff } from './types'

/** EvidenceDrawer 组件属性。 */
export interface EvidenceDrawerProps {
  /** 待查看的执行编号，为空时不发起请求。 */
  executionId: string | null
  outputId?: string | null
  /** 是否打开抽屉。 */
  open: boolean
}

const props = defineProps<EvidenceDrawerProps>()

const emit = defineEmits<{
  /** 打开状态变化时同步父级（兼容 `v-model:open`）。 */
  'update:open': [value: boolean]
  /** 抽屉关闭事件。 */
  close: []
}>()

const MAX_DIFF_GROUPS = 20

const query = useQuery<ExecutionDetail>({
  queryKey: computed(() => ['tao-execution-detail', props.executionId ?? '']),
  enabled: computed(() => props.open && Boolean(props.executionId)),
  queryFn: ({ signal }) =>
    call(
      api.GET('/api/v1/executions/{execution_id}', {
        params: { path: { execution_id: props.executionId! } },
        signal,
      }),
    ),
})

const detail = computed(() => (query.isError.value ? null : (query.data.value ?? null)))

const problem = computed(() =>
  query.isError.value
    ? isProblem(query.error.value)
      ? query.error.value
      : clientProblem('BAD_RESPONSE')
    : null,
)
const guide = computed(() =>
  problem.value ? errorGuide(problem.value.code, problem.value.retryable) : null,
)

/** 核对结论徽标文案与语义色。 */
const verificationBadge = computed<{
  label: string
  tone: 'ok' | 'warn' | 'danger' | 'neutral'
}>(() => {
  switch (detail.value?.verification) {
    case 'passed':
      return { label: '独立核对通过', tone: 'ok' }
    case 'failed':
      return { label: '核对未通过', tone: 'danger' }
    case 'inconclusive':
      return { label: '未核实', tone: 'warn' }
    case 'insufficient':
      return { label: '缺少核对依据', tone: 'warn' }
    default:
      return { label: '暂无核对结论', tone: 'neutral' }
  }
})

/** 读取模式中文说明。 */
const readModeLabel = computed(() => {
  switch (detail.value?.read_mode) {
    case 'snapshot':
      return '一致快照读取（同一时点）'
    case 'live':
      return '实时依次读取（不保证同一时点）'
    case 'file':
      return '固定文件版本读取'
    default:
      return '—'
  }
})

/** 判定是否存在“总额巧合相等”：总额检查通过，但分组/业务键存在不一致。 */
const hasCoincidentalTotals = computed(() => {
  const d = detail.value
  if (!d) return false
  const totalsPassed = d.checks.some((c) => c.code === 'totals' && c.result === 'passed')
  if (!totalsPassed) return false
  const hasOtherFailed = d.checks.some((c) => c.code !== 'totals' && c.result === 'failed')
  return hasOtherFailed || d.diff.length > 0
})

/** 限制最多展示 20 组核对差异。 */
const visibleDiffs = computed<VerificationDiff[]>(() =>
  (detail.value?.diff ?? []).slice(0, MAX_DIFF_GROUPS),
)

function checkTone(result: VerificationCheck['result']): 'ok' | 'danger' | 'warn' {
  if (result === 'passed') return 'ok'
  if (result === 'failed') return 'danger'
  return 'warn'
}

function checkLabel(result: VerificationCheck['result']): string {
  if (result === 'passed') return '通过'
  if (result === 'failed') return '不一致'
  return '提示'
}

function close(): void {
  emit('update:open', false)
  emit('close')
}

function onKeyDown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && props.open) {
    event.stopPropagation()
    close()
  }
}

onMounted(() => {
  document.addEventListener('keydown', onKeyDown)
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeyDown)
})
</script>

<template>
  <div
    v-if="open"
    role="dialog"
    aria-modal="true"
    aria-label="执行与核对依据"
    data-testid="evidence-drawer"
    class="fixed inset-0 z-[120] flex justify-end max-[760px]:items-end"
  >
    <div
      class="fixed inset-0 bg-[var(--as-backdrop)] backdrop-blur-[2px]"
      aria-hidden="true"
      data-testid="evidence-drawer-backdrop"
      @click="close"
    />

    <aside
      class="as-drawer-enter relative z-10 flex h-full w-[min(92vw,580px)] flex-col border-l border-border bg-card text-card-foreground shadow-[var(--as-shadow-dialog)] max-[760px]:h-auto max-[760px]:max-h-[85dvh] max-[760px]:w-full max-[760px]:rounded-t-2xl max-[760px]:border-t max-[760px]:border-l-0"
    >
      <header
        class="flex shrink-0 items-center justify-between gap-3 border-b border-border px-4 py-3.5"
      >
        <div class="flex min-w-0 items-center gap-2">
          <ShieldCheck :size="18" class="shrink-0 text-primary" aria-hidden="true" />
          <div class="min-w-0">
            <h2 class="m-0 truncate text-[15px] font-[700] text-foreground">执行与核对依据</h2>
            <p v-if="executionId" class="m-0 truncate font-mono text-[11px] text-muted-foreground">
              {{ executionId }}
            </p>
          </div>
        </div>
        <Button
          variant="ghost"
          size="icon"
          type="button"
          aria-label="关闭执行依据抽屉"
          data-testid="evidence-drawer-close"
          @click="close"
        >
          <X :size="16" aria-hidden="true" />
        </Button>
      </header>

      <div class="scroll-area flex-1 p-4">
        <div v-if="!executionId" class="py-10 text-center text-[13px] text-muted-foreground">
          请选择一次执行记录以查看依据
        </div>

        <SkeletonBlock
          v-else-if="query.isLoading.value"
          :lines="6"
          :line-height="16"
          label="正在加载执行依据"
        />

        <div
          v-else-if="problem && guide"
          role="alert"
          data-testid="evidence-error"
          class="flex flex-col items-center gap-2 rounded-[12px] border border-danger-line bg-danger px-4 py-6 text-center text-danger-ink"
        >
          <CircleAlert :size="20" aria-hidden="true" />
          <p class="m-0 text-[13.5px] font-[660]">{{ guide.title }}</p>
          <p v-if="problem.detail !== guide.title" class="m-0 text-[12px]">{{ problem.detail }}</p>
          <Button
            v-if="guide.action === 'retry' || problem.retryable"
            variant="outline"
            size="sm"
            type="button"
            @click="query.refetch()"
          >
            <RotateCw :size="13" aria-hidden="true" />
            重试
          </Button>
        </div>

        <div v-else-if="detail" class="flex flex-col gap-4">
          <ExecutionResult v-if="open && outputId && detail.plan_id && detail.verification === 'passed'"
            :detail="detail" :output-id="outputId" />
          <!-- 头部结论与计划名称 -->
          <div
            class="flex flex-wrap items-center justify-between gap-2 rounded-[12px] border border-border bg-secondary/70 px-3.5 py-2.5"
          >
            <div class="min-w-0">
              <p class="m-0 text-[13.5px] font-[660] text-foreground">
                {{ detail.plan_title || detail.plan_id || '查询执行' }}
              </p>
              <p class="m-0 text-[11.5px] text-muted-foreground">
                {{ detail.process === 'web' ? 'Web 直查' : 'Worker 任务' }}
                <template v-if="detail.row_count !== null"> · 返回 {{ detail.row_count }} 行</template>
              </p>
            </div>
            <StatusBadge :tone="verificationBadge.tone" data-testid="evidence-verification-badge">
              {{ verificationBadge.label }}
            </StatusBadge>
          </div>

          <!-- 来源与读取元数据 -->
          <section class="flex flex-col gap-2">
            <h3 class="m-0 text-[12.5px] font-[660] text-foreground">来源与执行信息</h3>
            <dl
              class="m-0 grid grid-cols-2 gap-x-4 gap-y-2.5 rounded-[12px] border border-border bg-card p-3 text-[12.5px] max-[520px]:grid-cols-1"
            >
              <div>
                <dt class="text-[11px] text-muted-foreground">数据来源</dt>
                <dd class="m-0 mt-0.5 flex items-center gap-1.5 font-medium text-foreground">
                  <FileSpreadsheet
                    v-if="detail.source.file_version_no !== null"
                    :size="13"
                    class="shrink-0 text-primary"
                    aria-hidden="true"
                  />
                  <Database v-else :size="13" class="shrink-0 text-primary" aria-hidden="true" />
                  <span class="truncate">{{ detail.source.name }}</span>
                </dd>
              </div>
              <div>
                <dt class="text-[11px] text-muted-foreground">文件版本</dt>
                <dd class="m-0 mt-0.5 font-medium text-foreground tabular-nums">
                  {{
                    detail.source.file_version_no !== null
                      ? `F${detail.source.file_version_no}`
                      : '实时数据库（无文件版本）'
                  }}
                </dd>
              </div>
              <div>
                <dt class="text-[11px] text-muted-foreground">读取时间</dt>
                <dd class="m-0 mt-0.5 font-medium text-foreground tabular-nums">
                  {{ formatExecutionTime(detail.read_at) }}
                </dd>
              </div>
              <div>
                <dt class="text-[11px] text-muted-foreground">读取模式</dt>
                <dd class="m-0 mt-0.5 font-medium text-foreground">{{ readModeLabel }}</dd>
              </div>
              <div>
                <dt class="text-[11px] text-muted-foreground">复核轮次</dt>
                <dd class="m-0 mt-0.5 font-medium text-foreground tabular-nums">
                  第 {{ detail.round }} 轮
                  <span v-if="detail.round >= 2" class="text-[11.5px] text-info-ink">
                    （首次不一致后已完整重算复核）
                  </span>
                </dd>
              </div>
              <div v-if="detail.window">
                <dt class="text-[11px] text-muted-foreground">解析统计时段</dt>
                <dd class="m-0 mt-0.5 font-medium text-foreground tabular-nums">
                  {{ formatWindow(detail.window) }}
                </dd>
              </div>
            </dl>
          </section>

          <!-- 口径说明 -->
          <section v-if="detail.calibers.length" class="flex flex-col gap-2">
            <h3 class="m-0 text-[12.5px] font-[660] text-foreground">口径说明</h3>
            <div class="flex flex-col gap-2">
              <div
                v-for="cal in detail.calibers"
                :key="cal.caliber_id"
                class="flex flex-col gap-1.5 rounded-[12px] border border-border bg-secondary/50 p-3 text-[12.5px]"
              >
                <div class="font-[660] text-foreground">{{ cal.term }}</div>
                <p class="m-0 text-muted-foreground">{{ cal.statement }}</p>
                <ul v-if="cal.lines.length" class="m-0 flex list-none flex-col gap-1 p-0">
                  <li
                    v-for="(line, idx) in cal.lines"
                    :key="`${cal.caliber_id}-${idx}`"
                    class="rounded-md border border-border bg-card px-2.5 py-1.5 text-[12px]"
                  >
                    <span class="font-medium text-foreground">{{ line.item }}：</span>
                    <span class="text-muted-foreground">{{ line.text }}</span>
                    <p v-if="line.changed_from" class="m-0 mt-0.5 text-[11px] text-warn-ink">
                      变更前：{{ line.changed_from }}
                    </p>
                  </li>
                </ul>
              </div>
            </div>
          </section>

          <!-- 参与字段（真实名为主 + 中文名辅助） -->
          <section v-if="detail.fields.length" class="flex flex-col gap-2">
            <h3 class="m-0 text-[12.5px] font-[660] text-foreground">参与字段</h3>
            <div class="overflow-x-auto rounded-[12px] border border-border">
              <table class="w-full border-collapse text-[12px]">
                <thead class="bg-[var(--as-table-head-bg)] text-muted-foreground">
                  <tr class="border-b border-border">
                    <th class="px-3 py-2 text-left font-medium">真实字段名</th>
                    <th class="px-3 py-2 text-left font-medium">中文业务名</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="(field, idx) in detail.fields"
                    :key="`${field.table_physical_name ?? ''}.${field.physical_name}-${idx}`"
                    class="border-b border-border last:border-b-0"
                  >
                    <td class="px-3 py-2 font-mono text-[11.5px] font-medium text-foreground">
                      <template v-if="field.table_physical_name">
                        {{ field.table_physical_name }}.{{ field.physical_name }}
                      </template>
                      <template v-else>{{ field.physical_name }}</template>
                    </td>
                    <td class="px-3 py-2 text-muted-foreground">
                      {{ field.table_name }} · {{ field.name }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <!-- 各项核对结论 -->
          <section v-if="detail.checks.length" class="flex flex-col gap-2">
            <h3 class="m-0 text-[12.5px] font-[660] text-foreground">独立核对结论</h3>

            <!-- 总额巧合相等警示 -->
            <div
              v-if="hasCoincidentalTotals"
              role="alert"
              data-testid="evidence-coincidental-totals"
              class="flex items-start gap-2 rounded-[10px] border border-warn-line bg-warn px-3 py-2.5 text-[12px] text-warn-ink"
            >
              <TriangleAlert :size="15" class="mt-0.5 shrink-0" aria-hidden="true" />
              <span>
                <strong>总额巧合相等：</strong>
                汇总总额虽与基准一致，但分组明细或业务键核对存在差异，不能按总额判定正确。
              </span>
            </div>

            <ul class="m-0 flex list-none flex-col gap-1.5 p-0">
              <li
                v-for="(chk, idx) in detail.checks"
                :key="`${chk.code}-${idx}`"
                class="flex flex-col gap-1 rounded-[10px] border border-border bg-card px-3 py-2 text-[12px]"
              >
                <div class="flex items-center justify-between gap-2">
                  <div class="flex items-center gap-1.5 font-medium text-foreground">
                    <CheckCircle2
                      v-if="chk.result === 'passed'"
                      :size="14"
                      class="shrink-0 text-ok-ink"
                      aria-hidden="true"
                    />
                    <CircleAlert
                      v-else-if="chk.result === 'failed'"
                      :size="14"
                      class="shrink-0 text-danger-ink"
                      aria-hidden="true"
                    />
                    <Info v-else :size="14" class="shrink-0 text-warn-ink" aria-hidden="true" />
                    <span>{{ chk.label }}</span>
                  </div>
                  <StatusBadge :tone="checkTone(chk.result)">
                    {{ checkLabel(chk.result) }}
                  </StatusBadge>
                </div>
                <div
                  v-if="chk.baseline !== null || chk.actual !== null"
                  class="flex flex-wrap gap-x-4 gap-y-0.5 text-[11.5px] text-muted-foreground tabular-nums"
                >
                  <span v-if="chk.baseline !== null">基准：{{ chk.baseline }}</span>
                  <span v-if="chk.actual !== null">主查询：{{ chk.actual }}</span>
                </div>
                <p v-if="chk.note" class="m-0 text-[11.5px] text-muted-foreground">
                  {{ chk.note }}
                </p>
              </li>
            </ul>
          </section>

          <!-- 未验证项 -->
          <section v-if="detail.unverified.length" class="flex flex-col gap-2" data-testid="evidence-unverified">
            <h3 class="m-0 text-[12.5px] font-[660] text-warn-ink">未验证项（缺少核对依据）</h3>
            <ul
              class="m-0 flex list-disc flex-col gap-1 rounded-[12px] border border-warn-line bg-warn py-2.5 pr-3 pl-6 text-[12px] text-warn-ink"
            >
              <li v-for="(item, idx) in detail.unverified" :key="idx">{{ item }}</li>
            </ul>
          </section>

          <!-- 差异表（最多 20 组） -->
          <section v-if="visibleDiffs.length" class="flex flex-col gap-2" data-testid="evidence-diff-section">
            <div class="flex items-center justify-between gap-2">
              <h3 class="m-0 text-[12.5px] font-[660] text-danger-ink">
                核对差异明细（共 {{ visibleDiffs.length }} 组）
              </h3>
              <span v-if="detail.diff.length >= MAX_DIFF_GROUPS" class="text-[11px] text-muted-foreground">
                最多展示 {{ MAX_DIFF_GROUPS }} 组
              </span>
            </div>

            <div class="overflow-x-auto rounded-[12px] border border-danger-line">
              <table class="w-full border-collapse text-[12px]">
                <thead class="bg-danger text-danger-ink">
                  <tr class="border-b border-danger-line">
                    <th class="px-2.5 py-2 text-left font-medium">分组 / 业务键</th>
                    <th class="px-2.5 py-2 text-left font-medium">指标</th>
                    <th class="px-2.5 py-2 text-right font-medium">独立基准</th>
                    <th class="px-2.5 py-2 text-right font-medium">主查询</th>
                    <th class="px-2.5 py-2 text-right font-medium">差额</th>
                  </tr>
                </thead>
                <tbody>
                  <template v-for="(row, rIdx) in visibleDiffs" :key="rIdx">
                    <tr
                      v-for="(val, vIdx) in row.values"
                      :key="`${rIdx}-${vIdx}`"
                      data-testid="evidence-diff-row"
                      class="border-b border-border last:border-b-0"
                    >
                      <td class="px-2.5 py-1.5 text-foreground">
                        {{ row.group.length ? row.group.map((g) => g ?? '空').join(' / ') : '总计' }}
                      </td>
                      <td class="px-2.5 py-1.5 text-muted-foreground">{{ val.label }}</td>
                      <td class="px-2.5 py-1.5 text-right tabular-nums">{{ val.baseline ?? '—' }}</td>
                      <td class="px-2.5 py-1.5 text-right tabular-nums">{{ val.actual ?? '—' }}</td>
                      <td class="px-2.5 py-1.5 text-right font-semibold text-danger-ink tabular-nums">
                        {{ val.delta ?? '—' }}
                      </td>
                    </tr>
                  </template>
                </tbody>
              </table>
            </div>
          </section>
        </div>
      </div>
    </aside>
  </div>
</template>
