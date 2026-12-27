/** 数据源模块的纯展示转换工具：类型名称、默认端口、状态语义、一致读取与连接错误说明。 */
import type { components } from '@/api/schema'

type Schemas = components['schemas']

/** 平台数据源类型。 */
export type SourceKind = Schemas['AdminSourceItem']['kind']

/** 支持接入的四种只读数据库类型。 */
export type DatabaseKind = 'mysql' | 'postgresql' | 'sqlserver' | 'doris'

/** 平台文件来源类型。 */
export type FileSourceKind = 'excel' | 'csv'

/** 数据库类型静态元数据。 */
export interface DatabaseKindMeta {
  /** 接口枚举值。 */
  kind: DatabaseKind
  /** 界面展示名。 */
  label: string
  /** 默认连接端口。 */
  defaultPort: number
  /** 是否分模式（Schema）组织表。 */
  supportsSchemas: boolean
  /** 默认模式名。 */
  defaultSchema: string
  /** 简短说明。 */
  hint: string
}

/** 四种数据库接入元数据清单。 */
export const DATABASE_KINDS: readonly DatabaseKindMeta[] = [
  {
    kind: 'postgresql',
    label: 'PostgreSQL',
    defaultPort: 5432,
    supportsSchemas: true,
    defaultSchema: 'public',
    hint: '支持事务一致读与多模式',
  },
  {
    kind: 'mysql',
    label: 'MySQL',
    defaultPort: 3306,
    supportsSchemas: false,
    defaultSchema: '',
    hint: '支持只读事务与快照一致读',
  },
  {
    kind: 'sqlserver',
    label: 'SQL Server',
    defaultPort: 1433,
    supportsSchemas: true,
    defaultSchema: 'dbo',
    hint: '支持多模式，依赖只读账号权限',
  },
  {
    kind: 'doris',
    label: 'Doris',
    defaultPort: 9030,
    supportsSchemas: false,
    defaultSchema: '',
    hint: 'MySQL 协议端口 9030，实时读取',
  },
]

/** 平台文件来源元数据清单。 */
export const FILE_SOURCE_KINDS: readonly { kind: FileSourceKind; label: string; hint: string }[] = [
  { kind: 'excel', label: 'Excel（.xlsx / .xls）', hint: '支持多工作表与同格式换版' },
  { kind: 'csv', label: 'CSV（.csv）', hint: '首行须为列名，支持编码与分隔符核对' },
]

/** 判断来源类型是否为四种数据库之一。 */
export function isDatabaseKind(kind: SourceKind): kind is DatabaseKind {
  return kind === 'mysql' || kind === 'postgresql' || kind === 'sqlserver' || kind === 'doris'
}

/** 来源类型中文展示名。 */
export function sourceKindLabel(kind: SourceKind): string {
  switch (kind) {
    case 'mysql':
      return 'MySQL'
    case 'postgresql':
      return 'PostgreSQL'
    case 'sqlserver':
      return 'SQL Server'
    case 'doris':
      return 'Doris'
    case 'excel':
      return 'Excel'
    case 'csv':
      return 'CSV'
  }
}

/** 查找数据库类型元数据。 */
export function databaseKindMeta(kind: DatabaseKind): DatabaseKindMeta {
  return DATABASE_KINDS.find((item) => item.kind === kind) ?? DATABASE_KINDS[0]!
}

/** 来源状态的徽标语义与文案。 */
export function sourceStatusMeta(status: Schemas['AdminSourceItem']['status']): {
  label: string
  tone: 'ok' | 'warn' | 'neutral'
} {
  switch (status) {
    case 'active':
      return { label: '可用', tone: 'ok' }
    case 'maintenance':
      return { label: '维护中', tone: 'warn' }
    case 'draft':
      return { label: '配置中', tone: 'neutral' }
  }
}

/** 读取一致性文案与语气。 */
export function consistencyMeta(
  consistency: Schemas['AdminSourceItem']['read_consistency'],
): { label: string; detail: string; tone: 'ok' | 'info' | 'warn' | 'neutral' } {
  switch (consistency) {
    case 'transaction':
      return {
        label: '事务一致读',
        detail: '支持多语句事务级快照一致读取',
        tone: 'ok',
      }
    case 'statement':
      return {
        label: '语句一致读',
        detail: '单条查询语句内一致，多语句不保证同一时点',
        tone: 'info',
      }
    case 'live':
      return {
        label: '实时最新',
        detail: '未开启快照，按查询时最新数据计算，不保证同一时点（不影响启用）',
        tone: 'warn',
      }
    case 'unknown':
      return {
        label: '未检测',
        detail: '尚未完成连接测试或无法判定一致读取能力',
        tone: 'neutral',
      }
    default:
      return {
        label: '文件快照',
        detail: '基于不可变文件版本读取',
        tone: 'neutral',
      }
  }
}

/** 连接测试错误代码中文说明。 */
export function connectionCodeLabel(
  code: NonNullable<Schemas['ConnectionTestResult']['code']>,
): string {
  switch (code) {
    case 'UNREACHABLE':
      return '无法连通数据库主机或端口'
    case 'TIMEOUT':
      return '连接测试超时（上限 10 秒）'
    case 'TLS_FAILED':
      return 'TLS 加密握手或证书校验失败'
    case 'AUTH_FAILED':
      return '账号名或密码验证未通过'
    case 'DATABASE_NOT_FOUND':
      return '目标数据库不存在或无权访问'
    case 'NOT_READ_ONLY':
      return '账号具备写入权限，禁止启用'
    case 'PRIVILEGE_UNKNOWN':
      return '无法确认账号是否为只读权限'
  }
}

/** TLS 模式展示名。 */
export function tlsModeLabel(mode: Schemas['ConnectionView']['tls_mode']): string {
  switch (mode) {
    case 'verify_full':
      return '加密并校验完整证书（verify_full）'
    case 'require':
      return '强制加密连接（require）'
    case 'disable':
      return '不启用加密（disable）'
  }
}

/** 格式化文件字节大小。 */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

/** 格式化 ISO 时间字符串为易读本地日期时间。 */
export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}
