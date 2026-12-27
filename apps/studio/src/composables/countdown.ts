/** 倒计时，用于限速、来源繁忙等需要等待的情形。 */
import { computed, onScopeDispose, ref } from 'vue'

/** 按截止时间计算剩余秒数。标签页在后台时定时器会变慢，按截止时间算不会少算。 */
export function useCountdown() {
  const deadline = ref(0)
  const now = ref(Date.now())
  let timer: ReturnType<typeof setInterval> | undefined

  function stop() {
    clearInterval(timer)
    timer = undefined
  }

  /** 从现在起倒数。传入 0 或 `null` 表示清除。 */
  function start(seconds: number | null) {
    stop()
    now.value = Date.now()
    deadline.value = seconds ? now.value + seconds * 1000 : 0
    if (!seconds) return
    timer = setInterval(() => {
      now.value = Date.now()
      if (now.value >= deadline.value) stop()
    }, 1000)
  }

  onScopeDispose(stop)

  /** 剩余秒数，到时间后为 0。 */
  const remaining = computed(() => Math.max(0, Math.ceil((deadline.value - now.value) / 1000)))
  return { remaining, start }
}
