<script setup lang="ts">
/**
 * 组合筛选栏平权组件（高保真 FilterBarTile）：
 * 紧凑 `10px 14px` 容器、前置 `ListFilter` 图标、内置 `33px` 筛选控件、全空提示与查询/重置联动。
 */
import {
  Button,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@agent-studio/ui'
import { ListFilter, RotateCcw, Search } from '@lucide/vue'
import { computed, inject, reactive, ref, watch } from 'vue'
import type { FilterBarItemSpec, FilterBarNode, FilterCondition } from '@/protocol'
import { DASHBOARD_RUNTIME_KEY } from '../runtime'

const ALL_OPTION = '__as_all__'

interface Props {
  /** 组合筛选栏节点配置。 */
  node: FilterBarNode
}

const props = defineProps<Props>()
const runtime = inject(DASHBOARD_RUNTIME_KEY)

const drafts = reactive<Record<string, [string, string]>>({})
const dynamicOptions = ref<Record<string, string[]>>({})

const isDesign = computed(() => runtime?.mode.value === 'design')
const datasetId = computed(() => runtime?.resolveDatasetId(props.node) ?? null)

function resetLocalDrafts() {
  for (const key of Object.keys(drafts)) delete drafts[key]
  for (const item of props.node.props.items) {
    drafts[item.id] = ['', '']
  }
}

async function loadOptions() {
  if (!runtime || !datasetId.value) return
  const next: Record<string, string[]> = {}
  for (const item of props.node.props.items) {
    if (item.control !== 'select' && item.control !== 'segment') continue
    if (item.options?.length) {
      next[item.id] = item.options
      continue
    }
    next[item.id] = await runtime.fetchDistinctOptions(datasetId.value, item.field)
  }
  dynamicOptions.value = next
}

watch(
  () => [props.node.props.items, datasetId.value],
  () => {
    resetLocalDrafts()
    void loadOptions()
  },
  { immediate: true, deep: true },
)

watch(
  () => runtime?.resetEpoch.value,
  () => {
    resetLocalDrafts()
  },
)

function buildConditions(): FilterCondition[] {
  const result: FilterCondition[] = []
  for (const item of props.node.props.items) {
    const pair = drafts[item.id] ?? ['', '']
    if (item.control === 'dateRange' || item.control === 'numberRange') {
      const parseVal = (raw: string) =>
        item.control === 'numberRange' && Number.isFinite(Number(raw)) ? Number(raw) : raw
      if (pair[0] !== '') {
        result.push({ field: item.field, op: 'gte', value: parseVal(pair[0]) })
      }
      if (pair[1] !== '') {
        result.push({ field: item.field, op: 'lte', value: parseVal(pair[1]) })
      }
    } else if (pair[0] !== '') {
      const op =
        item.operator === 'contains' || (item.control === 'input' && !item.operator)
          ? 'contains'
          : 'eq'
      result.push({ field: item.field, op, value: pair[0] })
    }
  }
  return result
}

function updateItem(item: FilterBarItemSpec, idx: 0 | 1, val: string) {
  const cur = drafts[item.id] ?? ['', '']
  drafts[item.id] = idx === 0 ? [val, cur[1]] : [cur[0], val]
  runtime?.setNodeFilters(props.node.id, buildConditions(), false)
}

function handleQuery() {
  runtime?.setNodeFilters(props.node.id, buildConditions(), true)
}

function handleReset() {
  resetLocalDrafts()
  runtime?.resetFilters()
}
</script>

<template>
  <div
    class="flex h-full items-center rounded-[14px] border border-border bg-card px-3.5 py-2.5 shadow-[var(--as-shadow-card)]"
  >
    <div
      v-if="props.node.props.items.length === 0"
      class="w-full py-1 text-center text-xs text-muted-foreground"
    >
      点击右侧设置或顶部字段开关以勾选要显示的筛选项
    </div>

    <form
      v-else
      class="flex w-full flex-wrap items-center gap-2.5"
      :class="isDesign && 'pl-6 pr-6'"
      autocomplete="off"
      @submit.prevent="handleQuery"
    >
      <ListFilter :size="16" class="shrink-0 text-primary" aria-hidden="true" />

      <div
        v-for="item in props.node.props.items"
        :key="item.id"
        class="flex min-w-[148px] items-center gap-1.5"
        @click.stop
      >
        <span class="shrink-0 text-xs font-medium text-muted-foreground">
          {{ item.label || item.field }}
        </span>

        <Select
          v-if="item.control === 'select'"
          :model-value="drafts[item.id]?.[0] || ALL_OPTION"
          @update:model-value="
            (val) => updateItem(item, 0, val === ALL_OPTION ? '' : String(val ?? ''))
          "
        >
          <SelectTrigger
            class="h-[33px] min-w-[116px] text-[13px]"
            :aria-label="item.label || item.field"
          >
            <SelectValue :placeholder="item.placeholder || '全部'" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem :value="ALL_OPTION">{{ item.placeholder || '全部' }}</SelectItem>
            <SelectItem v-for="opt in dynamicOptions[item.id] ?? []" :key="opt" :value="opt">
              {{ opt }}
            </SelectItem>
          </SelectContent>
        </Select>

        <div v-else-if="item.control === 'segment'" class="as-seg">
          <button
            type="button"
            :aria-pressed="(drafts[item.id]?.[0] ?? '') === ''"
            :class="{ on: (drafts[item.id]?.[0] ?? '') === '' }"
            @click="updateItem(item, 0, '')"
          >
            全部
          </button>
          <button
            v-for="opt in dynamicOptions[item.id] ?? []"
            :key="opt"
            type="button"
            :aria-pressed="drafts[item.id]?.[0] === opt"
            :class="{ on: drafts[item.id]?.[0] === opt }"
            @click="updateItem(item, 0, opt)"
          >
            {{ opt }}
          </button>
        </div>

        <div
          v-else-if="item.control === 'dateRange' || item.control === 'numberRange'"
          class="flex items-center gap-1"
        >
          <Input
            :model-value="drafts[item.id]?.[0] ?? ''"
            :type="item.control === 'dateRange' ? 'date' : 'number'"
            step="any"
            placeholder="起"
            class="h-[33px] w-[112px] text-[13px]"
            :aria-label="`${item.label || item.field}起始`"
            @update:model-value="(val) => updateItem(item, 0, val)"
          />
          <span class="shrink-0 text-xs text-muted-foreground">至</span>
          <Input
            :model-value="drafts[item.id]?.[1] ?? ''"
            :type="item.control === 'dateRange' ? 'date' : 'number'"
            step="any"
            placeholder="止"
            class="h-[33px] w-[112px] text-[13px]"
            :aria-label="`${item.label || item.field}结束`"
            @update:model-value="(val) => updateItem(item, 1, val)"
          />
        </div>

        <Input
          v-else
          :model-value="drafts[item.id]?.[0] ?? ''"
          type="text"
          class="h-[33px] w-[170px] text-[13px]"
          :placeholder="item.placeholder || `搜索${item.label || item.field}`"
          :aria-label="item.label || item.field"
          @update:model-value="(val) => updateItem(item, 0, val)"
        />
      </div>

      <div class="ml-auto flex shrink-0 items-center gap-1.5" @click.stop>
        <Button
          v-if="props.node.props.showQueryButton !== false"
          type="submit"
          size="sm"
          class="h-[33px]"
        >
          <Search :size="13.5" />
          <span>{{ props.node.props.queryLabel || '查询' }}</span>
        </Button>
        <Button
          v-if="props.node.props.showResetButton !== false"
          type="button"
          variant="ghost"
          size="mini"
          class="h-[33px]"
          @click="handleReset"
        >
          <RotateCcw :size="13" />
          <span>{{ props.node.props.resetLabel || '重置' }}</span>
        </Button>
      </div>
    </form>
  </div>
</template>
