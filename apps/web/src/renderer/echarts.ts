/**
 * Apache ECharts 按需引入与双维四色交响主题令牌读取助手。
 * 仅注册折线、柱状、环形/饼图及必需组件，避免全量引入膨胀前端产物体积。
 */
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import * as echarts from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([
  LineChart,
  BarChart,
  PieChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  CanvasRenderer,
])

export { echarts }

/** ECharts 运行时读取到的双维主题配色包。 */
export interface ChartThemePalette {
  /** 四色交响序列色（映射 CSS 变量 `--c1` ~ `--c4`）。 */
  chord: [string, string, string, string]
  foreground: string
  mutedForeground: string
  border: string
  popover: string
  popoverForeground: string
  isDark: boolean
}

function readCssVar(styles: CSSStyleDeclaration, name: string, fallback: string): string {
  const val = styles.getPropertyValue(name).trim()
  return val || fallback
}

/** 从文档根节点实时读取当前色系和弦与深浅模式配色，供图表初始化与换肤重绘使用。 */
export function readChartThemePalette(): ChartThemePalette {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return {
      chord: ['#6747e8', '#ec4899', '#06b6d4', '#f59e0b'],
      foreground: '#18181b',
      mutedForeground: '#71717a',
      border: '#e4e4e7',
      popover: '#ffffff',
      popoverForeground: '#18181b',
      isDark: false,
    }
  }
  const root = document.documentElement
  const styles = window.getComputedStyle(root)
  const isDark = root.classList.contains('dark') || root.getAttribute('data-mode') === 'dark'
  return {
    chord: [
      readCssVar(styles, '--c1', '#6747e8'),
      readCssVar(styles, '--c2', '#ec4899'),
      readCssVar(styles, '--c3', '#06b6d4'),
      readCssVar(styles, '--c4', '#f59e0b'),
    ],
    foreground: readCssVar(styles, '--foreground', isDark ? '#f4f4f5' : '#18181b'),
    mutedForeground: readCssVar(styles, '--muted-foreground', isDark ? '#a1a1aa' : '#71717a'),
    border: readCssVar(styles, '--border', isDark ? '#27272a' : '#e4e4e7'),
    popover: readCssVar(styles, '--popover', isDark ? '#18181b' : '#ffffff'),
    popoverForeground: readCssVar(styles, '--popover-foreground', isDark ? '#f4f4f5' : '#18181b'),
    isDark,
  }
}
