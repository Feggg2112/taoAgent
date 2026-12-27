<script setup lang="ts">
/** 无权访问页（P-05）。普通业务员访问受控管理页面时展示，明确身份边界并提供返回业务首页入口。 */
import { Button } from '@agent-studio/ui'
import { LayoutDashboard, Plus, ShieldBan } from '@lucide/vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useHomeRoute } from '@/router/home'
import { useSessionStore } from '@/stores/session'

const session = useSessionStore()
const home = useHomeRoute()
</script>

<template>
  <div
    data-forbidden-page
    class="grid flex-1 place-items-center overflow-auto px-6 py-5 max-[760px]:px-3.5"
  >
    <section
      class="flex w-full max-w-[500px] flex-col items-center gap-3 rounded-2xl border border-border bg-card px-7 py-[34px] text-center shadow-[var(--as-shadow-panel)] max-[760px]:px-5 max-[760px]:py-7"
    >
      <div
        class="grid size-[58px] place-items-center rounded-2xl bg-danger text-danger-ink"
        aria-hidden="true"
      >
        <ShieldBan :size="26" :stroke-width="1.8" />
      </div>

      <StatusBadge tone="danger">403 · 权限不足</StatusBadge>

      <h1 class="m-0 text-[20px] font-[740] tracking-[-0.015em] text-foreground">
        无权访问管理页面
      </h1>

      <p class="m-0 text-[13.5px] leading-[1.65] text-muted-foreground">
        <template v-if="session.user && !session.isAdmin">
          当前登录账号「{{ session.user.display_name }}」（{{ session.user.login_name }}）为普通业务员，无权访问数据源管理、用户与权限、AI 配置等平台管理页面。如需管理权限，请联系平台管理员授予。
        </template>
        <template v-else-if="session.user">
          当前登录账号「{{ session.user.display_name }}」（{{ session.user.login_name }}）暂时无法访问目标页面，请返回首页继续操作。
        </template>
        <template v-else>
          当前账号无权访问平台管理页面，请返回业务首页继续使用，或联系平台管理员确认权限。
        </template>
      </p>

      <div class="mt-1.5 flex flex-wrap justify-center gap-2">
        <Button as-child data-forbidden-home>
          <RouterLink :to="home">
            <Plus :size="15" :stroke-width="1.9" aria-hidden="true" />
            返回业务首页
          </RouterLink>
        </Button>
        <Button v-if="!session.isAdmin" as-child variant="outline">
          <RouterLink :to="{ name: 'boards' }">
            <LayoutDashboard :size="15" :stroke-width="1.8" aria-hidden="true" />
            前往我的看板
          </RouterLink>
        </Button>
      </div>
    </section>
  </div>
</template>
