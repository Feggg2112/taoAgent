<script setup lang="ts">
/** 游标分页的“加载更多”，放在列表末尾。加载失败时保留已有内容，只在这里提示。 */
import { Button } from '@agent-studio/ui'
import { LoaderCircle } from '@lucide/vue'
import { computed } from 'vue'
import { isProblem } from '@/api/problem'

/** LoadMore 组件属性，可直接取自 `useInfiniteQuery`。 */
interface Props {
  /** 是否还有下一页，即 `next_cursor` 不为空。 */
  hasMore: boolean
  /** 是否正在加载下一页。 @default false */
  loading?: boolean
  /** 加载下一页时的错误，没有时为空。 */
  error?: unknown
  /** 全部加载完后的说明，不传则不显示。 */
  endText?: string
}

const { hasMore, loading = false, error, endText } = defineProps<Props>()

const emit = defineEmits<{
  /** 请求下一页。 */
  load: []
}>()

const reason = computed(() => {
  if (!error) return ''
  return isProblem(error) ? error.detail : '没有加载成功'
})
</script>

<template>
  <div class="flex flex-col items-center gap-1.5 py-3 text-[12.5px] text-muted-foreground">
    <p v-if="reason" role="alert" class="m-0 text-danger-ink">{{ reason }}</p>
    <Button
      v-if="hasMore"
      variant="outline"
      size="sm"
      :disabled="loading"
      :aria-busy="loading"
      @click="emit('load')"
    >
      <LoaderCircle v-if="loading" :size="14" class="animate-spin" aria-hidden="true" />
      {{ loading ? '正在加载…' : reason ? '重新加载' : '加载更多' }}
    </Button>
    <span v-else-if="endText">{{ endText }}</span>
  </div>
</template>
