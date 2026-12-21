<script setup lang="ts">
/** 独立搜索框平权组件（高保真 SearchFilterTile）：内置 IME 保护与实时过滤联动。 */
import { Button, Input } from '@agent-studio/ui'
import { Search, X } from '@lucide/vue'
import { computed, inject, ref, watch } from 'vue'
import type { SearchInputNode } from '@/protocol'
import { DASHBOARD_RUNTIME_KEY } from '../runtime'

interface Props {
  /** 搜索框节点配置。 */
  node: SearchInputNode
}

const props = defineProps<Props>()
const runtime = inject(DASHBOARD_RUNTIME_KEY)
const keyword = ref('')
const isDesign = computed(() => runtime?.mode.value === 'design')

watch(
  () => runtime?.resetEpoch.value,
  () => {
    keyword.value = ''
  },
)

function applySearch() {
  const trimmed = keyword.value.trim()
  const op = props.node.props.operator ?? 'contains'
  runtime?.setNodeFilters(
    props.node.id,
    trimmed ? [{ field: props.node.props.field, op, value: trimmed }] : [],
    true,
  )
}

function clearSearch() {
  keyword.value = ''
  applySearch()
}
</script>

<template>
  <div
    class="flex h-full flex-col justify-between rounded-[14px] border border-border bg-card px-[17px] py-[15px] shadow-[var(--as-shadow-card)]"
  >
    <div
      class="flex items-center gap-1.5 text-[12.5px] font-medium text-muted-foreground"
      :class="isDesign && 'pl-5 pr-6'"
    >
      <Search :size="14" class="shrink-0 text-primary" />
      <span class="truncate">{{ props.node.props.label || props.node.props.field }}</span>
    </div>
    <form class="mt-2 flex items-center gap-1.5" @submit.prevent="applySearch" @click.stop>
      <Input
        :model-value="keyword"
        type="text"
        class="h-[34px] text-[13px]"
        :placeholder="props.node.props.placeholder || `输入${props.node.props.field}实时过滤…`"
        :aria-label="props.node.props.label || props.node.props.field"
        @update:model-value="(val) => (keyword = val)"
      />
      <Button
        v-if="keyword"
        type="button"
        variant="ghost"
        size="icon"
        class="size-[34px]"
        aria-label="清空关键词"
        @click="clearSearch"
      >
        <X :size="14" />
      </Button>
      <Button
        type="submit"
        variant="secondary"
        size="icon"
        class="size-[34px]"
        aria-label="执行搜索"
      >
        <Search :size="14" />
      </Button>
    </form>
  </div>
</template>
