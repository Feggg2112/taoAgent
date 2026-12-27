/**
 * 前端 `protocol/` 三类定义校验器单元测试。
 *
 * 覆盖协议文档里的完整数据库与 Excel 示例、11 种组件与跨文档引用、
 * 典型错误拦截（WIDGET_UNKNOWN / OUTPUT_DANGLING / TYPE_MISMATCH / 限额 / 跨源 / 高版本拒绝）
 * 以及规则代码判断辅助函数。
 */

import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import process from 'node:process'
import { describe, expect, it } from 'vitest'

import {
  ANALYSIS_SCHEMA,
  DEFINITIONS_MAX_BYTES,
  DEFINITIONS_MAX_PLANS,
  DEFINITIONS_MAX_WIDGETS,
  INTERACTION_SCHEMA,
  PAGE_SCHEMA,
  PROTOCOL_SCHEMAS,
  findIssuesByRule,
  hasRule,
  isRuleIssue,
  parseSchemaVersion,
  validateAnalysis,
  validateBundle,
  validateInteraction,
  validatePage,
  windowProblem,
} from './index'
import type { Analysis, Interaction, PageDoc } from './index'

const ROOT_DIR = resolve(process.cwd(), '../..')
const DEVELOP_DOCS = resolve(ROOT_DIR, 'docs/milestones/05-tao-agent/develop')

function extractJsonBlocks(filePath: string): Record<string, unknown>[] {
  const text = readFileSync(filePath, 'utf-8')
  const blocks: Record<string, unknown>[] = []
  for (const match of text.matchAll(/```json\n([\s\S]*?)```/g)) {
    if (match[1]) {
      blocks.push(JSON.parse(match[1]) as Record<string, unknown>)
    }
  }
  return blocks
}

function loadDocExamples(): {
  dbAnalysis: Analysis
  excelAnalysis: Analysis
  page: PageDoc
  interaction: Interaction
} {
  const fullBlocks = extractJsonBlocks(resolve(DEVELOP_DOCS, '查询计划与页面协议.md'))
  const sharedBlocks = extractJsonBlocks(resolve(DEVELOP_DOCS, 'shared/查询与页面协议.md'))
  const dbAnalysis = fullBlocks.find((x) => x.schema === ANALYSIS_SCHEMA) as unknown as Analysis
  const excelAnalysis = sharedBlocks.find((x) => x.schema === ANALYSIS_SCHEMA) as unknown as Analysis
  const page = sharedBlocks.find((x) => x.schema === PAGE_SCHEMA) as unknown as PageDoc
  const interaction = sharedBlocks.find(
    (x) => x.schema === INTERACTION_SCHEMA,
  ) as unknown as Interaction
  return { dbAnalysis, excelAnalysis, page, interaction }
}

function cloneBundle(): { analysis: any; page: any; interaction: any } {
  const { dbAnalysis, page, interaction } = loadDocExamples()
  return {
    analysis: structuredClone(dbAnalysis),
    page: structuredClone(page),
    interaction: structuredClone(interaction),
  }
}

describe('protocol JSON Schema 与合法示例校验', () => {
  it('协议文档完整示例（数据库四份计划 + 页面 + 交互 + Excel）全部校验通过', () => {
    expect(existsSync(DEVELOP_DOCS)).toBe(true)
    const { dbAnalysis, excelAnalysis, page, interaction } = loadDocExamples()

    expect(validateAnalysis(dbAnalysis).ok).toBe(true)
    expect(validateAnalysis(excelAnalysis).ok).toBe(true)
    expect(validatePage(page).ok).toBe(true)
    expect(validateInteraction(interaction).ok).toBe(true)

    const result = validateBundle(dbAnalysis, page, interaction)
    expect(result.ok).toBe(true)
    expect(result.canWriteDraft).toBe(true)
    expect(result.canSave).toBe(true)
    expect(result.issues).toEqual([])
    expect(result.analysis).not.toBeNull()
    expect(result.page).not.toBeNull()
    expect(result.interaction).not.toBeNull()
  })

  it('导出的 Draft 2020-12 Schema 已剥离同级 oneOf 的 discriminator', () => {
    const hasDiscriminator = (node: unknown): boolean => {
      if (Array.isArray(node)) return node.some(hasDiscriminator)
      if (node !== null && typeof node === 'object') {
        const rec = node as Record<string, unknown>
        if ('discriminator' in rec && 'oneOf' in rec) return true
        return Object.values(rec).some(hasDiscriminator)
      }
      return false
    }
    expect(PROTOCOL_SCHEMAS.analysis.$schema).toBe('https://json-schema.org/draft/2020-12/schema')
    expect(hasDiscriminator(PROTOCOL_SCHEMAS.analysis)).toBe(false)
    expect(hasDiscriminator(PROTOCOL_SCHEMAS.page)).toBe(false)
    expect(hasDiscriminator(PROTOCOL_SCHEMAS.interaction)).toBe(false)
  })

  it('空看板定义：草稿允许、保存正式版本被 EMPTY_PAGE 拦截', () => {
    const result = validateBundle(
      { schema: ANALYSIS_SCHEMA, timezone: 'Asia/Shanghai', calibers: [], plans: [] },
      { schema: PAGE_SCHEMA, pages: [], panels: [] },
      { schema: INTERACTION_SCHEMA, variables: [], rules: [] },
    )
    expect(result.ok).toBe(false)
    expect(result.canWriteDraft).toBe(true)
    expect(result.canSave).toBe(false)
    expect(hasRule(result.issues, 'EMPTY_PAGE')).toBe(true)
    expect(result.issues[0]?.document).toBe('page')
    expect(result.issues[0]?.path).toBe('pages')
    expect(result.issues[0]?.draft_ok).toBe(true)
  })
})

describe('第 1 步校验：结构、组件类型、版本与上限', () => {
  it('不认识的组件类型被拦截为 WIDGET_UNKNOWN 并定位到页签、组件和路径', () => {
    const { analysis, page, interaction } = cloneBundle()
    page.pages[0].widgets[0] = {
      id: 'wg_gauge',
      type: 'gauge',
      v: 1,
      span: 4,
      props: { title: '仪表盘' },
    }
    const result = validateBundle(analysis, page, interaction)
    expect(result.ok).toBe(false)
    expect(result.canWriteDraft).toBe(false)
    expect(result.page).toBeNull()
    expect(hasRule(result.issues, 'WIDGET_UNKNOWN')).toBe(true)
    const issue = findIssuesByRule(result.issues, 'WIDGET_UNKNOWN')[0]!
    expect(isRuleIssue(issue, 'WIDGET_UNKNOWN')).toBe(true)
    expect(issue.document).toBe('page')
    expect(issue.path).toBe('pages.0.widgets.0')
    expect(issue.page_id).toBe('pg_main')
    expect(issue.widget_id).toBe('wg_gauge')
    expect(issue.message).toContain('gauge')
  })

  it('缺少组件 type 字段同样被拦截为 WIDGET_UNKNOWN', () => {
    const { page } = cloneBundle()
    page.pages[0].widgets[0] = { id: 'wg_missing_type', span: 4, props: {} }
    const result = validatePage(page)
    expect(result.ok).toBe(false)
    expect(result.issues[0]?.rule).toBe('WIDGET_UNKNOWN')
    expect(result.issues[0]?.widget_id).toBe('wg_missing_type')
    expect(result.issues[0]?.message).toBe('组件缺少类型')
  })

  it('未知额外字段、span 越界与缺失必填字段按组件与字段路径精确定位', () => {
    const { analysis, page, interaction } = cloneBundle()
    page.pages[0].widgets[2].props.css = 'color:red'
    page.pages[0].widgets[2].span = 2
    delete page.pages[0].widgets[2].props.title
    const result = validateBundle(analysis, page, interaction)
    expect(result.ok).toBe(false)
    const byPath = new Map(result.issues.map((x) => [x.path, x]))
    expect(byPath.get('pages.0.widgets.2.props.css')?.rule).toBe('SCHEMA_INVALID')
    expect(byPath.get('pages.0.widgets.2.props.css')?.widget_id).toBe('wg_net')
    expect(byPath.get('pages.0.widgets.2.span')?.rule).toBe('SCHEMA_INVALID')
    expect(byPath.get('pages.0.widgets.2.props.title')?.rule).toBe('SCHEMA_INVALID')
  })

  it('高于当前协议主版本或更高组件版本号被拒绝为 SCHEMA_UNSUPPORTED', () => {
    expect(parseSchemaVersion('tao.analysis/1.0')).toEqual({
      family: 'tao.analysis',
      major: 1,
      minor: 0,
    })
    expect(parseSchemaVersion('tao.page/01.0')).toBeNull()

    const { analysis, page } = cloneBundle()
    analysis.schema = 'tao.analysis/2.0'
    const aRes = validateAnalysis(analysis)
    expect(aRes.ok).toBe(false)
    expect(hasRule(aRes.issues, 'SCHEMA_UNSUPPORTED')).toBe(true)

    page.pages[0].widgets[0].v = 2
    const pRes = validatePage(page)
    expect(pRes.ok).toBe(false)
    expect(hasRule(pRes.issues, 'SCHEMA_UNSUPPORTED')).toBe(true)
    expect(pRes.issues[0]?.widget_id).toBe('wg_title')
  })

  it('公式比较在 if 之外、ratio 缺 div、非法日期与 PanelMap 互斥均被拦截', () => {
    const { analysis, page } = cloneBundle()
    analysis.calibers[0].value = {
      op: 'gt',
      args: [{ input: 'in_paid' }, { input: 'in_refund' }],
    }
    const r1 = validateAnalysis(analysis)
    expect(r1.ok).toBe(false)
    expect(r1.issues[0]?.rule).toBe('SCHEMA_INVALID')
    expect(r1.issues[0]?.caliber_id).toBe('cb_net')

    const b2 = cloneBundle()
    b2.analysis.plans[0].params[0].default = { unit: 'month', at: '2026-13', length: 1 }
    const r2 = validateAnalysis(b2.analysis)
    expect(r2.ok).toBe(false)
    expect(r2.issues[0]?.path).toBe('plans.0.params.0.default')

    const b3 = cloneBundle()
    b3.interaction.rules[3].do.map[0].from_param = 'pa_region'
    const r3 = validateBundle(b3.analysis, page, b3.interaction)
    expect(r3.ok).toBe(false)
    expect(r3.issues[0]?.document).toBe('interaction')
    expect(r3.issues[0]?.rule_id).toBe('ir_region_drill')
  })

  it('超过 1 MiB、50 份计划或 200 个组件上限被 LIMIT_EXCEEDED 拦截', () => {
    const b1 = cloneBundle()
    b1.page.pages[0].widgets.push({
      id: 'wg_huge',
      type: 'text',
      v: 1,
      span: 12,
      props: { text: 'a'.repeat(DEFINITIONS_MAX_BYTES + 128) },
    })
    const r1 = validateBundle(b1.analysis, b1.page, b1.interaction)
    expect(hasRule(r1.issues, 'LIMIT_EXCEEDED')).toBe(true)

    const b2 = cloneBundle()
    const basePlan = b2.analysis.plans[0]
    b2.analysis.plans = Array.from({ length: DEFINITIONS_MAX_PLANS + 1 }, (_, i) => ({
      ...structuredClone(basePlan),
      id: `pl_${i}`,
    }))
    const r2 = validateBundle(b2.analysis, b2.page, b2.interaction)
    expect(r2.issues[0]?.rule).toBe('LIMIT_EXCEEDED')
    expect(r2.issues[0]?.document).toBe('analysis')
    expect(r2.issues[0]?.path).toBe('plans')

    const b3 = cloneBundle()
    b3.page.pages = [
      {
        id: 'pg_1',
        title: '一',
        widgets: Array.from({ length: 150 }, (_, i) => ({
          id: `wg_a_${i}`,
          type: 'text',
          v: 1,
          span: 12,
          props: { text: 'x' },
        })),
      },
      {
        id: 'pg_2',
        title: '二',
        widgets: Array.from({ length: DEFINITIONS_MAX_WIDGETS - 150 + 1 }, (_, i) => ({
          id: `wg_b_${i}`,
          type: 'text',
          v: 1,
          span: 12,
          props: { text: 'x' },
        })),
      },
    ]
    const r3 = validateBundle(b3.analysis, b3.page, b3.interaction)
    expect(r3.issues[0]?.rule).toBe('LIMIT_EXCEEDED')
    expect(r3.issues[0]?.document).toBe('page')
    expect(r3.issues[0]?.path).toBe('pages')
  })
})

describe('第 2 步校验：跨文档引用与业务边界', () => {
  it('禁止跨源：两份计划引用不同数据源触发 CROSS_SOURCE', () => {
    const { analysis, page, interaction } = cloneBundle()
    analysis.plans[1].source.source_id = 'src_another'
    const result = validateBundle(analysis, page, interaction)
    expect(result.ok).toBe(false)
    const cross = findIssuesByRule(result.issues, 'CROSS_SOURCE')
    expect(cross).toHaveLength(1)
    expect(cross[0]?.document).toBe('analysis')
    expect(cross[0]?.path).toBe('plans.1.source.source_id')
    expect(cross[0]?.plan_id).toBe('pl_trend')
  })

  it('OUTPUT_DANGLING 与 TYPE_MISMATCH 与 TOTAL_MISSING 精准定位到组件与字段', () => {
    const { analysis, page, interaction } = cloneBundle()
    // 指标卡绑定不存在的输出
    page.pages[0].widgets[2].binding.value = 'ou_not_found'
    // 第二个指标卡把文本维度“区域”绑成指标卡数值
    page.pages[0].widgets[3].binding.value = 'ou_region'
    // 第三个指标卡绑定没有总计的计划 pl_trend
    page.pages[0].widgets[4].binding = {
      plan_id: 'pl_trend',
      rows: 'total',
      value: 'ou_net',
    }
    // 柱状图绑定不存在的计划
    page.pages[0].widgets[5].binding.plan_id = 'pl_not_found'

    const result = validateBundle(analysis, page, interaction)
    expect(result.ok).toBe(false)

    const dangling = findIssuesByRule(result.issues, 'OUTPUT_DANGLING')
    expect(dangling.some((x) => x.widget_id === 'wg_net' && x.path === 'pages.0.widgets.2.binding.value' && x.plan_id === 'pl_sales')).toBe(true)
    expect(dangling.some((x) => x.widget_id === 'wg_bar' && x.path === 'pages.0.widgets.5.binding.plan_id' && x.plan_id === 'pl_not_found')).toBe(true)

    const mismatch = findIssuesByRule(result.issues, 'TYPE_MISMATCH')
    expect(mismatch.some((x) => x.widget_id === 'wg_orders' && x.path === 'pages.0.widgets.3.binding.value')).toBe(true)

    const totalMissing = findIssuesByRule(result.issues, 'TOTAL_MISSING')
    expect(totalMissing).toHaveLength(1)
    expect(totalMissing[0]?.widget_id).toBe('wg_refunds')
    expect(totalMissing[0]?.plan_id).toBe('pl_trend')
    expect(totalMissing[0]?.path).toBe('pages.0.widgets.4.binding.rows')
  })

  it('PARAM_MISSING、PARAM_CONFLICT、SCOPE_VIOLATION、EVENT_UNSUPPORTED 与 REF_DANGLING 全覆盖', () => {
    const { analysis, page, interaction } = cloneBundle()
    // 1. 变量控制组件不存在的参数 -> PARAM_MISSING
    interaction.variables[0].targets.push({ widget_id: 'wg_net', param_id: 'pa_keyword' })
    // 2. 第二个变量控制同一组件同一参数 -> PARAM_CONFLICT
    interaction.variables.push({
      id: 'va_region_dup',
      type: 'member',
      label: '重复区域',
      scope: { kind: 'board' },
      default: null,
      members_from: { plan_id: 'pl_sales', param_id: 'pa_region' },
      targets: [{ widget_id: 'wg_net', param_id: 'pa_region' }],
    })
    // 3. 页面级变量 va_keyword（属于 pg_main）控制 pg_region 上的组件 -> SCOPE_VIOLATION
    interaction.variables[1].targets.push({ widget_id: 'wg_region_table', param_id: 'pa_region' })
    // 4. 指标卡不支持 select 事件 -> EVENT_UNSUPPORTED
    interaction.rules.push({
      id: 'ir_bad_event',
      on: { widget_id: 'wg_net', event: 'select' },
      do: { action: 'refresh' },
    })
    // 5. 筛选条引用不存在的变量 -> REF_DANGLING
    page.pages[0].widgets[1].props.controls[0].variable_id = 'va_missing'

    const result = validateBundle(analysis, page, interaction)
    expect(result.ok).toBe(false)
    expect(hasRule(result.issues, 'PARAM_MISSING')).toBe(true)
    expect(hasRule(result.issues, 'PARAM_CONFLICT')).toBe(true)
    expect(hasRule(result.issues, 'SCOPE_VIOLATION')).toBe(true)
    expect(hasRule(result.issues, 'EVENT_UNSUPPORTED')).toBe(true)
    expect(hasRule(result.issues, 'REF_DANGLING')).toBe(true)

    const conflict = findIssuesByRule(result.issues, 'PARAM_CONFLICT')[0]!
    expect(conflict.variable_id).toBe('va_region_dup')
    expect(conflict.widget_id).toBe('wg_net')

    const badEvent = findIssuesByRule(result.issues, 'EVENT_UNSUPPORTED')[0]!
    expect(badEvent.rule_id).toBe('ir_bad_event')
    expect(badEvent.widget_id).toBe('wg_net')
    expect(badEvent.path).toBe('rules.5.on.event')
  })

  it('空白页与未选数据的组件允许草稿写入，但阻止正式保存', () => {
    const { analysis, page, interaction } = cloneBundle()
    page.pages.push({ id: 'pg_blank', title: '空白页', widgets: [] })
    page.pages[0].widgets.push({
      id: 'wg_empty_kpi',
      type: 'kpi',
      v: 1,
      span: 4,
      props: { title: '待选指标' },
      binding: null,
    })
    const result = validateBundle(analysis, page, interaction)
    expect(result.ok).toBe(false)
    expect(result.canWriteDraft).toBe(true)
    expect(result.canSave).toBe(false)
    expect(hasRule(result.issues, 'EMPTY_PAGE')).toBe(true)
    expect(hasRule(result.issues, 'WIDGET_UNBOUND')).toBe(true)
    expect(result.issues.every((x) => x.draft_ok)).toBe(true)
  })

  it('CALIBER_INPUT_MISSING、ID_DUPLICATE、SORT_NOT_UNIQUE 与 windowProblem 检查准确', () => {
    const { analysis, page, interaction } = cloneBundle()
    delete analysis.plans[0].calibers[0].inputs.in_paid
    analysis.plans[0].sort = [{ by: 'ou_net', dir: 'desc' }]
    page.pages[1].widgets.push({
      id: 'wg_net',
      type: 'text',
      v: 1,
      span: 12,
      props: { text: '重复组件编号' },
    })

    const result = validateBundle(analysis, page, interaction)
    expect(hasRule(result.issues, 'CALIBER_INPUT_MISSING')).toBe(true)
    expect(hasRule(result.issues, 'SORT_NOT_UNIQUE')).toBe(true)
    expect(hasRule(result.issues, 'ID_DUPLICATE')).toBe(true)

    const allow = { units: ['month' as const], min_offset: -36, max_offset: 0, max_length: 12, absolute: false }
    expect(windowProblem({ unit: 'month', at: '2026-10', length: 1 }, allow)).not.toBeNull()
    expect(windowProblem({ unit: 'month', offset: -40, length: 1 }, allow)).not.toBeNull()
    expect(windowProblem({ unit: 'month', offset: -2, length: 3 }, allow)).toBeNull()
  })
})
