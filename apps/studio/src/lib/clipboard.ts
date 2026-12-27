/** 复制文本到剪贴板。 */

/**
 * 复制文本，返回是否成功。
 * 用 http 地址访问局域网部署时没有 Clipboard API，退回到选中隐藏文本框再复制。
 */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // 没有剪贴板权限时继续尝试旧方式
  }
  const previous = document.activeElement
  const area = document.createElement('textarea')
  area.value = text
  area.readOnly = true
  area.style.cssText = 'position:fixed;top:0;opacity:0'
  // 弹窗会锁定焦点，放在弹窗里面才选得中
  const host = previous?.closest('[role="dialog"],[role="alertdialog"]') ?? document.body
  host.append(area)
  area.select()
  let copied = false
  try {
    copied = document.execCommand('copy')
  } catch {
    copied = false
  }
  area.remove()
  if (previous instanceof HTMLElement) previous.focus()
  return copied
}
