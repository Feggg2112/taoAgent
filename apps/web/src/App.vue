<script setup lang="ts">
/** 应用根组件：统一配置 Lucide 图标默认尺寸与描边，并在正式展示模式下隐藏顶栏。 */
import { setLucideProps } from '@lucide/vue'
import { RouterView } from 'vue-router'
import AppHeader from '@/components/AppHeader.vue'
import { useWorkspaceStore } from '@/stores/workspace'

setLucideProps({ size: 17, strokeWidth: 1.8 })

const ws = useWorkspaceStore()
</script>

<template>
  <AppHeader v-show="!ws.formal" />
  <RouterView />
</template>
