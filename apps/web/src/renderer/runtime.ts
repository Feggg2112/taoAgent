/**
 * 看板动态渲染器运行时上下文（Runtime Context）：
 * - 将筛选草稿、生效过滤、查询触发计数与持久化 `DashboardSchema` 严格隔离；
 * - 统一管理全页联动、重置保留固定过滤、去重选项缓存与数据集/字段绑定诊断；
 * - 通过 `DashboardDataAdapter` 抽象无缝切换后端 `/api/datasets/{id}/query` 或内存示例数据。
 */
import type { ComputedRef, InjectionKey, Ref } from 'vue'
import { httpClient } from '@/api/client'
import type {
  DashboardDataAdapter,
  DashboardNode,
  DashboardSchema,
  DatasetDescriptor,
  DatasetQueryPayload,
  DatasetQueryResponse,
  FilterCondition,
  ProtocolIssue,
  RendererMode,
} from '@/protocol'

/** 渲染器注入上下文契约。 */
export interface DashboardRuntimeContext {
  /** 当前运行模式：设计态 / 预览态 / 正式展示态 / 只读分享态。 */
  mode: Ref<RendererMode>
  /** 当前已通过结构解析的看板协议。 */
  schema: Ref<DashboardSchema>
  /** 当前激活页签 ID。 */
  activePageId: Ref<string>
  /** 设计态下当前选中的节点 ID。 */
  selectedNodeId: Ref<string | null>
  /** 每次「查询」或「重置」提交时递增，驱动同页数据组件刷新。 */
  queryEpoch: Ref<number>
  /** 每次点击「重置」时递增，通知所有筛选组件清空本地输入控件。 */
  resetEpoch: Ref<number>
  /** 当前数据查询适配器（后端 API 或内存示例）。 */
  dataAdapter: Ref<DashboardDataAdapter>
  /** 协议复验产出的按节点分组问题表，用于渲染降级提示。 */
  issuesByNode: ComputedRef<Map<string, ProtocolIssue[]>>
  /** 更新指定筛选节点暂存的过滤条件（可选择立即提交查询）。 */
  setNodeFilters: (sourceNodeId: string, conditions: FilterCondition[], immediate?: boolean) => void
  /** 将所有暂存筛选条件生效并触发全页数据刷新。 */
  commitQuery: () => void
  /** 清空所有用户筛选输入，保留看板级与组件级固定过滤并刷新数据。 */
  resetFilters: () => void
  /** 执行受控切页动作（仅切换到已存在的页签）。 */
  switchPage: (targetPageId: string) => void
  /** 计算目标数据组件本次查询的完整有效过滤条件（含固定过滤与联动筛选）。 */
  getEffectiveFilters: (
    node: DashboardNode,
    nodeFixedFilters?: FilterCondition[],
  ) => FilterCondition[]
  /** 解析目标节点实际绑定的数据集 ID（优先节点覆盖，其次看板默认）。 */
  resolveDatasetId: (node: DashboardNode) => string | null
  /** 查询指定数据集元数据（用于前端展示与白名单检查）。 */
  getDatasetDescriptor: (datasetId: string | null) => DatasetDescriptor | undefined
  /** 带缓存读取数据集字段的去重选项列表。 */
  fetchDistinctOptions: (datasetId: string, field: string) => Promise<string[]>
  /** 在设计态选中某个组件节点。 */
  selectNode: (nodeId: string) => void
}

/** Vue provide / inject 键。 */
export const DASHBOARD_RUNTIME_KEY: InjectionKey<DashboardRuntimeContext> = Symbol(
  'agent-studio-dashboard-runtime',
)

/**
 * 创建对接 FastAPI 阶段二 `/api/datasets/{id}/query` 的生产级数据适配器。
 */
export function createApiDataAdapter(): DashboardDataAdapter {
  return {
    async query(datasetId: string, payload: DatasetQueryPayload): Promise<DatasetQueryResponse> {
      const { data } = await httpClient.post<DatasetQueryResponse>(
        `datasets/${encodeURIComponent(datasetId)}/query`,
        payload,
      )
      return data
    },
    async distinctValues(datasetId: string, field: string): Promise<string[]> {
      const { data } = await httpClient.post<DatasetQueryResponse>(
        `datasets/${encodeURIComponent(datasetId)}/query`,
        {
          groupBy: [field],
          metrics: [{ op: 'count', field: null, label: '_cnt' }],
          sort: [{ field, direction: 'asc' }],
          page: 1,
          pageSize: 100,
        },
      )
      return data.rows
        .map((row) => row[0])
        .filter(
          (v): v is string | number | boolean =>
            v !== null && v !== undefined && String(v).trim() !== '',
        )
        .map((v) => String(v))
    },
  }
}

/** 格式化数字或指标值（支持千分位、小数位与前后缀）。 */
export function formatMetricNumber(
  value: unknown,
  options?: { decimals?: number; prefix?: string; suffix?: string; thousands?: boolean },
): string {
  if (value === null || value === undefined || value === '') return '—'
  const num = Number(value)
  if (!Number.isFinite(num)) return String(value)
  const decimals = options?.decimals ?? 2
  const formatted =
    options?.thousands === false
      ? num.toFixed(decimals)
      : num.toLocaleString('zh-CN', {
          minimumFractionDigits: decimals,
          maximumFractionDigits: decimals,
        })
  return `${options?.prefix ?? ''}${formatted}${options?.suffix ?? ''}`
}
