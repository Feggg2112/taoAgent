/** 只读分享模块的文案映射、格式化与链接密钥解析工具。 */
import type { components } from '@/api/schema'

type ShareItem = components['schemas']['ShareItem']
type ShareEnded = components['schemas']['ShareEnded']
type ShareRowScope = components['schemas']['ShareRowScope']
type ShareRowScopeView = components['schemas']['ShareRowScopeView']
type BoardSource = components['schemas']['BoardSource']

/** 分享状态对应的中文标签与语义色。 */
export const SHARE_STATE_META: Record<
  ShareItem['state'],
  { label: string; tone: 'ok' | 'warn' | 'danger' | 'neutral' }
> = {
  ok: { label: '有效', tone: 'ok' },
  paused: { label: '维护中', tone: 'warn' },
  detached: { label: '暂无数据', tone: 'danger' },
  ended: { label: '已失效', tone: 'neutral' },
}

/** 分享永久失效原因（仅对看板当前所有者展示，严禁透给访客）。 */
const END_REASON_LABELS: Record<ShareEnded['end_reason'], string> = {
  expired: '链接已到期',
  revoked: '已被主动取消分享',
  admin_revoked: '已被管理员撤销',
  archived: '所属看板已归档',
  access_lost: '所有者已失去数据源授权',
}

/** 数据源类型展示名称。 */
const SOURCE_KIND_LABELS: Record<BoardSource['kind'], string> = {
  postgresql: 'PostgreSQL',
  mysql: 'MySQL',
  sqlserver: 'SQL Server',
  doris: 'Doris',
  excel: 'Excel',
  csv: 'CSV',
}

/** 主题色系中文名称。 */
export const ACCENT_LABELS: Record<string, string> = {
  violet: '星云紫',
  blue: '商务蓝',
  emerald: '翡翠青',
  amber: '琥珀橙',
}

/** 取得分享失效原因的中文说明（仅用于所有者视图）。 */
export function endReasonLabel(reason: string | null | undefined): string {
  if (!reason) return '链接已永久失效'
  return (END_REASON_LABELS as Record<string, string | undefined>)[reason] ?? '链接已永久失效'
}

/** 取得数据源类型的展示文案。 */
export function sourceKindLabel(kind: BoardSource['kind']): string {
  return SOURCE_KIND_LABELS[kind] ?? kind
}

/** 格式化 ISO 时间为本地 `YYYY-MM-DD HH:mm`。 */
export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

/** 格式化分享到期时间，为空表示不过期。 */
export function formatExpiry(expiresAt: string | null | undefined): string {
  if (!expiresAt) return '不过期'
  return formatDateTime(expiresAt)
}

/** 格式化行范围规则列表为简短摘要。 */
export function formatRowScope(scopes: readonly ShareRowScopeView[]): string {
  if (!scopes.length) return '不限行范围'
  return scopes
    .map((item) => `${item.name || item.field}：${item.in.join('、')}`)
    .join('；')
}

/** 行范围编辑草稿项。 */
export interface RowScopeDraft {
  /** 字段编号。 */
  field: string
  /** 逗号或顿号分隔的允许取值文本。 */
  valuesText: string
}

/** 把接口返回的 `ShareRowScopeView[]` 转为可编辑草稿数组。 */
export function toRowScopeDrafts(scopes: readonly ShareRowScopeView[]): RowScopeDraft[] {
  return scopes.map((scope) => ({
    field: scope.field,
    valuesText: scope.in.join('，'),
  }))
}

/** 把可编辑行范围草稿解析为接口请求的 `ShareRowScope[]`，自动去空与去重。 */
export function parseRowScopeDrafts(drafts: readonly RowScopeDraft[]): ShareRowScope[] {
  const result: ShareRowScope[] = []
  for (const row of drafts) {
    const field = row.field.trim()
    if (!field) continue
    const values = Array.from(
      new Set(
        row.valuesText
          .split(/[,，、;\n]+/)
          .map((item) => item.trim())
          .filter(Boolean),
      ),
    )
    if (values.length > 0) {
      result.push({ field, in: values })
    }
  }
  return result
}

/**
 * 从访客链接的 URL hash 中提取分享密钥。
 *
 * 约定格式为 `#k=<secret>`，同时兼容无键名的 `#<secret>` 格式。
 */
export function extractShareSecret(hash: string): string | null {
  const raw = hash.replace(/^#/, '').trim()
  if (!raw) return null
  if (raw.startsWith('k=') || raw.includes('=')) {
    const params = new URLSearchParams(raw)
    const key = params.get('k')?.trim()
    if (key) return key
  }
  try {
    return decodeURIComponent(raw)
  } catch {
    return raw
  }
}

/** 校验分享密码格式（密码为选填；填写时须不少于 8 位且不超过 128 位）。 */
export function validateOptionalSharePassword(password: string): string {
  const trimmed = password.trim()
  if (!trimmed) return ''
  if (trimmed.length < 8) return '访问密码至少 8 位'
  if (trimmed.length > 128) return '访问密码最多 128 位'
  return ''
}
