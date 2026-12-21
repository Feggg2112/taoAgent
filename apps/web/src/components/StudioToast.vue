<script setup lang="ts">
/** 全局轻提示胶囊组件（对齐高保真 #toast 规范：深色胶囊底、底部居中、220ms 弹簧入场）。 */
import { useToast } from '@/composables/useToast'

const { message, toastKey } = useToast()
</script>

<template>
  <Teleport to="body">
    <div
      v-if="message"
      :key="toastKey"
      role="status"
      aria-live="polite"
      class="pointer-events-none fixed bottom-6 left-1/2 z-[120] max-w-[90vw] -translate-x-1/2 rounded-[10px] bg-[#202338] px-4 py-[9px] text-[13px] font-medium text-white shadow-[0_8px_28px_rgba(0,0,0,0.25)] animate-[toastIn_0.22s_var(--as-ease-spring)]"
    >
      {{ message }}
    </div>
  </Teleport>
</template>
