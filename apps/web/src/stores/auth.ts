/**
 * 多用户平台认证状态仓库：
 * - 通过无 401 红字的 `GET /api/auth/session` 探测登录态（收口 DEF-FE-04）；
 * - 登录后按账号切换并同步双维主题偏好，退出时切回未登录独立偏好，严禁跨账号串用主题（满足 T2）；
 * - 遇到账号停用返回清晰原因并清除本地会话。
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api, setStoredAuthToken, type PlatformUser } from '@/api/client'
import { useThemeStore, type ThemeAccent, type ThemeAppearance } from './theme'

export const useAuthStore = defineStore('auth', () => {
  const user = ref<PlatformUser | null>(null)
  const initialized = ref(false)
  const loading = ref(false)
  const authError = ref('')

  const isAuthenticated = computed(() => Boolean(user.value))
  const isAdmin = computed(() => user.value?.role === 'admin')

  function applyUserThemeScope(u: PlatformUser | null) {
    const theme = useThemeStore()
    if (u) {
      theme.switchAccountScope(u.id, {
        accent: u.themeAccent as ThemeAccent,
        appearance: u.themeAppearance as ThemeAppearance,
      })
    } else {
      theme.switchAccountScope(null)
    }
  }

  /** 启动或进入 Studio 时无报错探测当前登录态（始终返回 HTTP 200）。 */
  async function fetchCurrentUser() {
    if (loading.value) return
    loading.value = true
    authError.value = ''
    try {
      const res = await api.session()
      if (res.authenticated && res.user) {
        user.value = res.user
        applyUserThemeScope(res.user)
      } else {
        user.value = null
        setStoredAuthToken('')
        applyUserThemeScope(null)
        if (res.reason === 'disabled') {
          authError.value = '账号已被停用，请联系管理员'
        }
      }
    } catch {
      user.value = null
    } finally {
      loading.value = false
      initialized.value = true
    }
  }

  async function login(username: string, password: string) {
    loading.value = true
    authError.value = ''
    try {
      const res = await api.login({ username, password })
      setStoredAuthToken(res.token)
      user.value = res.user
      applyUserThemeScope(res.user)
      return res.user
    } catch (err) {
      authError.value = err instanceof Error ? err.message : '登录失败'
      throw err
    } finally {
      loading.value = false
      initialized.value = true
    }
  }

  async function register(username: string, password: string, displayName = '') {
    loading.value = true
    authError.value = ''
    try {
      const res = await api.register({ username, password, displayName })
      setStoredAuthToken(res.token)
      user.value = res.user
      applyUserThemeScope(res.user)
      return res.user
    } catch (err) {
      authError.value = err instanceof Error ? err.message : '注册失败'
      throw err
    } finally {
      loading.value = false
      initialized.value = true
    }
  }

  async function logout() {
    try {
      await api.logout()
    } catch {
      // 忽略网络异常，确保本地会话立即失效
    }
    setStoredAuthToken('')
    user.value = null
    authError.value = ''
    applyUserThemeScope(null)
  }

  /** 将当前主题偏好持久化至已登录账号（分享隔离态下不写入）。 */
  async function syncThemePreference(accent: ThemeAccent, appearance: ThemeAppearance) {
    const theme = useThemeStore()
    if (!user.value || theme.isolatedOverride) return
    try {
      const updated = await api.updateMyTheme({ accent, appearance })
      user.value = updated
    } catch {
      // 离线或临时断网时不阻断本地主题切换
    }
  }

  return {
    user,
    initialized,
    loading,
    authError,
    isAuthenticated,
    isAdmin,
    fetchCurrentUser,
    login,
    register,
    logout,
    syncThemePreference,
  }
})
