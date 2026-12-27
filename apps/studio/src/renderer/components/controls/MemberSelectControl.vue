<script setup lang="ts">
/**
 * 成员下拉筛选控件（供 `select_filter` 与 `filter_bar` 的 `select` 控件复用）。
 *
 * 调用 `members` 接口拉取候选值，支持关键词防抖检索、多选切换、清空选择以及
 * `truncated` 截断提示。
 */

import { Button, Input } from '@agent-studio/ui'
import { Check, ChevronDown, RotateCw, Search, X } from '@lucide/vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { MemberVariable } from '@/protocol'
import type { QueryContext } from '../../types'
import { useMembersQuery } from '../../usePlanQuery'

/** MemberSelectControl 组件属性。 */
interface Props {
  /** 取数上下文。 */
  context: QueryContext
  /** 绑定的成员变量定义。 */
  variable: MemberVariable
  /** 当前已选成员列表。 */
  modelValue: string[] | null
  /** 可选显示标签，省略时取变量名。 */
  label?: string | null
  /** 占位提示文案。 */
  placeholder?: string | null
  /** 整页级错误回调。 */
  onPageError?: (code: string) => void
}

const props = defineProps<Props>()

const emit = defineEmits<{
  /** 选中成员列表变化时触发，全清空时传 `null`。 */
  'update:modelValue': [value: string[] | null]
}>()

const rootEl = ref<HTMLElement | null>(null)
const open = ref(false)
const searchInput = ref('')
const debouncedKeyword = ref('')
let debounceTimer: ReturnType<typeof setTimeout> | null = null

watch(searchInput, (val) => {
  if (debounceTimer !== null) clearTimeout(debounceTimer)
  debounceTimer = setTimeout(() => {
    debouncedKeyword.value = val.trim()
  }, 250)
})

const membersQuery = useMembersQuery({
  context: () => props.context,
  planId: () => props.variable.members_from.plan_id,
  paramId: () => props.variable.members_from.param_id,
  keyword: debouncedKeyword,
  enabled: open,
  onPageError: (code) => props.onPageError?.(code),
})

const selected = computed<string[]>(() => (Array.isArray(props.modelValue) ? props.modelValue : []))
const items = computed<string[]>(() => membersQuery.data.value?.items ?? [])
const truncated = computed<boolean>(() => Boolean(membersQuery.data.value?.truncated))

const displayLabel = computed(() => props.label || props.variable.label)
const buttonSummary = computed(() => {
  if (!selected.value.length) return props.placeholder || `全部${displayLabel.value}`
  if (selected.value.length <= 2) return selected.value.join('、')
  return `${selected.value.slice(0, 2).join('、')} 等 ${selected.value.length} 项`
})

function toggleItem(item: string): void {
  const exists = selected.value.includes(item)
  const next = exists ? selected.value.filter((x) => x !== item) : [...selected.value, item]
  emit('update:modelValue', next.length ? next : null)
}

function clearSelection(): void {
  emit('update:modelValue', null)
}

function onDocumentClick(event: MouseEvent): void {
  if (!open.value) return
  const target = event.target as Node | null
  if (rootEl.value && target && !rootEl.value.contains(target)) {
    open.value = false
  }
}

function onKeyDown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && open.value) {
    open.value = false
  }
}

onMounted(() => {
  document.addEventListener('mousedown', onDocumentClick)
  document.addEventListener('keydown', onKeyDown)
})

onBeforeUnmount(() => {
  if (debounceTimer !== null) clearTimeout(debounceTimer)
  document.removeEventListener('mousedown', onDocumentClick)
  document.removeEventListener('keydown', onKeyDown)
})
</script>

<template>
  <div ref="rootEl" class="relative inline-flex min-w-[168px] flex-col gap-1">
    <span class="text-[11.5px] font-medium text-muted-foreground">{{ displayLabel }}</span>
    <div class="flex items-center gap-1">
      <button
        type="button"
        :aria-expanded="open"
        aria-haspopup="listbox"
        data-testid="select-filter-trigger"
        class="flex h-8.5 w-full min-w-0 items-center justify-between gap-2 rounded-lg border border-input bg-card px-2.5 text-[12.5px] text-foreground transition-colors hover:border-primary/55 focus-visible:ring-2 focus-visible:ring-ring"
        @click="open = !open"
      >
        <span class="truncate" :class="!selected.length && 'text-muted-foreground'">
          {{ buttonSummary }}
        </span>
        <ChevronDown
          :size="14"
          class="shrink-0 text-muted-foreground transition-transform"
          :class="open && 'rotate-180'"
          aria-hidden="true"
        />
      </button>
      <button
        v-if="selected.length"
        type="button"
        aria-label="清空所选项"
        class="inline-flex size-7 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-primary"
        @click="clearSelection"
      >
        <X :size="13" aria-hidden="true" />
      </button>
    </div>

    <div
      v-if="open"
      role="listbox"
      :aria-label="displayLabel"
      data-testid="select-filter-popover"
      class="as-pop-down absolute top-full left-0 z-40 mt-1.5 flex w-[256px] max-w-[85vw] flex-col gap-2 rounded-[12px] border border-border bg-popover p-2.5 text-popover-foreground shadow-[var(--as-shadow-popover)]"
    >
      <div class="relative">
        <Search
          :size="13"
          class="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted-foreground"
          aria-hidden="true"
        />
        <Input
          v-model="searchInput"
          type="text"
          placeholder="输入关键词筛选候选值…"
          class="h-8 pl-7 text-[12.5px]"
          data-testid="select-filter-search"
        />
      </div>

      <div
        v-if="truncated"
        role="status"
        data-testid="select-filter-truncated"
        class="rounded-md border border-warn-line bg-warn px-2 py-1 text-[11px] text-warn-ink"
      >
        候选值较多，仅显示前部分结果，请输入关键词缩小范围
      </div>

      <div v-if="membersQuery.isLoading.value" class="py-4 text-center text-[12px] text-muted-foreground">
        正在加载候选值…
      </div>

      <div
        v-else-if="membersQuery.isError.value"
        class="flex flex-col items-center gap-2 rounded-md border border-danger-line bg-danger p-2.5 text-center text-[12px] text-danger-ink"
      >
        <span>候选值加载失败</span>
        <Button variant="outline" size="mini" type="button" @click="membersQuery.refetch()">
          <RotateCw :size="12" aria-hidden="true" />
          重试
        </Button>
      </div>

      <div
        v-else-if="!items.length"
        class="py-4 text-center text-[12px] text-muted-foreground"
      >
        暂无匹配候选项
      </div>

      <div v-else class="scroll-area flex max-h-[210px] flex-col gap-0.5">
        <button
          v-for="item in items"
          :key="item"
          type="button"
          role="option"
          :aria-selected="selected.includes(item)"
          class="flex items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-[12.5px] transition-colors hover:bg-accent"
          :class="selected.includes(item) ? 'bg-accent font-medium text-primary' : 'text-foreground'"
          @click="toggleItem(item)"
        >
          <span class="truncate">{{ item }}</span>
          <Check v-if="selected.includes(item)" :size="14" class="shrink-0" aria-hidden="true" />
        </button>
      </div>

      <div class="flex items-center justify-between border-t border-border pt-2">
        <span class="text-[11px] text-muted-foreground">
          已选 {{ selected.length }} 项
        </span>
        <Button
          variant="ghost"
          size="mini"
          type="button"
          :disabled="!selected.length"
          @click="clearSelection"
        >
          清除
        </Button>
      </div>
    </div>
  </div>
</template>
