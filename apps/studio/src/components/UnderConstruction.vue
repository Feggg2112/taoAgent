<script setup lang="ts">
/** 还没有实现的页面统一显示这个，不做假功能。由 `pendingPage` 使用。 */
import { Button } from '@agent-studio/ui'
import { Construction } from '@lucide/vue'
import { useHomeRoute } from '@/router/home'
import EmptyState from './EmptyState.vue'

/** UnderConstruction 组件属性。 */
interface Props {
  /** 页面名称。 */
  title: string
  /** 负责实现的任务编号，只写进 `data-task` 供开发核对，不显示给用户。 */
  task: string
}

defineProps<Props>()

const home = useHomeRoute()
</script>

<template>
  <div class="grid flex-1 place-items-center px-6 py-5" :data-task="task">
    <EmptyState
      class="w-full max-w-[520px]"
      :title="`${title} · 建设中`"
      description="这个页面还没有完成，暂时不能使用。"
      :icon="Construction"
    >
      <Button v-if="$route.meta.layout === 'focus'" as-child variant="outline" size="sm">
        <RouterLink :to="home">返回首页</RouterLink>
      </Button>
    </EmptyState>
  </div>
</template>
