/**
 * 双维四色交响全局主题状态仓库：
 * - 维度一：色系和弦（violet / blue / emerald / amber），驱动 --c1~--c4 与全站主色。
 * - 维度二：外观模式（light / dark / system），支持实时跟随 OS 深浅色并持久化。
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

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
const GUEST_KEY_ACCENT = 'agent-studio:guest:accent'
const GUEST_KEY_APPEARANCE = 'agent-studio:guest:appearance'

function userStorageKeys(userId: string) {
  return {
    accent: `agent-studio:user:${userId}:accent`,
    appearance: `agent-studio:user:${userId}:appearance`,
  }
}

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
  // 当前账号作用域：null 表示未登录（guest 独立偏好），非空表示已登录账号 ID
  const activeAccountId = ref<string | null>(null)
  // 分享页隔离锁定状态：锁定期间不读写任何本地存储，退出时原样还原
  const isolatedOverride = ref<{ accent: ThemeAccent; mode: ResolvedThemeMode } | null>(null)

  const resolvedMode = computed<ResolvedThemeMode>(() => {
    if (isolatedOverride.value) return isolatedOverride.value.mode
    if (appearance.value === 'system') return systemIsDark.value ? 'dark' : 'light'
    return appearance.value
  })

  const activeAccent = computed<ThemeAccent>(() => isolatedOverride.value?.accent ?? accent.value)

  const currentAccentOption = computed(
    () => ACCENT_OPTIONS.find((item) => item.id === activeAccent.value) ?? ACCENT_OPTIONS[0],
  )

  /** 将当前双维主题写入 <html> 根节点属性，确保 Portal 浮层与全站同步换肤。 */
  function applyToDocument() {
    if (typeof document === 'undefined') return
    const root = document.documentElement
    root.setAttribute('data-accent', activeAccent.value)
    root.setAttribute('data-mode', resolvedMode.value)
    root.classList.toggle('dark', resolvedMode.value === 'dark')
  }

  /** 将当前偏好持久化至当前作用域键及首屏防闪烁键（隔离分享态下严禁写入）。 */
  function persistCurrentPreference() {
    if (isolatedOverride.value) return
    safeWriteStorage(STORAGE_KEY_ACCENT, accent.value)
    safeWriteStorage(STORAGE_KEY_APPEARANCE, appearance.value)
    if (activeAccountId.value) {
      const keys = userStorageKeys(activeAccountId.value)
      safeWriteStorage(keys.accent, accent.value)
      safeWriteStorage(keys.appearance, appearance.value)
    } else {
      safeWriteStorage(GUEST_KEY_ACCENT, accent.value)
      safeWriteStorage(GUEST_KEY_APPEARANCE, appearance.value)
    }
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
    persistCurrentPreference()
    applyToDocument()
    if (options?.manual !== false) manualChangeTick.value++
  }

  function setAppearance(next: ThemeAppearance, options?: { manual?: boolean }) {
    appearance.value = next
    persistCurrentPreference()
    applyToDocument()
    if (options?.manual !== false) manualChangeTick.value++
  }

  function captureSnapshot(): ThemeSnapshot {
    return { accent: accent.value, appearance: appearance.value }
  }

  function restoreSnapshot(snapshot: ThemeSnapshot) {
    accent.value = snapshot.accent
    appearance.value = snapshot.appearance
    persistCurrentPreference()
    applyToDocument()
  }

  /**
   * 切换账号主题记忆作用域（满足 T2：同一浏览器按账号独立记忆，退出不沿用上一账号偏好）。
   */
  function switchAccountScope(userId: string | null, serverPref?: Partial<ThemeSnapshot>) {
    activeAccountId.value = userId
    if (userId) {
      const keys = userStorageKeys(userId)
      const localAcc = safeReadStorage(keys.accent)
      const localApp = safeReadStorage(keys.appearance)
      const nextAccent = isAccent(serverPref?.accent ?? null)
        ? (serverPref!.accent as ThemeAccent)
        : isAccent(localAcc)
          ? localAcc
          : 'violet'
      const nextApp = isAppearance(serverPref?.appearance ?? null)
        ? (serverPref!.appearance as ThemeAppearance)
        : isAppearance(localApp)
          ? localApp
          : 'light'
      accent.value = nextAccent
      appearance.value = nextApp
    } else {
      const guestAcc = safeReadStorage(GUEST_KEY_ACCENT)
      const guestApp = safeReadStorage(GUEST_KEY_APPEARANCE)
      accent.value = isAccent(guestAcc) ? guestAcc : 'violet'
      appearance.value = isAppearance(guestApp) ? guestApp : 'light'
    }
    persistCurrentPreference()
    applyToDocument()
  }

  /** 进入只读分享页时临时锁定发布主题，不读取也不改写访客个人偏好（满足 T5）。 */
  function enterIsolatedTheme(lockedAccent: string, lockedMode: string) {
    isolatedOverride.value = {
      accent: isAccent(lockedAccent) ? lockedAccent : 'violet',
      mode: lockedMode === 'dark' ? 'dark' : 'light',
    }
    applyToDocument()
  }

  /** 离开只读分享页时立即释放隔离锁并恢复用户原有主题。 */
  function exitIsolatedTheme() {
    isolatedOverride.value = null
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
    activeAccent,
    appearance,
    resolvedMode,
    currentAccentOption,
    manualChangeTick,
    isolatedOverride,
    init,
    applyToDocument,
    setAccent,
    setAppearance,
    captureSnapshot,
    restoreSnapshot,
    switchAccountScope,
    enterIsolatedTheme,
    exitIsolatedTheme,
    resetToDefault,
  }
})
