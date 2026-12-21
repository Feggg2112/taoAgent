/**
 * 内置多页示例看板协议与合成销售订单数据适配器：
 * 覆盖全部 12 类平权组件、多页切换、固定过滤与全量统计口径，
 * 供阶段三渲染器独立验收及阶段四首次体验示例看板复用。
 */
import type {
  AggregateOp,
  DashboardDataAdapter,
  DashboardSchema,
  DatasetDescriptor,
  DatasetQueryPayload,
  DatasetQueryResponse,
  FilterCondition,
} from './types'

/** 内置示例数据集标识。 */
export const SAMPLE_DATASET_ID = 'sample-sales-2026'

/** 内置示例数据集元信息（含 8 个业务字段）。 */
export const SAMPLE_DATASET_DESCRIPTOR: DatasetDescriptor = {
  id: SAMPLE_DATASET_ID,
  name: '2026 销售订单示例集',
  isActive: true,
  allowedColumns: ['订单号', '月份', '下单日期', '地区', '渠道', '客户', '状态', '金额', '数量'],
  schema: [
    { name: '订单号', type: 'string', enumHint: false },
    { name: '月份', type: 'string', enumHint: true },
    { name: '下单日期', type: 'date', enumHint: false },
    { name: '地区', type: 'string', enumHint: true },
    { name: '渠道', type: 'string', enumHint: true },
    { name: '客户', type: 'string', enumHint: false },
    { name: '状态', type: 'string', enumHint: true },
    { name: '金额', type: 'number', enumHint: false },
    { name: '数量', type: 'number', enumHint: false },
  ],
}

interface SampleRow {
  订单号: string
  月份: string
  下单日期: string
  地区: string
  渠道: string
  客户: string
  状态: string
  金额: number
  数量: number
}

/** 确定性生成 96 条合成销售订单数据（覆盖 4 大区 × 6 月份 × 3 渠道）。 */
function buildSampleRows(): SampleRow[] {
  const regions = ['华东', '华南', '华北', '西部']
  const channels = ['企业直签', '伙伴分销', '线上自助']
  const statuses = ['已完成', '已完成', '已完成', '处理中', '已取消']
  const customers = [
    '星澜科技',
    '远景制造',
    '云起零售',
    '恒丰物流',
    '明达能源',
    '青禾医疗',
    '智汇金融',
    '领航汽车',
  ]
  const months = ['2026-01', '2026-02', '2026-03', '2026-04', '2026-05', '2026-06']
  const rows: SampleRow[] = []

  for (let i = 0; i < 96; i++) {
    const month = months[i % months.length]
    const region = regions[Math.floor(i / 6) % regions.length]
    const channel = channels[(i * 2 + Math.floor(i / 4)) % channels.length]
    const customer = customers[(i * 3 + 1) % customers.length]
    const status = statuses[i % statuses.length]
    const day = String((i % 26) + 1).padStart(2, '0')
    const baseAmount =
      region === '华东' ? 42000 : region === '华南' ? 34000 : region === '华北' ? 28000 : 19000
    const amount = Math.round((baseAmount + ((i * 3791) % 24000) + (i % 6) * 2800) * 100) / 100
    const qty = 4 + ((i * 5) % 28)
    rows.push({
      订单号: `SO2026${String(i + 1).padStart(4, '0')}`,
      月份: month,
      下单日期: `${month}-${day}`,
      地区: region,
      渠道: channel,
      客户: `${customer}${region}分部`,
      状态: status,
      金额: amount,
      数量: qty,
    })
  }
  return rows
}

const SAMPLE_ROWS = buildSampleRows()

function matchesFilter(row: Record<string, unknown>, flt: FilterCondition): boolean {
  const cell = row[flt.field]
  if (cell === null || cell === undefined) return false
  switch (flt.op) {
    case 'eq':
      return String(cell) === String(flt.value)
    case 'ne':
      return String(cell) !== String(flt.value)
    case 'contains':
      return String(cell).toLowerCase().includes(String(flt.value).toLowerCase())
    case 'gt':
      return typeof cell === 'number' && typeof flt.value === 'number'
        ? cell > flt.value
        : String(cell) > String(flt.value)
    case 'gte':
      return typeof cell === 'number' && typeof flt.value === 'number'
        ? cell >= flt.value
        : String(cell) >= String(flt.value)
    case 'lt':
      return typeof cell === 'number' && typeof flt.value === 'number'
        ? cell < flt.value
        : String(cell) < String(flt.value)
    case 'lte':
      return typeof cell === 'number' && typeof flt.value === 'number'
        ? cell <= flt.value
        : String(cell) <= String(flt.value)
  }
}

function computeAggregate(
  rows: Record<string, unknown>[],
  op: AggregateOp,
  field?: string | null,
): number {
  if (op === 'count') {
    if (!field) return rows.length
    return rows.filter((r) => r[field] !== null && r[field] !== undefined && r[field] !== '').length
  }
  if (!field) return 0
  if (op === 'distinct') {
    return new Set(rows.map((r) => String(r[field] ?? '')).filter(Boolean)).size
  }
  const nums = rows.map((r) => Number(r[field])).filter((v) => Number.isFinite(v))
  if (nums.length === 0) return 0
  if (op === 'sum') return nums.reduce((acc, v) => acc + v, 0)
  if (op === 'avg') return nums.reduce((acc, v) => acc + v, 0) / nums.length
  if (op === 'min') return Math.min(...nums)
  return Math.max(...nums)
}

/** 创建基于内存示例数据的查询适配器（完全遵循后端 `/api/datasets/{id}/query` 语义）。 */
export function createSampleDataAdapter(options?: {
  simulateError?: () => boolean
}): DashboardDataAdapter {
  return {
    async query(datasetId: string, payload: DatasetQueryPayload): Promise<DatasetQueryResponse> {
      if (options?.simulateError?.()) {
        throw new Error('模拟数据源连接超时，请检查连接后重试')
      }
      if (datasetId !== SAMPLE_DATASET_ID) {
        throw new Error(`找不到示例数据集：${datasetId}`)
      }

      const filters = payload.filters ?? []
      const filtered = (SAMPLE_ROWS as unknown as Record<string, unknown>[]).filter((row) =>
        filters.every((flt) => matchesFilter(row, flt)),
      )

      const page = Math.max(1, payload.page ?? 1)
      const pageSize = Math.max(1, Math.min(200, payload.pageSize ?? 20))

      // 分组聚合模式
      if (payload.metrics?.length) {
        const dims = payload.groupBy ?? []
        const metricLabels = payload.metrics.map((m) => m.label || `${m.op}_${m.field || 'rows'}`)
        const totals = payload.metrics.map((m) => computeAggregate(filtered, m.op, m.field))

        if (dims.length === 0) {
          return {
            columns: metricLabels,
            rows: [totals],
            total: 1,
            page: 1,
            pageSize,
            summary: { count: filtered.length, totals },
          }
        }

        const groups = new Map<string, Record<string, unknown>[]>()
        for (const row of filtered) {
          const key = dims.map((d) => String(row[d] ?? '')).join('\u0000')
          const list = groups.get(key)
          if (list) list.push(row)
          else groups.set(key, [row])
        }

        const outCols = [...dims, ...metricLabels]
        const records = Array.from(groups.values()).map((bucket) => {
          const dimVals = dims.map(
            (d) => (bucket[0]?.[d] ?? null) as string | number | boolean | null,
          )
          const aggVals = payload.metrics!.map((m) => computeAggregate(bucket, m.op, m.field))
          return [...dimVals, ...aggVals]
        })

        if (payload.sort?.length) {
          records.sort((a, b) => {
            for (const s of payload.sort!) {
              const idx = outCols.indexOf(s.field)
              if (idx < 0) continue
              const av = a[idx]
              const bv = b[idx]
              if (av === bv) continue
              const cmp =
                typeof av === 'number' && typeof bv === 'number'
                  ? av - bv
                  : String(av ?? '').localeCompare(String(bv ?? ''), 'zh-CN')
              if (cmp !== 0) return s.direction === 'desc' ? -cmp : cmp
            }
            return 0
          })
        }

        const start = (page - 1) * pageSize
        return {
          columns: outCols,
          rows: records.slice(start, start + pageSize),
          total: records.length,
          page,
          pageSize,
          summary: { count: filtered.length, totals },
        }
      }

      // 明细分页模式
      const selected = payload.columns?.length
        ? payload.columns
        : SAMPLE_DATASET_DESCRIPTOR.allowedColumns
      const sorted = [...filtered]
      if (payload.sort?.length) {
        sorted.sort((a, b) => {
          for (const s of payload.sort!) {
            const av = a[s.field]
            const bv = b[s.field]
            if (av === bv) continue
            const cmp =
              typeof av === 'number' && typeof bv === 'number'
                ? av - bv
                : String(av ?? '').localeCompare(String(bv ?? ''), 'zh-CN')
            if (cmp !== 0) return s.direction === 'desc' ? -cmp : cmp
          }
          return 0
        })
      }

      const start = (page - 1) * pageSize
      const pageRows = sorted
        .slice(start, start + pageSize)
        .map((row) => selected.map((col) => (row[col] ?? null) as string | number | boolean | null))
      return {
        columns: selected,
        rows: pageRows,
        total: sorted.length,
        page,
        pageSize,
        summary: null,
      }
    },

    async distinctValues(datasetId: string, field: string): Promise<string[]> {
      if (datasetId !== SAMPLE_DATASET_ID) return []
      const set = new Set<string>()
      for (const row of SAMPLE_ROWS as unknown as Record<string, unknown>[]) {
        const val = row[field]
        if (val !== null && val !== undefined && String(val).trim() !== '') {
          set.add(String(val))
        }
      }
      return Array.from(set).sort((a, b) => a.localeCompare(b, 'zh-CN'))
    },
  }
}

/** 覆盖全部 12 类平权组件与多页结构的完整示例看板协议（含固定过滤：仅统计非取消订单）。 */
export const SAMPLE_DASHBOARD_SCHEMA: DashboardSchema = {
  protocolVersion: '1.0',
  title: '2026 年度销售经营看板',
  defaultDatasetId: SAMPLE_DATASET_ID,
  fixedFilters: [{ field: '状态', op: 'ne', value: '已取消' }],
  pages: [
    {
      id: 'overview',
      name: '销售经营总览',
      columns: 12,
      nodes: [
        {
          id: 'n-heading',
          type: 'heading',
          title: '主标题',
          span: 9,
          props: {
            level: 'h1',
            text: '2026 年度销售经营看板',
            subtitle: '默认保留固定过滤（排除已取消订单），指标卡与图表按全量命中明细汇总',
            align: 'left',
          },
        },
        {
          id: 'n-switch-btn',
          type: 'action-button',
          title: '切页按钮',
          span: 3,
          props: {
            label: '查看渠道对比页',
            variant: 'outline',
            action: 'switchPage',
            targetPageId: 'channels',
          },
        },
        {
          id: 'n-filter-bar',
          type: 'filter-bar',
          title: '组合筛选栏',
          span: 12,
          props: {
            items: [
              {
                id: 'fb-region',
                field: '地区',
                label: '地区',
                control: 'select',
                placeholder: '全部地区',
              },
              {
                id: 'fb-month',
                field: '月份',
                label: '月份',
                control: 'select',
                placeholder: '全部月份',
              },
              {
                id: 'fb-customer',
                field: '客户',
                label: '客户关键词',
                control: 'input',
                operator: 'contains',
                placeholder: '输入客户名称',
              },
            ],
            showQueryButton: true,
            showResetButton: true,
            queryLabel: '查询',
            resetLabel: '重置',
          },
        },
        {
          id: 'n-kpi-sales',
          type: 'metric-card',
          title: '销售总额',
          span: 4,
          props: {
            op: 'sum',
            field: '金额',
            label: '销售总额',
            decimals: 2,
            prefix: '¥',
            trendText: '全量命中口径',
          },
        },
        {
          id: 'n-kpi-orders',
          type: 'metric-card',
          title: '有效订单数',
          span: 4,
          props: {
            op: 'count',
            field: null,
            label: '有效订单数',
            decimals: 0,
            suffix: ' 笔',
            trendText: '翻页不改变汇总',
          },
        },
        {
          id: 'n-kpi-avg',
          type: 'metric-card',
          title: '平均客单价',
          span: 4,
          props: {
            op: 'avg',
            field: '金额',
            label: '平均客单价',
            decimals: 2,
            prefix: '¥',
            trendText: '动态联动筛选',
          },
        },
        {
          id: 'n-line-trend',
          type: 'line-chart',
          title: '月度销售趋势',
          span: 8,
          props: {
            dimension: '月份',
            metric: { op: 'sum', field: '金额', label: '销售额', decimals: 2 },
            sortDirection: 'asc',
            limit: 12,
            smooth: true,
            area: true,
          },
        },
        {
          id: 'n-pie-region',
          type: 'pie-chart',
          title: '大区销售占比',
          span: 4,
          props: {
            dimension: '地区',
            metric: { op: 'sum', field: '金额', label: '销售额', decimals: 2 },
            donut: true,
            limit: 8,
          },
        },
        {
          id: 'n-table-orders',
          type: 'data-table',
          title: '订单明细列表',
          span: 12,
          props: {
            columns: [
              { field: '订单号', label: '订单号', align: 'left', width: 130 },
              { field: '下单日期', label: '下单日期', align: 'left', width: 120 },
              { field: '地区', label: '地区', align: 'center', width: 90 },
              { field: '渠道', label: '渠道', align: 'left', width: 110 },
              { field: '客户', label: '客户名称', align: 'left' },
              {
                field: '状态',
                label: '状态',
                align: 'center',
                width: 100,
                rules: [
                  { op: 'eq', value: '已完成', color: '#16a34a', badge: true },
                  { op: 'eq', value: '处理中', color: '#d97706', badge: true },
                ],
              },
              {
                field: '金额',
                label: '订单金额',
                align: 'right',
                decimals: 2,
                thousands: true,
                currency: '¥',
                bold: true,
              },
              { field: '数量', label: '件数', align: 'right', decimals: 0 },
            ],
            pageSize: 8,
            defaultSort: [{ field: '金额', direction: 'desc' }],
            striped: true,
            bordered: false,
          },
        },
      ],
    },
    {
      id: 'channels',
      name: '渠道对比与独立筛选',
      columns: 12,
      nodes: [
        {
          id: 'n-ch-heading',
          type: 'heading',
          title: '渠道页标题',
          span: 8,
          props: {
            level: 'h2',
            text: '渠道业绩拆解与独立筛选控件',
            subtitle: '演示分段切换、独立下拉、独立搜索框、柱状图与口径说明组件',
            align: 'left',
          },
        },
        {
          id: 'n-ch-note',
          type: 'text',
          title: '口径说明',
          span: 4,
          props: {
            content:
              '本页三个独立筛选器均实时联动下方柱状图，点击重置仅清除手动输入并保留全局固定过滤。',
            tone: 'accent',
          },
        },
        {
          id: 'n-ch-seg',
          type: 'segment-filter',
          title: '渠道分段',
          span: 5,
          props: {
            field: '渠道',
            label: '渠道',
            options: ['企业直签', '伙伴分销', '线上自助'],
            includeAll: true,
            allLabel: '全部渠道',
          },
        },
        {
          id: 'n-ch-select',
          type: 'select-filter',
          title: '地区筛选',
          span: 3,
          props: {
            field: '地区',
            label: '地区',
            placeholder: '全部地区',
            clearable: true,
          },
        },
        {
          id: 'n-ch-search',
          type: 'search-input',
          title: '客户搜索',
          span: 4,
          props: {
            field: '客户',
            label: '客户搜索',
            placeholder: '搜索客户关键词',
            operator: 'contains',
          },
        },
        {
          id: 'n-ch-bar',
          type: 'bar-chart',
          title: '渠道销售额对比',
          span: 8,
          props: {
            dimension: '渠道',
            metric: { op: 'sum', field: '金额', label: '销售额', decimals: 2 },
            sortDirection: 'desc',
            limit: 12,
            horizontal: false,
          },
        },
        {
          id: 'n-ch-qty-bar',
          type: 'bar-chart',
          title: '大区成交件数',
          span: 4,
          props: {
            dimension: '地区',
            metric: { op: 'sum', field: '数量', label: '件数', decimals: 0 },
            sortDirection: 'desc',
            limit: 12,
            horizontal: true,
          },
        },
      ],
    },
  ],
}
