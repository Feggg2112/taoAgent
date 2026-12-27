/**
 * 基于 `ajv/dist/2020` 编译三类定义的 JSON Schema。
 *
 * 契约文件由后端导出至 `src/contract/{analysis,page,interaction}.schema.json`，
 * 其中保留了 OpenAPI 的 `discriminator` 关键字；编译前按与后端 `tao/definitions/schema.py`
 * 一致的规则剥离同级 `oneOf` 的 `discriminator`，确保 Ajv 严格模式零报错。
 */

import Ajv2020 from 'ajv/dist/2020'
import type { AnySchemaObject, ValidateFunction } from 'ajv/dist/2020'

import rawAnalysisSchema from '../contract/analysis.schema.json'
import rawInteractionSchema from '../contract/interaction.schema.json'
import rawPageSchema from '../contract/page.schema.json'
import type { Analysis, DocumentKind, Interaction, PageDoc } from './types'

/**
 * 递归剥离与 `oneOf` 同级的 OpenAPI `discriminator` 关键字，
 * 避免误删同名业务字段并让 Ajv 严格模式顺利编译。
 */
export function stripDiscriminator<T>(node: T): T {
  if (Array.isArray(node)) {
    return node.map((item) => stripDiscriminator(item)) as unknown as T
  }
  if (node !== null && typeof node === 'object') {
    const record = node as Record<string, unknown>
    const hasOneOf = Object.prototype.hasOwnProperty.call(record, 'oneOf')
    const out: Record<string, unknown> = {}
    for (const [key, value] of Object.entries(record)) {
      if (key === 'discriminator' && hasOneOf) continue
      out[key] = stripDiscriminator(value)
    }
    return out as T
  }
  return node
}

function toDraft2020(raw: Record<string, unknown>): AnySchemaObject {
  return {
    $schema: 'https://json-schema.org/draft/2020-12/schema',
    ...stripDiscriminator(raw),
  }
}

/** 去除 `discriminator` 后的三类 JSON Schema（Draft 2020-12）。 */
export const PROTOCOL_SCHEMAS: Record<DocumentKind, AnySchemaObject> = {
  analysis: toDraft2020(rawAnalysisSchema as Record<string, unknown>),
  page: toDraft2020(rawPageSchema as Record<string, unknown>),
  interaction: toDraft2020(rawInteractionSchema as Record<string, unknown>),
}

const ajv = new Ajv2020({
  allErrors: true,
  // 契约 Schema 含 Pydantic 导出的 default/title/description，保持严格校验并允许标准注解
  strict: true,
  allowUnionTypes: true,
})

/** 已编译的分析定义结构校验器。 */
export const analysisSchemaValidator: ValidateFunction<Analysis> = ajv.compile<Analysis>(
  PROTOCOL_SCHEMAS.analysis,
)

/** 已编译的页面定义结构校验器。 */
export const pageSchemaValidator: ValidateFunction<PageDoc> = ajv.compile<PageDoc>(
  PROTOCOL_SCHEMAS.page,
)

/** 已编译的交互定义结构校验器。 */
export const interactionSchemaValidator: ValidateFunction<Interaction> = ajv.compile<Interaction>(
  PROTOCOL_SCHEMAS.interaction,
)
