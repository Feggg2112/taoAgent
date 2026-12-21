<script setup lang="ts">
/** 通用按钮组件，基于 Reka UI Primitive 与 cva 变体，支持 as-child 多态渲染。 */
import { Primitive, type PrimitiveProps } from 'reka-ui'
import type { HTMLAttributes } from 'vue'
import { cn } from '../../../lib/utils'
import { buttonVariants, type ButtonVariants } from './index'

/** Button 组件属性。 */
interface Props extends PrimitiveProps {
  /** 视觉变体。 @default 'default' */
  variant?: ButtonVariants['variant']
  /** 尺寸规格。 @default 'default' */
  size?: ButtonVariants['size']
  /** 追加的自定义类名。 */
  class?: HTMLAttributes['class']
}

const props = withDefaults(defineProps<Props>(), {
  as: 'button',
})
</script>

<template>
  <Primitive
    data-slot="button"
    :as="props.as"
    :as-child="props.asChild"
    :class="cn(buttonVariants({ variant: props.variant, size: props.size }), props.class)"
  >
    <slot />
  </Primitive>
</template>
