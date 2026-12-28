<script setup lang="ts">
/** 侧栏内容：按角色显示的入口和左下角账号菜单。桌面侧栏与窄屏抽屉共用。 */
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@agent-studio/ui'
import { ChevronRight, LogOut } from '@lucide/vue'
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { isProblem } from '@/api/problem'
import { showToast } from '@/composables/toast'
import { navFor } from '@/router/registry'
import { useSessionStore } from '@/stores/session'

const session = useSessionStore()
const route = useRoute()
const router = useRouter()

const groups = computed(() => navFor(session.isAdmin ? 'admin' : 'member'))
const current = computed(() => route.meta.nav ?? route.name)
const roleName = computed(() => (session.isAdmin ? '平台管理员' : '普通业务员'))
// 按字符取首字，避免生僻字被截成半个
const initial = computed(() => Array.from(session.user?.display_name ?? '')[0] ?? '')

const leaving = ref(false)

function navEntryClasses(groupId: string, isCurrent: boolean) {
  if (groupId === 'create') {
    return [
      'mb-2 h-[38px] justify-center gap-[7px] rounded-[10px] bg-primary text-[13.5px] font-[620] text-primary-foreground hover:brightness-106 active:scale-[0.985]',
      isCurrent
        ? 'shadow-[0_0_0_2px_var(--card),0_0_0_4px_color-mix(in_srgb,var(--primary)_45%,transparent),0_3px_12px_var(--as-glow)]'
        : 'shadow-[0_3px_12px_var(--as-glow)]',
    ]
  }
  return [
    'h-9 gap-[9px] rounded-[9px] px-[11px] text-[13.5px]',
    isCurrent
      ? 'bg-accent font-[620] text-primary'
      : 'font-medium text-muted-foreground hover:bg-secondary hover:text-foreground',
  ]
}

async function logout() {
  if (leaving.value) return
  leaving.value = true
  try {
    await session.logout()
    await router.push({ name: 'login' })
    showToast('已退出登录')
  } catch (error) {
    showToast(isProblem(error) ? `没有退出成功：${error.detail}` : '没有退出成功', 'error')
  } finally {
    leaving.value = false
  }
}
</script>

<template>
  <nav aria-label="主导航" class="scroll-area -m-1 flex flex-1 flex-col gap-1 p-1">
    <template v-for="(group, index) in groups" :key="group.id">
      <hr
        v-if="index > 0 && group.id !== 'work'"
        class="mx-1.5 my-2 h-px border-0 bg-border"
        aria-hidden="true"
      />
      <p
        v-if="group.label"
        class="m-0 px-[11px] pt-1 pb-0.5 text-[11px] font-[650] tracking-[0.05em] text-muted-foreground"
      >
        {{ group.label }}
      </p>
      <RouterLink
        v-for="entry in group.entries"
        :key="entry.to"
        :to="{ name: entry.to }"
        :aria-current="current === entry.to ? 'page' : undefined"
        class="flex w-full shrink-0 items-center transition-all duration-150"
        :class="navEntryClasses(group.id, current === entry.to)"
      >
        <component :is="entry.icon" :size="16" :stroke-width="1.8" aria-hidden="true" />
        {{ entry.label }}
      </RouterLink>
    </template>
  </nav>

  <div v-if="session.user" class="shrink-0 border-t border-border pt-2.5">
    <DropdownMenu>
      <DropdownMenuTrigger
        :aria-label="`账号菜单，${session.user.display_name}`"
        class="flex w-full items-center gap-[9px] rounded-[10px] border border-border bg-secondary px-2.5 py-2 text-left transition-colors hover:border-primary/35 hover:bg-card"
      >
        <span
          aria-hidden="true"
          class="grid size-[30px] shrink-0 place-items-center rounded-full text-[12px] font-bold"
          :class="session.isAdmin ? 'bg-warn text-warn-ink' : 'bg-accent text-primary'"
        >
          {{ initial }}
        </span>
        <span class="min-w-0 flex-1">
          <span class="block truncate text-[13px] leading-[1.25] font-[650]">
            {{ session.user.display_name }}
          </span>
          <span class="block truncate text-[11.5px] text-muted-foreground">{{ roleName }}</span>
        </span>
        <ChevronRight :size="14" class="shrink-0 text-muted-foreground" aria-hidden="true" />
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="start" :side-offset="8" class="w-[220px]">
        <div class="px-2.5 py-2">
          <p class="m-0 truncate text-[13px] font-[680]">{{ session.user.display_name }}</p>
          <p class="m-0 truncate text-[11.5px] text-muted-foreground">
            {{ session.user.login_name }}
          </p>
        </div>
        <DropdownMenuSeparator />
        <DropdownMenuItem variant="destructive" :disabled="leaving" @select="logout">
          <LogOut :size="14" aria-hidden="true" />退出登录
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  </div>
</template>
