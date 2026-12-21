/** 全局轻提示状态管理，供 Studio / Editor / Share 共用高保真胶囊 Toast。 */
import { readonly, ref } from 'vue'

const toastMessage = ref('')
const toastKey = ref(0)
let hideTimer: ReturnType<typeof setTimeout> | null = null

/** 展示全局轻提示（默认 2500ms 自动淡出）。 */
export function showToast(message: string, durationMs = 2500) {
  if (hideTimer) {
    clearTimeout(hideTimer)
    hideTimer = null
  }
  toastMessage.value = message
  toastKey.value += 1
  if (message) {
    hideTimer = setTimeout(() => {
      toastMessage.value = ''
      hideTimer = null
    }, durationMs)
  }
}

/** 获取只读轻提示状态与触发函数。 */
export function useToast() {
  return {
    message: readonly(toastMessage),
    toastKey: readonly(toastKey),
    showToast,
  }
}
