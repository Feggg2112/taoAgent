<script setup lang="ts">
/** 独立分段切换平权组件（高保真 SegmentFilterTile）：高保真 `.as-seg` 胶囊槽与无障碍 `aria-pressed`。 */
import { SlidersHorizontal } from '@lucide/vue'
import { computed, inject, ref, watch } from 'vue'
import type { SegmentFilterNode } from '@/protocol'
import { DASHBOARD_RUNTIME_KEY } from '../runtime'

interface Props {
  /** 分段切换节点配置。 */
  node: SegmentFilterNode
}

const props = defineProps<Props>()
const runtime = inject(DASHBOARD_RUNTIME_KEY)

const activeValue = ref('')
const options = ref<string[]>([])
const isDesign = computed(() => runtime?.mode.value === 'design')
const datasetId = computed(() => runtime?.resolveDatasetId(props.node) ?? null)

async function loadOptions() {
  if (props.node.props.options?.length) {
    options.value = props.node.props.options
    return
  }
  if (!runtime || !datasetId.value) return
  options.value = (
    await runtime.fetchDistinctOptions(datasetId.value, props.node.props.field)
  ).slice(0, 8)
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
    activeValue.value = ''
  },
)

function choose(val: string) {
  activeValue.value = val
  runtime?.setNodeFilters(
    props.node.id,
    val ? [{ field: props.node.props.field, op: 'eq', value: val }] : [],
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
      <SlidersHorizontal :size="14" class="shrink-0 text-primary" />
      <span class="truncate">{{ props.node.props.label || props.node.props.field }}</span>
    </div>
    <div class="as-seg mt-2 flex-wrap" @click.stop>
      <button
        v-if="props.node.props.includeAll !== false"
        type="button"
        :aria-pressed="activeValue === ''"
        :class="{ on: activeValue === '' }"
        @click="choose('')"
      >
        {{ props.node.props.allLabel || '全部' }}
      </button>
      <button
        v-for="opt in options"
        :key="opt"
        type="button"
        :aria-pressed="activeValue === opt"
        :class="{ on: activeValue === opt }"
        @click="choose(opt)"
      >
        {{ opt }}
      </button>
    </div>
  </div>
</template>
