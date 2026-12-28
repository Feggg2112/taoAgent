/**
 * 渲染器纯字符串数值与单元格格式化工具。
 *
 * 所有十进制数值均以字符串进入前端并在字符串层完成精度舍入与千分位分组，
 * 严禁经由 JS 浮点数转换导致大数或小数精度丢失；空值永不格式化为 `0`。
 */

import type { CellValue, PlanDataColumn, PlanDataWindow, RowRecord } from './types'

/** 数值字符串格式化选项。 */
export interface FormatNumberOptions {
  /** 保留小数位数（0～8）；省略或为 `null` 时保留原始小数位。 */
  digits?: number | null
  /** 是否启用千分位逗号分隔。 @default true */
  grouping?: boolean
  /** 空值占位符。 @default '—' */
  emptyText?: string
}

/** 单元格格式化选项。 */
export interface FormatCellOptions {
  /** 外显前缀（如指标卡配置的 `¥`），传入后会覆盖列自带的货币符号。 */
  prefix?: string | null
  /** 外显后缀（如指标卡配置的 `单`）。 */
  suffix?: string | null
  /** 当未指定 `prefix` 时是否自动附带列单位对应的货币符号。 @default true */
  includeUnit?: boolean
  /** 空值占位符。 @default '—' */
  emptyText?: string
}

const CURRENCY_SYMBOLS: Record<string, string> = {
  CNY: '¥',
  RMB: '¥',
  USD: '$',
  EUR: '€',
  GBP: '£',
  JPY: '¥',
  HKD: 'HK$',
}

const NUMERIC_PATTERN = /^([+-])?(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/

/**
 * 将十进制数字符串展开为无科学计数法的正负号、整数位与小数位。
 * 解析失败时返回 `null`。
 */
function parseDecimalString(
  raw: string,
): { negative: boolean; intPart: string; fracPart: string } | null {
  const matched = NUMERIC_PATTERN.exec(raw.trim())
  if (!matched) return null

  const negative = matched[1] === '-'
  const rawInt = matched[2] ?? ''
  const rawFrac = matched[3] ?? matched[4] ?? ''
  const exp = matched[5] ? Number.parseInt(matched[5], 10) : 0
  if (!Number.isSafeInteger(exp)) return null

  // 按科学计数法指数纯字符串平移小数点，避免 Number 转换丢精度
  const digits = rawInt + rawFrac
  const pointPos = rawInt.length + exp
  let intPart = ''
  let fracPart = ''

  if (pointPos <= 0) {
    intPart = '0'
    fracPart = '0'.repeat(-pointPos) + digits
  } else if (pointPos >= digits.length) {
    intPart = digits + '0'.repeat(pointPos - digits.length)
    fracPart = ''
  } else {
    intPart = digits.slice(0, pointPos)
    fracPart = digits.slice(pointPos)
  }

  // 去掉整数位多余的前导零，至少保留一位数字
  intPart = intPart.replace(/^0+(?=\d)/, '') || '0'
  return { negative, intPart, fracPart }
}

/** 对纯数字字符串执行精确加 1，用于十进制四舍五入进位。 */
function incrementDigits(digits: string): string {
  const chars = digits.split('')
  let carry = 1
  for (let i = chars.length - 1; i >= 0 && carry > 0; i -= 1) {
    const next = Number(chars[i]) + carry
    if (next >= 10) {
      chars[i] = '0'
      carry = 1
    } else {
      chars[i] = String(next)
      carry = 0
    }
  }
  return carry > 0 ? `1${chars.join('')}` : chars.join('')
}

/** 按指定小数位对拆分后的十进制数执行半入（half-up）字符串舍入。 */
function roundDecimalParts(
  intPart: string,
  fracPart: string,
  digits: number,
): { intPart: string; fracPart: string } {
  const safeDigits = Math.max(0, Math.min(20, Math.trunc(digits)))
  if (fracPart.length <= safeDigits) {
    return {
      intPart,
      fracPart: safeDigits > 0 ? fracPart.padEnd(safeDigits, '0') : '',
    }
  }

  const nextDigit = Number(fracPart[safeDigits])
  const kept = intPart + fracPart.slice(0, safeDigits)
  const rounded = nextDigit >= 5 ? incrementDigits(kept) : kept

  if (safeDigits === 0) {
    return { intPart: rounded.replace(/^0+(?=\d)/, '') || '0', fracPart: '' }
  }
  const padded = rounded.padStart(safeDigits + 1, '0')
  const cut = padded.length - safeDigits
  return {
    intPart: padded.slice(0, cut).replace(/^0+(?=\d)/, '') || '0',
    fracPart: padded.slice(cut),
  }
}

/** 为纯整数字符串插入千分位逗号。 */
function addThousandSeparators(intPart: string): string {
  return intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

/**
 * 格式化数值字符串（或数字），全程不经过 JS 浮点运算。
 *
 * - `null`、`undefined` 与空字符串返回 `emptyText`（默认 `'—'`），绝不转为 `'0'`。
 * - 支持超大整数、高精度小数、负数与千分位分组；指定 `digits` 时执行精确半入舍入。
 * - 若入参为非数字文本则原样返回，避免吞掉后端返回内容。
 */
export function formatNumberString(
  raw: string | number | null | undefined,
  options: FormatNumberOptions = {},
): string {
  const { digits, grouping = true, emptyText = '—' } = options
  if (raw === null || raw === undefined) return emptyText
  if (typeof raw === 'number') {
    if (!Number.isFinite(raw)) return emptyText
  }

  const text = String(raw).trim()
  if (!text) return emptyText

  const parsed = parseDecimalString(text)
  if (!parsed) return text

  let { intPart, fracPart } = parsed
  if (digits !== undefined && digits !== null) {
    const rounded = roundDecimalParts(intPart, fracPart, digits)
    intPart = rounded.intPart
    fracPart = rounded.fracPart
  }

  // 舍入后全零时去掉负号，避免显示 "-0.00"
  const isZero = /^0+$/.test(intPart) && (fracPart === '' || /^0+$/.test(fracPart))
  const sign = parsed.negative && !isZero ? '-' : ''
  const formattedInt = grouping ? addThousandSeparators(intPart) : intPart
  return fracPart ? `${sign}${formattedInt}.${fracPart}` : `${sign}${formattedInt}`
}

/** 将货币代码转为常见展示符号（未知货币保留代码并加空格）。 */
export function currencySymbol(unit?: string | null): string {
  if (!unit) return ''
  const upper = unit.trim().toUpperCase()
  return CURRENCY_SYMBOLS[upper] ?? `${upper} `
}

/** 将带负号的格式化数值与前缀/后缀组合，确保负号位于货币前缀之前（如 `-¥70.00`）。 */
function attachAffixes(formattedNumber: string, prefix: string, suffix: string): string {
  if (formattedNumber.startsWith('-') && prefix) {
    return `-${prefix}${formattedNumber.slice(1)}${suffix}`
  }
  return `${prefix}${formattedNumber}${suffix}`
}

/** 将 ISO 日期时间字符串格式化为易读的本地表示，保留原日期时间字面值不漂移时区。 */
export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const text = iso.trim()
  const matched = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::(\d{2}))?/.exec(text)
  if (!matched) return text
  return matched[3] ? `${matched[1]} ${matched[2]}:${matched[3]}` : `${matched[1]} ${matched[2]}`
}

/** 提取 ISO 字符串的日期部分（`YYYY-MM-DD`）。 */
export function formatDateOnly(iso: string | null | undefined): string {
  if (!iso) return '—'
  const text = iso.trim()
  const matched = /^(\d{4}-\d{2}-\d{2})/.exec(text)
  return matched?.[1] ?? text
}

/** 将半开时间区间 `[from, to)` 格式化为中文展示文案。 */
export function formatWindow(window: PlanDataWindow | null | undefined): string {
  if (!window) return ''
  const from = formatDateOnly(window.from)
  const to = formatDateOnly(window.to)
  return `${from} 至 ${to}`
}

/**
 * 按列元信息格式化任意单元格值。
 *
 * - 空值（`null`、`undefined`、`''`）一律返回占位符 `'—'`，绝不转为 `'0'`。
 * - `decimal` / `integer` 列经由 `formatNumberString` 精确格式化；若传入 `prefix` 则优先使用
 *   外显前缀，避免与列自带货币单位重复叠加。
 */
export function formatCell(
  value: CellValue | undefined,
  column?: Pick<PlanDataColumn, 'type' | 'digits' | 'unit'> | null,
  options: FormatCellOptions = {},
): string {
  const { prefix, suffix, includeUnit = true, emptyText = '—' } = options
  if (value === null || value === undefined || value === '') return emptyText

  const resolvedPrefix = prefix ?? (includeUnit && column?.unit ? currencySymbol(column.unit) : '')
  const resolvedSuffix = suffix ?? ''

  switch (column?.type) {
    case 'decimal': {
      const formatted = formatNumberString(typeof value === 'boolean' ? String(value) : value, {
        digits: column.digits,
        emptyText,
      })
      if (formatted === emptyText) return emptyText
      return attachAffixes(formatted, resolvedPrefix, resolvedSuffix)
    }
    case 'integer': {
      const formatted = formatNumberString(typeof value === 'boolean' ? String(value) : value, {
        digits: column.digits ?? 0,
        emptyText,
      })
      if (formatted === emptyText) return emptyText
      return attachAffixes(formatted, resolvedPrefix, resolvedSuffix)
    }
    case 'boolean': {
      if (value === true || value === 'true') return '是'
      if (value === false || value === 'false') return '否'
      return String(value)
    }
    case 'date':
      return formatDateOnly(String(value))
    case 'datetime':
      return formatDateTime(String(value))
    case 'period':
    case 'text':
    default: {
      if (typeof value === 'number') {
        const formatted = formatNumberString(value, { emptyText })
        return attachAffixes(formatted, resolvedPrefix, resolvedSuffix)
      }
      return `${resolvedPrefix}${String(value)}${resolvedSuffix}`
    }
  }
}

/** 判断列是否为数值类型（用于表格右对齐与等宽数字样式）。 */
export function isNumericColumn(column?: Pick<PlanDataColumn, 'type'> | null): boolean {
  return column?.type === 'decimal' || column?.type === 'integer'
}

/** 判断列是否为金额类数值列（用于表格 `amount_bold` 加粗样式）。 */
export function isAmountColumn(column?: Pick<PlanDataColumn, 'type' | 'unit'> | null): boolean {
  return column?.type === 'decimal' && (Boolean(column.unit) || column.unit === undefined)
}

/**
 * 仅供图表坐标系绘图使用的数值转换（ECharts 几何位置必须使用数字）。
 * 界面展示的标签与悬停提示始终取原始字符串经 `formatCell` 渲染，不复用此处浮点结果。
 */
export function toChartNumber(value: CellValue | undefined): number | null {
  if (value === null || value === undefined || value === '') return null
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  if (typeof value === 'boolean') return null
  const num = Number(value)
  return Number.isFinite(num) ? num : null
}

/** 按 `columns` 顺序将接口返回的行数组映射为 `{ [ou_id]: value }` 记录。 */
export function rowToRecord(row: readonly CellValue[], columns: readonly PlanDataColumn[]): RowRecord {
  const record: RowRecord = {}
  for (let i = 0; i < columns.length; i += 1) {
    const col = columns[i]
    if (col) {
      record[col.id] = row[i] ?? null
    }
  }
  return record
}

/** 格式化时间为本地可读文本。 */
export function formatExecutionTime(value: string | null): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}
