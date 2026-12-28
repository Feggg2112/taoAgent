/**
 * ECharts 按需注册入口与安全辅助。
 *
 * 统一采用 SVG 渲染器：在高清屏下保持矢量锐利、直接受 CSS 主题变量同步，
 * 且在无原生 Canvas 环境的单测中同样可以完整渲染。
 */

import * as echarts from 'echarts/core'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { LabelLayout, LegacyGridContainLabel } from 'echarts/features'
import { SVGRenderer } from 'echarts/renderers'

echarts.use([
  BarChart,
  LineChart,
  PieChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  LegacyGridContainLabel,
  SVGRenderer,
  LabelLayout,
])

/** 对放入 ECharts HTML 悬停提示的业务文本执行转义，防止原始数据含尖括号引起注入。 */
export function escapeTooltipText(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

export { echarts }
