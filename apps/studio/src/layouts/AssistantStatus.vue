<script setup lang="ts">
/** 助手不可用时在顶栏说明原因。已保存页面和分享不依赖助手，要讲清楚它们照常可用。 */
import { Cpu } from '@lucide/vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useSystemStatus } from '@/composables/system-status'

const { assistantIssue } = useSystemStatus()

const REASONS = {
  worker: '助手后台没有运行，暂时不能对话',
  model: '没有可用的模型，暂时不能对话',
}
</script>

<template>
  <StatusBadge
    v-if="assistantIssue"
    tone="info"
    :icon="Cpu"
    :title="`${REASONS[assistantIssue]}。已保存的页面和分享照常可用`"
  >
    助手暂不可用<span class="max-[760px]:hidden">&nbsp;· 已保存页面照常可用</span>
  </StatusBadge>
</template>
