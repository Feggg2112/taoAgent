<script setup lang="ts">
/** 文本说明平权组件（高保真 TextNoteTile）：支持白底卡片与浅底卡片，空内容友好占位。 */
import { computed, inject } from 'vue'
import type { TextNode } from '@/protocol'
import { DASHBOARD_RUNTIME_KEY } from '../runtime'

interface Props {
  /** 文本说明组件节点配置。 */
  node: TextNode
}

const props = defineProps<Props>()
const runtime = inject(DASHBOARD_RUNTIME_KEY)
const isDesign = computed(() => runtime?.mode.value === 'design')

const toneClass = computed(() => {
  if (props.node.props.tone === 'accent') {
    return 'border-border bg-secondary text-foreground'
  }
  if (props.node.props.tone === 'muted') {
    return 'border-border bg-secondary text-muted-foreground'
  }
  return 'border-border bg-card text-foreground'
})
</script>

<template>
  <div
    class="flex h-full flex-col justify-center rounded-[14px] border px-[17px] py-[15px] shadow-[var(--as-shadow-card)]"
    :class="toneClass"
  >
    <div
      v-if="props.node.title"
      class="text-[14px] font-[650] text-foreground"
      :class="isDesign && 'pl-5 pr-6'"
    >
      {{ props.node.title }}
    </div>
    <p
      class="text-[13.5px] leading-[1.64] whitespace-pre-line text-muted-foreground"
      :class="props.node.title ? 'mt-2' : isDesign ? 'pl-5 pr-6' : ''"
    >
      {{ props.node.props.content || '点击组件在右侧编辑说明文本…' }}
    </p>
  </div>
</template>
