/** 访客分享页锁定发布时的主题。 */
import { onScopeDispose, toValue, watchEffect, type MaybeRefOrGetter } from 'vue'
import { toThemeChoice, useThemeStore } from '@/stores/theme'

/**
 * 在当前组件存在期间锁定主题，离开后恢复访客自己的偏好。
 *
 * ```ts
 * useLockedTheme(() => page.data.value?.theme)
 * ```
 *
 * @param theme 分享接口返回的 `theme`。还没有取到时为空，此时不锁定。
 */
export function useLockedTheme(
  theme: MaybeRefOrGetter<{ accent: string; mode: string } | null | undefined>,
): void {
  const store = useThemeStore()
  watchEffect(() => {
    const value = toValue(theme)
    store.setLock(value ? toThemeChoice(value) : null)
  })
  onScopeDispose(() => store.setLock(null))
}
