<script setup lang="ts">
/** 地址不存在。资源不存在或无权查看时由各页面用 ErrorState 显示，不跳到这里。 */
import { Button } from '@agent-studio/ui'
import { SearchX } from '@lucide/vue'
import { useHomeRoute } from '@/router/home'
import EmptyState from './EmptyState.vue'

const home = useHomeRoute()
</script>

<template>
  <div class="grid flex-1 place-items-center px-6 py-5">
    <EmptyState
      class="w-full max-w-[520px]"
      title="没有找到这个页面"
      description="地址可能输错了，或者页面已经移动。"
      :icon="SearchX"
    >
      <Button as-child size="sm"><RouterLink :to="home">返回首页</RouterLink></Button>
    </EmptyState>
  </div>
</template>
