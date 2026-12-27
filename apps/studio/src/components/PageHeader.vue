<script setup lang="ts">
/** 资源页页头：标题、说明和右侧操作。固定在内容区顶部，不随列表滚动。 */

/** PageHeader 组件属性。 */
interface Props {
  /** 页面标题。 */
  title: string
  /** 标题下方的一句说明，没有时不占位。 */
  description?: string
}

defineProps<Props>()

defineSlots<{
  /** 标题右侧的页签或徽标。 */
  aside?: () => unknown
  /** 页头右侧的操作按钮。 */
  actions?: () => unknown
}>()
</script>

<template>
  <header class="mb-4 flex shrink-0 flex-wrap items-end justify-between gap-3.5">
    <div class="min-w-0">
      <div class="flex flex-wrap items-center gap-2.5">
        <h1 class="m-0 text-[21px] leading-[1.3] font-[740] tracking-[-0.02em]">{{ title }}</h1>
        <slot name="aside" />
      </div>
      <p v-if="description" class="m-0 mt-0.5 text-[13px] text-muted-foreground">
        {{ description }}
      </p>
    </div>
    <div v-if="$slots.actions" class="flex flex-wrap items-center gap-2">
      <slot name="actions" />
    </div>
  </header>
</template>
