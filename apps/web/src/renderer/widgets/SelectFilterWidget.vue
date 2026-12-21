<script setup lang="ts">
/** 独立下拉筛选平权组件（高保真 SelectFilterTile）：实时联动数据组件，点击控件防选中冲突。 */
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@agent-studio/ui'
import { Filter } from '@lucide/vue'
import { computed, inject, ref, watch } from 'vue'
import type { SelectFilterNode } from '@/protocol'
import { DASHBOARD_RUNTIME_KEY } from '../runtime'

const ALL_OPTION = '__as_all__'

interface Props {
  /** 下拉筛选节点配置。 */
  node: SelectFilterNode
}

const props = defineProps<Props>()
const runtime = inject(DASHBOARD_RUNTIME_KEY)

const selected = ref('')
const options = ref<string[]>([])
const isDesign = computed(() => runtime?.mode.value === 'design')
const datasetId = computed(() => runtime?.resolveDatasetId(props.node) ?? null)

async function loadOptions() {
  if (props.node.props.options?.length) {
    options.value = props.node.props.options
    return
  }
  if (!runtime || !datasetId.value) return
  options.value = await runtime.fetchDistinctOptions(datasetId.value, props.node.props.field)
}

watch(
  () => [props.node.props.field, props.node.props.options, datasetId.value],
  () => {
    void loadOptions()
  },
  { immediate: true, deep: true },
)

watch(
  () => runtime?.resetEpoch.value,
  () => {
    selected.value = ''
  },
)

function handleChange(val: unknown) {
  const next = val === ALL_OPTION ? '' : String(val ?? '')
  selected.value = next
  runtime?.setNodeFilters(
    props.node.id,
    next ? [{ field: props.node.props.field, op: 'eq', value: next }] : [],
    true,
  )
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
      <Filter :size="14" class="shrink-0 text-primary" />
      <span class="truncate">{{ props.node.props.label || props.node.props.field }}</span>
    </div>
    <div class="mt-2" @click.stop>
      <Select :model-value="selected || ALL_OPTION" @update:model-value="handleChange">
        <SelectTrigger
          class="h-[34px] text-[13px]"
          :aria-label="props.node.props.label || props.node.props.field"
        >
          <SelectValue :placeholder="props.node.props.placeholder || '全部'" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem v-if="props.node.props.clearable !== false" :value="ALL_OPTION">
            {{ props.node.props.placeholder || '全部' }}
          </SelectItem>
          <SelectItem v-for="opt in options" :key="opt" :value="opt">
            {{ opt }}
          </SelectItem>
        </SelectContent>
      </Select>
    </div>
  </div>
</template>
