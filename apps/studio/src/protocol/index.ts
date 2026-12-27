/** 三类查询与页面协议的类型、JSON Schema 与校验器统一出口。 */

export * from './types'
export {
  PROTOCOL_SCHEMAS,
  analysisSchemaValidator,
  interactionSchemaValidator,
  pageSchemaValidator,
  stripDiscriminator,
} from './schema'
export {
  checkAnalysisReferences,
  checkBundleReferences,
  findIssuesByRule,
  hasRule,
  isRuleIssue,
  parseSchemaVersion,
  validateAnalysis,
  validateBundle,
  validateInteraction,
  validatePage,
  windowProblem,
} from './validate'
