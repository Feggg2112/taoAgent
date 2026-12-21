/** 多页看板页面协议（v1.0）统一导出入口。 */
export * from './types'
export * from './registry'
export { DASHBOARD_JSON_SCHEMA } from './schema'
export {
  analyzeDatasetChange,
  extractDatasetRefs,
  findNodeDependents,
  validateDashboardSchema,
} from './validator'
export {
  createSampleDataAdapter,
  SAMPLE_DASHBOARD_SCHEMA,
  SAMPLE_DATASET_DESCRIPTOR,
  SAMPLE_DATASET_ID,
} from './sample'
