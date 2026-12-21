<script setup lang="ts">
/** 顶部全局导航栏，包含 LOGO 06-F 品牌标识、路由切换、隐私提示与双维全局主题切换器。 */
import { Bot, Box, LayoutGrid, Lock } from '@lucide/vue'
import { computed } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { useWorkspaceStore } from '@/stores/workspace'
import BrandMark from './BrandMark.vue'
import ThemeSwitcher from './ThemeSwitcher.vue'

const route = useRoute()
const ws = useWorkspaceStore()

/** 主导航项配置。 */
const navItems = [
  { to: '/', label: '智能体工作台', icon: LayoutGrid },
  { to: '/agents', label: '智能体管理', icon: Bot },
  { to: '/models', label: '模型管理', icon: Box },
] as const

const canResetStyle = computed(() => route.path === '/' && Boolean(ws.spec))
</script>

<template>
  <header
    class="sticky top-0 z-30 flex items-center gap-[2vw] h-[var(--as-header-height)] px-[2.3vw] bg-card border-b border-border text-card-foreground transition-colors max-[820px]:h-auto max-[820px]:flex-wrap max-[820px]:justify-between max-[820px]:gap-2 max-[820px]:p-2.5"
  >
    <RouterLink
      to="/"
      class="as-brand-hover flex items-center gap-2 mr-[1.5vw] shrink-0 text-[18px] font-bold tracking-[-0.5px] text-foreground no-underline max-[820px]:mr-0"
    >
      <BrandMark :size="30" :thinking="ws.busy" />
      <span>Agent Studio</span>
    </RouterLink>

    <nav
      class="flex items-center gap-[1.8vw] h-full max-[820px]:order-3 max-[820px]:w-full max-[820px]:justify-between max-[820px]:gap-2"
      aria-label="主导航"
    >
      <RouterLink
        v-for="item in navItems"
        :key="item.to"
        :to="item.to"
        class="flex items-center gap-2 h-full px-1.5 pt-[3px] text-[13.5px] whitespace-nowrap no-underline border-b-[3px] transition-colors max-[820px]:h-auto max-[820px]:px-0 max-[820px]:py-1.5 max-[820px]:text-xs max-[820px]:gap-1"
        :class="
          route.path === item.to
            ? 'text-primary border-primary font-semibold'
            : 'text-muted-foreground border-transparent hover:text-primary hover:border-primary/50'
        "
      >
        <component :is="item.icon" :size="16" />
        <span>{{ item.label }}</span>
      </RouterLink>
    </nav>

    <div class="ml-auto flex items-center gap-3 shrink-0 max-[820px]:order-2">
      <span
        class="flex items-center gap-1.5 text-xs text-muted-foreground whitespace-nowrap max-[970px]:hidden"
      >
        <Lock :size="14" />
        <span>数据在本地处理</span>
      </span>
      <ThemeSwitcher :show-reset-style="canResetStyle" @reset-style="ws.restoreDefaultStyle()" />
    </div>
  </header>
</template>
