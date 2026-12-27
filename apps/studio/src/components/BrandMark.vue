<script setup lang="ts">
/** 品牌标志 LOGO 06-F。悬停动效由外层的 `as-brand-hover` 触发，百叶错位，整块不旋转。 */
import { useId } from 'vue'

/** BrandMark 组件属性。 */
interface Props {
  /** 边长，像素。 @default 30 */
  size?: number
}

const { size = 30 } = defineProps<Props>()

// 同一页会出现多个标志，裁剪与渐变的编号必须唯一
const id = useId()
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 64 64" fill="none" aria-hidden="true">
    <defs>
      <clipPath :id="`${id}-clip`"><circle cx="32" cy="32" r="22" /></clipPath>
      <linearGradient
        :id="`${id}-dome`"
        x1="10"
        y1="10"
        x2="52"
        y2="30"
        gradientUnits="userSpaceOnUse"
      >
        <stop offset="0" stop-color="var(--c1)" />
        <stop offset="1" stop-color="var(--c2)" />
      </linearGradient>
    </defs>
    <g :clip-path="`url(#${id}-clip)`">
      <g transform="rotate(-45 32 32)">
        <g data-part="dome">
          <rect x="0" y="4" width="64" height="26.2" :fill="`url(#${id}-dome)`" />
        </g>
        <g data-part="r1">
          <g class="c6f-r1">
            <rect x="2" y="33.3" width="30.5" height="4.8" rx="1.6" fill="var(--c2)" />
            <rect x="35.3" y="33.3" width="26" height="4.8" rx="1.6" fill="var(--c3)" />
          </g>
        </g>
        <g data-part="r2">
          <g class="c6f-r2">
            <rect x="2" y="40.9" width="23" height="3.7" rx="1.5" fill="var(--c4)" />
            <rect x="27.8" y="40.9" width="34" height="3.7" rx="1.5" fill="var(--c1)" />
          </g>
        </g>
        <g data-part="r3">
          <g class="c6f-r3">
            <rect x="2" y="47.3" width="33.5" height="2.6" rx="1.2" fill="var(--c3)" />
            <rect x="38.2" y="47.3" width="22" height="2.6" rx="1.2" fill="var(--c4)" />
          </g>
        </g>
        <g data-part="r4">
          <g class="c6f-r4">
            <rect x="8" y="52" width="48" height="1.6" rx="0.8" fill="var(--c2)" />
          </g>
        </g>
      </g>
    </g>
  </svg>
</template>
