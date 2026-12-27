/**
 * ECharts 按需注册入口与安全辅助。
 *
 * 统一采用 SVG 渲染器：在高清屏下保持矢量锐利、直接受 CSS 主题变量同步，
 * 且在无原生 Canvas 环境的单测中同样可以完整渲染。
 */

import * as echarts from 'echarts/core'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { LegacyGridContainLabel } from 'echarts/features'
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

/**
 * 安全初始化 ECharts SVG 实例。
 * 容器尚未产生布局尺寸（例如测试环境 `clientWidth === 0`）时提供兜底宽高。
 */
export function initSvgChart(container: HTMLElement, fallbackHeight = 260): echarts.ECharts {
  const width = container.clientWidth > 0 ? container.clientWidth : 480
  const height = container.clientHeight > 0 ? container.clientHeight : fallbackHeight
  return echarts.init(container, undefined, {
    renderer: 'svg',
    width,
    height,
  })
}

export { echarts }
