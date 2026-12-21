/**
 * 双维四色交响全局主题状态仓库：
 * - 维度一：色系和弦（violet / blue / emerald / amber），驱动 --c1~--c4 与全站主色。
 * - 维度二：外观模式（light / dark / system），支持实时跟随 OS 深浅色并持久化。
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import type { StyleSpec } from '@/types/spec'

/** 支持的四色交响主题色系 ID。 */
export type ThemeAccent = 'violet' | 'blue' | 'emerald' | 'amber'

/** 支持的外观模式偏好（system 随操作系统实时解析）。 */
export type ThemeAppearance = 'light' | 'dark' | 'system'

/** 实际渲染在 <html> 上的深浅外观。 */
export type ResolvedThemeMode = 'light' | 'dark'

/** 主题偏好快照，用于对话切换主题与撤销联动。 */
export interface ThemeSnapshot {
  accent: ThemeAccent
  appearance: ThemeAppearance
}

/** 主题色系注册表条目。 */
export interface AccentOption {
  id: ThemeAccent
  name: string
  /** 四色和弦预览圆点（对应 --c1 ~ --c4）。 */
  chord: readonly [string, string, string, string]
}

/** 主题外观注册表条目。 */
export interface AppearanceOption {
  id: ThemeAppearance
  name: string
}

const STORAGE_KEY_ACCENT = 'agent-studio:accent'
const STORAGE_KEY_APPEARANCE = 'agent-studio:appearance'

/** 四套内置四色交响和弦注册表（新增色系时只需扩展此处与 tokens.css）。 */
export const ACCENT_OPTIONS: readonly AccentOption[] = [
  { id: 'violet', name: '星云紫', chord: ['#6747e8', '#ec4899', '#06b6d4', '#f59e0b'] },
  { id: 'blue', name: '商务蓝', chord: ['#1d63dc', '#7c3aed', '#06b6d4', '#f97316'] },
  { id: 'emerald', name: '翡翠青', chord: ['#0d9473', '#0284c7', '#84cc16', '#f59e0b'] },
  { id: 'amber', name: '琥珀橙', chord: ['#ea580c', '#e11d48', '#facc15', '#6366f1'] },
]

/** 三种外观模式注册表。 */
export const APPEARANCE_OPTIONS: readonly AppearanceOption[] = [
  { id: 'light', name: '浅色' },
  { id: 'dark', name: '深色' },
  { id: 'system', name: '跟随系统' },
]

function isAccent(value: string | null): value is ThemeAccent {
  return ACCENT_OPTIONS.some((item) => item.id === value)
}

function isAppearance(value: string | null): value is ThemeAppearance {
  return APPEARANCE_OPTIONS.some((item) => item.id === value)
}

function safeReadStorage(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function safeWriteStorage(key: string, value: string) {
  try {
    localStorage.setItem(key, value)
  } catch {
    // 隐私模式或存储配额已满时降级为内存态生效
  }
}

/** 管理全局双维主题状态、DOM 同步、系统深浅监听与本地持久化。 */
export const useThemeStore = defineStore('theme', () => {
  const storedAccent = safeReadStorage(STORAGE_KEY_ACCENT)
  const storedAppearance = safeReadStorage(STORAGE_KEY_APPEARANCE)

  const accent = ref<ThemeAccent>(isAccent(storedAccent) ? storedAccent : 'violet')
  const appearance = ref<ThemeAppearance>(
    isAppearance(storedAppearance) ? storedAppearance : 'light',
  )

  const mediaQuery =
    typeof window !== 'undefined' && window.matchMedia
      ? window.matchMedia('(prefers-color-scheme: dark)')
      : null
  const systemIsDark = ref(Boolean(mediaQuery?.matches))

  // 每次用户在顶栏手动修改主题时递增，供工作台撤销判断是否保留用户最新手动选择
  const manualChangeTick = ref(0)

  const resolvedMode = computed<ResolvedThemeMode>(() => {
    if (appearance.value === 'system') return systemIsDark.value ? 'dark' : 'light'
    return appearance.value
  })

  const currentAccentOption = computed(
    () => ACCENT_OPTIONS.find((item) => item.id === accent.value) ?? ACCENT_OPTIONS[0],
  )

  /** 将当前双维主题写入 <html> 根节点属性，确保 Portal 浮层与全站同步换肤。 */
  function applyToDocument() {
    if (typeof document === 'undefined') return
    const root = document.documentElement
    root.setAttribute('data-accent', accent.value)
    root.setAttribute('data-mode', resolvedMode.value)
    root.classList.toggle('dark', resolvedMode.value === 'dark')
  }

  /** 注册系统深浅偏好变化监听（仅在未卸载且存在 matchMedia 时生效）。 */
  function bindSystemListener() {
    if (!mediaQuery) return
    const onChange = (event: MediaQueryListEvent) => {
      systemIsDark.value = event.matches
      if (appearance.value === 'system') applyToDocument()
    }
    mediaQuery.addEventListener('change', onChange)
  }

  function setAccent(next: ThemeAccent, options?: { manual?: boolean }) {
    accent.value = next
    safeWriteStorage(STORAGE_KEY_ACCENT, next)
    applyToDocument()
    if (options?.manual !== false) manualChangeTick.value++
  }

  function setAppearance(next: ThemeAppearance, options?: { manual?: boolean }) {
    appearance.value = next
    safeWriteStorage(STORAGE_KEY_APPEARANCE, next)
    applyToDocument()
    if (options?.manual !== false) manualChangeTick.value++
  }

  function captureSnapshot(): ThemeSnapshot {
    return { accent: accent.value, appearance: appearance.value }
  }

  function restoreSnapshot(snapshot: ThemeSnapshot) {
    accent.value = snapshot.accent
    appearance.value = snapshot.appearance
    safeWriteStorage(STORAGE_KEY_ACCENT, snapshot.accent)
    safeWriteStorage(STORAGE_KEY_APPEARANCE, snapshot.appearance)
    applyToDocument()
  }

  /**
   * 将后端 PageSpec 的三态 theme 字段映射至双维全局主题（不触发 manualChangeTick）。
   * 仅在对话指令或恢复默认样式确实改变 spec.style.theme 时调用。
   */
  function syncFromPageTheme(pageTheme: StyleSpec['theme']) {
    if (pageTheme === 'business-blue') {
      accent.value = 'blue'
      appearance.value = 'light'
    } else if (pageTheme === 'dark') {
      appearance.value = 'dark'
    } else {
      accent.value = 'violet'
      appearance.value = 'light'
    }
    safeWriteStorage(STORAGE_KEY_ACCENT, accent.value)
    safeWriteStorage(STORAGE_KEY_APPEARANCE, appearance.value)
    applyToDocument()
  }

  /** 恢复默认主题（星云紫 + 浅色）。 */
  function resetToDefault() {
    restoreSnapshot({ accent: 'violet', appearance: 'light' })
  }

  /** 启动时立即应用一次并开始监听 OS 主题变化。 */
  function init() {
    applyToDocument()
    bindSystemListener()
  }

  return {
    accent,
    appearance,
    resolvedMode,
    currentAccentOption,
    manualChangeTick,
    init,
    applyToDocument,
    setAccent,
    setAppearance,
    captureSnapshot,
    restoreSnapshot,
    syncFromPageTheme,
    resetToDefault,
  }
})
