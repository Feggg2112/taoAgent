/**
 * 三类定义的前端即时校验器（第 1 步结构校验 + 第 2 步跨文档引用校验）。
 *
 * 规则代码、上限和跨文档约束与后端 `tao/definitions/check.py` 保持一致；
 * 前端编辑态用于实时定位提示，最终保存与执行仍以服务端复验为准。
 */

import type { ErrorObject, ValidateFunction } from 'ajv/dist/2020'

import {
  analysisSchemaValidator,
  interactionSchemaValidator,
  pageSchemaValidator,
} from './schema'
import {
  ANALYSIS_SCHEMA,
  DEFINITIONS_MAX_BYTES,
  DEFINITIONS_MAX_PLANS,
  DEFINITIONS_MAX_WIDGETS,
  INTERACTION_SCHEMA,
  PAGE_SCHEMA,
  WIDGET_VERSION,
} from './types'
import type {
  AbsoluteWindow,
  Analysis,
  BundleValidationResult,
  Caliber,
  DefinitionIssue,
  DocumentKind,
  FieldFilter,
  Interaction,
  MemberParam,
  Output,
  OutputType,
  PageDoc,
  Param,
  Plan,
  PlanCaliber,
  RelativeWindow,
  Rule,
  RuleCode,
  SearchParam,
  Term,
  TimeAllow,
  TimeParam,
  TimeUnit,
  TimeWindow,
  TriggerEvent,
  ValidationResult,
  Variable,
  VariableType,
  Widget,
  WidgetType,
} from './types'

// ---------------------------------------------------------------- 规则判断辅助

/** 检查错误列表中是否包含任一指定规则代码。 */
export function hasRule(issues: readonly DefinitionIssue[], ...rules: RuleCode[]): boolean {
  if (rules.length === 0) return issues.length > 0
  return issues.some((issue) => rules.includes(issue.rule))
}

/** 筛选匹配指定规则代码的全部错误。 */
export function findIssuesByRule(
  issues: readonly DefinitionIssue[],
  ...rules: RuleCode[]
): DefinitionIssue[] {
  return issues.filter((issue) => rules.includes(issue.rule))
}

/** 判断单条错误是否命中指定规则代码。 */
export function isRuleIssue(issue: DefinitionIssue, ...rules: RuleCode[]): boolean {
  return rules.includes(issue.rule)
}

// ---------------------------------------------------------------- 版本与时间校验

const VERSION_PATTERN = /^(tao\.[a-z]+)\/(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})$/

const DOC_NAMES: Record<DocumentKind, string> = {
  analysis: '分析定义',
  page: '页面定义',
  interaction: '交互定义',
}

const CURRENT_SCHEMAS: Record<DocumentKind, string> = {
  analysis: ANALYSIS_SCHEMA,
  page: PAGE_SCHEMA,
  interaction: INTERACTION_SCHEMA,
}

/** 解析协议版本字符串，返回族名、主版本和次版本；格式不合法时返回 `null`。 */
export function parseSchemaVersion(
  schema: unknown,
): { family: string; major: number; minor: number } | null {
  if (typeof schema !== 'string') return null
  const matched = VERSION_PATTERN.exec(schema)
  if (!matched || !matched[1] || !matched[2] || !matched[3]) return null
  return { family: matched[1], major: Number(matched[2]), minor: Number(matched[3]) }
}

/** 时间范围超出参数允许范围时返回中文原因，合法时返回 `null`。 */
export function windowProblem(window: TimeWindow, allow: TimeAllow): string | null {
  if (!allow.units.includes(window.unit)) return '不支持这个时间单位'
  const maxLength = allow.max_length ?? 12
  const length = window.length ?? 1
  if (length > maxLength) return `时间范围最多 ${maxLength} 个周期`
  if ('at' in window) {
    return (allow.absolute ?? true) ? null : '不支持固定的时间'
  }
  const minOffset = allow.min_offset ?? -36
  const maxOffset = allow.max_offset ?? 0
  if (window.offset < minOffset || window.offset > maxOffset) return '时间超出允许的范围'
  return null
}

// ---------------------------------------------------------------- 第 1 步：上限与结构

const KNOWN_WIDGET_TYPES = new Set<string>([
  'heading',
  'text',
  'kpi',
  'chart',
  'donut',
  'table',
  'filter_bar',
  'select_filter',
  'segment_filter',
  'search_box',
  'action',
])

const WIDGET_DEF_MAP: Record<string, string> = {
  heading: 'HeadingWidget',
  text: 'TextWidget',
  kpi: 'KpiWidget',
  chart: 'ChartWidget',
  donut: 'DonutWidget',
  table: 'TableWidget',
  filter_bar: 'FilterBarWidget',
  select_filter: 'SelectFilterWidget',
  segment_filter: 'SegmentFilterWidget',
  search_box: 'SearchBoxWidget',
  action: 'ActionWidget',
}

const PARAM_DEF_MAP: Record<string, string> = {
  time_window: 'TimeParam',
  member: 'MemberParam',
  search: 'SearchParam',
}

const VARIABLE_DEF_MAP: Record<string, string> = {
  member: 'MemberVariable',
  search: 'SearchVariable',
  time_window: 'TimeVariable',
}

const SCOPE_DEF_MAP: Record<string, string> = {
  board: 'BoardScope',
  page: 'PageScope',
}

const ACTION_DEF_MAP: Record<string, string> = {
  set_variable: 'SetVariable',
  reset_variables: 'ResetVariables',
  open_panel: 'OpenPanel',
  refresh: 'Refresh',
  go_to_page: 'GoToPage',
}

interface DiscriminatedUnionDef {
  field: string
  defs: Record<string, string>
}

const DISCRIMINATED_BY_DEF = new Map<string, DiscriminatedUnionDef>()
for (const [field, defs] of [
  ['type', WIDGET_DEF_MAP],
  ['type', PARAM_DEF_MAP],
  ['type', VARIABLE_DEF_MAP],
  ['kind', SCOPE_DEF_MAP],
  ['action', ACTION_DEF_MAP],
] as const) {
  for (const defName of Object.values(defs)) {
    DISCRIMINATED_BY_DEF.set(defName, { field, defs })
  }
}

const COMPARE_OPS = new Set<string>(['eq', 'ne', 'gt', 'ge', 'lt', 'le'])
const BINARY_OPS = new Set<string>(['eq', 'ne', 'gt', 'ge', 'lt', 'le', 'sub', 'div'])

const utf8Encoder = new TextEncoder()

function utf8ByteLength(value: unknown): number {
  try {
    return utf8Encoder.encode(JSON.stringify(value) ?? '').length
  } catch {
    return 0
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function listAt(node: unknown, key: string): unknown[] {
  if (!isRecord(node)) return []
  const value = node[key]
  return Array.isArray(value) ? value : []
}

function checkBundleLimits(
  analysis: unknown,
  page: unknown,
  interaction: unknown,
): DefinitionIssue[] {
  const totalBytes =
    utf8ByteLength(analysis) + utf8ByteLength(page) + utf8ByteLength(interaction)
  if (totalBytes > DEFINITIONS_MAX_BYTES) {
    return [
      {
        rule: 'LIMIT_EXCEEDED',
        message: '页面内容超过 1 MB，请减少组件或计划',
        document: 'page',
        path: null,
      },
    ]
  }
  const issues: DefinitionIssue[] = []
  if (listAt(analysis, 'plans').length > DEFINITIONS_MAX_PLANS) {
    issues.push({
      rule: 'LIMIT_EXCEEDED',
      message: `计划不能超过 ${DEFINITIONS_MAX_PLANS} 份`,
      document: 'analysis',
      path: 'plans',
    })
  }
  const holders = [...listAt(page, 'pages'), ...listAt(page, 'panels')]
  const widgetCount = holders.reduce<number>(
    (sum, holder) => sum + listAt(holder, 'widgets').length,
    0,
  )
  if (widgetCount > DEFINITIONS_MAX_WIDGETS) {
    issues.push({
      rule: 'LIMIT_EXCEEDED',
      message: `所有页面的组件合计不能超过 ${DEFINITIONS_MAX_WIDGETS} 个`,
      document: 'page',
      path: 'pages',
    })
  }
  return issues
}

function checkSingleLimits(kind: DocumentKind, raw: unknown): DefinitionIssue[] {
  if (utf8ByteLength(raw) > DEFINITIONS_MAX_BYTES) {
    return [
      {
        rule: 'LIMIT_EXCEEDED',
        message: '页面内容超过 1 MB，请减少组件或计划',
        document: kind,
        path: null,
      },
    ]
  }
  if (kind === 'analysis' && listAt(raw, 'plans').length > DEFINITIONS_MAX_PLANS) {
    return [
      {
        rule: 'LIMIT_EXCEEDED',
        message: `计划不能超过 ${DEFINITIONS_MAX_PLANS} 份`,
        document: 'analysis',
        path: 'plans',
      },
    ]
  }
  if (kind === 'page') {
    const holders = [...listAt(raw, 'pages'), ...listAt(raw, 'panels')]
    const widgetCount = holders.reduce<number>(
    (sum, holder) => sum + listAt(holder, 'widgets').length,
    0,
  )
    if (widgetCount > DEFINITIONS_MAX_WIDGETS) {
      return [
        {
          rule: 'LIMIT_EXCEEDED',
          message: `所有页面的组件合计不能超过 ${DEFINITIONS_MAX_WIDGETS} 个`,
          document: 'page',
          path: 'pages',
        },
      ]
    }
  }
  return []
}

function extractOwners(
  raw: unknown,
  segments: readonly (string | number)[],
): Partial<
  Pick<DefinitionIssue, 'plan_id' | 'caliber_id' | 'page_id' | 'widget_id' | 'variable_id' | 'rule_id'>
> {
  const map: Record<
    string,
    'plan_id' | 'caliber_id' | 'page_id' | 'widget_id' | 'variable_id' | 'rule_id'
  > = {
    plans: 'plan_id',
    calibers: 'caliber_id',
    pages: 'page_id',
    widgets: 'widget_id',
    variables: 'variable_id',
    rules: 'rule_id',
  }
  const out: Partial<
    Pick<
      DefinitionIssue,
      'plan_id' | 'caliber_id' | 'page_id' | 'widget_id' | 'variable_id' | 'rule_id'
    >
  > = {}
  let node: unknown = raw
  for (let i = 0; i < segments.length; i += 1) {
    const step = segments[i]
    if (step === undefined) break
    if (Array.isArray(node) && typeof step === 'number') {
      node = node[step]
    } else if (isRecord(node) && typeof step === 'string') {
      node = node[step]
    } else {
      break
    }
    const prev = i > 0 ? segments[i - 1] : undefined
    const ownerField = typeof prev === 'string' && typeof step === 'number' ? map[prev] : undefined
    if (ownerField && isRecord(node) && typeof node.id === 'string' && node.id.length > 0) {
      out[ownerField] = node.id.slice(0, 64)
    }
  }
  return out
}

function pointerToSegments(instancePath: string): (string | number)[] {
  if (!instancePath) return []
  return instancePath
    .split('/')
    .slice(1)
    .map((part) => {
      const decoded = part.replace(/~1/g, '/').replace(/~0/g, '~')
      return /^\d+$/.test(decoded) ? Number(decoded) : decoded
    })
}

function valueAtSegments(raw: unknown, segments: readonly (string | number)[]): unknown {
  let node: unknown = raw
  for (const step of segments) {
    if (Array.isArray(node) && typeof step === 'number') {
      node = node[step]
    } else if (isRecord(node) && typeof step === 'string') {
      node = node[step]
    } else {
      return undefined
    }
  }
  return node
}

function dotted(segments: readonly (string | number)[]): string | null {
  return segments.length ? segments.join('.') : null
}

/** 检查协议版本与组件版本号，拦截更高的主版本或未知组件版本。 */
function checkUnsupportedVersion(kind: DocumentKind, raw: unknown): DefinitionIssue[] {
  if (!isRecord(raw)) return []
  const target = parseSchemaVersion(CURRENT_SCHEMAS[kind])
  const parsed = parseSchemaVersion(raw.schema)
  if (target && parsed && parsed.family === target.family && parsed.major > target.major) {
    return [
      {
        rule: 'SCHEMA_UNSUPPORTED',
        message: `${DOC_NAMES[kind]}由更新的程序保存，当前程序无法打开`,
        document: kind,
        path: 'schema',
      },
    ]
  }
  if (kind === 'page') {
    const issues: DefinitionIssue[] = []
    for (const group of ['pages', 'panels'] as const) {
      const holders = listAt(raw, group)
      holders.forEach((holder, i) => {
        const widgets = listAt(holder, 'widgets')
        widgets.forEach((widget, j) => {
          if (
            isRecord(widget) &&
            typeof widget.v === 'number' &&
            Number.isInteger(widget.v) &&
            widget.v > WIDGET_VERSION
          ) {
            const segments: (string | number)[] = [group, i, 'widgets', j, 'v']
            issues.push({
              rule: 'SCHEMA_UNSUPPORTED',
              message: '页面里有更新的程序才支持的组件，当前程序无法打开',
              document: 'page',
              path: dotted(segments),
              ...extractOwners(raw, segments),
            })
          }
        })
      })
    }
    return issues
  }
  return []
}

/** 扫描页面与面板中的未知或缺失类型组件，提前归类为 `WIDGET_UNKNOWN` 并避免 Ajv 噪音。 */
function scanUnknownWidgets(raw: unknown): {
  issues: DefinitionIssue[]
  maskedPrefixes: Set<string>
} {
  const issues: DefinitionIssue[] = []
  const maskedPrefixes = new Set<string>()
  if (!isRecord(raw)) return { issues, maskedPrefixes }
  for (const group of ['pages', 'panels'] as const) {
    const holders = listAt(raw, group)
    holders.forEach((holder, i) => {
      const widgets = listAt(holder, 'widgets')
      widgets.forEach((widget, j) => {
        if (!isRecord(widget)) return
        const tag = widget.type
        if (typeof tag !== 'string' || !KNOWN_WIDGET_TYPES.has(tag)) {
          const segments: (string | number)[] = [group, i, 'widgets', j]
          maskedPrefixes.add(`/${group}/${i}/widgets/${j}`)
          issues.push({
            rule: 'WIDGET_UNKNOWN',
            message:
              tag === undefined
                ? '组件缺少类型'
                : `不认识的组件类型“${String(tag).slice(0, 30)}”`,
            document: 'page',
            path: dotted(segments),
            ...extractOwners(raw, segments),
          })
        }
      })
    })
  }
  return { issues, maskedPrefixes }
}

/** 根据 Ajv 报错的 `schemaPath` 和实际 JSON 节点过滤掉非命中分支的 `oneOf`/`anyOf` 噪音。 */
function filterAjvErrors(
  raw: unknown,
  errors: readonly ErrorObject[],
  maskedPrefixes: ReadonlySet<string>,
): ErrorObject[] {
  const kept: ErrorObject[] = []
  for (const err of errors) {
    // 已被 WIDGET_UNKNOWN 精准报告的组件不再重复展开 Ajv 的 11 路分支错误
    let masked = false
    for (const prefix of maskedPrefixes) {
      if (err.instancePath === prefix || err.instancePath.startsWith(`${prefix}/`)) {
        masked = true
        break
      }
    }
    if (masked) continue

    // 过滤可空字段上对非 null 值报出的 type === null 错误
    if (err.keyword === 'type' && err.params && err.params.type === 'null') {
      const actual = valueAtSegments(raw, pointerToSegments(err.instancePath))
      if (actual !== null && actual !== undefined) continue
    }

    // 对带标签的联合类型，仅保留与当前节点标签匹配的分支错误
    const defMatch = /^#\/\$defs\/([A-Za-z0-9_]+)(?:\/|$)/.exec(err.schemaPath)
    if (defMatch && defMatch[1]) {
      const unionInfo = DISCRIMINATED_BY_DEF.get(defMatch[1])
      if (unionInfo) {
        // 找到该联合分支对应的对象位置（可能就是 instancePath 本身或向上截断）
        const segments = pointerToSegments(err.instancePath)
        const unionDepth = findUnionObjectDepth(raw, segments, unionInfo.field)
        if (unionDepth !== null) {
          const targetObj = valueAtSegments(raw, segments.slice(0, unionDepth))
          if (isRecord(targetObj)) {
            const actualTag = targetObj[unionInfo.field]
            const expectedDef = typeof actualTag === 'string' ? unionInfo.defs[actualTag] : undefined
            if (expectedDef && expectedDef !== defMatch[1]) {
              continue
            }
          }
        }
      }
    }
    kept.push(err)
  }

  // 若某个路径下已有具体字段错误，去掉包裹层的 oneOf/anyOf 汇总错误
  const concretePaths = new Set(
    kept.filter((e) => e.keyword !== 'oneOf' && e.keyword !== 'anyOf').map((e) => e.instancePath),
  )
  return kept.filter((err) => {
    if (err.keyword !== 'oneOf' && err.keyword !== 'anyOf') return true
    for (const p of concretePaths) {
      if (p === err.instancePath || p.startsWith(`${err.instancePath}/`)) return false
    }
    return true
  })
}

function findUnionObjectDepth(
  raw: unknown,
  segments: readonly (string | number)[],
  tagField: string,
): number | null {
  for (let depth = segments.length; depth >= 0; depth -= 1) {
    const candidate = valueAtSegments(raw, segments.slice(0, depth))
    if (isRecord(candidate) && Object.prototype.hasOwnProperty.call(candidate, tagField)) {
      return depth
    }
  }
  return null
}

function ajvErrorToIssue(kind: DocumentKind, raw: unknown, err: ErrorObject): DefinitionIssue {
  const segments = pointerToSegments(err.instancePath)
  const params = err.params as Record<string, unknown>
  if (err.keyword === 'required' && typeof params.missingProperty === 'string') {
    segments.push(params.missingProperty)
  } else if (
    err.keyword === 'additionalProperties' &&
    typeof params.additionalProperty === 'string'
  ) {
    segments.push(params.additionalProperty)
  }
  const last = segments.length ? segments[segments.length - 1] : undefined
  const name = typeof last === 'string' ? `“${last}”` : '这一项'

  let rule: RuleCode = 'SCHEMA_INVALID'
  let message: string
  switch (err.keyword) {
    case 'required':
      message = `缺少${name}`
      break
    case 'additionalProperties':
      message = `不认识的内容${name}`
      break
    case 'maxItems':
      rule = 'LIMIT_EXCEEDED'
      message = `${name}超过上限 ${String(params.limit ?? '')}`
      break
    case 'maxLength':
      message = `${name}超过上限 ${String(params.limit ?? '')}`
      break
    case 'minItems':
    case 'minLength':
      message = params.limit === 1 ? `${name}不能为空` : `${name}数量不够`
      break
    case 'enum':
    case 'const':
      message = `${name}的取值不在允许范围内`
      break
    case 'minimum':
      message = `${name}不能小于 ${String(params.limit ?? '')}`
      break
    case 'maximum':
      message = `${name}不能大于 ${String(params.limit ?? '')}`
      break
    default:
      message = `${name}的格式不正确`
      break
  }
  return {
    rule,
    message,
    document: kind,
    path: dotted(segments),
    ...extractOwners(raw, segments),
  }
}

// ---------------------------------------------------------------- Pydantic 语义结构补充

function checkOperand(op: string, value: unknown): string | null {
  if (op === 'is_null' || op === 'not_null') {
    return value !== null && value !== undefined ? '判断是否为空时不带取值' : null
  }
  if (op === 'in' || op === 'not_in') {
    return Array.isArray(value) && value.length > 0 ? null : 'in 和 not_in 需要一组值'
  }
  if (op === 'between') {
    return Array.isArray(value) && value.length === 2 ? null : 'between 需要起止两个值'
  }
  if (value === null || value === undefined || Array.isArray(value)) {
    return '这个条件需要一个值'
  }
  return null
}

function periodMatches(unit: TimeUnit, at: string): boolean {
  const dash = at.indexOf('-')
  const yearStr = dash >= 0 ? at.slice(0, dash) : at
  const rest = dash >= 0 ? at.slice(dash + 1) : ''
  const year = Number(yearStr)
  if (!Number.isInteger(year) || year <= 0) return false
  if (unit === 'year') return rest === ''
  if (unit === 'quarter') return /^Q[1-4]$/.test(rest)
  if (unit === 'week') {
    if (!/^W\d{2}$/.test(rest)) return false
    const week = Number(rest.slice(1))
    return week >= 1 && week <= isoWeeksInYear(year)
  }
  if (unit === 'month') {
    if (!/^\d{2}$/.test(rest)) return false
    const month = Number(rest)
    return month >= 1 && month <= 12
  }
  if (unit === 'day') {
    if (!/^\d{2}-\d{2}$/.test(rest)) return false
    const [mStr, dStr] = rest.split('-')
    const month = Number(mStr)
    const day = Number(dStr)
    if (month < 1 || month > 12 || day < 1 || day > 31) return false
    const probe = new Date(Date.UTC(year, month - 1, day))
    return (
      probe.getUTCFullYear() === year &&
      probe.getUTCMonth() === month - 1 &&
      probe.getUTCDate() === day
    )
  }
  return false
}

function isoWeeksInYear(year: number): number {
  const jan1 = new Date(Date.UTC(year, 0, 1)).getUTCDay()
  const dec31 = new Date(Date.UTC(year, 11, 31)).getUTCDay()
  // ISO 周年含 53 周当且仅当该年 1 月 1 日或 12 月 31 日为周四（getUTCDay() === 4）
  return jan1 === 4 || dec31 === 4 ? 53 : 52
}

function checkTermSemantics(
  term: Term,
  path: string,
  caliberId: string,
  issues: DefinitionIssue[],
): void {
  if (!('op' in term)) return
  if (term.op === 'if') {
    if (term.args.length !== 3) {
      issues.push({
        rule: 'SCHEMA_INVALID',
        message: 'if 需要条件、成立时的值和不成立时的值',
        document: 'analysis',
        path,
        caliber_id: caliberId,
      })
    } else if (!('op' in term.args[0]!) || !COMPARE_OPS.has(term.args[0]!.op)) {
      issues.push({
        rule: 'SCHEMA_INVALID',
        message: 'if 的第一个参数必须是比较',
        document: 'analysis',
        path,
        caliber_id: caliberId,
      })
    }
  } else if (BINARY_OPS.has(term.op) && term.args.length !== 2) {
    issues.push({
      rule: 'SCHEMA_INVALID',
      message: `${term.op} 只接受两个参数`,
      document: 'analysis',
      path,
      caliber_id: caliberId,
    })
  }
  const rest = term.op === 'if' ? term.args.slice(1) : term.args
  if (rest.some((arg) => 'op' in arg && COMPARE_OPS.has(arg.op))) {
    issues.push({
      rule: 'SCHEMA_INVALID',
      message: '比较只能用作 if 的条件',
      document: 'analysis',
      path,
      caliber_id: caliberId,
    })
  }
  term.args.forEach((arg, idx) => {
    checkTermSemantics(arg, `${path}.args.${idx}`, caliberId, issues)
  })
}

/** 补齐 JSON Schema 无法表达的语义结构约束（对应后端 Pydantic `@model_validator`）。 */
function checkSemanticStructure(kind: DocumentKind, doc: unknown): DefinitionIssue[] {
  const issues: DefinitionIssue[] = []
  if (kind === 'analysis') {
    const analysis = doc as Analysis
    ;(analysis.calibers ?? []).forEach((caliber, i) => {
      const base = `calibers.${i}`
      if (caliber.term.trim() === '') {
        issues.push({
          rule: 'SCHEMA_INVALID',
          message: '“term”不能为空',
          document: 'analysis',
          path: `${base}.term`,
          caliber_id: caliber.id,
        })
      }
      if ('op' in caliber.value && COMPARE_OPS.has(caliber.value.op)) {
        issues.push({
          rule: 'SCHEMA_INVALID',
          message: '比较只能用作 if 的条件',
          document: 'analysis',
          path: `${base}.value`,
          caliber_id: caliber.id,
        })
      }
      if (
        caliber.aggregate === 'ratio' &&
        !('op' in caliber.value && caliber.value.op === 'div')
      ) {
        issues.push({
          rule: 'SCHEMA_INVALID',
          message: 'ratio 的公式最外层必须是 div',
          document: 'analysis',
          path: `${base}.value`,
          caliber_id: caliber.id,
        })
      }
      checkTermSemantics(caliber.value, `${base}.value`, caliber.id, issues)
    })

    ;(analysis.plans ?? []).forEach((plan, i) => {
      const base = `plans.${i}`
      const columns = plan.columns ?? []
      const metrics = plan.metrics ?? []
      const dimensions = plan.dimensions ?? []
      if (plan.mode === 'aggregate' && (columns.length > 0 || metrics.length === 0)) {
        issues.push({
          rule: 'SCHEMA_INVALID',
          message: '分组统计必须有指标，且不能有明细列',
          document: 'analysis',
          path: base,
          plan_id: plan.id,
        })
      }
      if (
        plan.mode === 'detail' &&
        (metrics.length > 0 || dimensions.length > 0 || columns.length === 0)
      ) {
        issues.push({
          rule: 'SCHEMA_INVALID',
          message: '明细必须有列，且不能有指标和分组',
          document: 'analysis',
          path: base,
          plan_id: plan.id,
        })
      }
      ;(plan.rollups ?? []).forEach((rollup, rIdx) => {
        ;(rollup.filters ?? []).forEach((flt, fIdx) => {
          const msg = checkOperand(flt.op, flt.value)
          if (msg) {
            issues.push({
              rule: 'SCHEMA_INVALID',
              message: msg,
              document: 'analysis',
              path: `${base}.rollups.${rIdx}.filters.${fIdx}`,
              plan_id: plan.id,
            })
          }
        })
        rollup.measures.forEach((measure, mIdx) => {
          const isCount = measure.agg === 'count_rows'
          const hasField = measure.field !== null && measure.field !== undefined
          if (isCount === hasField) {
            issues.push({
              rule: 'SCHEMA_INVALID',
              message: 'count_rows 不带字段，其余汇总必须带字段',
              document: 'analysis',
              path: `${base}.rollups.${rIdx}.measures.${mIdx}`,
              plan_id: plan.id,
            })
          }
        })
      })
      ;(plan.filters ?? []).forEach((flt, fIdx) => {
        if (flt.op === 'search') return
        const fieldFilter = flt as FieldFilter
        if (fieldFilter.param !== null && fieldFilter.param !== undefined) {
          if (fieldFilter.value !== null && fieldFilter.value !== undefined) {
            issues.push({
              rule: 'SCHEMA_INVALID',
              message: '固定值和参数只能有一个',
              document: 'analysis',
              path: `${base}.filters.${fIdx}`,
              plan_id: plan.id,
            })
          } else if (!['in_window', 'in', 'not_in'].includes(fieldFilter.op)) {
            issues.push({
              rule: 'SCHEMA_INVALID',
              message: '这个条件不能由参数提供',
              document: 'analysis',
              path: `${base}.filters.${fIdx}`,
              plan_id: plan.id,
            })
          }
        } else if (fieldFilter.op === 'in_window') {
          issues.push({
            rule: 'SCHEMA_INVALID',
            message: '时间范围必须由参数提供',
            document: 'analysis',
            path: `${base}.filters.${fIdx}`,
            plan_id: plan.id,
          })
        } else {
          const msg = checkOperand(fieldFilter.op, fieldFilter.value)
          if (msg) {
            issues.push({
              rule: 'SCHEMA_INVALID',
              message: msg,
              document: 'analysis',
              path: `${base}.filters.${fIdx}`,
              plan_id: plan.id,
            })
          }
        }
      })
      ;(plan.params ?? []).forEach((param, pIdx) => {
        if (param.type === 'time_window' && param.default && 'at' in param.default) {
          const abs = param.default as AbsoluteWindow
          if (!periodMatches(abs.unit, abs.at)) {
            issues.push({
              rule: 'SCHEMA_INVALID',
              message: '日期与时间单位不匹配，或日期不存在',
              document: 'analysis',
              path: `${base}.params.${pIdx}.default`,
              plan_id: plan.id,
            })
          }
        }
      })
    })
  } else if (kind === 'interaction') {
    const interaction = doc as Interaction
    ;(interaction.variables ?? []).forEach((variable, vIdx) => {
      if (variable.type === 'time_window' && variable.default && 'at' in variable.default) {
        const abs = variable.default as AbsoluteWindow
        if (!periodMatches(abs.unit, abs.at)) {
          issues.push({
            rule: 'SCHEMA_INVALID',
            message: '日期与时间单位不匹配，或日期不存在',
            document: 'interaction',
            path: `variables.${vIdx}.default`,
            variable_id: variable.id,
          })
        }
      }
    })
    ;(interaction.rules ?? []).forEach((rule, rIdx) => {
      if (rule.do.action !== 'open_panel') return
      ;(rule.do.map ?? []).forEach((entry, mIdx) => {
        const hasOut = entry.from_output !== null && entry.from_output !== undefined
        const hasParam = entry.from_param !== null && entry.from_param !== undefined
        if (hasOut === hasParam) {
          issues.push({
            rule: 'SCHEMA_INVALID',
            message: 'from_output 和 from_param 必须且只能有一个',
            document: 'interaction',
            path: `rules.${rIdx}.do.map.${mIdx}`,
            rule_id: rule.id,
          })
        }
      })
    })
  }
  return issues
}

function validateStructure(
  kind: DocumentKind,
  raw: unknown,
  validator: ValidateFunction,
): DefinitionIssue[] {
  const unsupported = checkUnsupportedVersion(kind, raw)
  if (unsupported.length > 0) return unsupported

  const { issues: widgetIssues, maskedPrefixes } =
    kind === 'page'
      ? scanUnknownWidgets(raw)
      : { issues: [] as DefinitionIssue[], maskedPrefixes: new Set<string>() }

  const valid = validator(raw)
  const issues: DefinitionIssue[] = [...widgetIssues]
  if (!valid && validator.errors) {
    const filtered = filterAjvErrors(raw, validator.errors, maskedPrefixes)
    const dedup = new Set<string>()
    for (const err of filtered) {
      const issue = ajvErrorToIssue(kind, raw, err)
      const sig = `${issue.rule}|${issue.path ?? ''}|${issue.message}`
      if (!dedup.has(sig)) {
        dedup.add(sig)
        issues.push(issue)
      }
    }
  }
  if (issues.length > 0) return issues
  return checkSemanticStructure(kind, raw)
}

// ---------------------------------------------------------------- 第 2 步：引用校验

const WIDGET_KIND_NAMES: Record<WidgetType, string> = {
  heading: '标题',
  text: '文字',
  kpi: '指标卡',
  chart: '图表',
  donut: '环形图',
  table: '表格',
  filter_bar: '筛选条',
  select_filter: '下拉筛选',
  segment_filter: '分段筛选',
  search_box: '检索框',
  action: '按钮',
}

const WIDGET_EVENTS: Partial<Record<WidgetType, TriggerEvent>> = {
  chart: 'select',
  donut: 'select',
  table: 'row_action',
  filter_bar: 'reset',
  action: 'click',
}

const VARIABLE_KIND_NAMES: Record<VariableType, string> = {
  member: '成员',
  search: '检索',
  time_window: '时间',
}

const CONTROL_VARIABLE_TYPES: Record<string, VariableType> = {
  select: 'member',
  segment: 'member',
  search: 'search',
  month: 'time_window',
}

const ACCEPTS_OUTPUT_TYPES: Record<VariableType, ReadonlySet<OutputType>> = {
  member: new Set<OutputType>(['text', 'integer']),
  search: new Set<OutputType>(['text', 'integer']),
  time_window: new Set<OutputType>(['period', 'date']),
}

const NUMERIC_TYPES = new Set<OutputType>(['integer', 'decimal'])

type OwnerIds = Partial<
  Pick<
    DefinitionIssue,
    'plan_id' | 'caliber_id' | 'page_id' | 'widget_id' | 'variable_id' | 'rule_id' | 'draft_ok'
  >
>

class IssueCollector {
  readonly issues: DefinitionIssue[]
  private readonly doc: DocumentKind
  private readonly base: string
  private readonly ids: OwnerIds

  constructor(
    doc: DocumentKind,
    base = '',
    issues: DefinitionIssue[] = [],
    ids: OwnerIds = {},
  ) {
    this.doc = doc
    this.base = base
    this.issues = issues
    this.ids = ids
  }

  at(path: string, ids: OwnerIds = {}): IssueCollector {
    const nextBase = this.base ? `${this.base}.${path}` : path
    return new IssueCollector(this.doc, nextBase, this.issues, { ...this.ids, ...ids })
  }

  of(ids: OwnerIds): IssueCollector {
    return new IssueCollector(this.doc, this.base, this.issues, { ...this.ids, ...ids })
  }

  add(rule: RuleCode, message: string, path = '', extra: OwnerIds = {}): void {
    const full = [this.base, path].filter(Boolean).join('.')
    const merged: OwnerIds = { ...this.ids, ...extra }
    const issue: DefinitionIssue = {
      rule,
      message,
      document: this.doc,
      path: full || null,
    }
    if (merged.plan_id !== undefined) issue.plan_id = merged.plan_id
    if (merged.caliber_id !== undefined) issue.caliber_id = merged.caliber_id
    if (merged.page_id !== undefined) issue.page_id = merged.page_id
    if (merged.widget_id !== undefined) issue.widget_id = merged.widget_id
    if (merged.variable_id !== undefined) issue.variable_id = merged.variable_id
    if (merged.rule_id !== undefined) issue.rule_id = merged.rule_id
    if (merged.draft_ok) issue.draft_ok = true
    this.issues.push(issue)
  }

  unique(
    ids: readonly string[],
    path: string,
    what: string,
    idField?: 'plan_id' | 'caliber_id' | 'page_id' | 'widget_id' | 'variable_id' | 'rule_id',
  ): void {
    const seen = new Set<string>()
    ids.forEach((key, index) => {
      if (seen.has(key)) {
        const extra: OwnerIds = idField ? { [idField]: key } : {}
        this.add('ID_DUPLICATE', `${what}编号“${key}”重复`, `${path}.${index}`, extra)
      }
      seen.add(key)
    })
  }
}

function collectFormulaInputs(term: Term, out: string[] = []): string[] {
  if ('input' in term) {
    out.push(term.input)
  } else if ('op' in term) {
    for (const arg of term.args) {
      collectFormulaInputs(arg, out)
    }
  }
  return out
}

function checkCaliberRef(caliber: Caliber, found: IssueCollector): void {
  found.unique(
    caliber.inputs.map((x) => x.id),
    'inputs',
    '输入',
  )
  found.unique(
    (caliber.conditions ?? []).map((x) => x.id),
    'conditions',
    '条件',
  )
  const declared = new Set(caliber.inputs.map((x) => x.id))
  const used = new Set(collectFormulaInputs(caliber.value))
  for (const name of [...used].filter((x) => !declared.has(x)).sort()) {
    found.add('REF_DANGLING', `“${caliber.term}”的公式用到了没有说明的输入`, `value.${name}`)
  }
  caliber.inputs.forEach((item, idx) => {
    if (!used.has(item.id)) {
      found.add('REF_UNUSED', `“${caliber.term}”的公式没有用到“${item.meaning}”`, `inputs.${idx}`)
    }
  })
}

function checkPlanCaliberRef(
  item: PlanCaliber,
  caliberMap: ReadonlyMap<string, Caliber>,
  filters: ReadonlyMap<string, Plan['filters'] extends (infer U)[] | undefined ? U : never>,
  places: ReadonlySet<string>,
  measures: ReadonlySet<string>,
  found: IssueCollector,
): void {
  const caliber = caliberMap.get(item.caliber_id)
  if (!caliber) {
    found.add('REF_DANGLING', '计划引用了不存在的口径', 'caliber_id', {
      caliber_id: item.caliber_id,
    })
    return
  }
  const scoped = found.of({ caliber_id: caliber.id })
  const inputMeanings = new Map(caliber.inputs.map((x) => [x.id, x.meaning]))
  const condMeanings = new Map((caliber.conditions ?? []).map((x) => [x.id, x.meaning]))
  const conditions = item.conditions ?? {}

  for (const [k, meaning] of inputMeanings) {
    if (!(k in item.inputs)) {
      scoped.add('CALIBER_INPUT_MISSING', `“${caliber.term}”需要的“${meaning}”没有对应的数据`, `inputs.${k}`)
    }
  }
  for (const [k, meaning] of condMeanings) {
    if (!(k in conditions)) {
      scoped.add(
        'CALIBER_INPUT_MISSING',
        `“${caliber.term}”需要的“${meaning}”没有对应的数据`,
        `conditions.${k}`,
      )
    }
  }
  if (caliber.period_by && !item.period) {
    scoped.add(
      'CALIBER_INPUT_MISSING',
      `“${caliber.term}”按“${caliber.period_by}”归期，计划里没有对应的时间条件`,
      'period',
    )
  }
  for (const k of Object.keys(item.inputs)) {
    if (!inputMeanings.has(k)) {
      scoped.add('REF_DANGLING', `“${caliber.term}”没有这一项`, `inputs.${k}`)
    }
  }
  for (const k of Object.keys(conditions)) {
    if (!condMeanings.has(k)) {
      scoped.add('REF_DANGLING', `“${caliber.term}”没有这一项`, `conditions.${k}`)
    }
  }
  for (const [key, binding] of Object.entries(item.inputs)) {
    if ('at' in binding && !places.has(binding.at)) {
      scoped.add('REF_DANGLING', '计划引用了不存在的关联', `inputs.${key}.at`)
    }
    if ('ref' in binding && !measures.has(binding.ref)) {
      scoped.add('REF_DANGLING', '计划引用了不存在的预汇总', `inputs.${key}.ref`)
    }
  }
  for (const [key, filterId] of Object.entries(conditions)) {
    const target = filters.get(filterId)
    if (!target) {
      scoped.add('REF_DANGLING', '口径的条件没有对应的过滤', `conditions.${key}`)
    } else if (target.op === 'search' || (target.param !== null && target.param !== undefined)) {
      scoped.add('TYPE_MISMATCH', `“${caliber.term}”的条件必须固定，不能由页面筛选控制`, `conditions.${key}`)
    }
  }
  if (item.period) {
    const target = filters.get(item.period)
    if (!target) {
      scoped.add('REF_DANGLING', '归期没有对应的时间条件', 'period')
    } else if (target.op !== 'in_window') {
      scoped.add('TYPE_MISMATCH', '归期必须对应一个时间范围条件', 'period')
    }
  }
}

function checkPlanOutputsRef(plan: Plan, found: IssueCollector): void {
  const dimensions = new Map((plan.dimensions ?? []).map((x) => [x.id, x]))
  const metrics = new Map((plan.metrics ?? []).map((x) => [x.id, x]))
  const columns = new Map((plan.columns ?? []).map((x) => [x.id, x]))

  plan.outputs.forEach((out, i) => {
    const spot = `outputs.${i}`
    const dim = dimensions.get(out.from)
    const metric = metrics.get(out.from)
    const col = columns.get(out.from)
    if (!dim && !metric && !col) {
      found.add('REF_DANGLING', `“${out.label}”没有对应的分组、指标或列`, `${spot}.from`)
      return
    }
    const computed = Boolean(metric) || (col !== undefined && 'ref' in col)
    if ((dim && out.role !== 'dimension') || (computed && out.role !== 'metric')) {
      found.add('TYPE_MISMATCH', `“${out.label}”的用途与来源不符`, `${spot}.role`)
    }
    if (dim && (dim.bucket !== null && dim.bucket !== undefined) !== (out.type === 'period')) {
      found.add('TYPE_MISMATCH', `“${out.label}”按时间归并时类型应为周期，否则不能用周期`, `${spot}.type`)
    }
    if (computed && !NUMERIC_TYPES.has(out.type)) {
      found.add('TYPE_MISMATCH', `“${out.label}”是计算结果，应为数值`, `${spot}.type`)
    }
    if (out.unit && !NUMERIC_TYPES.has(out.type)) {
      found.add('TYPE_MISMATCH', `“${out.label}”不是数值，不能带金额单位`, `${spot}.unit`)
    }
  })

  if (plan.mode === 'detail' && plan.totals) {
    found.add('TYPE_MISMATCH', '明细计划不能计算总计行', 'totals')
  }

  const outputMap = new Map(plan.outputs.map((x) => [x.id, x]))
  const sortKeys = plan.sort ?? []
  found.unique(
    sortKeys.map((x) => x.by),
    'sort',
    '排序',
  )
  const sortedBy = new Set<string>()
  sortKeys.forEach((key, i) => {
    const target = outputMap.get(key.by)
    if (!target) {
      found.add('OUTPUT_DANGLING', '排序用到了不存在的输出', `sort.${i}.by`)
    } else {
      sortedBy.add(target.from)
    }
  })

  let unique: boolean
  if (plan.mode === 'aggregate') {
    unique = [...dimensions.keys()].every((id) => sortedBy.has(id))
  } else {
    const sortedBaseFields = new Set(
      (plan.columns ?? [])
        .filter((c): c is Extract<typeof c, { at: string }> => 'at' in c && c.at === 'base' && sortedBy.has(c.id))
        .map((c) => c.field),
    )
    unique = plan.base.grain.every((f) => sortedBaseFields.has(f))
  }
  if (!unique) {
    const need = plan.mode === 'aggregate' ? '全部分组字段' : '能认出一行的列'
    found.add('SORT_NOT_UNIQUE', `“${plan.title}”的排序要包含${need}，否则顺序不固定`, 'sort')
  }
}

function checkPlanRef(
  plan: Plan,
  caliberMap: ReadonlyMap<string, Caliber>,
  found: IssueCollector,
): void {
  const calibers = plan.calibers ?? []
  const lookups = plan.lookups ?? []
  const rollups = plan.rollups ?? []
  const filters = plan.filters ?? []
  const dimensions = plan.dimensions ?? []
  const metrics = plan.metrics ?? []
  const columns = plan.columns ?? []
  const params = plan.params ?? []

  found.unique(
    calibers.map((x) => x.as),
    'calibers',
    '节点',
  )
  found.unique(
    lookups.map((x) => x.id),
    'lookups',
    '节点',
  )
  found.unique(
    rollups.map((x) => x.id),
    'rollups',
    '节点',
  )
  found.unique(
    filters.map((x) => x.id),
    'filters',
    '节点',
  )
  found.unique(
    dimensions.map((x) => x.id),
    'dimensions',
    '节点',
  )
  found.unique(
    metrics.map((x) => x.id),
    'metrics',
    '节点',
  )
  found.unique(
    columns.map((x) => x.id),
    'columns',
    '节点',
  )
  found.unique(
    params.map((x) => x.id),
    'params',
    '节点',
  )
  found.unique(
    plan.outputs.map((x) => x.id),
    'outputs',
    '节点',
  )

  const seenMeasures = new Set<string>()
  rollups.forEach((rollup, i) => {
    rollup.measures.forEach((measure, j) => {
      if (seenMeasures.has(measure.id)) {
        found.add('ID_DUPLICATE', `预汇总编号“${measure.id}”重复`, `rollups.${i}.measures.${j}`)
      }
      seenMeasures.add(measure.id)
    })
  })
  found.unique(
    calibers.map((x) => x.caliber_id),
    'calibers',
    '口径',
    'caliber_id',
  )
  found.unique(plan.base.grain, 'base.grain', '粒度字段')

  const places = new Set<string>(['base', ...lookups.map((x) => x.id)])
  const paramMap = new Map(params.map((x) => [x.id, x]))
  const filterMap = new Map(filters.map((x) => [x.id, x]))
  const rowAliasSet = new Set(calibers.map((x) => x.as))

  const checkPlace = (at: string, path: string): void => {
    if (!places.has(at)) {
      found.add('REF_DANGLING', '计划引用了不存在的关联', path)
    }
  }

  const usedParams = new Set<string>()
  filters.forEach((item, i) => {
    const spot = `filters.${i}`
    if (item.op === 'search') {
      item.targets.forEach((target, j) => checkPlace(target.at, `${spot}.targets.${j}.at`))
    } else {
      checkPlace(item.at, `${spot}.at`)
    }
    const paramId = item.op === 'search' ? item.param : item.param
    if (!paramId) return
    usedParams.add(paramId)
    const param = paramMap.get(paramId)
    const want: VariableType =
      item.op === 'search' ? 'search' : item.op === 'in_window' ? 'time_window' : 'member'
    if (!param) {
      found.add('REF_DANGLING', '条件引用了不存在的参数', `${spot}.param`)
    } else if (param.type !== want) {
      found.add(
        'TYPE_MISMATCH',
        `条件需要${VARIABLE_KIND_NAMES[want]}参数，引用的是${VARIABLE_KIND_NAMES[param.type]}参数`,
        `${spot}.param`,
      )
    }
  })

  params.forEach((param, i) => {
    if (!usedParams.has(param.id)) {
      found.add('REF_UNUSED', '参数没有对应的条件，改动它不会有任何效果', `params.${i}`)
    }
    if (param.type === 'time_window') {
      const minOffset = param.allow.min_offset ?? -36
      const maxOffset = param.allow.max_offset ?? 0
      if (minOffset > maxOffset) {
        found.add('PARAM_INVALID', '时间允许范围的起点不能晚于终点', `params.${i}.allow`)
      } else if (param.default) {
        const problem = windowProblem(param.default, param.allow)
        if (problem) {
          found.add('PARAM_INVALID', `默认时间不正确：${problem}`, `params.${i}.default`)
        }
      }
    } else if (param.type === 'member' && param.default) {
      const maxItems = param.allow?.max_items ?? 50
      if (param.default.length > maxItems) {
        found.add('PARAM_INVALID', `默认成员不能超过 ${maxItems} 个`, `params.${i}.default`)
      }
    } else if (param.type === 'search' && param.default) {
      const maxLen = param.allow?.max_length ?? 50
      if (param.default.length > maxLen) {
        found.add('PARAM_INVALID', `默认检索词不能超过 ${maxLen} 个字`, `params.${i}.default`)
      }
    }
  })

  dimensions.forEach((dim, i) => checkPlace(dim.at, `dimensions.${i}.at`))
  columns.forEach((col, i) => {
    if ('at' in col) {
      checkPlace(col.at, `columns.${i}.at`)
    } else if (!seenMeasures.has(col.ref) && !rowAliasSet.has(col.ref)) {
      found.add('REF_DANGLING', '明细列引用了不存在的计算结果', `columns.${i}.ref`)
    }
  })

  calibers.forEach((item, i) => {
    checkPlanCaliberRef(item, caliberMap, filterMap, places, seenMeasures, found.at(`calibers.${i}`))
  })
  const boundCalibers = new Set(calibers.map((x) => x.caliber_id))
  metrics.forEach((metric, i) => {
    if ('caliber_id' in metric && !boundCalibers.has(metric.caliber_id)) {
      found.add('REF_DANGLING', '指标引用的口径在这份计划里没有对应关系', `metrics.${i}`, {
        caliber_id: metric.caliber_id,
      })
    }
  })

  checkPlanOutputsRef(plan, found)
}

/** 仅检查分析定义内部引用（含禁止跨源、编号唯一、口径映射与排序唯一性）。 */
export function checkAnalysisReferences(analysis: Analysis): DefinitionIssue[] {
  const found = new IssueCollector('analysis')
  const calibers = analysis.calibers ?? []
  const plans = analysis.plans ?? []
  found.unique(
    calibers.map((c) => c.id),
    'calibers',
    '口径',
    'caliber_id',
  )
  found.unique(
    plans.map((p) => p.id),
    'plans',
    '计划',
    'plan_id',
  )
  const caliberMap = new Map(calibers.map((c) => [c.id, c]))
  const firstSource = plans[0]?.source.source_id
  calibers.forEach((caliber, i) => {
    checkCaliberRef(caliber, found.at(`calibers.${i}`, { caliber_id: caliber.id }))
  })
  plans.forEach((plan, i) => {
    if (firstSource && plan.source.source_id !== firstSource) {
      found.add(
        'CROSS_SOURCE',
        `计划“${plan.title}”使用了另一个数据源，一次只能使用一个数据源`,
        `plans.${i}.source.source_id`,
        { plan_id: plan.id },
      )
    }
    checkPlanRef(plan, caliberMap, found.at(`plans.${i}`, { plan_id: plan.id }))
  })
  return found.issues
}

// ---------------------------------------------------------------- 页面 + 交互跨文档引用

interface PlacedWidget {
  widget: Widget
  path: string
  pageId: string | null
  panelId: string | null
  plan: Plan | null
  name: string
  unbound: boolean
}

function widgetDisplayName(widget: Widget): string {
  let title: string | null | undefined
  if (widget.type === 'heading') {
    title = widget.props.text
  } else if ('title' in widget.props) {
    title = widget.props.title
  } else if ('label' in widget.props) {
    title = widget.props.label
  }
  return WIDGET_KIND_NAMES[widget.type] + (title ? `“${title}”` : '')
}

function widgetBinding(widget: Widget): { plan_id: string } | null | undefined {
  if (
    widget.type === 'kpi' ||
    widget.type === 'chart' ||
    widget.type === 'donut' ||
    widget.type === 'table'
  ) {
    return widget.binding ?? null
  }
  return undefined
}

function planOutput(plan: Plan | null, outputId: string): Output | undefined {
  return plan?.outputs.find((x) => x.id === outputId)
}

function planParam(plan: Plan | null, paramId: string): Param | undefined {
  return plan?.params?.find((x) => x.id === paramId)
}

/** 第 2 步完整校验：分析、页面与交互三份定义的全部跨文档引用。 */
export function checkBundleReferences(
  analysis: Analysis,
  page: PageDoc,
  interaction: Interaction,
): DefinitionIssue[] {
  const analysisIssues = checkAnalysisReferences(analysis)
  const onPage = new IssueCollector('page')
  const onRule = new IssueCollector('interaction')

  const pages = page.pages ?? []
  const panels = page.panels ?? []
  const variables = interaction.variables ?? []
  const rules = interaction.rules ?? []

  const pageIds = new Set(pages.map((x) => x.id))
  const panelIds = new Set(panels.map((x) => x.id))
  const planMap = new Map((analysis.plans ?? []).map((x) => [x.id, x]))
  const caliberMap = new Map((analysis.calibers ?? []).map((x) => [x.id, x]))
  const variableMap = new Map(variables.map((x) => [x.id, x]))

  const placed: PlacedWidget[] = []
  pages.forEach((pg, i) => {
    ;(pg.widgets ?? []).forEach((widget, j) => {
      const binding = widgetBinding(widget)
      const plan = binding ? (planMap.get(binding.plan_id) ?? null) : null
      placed.push({
        widget,
        path: `pages.${i}.widgets.${j}`,
        pageId: pg.id,
        panelId: null,
        plan,
        name: widgetDisplayName(widget),
        unbound: binding === null,
      })
    })
  })
  panels.forEach((pn, i) => {
    ;(pn.widgets ?? []).forEach((widget, j) => {
      const binding = widgetBinding(widget)
      const plan = binding ? (planMap.get(binding.plan_id) ?? null) : null
      placed.push({
        widget,
        path: `panels.${i}.widgets.${j}`,
        pageId: null,
        panelId: pn.id,
        plan,
        name: widgetDisplayName(widget),
        unbound: binding === null,
      })
    })
  })

  const widgetMap = new Map(placed.map((x) => [x.widget.id, x]))
  const openers = new Map<string, Set<string | null>>()
  for (const rule of rules) {
    if (rule.do.action !== 'open_panel') continue
    const source = widgetMap.get(rule.on.widget_id)
    if (!source) continue
    let set = openers.get(rule.do.panel_id)
    if (!set) {
      set = new Set<string | null>()
      openers.set(rule.do.panel_id, set)
    }
    set.add(source.pageId)
  }

  // 编号唯一性
  onPage.unique(
    pages.map((x) => x.id),
    'pages',
    '页面',
    'page_id',
  )
  onPage.unique(
    panels.map((x) => x.id),
    'panels',
    '面板',
  )
  onRule.unique(
    variables.map((x) => x.id),
    'variables',
    '变量',
    'variable_id',
  )
  onRule.unique(
    rules.map((x) => x.id),
    'rules',
    '规则',
    'rule_id',
  )
  const seenWidgets = new Set<string>()
  for (const item of placed) {
    if (seenWidgets.has(item.widget.id)) {
      onPage.add('ID_DUPLICATE', `组件编号“${item.widget.id}”重复`, item.path, {
        widget_id: item.widget.id,
      })
    }
    seenWidgets.add(item.widget.id)
  }

  // 空页与空面板检测（草稿允许，保存时拒绝）
  if (pages.length === 0) {
    onPage.add('EMPTY_PAGE', '还没有页面', 'pages', { draft_ok: true })
  }
  pages.forEach((pg, i) => {
    if ((pg.widgets ?? []).length === 0) {
      onPage.add('EMPTY_PAGE', `页面“${pg.title}”还没有组件`, `pages.${i}`, {
        page_id: pg.id,
        draft_ok: true,
      })
    }
  })
  panels.forEach((pn, i) => {
    if ((pn.widgets ?? []).length === 0) {
      onPage.add('EMPTY_PAGE', `面板“${pn.title}”还没有组件`, `panels.${i}`, { draft_ok: true })
    }
  })

  const reaches = (variable: Variable, item: PlacedWidget): boolean => {
    if (variable.scope.kind !== 'page') return true
    const targetPage = variable.scope.page_id
    if (item.pageId !== null) return item.pageId === targetPage
    const panelOpeners = item.panelId ? openers.get(item.panelId) : undefined
    return panelOpeners !== undefined && panelOpeners.size === 1 && panelOpeners.has(targetPage)
  }

  const needOutput = (
    item: PlacedWidget,
    outputId: string,
    path: string,
    found: IssueCollector,
  ): Output | undefined => {
    const out = planOutput(item.plan, outputId)
    if (!out) {
      found.add('OUTPUT_DANGLING', `${item.name}绑定的输出不存在`, path)
    }
    return out
  }

  const needVariable = (
    item: PlacedWidget,
    variableId: string,
    path: string,
    found: IssueCollector,
  ): Variable | undefined => {
    const variable = variableMap.get(variableId)
    if (!variable) {
      found.add('REF_DANGLING', `${item.name}使用的变量不存在`, path, { variable_id: variableId })
    } else if (!reaches(variable, item)) {
      found.add('SCOPE_VIOLATION', `“${variable.label}”只属于另一页，不能用在${item.name}`, path, {
        variable_id: variableId,
      })
    }
    return variable
  }

  // 组件逐个检查
  for (const item of placed) {
    const widget = item.widget
    const found = onPage.at(item.path, {
      widget_id: widget.id,
      ...(item.pageId ? { page_id: item.pageId } : {}),
    })
    const binding = widgetBinding(widget)
    if (item.unbound) {
      found.add('WIDGET_UNBOUND', `${item.name}还没有选择数据`, 'binding', { draft_ok: true })
    } else if (binding && !item.plan) {
      found.add('OUTPUT_DANGLING', `${item.name}绑定的计划不存在`, 'binding.plan_id', {
        plan_id: binding.plan_id,
      })
    } else if (widget.type === 'kpi' && widget.binding && item.plan) {
      const bound = found.of({ plan_id: item.plan.id })
      const out = needOutput(item, widget.binding.value, 'binding.value', bound)
      if (out && (out.role !== 'metric' || !NUMERIC_TYPES.has(out.type))) {
        bound.add('TYPE_MISMATCH', `${item.name}需要一个数值，“${out.label}”不是数值`, 'binding.value')
      }
      if (!item.plan.totals) {
        bound.add(
          'TOTAL_MISSING',
          `${item.name}要显示总计，但计划“${item.plan.title}”没有总计`,
          'binding.rows',
        )
      }
    } else if ((widget.type === 'chart' || widget.type === 'donut') && widget.binding && item.plan) {
      const bound = found.of({ plan_id: item.plan.id })
      const cat = needOutput(item, widget.binding.category, 'binding.category', bound)
      if (cat && cat.role !== 'dimension') {
        bound.add(
          'TYPE_MISMATCH',
          `${item.name}的分类不能用“${cat.label}”，请选择分组字段`,
          'binding.category',
        )
      }
      bound.unique(widget.binding.values, 'binding.values', '数值')
      widget.binding.values.forEach((outputId, idx) => {
        const out = needOutput(item, outputId, `binding.values.${idx}`, bound)
        if (out && (out.role !== 'metric' || !NUMERIC_TYPES.has(out.type))) {
          bound.add('TYPE_MISMATCH', `${item.name}的数值不能用“${out.label}”`, `binding.values.${idx}`)
        }
      })
      if (item.plan.mode === 'detail' || (item.plan.dimensions ?? []).length > 1) {
        bound.add(
          'TYPE_MISMATCH',
          `${item.name}需要只有一个分组字段的统计，不能用“${item.plan.title}”`,
          'binding.plan_id',
        )
      }
    } else if (widget.type === 'table' && widget.binding && item.plan) {
      const bound = found.of({ plan_id: item.plan.id })
      bound.unique(widget.binding.columns, 'binding.columns', '列')
      widget.binding.columns.forEach((outputId, idx) => {
        needOutput(item, outputId, `binding.columns.${idx}`, bound)
      })
    }

    if (widget.type === 'heading' && widget.props.caliber_id) {
      if (!caliberMap.has(widget.props.caliber_id)) {
        found.add('REF_DANGLING', `${item.name}引用的口径不存在`, 'props.caliber_id', {
          caliber_id: widget.props.caliber_id,
        })
      }
    }

    // 筛选控件变量校验
    let controls: { variableId: string; want: VariableType; path: string }[] = []
    if (widget.type === 'filter_bar') {
      controls = widget.props.controls.map((c, idx) => ({
        variableId: c.variable_id,
        want: CONTROL_VARIABLE_TYPES[c.kind] ?? 'member',
        path: `props.controls.${idx}.variable_id`,
      }))
      found.unique(
        controls.map((c) => c.variableId),
        'props.controls',
        '控件的变量',
      )
    } else if (widget.type === 'select_filter' || widget.type === 'segment_filter') {
      controls = [{ variableId: widget.props.variable_id, want: 'member', path: 'props.variable_id' }]
    } else if (widget.type === 'search_box') {
      controls = [{ variableId: widget.props.variable_id, want: 'search', path: 'props.variable_id' }]
    }
    for (const ctrl of controls) {
      const variable = needVariable(item, ctrl.variableId, ctrl.path, found)
      if (variable && variable.type !== ctrl.want) {
        found.add(
          'TYPE_MISMATCH',
          `${item.name}的控件用于${VARIABLE_KIND_NAMES[ctrl.want]}，“${variable.label}”是${VARIABLE_KIND_NAMES[variable.type]}`,
          ctrl.path,
        )
      }
    }

    // 高亮变量校验
    const highlightVarId =
      widget.type === 'chart' || widget.type === 'donut' || widget.type === 'table'
        ? widget.props.highlight_variable_id
        : null
    if (highlightVarId) {
      const variable = needVariable(item, highlightVarId, 'props.highlight_variable_id', found)
      if (variable && item.plan) {
        const names =
          widget.type === 'table'
            ? (widget.binding?.columns ?? [])
            : widget.type === 'chart' || widget.type === 'donut'
              ? widget.binding
                ? [widget.binding.category]
                : []
              : []
        const nonMetricTypes = new Set<OutputType>()
        for (const id of names) {
          const out = planOutput(item.plan, id)
          if (out && out.role !== 'metric') nonMetricTypes.add(out.type)
        }
        const accepts = ACCEPTS_OUTPUT_TYPES[variable.type]
        if (nonMetricTypes.size > 0 && ![...nonMetricTypes].some((t) => accepts.has(t))) {
          found.add(
            'TYPE_MISMATCH',
            `${item.name}不能按“${variable.label}”高亮，两者类型不同`,
            'props.highlight_variable_id',
          )
        }
      }
    }
  }

  // 变量检查
  const needParam = (
    item: PlacedWidget,
    paramId: string,
    variable: Variable,
    found: IssueCollector,
  ): void => {
    const binding = widgetBinding(item.widget)
    if (item.unbound || (binding && !item.plan)) return
    const planExtra: OwnerIds = item.plan ? { plan_id: item.plan.id } : {}
    const param = planParam(item.plan, paramId)
    if (!param) {
      found.add('PARAM_MISSING', `“${variable.label}”要控制的参数，${item.name}并没有`, 'param_id', planExtra)
    } else if (param.type !== variable.type) {
      found.add(
        'TYPE_MISMATCH',
        `“${variable.label}”是${VARIABLE_KIND_NAMES[variable.type]}，不能控制${item.name}的${VARIABLE_KIND_NAMES[param.type]}参数`,
        'param_id',
        planExtra,
      )
    } else if (variable.default !== null && variable.default !== undefined) {
      if (param.type === 'time_window') {
        const problem = windowProblem(variable.default as RelativeWindow | AbsoluteWindow, (param as TimeParam).allow)
        if (problem) {
          found.add(
            'PARAM_INVALID',
            `“${variable.label}”的默认时间超出${item.name}允许的范围：${problem}`,
            'param_id',
            planExtra,
          )
        }
      } else if (param.type === 'member') {
        const maxItems = (param as MemberParam).allow?.max_items ?? 50
        if ((variable.default as string[]).length > maxItems) {
          found.add(
            'PARAM_INVALID',
            `“${variable.label}”的默认成员超过${item.name}允许的上限 ${maxItems}`,
            'param_id',
            planExtra,
          )
        }
      } else if (param.type === 'search') {
        const maxLen = (param as SearchParam).allow?.max_length ?? 50
        if ((variable.default as string).length > maxLen) {
          found.add(
            'PARAM_INVALID',
            `“${variable.label}”的默认检索词超过${item.name}允许的长度 ${maxLen}`,
            'param_id',
            planExtra,
          )
        }
      }
    }
  }

  variables.forEach((variable, i) => {
    const found = onRule.at(`variables.${i}`, { variable_id: variable.id })
    if (variable.scope.kind === 'page' && !pageIds.has(variable.scope.page_id)) {
      found.add('REF_DANGLING', `“${variable.label}”所属的页面不存在`, 'scope.page_id', {
        page_id: variable.scope.page_id,
      })
      return
    }
    if (variable.type === 'member') {
      const source = variable.members_from
      const plan = planMap.get(source.plan_id) ?? null
      const param = planParam(plan, source.param_id)
      if (!param) {
        found.add('PARAM_MISSING', `“${variable.label}”的候选值来源不存在`, 'members_from', {
          plan_id: source.plan_id,
        })
      } else if (param.type !== 'member') {
        found.add('TYPE_MISMATCH', `“${variable.label}”的候选值要取自成员参数`, 'members_from', {
          plan_id: source.plan_id,
        })
      }
    }
    const targets = variable.targets ?? []
    found.unique(
      targets.map((t) => `${t.widget_id} ${t.param_id}`),
      'targets',
      '控制目标',
    )
    targets.forEach((target, j) => {
      const here = found.at(`targets.${j}`, { widget_id: target.widget_id })
      const item = widgetMap.get(target.widget_id)
      if (!item) {
        here.add('REF_DANGLING', `“${variable.label}”控制的组件不存在`, 'widget_id')
        return
      }
      if (!reaches(variable, item)) {
        here.add(
          'SCOPE_VIOLATION',
          `“${variable.label}”只属于一页，不能控制其他页的${item.name}`,
          'widget_id',
        )
      }
      needParam(item, target.param_id, variable, here)
    })
  })

  // 同组件同参数不可被多个变量控制
  const paramOwner = new Map<string, Variable>()
  variables.forEach((variable, i) => {
    ;(variable.targets ?? []).forEach((target, j) => {
      const key = `${target.widget_id}\0${target.param_id}`
      const first = paramOwner.get(key)
      if (!first) {
        paramOwner.set(key, variable)
      } else if (first !== variable) {
        const item = widgetMap.get(target.widget_id)
        const name = item ? item.name : '同一组件'
        onRule.add(
          'PARAM_CONFLICT',
          `${name}的同一个条件同时被“${first.label}”和“${variable.label}”控制`,
          `variables.${i}.targets.${j}`,
          { variable_id: variable.id, widget_id: target.widget_id },
        )
      }
    })
  })

  // 规则检查
  const rowValue = (
    item: PlacedWidget,
    outputId: string,
    want: VariableType | null,
    path: string,
    found: IssueCollector,
  ): void => {
    if (item.unbound || !item.plan) return
    const out = planOutput(item.plan, outputId)
    if (!out) {
      found.add('OUTPUT_DANGLING', `${item.name}没有这个输出，点击时取不到值`, path)
    } else if (want && (out.role === 'metric' || !ACCEPTS_OUTPUT_TYPES[want].has(out.type))) {
      found.add(
        'TYPE_MISMATCH',
        `${item.name}的“${out.label}”不能作为${VARIABLE_KIND_NAMES[want]}条件`,
        path,
      )
    }
  }

  const actionAllowed = (rule: Rule, item: PlacedWidget): boolean => {
    if (item.widget.type === 'action') {
      const kind = item.widget.props.kind ?? 'refresh'
      return kind === 'refresh' ? rule.do.action === 'refresh' : rule.do.action === 'go_to_page'
    }
    if (rule.on.event === 'reset') return rule.do.action === 'reset_variables'
    return true
  }

  rules.forEach((rule, i) => {
    const found = onRule.at(`rules.${i}`, { rule_id: rule.id })
    const item = widgetMap.get(rule.on.widget_id)
    if (!item) {
      found.add('REF_DANGLING', '触发交互的组件不存在', 'on.widget_id', {
        widget_id: rule.on.widget_id,
      })
      return
    }
    const scoped = found.of({ widget_id: item.widget.id })
    if (WIDGET_EVENTS[item.widget.type] !== rule.on.event) {
      scoped.add('EVENT_UNSUPPORTED', `${item.name}不支持这个事件`, 'on.event')
      return
    }
    if (!actionAllowed(rule, item)) {
      scoped.add('EVENT_UNSUPPORTED', `${item.name}不能触发这个动作`, 'do.action')
      return
    }
    const action = rule.do
    if (action.action === 'set_variable') {
      const variable = needVariable(item, action.variable_id, 'do.variable_id', scoped)
      rowValue(item, action.from_output, variable ? variable.type : null, 'do.from_output', scoped)
    } else if (action.action === 'reset_variables') {
      scoped.unique(action.variable_ids, 'do.variable_ids', '变量', 'variable_id')
      action.variable_ids.forEach((varId, idx) => {
        needVariable(item, varId, `do.variable_ids.${idx}`, scoped)
      })
    } else if (action.action === 'open_panel') {
      if (!panelIds.has(action.panel_id)) {
        scoped.add('REF_DANGLING', `${item.name}要打开的面板不存在`, 'do.panel_id')
        return
      }
      if (action.title_output) {
        rowValue(item, action.title_output, null, 'do.title_output', scoped)
      }
      if (action.back && !widgetMap.has(action.back.focus_widget_id)) {
        scoped.add('REF_DANGLING', '关闭面板后要回到的组件不存在', 'do.back.focus_widget_id')
      }
      const entries = action.map ?? []
      const counts = new Map<string, number>()
      for (const entry of entries) {
        const key = `${entry.widget_id}\0${entry.param_id}`
        counts.set(key, (counts.get(key) ?? 0) + 1)
      }
      entries.forEach((entry, idx) => {
        const spot = `do.map.${idx}`
        const key = `${entry.widget_id}\0${entry.param_id}`
        if ((counts.get(key) ?? 0) > 1) {
          counts.set(key, 0)
          scoped.add('PARAM_CONFLICT', '同一个参数传了两次', spot)
        }
        const target = widgetMap.get(entry.widget_id)
        if (!target) {
          scoped.add('REF_DANGLING', '要传值的组件不存在', `${spot}.widget_id`)
          return
        }
        if (target.panelId !== action.panel_id) {
          scoped.add('SCOPE_VIOLATION', `${target.name}不在这个面板里，不能传值`, `${spot}.widget_id`)
          return
        }
        if (target.unbound || !target.plan) return
        const param = planParam(target.plan, entry.param_id)
        if (!param) {
          scoped.add('PARAM_MISSING', `${target.name}没有要传入的参数`, `${spot}.param_id`)
        } else if (entry.from_output) {
          rowValue(item, entry.from_output, param.type, `${spot}.from_output`, scoped)
        } else if (!item.unbound && item.plan) {
          const source = planParam(item.plan, entry.from_param ?? '')
          if (!source) {
            scoped.add('PARAM_MISSING', `${item.name}没有要传出的参数`, `${spot}.from_param`)
          } else if (source.type !== param.type) {
            scoped.add('TYPE_MISMATCH', '传出和传入的参数类型不同', `${spot}.from_param`)
          }
        }
      })
    } else if (action.action === 'go_to_page' && !pageIds.has(action.page_id)) {
      scoped.add('REF_DANGLING', `${item.name}要打开的页面不存在`, 'do.page_id', {
        page_id: action.page_id,
      })
    }
  })

  return [...analysisIssues, ...onPage.issues, ...onRule.issues]
}

// ---------------------------------------------------------------- 对外校验入口

function wrapSingle<T>(value: T | null, issues: DefinitionIssue[]): ValidationResult<T> {
  const canWriteDraft = value !== null && issues.every((x) => Boolean(x.draft_ok))
  const canSave = value !== null && issues.length === 0
  return { ok: canSave, canWriteDraft, canSave, value, issues }
}

/** 校验分析定义（体积/数量上限 + JSON Schema 结构 + 分析内部引用与禁止跨源）。 */
export function validateAnalysis(raw: unknown): ValidationResult<Analysis> {
  const limitIssues = checkSingleLimits('analysis', raw)
  if (limitIssues.length > 0) return wrapSingle<Analysis>(null, limitIssues)
  const structureIssues = validateStructure('analysis', raw, analysisSchemaValidator)
  if (structureIssues.length > 0) return wrapSingle<Analysis>(null, structureIssues)
  const analysis = raw as Analysis
  return wrapSingle(analysis, checkAnalysisReferences(analysis))
}

/** 校验页面定义（体积/组件上限 + JSON Schema 结构 + 页/面板/组件编号唯一性与空页检查）。 */
export function validatePage(raw: unknown): ValidationResult<PageDoc> {
  const limitIssues = checkSingleLimits('page', raw)
  if (limitIssues.length > 0) return wrapSingle<PageDoc>(null, limitIssues)
  const structureIssues = validateStructure('page', raw, pageSchemaValidator)
  if (structureIssues.length > 0) return wrapSingle<PageDoc>(null, structureIssues)
  const page = raw as PageDoc
  const found = new IssueCollector('page')
  const pages = page.pages ?? []
  const panels = page.panels ?? []
  found.unique(
    pages.map((x) => x.id),
    'pages',
    '页面',
    'page_id',
  )
  found.unique(
    panels.map((x) => x.id),
    'panels',
    '面板',
  )
  const seenWidgets = new Set<string>()
  pages.forEach((pg, i) => {
    const widgets = pg.widgets ?? []
    if (widgets.length === 0) {
      found.add('EMPTY_PAGE', `页面“${pg.title}”还没有组件`, `pages.${i}`, {
        page_id: pg.id,
        draft_ok: true,
      })
    }
    widgets.forEach((w, j) => {
      if (seenWidgets.has(w.id)) {
        found.add('ID_DUPLICATE', `组件编号“${w.id}”重复`, `pages.${i}.widgets.${j}`, {
          widget_id: w.id,
        })
      }
      seenWidgets.add(w.id)
    })
  })
  panels.forEach((pn, i) => {
    const widgets = pn.widgets ?? []
    if (widgets.length === 0) {
      found.add('EMPTY_PAGE', `面板“${pn.title}”还没有组件`, `panels.${i}`, { draft_ok: true })
    }
    widgets.forEach((w, j) => {
      if (seenWidgets.has(w.id)) {
        found.add('ID_DUPLICATE', `组件编号“${w.id}”重复`, `panels.${i}.widgets.${j}`, {
          widget_id: w.id,
        })
      }
      seenWidgets.add(w.id)
    })
  })
  if (pages.length === 0) {
    found.add('EMPTY_PAGE', '还没有页面', 'pages', { draft_ok: true })
  }
  return wrapSingle(page, found.issues)
}

/** 校验交互定义（体积上限 + JSON Schema 结构 + 变量/规则编号唯一性与参数冲突检查）。 */
export function validateInteraction(raw: unknown): ValidationResult<Interaction> {
  const limitIssues = checkSingleLimits('interaction', raw)
  if (limitIssues.length > 0) return wrapSingle<Interaction>(null, limitIssues)
  const structureIssues = validateStructure('interaction', raw, interactionSchemaValidator)
  if (structureIssues.length > 0) return wrapSingle<Interaction>(null, structureIssues)
  const interaction = raw as Interaction
  const found = new IssueCollector('interaction')
  const variables = interaction.variables ?? []
  const rules = interaction.rules ?? []
  found.unique(
    variables.map((x) => x.id),
    'variables',
    '变量',
    'variable_id',
  )
  found.unique(
    rules.map((x) => x.id),
    'rules',
    '规则',
    'rule_id',
  )
  const owner = new Map<string, Variable>()
  variables.forEach((variable, i) => {
    const targets = variable.targets ?? []
    found
      .at(`variables.${i}`, { variable_id: variable.id })
      .unique(
        targets.map((t) => `${t.widget_id} ${t.param_id}`),
        'targets',
        '控制目标',
      )
    targets.forEach((target, j) => {
      const key = `${target.widget_id}\0${target.param_id}`
      const first = owner.get(key)
      if (!first) {
        owner.set(key, variable)
      } else if (first !== variable) {
        found.add(
          'PARAM_CONFLICT',
          `同一组件的同一个条件同时被“${first.label}”和“${variable.label}”控制`,
          `variables.${i}.targets.${j}`,
          { variable_id: variable.id, widget_id: target.widget_id },
        )
      }
    })
  })
  return wrapSingle(interaction, found.issues)
}

/**
 * 联合校验三类定义：先检查总体限额和各自结构，第 1 步全通过后再执行第 2 步跨文档引用校验。
 */
export function validateBundle(
  analysis: unknown,
  page: unknown,
  interaction: unknown,
): BundleValidationResult {
  const limitIssues = checkBundleLimits(analysis, page, interaction)
  if (limitIssues.length > 0) {
    return {
      ok: false,
      canWriteDraft: false,
      canSave: false,
      analysis: null,
      page: null,
      interaction: null,
      issues: limitIssues,
    }
  }
  const structureIssues = [
    ...validateStructure('analysis', analysis, analysisSchemaValidator),
    ...validateStructure('page', page, pageSchemaValidator),
    ...validateStructure('interaction', interaction, interactionSchemaValidator),
  ]
  if (structureIssues.length > 0) {
    return {
      ok: false,
      canWriteDraft: false,
      canSave: false,
      analysis: null,
      page: null,
      interaction: null,
      issues: structureIssues,
    }
  }
  const a = analysis as Analysis
  const p = page as PageDoc
  const i = interaction as Interaction
  const issues = checkBundleReferences(a, p, i)
  const canWriteDraft = issues.every((x) => Boolean(x.draft_ok))
  const canSave = issues.length === 0
  return {
    ok: canSave,
    canWriteDraft,
    canSave,
    analysis: a,
    page: p,
    interaction: i,
    issues,
  }
}
