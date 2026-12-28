/** 数值字符串精确格式化与单元格格式化单元测试。 */
import { describe, expect, it } from 'vitest'
import {
  formatCell,
  formatDateOnly,
  formatDateTime,
  formatNumberString,
  formatWindow,
  rowToRecord,
  toChartNumber,
} from '@/renderer/format'

describe('formatNumberString 纯字符串十进制格式化', () => {
  it('空值、undefined 与空串返回占位符，绝不转为 0', () => {
    expect(formatNumberString(null)).toBe('—')
    expect(formatNumberString(undefined)).toBe('—')
    expect(formatNumberString('')).toBe('—')
    expect(formatNumberString('   ')).toBe('—')
    expect(formatNumberString(Number.NaN)).toBe('—')
    expect(formatNumberString(Number.POSITIVE_INFINITY)).toBe('—')
    expect(formatNumberString(null, { digits: 2 })).toBe('—')
  })

  it('超大整数与高精度小数不经 JS 浮点转换、不丢失末位精度', () => {
    expect(formatNumberString('123456789012345678901234.5678')).toBe(
      '123,456,789,012,345,678,901,234.5678',
    )
    expect(formatNumberString('99999999999999999999.995', { digits: 2 })).toBe(
      '100,000,000,000,000,000,000.00',
    )
    expect(formatNumberString('9007199254740993')).toBe('9,007,199,254,740,993')
  })

  it('支持小数位数补零、精确半入舍入、负零归一与科学计数法字符串', () => {
    expect(formatNumberString('70', { digits: 2 })).toBe('70.00')
    expect(formatNumberString('0.145', { digits: 2 })).toBe('0.15')
    expect(formatNumberString('999.996', { digits: 2 })).toBe('1,000.00')
    expect(formatNumberString('-0.004', { digits: 2 })).toBe('0.00')
    expect(formatNumberString('-12345.6', { digits: 2 })).toBe('-12,345.60')
    expect(formatNumberString('0', { digits: 2 })).toBe('0.00')
    expect(formatNumberString('1.5e-4')).toBe('0.00015')
    expect(formatNumberString('2.5e+6', { digits: 0 })).toBe('2,500,000')
    expect(formatNumberString('1234567.89', { grouping: false })).toBe('1234567.89')
  })

  it('非数字字符串原样返回', () => {
    expect(formatNumberString('N/A')).toBe('N/A')
  })
})

describe('formatCell 与日期/记录辅助', () => {
  it('按列类型格式化金额、整数、布尔、日期、日期时间、周期与文本', () => {
    expect(formatCell('512800.00', { type: 'decimal', unit: 'CNY', digits: 2 })).toBe('¥512,800.00')
    expect(formatCell('-70.00', { type: 'decimal', unit: 'CNY', digits: 2 })).toBe('-¥70.00')
    // 传入外显前缀时不与列货币单位重复叠加
    expect(
      formatCell('70.00', { type: 'decimal', unit: 'CNY', digits: 2 }, { prefix: '¥', suffix: '元' }),
    ).toBe('¥70.00元')
    expect(
      formatCell('-70.00', { type: 'decimal', unit: 'CNY', digits: 2 }, { prefix: '¥' }),
    ).toBe('-¥70.00')
    expect(formatCell(4630, { type: 'integer' })).toBe('4,630')
    expect(formatCell(true, { type: 'boolean' })).toBe('是')
    expect(formatCell(false, { type: 'boolean' })).toBe('否')
    expect(formatCell('2026-12-26T12:00:03+08:00', { type: 'date' })).toBe('2026-12-26')
    expect(formatCell('2026-12-26T12:00:03+08:00', { type: 'datetime' })).toBe('2026-12-26 12:00:03')
    expect(formatCell('2026-12', { type: 'period' })).toBe('2026-12')
    expect(formatCell('华东', { type: 'text' })).toBe('华东')
  })

  it('空单元格一律返回占位符而非 0', () => {
    expect(formatCell(null, { type: 'decimal', unit: 'CNY', digits: 2 })).toBe('—')
    expect(formatCell(undefined, { type: 'integer' })).toBe('—')
    expect(formatCell('', { type: 'text' })).toBe('—')
  })

  it('正确格式化日期、区间、图表数值与行记录映射', () => {
    expect(formatDateOnly('2026-12-20T21:46:00')).toBe('2026-12-20')
    expect(formatDateTime('2026-12-20T21:46:00')).toBe('2026-12-20 21:46:00')
    expect(formatWindow({ from: '2026-12-01T00:00:00', to: '2027-01-01T00:00:00' })).toBe(
      '2026-12-01 至 2027-01-01',
    )
    expect(toChartNumber('70.50')).toBe(70.5)
    expect(toChartNumber(null)).toBeNull()
    expect(
      rowToRecord(['甲', '70.00'], [
        { id: 'ou_region', type: 'text', label: '区域' },
        { id: 'ou_net', type: 'decimal', label: '实收' },
      ]),
    ).toEqual({ ou_region: '甲', ou_net: '70.00' })
  })
})
