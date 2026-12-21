<script setup lang="ts">
/**
 * 标题平权组件（高保真 CanvasTitleTile）：
 * - H1 主标题 `clamp(21px,2.1vw,26px)` 720 字重；
 * - H2 分区标题带左侧 `4×17px` `--primary` 强调竖条；
 * - 预览/分享态完全透明无框融入画布背景。
 */
import { computed, inject } from 'vue'
import type { HeadingNode } from '@/protocol'
import { DASHBOARD_RUNTIME_KEY } from '../runtime'

interface Props {
  /** 标题组件节点配置。 */
  node: HeadingNode
}

const props = defineProps<Props>()
const runtime = inject(DASHBOARD_RUNTIME_KEY)

const isDesign = computed(() => runtime?.mode.value === 'design')

const alignClass = computed(() => {
  if (props.node.props.align === 'center') return 'text-center items-center'
  if (props.node.props.align === 'right') return 'text-right items-end'
  return 'text-left items-start'
})
</script>

<template>
  <div
    class="flex h-full flex-col justify-center py-2"
    :class="[alignClass, isDesign ? 'px-8' : 'px-1']"
  >
    <h1
      v-if="props.node.props.level === 'h1'"
      class="text-[clamp(21px,2.1vw,26px)] leading-[1.3] font-[720] tracking-[-0.6px] text-foreground"
    >
      {{ props.node.props.text }}
    </h1>
    <h2
      v-else
      class="flex items-center gap-2 text-[17px] leading-[1.35] font-[680] tracking-[-0.3px] text-foreground"
      :class="props.node.props.align === 'center' && 'justify-center'"
    >
      <span
        class="inline-block h-[17px] w-1 shrink-0 rounded-[4px] bg-primary"
        aria-hidden="true"
      />
      <span>{{ props.node.props.text }}</span>
    </h2>
    <p
      v-if="props.node.props.subtitle"
      class="mt-[3px] text-xs leading-[1.55] text-muted-foreground"
    >
      {{ props.node.props.subtitle }}
    </p>
  </div>
</template>
