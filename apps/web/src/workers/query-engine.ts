/** 浏览器端查询引擎：在内存中完成过滤、分组聚合、中文排序、分页及下拉选项缓存。 */
import type {
  FieldMeta,
  FilterSpec,
  ReportSpec,
  ReportSummary,
  ScalarValue,
  SortSpec,
} from '@/types/spec'
import { passesCondition } from '@/utils/format'

/** 单次查询请求参数。 */
export interface QueryPayload {
  /** 合并后的过滤条件列表（含固定过滤与搜索栏条件）。 */
  filters: FilterSpec[]
  /** 排序规则列表（优先级按数组顺序）。 */
  sort: SortSpec[]
  /** 当前页码（从 1 开始）。 */
  page: number
  /** 每页条数。 */
  size: number
  /** 需要懒加载去重选项的下拉字段名列表。 */
  dropdowns: string[]
  /** 报表配置；缺省或为 null 时执行明细查询。 */
  report?: ReportSpec | null
}

/** 单次查询输出结果。 */
export interface QueryResult {
  /** 报表模式下的全表汇总与图表预览数据；明细模式为 null。 */
  summary: ReportSummary | null
  /** 过滤（或分组）后的总条数。 */
  total: number
  /** 当前页的数据行切片。 */
  rows: Array<Array<ScalarValue | null>>
  /** 本次请求的下拉字段及其去重候选项元组列表。 */
  options: Array<[string, ScalarValue[]]>
}

/** 单个统计指标的增量累加状态。 */
interface MetricAccumulator {
  /** 已计入的有效样本数（count 统计所有行，其余跳过空值）。 */
  n: number
  /** 数值累加和，用于 sum / avg。 */
  sum: number
  /** 最小值累积。 */
  min: number
  /** 最大值累积。 */
  max: number
  /** 去重集合，仅在 distinct 指标下初始化。 */
  unique: Set<ScalarValue> | null
}

/**
 * 按报表维度对过滤后的明细行执行一次扫描分组聚合，并同步计算全表汇总指标。
 * 日期维度会按 `report.period` 截取前缀（年 4 位 / 月 7 位 / 日 10 位）。
 */
function aggregate(
  report: ReportSpec,
  rows: Array<Array<ScalarValue | null>>,
  fields: FieldMeta[],
  index: Map<string, number>,
) {
  const dimensions = report.groupBy.map((n) => index.get(n)!)
  const measures = report.metrics.map((m) => ({
    ...m,
    i: m.field ? index.get(m.field) : undefined,
  }))
  const groups = new Map<string, { keys: Array<ScalarValue | null>; state: MetricAccumulator[] }>()

  const create = (): MetricAccumulator[] =>
    measures.map((m) => ({
      n: 0,
      sum: 0,
      min: Infinity,
      max: -Infinity,
      unique: m.op === 'distinct' ? new Set<ScalarValue>() : null,
    }))

  const update = (state: MetricAccumulator[], row: Array<ScalarValue | null>) => {
    measures.forEach(({ op, i }, j) => {
      const s = state[j]
      if (op === 'count') {
        s.n++
        return
      }
      if (i == null) return
      const v = row[i]
      if (v == null) return
      if (s.unique) {
        s.unique.add(v)
        return
      }
      const num = Number(v)
      s.n++
      s.sum += num
      s.min = Math.min(s.min, num)
      s.max = Math.max(s.max, num)
    })
  }

  const finish = (state: MetricAccumulator[]): Array<number | null> =>
    measures.map(({ op }, i) => {
      const s = state[i]
      if (op === 'count') return s.n
      if (op === 'distinct') return s.unique ? s.unique.size : 0
      if (!s.n) return null
      if (op === 'avg') return s.sum / s.n
      if (op === 'sum') return s.sum
      if (op === 'min') return s.min
      return s.max
    })

  const periodLen = { year: 4, month: 7, day: 10 }[report.period]
  const all = create()
  for (const row of rows) {
    const keys = dimensions.map((i) => {
      const val = row[i]
      if (fields[i].type === 'date' && typeof val === 'string') {
        return val.slice(0, periodLen)
      }
      return val
    })
    const key = JSON.stringify(keys)
    let bucket = groups.get(key)
    if (!bucket) {
      bucket = { keys, state: create() }
      groups.set(key, bucket)
    }
    update(bucket.state, row)
    update(all, row)
  }

  return {
    totals: finish(all),
    data: Array.from(groups.values(), (g) => [...g.keys, ...finish(g.state)]),
  }
}

/**
 * 为指定工作表创建带结果缓存的查询函数。
 * 翻页时只要 `filters` / `sort` / `report` 未变，直接复用上次过滤聚合与排序结果。
 * @param fields 列元数据列表。
 * @param rows 解析后的全量二维行数据。
 * @returns 可重复调用的查询执行函数。
 */
export function createEngine(fields: FieldMeta[], rows: Array<Array<ScalarValue | null>>) {
  const index = new Map(fields.map((f, i) => [f.name, i]))
  const choices = new Map<number, ScalarValue[]>()
  let cached = ''
  let hits: Array<Array<ScalarValue | null>> = []
  let summary: ReportSummary | null = null
  const compare = new Intl.Collator('zh-CN', { numeric: false }).compare

  return ({ filters, sort, page, size, dropdowns, report }: QueryPayload): QueryResult => {
    const key = JSON.stringify([filters, sort, report ?? null])
    if (key !== cached) {
      const tests = filters.map((f) => ({ ...f, i: index.get(f.field) }))
      hits = rows.filter((row) => tests.every((t) => t.i != null && passesCondition(row[t.i], t)))
      let output = index
      summary = null
      if (report) {
        const { totals, data } = aggregate(report, hits, fields, index)
        summary = { totals, count: hits.length, preview: [] }
        hits = data
        // 报表模式下排序字段索引切换为分组维度 + 指标 label 拼接后的列位置
        output = new Map(
          [...report.groupBy, ...report.metrics.map((m) => m.label)].map((k, i) => [k, i]),
        )
      }
      const order = sort
        .map((s) => [output.get(s.field), s.direction === 'desc' ? -1 : 1] as const)
        .filter((pair): pair is readonly [number, 1 | -1] => pair[0] != null)
      if (order.length) {
        hits.sort((a, b) => {
          for (const [i, d] of order) {
            const x = a[i]
            const y = b[i]
            if (x === y) continue
            // 空值始终排到末尾，不受升降序方向影响
            if (x == null || y == null) return x == null ? 1 : -1
            const diff =
              typeof x === 'string' && typeof y === 'string' ? compare(x, y) : Number(x) - Number(y)
            if (diff) return d * diff
          }
          return 0
        })
      }
      // 图表仅取排序后的前 12 组，避免过多类别导致视觉拥挤
      if (summary) summary.preview = hits.slice(0, 12)
      cached = key
    }

    const options: Array<[string, ScalarValue[]]> = dropdowns.map((name) => {
      const i = index.get(name)
      if (i == null) return [name, []]
      if (!choices.has(i)) {
        choices.set(i, [
          ...new Set(rows.map((r) => r[i]).filter((v): v is ScalarValue => v != null)),
        ])
      }
      return [name, choices.get(i)!]
    })

    return {
      summary,
      total: hits.length,
      rows: hits.slice((page - 1) * size, page * size),
      options,
    }
  }
}
