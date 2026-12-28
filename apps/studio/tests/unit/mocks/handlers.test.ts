/** MSW 模拟服务核心流程测试：认证会话、CSRF、限速、系统状态、权限边界及平台核心接口。 */
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { api, call, callWithRevision, ifMatch, rememberTokens } from '@/api/client'
import {
  MOCK_PASSWORD,
  mockState,
  resetMockState,
  setMockError,
  setMockSystemStatus,
  setMockUser,
} from '@/mocks/data'
import { server } from '@/mocks/server'

beforeAll(() => {
  server.listen({ onUnhandledFrame: 'error' })
})

beforeEach(() => {
  resetMockState()
  rememberTokens(null)
})

afterEach(() => {
  server.resetHandlers()
  resetMockState()
  rememberTokens(null)
})

afterAll(() => {
  server.close()
})

describe('MSW 会话、CSRF 与限速流程', () => {
  it('完成未登录读取、登录轮换 CSRF、读取当前用户与幂等退出', async () => {
    const anon = await call(api.GET('/api/v1/session'))
    expect(anon.user).toBeNull()
    expect(anon.csrf_token).toBeTruthy()
    rememberTokens(anon)

    const signedIn = await call(
      api.POST('/api/v1/session', { body: { login_name: 'linxia', password: MOCK_PASSWORD } }),
    )
    expect(signedIn.user.login_name).toBe('linxia')
    expect(signedIn.csrf_token).not.toBe(anon.csrf_token)
    rememberTokens(signedIn)

    const current = await call(api.GET('/api/v1/session'))
    expect(current.user?.id).toBe('us_linxia')

    expect(await call(api.DELETE('/api/v1/session'))).toEqual({ ok: true })
    // 退出后旧令牌失效，再次退出时 client 自动重读 CSRF 且后端保持幂等成功
    rememberTokens(null)
    expect(await call(api.DELETE('/api/v1/session'))).toEqual({ ok: true })
  })

  it('缺少或携带错误 CSRF 令牌时返回 403 FORBIDDEN，客户端可自动换新重试', async () => {
    const raw = await fetch('http://localhost:5180/api/v1/session', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'stale-token' },
      body: JSON.stringify({ login_name: 'linxia', password: MOCK_PASSWORD }),
    })
    expect(raw.status).toBe(403)
    expect(raw.headers.get('content-type')).toContain('application/problem+json')
    expect((await raw.json()).code).toBe('FORBIDDEN')

    // 经 api.client 发送过期令牌时会自动重读 /session 换新令牌并成功提交
    rememberTokens({ user: null, csrf_token: 'stale-token' })
    const res = await call(
      api.POST('/api/v1/session', { body: { login_name: 'linxia', password: MOCK_PASSWORD } }),
    )
    expect(res.user.login_name).toBe('linxia')
  })

  it('登录连续输错 5 次后第 6 次触发 429 RATE_LIMITED 并返回 Retry-After', async () => {
    for (let i = 0; i < 5; i++) {
      await expect(
        call(api.POST('/api/v1/session', { body: { login_name: 'linxia', password: 'Wrong999' } })),
      ).rejects.toMatchObject({ code: 'LOGIN_FAILED', status: 401 })
    }

    await expect(
      call(api.POST('/api/v1/session', { body: { login_name: 'linxia', password: MOCK_PASSWORD } })),
    ).rejects.toMatchObject({
      code: 'RATE_LIMITED',
      status: 429,
      retryAfter: expect.any(Number),
    })
  })

  it('支持自主注册、重名冲突与弱密码校验', async () => {
    await expect(
      call(
        api.POST('/api/v1/accounts', {
          body: { display_name: '重复', login_name: 'linxia', password: 'StrongPass9' },
        }),
      ),
    ).rejects.toMatchObject({ code: 'STATE_CONFLICT', status: 409 })

    await expect(
      call(
        api.POST('/api/v1/accounts', {
          body: { display_name: '弱密', login_name: 'newuser', password: 'password1' },
        }),
      ),
    ).rejects.toMatchObject({ code: 'VALIDATION_FAILED', status: 422 })

    const created = await call(
      api.POST('/api/v1/accounts', {
        body: { display_name: '陈晨', login_name: 'ChenChen', password: 'StrongPass9' },
      }),
    )
    expect(created.user.login_name).toBe('chenchen')
    expect(created.user.role).toBe('member')
  })
})

describe('MSW 系统状态、权限隔离与平台核心域响应', () => {
  it('返回系统状态并支持模拟 Worker 离线与模型不可用', async () => {
    const ok = await call(api.GET('/api/v1/system/status'))
    expect(ok.worker.online).toBe(true)
    expect(ok.model.available).toBe(true)

    setMockSystemStatus({
      worker: { online: false },
      model: { available: false, reason: 'NO_ENABLED_MODEL' },
    })
    const degraded = await call(api.GET('/api/v1/system/status'))
    expect(degraded.worker.online).toBe(false)
    expect(degraded.model.available).toBe(false)
  })

  it('拦截普通业务员访问管理接口，管理员可管理账号并阻止停用最后一名管理员', async () => {
    setMockUser('linxia')
    await expect(call(api.GET('/api/v1/admin/users'))).rejects.toMatchObject({
      code: 'FORBIDDEN',
      status: 403,
    })

    setMockUser('admin')
    rememberTokens(null)
    const users = await call(api.GET('/api/v1/admin/users', { params: { query: { status: 'disabled' } } }))
    expect(users.items.map((u) => u.login_name)).toEqual(['zhouning'])

    await expect(
      call(
        api.PATCH('/api/v1/admin/users/{id}', {
          params: { path: { id: 'us_admin' } },
          body: { is_active: false },
        }),
      ),
    ).rejects.toMatchObject({ code: 'STATE_CONFLICT', status: 409 })

    const logs = await call(api.GET('/api/v1/admin/audit-logs'))
    expect(logs.items.length).toBeGreaterThan(0)
  })

  it('提供数据源、目录、看板草稿乐观锁、版本门禁、查询核对、分享与模型模拟响应', async () => {
    setMockUser('linxia')
    rememberTokens(null)

    const sources = await call(api.GET('/api/v1/sources'))
    expect(sources.items.some((s) => s.id === 'sr_pg_sales')).toBe(true)

    const catalog = await call(
      api.GET('/api/v1/sources/{source_id}/catalog', { params: { path: { source_id: 'sr_pg_sales' } } }),
    )
    expect(catalog.tables.length).toBeGreaterThan(0)
    expect(catalog.relations.length).toBeGreaterThan(0)

    const boards = await call(api.GET('/api/v1/boards', { params: { query: { archived: false } } }))
    expect(boards.items.some((b) => b.id === 'bd_sales_q4')).toBe(true)

    // 草稿带 ETag，更新必须带正确 If-Match
    const { data: draft, revision } = await callWithRevision(
      api.GET('/api/v1/boards/{board_id}/draft', { params: { path: { board_id: 'bd_sales_q4' } } }),
    )
    expect(draft.revision).toBe(4)

    await expect(
      call(
        api.PUT('/api/v1/boards/{board_id}/draft', {
          params: { path: { board_id: 'bd_sales_q4' } },
          body: { page: draft.page, interaction: draft.interaction },
          headers: ifMatch(999),
        }),
      ),
    ).rejects.toMatchObject({ code: 'REVISION_CONFLICT', status: 412 })

    const saved = await call(
      api.PUT('/api/v1/boards/{board_id}/draft', {
        params: { path: { board_id: 'bd_sales_q4' } },
        body: { page: draft.page, interaction: draft.interaction },
        headers: ifMatch(revision),
      }),
    )
    expect(saved.revision).toBe(5)

    // 有阻断项的草稿保存版本时返回 SAVE_BLOCKED
    await expect(
      call(
        api.POST('/api/v1/boards/{board_id}/versions', {
          params: {
            path: { board_id: 'bd_refund_check' },
            header: { 'Idempotency-Key': 'idem_save_blocked' },
          },
          body: { draft_revision: 2, preview_confirmed: true },
        }),
      ),
    ).rejects.toMatchObject({ code: 'SAVE_BLOCKED', status: 409 })

    // 查询核对：正常结果与核对失败场景
    const planData = await call(
      api.POST('/api/v1/boards/{board_id}/draft/plans/{plan_id}/data', {
        params: { path: { board_id: 'bd_sales_q4', plan_id: 'pl_region_sales' } },
        body: { purpose: 'render' },
      }),
    )
    expect(planData.verification).toBe('passed')
    expect(planData.rows.length).toBeGreaterThan(0)

    await expect(
      call(
        api.POST('/api/v1/boards/{board_id}/draft/plans/{plan_id}/data', {
          params: { path: { board_id: 'bd_sales_q4', plan_id: 'pl_verify_failed' } },
          body: { purpose: 'render' },
        }),
      ),
    ).rejects.toMatchObject({ code: 'VERIFICATION_FAILED', status: 409 })

    const models = await call(api.GET('/api/v1/models'))
    expect(models.items.some((m) => m.is_default)).toBe(true)

    const shares = await call(api.GET('/api/v1/shares'))
    expect(shares.items.length).toBeGreaterThan(0)
  })

  it('支持只读分享访客的正常、密码校验、维护暂停与永久失效状态', async () => {
    const okPage = await call(
      api.GET('/api/v1/share/{share_id}/page', { params: { path: { share_id: 'sh_sales_q4' } } }),
    )
    expect(okPage.theme.accent).toBe('violet')

    await expect(
      call(api.GET('/api/v1/share/{share_id}/page', { params: { path: { share_id: 'sh_paused' } } })),
    ).rejects.toMatchObject({ code: 'SHARE_PAUSED', status: 503 })

    await expect(
      call(api.GET('/api/v1/share/{share_id}/page', { params: { path: { share_id: 'sh_ended' } } })),
    ).rejects.toMatchObject({ code: 'SHARE_ENDED', status: 410 })

    // 加密分享：未解锁时需密码，错密报 SHARE_PASSWORD_WRONG，正确后可打开
    await expect(
      call(
        api.GET('/api/v1/share/{share_id}/page', { params: { path: { share_id: 'sh_sales_pw' } } }),
      ),
    ).rejects.toMatchObject({ code: 'SHARE_PASSWORD_REQUIRED', status: 401 })

    await expect(
      call(
        api.POST('/api/v1/share/{share_id}/session', {
          params: { path: { share_id: 'sh_sales_pw' } },
          body: { secret: 'sec_sales_pw', password: 'WrongPassword' },
        }),
      ),
    ).rejects.toMatchObject({ code: 'SHARE_PASSWORD_WRONG', status: 401 })

    await call(
      api.POST('/api/v1/share/{share_id}/session', {
        params: { path: { share_id: 'sh_sales_pw' } },
        body: { secret: 'sec_sales_pw', password: 'Share2026!' },
      }),
    )
    const unlocked = await call(
      api.GET('/api/v1/share/{share_id}/page', { params: { path: { share_id: 'sh_sales_pw' } } }),
    )
    expect(unlocked.theme.mode).toBe('dark')
  })

  it('支持按功能域或请求头注入错误场景', async () => {
    setMockUser('linxia')
    rememberTokens(null)

    setMockError('boards', { code: 'SOURCE_BUSY', retryAfter: 12 })
    await expect(call(api.GET('/api/v1/boards'))).rejects.toMatchObject({
      code: 'SOURCE_BUSY',
      status: 429,
      retryAfter: 12,
    })

    const headerErr = await fetch('http://localhost:5180/api/v1/system/status', {
      headers: { 'X-Mock-Error': 'INTERNAL' },
    })
    expect(headerErr.status).toBe(500)
    expect((await headerErr.json()).code).toBe('INTERNAL')

    // 确认状态在模拟层保持一致
    expect(mockState.errorOverrides.boards).toBeDefined()
  })
})
