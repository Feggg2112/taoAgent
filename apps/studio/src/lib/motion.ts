/** 动效开关。系统要求减少动态效果时，页面直接显示结果，不播放位移和波纹。 */

/** 是否应当跳过动画。运行环境不支持查询时也跳过。 */
export function prefersReducedMotion(): boolean {
  if (typeof window.matchMedia !== 'function') return true
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/** 播放一段动画并等它结束。减少动态效果或元素不存在时立即完成。 */
export async function play(
  element: Element | null | undefined,
  frames: Keyframe[],
  options: KeyframeAnimationOptions,
): Promise<void> {
  if (!element || typeof element.animate !== 'function' || prefersReducedMotion()) return
  // 元素被移除或动画被取消时也算结束，不影响后续步骤
  await element.animate(frames, options).finished.catch(() => {})
}

/** 等待一段时间，减少动态效果时不等。只用于让用户看清成功状态。 */
export function pause(ms: number): Promise<void> {
  return prefersReducedMotion()
    ? Promise.resolve()
    : new Promise((resolve) => setTimeout(resolve, ms))
}
