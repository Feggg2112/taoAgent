/** 底部短提示。只用来确认刚才的操作，需要用户处理的问题写在页面里，不放进提示。 */
import { shallowRef } from 'vue'

/** 一条提示。 */
export interface Toast {
  /** 序号，用来区分内容相同的两次提示。 */
  id: number
  /** 提示内容。 */
  text: string
  /** 失败时用危险色。 */
  tone: 'default' | 'error'
}

/** 当前显示的提示，同一时间只有一条。 */
export const currentToast = shallowRef<Toast | null>(null)

let sequence = 0
let timer: ReturnType<typeof setTimeout> | undefined

/** 显示一条提示，约 3 秒后消失，新的提示会替换旧的。 */
export function showToast(text: string, tone: Toast['tone'] = 'default'): void {
  clearTimeout(timer)
  currentToast.value = { id: ++sequence, text, tone }
  timer = setTimeout(() => (currentToast.value = null), 3200)
}
