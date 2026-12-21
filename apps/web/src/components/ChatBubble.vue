<script setup lang="ts">
/** 对话消息列表组件，支持角色气泡、错误态与 AI 思考中 LOGO 06-F 交织动效。 */
import { nextTick, ref, watch } from 'vue'
import type { ChatMessage } from '@/types/spec'
import BrandMark from './BrandMark.vue'

/** ChatBubble 组件属性。 */
interface Props {
  /** 待渲染的对话消息序列。 */
  messages: ChatMessage[]
}

const props = defineProps<Props>()
const containerEl = ref<HTMLDivElement | null>(null)

// 消息数量增加时等 DOM 更新后滚动至底部，保证最新回复可见
watch(
  () => props.messages.length,
  async () => {
    await nextTick()
    if (containerEl.value) {
      containerEl.value.scrollTop = containerEl.value.scrollHeight
    }
  },
)
</script>

<template>
  <div
    id="chat"
    ref="containerEl"
    class="flex-[1_0_240px] min-h-[clamp(220px,33dvh,420px)] overflow-auto text-sm leading-[1.75] as-thin-scroll max-[820px]:flex-[0_0_240px]"
    aria-live="polite"
  >
    <div
      v-for="msg in props.messages"
      :key="msg.id"
      class="mb-2.5 max-w-[94%] px-3.5 py-2.5 break-words whitespace-pre-wrap transition-colors"
      :class="[
        msg.role === 'user'
          ? 'ml-auto rounded-[13px_4px_13px_13px] bg-[var(--as-user-bubble-bg)] text-[var(--as-user-bubble-ink)]'
          : msg.role === 'error'
            ? 'rounded-[4px_13px_13px_13px] border border-destructive/25 bg-[var(--as-danger-soft-bg)] text-[var(--as-danger-soft-ink)]'
            : 'rounded-[4px_13px_13px_13px] border border-border bg-secondary text-secondary-foreground',
        msg.role === 'loading' && 'flex items-center gap-2',
      ]"
      :role="msg.role === 'error' ? 'alert' : undefined"
    >
      <BrandMark v-if="msg.role === 'loading'" :size="18" thinking />
      <span>{{ msg.content }}</span>
    </div>
  </div>
</template>
