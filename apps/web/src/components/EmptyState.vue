<script setup lang="ts">
/** 空状态组件，支持工作台首屏引导（hero）、表内无结果（inline）与管理列表空态（list）。 */
import { Button, Card } from '@agent-studio/ui'
import { Table, Upload } from '@lucide/vue'

/** EmptyState 组件属性。 */
interface Props {
  /** 展示变体。 @default 'hero' */
  variant?: 'hero' | 'inline' | 'list'
  /** 主标题文案（仅 hero 变体使用）。 */
  title?: string
  /** 说明文案。 */
  description?: string
}

const props = withDefaults(defineProps<Props>(), {
  variant: 'hero',
  title: '从 Excel 或 CSV 开始',
  description: '上传表格，用自然语言设计你的查询页面',
})

const emit = defineEmits<{
  /** 点击“上传表格”按钮时触发。 */
  upload: []
  /** 点击“体验示例数据”按钮时触发。 */
  sample: []
}>()
</script>

<template>
  <div v-if="props.variant === 'hero'" id="empty" class="m-auto px-4 pt-5 pb-[5vh] text-center">
    <img src="/sheet.svg" alt="" width="256" height="166" class="inline-block opacity-95" />
    <h1 class="mt-3.5 mb-1.5 text-[22px] font-bold text-foreground">{{ props.title }}</h1>
    <p class="my-1 mb-5 text-muted-foreground">{{ props.description }}</p>
    <div class="mt-6 flex flex-wrap justify-center gap-3">
      <Button id="upload" variant="default" size="lg" @click="emit('upload')">
        <Upload :size="16" />
        <span>上传表格</span>
      </Button>
      <Button id="sample" variant="outline" size="lg" @click="emit('sample')">
        <Table :size="16" />
        <span>体验示例数据</span>
      </Button>
    </div>
  </div>
  <p v-else-if="props.variant === 'inline'" id="none" class="m-6 text-center text-muted-foreground">
    {{ props.description }}
  </p>
  <Card v-else class="p-6 text-muted-foreground">
    {{ props.description }}
  </Card>
</template>
