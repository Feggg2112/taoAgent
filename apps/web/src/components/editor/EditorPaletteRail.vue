<script setup lang="ts">
/**
 * 编辑器左侧轨 2：12 类平权组件库（3 大分组 × 2 列网格，支持跨栏拖入右侧画布或单击快速插入）。
 */
import {
  BarChart3,
  ChartLine,
  ChartPie,
  Filter,
  GripVertical,
  Heading,
  ListFilter,
  MousePointerClick,
  Search,
  SlidersHorizontal,
  Table2,
  Type,
  Wallet,
} from '@lucide/vue'
import type { Component } from 'vue'
import { COMPONENT_REGISTRY, type ComponentGroupKey, type DashboardNodeType } from '@/protocol'

const emit = defineEmits<{
  /** 单击快速插入指定类型组件到当前页。 */
  insert: [type: DashboardNodeType]
}>()

const groups: Array<{ key: ComponentGroupKey; label: string }> = [
  { key: 'basic', label: '基础展示组件' },
  { key: 'filter', label: '输入与筛选组件' },
  { key: 'data', label: '数据与图表组件' },
]

const iconMap: Record<string, Component> = {
  Heading,
  Type,
  MousePointerClick,
  ListFilter,
  Filter,
  Search,
  SlidersHorizontal,
  Wallet,
  ChartLine,
  BarChart3,
  ChartPie,
  Table2,
}

function itemsByGroup(key: ComponentGroupKey) {
  return COMPONENT_REGISTRY.filter((item) => item.group === key)
}

function onDragStart(event: DragEvent, type: DashboardNodeType) {
  if (!event.dataTransfer) return
  event.dataTransfer.setData('application/x-agent-widget-type', type)
  event.dataTransfer.effectAllowed = 'copy'
}
</script>

<template>
  <div class="as-thin-scroll flex h-full flex-col gap-4 overflow-y-auto p-3.5">
    <div class="as-notice text-[12px]">
      按住任意组件直接拖入右侧 12 列自由画布，或单击快速插入当前页。
    </div>

    <div v-for="group in groups" :key="group.key" class="space-y-2">
      <div class="px-0.5 text-[11px] font-semibold tracking-[0.04em] text-muted-foreground">
        {{ group.label }}（{{ itemsByGroup(group.key).length }}）
      </div>
      <div class="grid grid-cols-2 gap-2">
        <button
          v-for="item in itemsByGroup(group.key)"
          :key="item.type"
          type="button"
          draggable="true"
          :title="`${item.description}（默认 ${item.defaultSpan}/12 列）`"
          :data-palette-type="item.type"
          class="group flex cursor-grab items-center gap-2 rounded-[10px] border border-border bg-card px-2.5 py-[9px] text-left text-[12.5px] font-[550] text-foreground transition-all select-none hover:-translate-y-px hover:border-primary hover:bg-accent hover:text-primary hover:shadow-[0_4px_12px_color-mix(in_srgb,var(--primary)_10%,transparent)] active:scale-[0.97] active:cursor-grabbing"
          @dragstart="onDragStart($event, item.type)"
          @click="emit('insert', item.type)"
        >
          <component :is="iconMap[item.icon] || Type" :size="15" class="shrink-0 text-primary" />
          <span class="min-w-0 flex-1 truncate">{{ item.label }}</span>
          <GripVertical
            :size="13"
            class="ml-auto shrink-0 opacity-35 transition-opacity group-hover:opacity-85"
          />
        </button>
      </div>
    </div>
  </div>
</template>
