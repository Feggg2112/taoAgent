/**
 * 看板计划取数、候选值查询与请求去重组合式函数。
 *
 * - 统一经由 `@/api/client` 与 `withTimeout(QUERY_TIMEOUT_MS)` 按草稿/版本/分享路由发请求；
 * - 同一 `plan_id` + 同一解析后参数集的多个组件共享完全一致的 TanStack Query 键，
 *   确保同一轮渲染只发出 1 次网络请求；
 * - 追踪请求耗时，超过 3 秒标记 `isSlow = true` 以提示排队；
 * - 收到整页级错误代码时立即触发 `onPageError` 并清空展示数据；
 * - 任意单组件错误发生时隐藏旧数据，防止过期数字误导。
 */

import { useQuery } from '@tanstack/vue-query'
import { computed, onScopeDispose, ref, toValue, watch, type MaybeRefOrGetter } from 'vue'
import { api, call, isProblem, QUERY_TIMEOUT_MS, withTimeout } from '@/api/client'
import type { TimeWindow } from '@/protocol'
import {
  PAGE_LEVEL_ERROR_CODES,
  type MembersResponse,
  type PageLevelErrorCode,
  type ParamMap,
  type PlanDataRequest,
  type PlanDataResponse,
  type QueryContext,
} from './types'

/** 触发“来源较忙，正在排队”提示的耗时阈值（毫秒）。 */
export const SLOW_QUERY_THRESHOLD_MS = 3000

/** 默认明细每页行数（与后端 `PlanDataPage.size` 默认值一致）。 */
export const DEFAULT_PAGE_SIZE = 50

/** 生成与取数上下文一一对应的查询键前缀。 */
export function contextQueryPrefix(context: QueryContext): readonly unknown[] {
  if (context.kind === 'draft') {
    return ['draft', context.boardId]
  }
  if (context.kind === 'version') {
    return ['version', context.versionId, context.bindingNo ?? null]
  }
  return ['share', context.shareId, context.bindingNo ?? null]
}

/** 规范化后的请求参数字典类型，与后端 `PlanDataRequest['params']` 对齐。 */
export type CanonicalParams = NonNullable<PlanDataRequest['params']>

/** 规范化时间范围对象的键顺序并补齐默认 `length`，保证等价参数生成相同的 Query Key。 */
function canonicalizeWindow(
  win: TimeWindow,
): { unit: TimeWindow['unit']; at: string; length: number } | { unit: TimeWindow['unit']; offset: number; length: number } {
  if ('at' in win) {
    return { unit: win.unit, at: win.at, length: win.length ?? 1 }
  }
  return { unit: win.unit, offset: win.offset, length: win.length }
}

/**
 * 规范化查询参数字典：移除空值、对键与成员集合排序，
 * 使绑定同一计划且有效参数相同的两个组件命中同一个 TanStack Query 缓存槽位。
 */
export function canonicalizeParams(params?: ParamMap | null): CanonicalParams {
  if (!params) return {}
  const result: CanonicalParams = {}
  for (const key of Object.keys(params).sort()) {
    const val = params[key]
    if (val === undefined || val === null) continue
    if (typeof val === 'string') {
      const trimmed = val.trim()
      if (!trimmed) continue
      result[key] = trimmed
    } else if (Array.isArray(val)) {
      if (val.length === 0) continue
      result[key] = [...val].sort()
    } else {
      result[key] = canonicalizeWindow(val)
    }
  }
  return result
}

/** 构造计划取数的 TanStack Query 键。 */
export function buildPlanQueryKey(
  context: QueryContext,
  planId: string,
  params: CanonicalParams,
  purpose: 'render' | 'drill',
  pageSize?: number | null,
  cursor?: string | null,
): readonly unknown[] {
  // 未翻页且使用默认页大小时统一归并为 null，确保共享同一聚合计划的表格与指标卡合并为 1 次请求
  const normalizedPage =
    cursor || (pageSize !== undefined && pageSize !== null && pageSize !== DEFAULT_PAGE_SIZE)
      ? { size: pageSize ?? DEFAULT_PAGE_SIZE, cursor: cursor ?? null }
      : null
  return ['tao-plan-data', ...contextQueryPrefix(context), planId, purpose, params, normalizedPage]
}

/** 判断错误是否属于需触发整页级处理的代码；命中时返回错误代码，否则返回 `null`。 */
export function matchPageLevelError(error: unknown): PageLevelErrorCode | null {
  if (!isProblem(error)) return null
  return (PAGE_LEVEL_ERROR_CODES as readonly string[]).includes(error.code)
    ? (error.code as PageLevelErrorCode)
    : null
}

/** 按上下文向对应接口发送真实计划取数请求。 */
export async function fetchPlanData(
  context: QueryContext,
  planId: string,
  body: PlanDataRequest,
  signal?: AbortSignal,
): Promise<PlanDataResponse> {
  const fetcher = withTimeout(QUERY_TIMEOUT_MS)
  if (context.kind === 'draft') {
    return call(
      api.POST('/api/v1/boards/{board_id}/draft/plans/{plan_id}/data', {
        params: { path: { board_id: context.boardId, plan_id: planId } },
        body,
        signal,
        fetch: fetcher,
      }),
    )
  }
  if (context.kind === 'version') {
    return call(
      api.POST('/api/v1/versions/{version_id}/plans/{plan_id}/data', {
        params: { path: { version_id: context.versionId, plan_id: planId } },
        body: { ...body, binding_no: context.bindingNo ?? null },
        signal,
        fetch: fetcher,
      }),
    )
  }
  return call(
    api.POST('/api/v1/share/{share_id}/plans/{plan_id}/data', {
      params: { path: { share_id: context.shareId, plan_id: planId } },
      body: { ...body, binding_no: context.bindingNo ?? null },
      signal,
      fetch: fetcher,
    }),
  )
}

/** 按上下文拉取筛选参数的候选值列表。 */
export async function fetchPlanMembers(
  context: QueryContext,
  planId: string,
  paramId: string,
  keyword?: string | null,
  signal?: AbortSignal,
): Promise<MembersResponse> {
  const fetcher = withTimeout(QUERY_TIMEOUT_MS)
  const trimmed = keyword?.trim() || null
  const query = trimmed ? { q: trimmed } : undefined

  if (context.kind === 'draft') {
    return call(
      api.GET('/api/v1/boards/{board_id}/draft/plans/{plan_id}/members/{param_id}', {
        params: { path: { board_id: context.boardId, plan_id: planId, param_id: paramId }, query },
        signal,
        fetch: fetcher,
      }),
    )
  }
  if (context.kind === 'version') {
    return call(
      api.GET('/api/v1/versions/{version_id}/plans/{plan_id}/members/{param_id}', {
        params: {
          path: { version_id: context.versionId, plan_id: planId, param_id: paramId },
          query,
        },
        signal,
        fetch: fetcher,
      }),
    )
  }
  return call(
    api.GET('/api/v1/share/{share_id}/plans/{plan_id}/members/{param_id}', {
      params: { path: { share_id: context.shareId, plan_id: planId, param_id: paramId }, query },
      signal,
      fetch: fetcher,
    }),
  )
}

/** `usePlanQuery` 配置项。 */
export interface UsePlanQueryOptions {
  /** 取数上下文。 */
  context: MaybeRefOrGetter<QueryContext>
  /** 计划编号（为空时禁用查询）。 */
  planId: MaybeRefOrGetter<string | null | undefined>
  /** 已解析的参数集合。 */
  params?: MaybeRefOrGetter<ParamMap | null | undefined>
  /** 取数目的：常规渲染或下钻。 @default 'render' */
  purpose?: MaybeRefOrGetter<'render' | 'drill'>
  /** 明细每页行数。 */
  pageSize?: MaybeRefOrGetter<number | null | undefined>
  /** 明细翻页游标。 */
  cursor?: MaybeRefOrGetter<string | null | undefined>
  /** 是否允许发起请求（例如已触发整页错误时置为 `false`）。 @default true */
  enabled?: MaybeRefOrGetter<boolean>
  /** 整页级错误回调。 */
  onPageError?: (code: string) => void
  /** 慢查询阈值（毫秒），默认 3000，便于单测覆盖。 */
  slowThresholdMs?: number
}

/**
 * 订阅单份查询计划的数据状态，自动支持同计划同参数去重、超 3 秒排队提示与错误隔离。
 */
export function usePlanQuery(options: UsePlanQueryOptions) {
  const slowMs = options.slowThresholdMs ?? SLOW_QUERY_THRESHOLD_MS

  const resolvedContext = computed(() => toValue(options.context))
  const resolvedPlanId = computed(() => toValue(options.planId) ?? '')
  const resolvedPurpose = computed<'render' | 'drill'>(() => toValue(options.purpose) ?? 'render')
  const resolvedParams = computed(() => canonicalizeParams(toValue(options.params)))
  const resolvedPageSize = computed(() => toValue(options.pageSize) ?? null)
  const resolvedCursor = computed(() => toValue(options.cursor) ?? null)
  const isEnabled = computed(
    () => Boolean(resolvedPlanId.value) && (toValue(options.enabled) ?? true),
  )

  const queryKey = computed(() =>
    buildPlanQueryKey(
      resolvedContext.value,
      resolvedPlanId.value,
      resolvedParams.value,
      resolvedPurpose.value,
      resolvedPageSize.value,
      resolvedCursor.value,
    ),
  )

  const pageErrorTriggered = ref(false)
  // 上下文切换（例如重载新版本）时解除之前的整页错误拦截标记
  watch(
    () => contextQueryPrefix(resolvedContext.value),
    () => {
      pageErrorTriggered.value = false
    },
    { deep: true },
  )

  const query = useQuery<PlanDataResponse>({
    queryKey,
    enabled: isEnabled,
    queryFn: ({ signal }) => {
      const page =
        resolvedCursor.value ||
        (resolvedPageSize.value !== null && resolvedPageSize.value !== DEFAULT_PAGE_SIZE)
          ? { size: resolvedPageSize.value ?? DEFAULT_PAGE_SIZE, cursor: resolvedCursor.value }
          : undefined
      const body: PlanDataRequest = {
        params: resolvedParams.value,
        purpose: resolvedPurpose.value,
        ...(page ? { page } : {}),
      }
      return fetchPlanData(resolvedContext.value, resolvedPlanId.value, body, signal)
    },
  })

  // 追踪请求等待时长，超过 3 秒标记来源较忙排队
  const isSlow = ref(false)
  let slowTimer: ReturnType<typeof setTimeout> | null = null

  function clearSlowTimer(): void {
    if (slowTimer !== null) {
      clearTimeout(slowTimer)
      slowTimer = null
    }
  }

  watch(
    () => query.isFetching.value,
    (fetching) => {
      clearSlowTimer()
      isSlow.value = false
      if (fetching) {
        slowTimer = setTimeout(() => {
          isSlow.value = true
        }, slowMs)
      }
    },
    { immediate: true },
  )

  onScopeDispose(() => {
    clearSlowTimer()
  })

  // 监测整页级错误：立即清空展示数据并上报宿主
  watch(
    () => query.error.value,
    (err) => {
      const code = matchPageLevelError(err)
      if (code) {
        pageErrorTriggered.value = true
        options.onPageError?.(code)
      }
    },
    { immediate: true },
  )

  /**
   * 安全的展示数据：发生任何错误或整页级阻断时立即返回 `null`，
   * 严格避免在错误态或撤权后滞留过期数字。
   */
  const data = computed<PlanDataResponse | null>(() => {
    if (pageErrorTriggered.value || query.isError.value) return null
    return query.data.value ?? null
  })

  return {
    data,
    error: query.error,
    isPending: query.isPending,
    isLoading: query.isLoading,
    isFetching: query.isFetching,
    isError: query.isError,
    isSlow,
    refetch: query.refetch,
  }
}

/** `useMembersQuery` 配置项。 */
export interface UseMembersQueryOptions {
  /** 取数上下文。 */
  context: MaybeRefOrGetter<QueryContext>
  /** 候选值来源计划编号。 */
  planId: MaybeRefOrGetter<string | null | undefined>
  /** 候选值参数编号。 */
  paramId: MaybeRefOrGetter<string | null | undefined>
  /** 可选检索关键词。 */
  keyword?: MaybeRefOrGetter<string | null | undefined>
  /** 是否启用查询。 @default true */
  enabled?: MaybeRefOrGetter<boolean>
  /** 整页级错误回调。 */
  onPageError?: (code: string) => void
}

/** 查询筛选参数的候选值列表，支持关键词过滤与截断提示。 */
export function useMembersQuery(options: UseMembersQueryOptions) {
  const resolvedContext = computed(() => toValue(options.context))
  const resolvedPlanId = computed(() => toValue(options.planId) ?? '')
  const resolvedParamId = computed(() => toValue(options.paramId) ?? '')
  const resolvedKeyword = computed(() => toValue(options.keyword)?.trim() ?? '')
  const isEnabled = computed(
    () =>
      Boolean(resolvedPlanId.value) &&
      Boolean(resolvedParamId.value) &&
      (toValue(options.enabled) ?? true),
  )

  const query = useQuery<MembersResponse>({
    queryKey: computed(() => [
      'tao-plan-members',
      ...contextQueryPrefix(resolvedContext.value),
      resolvedPlanId.value,
      resolvedParamId.value,
      resolvedKeyword.value,
    ]),
    enabled: isEnabled,
    queryFn: ({ signal }) =>
      fetchPlanMembers(
        resolvedContext.value,
        resolvedPlanId.value,
        resolvedParamId.value,
        resolvedKeyword.value,
        signal,
      ),
  })

  watch(
    () => query.error.value,
    (err) => {
      const code = matchPageLevelError(err)
      if (code) {
        options.onPageError?.(code)
      }
    },
    { immediate: true },
  )

  return query
}
