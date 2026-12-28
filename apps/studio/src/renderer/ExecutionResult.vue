<script setup lang="ts">
/** 引用只记录输出编号。每次打开按当前权限重查，不把历史核对数字当成业务结果。 */
import { computed } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import { fetchPlanData } from './usePlanQuery'
import { formatCell, formatExecutionTime } from './format'
import type { ExecutionDetail } from './types'

const props = defineProps<{ detail: ExecutionDetail; outputId: string }>()
const query = useQuery({
  queryKey: computed(() => ['execution-output', props.detail.id, props.outputId]),
  gcTime: 0,
  retry: false,
  queryFn: ({ signal }) => {
    const d = props.detail
    return fetchPlanData(d.version_id ? { kind: 'version', versionId: d.version_id }
      : { kind: 'draft', boardId: d.board_id }, d.plan_id!, { purpose: 'render', params: d.params }, signal)
  },
})
const result = computed(() => {
  const data = query.data.value
  return !query.isFetching.value && !query.isError.value && data?.verification === 'passed'
    && data.plan_id === props.detail.plan_id && data.columns.some(c => c.id === props.outputId) ? data : null
})
</script>

<template>
  <section class="min-w-0 rounded-xl border border-border p-3 text-xs" data-execution-result>
    <h3 class="font-semibold">当前结果与合计</h3>
    <p v-if="query.isFetching.value">正在按当前权限重新取数…</p>
    <p v-else-if="!result">当前无法重新核验这项输出，请检查草稿计划和访问权限。下方仅为原执行依据。</p>
    <template v-else>
      <p class="my-2 text-muted-foreground">按原参数重查 · {{ formatExecutionTime(result.read_at) }} · 下方依据对应原执行</p>
      <div class="max-h-80 overflow-auto">
        <table class="w-full whitespace-nowrap text-right tabular-nums">
          <thead class="sticky top-0 bg-card"><tr>
            <th v-for="col in result.columns" :key="col.id" class="p-2" :class="{ 'text-primary': col.id === outputId }">{{ col.label }}</th>
          </tr></thead>
          <tbody><tr v-for="(row, i) in result.rows" :key="i" class="border-t border-border">
            <td v-for="(col, j) in result.columns" :key="col.id" class="p-2" :class="{ 'bg-accent': col.id === outputId }">{{ formatCell(row[j], col) }}</td>
          </tr></tbody>
          <tfoot v-if="result.totals" class="sticky bottom-0 bg-secondary font-semibold"><tr>
            <td v-for="(col,j) in result.columns" :key="col.id" class="p-2">{{ j === 0 && result.totals[j] == null ? '合计' : formatCell(result.totals[j], col) }}</td>
          </tr></tfoot>
        </table>
      </div>
      <p v-if="!result.rows.length">没有匹配的记录。</p>
      <p v-if="!result.totals">此计划未返回合计。</p>
      <p v-if="result.truncated || result.next_cursor">仅显示部分明细，请在画布中查看计划范围。</p>
    </template>
  </section>
</template>
