/** 登录会话：当前用户、登录、注册和退出。角色只决定显示哪些入口，权限以接口返回为准。 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api, call, isProblem, rememberTokens } from '@/api/client'
import { queryClient } from '@/api/query-client'
import type { LoginInput, RegisterInput, Session, SessionUser } from '@/features/accounts/contract'
import { useThemeStore } from './theme'

/** 会话 store。 */
export const useSessionStore = defineStore('session', () => {
  /** 当前用户，未登录或还没有读取时为空。 */
  const user = ref<SessionUser | null>(null)
  /** 是否已经向服务端确认过登录状态。 */
  const loaded = ref(false)
  /** 读取登录状态失败的原因。此时不知道是否登录，页面要给出重试，不能当作未登录。 */
  const loadError = ref<unknown>(null)
  /** 是否管理员。 */
  const isAdmin = computed(() => user.value?.role === 'admin')

  const theme = useThemeStore()
  let loading: Promise<void> | null = null

  function adopt(session: Session) {
    rememberTokens(session)
    // 换了账号就清掉上一个账号的数据，同一账号只更新资料
    if (user.value?.id !== session.user?.id) queryClient.clear()
    user.value = session.user
    loaded.value = true
    loadError.value = null
    theme.useOwner(session.user?.id ?? null)
  }

  /** 确保已经读过登录状态，只读一次。读取失败时抛出 `ApiProblem`，下次调用重新读取。 */
  function ensure(): Promise<void> {
    if (loaded.value) return Promise.resolve()
    loading ??= call(api.GET('/api/v1/session'))
      .then(adopt)
      .catch((error: unknown) => {
        loadError.value = error
        throw error
      })
      .finally(() => {
        loading = null
      })
    return loading
  }

  /** 登录。失败时抛出 `ApiProblem`，由页面按代码提示。 */
  async function login(input: LoginInput) {
    adopt(await call(api.POST('/api/v1/session', { body: input })))
  }

  /** 自行注册，成功后已经登录。 */
  async function register(input: RegisterInput) {
    adopt(await call(api.POST('/api/v1/accounts', { body: input })))
  }

  /** 退出。没有得到服务端确认就仍算登录，避免用户以为已经退出。 */
  async function logout() {
    try {
      await call(api.DELETE('/api/v1/session'))
    } catch (error) {
      if (!isProblem(error, 'UNAUTHENTICATED')) throw error
    }
    clear()
  }

  /** 清空本地状态。退出后令牌已更换，下一次写请求前会重新读取。 */
  function clear() {
    rememberTokens(null)
    queryClient.clear()
    user.value = null
    loaded.value = true
    theme.useOwner(null)
  }

  return { user, loaded, loadError, isAdmin, ensure, login, register, logout, clear }
})
