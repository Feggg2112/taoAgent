/** 路由守卫与 `afterLogin` 防开放重定向单元测试。 */
import { createPinia, setActivePinia } from 'pinia'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { api, call, rememberTokens } from '@/api/client'
import { queryClient } from '@/api/query-client'
import { resetMockState, setMockError, setMockUser } from '@/mocks/data'
import { server } from '@/mocks/server'
import { useSessionStore } from '@/stores/session'
import { afterLogin, createAppRouter } from '@/router/index'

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
  server.resetHandlers()
  resetMockState()
  rememberTokens(null)
})

afterAll(() => {
  server.close()
})

describe('afterLogin 防开放重定向与角色边界', () => {
  it('拒绝站外地址、协议相对路径、反斜杠与非法类型并回落角色首页', () => {
    const router = createAppRouter(createMemoryHistory())
    const badTargets: unknown[] = [
      undefined,
      null,
      '',
      123,
      ['/boards'],
      'https://evil.example/steal',
      'http://evil.example/',
      '//evil.example/path',
      '/\\evil.example/path',
      'javascript:alert(1)',
      'boards',
    ]

    for (const target of badTargets) {
      expect(afterLogin(router, target, false)).toEqual({ name: 'home' })
      expect(afterLogin(router, target, true)).toEqual({ name: 'admin-sources' })
    }
  })

  it('拒绝匿名页、公开分享页与无权访问页作为登录后回跳目标', () => {
    const router = createAppRouter(createMemoryHistory())
    for (const path of ['/login', '/register', '/forbidden', '/s/sh_sales_q4']) {
      expect(afterLogin(router, path, false)).toEqual({ name: 'home' })
      expect(afterLogin(router, path, true)).toEqual({ name: 'admin-sources' })
    }
  })

  it('允许站内业务路径并保留查询参数与锚点', () => {
    const router = createAppRouter(createMemoryHistory())
    expect(afterLogin(router, '/boards?q=sales#top', false)).toBe('/boards?q=sales#top')
    expect(afterLogin(router, '/files', true)).toBe('/files')
  })

  it('管理路径仅对管理员放行，普通业务员回落到业务首页', () => {
    const router = createAppRouter(createMemoryHistory())
    expect(afterLogin(router, '/admin/sources', false)).toEqual({ name: 'home' })
    expect(afterLogin(router, '/admin/users?status=disabled', false)).toEqual({ name: 'home' })
    expect(afterLogin(router, '/admin/sources', true)).toBe('/admin/sources')
    expect(afterLogin(router, '/admin/users?status=disabled', true)).toBe(
      '/admin/users?status=disabled',
    )
  })
})

describe('路由访问守卫', () => {
  it('未登录访问受保护页时转到登录页并携带 redirect；首页不附带多余 redirect', async () => {
    const router = createAppRouter(createMemoryHistory())

    await router.push('/boards?q=q4')
    await router.isReady()
    expect(router.currentRoute.value.name).toBe('login')
    expect(router.currentRoute.value.query.redirect).toBe('/boards?q=q4')

    await router.push('/')
    expect(router.currentRoute.value.name).toBe('login')
    expect(router.currentRoute.value.query.redirect).toBeUndefined()
  })

  it('未登录访问公开分享页时直接放行，且不请求登录会话', async () => {
    setMockError('session', 'INTERNAL')
    const router = createAppRouter(createMemoryHistory())

    await router.push('/s/sh_sales_q4')
    await router.isReady()
    expect(router.currentRoute.value.name).toBe('share-guest')
    expect(useSessionStore().loaded).toBe(false)
    expect(document.title).toBe('只读分享 · Tao Agent')
  })

  it('普通业务员访问登录/注册页回业务首页，越权访问管理页转到无权访问页', async () => {
    setMockUser('linxia')
    const router = createAppRouter(createMemoryHistory())

    await router.push('/login')
    await router.isReady()
    expect(router.currentRoute.value.name).toBe('home')

    await router.push('/register')
    expect(router.currentRoute.value.name).toBe('home')

    await router.push('/admin/sources')
    expect(router.currentRoute.value.name).toBe('forbidden')
    expect(document.title).toBe('无权访问 · Tao Agent')
  })

  it('管理员访问登录页回数据源管理页，访问管理页正常放行', async () => {
    setMockUser('admin')
    const router = createAppRouter(createMemoryHistory())

    await router.push('/login')
    await router.isReady()
    expect(router.currentRoute.value.name).toBe('admin-sources')

    await router.push('/admin/users')
    expect(router.currentRoute.value.name).toBe('admin-users')
  })

  it('读取登录状态失败时不误判为未登录，保留当前路由并记录 loadError', async () => {
    setMockError('session', 'INTERNAL')
    const router = createAppRouter(createMemoryHistory())

    await router.push('/boards')
    await router.isReady()
    expect(router.currentRoute.value.name).toBe('boards')
    expect(useSessionStore().loadError).not.toBeNull()
  })

  it('受保护页面内接口返回 UNAUTHENTICATED 时清空会话并回跳登录页', async () => {
    setMockUser('linxia')
    const router = createAppRouter(createMemoryHistory())

    await router.push('/boards')
    await router.isReady()
    expect(router.currentRoute.value.name).toBe('boards')

    // 模拟服务端会话失效后再次发起受保护请求
    setMockUser(null)
    await expect(call(api.GET('/api/v1/boards'))).rejects.toMatchObject({ code: 'UNAUTHENTICATED' })

    // 等待异步导航完成
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(useSessionStore().user).toBeNull()
    expect(router.currentRoute.value.name).toBe('login')
    expect(router.currentRoute.value.query.redirect).toBe('/boards')
  })
})
