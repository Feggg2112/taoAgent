/**
 * 表格解析与查询 Web Worker，避免大文件解析和聚合阻塞主线程 UI。
 * 接收消息：`open`（打开 xlsx/csv/示例）、`sheet`（切换工作表）、`query`（执行内存查询）。
 * 发送消息：`sheets`、`ready`、`result`、`error`。
 */
import type { FieldMeta, ScalarValue } from '@/types/spec'
import XLSX from '../vendor/xlsx.full.min.cjs'
import { createEngine, type QueryPayload, type QueryResult } from './query-engine'

let book: any = null
let queryFn: ((payload: QueryPayload) => QueryResult) | null = null

/** 将两位数字补零为 `01`-`12` / `01`-`31`。 */
const pad = (n: number) => String(n).padStart(2, '0')

/** 在 Worker 内生成 126 条内置销售订单示例 `.xlsx` 二进制缓冲区。 */
function buildSampleWorkbook(): ArrayBuffer {
  const data: Array<Array<string | number>> = [
    ['客户名称', '订单编号', '销售金额', '订单状态', '创建日期', '所属区域'],
  ]
  const prefixes = ['云帆科技', '远山设计', '星海商贸', '青禾实业', '晨光电子', '风禾文化']
  const statuses = ['已完成', '待付款', '已完成', '已取消']
  const regions = ['华北', '华东', '华南']
  for (let i = 1; i <= 126; i++) {
    data.push([
      `${prefixes[i % 6]} ${String(i).padStart(3, '0')}`,
      String(i).padStart(6, '0'),
      ((i * 136737) % 3400000) / 100,
      statuses[i % 4],
      `2026-${pad(1 + (i % 12))}-${pad(1 + (i % 28))}`,
      regions[i % 3],
    ])
  }
  const wb = XLSX.utils.book_new()
  XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(data), 'A')
  return XLSX.write(wb, { type: 'array', bookType: 'xlsx' })
}

/** 按 UTF-8 → GBK 顺序严格解码 CSV 字节流，并交由 SheetJS 以纯文本模式读取。 */
function parseCsvWorkbook(buffer: ArrayBuffer) {
  let text: string
  try {
    text = new TextDecoder('utf-8', { fatal: true }).decode(buffer)
  } catch {
    try {
      text = new TextDecoder('gbk', { fatal: true }).decode(buffer)
    } catch {
      throw new Error('CSV 编码无法识别，请另存为 UTF-8 或 GBK')
    }
  }
  if (!text.trim()) throw new Error('CSV 文件为空')
  // 拦截含 NUL 字节的伪 CSV / 二进制文件
  if (text.includes('\0')) throw new Error('请使用 UTF-8 或 GBK 编码的 CSV')
  // raw: true 保留原始文本，由 parseSheet 统一做数值/布尔/编码列推断
  return XLSX.read(text, { type: 'string', raw: true, FS: ',', sheets: 0 })
}

/** 解析指定工作表、推断列类型与枚举提示，并构建对应内存查询引擎。 */
function parseSheet(sheet: string, csv = false) {
  queryFn = null
  const ws = book.Sheets[sheet]
  if (!ws?.['!ref']) throw new Error('工作表为空，请切换工作表')
  const range = XLSX.utils.decode_range(ws['!ref'])
  // 限制最大解析单元格范围，防止空样式区域撑爆浏览器内存
  if ((range.e.r - range.s.r + 1) * (range.e.c - range.s.c + 1) > 5_000_000) {
    throw new Error('工作表范围超过 300 万个单元格，请裁剪空白区域')
  }
  const cell = (r: number, c: number) => ws[XLSX.utils.encode_cell({ r, c })]
  const names: string[] = []
  for (let c = range.s.c; c <= range.e.c; c++) {
    const name = String(cell(range.s.r, c)?.v ?? '').trim()
    if (!name || names.includes(name)) {
      throw new Error(`表头为空或重复，请检查第 ${c + 1} 列`)
    }
    names.push(name)
  }

  let missing = 0
  const rows: Array<Array<ScalarValue | null>> = []
  // 编号/单号/电话/ID 类列强制保留字符串形态，防止丢失前导零或被当作数值聚合
  const codes = names.map((n) => /编号|编码|单号|代码|电话|^id$/i.test(n))

  for (let r = range.s.r + 1; r <= range.e.r; r++) {
    const row: Array<ScalarValue | null> = names.map((_n, i) => {
      const c = cell(r, i + range.s.c)
      if (c?.f && (c.v == null || c.t === 'z')) missing++
      if (c?.t === 'e') missing++
      if (c?.v == null || c.t === 'e' || c.v === '') return null
      if (codes[i] || (c.t === 'n' && /^0\d/.test(c.w || ''))) return String(c.w ?? c.v)
      // 将 Excel 日期序列号统一转换为 YYYY-MM-DD（兼容 1904 日期系统）
      if (c.t === 'n' && XLSX.SSF.is_date(c.z || '')) {
        const d = XLSX.SSF.parse_date_code(c.v, {
          date1904: Boolean(book.Workbook?.WBProps?.date1904),
        })
        if (d) return `${d.y}-${pad(d.m)}-${pad(d.d)}`
      }
      return c.v as ScalarValue
    })
    if (row.some((v) => v !== null)) rows.push(row)
  }

  if (!rows.length) {
    throw new Error(
      missing ? '公式缺少缓存值或单元格错误，请在 Excel 中重算并保存' : '工作表无数据行',
    )
  }

  const fields: FieldMeta[] = names.map((name, i) => {
    let values = rows.map((r) => r[i]).filter((v): v is ScalarValue => v !== null)
    // CSV 所有列初始为文本，仅在全列均为合法数值（<=15位有效数字防止精度丢失）或布尔时转型
    if (csv && !codes[i] && values.length) {
      const numeric = values.every(
        (v) =>
          /^[+-]?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(String(v)) &&
          String(v).replace(/\D/g, '').length <= 15 &&
          Number.isFinite(Number(v)),
      )
      const convert: ((v: ScalarValue) => ScalarValue) | null = numeric
        ? (v: ScalarValue) => Number(v)
        : values.every((v) => /^(true|false)$/i.test(String(v)))
          ? (v: ScalarValue) => /^true$/i.test(String(v))
          : null
      if (convert) {
        for (const row of rows) {
          if (row[i] != null) row[i] = convert(row[i]!)
        }
        values = values.map(convert)
      }
    }

    let type: FieldMeta['type'] = 'string'
    if (values.length && !codes[i]) {
      if (values.every((v) => typeof v === 'number')) type = 'number'
      else if (values.every((v) => typeof v === 'boolean')) type = 'boolean'
      else if (
        values.every(
          (v) =>
            typeof v === 'string' && /^\d{4}-\d\d-\d\d$/.test(v) && Number.isFinite(Date.parse(v)),
        )
      ) {
        type = 'date'
      }
    }
    if (type === 'string') {
      for (const row of rows) {
        if (row[i] != null) row[i] = String(row[i])
      }
    }
    const uniqueCount = new Set(values).size
    return {
      name,
      type,
      enumHint: uniqueCount > 0 && uniqueCount <= 20 && uniqueCount < values.length,
    }
  })

  queryFn = createEngine(fields, rows)
  self.postMessage({ kind: 'ready', sheet, fields, count: rows.length, missing })
}

self.onmessage = ({ data: d }: MessageEvent) => {
  try {
    if (d.kind === 'open') {
      book = d.csv
        ? parseCsvWorkbook(d.buffer)
        : XLSX.read(d.sample ? buildSampleWorkbook() : d.buffer, {
            type: 'array',
            cellNF: true,
            sheetStubs: true,
          })
      // 过滤掉 Excel 中的隐藏工作表
      const sheets = (book.SheetNames as string[]).filter(
        (_n, i) => !book.Workbook?.Sheets?.[i]?.Hidden,
      )
      if (!sheets.length) throw new Error('没有可见工作表')
      self.postMessage({ kind: 'sheets', sheets })
      parseSheet(sheets[0], Boolean(d.csv))
    } else if (d.kind === 'sheet') {
      parseSheet(d.sheet)
    } else if (queryFn) {
      self.postMessage({ kind: 'result', id: d.id, ...queryFn(d) })
    }
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : '无法解析，请检查工作簿'
    self.postMessage({ kind: 'error', message })
  }
}
