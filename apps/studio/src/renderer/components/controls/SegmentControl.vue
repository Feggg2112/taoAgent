<script setup lang="ts">
/**
 * 分段筛选控件（供 `segment_filter` 与 `filter_bar` 的 `segment` 控件复用）。
 *
 * 自动拉取候选值列表，支持“全部”一键清除、单项点击切换与多选组合。
 */

import { Button } from '@agent-studio/ui'
import { RotateCw, X } from '@lucide/vue'
import { computed } from 'vue'
import type { MemberVariable } from '@/protocol'
import type { QueryContext } from '../../types'
import { useMembersQuery } from '../../usePlanQuery'

/** SegmentControl 组件属性。 */
interface Props {
  /** 取数上下文。 */
  context: QueryContext
  /** 绑定的成员变量定义。 */
  variable: MemberVariable
  /** 当前已选成员列表。 */
  modelValue: string[] | null
  /** 可选显示标签，省略时取变量名。 */
  label?: string | null
  /** 整页级错误回调。 */
  onPageError?: (code: string) => void
}

const props = defineProps<Props>()

const emit = defineEmits<{
  /** 选中项变化时触发，全选/清空时传 `null`。 */
  'update:modelValue': [value: string[] | null]
}>()

const membersQuery = useMembersQuery({
  context: () => props.context,
  planId: () => props.variable.members_from.plan_id,
  paramId: () => props.variable.members_from.param_id,
  onPageError: (code) => props.onPageError?.(code),
})

const selected = computed<string[]>(() => (Array.isArray(props.modelValue) ? props.modelValue : []))
const items = computed<string[]>(() => membersQuery.data.value?.items ?? [])
const displayLabel = computed(() => props.label || props.variable.label)

function selectAll(): void {
  emit('update:modelValue', null)
}

function toggleItem(item: string): void {
  const exists = selected.value.includes(item)
  const next = exists ? selected.value.filter((x) => x !== item) : [...selected.value, item]
  emit('update:modelValue', next.length ? next : null)
}
</script>

<template>
  <div class="flex flex-col gap-1.5">
    <div class="flex items-center justify-between gap-2">
      <span class="text-[11.5px] font-medium text-muted-foreground">{{ displayLabel }}</span>
      <button
        v-if="selected.length"
        type="button"
        class="inline-flex items-center gap-0.5 text-[11px] text-muted-foreground hover:text-primary"
        data-testid="segment-clear-btn"
        @click="selectAll"
      >
        <X :size="12" aria-hidden="true" />
        清除
      </button>
    </div>

    <div v-if="membersQuery.isLoading.value" class="flex flex-wrap gap-1.5">
      <span
        v-for="n in 4"
        :key="n"
        class="h-7.5 w-14 animate-[skeletonPulse_1.3s_ease-in-out_infinite] rounded-lg bg-muted"
      />
    </div>

    <div
      v-else-if="membersQuery.isError.value"
      class="flex items-center gap-2 rounded-lg border border-danger-line bg-danger px-2.5 py-1.5 text-[12px] text-danger-ink"
    >
      <span>选项加载失败</span>
      <Button variant="outline" size="mini" type="button" @click="membersQuery.refetch()">
        <RotateCw :size="12" aria-hidden="true" />
        重试
      </Button>
    </div>

    <div v-else role="group" :aria-label="displayLabel" class="flex flex-wrap items-center gap-1.5">
      <button
        type="button"
        :aria-pressed="selected.length === 0"
        data-testid="segment-all-btn"
        class="h-7.5 rounded-lg border px-2.5 text-[12.5px] font-medium transition-colors"
        :class="
          selected.length === 0
            ? 'border-primary bg-primary text-primary-foreground'
            : 'border-border bg-secondary text-secondary-foreground hover:border-primary/50 hover:text-primary'
        "
        @click="selectAll"
      >
        全部
      </button>
      <button
        v-for="item in items"
        :key="item"
        type="button"
        :aria-pressed="selected.includes(item)"
        class="h-7.5 rounded-lg border px-2.5 text-[12.5px] font-medium transition-colors"
        :class="
          selected.includes(item)
            ? 'border-primary bg-accent text-primary'
            : 'border-border bg-card text-foreground hover:border-primary/50 hover:text-primary'
        "
        @click="toggleItem(item)"
      >
        {{ item }}
      </button>
    </div>
  </div>
</template>
