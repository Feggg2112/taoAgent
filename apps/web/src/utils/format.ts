/** 条件匹配、单元格格式化与样式计算公共工具。 */
import type { ColumnSpec, FilterOp, ScalarValue, StyleSpec } from '@/types/spec'

/**
 * 判断单元格值是否满足单条比较规则（过滤与条件标签共用）。
 * @param value 单元格原始标量值；空值一律返回 false。
 * @param rule 含运算符与目标值的规则对象。
 * @returns 命中返回 true。
 */
export function passesCondition(
  value: ScalarValue | null | undefined,
  rule: { op: FilterOp; value: ScalarValue },
): boolean {
  if (value == null) return false
  // 将字符串形式的目标值按单元格实际类型对齐后再比较
  let target: ScalarValue = rule.value
  if (typeof value === 'number') target = Number(target)
  if (typeof value === 'boolean') target = target === true || target === 'true'
  switch (rule.op) {
    case 'contains':
      return String(value).toLowerCase().includes(String(target).toLowerCase())
    case 'eq':
      return value === target
    case 'ne':
      return value !== target
    case 'gt':
      return value > target
    case 'gte':
      return value >= target
    case 'lt':
      return value < target
    case 'lte':
      return value <= target
  }
}

/**
 * 按列配置格式化单元格显示文本（支持布尔中文化、货币/千分位/小数位与 ISO 日期格式）。
 * @param value 单元格值；空值渲染为占位符 `—`。
 * @param col 列展示格式配置。
 * @returns 格式化后的显示字符串。
 */
export function formatCellValue(
  value: ScalarValue | null | undefined,
  col: Pick<ColumnSpec, 'decimals' | 'thousands' | 'currency' | 'dateFormat'>,
): string {
  if (value == null) return '—'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'number' && (col.decimals != null || col.thousands || col.currency)) {
    return (
      (col.currency || '') +
      value.toLocaleString('zh-CN', {
        useGrouping: Boolean(col.thousands),
        minimumFractionDigits: col.decimals ?? 0,
        maximumFractionDigits: col.decimals ?? 15,
      })
    )
  }
  if (
    typeof value === 'string' &&
    col.dateFormat &&
    col.dateFormat !== 'YYYY-MM-DD' &&
    /^\d{4}-\d\d-\d\d$/.test(value)
  ) {
    const [y, m, d] = value.split('-')
    return col.dateFormat.replace('YYYY', y).replace('MM', m).replace('DD', d)
  }
  return String(value)
}

/**
 * 解析表格行高 CSS 值：自定义 `rowHeight` 优先于 `density` 预设。
 */
export function resolveRowHeight(style: StyleSpec): string {
  const presets = { compact: 32, normal: 42, loose: 54 } as const
  const height = style.rowHeight || (style.density ? presets[style.density] : 42) || 42
  return `${height}px`
}

/**
 * 根据自定义表头背景色的绿色通道近似判断亮度，返回高对比度文字色 CSS 变量。
 */
export function resolveHeaderTextColor(headerColor?: string | null): string {
  if (!headerColor) return ''
  const green = Number.parseInt(headerColor.slice(3, 5), 16)
  return green > 145 ? 'var(--as-head-contrast-dark)' : 'var(--as-head-contrast-light)'
}

/** 比较运算符对应的中文/符号标签，用于固定过滤提示条。 */
export const OP_LABELS: Record<FilterOp, string> = {
  eq: '=',
  ne: '≠',
  gt: '>',
  gte: '≥',
  lt: '<',
  lte: '≤',
  contains: '包含',
}

/** 字段类型在字段列表中的单字符图标标记。 */
export const FIELD_TYPE_MARKS = {
  number: '#',
  date: '日',
  boolean: '✓',
  string: 'T',
} as const

/** 字段类型对应的中文名称（用于无障碍提示与悬停标题）。 */
export const FIELD_TYPE_TITLES = {
  number: '数值',
  date: '日期',
  boolean: '布尔值',
  string: '文本',
} as const
