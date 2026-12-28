/** 登录页（P-01）与自主注册页（P-02）组件单测：校验表单、错误态、倒计时与登录注册跳转。 */
import { VueQueryPlugin } from '@tanstack/vue-query'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { api, call, rememberTokens } from '@/api/client'
import { queryClient } from '@/api/query-client'
import { MOCK_PASSWORD, resetMockState, setMockError } from '@/mocks/data'
import { server } from '@/mocks/server'
import { createAppRouter } from '@/router'
import { useSessionStore } from '@/stores/session'
import AuthView from '@/features/accounts/AuthView.vue'

let mounted: VueWrapper | null = null

beforeAll(() => {
  server.listen({ onUnhandledFrame: 'error' })
})

beforeEach(() => {
  resetMockState()
  rememberTokens(null)
  queryClient.clear()
  setActivePinia(createPinia())
})

afterEach(() => {
  mounted?.unmount()
  mounted = null
  vi.useRealTimers()
  server.resetHandlers()
  resetMockState()
  rememberTokens(null)
})

afterAll(() => {
  server.close()
})

async function mountAuth(initialPath = '/login') {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createAppRouter(createMemoryHistory())
  await router.push(initialPath)
  await router.isReady()

  const wrapper = mount(
    {
      template: '<RouterView />',
    },
    {
      global: {
        plugins: [pinia, router, [VueQueryPlugin, { queryClient }]],
      },
    },
  )
  mounted = wrapper
  await vi.waitFor(() => {
    expect(wrapper.findComponent(AuthView).exists()).toBe(true)
  })
  return { wrapper, router, session: useSessionStore() }
}

describe('AuthView 登录页（P-01）', () => {
  it('展示忘记密码联系管理员提示与切换到注册的入口', async () => {
    const { wrapper } = await mountAuth('/login')

    expect(wrapper.text()).toContain('忘记密码')
    expect(wrapper.text()).toContain('管理员')
    expect(wrapper.find('[data-auth-tab="register"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('立即注册')
  })

  it('账号不存在、密码错误、格式不符与停用账号输错密码展示完全一致的 LOGIN_FAILED', async () => {
    const { wrapper } = await mountAuth('/login')
    const cases: [string, string][] = [
      ['nobody_user', MOCK_PASSWORD],
      ['linxia', 'WrongPass9'],
      ['123-invalid-format', MOCK_PASSWORD],
      ['zhouning', 'WrongPass9'],
    ]

    const alerts: string[] = []
    for (const [loginName, password] of cases) {
      await wrapper.find('input[name="login_name"]').setValue(loginName)
      await wrapper.find('input[name="password"]').setValue(password)
      await wrapper.find('form').trigger('submit')

      await vi.waitFor(() => {
        expect(wrapper.find('[data-error-code="LOGIN_FAILED"]').exists()).toBe(true)
      })
      alerts.push(wrapper.find('[data-error-code="LOGIN_FAILED"]').text())
    }

    // 四种失败文案必须完全一致，不透露账号是否存在或是否停用
    expect(new Set(alerts).size).toBe(1)
  })

  it('密码正确但账号已停用时展示 ACCOUNT_DISABLED 并说明原有分享不受影响', async () => {
    const { wrapper } = await mountAuth('/login')

    await wrapper.find('input[name="login_name"]').setValue('zhouning')
    await wrapper.find('input[name="password"]').setValue(MOCK_PASSWORD)
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-error-code="ACCOUNT_DISABLED"]').exists()).toBe(true)
    })

    const banner = wrapper.find('[data-error-code="ACCOUNT_DISABLED"]')
    expect(banner.text()).toContain('账号已停用')
    expect(banner.text()).toContain('管理员')
    expect(banner.text()).toContain('分享')
  })

  it('RATE_LIMITED 依据 retryAfter 倒计时显示剩余时间，到期后恢复可提交', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    setMockError('session', {
      code: 'RATE_LIMITED',
      detail: '输错次数过多，请 2 分钟后再试',
      retryAfter: 65,
    })

    const { wrapper } = await mountAuth('/login')
    await wrapper.find('input[name="login_name"]').setValue('linxia')
    await wrapper.find('input[name="password"]').setValue('WrongPass9')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-error-code="RATE_LIMITED"]').exists()).toBe(true)
    })

    const banner = wrapper.find('[data-error-code="RATE_LIMITED"]')
    const submitBtn = wrapper.find('[data-auth-submit]')
    expect(banner.text()).toContain('1 分 5 秒')
    expect(submitBtn.attributes('disabled')).toBeDefined()
    expect(submitBtn.text()).toContain('1 分 5 秒后可重试')

    await vi.advanceTimersByTimeAsync(10_000)
    expect(banner.text()).toContain('55 秒')

    await vi.advanceTimersByTimeAsync(56_000)
    expect(submitBtn.attributes('disabled')).toBeUndefined()
  })

  it('业务员登录成功后更新会话并按 afterLogin 跳转，过滤非法 redirect', async () => {
    const { wrapper, router, session } = await mountAuth('/login?redirect=//evil.example/phish')

    await wrapper.find('input[name="login_name"]').setValue('linxia')
    await wrapper.find('input[name="password"]').setValue(MOCK_PASSWORD)
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => {
      expect(router.currentRoute.value.name).toBe('home')
    })

    expect(session.user?.login_name).toBe('linxia')
    // 验证 rememberTokens 已更新为登录后的新 CSRF，后续写请求可直接成功
    await expect(call(api.DELETE('/api/v1/session'))).resolves.toEqual({ ok: true })
  })

  it('管理员登录成功后跳转到数据源管理首页', async () => {
    const { wrapper, router, session } = await mountAuth('/login')

    await wrapper.find('input[name="login_name"]').setValue('admin')
    await wrapper.find('input[name="password"]').setValue(MOCK_PASSWORD)
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => {
      expect(router.currentRoute.value.name).toBe('admin-sources')
    })
    expect(session.isAdmin).toBe(true)
  })

  it('登录页携带合法站内 redirect 时登录后跳回原目标页', async () => {
    const { wrapper, router } = await mountAuth('/login?redirect=%2Fboards%3Fq%3Dq4')

    await wrapper.find('input[name="login_name"]').setValue('linxia')
    await wrapper.find('input[name="password"]').setValue(MOCK_PASSWORD)
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => {
      expect(router.currentRoute.value.fullPath).toBe('/boards?q=q4')
    })
  })
})

describe('AuthView 自主注册页（P-02）与模式切换', () => {
  it('切换登录/注册页签保留合法 redirect 查询参数', async () => {
    const { wrapper, router } = await mountAuth('/login?redirect=%2Fboards')

    await wrapper.find('[data-auth-tab="register"]').trigger('click')
    await vi.waitFor(() => {
      expect(router.currentRoute.value.name).toBe('register')
    })
    expect(router.currentRoute.value.query.redirect).toBe('/boards')
    expect(wrapper.find('input[name="display_name"]').exists()).toBe(true)

    await wrapper.find('[data-auth-tab="login"]').trigger('click')
    await vi.waitFor(() => {
      expect(router.currentRoute.value.name).toBe('login')
    })
    expect(router.currentRoute.value.query.redirect).toBe('/boards')
  })

  it('前端规则拦截空项、超长姓名、非法账号名、弱格式密码与不一致确认密码', async () => {
    const { wrapper } = await mountAuth('/register')

    await wrapper.find('input[name="display_name"]').setValue('一二三四五六七八九十一二三四五六七八九十一')
    await wrapper.find('input[name="login_name"]').setValue('1bad')
    await wrapper.find('input[name="password"]').setValue('onlyletters')
    await wrapper.find('input[name="confirm"]').setValue('mismatch1')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.find('#display_name-message').text()).toContain('20')
    expect(wrapper.find('#login_name-message').text()).toContain('字母开头')
    expect(wrapper.find('#password-message').text()).toContain('字母和数字')
    expect(wrapper.find('#confirm-message').text()).toContain('不一致')
  })

  it('常见弱密码触发服务端 VALIDATION_FAILED 并回填到密码行内错误', async () => {
    const { wrapper } = await mountAuth('/register')

    await wrapper.find('input[name="display_name"]').setValue('陈晨')
    await wrapper.find('input[name="login_name"]').setValue('chenchen')
    await wrapper.find('input[name="password"]').setValue('abc12345')
    await wrapper.find('input[name="confirm"]').setValue('abc12345')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => {
      expect(wrapper.find('#password-message').text()).toContain('过于常见')
    })
  })

  it('账号名已被占用时在行内提示并可点“直接登录”保留账号名切回登录页', async () => {
    const { wrapper, router } = await mountAuth('/register')

    await wrapper.find('input[name="display_name"]').setValue('林夏重名')
    await wrapper.find('input[name="login_name"]').setValue('linxia')
    await wrapper.find('input[name="password"]').setValue('StrongPass9')
    await wrapper.find('input[name="confirm"]').setValue('StrongPass9')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => {
      expect(wrapper.find('#login_name-message').text()).toContain('已被使用')
    })
    const gotoLogin = wrapper.find('[data-auth-goto-login]')
    expect(gotoLogin.exists()).toBe(true)

    await gotoLogin.trigger('click')
    await vi.waitFor(() => {
      expect(router.currentRoute.value.name).toBe('login')
    })
    expect((wrapper.find('input[name="login_name"]').element as HTMLInputElement).value).toBe(
      'linxia',
    )
  })

  it('自主注册成功后更新 session store、记忆令牌并经 afterLogin 跳转目标页', async () => {
    const { wrapper, router, session } = await mountAuth('/register?redirect=%2Ffiles')

    await wrapper.find('input[name="display_name"]').setValue('陈晨')
    await wrapper.find('input[name="login_name"]').setValue('chenchen')
    await wrapper.find('input[name="password"]').setValue('StrongPass9')
    await wrapper.find('input[name="confirm"]').setValue('StrongPass9')
    await wrapper.find('form').trigger('submit')

    await vi.waitFor(() => {
      expect(router.currentRoute.value.fullPath).toBe('/files')
    })
    expect(session.user?.login_name).toBe('chenchen')
    expect(session.user?.display_name).toBe('陈晨')
    expect(session.user?.role).toBe('member')
    await expect(call(api.DELETE('/api/v1/session'))).resolves.toEqual({ ok: true })
  })
})
