/**
 * 看板渲染器公开契约与内部共享类型定义。
 *
 * 公开类型（`QueryContext`、`CaliberInfo`、`BoardRendererProps`）供看板运行页、
 * 草稿预览页与访客只读分享页统一消费；内部接口复用 OpenAPI 生成的契约类型。
 */

import { inject, type InjectionKey, type Ref } from 'vue'
import type { components } from '@/api/schema'
import type { Interaction, PageDoc, PanelDef, TimeWindow } from '@/protocol'
import type { UseInteractionReturn } from './useInteraction'

// ---------------------------------------------------------------- 公开导出契约

/** 取数上下文：区分草稿预览、已保存不可变版本与只读分享三种鉴权边界。 */
export type QueryContext =
  | { kind: 'draft'; boardId: string }
  | { kind: 'version'; versionId: string; bindingNo?: number | null }
  | { kind: 'share'; shareId: string; bindingNo?: number | null }

/** 供标题组件展开展示的口径说明摘要，兼容草稿解释与分享口径两种结构。 */
export interface CaliberInfo {
  /** 口径编号（草稿解释与执行依据使用该字段）。 */
  caliber_id?: string
  /** 口径编号（分析定义 `Caliber` 使用该字段）。 */
  id?: string
  /** 业务术语名称。 */
  term?: string
  /** 用户确认过的口径文字说明。 */
  statement?: string
  /** 逐项计算依据明细，含变更前后对比。 */
  lines?: Array<{ item: string; text: string; changed_from?: string | null }>
}

/** `BoardRenderer` 组件公开属性契约。 */
export interface BoardRendererProps {
  /** 编辑画布拥有独立的页签栏。 */
  editorPageId?: string
  /** 取数上下文（草稿 / 版本 / 分享）。 */
  context: QueryContext
  /** 页面定义文档（`tao.page/1.0`）。 */
  page: PageDoc
  /** 交互定义文档（`tao.interaction/1.0`）。 */
  interaction: Interaction
  /** 可选口径说明列表，供标题组件展开查看口径。 */
  calibers?: CaliberInfo[]
  /** 访客只读模式：不展示执行依据按钮与核对差异细节。 @default false */
  readonlyGuest?: boolean
  /** 整页级错误回调（如 `DATA_VERSION_CHANGED`、`SHARE_ENDED`、`SHARE_PAUSED`、`SHARE_DETACHED`）。 */
  onPageError?: (code: string) => void
}

// ---------------------------------------------------------------- 后端接口类型别名

/** 计划取数请求正文。 */
export type PlanDataRequest = components['schemas']['PlanDataRequest']
/** 计划取数响应正文。 */
export type PlanDataResponse = components['schemas']['PlanDataResponse']
/** 结果列元数据。 */
export type PlanDataColumn = components['schemas']['PlanDataColumn']
/** 时段数据覆盖信息。 */
export type PlanDataCoverage = components['schemas']['PlanDataCoverage']
/** 草稿预览非阻断提示项（孤儿行 / 空输入行）。 */
export type PlanDataNotice = components['schemas']['PlanDataNotice']
/** 数据来源元信息。 */
export type PlanDataSource = components['schemas']['PlanDataSource']
/** 解析后的查询时间区间。 */
export type PlanDataWindow = components['schemas']['PlanDataWindow']
/** 筛选候选值列表响应。 */
export type MembersResponse = components['schemas']['MembersResponse']
/** 单次执行依据详情。 */
export type ExecutionDetail = components['schemas']['ExecutionDetail']
/** 单项核对结论。 */
export type VerificationCheck = components['schemas']['VerificationCheck']
/** 单组核对差异明细。 */
export type VerificationDiff = components['schemas']['VerificationDiff']
/** 单个指标的基准与主查询对比值。 */
export type VerificationDiffValue = components['schemas']['VerificationDiffValue']
/** 执行依据中的口径摘要。 */
export type ExecutionCaliber = components['schemas']['ExecutionCaliber']
/** 执行依据中的参与字段。 */
export type ExecutionField = components['schemas']['ExecutionField']

// ---------------------------------------------------------------- 内部协作类型

/** 接口返回的单个单元格原始值（金额等十进制数以字符串到达）。 */
export type CellValue = string | number | boolean | null

/** 页面筛选参数合法取值。 */
export type ParamValue = TimeWindow | string[] | string | null

/** 解析后的计划参数键值表。 */
export type ParamMap = Record<string, ParamValue>

/** 按输出编号索引的一行数据记录。 */
export type RowRecord = Record<string, CellValue>

/** 触发整页级拦截与清空展示数据的错误代码集合。 */
export const PAGE_LEVEL_ERROR_CODES = [
  'DATA_VERSION_CHANGED',
  'SHARE_ENDED',
  'SHARE_PAUSED',
  'SHARE_DETACHED',
] as const

/** 整页级错误代码联合类型。 */
export type PageLevelErrorCode = (typeof PAGE_LEVEL_ERROR_CODES)[number]

/** 当前打开的下钻面板运行态。 */
export interface OpenPanelState {
  /** 面板编号（`pn_*`）。 */
  panelId: string
  /** 面板定义对象。 */
  panel: PanelDef
  /** 面板主标题。 */
  title: string
  /** 由 `title_output` 动态生成的副标题，无值时为 `null`。 */
  subtitle: string | null
  /** 下钻映射到面板内各组件的参数覆盖表（键为 `wg_*`）。 */
  widgetParams: Record<string, ParamMap>
  /** 关闭面板后需恢复焦点的组件编号（`wg_*`）。 */
  focusWidgetId: string | null
  /** 打开面板前主画布的垂直滚动位置，用于关闭时恢复。 */
  savedScrollTop: number
}

/** 渲染器内部向下级组件透传的运行上下文。 */
export interface RendererRuntimeContext {
  /** 当前取数上下文的响应式引用。 */
  context: Ref<QueryContext>
  /** 交互引擎实例。 */
  interaction: UseInteractionReturn
  /** 可选口径说明列表。 */
  calibers: Ref<CaliberInfo[]>
  /** 是否处于访客只读模式。 */
  readonlyGuest: Ref<boolean>
  /** 已触发的整页级错误代码，非空时所有数据组件清空旧值。 */
  pageErrorCode: Ref<string | null>
  /** 上报整页级错误。 */
  reportPageError: (code: string) => void
  /** 打开指定执行编号的依据抽屉（访客模式下忽略）。 */
  openEvidence: (executionId: string) => void
}

/** `BoardRenderer` 向子组件提供运行时上下文的注入键。 */
export const RENDERER_CONTEXT_KEY: InjectionKey<RendererRuntimeContext> =
  Symbol('tao-renderer-context')

/** 读取 `BoardRenderer` 注入的运行时上下文，缺失时抛出明确错误。 */
export function useRendererRuntime(componentName: string): RendererRuntimeContext {
  const runtime = inject(RENDERER_CONTEXT_KEY)
  if (!runtime) {
    throw new Error(`${componentName} 必须在 BoardRenderer 上下文中使用`)
  }
  return runtime
}
