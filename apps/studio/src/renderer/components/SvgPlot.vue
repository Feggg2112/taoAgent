<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { ECharts, EChartsCoreOption } from 'echarts/core'
import { echarts } from '../echarts'
import { useThemeRevision } from '../theme'

const props = defineProps<{ buildOption: (el: HTMLElement) => EChartsCoreOption | null }>()
const emit = defineEmits<{ selectRow: [index: number] }>()
const host = ref<HTMLElement | null>(null)
const theme = useThemeRevision()
let chart: ECharts | undefined
let observer: ResizeObserver | undefined
const option = computed(() => {
  void theme.value
  return host.value ? props.buildOption(host.value) : null
})

let dirty = true
function render() {
  const el = host.value
  if (!el || !option.value) {
    chart?.clear()
    return
  }
  const { clientWidth: width, clientHeight: height } = el
  if (!width || !height) return
  if (!chart) {
    chart = echarts.init(el, undefined, { renderer: 'svg', width, height })
    chart.on('click', ({ dataIndex }) => {
      if (typeof dataIndex === 'number') emit('selectRow', dataIndex)
    })
    dirty = true
  } else if (chart.getWidth() !== width || chart.getHeight() !== height) {
    chart.resize({ width, height })
  }
  if (dirty) {
    chart.setOption(option.value, true)
    dirty = false
  }
}

watch(
  option,
  () => {
    dirty = true
    render()
  },
  { flush: 'post' },
)
onMounted(() => {
  if (typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver(render)
    observer.observe(host.value!)
  }
})
onBeforeUnmount(() => {
  observer?.disconnect()
  chart?.dispose()
})
</script>

<template>
  <div ref="host" class="h-[260px] w-full min-w-0" role="img" />
</template>
