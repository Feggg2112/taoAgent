<script setup lang="ts">
/** 空状态：说明为什么是空的，以及下一步做什么。没有数据时使用，出错时用 ErrorState。 */
import { Inbox } from '@lucide/vue'
import type { Component } from 'vue'

/** EmptyState 组件属性。 */
interface Props {
  /** 标题，直接说明现状，例如“还没有看板”。 */
  title: string
  /** 补充说明。 */
  description?: string
  /** 图标。 @default 收件箱 */
  icon?: Component
}

const { icon = Inbox } = defineProps<Props>()

defineSlots<{
  /** 下一步操作的按钮。 */
  default?: () => unknown
}>()
</script>

<template>
  <div
    class="flex flex-col items-center justify-center gap-2.5 rounded-[14px] border-[1.5px] border-dashed border-border bg-[color-mix(in_srgb,var(--secondary)_55%,var(--card))] px-6 py-[42px] text-center"
  >
    <div class="grid size-[50px] place-items-center rounded-[14px] bg-accent text-primary">
      <component :is="icon" :size="22" :stroke-width="1.8" aria-hidden="true" />
    </div>
    <p class="m-0 text-[15px] font-[680]">{{ title }}</p>
    <p v-if="description" class="m-0 max-w-[460px] text-[13px] leading-[1.6] text-muted-foreground">
      {{ description }}
    </p>
    <div v-if="$slots.default" class="mt-1.5 flex flex-wrap justify-center gap-2">
      <slot />
    </div>
  </div>
</template>
