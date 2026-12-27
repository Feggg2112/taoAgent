/**
 * 主题：四种色系 × 浅色、深色、跟随系统。
 *
 * - 每个账号和未登录状态各记一份，互不影响。
 * - 访客分享页锁定发布时的主题，锁定期间不读也不写访客自己的偏好。
 */
import { defineStore } from 'pinia'
import { computed, ref, watchEffect } from 'vue'
import { readJson, writeJson } from '@/lib/storage'

/** 色系，与 packages/ui 的 `data-accent` 对应。 */
export const ACCENTS = [
  { id: 'violet', name: '星云紫' },
  { id: 'blue', name: '商务蓝' },
  { id: 'emerald', name: '翡翠青' },
  { id: 'amber', name: '琥珀橙' },
] as const

/** 外观。 */
export const MODES = [
  { id: 'light', name: '浅色' },
  { id: 'dark', name: '深色' },
  { id: 'system', name: '跟随系统' },
] as const

/** 色系代码。 */
export type Accent = (typeof ACCENTS)[number]['id']
/** 外观代码。 */
export type Mode = (typeof MODES)[number]['id']

/** 一份主题偏好。 */
export interface ThemeChoice {
  /** 色系。 */
  accent: Accent
  /** 外观。 */
  mode: Mode
}

const DEFAULT: ThemeChoice = { accent: 'violet', mode: 'light' }

/** 最近一次生效的偏好，只供 index.html 在首屏前套用，避免闪白。 */
const LAST_KEY = 'tao:theme:last'

/** 某个账号的存储键，未登录时为 `guest`。账号编号带前缀，不会与它重名。 */
export function themeKey(userId: string | null): string {
  return `tao:theme:${userId ?? 'guest'}`
}

/** 校验外部来的主题值。存储被改坏，或后端增加了新色系时，用默认值补上。 */
export function toThemeChoice(value: unknown): ThemeChoice {
  const { accent, mode } = (value ?? {}) as Partial<Record<keyof ThemeChoice, unknown>>
  return {
    accent: ACCENTS.find((item) => item.id === accent)?.id ?? DEFAULT.accent,
    mode: MODES.find((item) => item.id === mode)?.id ?? DEFAULT.mode,
  }
}

/** 主题 store。 */
export const useThemeStore = defineStore('theme', () => {
  const owner = ref<string | null>(null)
  const choice = ref<ThemeChoice>(toThemeChoice(readJson(themeKey(null))))
  /** 分享页锁定的主题，没有锁定时为空。 */
  const lock = ref<ThemeChoice | null>(null)

  const media =
    typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-color-scheme: dark)')
      : null
  const systemDark = ref(media?.matches ?? false)
  media?.addEventListener('change', (event) => (systemDark.value = event.matches))

  /** 正在生效的主题。 */
  const active = computed(() => lock.value ?? choice.value)
  /** 正在生效的深浅，已把“跟随系统”换算成具体值。 */
  const resolvedMode = computed<'light' | 'dark'>(() => {
    const { mode } = active.value
    if (mode === 'system') return systemDark.value ? 'dark' : 'light'
    return mode
  })
  /** 是否被分享页锁定，锁定时不显示主题入口。 */
  const locked = computed(() => lock.value !== null)

  // 同步执行，图表等按变量取色的代码在主题变化后立刻能读到新值
  watchEffect(
    () => {
      const root = document.documentElement
      root.dataset.accent = active.value.accent
      root.dataset.mode = resolvedMode.value
      // packages/ui 的 dark: 变体按类名判断
      root.classList.toggle('dark', resolvedMode.value === 'dark')
    },
    { flush: 'sync' },
  )

  /** 切换到某个账号的偏好，`null` 为未登录。没有记录过时用默认主题。 */
  function useOwner(userId: string | null) {
    owner.value = userId
    choice.value = toThemeChoice(readJson(themeKey(userId)))
    // 分享页上也会读会话，不能让访客的偏好因此改变
    if (!locked.value) writeJson(LAST_KEY, choice.value)
  }

  /** 修改当前账号的偏好。锁定时忽略。 */
  function choose(patch: Partial<ThemeChoice>) {
    if (locked.value) return
    choice.value = { ...choice.value, ...patch }
    writeJson(themeKey(owner.value), choice.value)
    writeJson(LAST_KEY, choice.value)
  }

  /** 锁定或解除锁定，只由 `useLockedTheme` 调用。 */
  function setLock(value: ThemeChoice | null) {
    lock.value = value
  }

  // 同一账号在另一个标签页改了主题时跟着变
  window.addEventListener('storage', (event) => {
    if (event.key === themeKey(owner.value)) choice.value = toThemeChoice(readJson(event.key))
  })

  return { choice, active, resolvedMode, locked, useOwner, choose, setLock }
})
