<script setup lang="ts">
/** 骨架屏：首次加载时占位。已有内容后再刷新，不要换回骨架屏。 */

/** SkeletonBlock 组件属性。 */
interface Props {
  /** 行数。 @default 3 */
  lines?: number
  /** 每行高度，像素。表格行、卡片等可以调高。 @default 12 */
  lineHeight?: number
  /** 给读屏软件的说明。 @default '正在加载' */
  label?: string
}

const { lines = 3, lineHeight = 12, label = '正在加载' } = defineProps<Props>()
</script>

<template>
  <div role="status" class="flex flex-col gap-[9px] py-2">
    <span class="sr-only">{{ label }}</span>
    <!-- 末行短一些，看起来像一段文字 -->
    <div
      v-for="line in lines"
      :key="line"
      aria-hidden="true"
      class="animate-[skeletonPulse_1.3s_ease-in-out_infinite] rounded-md bg-muted"
      :style="{ height: `${lineHeight}px`, width: lines > 1 && line === lines ? '62%' : '100%' }"
    />
  </div>
</template>
