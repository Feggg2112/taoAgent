<script setup lang="ts">
/** 错误状态：按错误代码给出标题和下一步，原因用接口返回的说明。旧数据由调用方清掉，不与错误同时显示。 */
import { Button } from '@agent-studio/ui'
import { CircleAlert, RotateCw, TriangleAlert } from '@lucide/vue'
import { computed, watch } from 'vue'
import { useRoute } from 'vue-router'
import { clientProblem, isProblem } from '@/api/problem'
import { useCountdown } from '@/composables/countdown'
import { formatDuration } from '@/lib/duration'
import { useHomeRoute } from '@/router/home'
import { errorGuide } from './error-guide'

/** ErrorState 组件属性。 */
interface Props {
  /** 请求抛出的错误。不是 `ApiProblem` 时按服务异常显示。 */
  error: unknown
  /** 是否正在重试，重试期间按钮不可点。 @default false */
  retrying?: boolean
  /** 紧凑样式，用在卡片或看板组件里。 @default false */
  compact?: boolean
}

const { error, retrying = false, compact = false } = defineProps<Props>()

const emit = defineEmits<{
  /** 用户点了重试。只有可以重试的错误才会触发。 */
  retry: []
}>()

defineSlots<{
  /** 追加的操作按钮，例如“联系管理员”“去确认口径”。 */
  default?: () => unknown
}>()

const route = useRoute()
const home = useHomeRoute()
const problem = computed(() => (isProblem(error) ? error : clientProblem('BAD_RESPONSE')))
const guide = computed(() => errorGuide(problem.value.code, problem.value.retryable))
const icon = computed(() => (guide.value.tone === 'warn' ? TriangleAlert : CircleAlert))

const { remaining, start } = useCountdown()
watch(problem, (value) => start(value.retryAfter), { immediate: true })

// 说明与标题相同时只显示一次
const detail = computed(() =>
  problem.value.detail === guide.value.title ? '' : problem.value.detail,
)
// 只有服务端自己的故障才需要用户转告编号
const requestId = computed(() =>
  ['INTERNAL', 'BAD_RESPONSE'].includes(problem.value.code) ? problem.value.requestId : null,
)

function reload() {
  window.location.reload()
}
</script>

<template>
  <div
    role="alert"
    :data-code="problem.code"
    class="flex flex-col items-center justify-center gap-2 rounded-[14px] border text-center"
    :class="[
      compact ? 'px-3 py-4' : 'px-6 py-9',
      guide.tone === 'warn'
        ? 'border-warn-line bg-warn text-warn-ink'
        : 'border-danger-line bg-danger text-danger-ink',
    ]"
  >
    <component :is="icon" :size="compact ? 18 : 24" :stroke-width="1.8" aria-hidden="true" />
    <p class="m-0 font-[680]" :class="compact ? 'text-[13px]' : 'text-[15px]'">
      {{ guide.title }}
    </p>
    <p v-if="detail" class="m-0 max-w-[460px] text-[12.5px] leading-[1.6]">{{ detail }}</p>
    <p v-if="requestId" class="m-0 text-[11.5px] opacity-80">请求编号 {{ requestId }}</p>
    <div class="mt-1 flex flex-wrap justify-center gap-2 empty:hidden">
      <Button
        v-if="guide.action === 'retry'"
        variant="outline"
        size="sm"
        :disabled="retrying || remaining > 0"
        @click="emit('retry')"
      >
        <RotateCw :size="14" :class="retrying && 'animate-spin'" aria-hidden="true" />
        {{ remaining ? `${formatDuration(remaining)}后可重试` : retrying ? '正在重试…' : '重试' }}
      </Button>
      <Button v-else-if="guide.action === 'reload'" variant="outline" size="sm" @click="reload">
        <RotateCw :size="14" aria-hidden="true" />重新加载
      </Button>
      <Button v-else-if="guide.action === 'login'" as-child variant="outline" size="sm">
        <RouterLink :to="{ name: 'login', query: { redirect: route.fullPath } }">去登录</RouterLink>
      </Button>
      <Button v-else-if="guide.action === 'home'" as-child variant="outline" size="sm">
        <RouterLink :to="home">返回首页</RouterLink>
      </Button>
      <slot />
    </div>
  </div>
</template>
