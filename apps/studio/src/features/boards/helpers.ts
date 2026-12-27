/** 看板列表、草稿与版本管理模块的文案映射与格式化工具。 */
import type { components } from '@/api/schema'

type BoardSource = components['schemas']['BoardSource']
type DraftBlocker = components['schemas']['DraftBlocker']
type PageDataIssue = components['schemas']['PageDataIssue']

/** 数据源类型展示名称。 */
const SOURCE_KIND_LABELS: Record<BoardSource['kind'], string> = {
  postgresql: 'PostgreSQL',
  mysql: 'MySQL',
  sqlserver: 'SQL Server',
  doris: 'Doris',
  excel: 'Excel',
  csv: 'CSV',
}

/** 阻断项代码对应的中文标签与语义色。 */
export const BLOCKER_META: Record<
  DraftBlocker['code'],
  { label: string; tone: 'warn' | 'danger' }
> = {
  CALIBER_UNCONFIRMED: { label: '口径未确认', tone: 'warn' },
  CALIBER_INPUT_MISSING: { label: '缺少口径数据', tone: 'warn' },
  RELATION_PENDING: { label: '关系待确认', tone: 'warn' },
  RELATION_REJECTED: { label: '关系已被拒绝', tone: 'danger' },
  SCHEMA_INVALID: { label: '定义校验异常', tone: 'danger' },
  EMPTY_PAGE: { label: '存在空白页签', tone: 'warn' },
  EXECUTION_FAILED: { label: '取数执行失败', tone: 'danger' },
  VERIFICATION_FAILED: { label: '核对不一致', tone: 'danger' },
  VERIFICATION_INCONCLUSIVE: { label: '结果未核实', tone: 'warn' },
  VERIFICATION_INSUFFICIENT: { label: '核对依据不足', tone: 'warn' },
  ACCESS_REVOKED: { label: '授权已变化', tone: 'danger' },
  PREVIEW_NOT_CONFIRMED: { label: '尚未确认预览', tone: 'warn' },
  TASK_CANCELLED: { label: '任务已取消需重核', tone: 'warn' },
}

/** 文件换版停在旧版或解除绑定时的原因文案。 */
const PAGE_DATA_ISSUE_LABELS: Record<PageDataIssue['code'], string> = {
  FIELD_MISSING: '新文件缺少原字段',
  FIELD_RENAMED: '字段名称发生变化，待确认映射',
  TYPE_CHANGED: '字段类型不兼容',
  KEY_INVALID: '业务标识不再唯一',
  RELATION_CHANGED: '工作表关系发生变化',
  CHECK_FAILED: '新文件试算核对未通过',
  CHECK_TIMEOUT: '新文件试算超时',
}

/** 核对结论的中文标签与语义色。 */
export const VERIFICATION_STATUS_META: Record<
  string,
  { label: string; tone: 'ok' | 'warn' | 'danger' | 'neutral' }
> = {
  passed: { label: '核对通过', tone: 'ok' },
  failed: { label: '核对失败', tone: 'danger' },
  inconclusive: { label: '未核实', tone: 'warn' },
  insufficient: { label: '依据不足', tone: 'warn' },
}

/** 取得数据源类型展示名。 */
export function sourceKindLabel(kind: BoardSource['kind']): string {
  return SOURCE_KIND_LABELS[kind] ?? kind
}

/** 取得文件换版阻断项的可读说明。 */
export function pageDataIssueLabel(issue: PageDataIssue): string {
  const base = PAGE_DATA_ISSUE_LABELS[issue.code] ?? issue.code
  const fieldPart = issue.field ? `（字段：${issue.field}）` : ''
  const ownerPart = issue.handled_by === 'admin' ? ' · 需管理员处理' : ' · 需文件所有者处理'
  return `${base}${fieldPart}${ownerPart}`
}

/** 格式化 ISO 时间为本地 `YYYY-MM-DD HH:mm`。 */
export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}
