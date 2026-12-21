<script setup lang="ts">
/**
 * 品牌标志组件：LOGO 06-F（交织光栅 / Bento Weave 06）。
 * 内联 SVG 直接响应全局 --c1 ~ --c4 四色交响令牌，并支持悬停交织与 AI 思考往复动效。
 */
import { computed, useId } from 'vue'

/** BrandMark 组件属性。 */
interface Props {
  /** 尺寸规格（px）。 @default 30 */
  size?: number
  /** 是否开启 AI 生成中的往复编织循环动效。 @default false */
  thinking?: boolean
  /** 是否允许自身悬停触发百叶交错动效（放入已有 .as-brand-hover 父容器时可关闭）。 @default false */
  hoverable?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  size: 30,
  thinking: false,
  hoverable: false,
})

// 使用组件实例唯一 ID，避免同一页面渲染多个标志时 clipPath / linearGradient ID 冲突
const uid = useId()
const clipId = computed(() => `as06f-clip-${uid}`)
const domeId = computed(() => `as06f-dome-${uid}`)
</script>

<template>
  <svg
    :width="props.size"
    :height="props.size"
    viewBox="0 0 64 64"
    fill="none"
    aria-hidden="true"
    class="block shrink-0"
    :class="{
      'as-brand-thinking': props.thinking,
      'as-brand-hover': props.hoverable,
    }"
  >
    <defs>
      <clipPath :id="clipId">
        <circle cx="32" cy="32" r="22" />
      </clipPath>
      <linearGradient :id="domeId" x1="10" y1="10" x2="52" y2="30" gradientUnits="userSpaceOnUse">
        <stop
          offset="0"
          style="stop-color: var(--c1, #6747e8); transition: stop-color 0.28s ease"
        />
        <stop
          offset="1"
          style="stop-color: var(--c2, #ec4899); transition: stop-color 0.28s ease"
        />
      </linearGradient>
    </defs>
    <g :clip-path="`url(#${clipId})`">
      <g transform="rotate(-45 32 32)">
        <rect x="4" y="6" width="56" height="24.2" :fill="`url(#${domeId})`" />
        <g class="c6f-r1">
          <rect
            x="2"
            y="33.3"
            width="30.5"
            height="4.8"
            rx="1.6"
            style="fill: var(--c2, #ec4899); transition: fill 0.28s ease"
          />
          <rect
            x="35.3"
            y="33.3"
            width="26"
            height="4.8"
            rx="1.6"
            style="fill: var(--c3, #06b6d4); transition: fill 0.28s ease"
          />
        </g>
        <g class="c6f-r2">
          <rect
            x="2"
            y="40.9"
            width="23"
            height="3.7"
            rx="1.5"
            style="fill: var(--c4, #f59e0b); transition: fill 0.28s ease"
          />
          <rect
            x="27.8"
            y="40.9"
            width="34"
            height="3.7"
            rx="1.5"
            style="fill: var(--c1, #6747e8); transition: fill 0.28s ease"
          />
        </g>
        <g class="c6f-r3">
          <rect
            x="2"
            y="47.3"
            width="33.5"
            height="2.6"
            rx="1.2"
            style="fill: var(--c3, #06b6d4); transition: fill 0.28s ease"
          />
          <rect
            x="38.2"
            y="47.3"
            width="22"
            height="2.6"
            rx="1.2"
            style="fill: var(--c4, #f59e0b); transition: fill 0.28s ease"
          />
        </g>
        <g class="c6f-r4">
          <rect
            x="8"
            y="52.0"
            width="48"
            height="1.6"
            rx="0.8"
            style="fill: var(--c2, #ec4899); transition: fill 0.28s ease"
          />
        </g>
      </g>
    </g>
  </svg>
</template>
