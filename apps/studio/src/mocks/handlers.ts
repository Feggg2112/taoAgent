/**
 * MSW 请求处理器。覆盖认证会话、系统状态、用户与审计、数据源与目录、看板草稿与版本、
 * 查询与核对、只读分享及模型配置的基础模拟响应，并支持错误场景触发。
 */
import { http, HttpResponse } from 'msw'
import type { components } from '@/api/schema'
import {
  appendAuditLog,
  findAccount,
  getCurrentAccount,
  mockState,
  rotateCsrfToken,
  toAdminUserItem,
  toSessionUser,
  WEAK_PASSWORDS,
  type MockAccount,
  type MockErrorScope,
} from './data'
import { isServerErrorCode, problemResponse } from './lib/problem'

type Schemas = components['schemas']

const LOGIN_NAME_RE = /^[A-Za-z][A-Za-z0-9_]{2,19}$/
const LOGIN_MAX_FAILURES = 5
const LOGIN_WINDOW_MS = 15 * 60 * 1000
const REGISTER_MAX_PER_HOUR = 10
const REGISTER_WINDOW_MS = 60 * 60 * 1000
const SHARE_MAX_FAILURES = 5
const SHARE_LOCK_MS = 15 * 60 * 1000

const NO_STORE_HEADERS = { 'Cache-Control': 'no-store' }

/** 按请求头 `X-Mock-Error`、查询参数 `mock_error` 或编程式错误注入返回模拟故障。 */
function forcedError(request: Request, scope: MockErrorScope): Response | null {
  const url = new URL(request.url)
  const rawCode = request.headers.get('X-Mock-Error') ?? url.searchParams.get('mock_error')
  if (rawCode && isServerErrorCode(rawCode)) {
    const retryHeader =
      request.headers.get('X-Mock-Retry-After') ?? url.searchParams.get('mock_retry_after')
    const retryAfter = retryHeader && /^\d+$/.test(retryHeader) ? Number(retryHeader) : undefined
    return problemResponse(rawCode, undefined, { retryAfter })
  }
  const override = mockState.errorOverrides[scope]
  if (!override) return null
  if (typeof override === 'string') return problemResponse(override)
  return problemResponse(override.code, override.detail, {
    retryAfter: override.retryAfter,
    details: override.details,
  })
}

/** 校验非读请求的 CSRF 令牌，不符返回 403 `FORBIDDEN`（与 `client.ts` 重试逻辑一致）。 */
function checkCsrf(request: Request): Response | null {
  const token = request.headers.get('X-CSRF-Token')
  if (!token || token !== mockState.csrfToken) {
    return problemResponse('FORBIDDEN', 'CSRF 令牌无效或已过期，请重试')
  }
  return null
}

/** 校验已登录身份。 */
function requireUser(): { account: MockAccount } | { error: Response } {
  const account = getCurrentAccount()
  if (!account) return { error: problemResponse('UNAUTHENTICATED') }
  return { account }
}

/** 校验平台管理员身份。 */
function requireAdmin(): { account: MockAccount } | { error: Response } {
  const auth = requireUser()
  if ('error' in auth) return auth
  if (auth.account.role !== 'admin') return { error: problemResponse('FORBIDDEN') }
  return auth
}

/** 校验写接口的乐观锁 `If-Match`，缺少返回 428，不符返回 412。 */
function checkIfMatch(request: Request, currentRevision: number): Response | null {
  const header = request.headers.get('If-Match')?.trim()
  if (!header) return problemResponse('PRECONDITION_REQUIRED')
  const normalized = header.replace(/^W\//, '').replace(/^"|"$/g, '')
  if (normalized !== String(currentRevision)) {
    return problemResponse('REVISION_CONFLICT', '内容已被修改，请重新加载后再试', {
      details: { current_revision: currentRevision },
    })
  }
  return null
}

/** 校验注册或管理员建号时的字段格式与弱密码规则。 */
function validateNewAccountFields(input: {
  display_name?: unknown
  login_name?: unknown
  password?: unknown
}): { displayName: string; loginName: string; password: string } | { error: Response } {
  const errors: { field: string; message: string }[] = []
  const displayName = typeof input.display_name === 'string' ? input.display_name.trim() : ''
  const rawLoginName = typeof input.login_name === 'string' ? input.login_name.trim() : ''
  const password = typeof input.password === 'string' ? input.password : ''

  if (!displayName) {
    errors.push({ field: 'display_name', message: '请填写姓名' })
  } else if (Array.from(displayName).length > 20) {
    errors.push({ field: 'display_name', message: '姓名最多 20 个字' })
  }

  if (!LOGIN_NAME_RE.test(rawLoginName)) {
    errors.push({
      field: 'login_name',
      message: '账号名以字母开头，3 至 20 位字母、数字或下划线',
    })
  }

  if (password.length < 8) {
    errors.push({ field: 'password', message: '密码至少 8 位' })
  } else if (password.length > 128) {
    errors.push({ field: 'password', message: '密码最多 128 位' })
  } else if (WEAK_PASSWORDS.has(password.toLowerCase()) || new Set(password).size < 3) {
    errors.push({ field: 'password', message: '密码过于常见，请换一个' })
  } else if (!(/[A-Za-z]/.test(password) && /\d/.test(password))) {
    errors.push({ field: 'password', message: '密码要同时包含字母和数字' })
  }

  if (errors.length) {
    return {
      error: problemResponse('VALIDATION_FAILED', errors[0]!.message, { details: { errors } }),
    }
  }
  return { displayName, loginName: rawLoginName.toLowerCase(), password }
}

/** 安全解析 JSON 正文，格式损坏时返回 422。 */
async function readJsonBody<T>(request: Request): Promise<T | null> {
  try {
    return (await request.json()) as T
  } catch {
    return null
  }
}

/** 构造模拟取数结果，供草稿、版本与分享三种上下文共用。 */
function buildPlanData(planId: string, source: Schemas['PlanDataSource']): Schemas['PlanDataResponse'] {
  return {
    execution_id: `ex_mock_${++mockState.entitySeq}`,
    plan_id: planId,
    verification: 'passed',
    source,
    read_at: new Date().toISOString(),
    read_mode: source.file_version_no ? 'file' : 'snapshot',
    rounds: 1,
    window: { from: '2026-10-01', to: '2027-01-01' },
    coverage: { state: 'full', latest: '2026-12-27' },
    columns: [
      { id: 'ou_region', type: 'text', label: '销售大区' },
      { id: 'ou_order_count', type: 'integer', label: '订单数' },
      { id: 'ou_net_amount', type: 'decimal', label: '净实付金额', unit: 'CNY', digits: 2 },
    ],
    rows: [
      ['华东', 1860, '214500.00'],
      ['华南', 1320, '148900.00'],
      ['华北', 940, '98200.00'],
      ['西南', 510, '51200.00'],
    ],
    totals: ['合计', 4630, '512800.00'],
    truncated: false,
    next_cursor: null,
    notices: [],
  }
}

/** 全部 MSW 请求处理器清单。 */
export const handlers = [
  // =========================================================================
  // 01 · 会话、登录与自主注册
  // =========================================================================
  http.get('/api/v1/session', ({ request }) => {
    const err = forcedError(request, 'session')
    if (err) return err
    const account = getCurrentAccount()
    const body: Schemas['SessionCurrent'] = {
      user: account ? toSessionUser(account) : null,
      csrf_token: mockState.csrfToken,
    }
    return HttpResponse.json(body, { headers: NO_STORE_HEADERS })
  }),

  http.post('/api/v1/session', async ({ request }) => {
    const err = forcedError(request, 'session')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr

    const payload = await readJsonBody<Partial<Schemas['SessionLogin']>>(request)
    if (!payload || typeof payload.login_name !== 'string' || typeof payload.password !== 'string') {
      return problemResponse('VALIDATION_FAILED', '请输入账号名和密码')
    }

    const now = Date.now()
    const key = payload.login_name.trim().toLowerCase()
    const counter = mockState.loginFailures.get(key)
    const activeCounter =
      counter && counter.resetAt > now
        ? { hits: counter.hits + 1, resetAt: counter.resetAt }
        : { hits: 1, resetAt: now + LOGIN_WINDOW_MS }
    mockState.loginFailures.set(key, activeCounter)

    // 先计数再核对密码，超过 5 次直接返回 429 RATE_LIMITED
    if (activeCounter.hits > LOGIN_MAX_FAILURES) {
      const waitSeconds = Math.max(1, Math.ceil((activeCounter.resetAt - now) / 1000))
      const minutes = Math.ceil(waitSeconds / 60)
      return problemResponse('RATE_LIMITED', `输错次数过多，请 ${minutes} 分钟后再试`, {
        retryAfter: waitSeconds,
      })
    }

    // 登录不预先校验账号名格式：格式不符、不存在或密码不对统一返回 LOGIN_FAILED
    const account = LOGIN_NAME_RE.test(payload.login_name.trim()) ? findAccount(key) : undefined
    if (!account || account.password !== payload.password) {
      return problemResponse('LOGIN_FAILED')
    }

    // 只有密码正确且账号已停用时才返回 ACCOUNT_DISABLED
    if (!account.is_active) {
      return problemResponse(
        'ACCOUNT_DISABLED',
        '账号已停用，请联系管理员。已经分享出去的有效链接不受影响',
      )
    }

    mockState.loginFailures.delete(key)
    mockState.currentUserId = account.id
    const csrf = rotateCsrfToken()
    const body: Schemas['SessionCreated'] = {
      user: toSessionUser(account),
      csrf_token: csrf,
    }
    return HttpResponse.json(body, { headers: NO_STORE_HEADERS })
  }),

  http.delete('/api/v1/session', ({ request }) => {
    const err = forcedError(request, 'session')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    mockState.currentUserId = null
    rotateCsrfToken()
    return HttpResponse.json<Schemas['Ok']>({ ok: true }, { headers: NO_STORE_HEADERS })
  }),

  http.post('/api/v1/accounts', async ({ request }) => {
    const err = forcedError(request, 'session')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr

    const now = Date.now()
    const counter = mockState.registerCounter
    const nextCounter =
      counter && counter.resetAt > now
        ? { hits: counter.hits + 1, resetAt: counter.resetAt }
        : { hits: 1, resetAt: now + REGISTER_WINDOW_MS }
    mockState.registerCounter = nextCounter
    if (nextCounter.hits > REGISTER_MAX_PER_HOUR) {
      const waitSeconds = Math.max(1, Math.ceil((nextCounter.resetAt - now) / 1000))
      const minutes = Math.ceil(waitSeconds / 60)
      return problemResponse('RATE_LIMITED', `这个网络地址注册过于频繁，请 ${minutes} 分钟后再试`, {
        retryAfter: waitSeconds,
      })
    }

    const payload = await readJsonBody<Record<string, unknown>>(request)
    if (!payload) return problemResponse('VALIDATION_FAILED', '请填写注册信息')

    const checked = validateNewAccountFields(payload)
    if ('error' in checked) return checked.error

    if (findAccount(checked.loginName)) {
      return problemResponse('STATE_CONFLICT', '这个账号名已被使用，请换一个')
    }

    const created: MockAccount = {
      id: `us_${++mockState.entitySeq}`,
      login_name: checked.loginName,
      display_name: checked.displayName,
      role: 'member',
      is_active: true,
      registered_via: 'self',
      password: checked.password,
      created_at: new Date().toISOString(),
    }
    mockState.accounts.push(created)
    appendAuditLog({
      actor: { kind: 'user', id: created.id, name: created.display_name },
      action: 'account.register',
      action_label: '自行注册',
      target: { kind: 'user', id: created.id, name: `${created.display_name} (${created.login_name})` },
      result: 'succeeded',
      reason: '默认普通业务员，无平台数据源授权',
    })

    mockState.currentUserId = created.id
    const csrf = rotateCsrfToken()
    const body: Schemas['SessionCreated'] = {
      user: toSessionUser(created),
      csrf_token: csrf,
    }
    return HttpResponse.json(body, { status: 201, headers: NO_STORE_HEADERS })
  }),

  // =========================================================================
  // 系统状态
  // =========================================================================
  http.get('/api/v1/system/status', ({ request }) => {
    const err = forcedError(request, 'systemStatus')
    if (err) return err
    const url = new URL(request.url)
    const status: Schemas['SystemStatus'] = {
      worker: { ...mockState.systemStatus.worker },
      model: { ...mockState.systemStatus.model },
      pages: { ...mockState.systemStatus.pages },
    }
    if (url.searchParams.get('mock_worker') === 'offline') {
      status.worker.online = false
    }
    if (url.searchParams.get('mock_model') === 'unavailable') {
      status.model = { available: false, reason: 'NO_ENABLED_MODEL' }
    }
    return HttpResponse.json(status)
  }),

  // =========================================================================
  // 01 / 09 · 管理端用户、审计与资产交接
  // =========================================================================
  http.get('/api/v1/admin/users', ({ request }) => {
    const err = forcedError(request, 'adminUsers')
    if (err) return err
    const auth = requireAdmin()
    if ('error' in auth) return auth.error

    const url = new URL(request.url)
    const q = (url.searchParams.get('q') ?? '').trim().toLowerCase()
    const status = url.searchParams.get('status')

    const items = mockState.accounts
      .filter((acc) => {
        if (status === 'active' && !acc.is_active) return false
        if (status === 'disabled' && acc.is_active) return false
        if (!q) return true
        return (
          acc.display_name.toLowerCase().includes(q) || acc.login_name.toLowerCase().includes(q)
        )
      })
      .map(toAdminUserItem)

    return HttpResponse.json<Schemas['Page_AdminUserItem_']>({ items, next_cursor: null })
  }),

  http.post('/api/v1/admin/users', async ({ request }) => {
    const err = forcedError(request, 'adminUsers')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireAdmin()
    if ('error' in auth) return auth.error

    const payload = await readJsonBody<Record<string, unknown>>(request)
    if (!payload) return problemResponse('VALIDATION_FAILED', '请填写账号信息')
    const checked = validateNewAccountFields(payload)
    if ('error' in checked) return checked.error
    if (findAccount(checked.loginName)) {
      return problemResponse('STATE_CONFLICT', '这个账号名已被使用，请换一个')
    }
    const role = payload.role === 'admin' ? 'admin' : 'member'
    const created: MockAccount = {
      id: `us_${++mockState.entitySeq}`,
      login_name: checked.loginName,
      display_name: checked.displayName,
      role,
      is_active: true,
      registered_via: 'admin',
      password: checked.password,
      created_at: new Date().toISOString(),
    }
    mockState.accounts.push(created)
    appendAuditLog({
      actor: { kind: 'user', id: auth.account.id, name: auth.account.display_name },
      action: 'user.create',
      action_label: '添加账号',
      target: { kind: 'user', id: created.id, name: `${created.display_name} (${created.login_name})` },
      result: 'succeeded',
      reason: role === 'admin' ? '角色：平台管理员' : '角色：普通业务员',
    })
    return HttpResponse.json(toAdminUserItem(created), { status: 201 })
  }),

  http.patch('/api/v1/admin/users/:id', async ({ request, params }) => {
    const err = forcedError(request, 'adminUsers')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireAdmin()
    if ('error' in auth) return auth.error

    const target = findAccount(String(params.id))
    if (!target) return problemResponse('NOT_FOUND')

    const payload = await readJsonBody<Partial<Schemas['AdminUserUpdate']>>(request)
    if (!payload || (payload.role == null && payload.is_active == null && payload.password == null)) {
      return problemResponse('VALIDATION_FAILED', '至少修改一项内容')
    }

    const activeAdmins = mockState.accounts.filter((item) => item.role === 'admin' && item.is_active)
    const willLoseLastAdmin =
      target.role === 'admin' &&
      target.is_active &&
      activeAdmins.length <= 1 &&
      (payload.is_active === false || payload.role === 'member')
    if (willLoseLastAdmin) {
      return problemResponse('STATE_CONFLICT', '平台至少需要保留一名启用中的管理员')
    }

    if (payload.role) target.role = payload.role
    if (typeof payload.is_active === 'boolean') target.is_active = payload.is_active
    if (typeof payload.password === 'string') target.password = payload.password

    appendAuditLog({
      actor: { kind: 'user', id: auth.account.id, name: auth.account.display_name },
      action: payload.is_active === false ? 'user.disable' : 'user.update',
      action_label: payload.is_active === false ? '停用账号' : '更新账号',
      target: { kind: 'user', id: target.id, name: `${target.display_name} (${target.login_name})` },
      result: 'succeeded',
      reason: payload.is_active === false ? '停用仅阻止登录，原有分享不受影响' : null,
    })
    return HttpResponse.json(toAdminUserItem(target))
  }),

  http.get('/api/v1/admin/audit-logs', ({ request }) => {
    const err = forcedError(request, 'auditLogs')
    if (err) return err
    const auth = requireAdmin()
    if ('error' in auth) return auth.error
    return HttpResponse.json<Schemas['Page_AuditLogItem_']>({
      items: mockState.auditLogs,
      next_cursor: null,
    })
  }),

  http.get('/api/v1/admin/users/:id/shares', ({ request, params }) => {
    const err = forcedError(request, 'adminUsers')
    if (err) return err
    const auth = requireAdmin()
    if ('error' in auth) return auth.error
    const target = findAccount(String(params.id))
    if (!target) return problemResponse('NOT_FOUND')
    const items: Schemas['AdminShareItem'][] = mockState.shares
      .filter((s) => s.ownerId === target.id && s.item.state !== 'ended')
      .map((s) => ({
        share_id: s.item.share_id,
        board_title: s.item.board.title,
        created_at: s.item.created_at,
        expires_at: s.item.expires_at,
        state: s.item.state as 'ok' | 'paused' | 'detached',
      }))
    return HttpResponse.json<Schemas['Page_AdminShareItem_']>({ items, next_cursor: null })
  }),

  http.get('/api/v1/admin/users/:id/handovers', ({ request, params }) => {
    const err = forcedError(request, 'adminUsers')
    if (err) return err
    const auth = requireAdmin()
    if ('error' in auth) return auth.error
    if (!findAccount(String(params.id))) return problemResponse('NOT_FOUND')
    return HttpResponse.json<Schemas['Page_HandoverRecord_']>({ items: [], next_cursor: null })
  }),

  http.post('/api/v1/admin/users/:id/handover', async ({ request, params }) => {
    const err = forcedError(request, 'adminUsers')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireAdmin()
    if ('error' in auth) return auth.error
    const from = findAccount(String(params.id))
    if (!from) return problemResponse('NOT_FOUND')
    const body = await readJsonBody<{ to_user_id?: string; dry_run?: boolean }>(request)
    const to = body?.to_user_id ? findAccount(body.to_user_id) : undefined
    if (!to) return problemResponse('NOT_FOUND', '接收账号不存在')

    const preview: Schemas['HandoverPreview'] = {
      from: { id: from.id, name: from.display_name, is_active: from.is_active },
      to: { id: to.id, name: to.display_name, is_active: to.is_active },
      moves: {
        boards: mockState.boards.filter((b) => b.ownerId === from.id).length,
        archived_boards: mockState.boards.filter((b) => b.ownerId === from.id && b.detail.archived_at)
          .length,
        personal_files: mockState.personalSources.filter((f) => f.ownerId === from.id).length,
        source_grants: mockState.platformSources.filter((s) => s.grantedUserIds.includes(from.id))
          .length,
        conversations: 1,
        admin_conversations: 0,
      },
      grants_added: mockState.platformSources
        .filter((s) => s.grantedUserIds.includes(from.id) && !s.grantedUserIds.includes(to.id))
        .map((s) => s.detail.name),
      files_renamed: [],
      shares: {
        ok: mockState.shares.filter((s) => s.ownerId === from.id && s.item.state === 'ok').length,
        paused: mockState.shares.filter((s) => s.ownerId === from.id && s.item.state === 'paused')
          .length,
        detached: mockState.shares.filter(
          (s) => s.ownerId === from.id && s.item.state === 'detached',
        ).length,
        ended: mockState.shares.filter((s) => s.ownerId === from.id && s.item.state === 'ended')
          .length,
      },
      admin_role_available: from.role === 'admin' && to.role !== 'admin',
      admin_role_required: false,
      admin_conversations_readable: to.role === 'admin',
    }
    return HttpResponse.json(preview, { headers: { ETag: `"ho_preview_${from.id}"` } })
  }),

  // =========================================================================
  // 02 / 03 · 数据源、个人文件与数据目录
  // =========================================================================
  http.get('/api/v1/sources', ({ request }) => {
    const err = forcedError(request, 'sources')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const platformItems: Schemas['CatalogSourceItem'][] = mockState.platformSources
      .filter((s) => s.grantedUserIds.includes(auth.account.id) && s.detail.status !== 'draft')
      .map((s) => ({
        id: s.detail.id,
        name: s.detail.name,
        kind: s.detail.kind,
        scope: 'platform',
        status: s.detail.status === 'maintenance' ? 'maintenance' : 'active',
        ai_enabled: s.detail.ai_enabled,
      }))

    const personalItems: Schemas['CatalogSourceItem'][] = mockState.personalSources
      .filter((s) => s.ownerId === auth.account.id && s.item.status !== 'draft')
      .map((s) => ({
        id: s.item.id,
        name: s.item.name,
        kind: s.item.kind,
        scope: 'personal',
        status: s.item.status === 'maintenance' ? 'maintenance' : 'active',
        ai_enabled: s.item.ai_enabled,
      }))

    return HttpResponse.json<Schemas['Page_CatalogSourceItem_']>({
      items: [...platformItems, ...personalItems],
      next_cursor: null,
    })
  }),

  http.get('/api/v1/sources/:sourceId/catalog', ({ request, params }) => {
    const err = forcedError(request, 'catalog')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const sourceId = String(params.sourceId)
    const found = mockState.platformSources.find((s) => s.detail.id === sourceId)
    if (!found) return problemResponse('NOT_FOUND')
    if (!found.grantedUserIds.includes(auth.account.id)) {
      return problemResponse('ACCESS_REVOKED')
    }

    const q = (new URL(request.url).searchParams.get('q') ?? '').trim().toLowerCase()
    const tables: Schemas['CatalogTableView'][] = found.tables
      .filter((t) => t.is_open)
      .filter((t) => {
        if (!q) return true
        return (
          t.name.toLowerCase().includes(q) ||
          (t.physical_name?.toLowerCase().includes(q) ?? false) ||
          t.fields.some(
            (f) =>
              f.is_open &&
              (f.name.toLowerCase().includes(q) || f.physical_name.toLowerCase().includes(q)),
          )
        )
      })
      .map((t) => ({
        id: t.id,
        name: t.name,
        physical_schema: t.physical_schema,
        physical_name: t.physical_name ?? t.id,
        row_meaning: t.row_meaning,
        allow_detail: t.allow_detail,
        ai_visible: t.ai_visible,
        ready: t.ready,
        fields: t.fields
          .filter((f) => f.is_open)
          .map((f) => ({
            id: f.id,
            name: f.name,
            physical_name: f.physical_name,
            type: f.type,
            key: f.key,
            comment: f.comment,
            ai_visible: f.ai_visible,
          })),
      }))

    const relations: Schemas['CatalogRelationView'][] = found.relations
      .filter((r) => r.status === 'confirmed')
      .map((r) => ({
        id: r.id,
        from_table: r.from_table,
        to_table: r.to_table,
        cardinality: r.cardinality,
        origin: r.origin,
        keys: r.keys,
      }))

    const view: Schemas['CatalogView'] = {
      source: {
        id: found.detail.id,
        name: found.detail.name,
        kind: found.detail.kind,
        structure_no: found.detail.current_structure?.structure_no ?? 1,
        file_version_no: found.detail.current_file?.file_version_no ?? null,
      },
      tables,
      relations,
    }
    return HttpResponse.json(view)
  }),

  http.get('/api/v1/admin/sources', ({ request }) => {
    const err = forcedError(request, 'sources')
    if (err) return err
    const auth = requireAdmin()
    if ('error' in auth) return auth.error
    const items: Schemas['AdminSourceItem'][] = mockState.platformSources.map(({ detail }) => ({
      id: detail.id,
      name: detail.name,
      kind: detail.kind,
      status: detail.status,
      open_tables: detail.open_tables,
      granted_users: detail.granted_users,
      ai_enabled: detail.ai_enabled,
      max_concurrency: detail.max_concurrency,
      queued: detail.queued,
      pending_relations: detail.pending_relations,
      open_requests: detail.open_requests,
      read_consistency: detail.read_consistency,
      current_file: detail.current_file,
      latest_file: detail.latest_file,
    }))
    return HttpResponse.json<Schemas['Page_AdminSourceItem_']>({ items, next_cursor: null })
  }),

  http.get('/api/v1/admin/sources/:id', ({ request, params }) => {
    const err = forcedError(request, 'sources')
    if (err) return err
    const auth = requireAdmin()
    if ('error' in auth) return auth.error
    const found = mockState.platformSources.find((s) => s.detail.id === String(params.id))
    if (!found) return problemResponse('NOT_FOUND')
    return HttpResponse.json(found.detail, { headers: { ETag: `"${found.revision}"` } })
  }),

  http.get('/api/v1/admin/sources/:id/tables', ({ request, params }) => {
    const err = forcedError(request, 'catalog')
    if (err) return err
    const auth = requireAdmin()
    if ('error' in auth) return auth.error
    const found = mockState.platformSources.find((s) => s.detail.id === String(params.id))
    if (!found) return problemResponse('NOT_FOUND')
    return HttpResponse.json<Schemas['Page_AdminTableDetail_']>({
      items: found.tables,
      next_cursor: null,
    })
  }),

  http.get('/api/v1/admin/sources/:id/relations', ({ request, params }) => {
    const err = forcedError(request, 'catalog')
    if (err) return err
    const auth = requireAdmin()
    if ('error' in auth) return auth.error
    const found = mockState.platformSources.find((s) => s.detail.id === String(params.id))
    if (!found) return problemResponse('NOT_FOUND')
    return HttpResponse.json<Schemas['Page_RelationDetail_']>({
      items: found.relations,
      next_cursor: null,
    })
  }),

  http.put('/api/v1/admin/sources/:id/access-policy', async ({ request, params }) => {
    const err = forcedError(request, 'catalog')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireAdmin()
    if ('error' in auth) return auth.error

    const found = mockState.platformSources.find((s) => s.detail.id === String(params.id))
    if (!found) return problemResponse('NOT_FOUND')
    const matchErr = checkIfMatch(request, found.revision)
    if (matchErr) return matchErr

    const payload = await readJsonBody<{ user_ids?: string[]; dry_run?: boolean }>(request)
    const nextUsers = Array.isArray(payload?.user_ids) ? payload.user_ids : found.grantedUserIds
    if (payload?.dry_run) {
      const revoked = found.grantedUserIds
        .filter((id) => !nextUsers.includes(id))
        .map((userId) => ({
          user_id: userId,
          shares_ending: mockState.shares.filter(
            (s) => s.ownerId === userId && s.item.source.id === found.detail.id && s.item.state !== 'ended',
          ).length,
        }))
      return HttpResponse.json<Schemas['AccessPolicyPreview']>({
        will_send: [],
        held_back: [],
        revoked_users: revoked,
      })
    }

    found.grantedUserIds = [...nextUsers]
    found.detail.granted_users = nextUsers.length
    found.revision += 1
    return HttpResponse.json<Schemas['AccessPolicyApplied']>(
      { unready_tables: [], unusable_relations: [] },
      { headers: { ETag: `"${found.revision}"` } },
    )
  }),

  http.get('/api/v1/admin/requests', ({ request }) => {
    const err = forcedError(request, 'catalog')
    if (err) return err
    const auth = requireAdmin()
    if ('error' in auth) return auth.error
    return HttpResponse.json<Schemas['Page_AdminRequestItem_']>({
      items: mockState.adminRequests,
      next_cursor: null,
    })
  }),

  http.get('/api/v1/admin/personal-files', ({ request }) => {
    const err = forcedError(request, 'sources')
    if (err) return err
    const auth = requireAdmin()
    if ('error' in auth) return auth.error
    return HttpResponse.json<Schemas['Page_PersonalFileItem_']>({
      items: mockState.personalSources.map((s) => s.adminMeta),
      next_cursor: null,
    })
  }),

  http.get('/api/v1/my/sources', ({ request }) => {
    const err = forcedError(request, 'sources')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error
    const items = mockState.personalSources
      .filter((s) => s.ownerId === auth.account.id)
      .map((s) => s.item)
    return HttpResponse.json<Schemas['Page_MySourceItem_']>({ items, next_cursor: null })
  }),

  // =========================================================================
  // 05 / 06 / 07 · 看板、草稿、版本、查询核对与执行记录
  // =========================================================================
  http.get('/api/v1/boards', ({ request }) => {
    const err = forcedError(request, 'boards')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const url = new URL(request.url)
    const q = (url.searchParams.get('q') ?? '').trim().toLowerCase()
    const archivedParam = url.searchParams.get('archived')

    const items: Schemas['BoardSummary'][] = mockState.boards
      .filter((b) => b.ownerId === auth.account.id)
      .filter((b) => {
        if (archivedParam === 'true') return b.detail.archived_at !== null
        if (archivedParam === 'false') return b.detail.archived_at === null
        return true
      })
      .filter((b) => !q || b.detail.title.toLowerCase().includes(q))
      .map((b) => ({
        id: b.detail.id,
        title: b.detail.title,
        source: b.detail.source,
        latest_version: b.detail.latest_version,
        data_held: b.dataHeld,
        updated_at: b.detail.updated_at,
        archived_at: b.detail.archived_at,
      }))

    return HttpResponse.json<Schemas['Page_BoardSummary_']>({ items, next_cursor: null })
  }),

  http.post('/api/v1/boards', async ({ request }) => {
    const err = forcedError(request, 'boards')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const seq = ++mockState.entitySeq
    const boardId = `bd_mock_${seq}`
    const conversationId = `cv_mock_${seq}`
    const result: Schemas['BoardCreated'] = {
      board_id: boardId,
      conversation_id: conversationId,
      message_id: `mg_mock_${seq}`,
      task_id: `tk_mock_${seq}`,
    }
    return HttpResponse.json(result, { status: 201 })
  }),

  http.get('/api/v1/boards/:boardId', ({ request, params }) => {
    const err = forcedError(request, 'boards')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const board = mockState.boards.find(
      (b) => b.detail.id === String(params.boardId) && b.ownerId === auth.account.id,
    )
    if (!board) return problemResponse('NOT_FOUND')
    const source = mockState.platformSources.find((s) => s.detail.id === board.detail.source.id)
    if (source?.detail.status === 'maintenance') return problemResponse('SOURCE_PAUSED')
    return HttpResponse.json(board.detail)
  }),

  http.post('/api/v1/boards/:boardId/archive', ({ request, params }) => {
    const err = forcedError(request, 'boards')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const board = mockState.boards.find(
      (b) => b.detail.id === String(params.boardId) && b.ownerId === auth.account.id,
    )
    if (!board) return problemResponse('NOT_FOUND')
    const now = new Date().toISOString()
    board.detail.archived_at = now
    for (const share of mockState.shares) {
      if (share.item.board.id === board.detail.id && share.item.state !== 'ended') {
        share.item.state = 'ended'
        share.item.end_reason = 'archived'
        share.item.ended_at = now
        share.item.board.archived = true
      }
    }
    return HttpResponse.json(board.detail)
  }),

  http.post('/api/v1/boards/:boardId/restore', ({ request, params }) => {
    const err = forcedError(request, 'boards')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const board = mockState.boards.find(
      (b) => b.detail.id === String(params.boardId) && b.ownerId === auth.account.id,
    )
    if (!board) return problemResponse('NOT_FOUND')
    board.detail.archived_at = null
    return HttpResponse.json(board.detail)
  }),

  http.get('/api/v1/boards/:boardId/draft', ({ request, params }) => {
    const err = forcedError(request, 'draft')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const board = mockState.boards.find(
      (b) => b.detail.id === String(params.boardId) && b.ownerId === auth.account.id,
    )
    if (!board) return problemResponse('NOT_FOUND')
    const source = mockState.platformSources.find((s) => s.detail.id === board.detail.source.id)
    if (source?.detail.status === 'maintenance') return problemResponse('SOURCE_PAUSED')
    return HttpResponse.json(board.draft, { headers: { ETag: `"${board.draft.revision}"` } })
  }),

  http.put('/api/v1/boards/:boardId/draft', async ({ request, params }) => {
    const err = forcedError(request, 'draft')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const board = mockState.boards.find(
      (b) => b.detail.id === String(params.boardId) && b.ownerId === auth.account.id,
    )
    if (!board) return problemResponse('NOT_FOUND')
    if (board.detail.archived_at) return problemResponse('BOARD_ARCHIVED')
    const matchErr = checkIfMatch(request, board.draft.revision)
    if (matchErr) return matchErr

    const payload = await readJsonBody<{
      page?: Schemas['PageDoc']
      interaction?: Schemas['Interaction']
    }>(request)
    if (payload?.page) board.draft.page = payload.page
    if (payload?.interaction) board.draft.interaction = payload.interaction
    board.draft.revision += 1
    board.draft.updated_by = 'user'

    const saved: Schemas['DraftSaved'] = {
      revision: board.draft.revision,
      blockers: board.draft.blockers,
      saved_version_no: board.draft.saved_version_no,
    }
    return HttpResponse.json(saved, { headers: { ETag: `"${board.draft.revision}"` } })
  }),

  http.post('/api/v1/boards/:boardId/draft/validate', ({ request, params }) => {
    const err = forcedError(request, 'draft')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const board = mockState.boards.find(
      (b) => b.detail.id === String(params.boardId) && b.ownerId === auth.account.id,
    )
    if (!board) return problemResponse('NOT_FOUND')
    return HttpResponse.json<Schemas['DraftValidated']>({ errors: [] })
  }),

  http.post('/api/v1/boards/:boardId/draft/recheck', ({ request, params }) => {
    const err = forcedError(request, 'query')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const board = mockState.boards.find(
      (b) => b.detail.id === String(params.boardId) && b.ownerId === auth.account.id,
    )
    if (!board) return problemResponse('NOT_FOUND')
    const result: Schemas['RecheckResponse'] = {
      revision: board.draft.revision,
      plans: [
        {
          plan_id: 'pl_region_sales',
          execution_id: `ex_recheck_${++mockState.entitySeq}`,
          verification: 'passed',
          error_code: null,
          message: null,
        },
      ],
    }
    return HttpResponse.json(result)
  }),

  http.get('/api/v1/boards/:boardId/versions', ({ request, params }) => {
    const err = forcedError(request, 'versions')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const board = mockState.boards.find(
      (b) => b.detail.id === String(params.boardId) && b.ownerId === auth.account.id,
    )
    if (!board) return problemResponse('NOT_FOUND')
    const items: Schemas['VersionSummary'][] = board.versions.map((v) => ({
      id: v.id,
      version_no: v.version_no,
      source: v.source,
      created_by: auth.account.display_name,
      created_at: v.created_at,
      data: v.data ?? null,
    }))
    return HttpResponse.json<Schemas['Page_VersionSummary_']>({ items, next_cursor: null })
  }),

  http.post('/api/v1/boards/:boardId/versions', ({ request, params }) => {
    const err = forcedError(request, 'versions')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const board = mockState.boards.find(
      (b) => b.detail.id === String(params.boardId) && b.ownerId === auth.account.id,
    )
    if (!board) return problemResponse('NOT_FOUND')
    if (board.draft.blockers.length > 0) {
      return problemResponse('SAVE_BLOCKED', '存在未解除的阻断项，不能保存正式版本', {
        details: { blockers: board.draft.blockers },
      })
    }

    const nextNo = (board.detail.latest_version?.version_no ?? 0) + 1
    const versionId = `vr_${board.detail.id}_v${nextNo}`
    const created: Schemas['VersionDetail'] = {
      id: versionId,
      board_id: board.detail.id,
      version_no: nextNo,
      source: board.detail.source,
      created_at: new Date().toISOString(),
      analysis: board.draft.analysis,
      page: board.draft.page,
      interaction: board.draft.interaction,
      data: board.draft.data ?? null,
    }
    board.versions.unshift(created)
    board.detail.latest_version = { id: versionId, version_no: nextNo }
    board.draft.saved_version_no = nextNo
    return HttpResponse.json<Schemas['VersionCreated']>(
      { version_id: versionId, version_no: nextNo },
      { status: 201 },
    )
  }),

  http.get('/api/v1/versions/:versionId', ({ request, params }) => {
    const err = forcedError(request, 'versions')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    for (const board of mockState.boards) {
      if (board.ownerId !== auth.account.id) continue
      const found = board.versions.find((v) => v.id === String(params.versionId))
      if (found) return HttpResponse.json(found)
    }
    return problemResponse('NOT_FOUND')
  }),

  http.post('/api/v1/boards/:boardId/draft/plans/:planId/data', ({ request, params }) => {
    const err = forcedError(request, 'query')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const planId = String(params.planId)
    if (planId === 'pl_verify_failed') {
      return problemResponse('VERIFICATION_FAILED', '文件来源与独立核对不一致，请先修正口径或关系')
    }
    if (planId === 'pl_inconclusive') {
      return problemResponse('VERIFICATION_INCONCLUSIVE', '数据库实时复核后仍不一致，标记为未核实')
    }
    if (planId === 'pl_source_paused') {
      return problemResponse('SOURCE_PAUSED')
    }

    const board = mockState.boards.find(
      (b) => b.detail.id === String(params.boardId) && b.ownerId === auth.account.id,
    )
    if (!board) return problemResponse('NOT_FOUND')
    const source = mockState.platformSources.find((s) => s.detail.id === board.detail.source.id)
    if (source?.detail.status === 'maintenance') return problemResponse('SOURCE_PAUSED')
    return HttpResponse.json(
      buildPlanData(planId, {
        id: board.detail.source.id,
        name: board.detail.source.name,
        file_version_no: null,
      }),
    )
  }),

  http.post('/api/v1/versions/:versionId/plans/:planId/data', ({ request, params }) => {
    const err = forcedError(request, 'query')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const versionId = String(params.versionId)
    for (const board of mockState.boards) {
      if (board.ownerId !== auth.account.id) continue
      const found = board.versions.find((v) => v.id === versionId)
      if (found) {
        return HttpResponse.json(
          buildPlanData(String(params.planId), {
            id: found.source.id,
            name: found.source.name,
            file_version_no: null,
          }),
        )
      }
    }
    return problemResponse('NOT_FOUND')
  }),

  http.get('/api/v1/boards/:boardId/draft/plans/:planId/members/:paramId', ({ request }) => {
    const err = forcedError(request, 'query')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error
    return HttpResponse.json<Schemas['MembersResponse']>({
      items: ['华东', '华南', '华北', '西南'],
      truncated: false,
    })
  }),

  http.get('/api/v1/versions/:versionId/plans/:planId/members/:paramId', ({ request }) => {
    const err = forcedError(request, 'query')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error
    return HttpResponse.json<Schemas['MembersResponse']>({
      items: ['华东', '华南', '华北', '西南'],
      truncated: false,
    })
  }),

  http.get('/api/v1/boards/:boardId/executions', ({ request, params }) => {
    const err = forcedError(request, 'query')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const board = mockState.boards.find(
      (b) => b.detail.id === String(params.boardId) && b.ownerId === auth.account.id,
    )
    if (!board) return problemResponse('NOT_FOUND')
    const items: Schemas['ExecutionSummary'][] = board.executions.map((ex) => ({
      id: ex.id,
      plan_id: ex.plan_id,
      plan_title: ex.plan_title,
      purpose: ex.purpose,
      actor: ex.actor,
      process: ex.process,
      version_no: ex.version_no,
      source: ex.source,
      params: ex.params,
      window: ex.window,
      status: ex.status,
      error_code: ex.error_code,
      verification: ex.verification,
      round: ex.round,
      retry_of: ex.retry_of,
      read_mode: ex.read_mode,
      row_count: ex.row_count,
      queued_at: ex.queued_at,
      read_at: ex.read_at,
      finished_at: ex.finished_at,
    }))
    return HttpResponse.json<Schemas['Page_ExecutionSummary_']>({ items, next_cursor: null })
  }),

  http.get('/api/v1/executions/:executionId', ({ request, params }) => {
    const err = forcedError(request, 'query')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    for (const board of mockState.boards) {
      if (board.ownerId !== auth.account.id) continue
      const found = board.executions.find((ex) => ex.id === String(params.executionId))
      if (found) return HttpResponse.json(found)
    }
    return problemResponse('NOT_FOUND')
  }),

  // =========================================================================
  // 08 · 只读分享（登录端与访客端）
  // =========================================================================
  http.get('/api/v1/shares', ({ request }) => {
    const err = forcedError(request, 'shares')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const stateFilter = new URL(request.url).searchParams.get('state')
    const items = mockState.shares
      .filter((s) => s.ownerId === auth.account.id)
      .filter((s) => !stateFilter || s.item.state === stateFilter)
      .map((s) => s.item)
    return HttpResponse.json<Schemas['Page_ShareItem_']>({ items, next_cursor: null })
  }),

  http.get('/api/v1/boards/:boardId/share', ({ request, params }) => {
    const err = forcedError(request, 'shares')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const boardId = String(params.boardId)
    const board = mockState.boards.find((b) => b.detail.id === boardId && b.ownerId === auth.account.id)
    if (!board) return problemResponse('NOT_FOUND')

    const current =
      mockState.shares.find(
        (s) => s.ownerId === auth.account.id && s.item.board.id === boardId && s.item.state !== 'ended',
      )?.item ?? null
    const previousEnded = mockState.shares.find(
      (s) => s.ownerId === auth.account.id && s.item.board.id === boardId && s.item.state === 'ended',
    )?.item

    const response: Schemas['BoardShare'] = {
      current,
      previous: previousEnded
        ? {
            share_id: previousEnded.share_id,
            end_reason: previousEnded.end_reason ?? 'revoked',
            ended_at: previousEnded.ended_at ?? new Date().toISOString(),
          }
        : null,
    }
    return HttpResponse.json(response, {
      headers: current ? { ETag: `"${current.revision}"` } : undefined,
    })
  }),

  http.post('/api/v1/boards/:boardId/share', ({ request, params }) => {
    const err = forcedError(request, 'shares')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const boardId = String(params.boardId)
    const existing = mockState.shares.find(
      (s) => s.ownerId === auth.account.id && s.item.board.id === boardId && s.item.state !== 'ended',
    )
    if (existing) {
      return HttpResponse.json<Schemas['ShareLinkResult']>(
        {
          created: false,
          share_id: existing.item.share_id,
          url: `${new URL(request.url).origin}/s/${existing.item.share_id}#${existing.secret}`,
          expires_at: existing.item.expires_at,
          has_password: existing.item.has_password,
        },
        { headers: NO_STORE_HEADERS },
      )
    }

    const board = mockState.boards.find((b) => b.detail.id === boardId && b.ownerId === auth.account.id)
    if (!board || !board.detail.latest_version) return problemResponse('STATE_CONFLICT')

    const shareId = `sh_mock_${++mockState.entitySeq}`
    const secret = `sec_${shareId}`
    const expiresAt = new Date(Date.now() + 7 * 24 * 3600 * 1000).toISOString()
    mockState.shares.unshift({
      ownerId: auth.account.id,
      secret,
      password: null,
      theme: { accent: 'violet', mode: 'light' },
      calibers: [],
      item: {
        share_id: shareId,
        board: { id: board.detail.id, title: board.detail.title, archived: false },
        version: board.detail.latest_version,
        source: board.detail.source,
        row_scope: [],
        allow_detail: false,
        has_password: false,
        state: 'ok',
        end_reason: null,
        created_at: new Date().toISOString(),
        expires_at: expiresAt,
        ended_at: null,
        revision: 1,
      },
    })
    return HttpResponse.json<Schemas['ShareLinkResult']>(
      {
        created: true,
        share_id: shareId,
        url: `${new URL(request.url).origin}/s/${shareId}#${secret}`,
        expires_at: expiresAt,
        has_password: false,
      },
      { status: 201, headers: NO_STORE_HEADERS },
    )
  }),

  http.post('/api/v1/shares/:shareId/revoke', ({ request, params }) => {
    const err = forcedError(request, 'shares')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const share = mockState.shares.find(
      (s) => s.item.share_id === String(params.shareId) && s.ownerId === auth.account.id,
    )
    if (!share) return problemResponse('NOT_FOUND')
    share.item.state = 'ended'
    share.item.end_reason = 'revoked'
    share.item.ended_at = new Date().toISOString()
    return HttpResponse.json<Schemas['Ok']>({ ok: true })
  }),

  http.post('/api/v1/admin/shares/:shareId/revoke', ({ request, params }) => {
    const err = forcedError(request, 'shares')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr
    const auth = requireAdmin()
    if ('error' in auth) return auth.error

    const share = mockState.shares.find((s) => s.item.share_id === String(params.shareId))
    if (!share) return problemResponse('NOT_FOUND')
    share.item.state = 'ended'
    share.item.end_reason = 'admin_revoked'
    share.item.ended_at = new Date().toISOString()
    return HttpResponse.json<Schemas['Ok']>({ ok: true })
  }),

  http.post('/api/v1/share/:shareId/session', async ({ request, params }) => {
    const err = forcedError(request, 'shares')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr

    const shareId = String(params.shareId)
    const share = mockState.shares.find((s) => s.item.share_id === shareId)
    if (!share || share.item.state === 'ended') return problemResponse('SHARE_ENDED')
    if (share.item.state === 'paused') return problemResponse('SHARE_PAUSED')

    const payload = await readJsonBody<Partial<Schemas['ShareSessionCreate']>>(request)
    if (!payload || payload.secret !== share.secret) return problemResponse('SHARE_ENDED')

    if (share.password) {
      const now = Date.now()
      const record = mockState.sharePasswordFailures.get(shareId)
      if (record && record.hits >= SHARE_MAX_FAILURES && record.resetAt > now) {
        return problemResponse('SHARE_LOCKED', '密码连续输错次数过多，请稍后再试', {
          retryAfter: Math.ceil((record.resetAt - now) / 1000),
        })
      }
      if (!payload.password) return problemResponse('SHARE_PASSWORD_REQUIRED')
      if (payload.password !== share.password) {
        const next =
          record && record.resetAt > now
            ? { hits: record.hits + 1, resetAt: record.resetAt }
            : { hits: 1, resetAt: now + SHARE_LOCK_MS }
        mockState.sharePasswordFailures.set(shareId, next)
        if (next.hits >= SHARE_MAX_FAILURES) {
          return problemResponse('SHARE_LOCKED', '密码连续输错 5 次，已暂停尝试 15 分钟', {
            retryAfter: Math.ceil(SHARE_LOCK_MS / 1000),
          })
        }
        return problemResponse('SHARE_PASSWORD_WRONG', '访问密码不正确', {
          details: { remaining_attempts: SHARE_MAX_FAILURES - next.hits },
        })
      }
      mockState.sharePasswordFailures.delete(shareId)
      mockState.unlockedShares.add(shareId)
    }

    return HttpResponse.json<Schemas['Ok']>({ ok: true })
  }),

  http.get('/api/v1/share/:shareId/page', ({ request, params }) => {
    const err = forcedError(request, 'shares')
    if (err) return err

    const shareId = String(params.shareId)
    const share = mockState.shares.find((s) => s.item.share_id === shareId)
    if (!share || share.item.state === 'ended') return problemResponse('SHARE_ENDED')
    if (share.item.state === 'paused') return problemResponse('SHARE_PAUSED')
    if (share.password && !mockState.unlockedShares.has(shareId)) {
      return problemResponse('SHARE_PASSWORD_REQUIRED')
    }

    const board = mockState.boards.find((b) => b.detail.id === share.item.board.id)
    const page: Schemas['SharePage'] = {
      title: share.item.board.title,
      version_no: share.item.version.version_no,
      theme: share.theme,
      row_scope: share.item.row_scope,
      allow_detail: share.item.allow_detail,
      page: board?.draft.page ?? { schema: 'tao.page/1.0', pages: [] },
      interaction: board?.draft.interaction ?? { schema: 'tao.interaction/1.0', variables: [], rules: [] },
      calibers: share.calibers,
      data: null,
    }
    return HttpResponse.json(page)
  }),

  http.post('/api/v1/share/:shareId/plans/:planId/data', ({ request, params }) => {
    const err = forcedError(request, 'query')
    if (err) return err
    const csrfErr = checkCsrf(request)
    if (csrfErr) return csrfErr

    const share = mockState.shares.find((s) => s.item.share_id === String(params.shareId))
    if (!share || share.item.state === 'ended') return problemResponse('SHARE_ENDED')
    if (share.item.state === 'paused') return problemResponse('SHARE_PAUSED')
    return HttpResponse.json(
      buildPlanData(String(params.planId), {
        id: share.item.source.id,
        name: share.item.source.name,
        file_version_no: null,
      }),
    )
  }),

  http.get('/api/v1/share/:shareId/plans/:planId/members/:paramId', ({ request, params }) => {
    const err = forcedError(request, 'query')
    if (err) return err
    const share = mockState.shares.find((s) => s.item.share_id === String(params.shareId))
    if (!share || share.item.state === 'ended') return problemResponse('SHARE_ENDED')
    if (share.item.state === 'paused') return problemResponse('SHARE_PAUSED')
    return HttpResponse.json<Schemas['MembersResponse']>({
      items: ['华东', '华南'],
      truncated: false,
    })
  }),

  // =========================================================================
  // 04 / 05 · 模型、供应商、会话消息与任务状态
  // =========================================================================
  http.get('/api/v1/models', ({ request }) => {
    const err = forcedError(request, 'models')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const items: Schemas['ModelOption'][] = mockState.modelProviders
      .filter((p) => p.is_enabled)
      .flatMap((p) =>
        p.models
          .filter((m) => m.is_enabled)
          .map((m) => ({
            id: m.id,
            display_name: m.display_name,
            provider_name: p.name,
            is_default: m.is_default,
            reasoning_levels: m.reasoning_levels,
            default_effort: m.default_effort ?? p.default_effort,
            context_window: m.context_window,
          })),
      )
    return HttpResponse.json<Schemas['Page_ModelOption_']>({ items, next_cursor: null })
  }),

  http.get('/api/v1/admin/model-providers', ({ request }) => {
    const err = forcedError(request, 'models')
    if (err) return err
    const auth = requireAdmin()
    if ('error' in auth) return auth.error
    return HttpResponse.json<Schemas['Page_ModelProviderDetail_']>({
      items: mockState.modelProviders,
      next_cursor: null,
    })
  }),

  http.get('/api/v1/conversations/:id/messages', ({ request, params }) => {
    const err = forcedError(request, 'boards')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const history: Schemas['MessageHistory'] = {
      conversation: {
        id: String(params.id),
        kind: 'business',
        board_id: 'bd_sales_q4',
        source_id: 'sr_pg_sales',
        model_id: 'md_deepseek_chat',
        reasoning_effort: 'medium',
        assistant: {
          available: mockState.systemStatus.worker.online && mockState.systemStatus.model.available,
          reason: null,
        },
      },
      items: [],
      questions: [],
      clarifications: [],
      task: null,
      next_cursor: null,
    }
    return HttpResponse.json(history)
  }),

  http.get('/api/v1/tasks/:id', ({ request, params }) => {
    const err = forcedError(request, 'boards')
    if (err) return err
    const auth = requireUser()
    if ('error' in auth) return auth.error

    const task: Schemas['TaskDetail'] = {
      id: String(params.id),
      kind: 'business_turn',
      status: 'finished',
      stage: null,
      conversation_id: 'cv_sales_q4',
      source_id: 'sr_pg_sales',
      error_code: null,
      result: {},
      cancel_requested_at: null,
      created_at: new Date().toISOString(),
      started_at: new Date().toISOString(),
      finished_at: new Date().toISOString(),
    }
    return HttpResponse.json(task)
  }),
]
