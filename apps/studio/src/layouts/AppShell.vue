<script setup lang="ts">
/** 公共外壳：54px 顶栏、208px 侧栏，整屏锁定，只有内容区滚动。 */
import { computed } from 'vue'
import BrandMark from '@/components/BrandMark.vue'
import { useHomeRoute } from '@/router/home'
import { useSessionStore } from '@/stores/session'
import AssistantStatus from './AssistantStatus.vue'
import SidebarDrawer from './SidebarDrawer.vue'
import SidebarNav from './SidebarNav.vue'
import ThemeSwitcher from './ThemeSwitcher.vue'

/** AppShell 组件属性。 */
interface Props {
  /** 是否显示侧栏。登录页和编辑器只要顶栏。 */
  sidebar: boolean
}

const { sidebar } = defineProps<Props>()

defineSlots<{
  /** 页面内容，占满侧栏以外的区域，自行安排内部滚动。 */
  default: () => unknown
}>()

const session = useSessionStore()
const home = useHomeRoute()
// 登录状态读取失败时没有用户，侧栏没有可显示的入口
const showSidebar = computed(() => sidebar && session.user !== null)
</script>

<template>
  <div class="flex h-dvh w-full flex-col overflow-hidden">
    <header
      v-if="$route.name !== 'board-editor'"
      class="z-40 flex h-[54px] shrink-0 items-center gap-2.5 border-b border-border bg-card px-4 max-[760px]:gap-1.5 max-[760px]:px-2.5"
    >
      <SidebarDrawer v-if="showSidebar" />
      <component
        :is="session.user ? 'RouterLink' : 'div'"
        :to="session.user ? home : undefined"
        :aria-label="session.user ? 'Tao Agent，返回首页' : undefined"
        class="as-brand-hover inline-flex shrink-0 items-center gap-[9px] rounded-[10px] px-1.5 py-1 transition-colors"
        :class="session.user && 'hover:bg-secondary'"
      >
        <BrandMark />
        <span class="text-[15px] font-[750] tracking-[-0.02em] whitespace-nowrap">Tao Agent</span>
      </component>
      <div id="topbar-start" class="flex min-w-0 items-center gap-2.5 empty:hidden" />
      <AssistantStatus v-if="showSidebar" />
      <div class="flex-1" />
      <div id="topbar-end" class="flex shrink-0 items-center gap-2 empty:hidden" />
      <ThemeSwitcher />
    </header>
    <div class="flex min-h-0 flex-1">
      <aside
        v-if="showSidebar"
        class="z-30 flex w-[208px] shrink-0 flex-col gap-1 border-r border-border bg-card px-2.5 py-3 max-[1040px]:w-[178px] max-[760px]:hidden"
      >
        <SidebarNav />
      </aside>
      <main class="stage-wash relative flex min-w-0 flex-1 flex-col overflow-hidden">
        <slot />
      </main>
    </div>
  </div>
</template>
