<script setup lang="ts">
/**
 * 往顶栏里放内容，例如编辑器的看板名、撤销和保存按钮。页面离开时自动移除。
 *
 * ```vue
 * <TopbarSlot position="start">看板名</TopbarSlot>
 * <TopbarSlot position="end"><Button>保存</Button></TopbarSlot>
 * ```
 */

/** TopbarSlot 组件属性。 */
interface Props {
  /** `start` 在品牌标志之后，`end` 在主题切换之前。 */
  position: 'start' | 'end'
}

defineProps<Props>()

defineSlots<{
  /** 要放进顶栏的内容。 */
  default: () => unknown
}>()
</script>

<template>
  <!-- 首次渲染时顶栏可能还没挂上，defer 等同一轮渲染完成后再移动 -->
  <Teleport defer :to="`#topbar-${position}`"><slot /></Teleport>
</template>
