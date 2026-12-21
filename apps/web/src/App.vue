<script setup lang="ts">
/** 应用根组件：统一配置 Lucide 图标默认尺寸与描边，挂载路由视图与全局轻提示胶囊。 */
import { setLucideProps } from '@lucide/vue'
import { RouterView } from 'vue-router'
import StudioToast from '@/components/StudioToast.vue'

setLucideProps({ size: 16, strokeWidth: 1.8 })
</script>

<template>
  <RouterView />
  <StudioToast />
</template>
