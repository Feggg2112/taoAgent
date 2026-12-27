<script setup lang="ts">
/** 窄屏（760px 及以下）的侧栏：由顶栏按钮打开的左侧抽屉，换页后自动收起。 */
import { Menu, X } from '@lucide/vue'
import {
  DialogClose,
  DialogContent,
  DialogOverlay,
  DialogPortal,
  DialogRoot,
  DialogTitle,
  DialogTrigger,
} from 'reka-ui'
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import SidebarNav from './SidebarNav.vue'

const open = ref(false)
const route = useRoute()
watch(
  () => route.fullPath,
  () => (open.value = false),
)
</script>

<template>
  <DialogRoot v-model:open="open">
    <DialogTrigger
      aria-label="打开导航"
      class="grid size-8 shrink-0 place-items-center rounded-lg text-muted-foreground hover:bg-secondary min-[761px]:hidden"
    >
      <Menu :size="18" aria-hidden="true" />
    </DialogTrigger>
    <DialogPortal>
      <DialogOverlay class="fixed inset-0 z-120 bg-[var(--as-backdrop)] min-[761px]:hidden" />
      <DialogContent
        :aria-describedby="undefined"
        class="fixed inset-y-0 left-0 z-120 flex w-[min(82vw,280px)] animate-[pageSlideLeft_0.2s_var(--as-ease-out)] flex-col gap-1 border-r border-border bg-card px-2.5 py-3 outline-none min-[761px]:hidden"
      >
        <div class="mb-1 flex items-center justify-between pl-[11px]">
          <DialogTitle class="m-0 text-[14px] font-[700]">导航</DialogTitle>
          <DialogClose
            aria-label="关闭导航"
            class="grid size-8 place-items-center rounded-lg text-muted-foreground hover:bg-secondary"
          >
            <X :size="16" aria-hidden="true" />
          </DialogClose>
        </div>
        <SidebarNav />
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>
