<script setup lang="ts">
/**
 * 组合筛选条组件（`filter_bar`）。
 *
 * 按协议顺序渲染 `select`、`segment`、`search`、`month` 四类筛选控件，
 * 并在配置了 `reset` 规则或存在已改筛选项时提供一键重置按钮。
 */

import { Button } from '@agent-studio/ui'
import { RotateCcw } from '@lucide/vue'
import { computed } from 'vue'
import type {
  FilterBarWidget,
  MemberVariable,
  SearchVariable,
  TimeVariable,
  TimeWindow,
} from '@/protocol'
import MemberSelectControl from '../components/controls/MemberSelectControl.vue'
import MonthPickerControl from '../components/controls/MonthPickerControl.vue'
import SearchInputControl from '../components/controls/SearchInputControl.vue'
import SegmentControl from '../components/controls/SegmentControl.vue'
import { useRendererRuntime } from '../types'

/** FilterBarWidget 组件属性。 */
interface Props {
  /** 筛选条组件定义。 */
  widget: FilterBarWidget
}

const props = defineProps<Props>()
const runtime = useRendererRuntime('FilterBarWidget')

const resolvedControls = computed(() =>
  props.widget.props.controls
    .map((ctrl) => ({
      control: ctrl,
      variable: runtime.interaction.getVariable(ctrl.variable_id) ?? null,
    }))
    .filter((entry) => entry.variable !== null),
)

const hasResetRule = computed(() => runtime.interaction.hasRuleFor(props.widget.id, 'reset'))

const hasActiveFilter = computed(() =>
  props.widget.props.controls.some((ctrl) => {
    const val = runtime.interaction.getVariableValue(ctrl.variable_id)
    if (val === null || val === undefined) return false
    if (Array.isArray(val)) return val.length > 0
    if (typeof val === 'string') return val.trim().length > 0
    return true
  }),
)

function asMemberVar(v: unknown): MemberVariable | null {
  return (v as MemberVariable)?.type === 'member' ? (v as MemberVariable) : null
}

function asSearchVar(v: unknown): SearchVariable | null {
  return (v as SearchVariable)?.type === 'search' ? (v as SearchVariable) : null
}

function asTimeVar(v: unknown): TimeVariable | null {
  return (v as TimeVariable)?.type === 'time_window' ? (v as TimeVariable) : null
}

function memberValue(variableId: string): string[] | null {
  const val = runtime.interaction.getVariableValue(variableId)
  return Array.isArray(val) ? val : null
}

function searchValue(variableId: string): string | null {
  const val = runtime.interaction.getVariableValue(variableId)
  return typeof val === 'string' ? val : null
}

function timeValue(variableId: string): TimeWindow | null {
  const val = runtime.interaction.getVariableValue(variableId)
  return val && typeof val === 'object' && !Array.isArray(val) ? (val as TimeWindow) : null
}

function onReset(): void {
  if (hasResetRule.value) {
    runtime.interaction.dispatchEvent(props.widget.id, 'reset')
  } else {
    runtime.interaction.resetVariables(props.widget.props.controls.map((c) => c.variable_id))
  }
}
</script>

<template>
  <section
    :data-widget-id="widget.id"
    data-widget-type="filter_bar"
    tabindex="-1"
    class="flex flex-col gap-2.5 rounded-[14px] border border-border bg-card px-4 py-3 text-card-foreground shadow-[var(--as-shadow-card)] outline-none focus-visible:ring-2 focus-visible:ring-ring"
  >
    <div v-if="widget.props.title" class="text-[13px] font-[650] text-foreground">
      {{ widget.props.title }}
    </div>

    <div class="flex flex-wrap items-end gap-3">
      <template v-for="(entry, idx) in resolvedControls" :key="`${entry.control.variable_id}-${idx}`">
        <MemberSelectControl
          v-if="entry.control.kind === 'select' && asMemberVar(entry.variable)"
          :context="runtime.context.value"
          :variable="asMemberVar(entry.variable)!"
          :model-value="memberValue(entry.control.variable_id)"
          :on-page-error="runtime.reportPageError"
          @update:model-value="runtime.interaction.setVariableValue(entry.control.variable_id, $event)"
        />
        <SegmentControl
          v-else-if="entry.control.kind === 'segment' && asMemberVar(entry.variable)"
          :context="runtime.context.value"
          :variable="asMemberVar(entry.variable)!"
          :model-value="memberValue(entry.control.variable_id)"
          :on-page-error="runtime.reportPageError"
          @update:model-value="runtime.interaction.setVariableValue(entry.control.variable_id, $event)"
        />
        <SearchInputControl
          v-else-if="entry.control.kind === 'search' && asSearchVar(entry.variable)"
          :variable="asSearchVar(entry.variable)!"
          :model-value="searchValue(entry.control.variable_id)"
          @update:model-value="runtime.interaction.setVariableValue(entry.control.variable_id, $event)"
        />
        <MonthPickerControl
          v-else-if="entry.control.kind === 'month' && asTimeVar(entry.variable)"
          :variable="asTimeVar(entry.variable)!"
          :model-value="timeValue(entry.control.variable_id)"
          @update:model-value="runtime.interaction.setVariableValue(entry.control.variable_id, $event)"
        />
      </template>

      <Button
        v-if="hasResetRule || hasActiveFilter"
        variant="outline"
        size="sm"
        type="button"
        data-testid="filter-bar-reset"
        class="h-8.5"
        @click="onReset"
      >
        <RotateCcw :size="13" aria-hidden="true" />
        重置
      </Button>
    </div>
  </section>
</template>
