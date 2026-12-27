<script setup lang="ts">
/** 根组件：按路由选择外壳。登录状态读取失败时显示重试，不当作未登录处理。 */
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ErrorState from '@/components/ErrorState.vue'
import ToastHost from '@/components/ToastHost.vue'
import AppShell from '@/layouts/AppShell.vue'
import { useSessionStore } from '@/stores/session'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()

// 首次导航完成前没有匹配的路由，先不画外壳，避免闪出侧栏
const ready = computed(() => route.matched.length > 0)
const layout = computed(() => route.meta.layout ?? 'workspace')
const blocked = computed(
  () =>
    session.loadError !== null &&
    route.meta.access !== 'public' &&
    route.meta.access !== 'anonymous',
)

const retrying = ref(false)

async function retry() {
  retrying.value = true
  try {
    await session.ensure()
    // 读到登录状态后重新走一遍守卫，该登录的去登录
    await router.replace({ path: route.path, query: route.query, hash: route.hash, force: true })
  } catch {
    // 原因已记在 session.loadError，页面会更新
  } finally {
    retrying.value = false
  }
}
</script>

<template>
  <template v-if="ready">
    <RouterView v-if="layout === 'blank'" />
    <AppShell v-else :sidebar="layout === 'workspace'">
      <div v-if="blocked" class="grid flex-1 place-items-center p-6">
        <ErrorState
          class="w-full max-w-[520px]"
          :error="session.loadError"
          :retrying="retrying"
          @retry="retry"
        />
      </div>
      <RouterView v-else />
    </AppShell>
  </template>
  <ToastHost />
</template>
