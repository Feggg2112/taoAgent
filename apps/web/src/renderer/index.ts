/** 自研轻量多页看板渲染器统一导出入口。 */
export { default as DashboardRenderer } from './DashboardRenderer.vue'
export {
  createApiDataAdapter,
  DASHBOARD_RUNTIME_KEY,
  formatMetricNumber,
  type DashboardRuntimeContext,
} from './runtime'
export { echarts, readChartThemePalette, type ChartThemePalette } from './echarts'
