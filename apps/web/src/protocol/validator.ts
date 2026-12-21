/**
 * 前端页面协议校验器：基于 Ajv 编译执行 JSON Schema 严格校验，
 * 并补充跨节点语义复验、数据集白名单/数值聚合拦截、联动依赖分析与换源影响诊断。
 */
import Ajv, { type ErrorObject } from 'ajv'
import { FILTER_NODE_TYPES, isRegisteredNodeType } from './registry'
import { DASHBOARD_JSON_SCHEMA } from './schema'
import {
  NUMERIC_AGGREGATE_OPS,
  type AggregateOp,
  type DashboardNode,
  type DashboardSchema,
  type DatasetDescriptor,
  type ProtocolIssue,
  type ProtocolValidationResult,
} from './types'

const ajv = new Ajv({
  allErrors: true,
  strict: false,
})

const compiledValidator = ajv.compile(DASHBOARD_JSON_SCHEMA)

/** 按出现顺序提取看板引用的全部去重数据集 ID。 */
export function extractDatasetRefs(schema: DashboardSchema): string[] {
  const refs: string[] = []
  const seen = new Set<string>()
  const push = (id?: string | null) => {
    if (id && !seen.has(id)) {
      seen.add(id)
      refs.push(id)
    }
  }
  push(schema.defaultDatasetId)
  for (const page of schema.pages) {
    for (const node of page.nodes) {
      push(node.datasetId)
    }
  }
  return refs
}

/** 将 Ajv 原始错误映射为面向设计器与开发排查的中文结构化诊断。 */
function mapAjvErrors(raw: unknown, errors: ErrorObject[] | null | undefined): ProtocolIssue[] {
  if (!errors?.length) return []
  const issues: ProtocolIssue[] = []
  const seen = new Set<string>()

  // 优先扫描原始节点中的未知组件类型，给出最直观的报错原因
  if (raw && typeof raw === 'object' && Array.isArray((raw as { pages?: unknown }).pages)) {
    const pages = (raw as { pages: Array<{ id?: string; nodes?: Array<Record<string, unknown>> }> })
      .pages
    pages.forEach((page, pIdx) => {
      if (!Array.isArray(page?.nodes)) return
      page.nodes.forEach((node, nIdx) => {
        if (node && typeof node === 'object' && !isRegisteredNodeType(node.type)) {
          const path = `pages[${pIdx}].nodes[${nIdx}].type`
          const key = `UNKNOWN_COMPONENT_TYPE:${path}`
          seen.add(key)
          issues.push({
            code: 'UNKNOWN_COMPONENT_TYPE',
            path,
            message: `存在未注册的组件类型「${String(node.type ?? '')}」，已阻止渲染与执行`,
            severity: 'error',
            pageId: typeof page.id === 'string' ? page.id : null,
            nodeId: typeof node.id === 'string' ? node.id : null,
          })
        }
      })
    })
  }

  for (const err of errors) {
    const path = err.instancePath ? err.instancePath.replace(/^\//, '').replace(/\//g, '.') : '$'
    // 跳过 oneOf 的冗余分支失败，保留具体字段或未知类型错误
    if (err.keyword === 'oneOf' && issues.length > 0) continue

    let code = 'SCHEMA_VALIDATION_ERROR'
    let message = err.message || '页面协议结构校验失败'
    if (err.keyword === 'additionalProperties') {
      const prop = String((err.params as { additionalProperty?: string }).additionalProperty ?? '')
      code = 'FORBIDDEN_FIELD'
      message = `包含协议不允许的字段「${prop}」（严禁非受控属性或脚本）`
    } else if (err.keyword === 'required') {
      const missing = String((err.params as { missingProperty?: string }).missingProperty ?? '')
      message = `缺少必填字段「${missing}」`
    } else if (err.keyword === 'const') {
      message = `字段值不符合协议常量约束（期望 ${String((err.params as { allowedValue?: unknown }).allowedValue)}）`
    }

    const dedupeKey = `${code}:${path}:${message}`
    if (seen.has(dedupeKey)) continue
    seen.add(dedupeKey)
    issues.push({ code, path, message, severity: 'error' })
  }

  return issues
}

function checkFieldAllowed(
  field: string,
  path: string,
  pageId: string | null,
  nodeId: string | null,
  allowed: ReadonlySet<string>,
  issues: ProtocolIssue[],
) {
  if (!allowed.has(field)) {
    issues.push({
      code: 'FIELD_NOT_ALLOWED',
      path,
      message: `字段「${field}」不存在或未在数据集中开放`,
      severity: 'error',
      pageId,
      nodeId,
    })
  }
}

function checkMetricBinding(
  op: AggregateOp,
  field: string | null | undefined,
  path: string,
  pageId: string,
  nodeId: string,
  allowed: ReadonlySet<string> | null,
  fieldTypes: ReadonlyMap<string, string> | null,
  issues: ProtocolIssue[],
) {
  if (op !== 'count' && !field) {
    issues.push({
      code: 'METRIC_FIELD_REQUIRED',
      path,
      message: `聚合方式 ${op} 必须指定有效字段`,
      severity: 'error',
      pageId,
      nodeId,
    })
    return
  }
  if (!field) return
  if (allowed && !allowed.has(field)) {
    issues.push({
      code: 'FIELD_NOT_ALLOWED',
      path,
      message: `字段「${field}」不存在或未在数据集中开放`,
      severity: 'error',
      pageId,
      nodeId,
    })
    return
  }
  if (fieldTypes && NUMERIC_AGGREGATE_OPS.has(op) && fieldTypes.get(field) !== 'number') {
    issues.push({
      code: 'NON_NUMERIC_AGGREGATION',
      path,
      message: `字段「${field}」为非数值类型，不支持 ${op} 数值聚合`,
      severity: 'error',
      pageId,
      nodeId,
    })
  }
}

/**
 * 使用 Ajv 与语义规则对任意未知 JSON 对象执行完整看板协议校验。
 * @param raw 待校验的页面 JSON 对象。
 * @param datasetsMap 可选数据集元数据表；传入时同步检查数据集可用性、列白名单与数值聚合类型。
 */
export function validateDashboardSchema(
  raw: unknown,
  datasetsMap?: ReadonlyMap<string, DatasetDescriptor> | Record<string, DatasetDescriptor>,
): ProtocolValidationResult {
  const structuralOk = compiledValidator(raw)
  if (!structuralOk) {
    return {
      valid: false,
      protocolVersion: '1.0',
      issues: mapAjvErrors(raw, compiledValidator.errors),
      datasetRefs: [],
      emptyPageIds: [],
    }
  }

  const schema = raw as DashboardSchema
  const issues: ProtocolIssue[] = []
  const pageIds = new Set<string>()
  const pageNames = new Set<string>()
  const allNodeIds = new Set<string>()
  const emptyPageIds: string[] = []

  schema.pages.forEach((page, pIdx) => {
    const pPath = `pages[${pIdx}]`
    if (pageIds.has(page.id)) {
      issues.push({
        code: 'DUPLICATE_PAGE_ID',
        path: `${pPath}.id`,
        message: `页面标识重复：${page.id}`,
        severity: 'error',
        pageId: page.id,
      })
    }
    pageIds.add(page.id)

    if (pageNames.has(page.name)) {
      issues.push({
        code: 'DUPLICATE_PAGE_NAME',
        path: `${pPath}.name`,
        message: `页面名称在同一看板内不能重复：${page.name}`,
        severity: 'error',
        pageId: page.id,
      })
    }
    pageNames.add(page.name)

    if (page.nodes.length === 0) {
      emptyPageIds.push(page.id)
    }

    page.nodes.forEach((node, nIdx) => {
      if (allNodeIds.has(node.id)) {
        issues.push({
          code: 'DUPLICATE_NODE_ID',
          path: `${pPath}.nodes[${nIdx}].id`,
          message: `组件标识重复：${node.id}`,
          severity: 'error',
          pageId: page.id,
          nodeId: node.id,
        })
      }
      allNodeIds.add(node.id)
    })
  })

  const lookupDataset = (id: string): DatasetDescriptor | undefined => {
    if (!datasetsMap) return undefined
    if (datasetsMap instanceof Map) {
      return (datasetsMap as ReadonlyMap<string, DatasetDescriptor>).get(id)
    }
    return (datasetsMap as Record<string, DatasetDescriptor>)[id]
  }

  const datasetRefs = extractDatasetRefs(schema)
  const datasetColumnsCache = new Map<
    string,
    { allowed: Set<string>; types: Map<string, string> }
  >()

  if (datasetsMap) {
    for (const dsId of datasetRefs) {
      const ds = lookupDataset(dsId)
      if (!ds || !ds.isActive) {
        issues.push({
          code: 'DATASET_INACCESSIBLE',
          path: dsId === schema.defaultDatasetId ? 'defaultDatasetId' : 'datasets',
          message: `数据集「${dsId}」不可用或已停用`,
          severity: 'error',
        })
      } else {
        datasetColumnsCache.set(dsId, {
          allowed: new Set(ds.allowedColumns),
          types: new Map(ds.schema.map((col) => [col.name, col.type])),
        })
      }
    }

    if (schema.defaultDatasetId && datasetColumnsCache.has(schema.defaultDatasetId)) {
      const { allowed } = datasetColumnsCache.get(schema.defaultDatasetId)!
      schema.fixedFilters?.forEach((flt, fIdx) => {
        checkFieldAllowed(flt.field, `fixedFilters[${fIdx}].field`, null, null, allowed, issues)
      })
    }
  }

  schema.pages.forEach((page, pIdx) => {
    const pPath = `pages[${pIdx}]`
    const pageNodeTypeMap = new Map(page.nodes.map((node) => [node.id, node.type]))

    page.nodes.forEach((node, nIdx) => {
      const nPath = `${pPath}.nodes[${nIdx}]`

      if (node.type === 'action-button' && node.props.action === 'switchPage') {
        if (!node.props.targetPageId || !pageIds.has(node.props.targetPageId)) {
          issues.push({
            code: 'INVALID_TARGET_PAGE',
            path: `${nPath}.props.targetPageId`,
            message: '切页按钮必须指向当前看板中存在的页面',
            severity: 'error',
            pageId: page.id,
            nodeId: node.id,
          })
        }
      }

      if (node.interactions?.emitAction === 'switchPage') {
        if (!node.interactions.targetPageId || !pageIds.has(node.interactions.targetPageId)) {
          issues.push({
            code: 'INVALID_TARGET_PAGE',
            path: `${nPath}.interactions.targetPageId`,
            message: '切页交互必须指向当前看板中存在的页面',
            severity: 'error',
            pageId: page.id,
            nodeId: node.id,
          })
        }
      }

      node.interactions?.listenTo?.forEach((refId, rIdx) => {
        const refType = pageNodeTypeMap.get(refId)
        if (!refType || !FILTER_NODE_TYPES.has(refType)) {
          issues.push({
            code: 'INVALID_FILTER_REF',
            path: `${nPath}.interactions.listenTo[${rIdx}]`,
            message: `联动引用的筛选组件「${refId}」不存在或非筛选类组件`,
            severity: 'error',
            pageId: page.id,
            nodeId: node.id,
          })
        }
      })

      const effectiveDsId = node.datasetId || schema.defaultDatasetId
      const dsInfo = effectiveDsId ? datasetColumnsCache.get(effectiveDsId) : undefined
      const allowed = dsInfo?.allowed ?? null
      const fieldTypes = dsInfo?.types ?? null

      switch (node.type) {
        case 'metric-card':
          checkMetricBinding(
            node.props.op,
            node.props.field,
            `${nPath}.props.field`,
            page.id,
            node.id,
            allowed,
            fieldTypes,
            issues,
          )
          if (allowed) {
            node.props.fixedFilters?.forEach((flt, fIdx) => {
              checkFieldAllowed(
                flt.field,
                `${nPath}.props.fixedFilters[${fIdx}].field`,
                page.id,
                node.id,
                allowed,
                issues,
              )
            })
          }
          break
        case 'line-chart':
        case 'bar-chart':
        case 'pie-chart':
          if (allowed) {
            checkFieldAllowed(
              node.props.dimension,
              `${nPath}.props.dimension`,
              page.id,
              node.id,
              allowed,
              issues,
            )
          }
          checkMetricBinding(
            node.props.metric.op,
            node.props.metric.field,
            `${nPath}.props.metric.field`,
            page.id,
            node.id,
            allowed,
            fieldTypes,
            issues,
          )
          if (allowed) {
            node.props.fixedFilters?.forEach((flt, fIdx) => {
              checkFieldAllowed(
                flt.field,
                `${nPath}.props.fixedFilters[${fIdx}].field`,
                page.id,
                node.id,
                allowed,
                issues,
              )
            })
          }
          break
        case 'data-table': {
          const fields = node.props.columns.map((c) => c.field)
          if (new Set(fields).size !== fields.length) {
            issues.push({
              code: 'DUPLICATE_TABLE_COLUMN',
              path: `${nPath}.props.columns`,
              message: '明细表不能包含重复字段列',
              severity: 'error',
              pageId: page.id,
              nodeId: node.id,
            })
          }
          if (allowed) {
            node.props.columns.forEach((col, cIdx) => {
              checkFieldAllowed(
                col.field,
                `${nPath}.props.columns[${cIdx}].field`,
                page.id,
                node.id,
                allowed,
                issues,
              )
            })
            node.props.defaultSort?.forEach((srt, sIdx) => {
              checkFieldAllowed(
                srt.field,
                `${nPath}.props.defaultSort[${sIdx}].field`,
                page.id,
                node.id,
                allowed,
                issues,
              )
            })
            node.props.fixedFilters?.forEach((flt, fIdx) => {
              checkFieldAllowed(
                flt.field,
                `${nPath}.props.fixedFilters[${fIdx}].field`,
                page.id,
                node.id,
                allowed,
                issues,
              )
            })
          }
          break
        }
        case 'filter-bar': {
          const ids = node.props.items.map((item) => item.id)
          if (new Set(ids).size !== ids.length) {
            issues.push({
              code: 'DUPLICATE_FILTER_ITEM_ID',
              path: `${nPath}.props.items`,
              message: '组合筛选栏内筛选项标识不能重复',
              severity: 'error',
              pageId: page.id,
              nodeId: node.id,
            })
          }
          if (allowed) {
            node.props.items.forEach((item, iIdx) => {
              checkFieldAllowed(
                item.field,
                `${nPath}.props.items[${iIdx}].field`,
                page.id,
                node.id,
                allowed,
                issues,
              )
            })
          }
          break
        }
        case 'select-filter':
        case 'search-input':
        case 'segment-filter':
          if (allowed) {
            checkFieldAllowed(
              node.props.field,
              `${nPath}.props.field`,
              page.id,
              node.id,
              allowed,
              issues,
            )
          }
          break
        default:
          break
      }
    })
  })

  return {
    valid: !issues.some((issue) => issue.severity === 'error'),
    protocolVersion: schema.protocolVersion,
    issues,
    datasetRefs,
    emptyPageIds,
  }
}

/**
 * 删除某组件前检查同页是否存在显式联动依赖它的下游组件。
 * 用于满足「删除仍被联动引用的组件时列出影响并要求先解除关联」。
 */
export function findNodeDependents(
  schema: DashboardSchema,
  pageId: string,
  targetNodeId: string,
): DashboardNode[] {
  const page = schema.pages.find((p) => p.id === pageId)
  if (!page) return []
  return page.nodes.filter(
    (node) => node.id !== targetNodeId && node.interactions?.listenTo?.includes(targetNodeId),
  )
}

/**
 * 更换看板默认数据集前分析会失效的字段与受影响组件列表。
 */
export function analyzeDatasetChange(
  schema: DashboardSchema,
  nextDataset: DatasetDescriptor,
): { invalidFields: string[]; affectedNodeIds: string[] } {
  const simulated: DashboardSchema = {
    ...schema,
    defaultDatasetId: nextDataset.id,
  }
  const result = validateDashboardSchema(simulated, { [nextDataset.id]: nextDataset })
  const invalidFields = new Set<string>()
  const affectedNodeIds = new Set<string>()
  for (const issue of result.issues) {
    if (issue.code === 'FIELD_NOT_ALLOWED' || issue.code === 'NON_NUMERIC_AGGREGATION') {
      const match = issue.message.match(/字段「([^」]+)」/)
      if (match?.[1]) invalidFields.add(match[1])
      if (issue.nodeId) affectedNodeIds.add(issue.nodeId)
    }
  }
  return {
    invalidFields: Array.from(invalidFields),
    affectedNodeIds: Array.from(affectedNodeIds),
  }
}
