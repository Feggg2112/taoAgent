<script setup lang="ts">
/** 底部短提示的显示位置，全站只挂一个。用 `showToast` 触发。 */
import { currentToast } from '@/composables/toast'
</script>

<template>
  <!-- 播报区域必须一直在页面上，读屏软件才会读出后来填入的内容 -->
  <div
    role="status"
    aria-live="polite"
    class="pointer-events-none fixed bottom-6 left-1/2 z-200 w-max max-w-[min(92vw,520px)] -translate-x-1/2"
  >
    <div
      v-if="currentToast"
      :key="currentToast.id"
      class="animate-[popUp_0.17s_var(--as-ease-out)] rounded-[10px] px-4 py-2 text-[13px] font-medium shadow-[var(--as-shadow-popover)]"
      :class="
        currentToast.tone === 'error'
          ? 'border border-danger-line bg-danger text-danger-ink'
          : 'bg-foreground text-background'
      "
    >
      {{ currentToast.text }}
    </div>
  </div>
</template>
