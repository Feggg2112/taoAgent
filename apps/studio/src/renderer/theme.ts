/**
 * 渲染器主题 CSS 变量读取辅助，用于同步 ECharts 颜色与四色双维主题。
 *
 * 所有色值均来源于 `packages/ui/src/styles/tokens.css` 注入的运行时 CSS 变量，
 * 源码中不写死任何色值。
 */

import { onBeforeUnmount, onMounted, ref } from 'vue'
import type { Accent } from '@/protocol'

/** 图表所需的主题语义色集合。 */
export interface ChartThemePalette {
  /** 四色交响序列（依次取自 `--c1` ～ `--c4`）。 */
  chords: [string, string, string, string]
  /** 主文字色（`--foreground`）。 */
  foreground: string
  /** 辅助文字色（`--muted-foreground`）。 */
  mutedForeground: string
  /** 边框与网格线色（`--border`）。 */
  border: string
  /** 浮层背景色（`--popover`）。 */
  popover: string
  /** 浮层文字色（`--popover-foreground`）。 */
  popoverForeground: string
  /** 卡片底色（`--card`）。 */
  card: string
  /** 强调主色（`--primary`）。 */
  primary: string
}

const ACCENT_INDEX: Record<Accent, number> = {
  c1: 0,
  c2: 1,
  c3: 2,
  c4: 3,
}

/** 读取指定元素上的 CSS 自定义属性实时计算值。 */
function readCssVar(style: CSSStyleDeclaration | null, name: string): string {
  if (!style) return ''
  return style.getPropertyValue(name).trim()
}

/** 从 DOM 实时读取当前主题的四色与语义颜色变量。 */
export function readChartThemePalette(el?: HTMLElement | null): ChartThemePalette {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return {
      chords: ['', '', '', ''],
      foreground: '',
      mutedForeground: '',
      border: '',
      popover: '',
      popoverForeground: '',
      card: '',
      primary: '',
    }
  }
  const target = el ?? document.documentElement
  const style = window.getComputedStyle(target)
  const c1 = readCssVar(style, '--c1')
  const c2 = readCssVar(style, '--c2')
  const c3 = readCssVar(style, '--c3')
  const c4 = readCssVar(style, '--c4')
  return {
    chords: [c1, c2, c3, c4],
    foreground: readCssVar(style, '--foreground'),
    mutedForeground: readCssVar(style, '--muted-foreground'),
    border: readCssVar(style, '--border'),
    popover: readCssVar(style, '--popover'),
    popoverForeground: readCssVar(style, '--popover-foreground'),
    card: readCssVar(style, '--card'),
    primary: readCssVar(style, '--primary'),
  }
}

/** 根据组件配置的 `accent` 起始槽位循环排列四色调色板。 */
export function orderedChords(palette: ChartThemePalette, accent?: Accent | null): string[] {
  const start = accent ? (ACCENT_INDEX[accent] ?? 0) : 0
  const list = palette.chords
  const rotated = [...list.slice(start), ...list.slice(0, start)].filter(Boolean)
  return rotated
}

/** 将 `accent` 槽位映射为对应的 CSS 变量表达式（如 `var(--c1)`）。 */
export function accentCssVar(accent?: Accent | null): string {
  switch (accent) {
    case 'c2':
      return 'var(--c2)'
    case 'c3':
      return 'var(--c3)'
    case 'c4':
      return 'var(--c4)'
    case 'c1':
    default:
      return 'var(--c1)'
  }
}

/**
 * 监听根节点 `data-accent`、`data-mode` 与 `class` 变化，
 * 主题切换时递增版本号以通知 ECharts 重新读取 CSS 变量。
 */
export function useThemeRevision() {
  const revision = ref(0)
  let observer: MutationObserver | null = null

  onMounted(() => {
    if (typeof MutationObserver === 'undefined' || typeof document === 'undefined') return
    observer = new MutationObserver(() => {
      revision.value += 1
    })
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-accent', 'data-mode', 'class'],
    })
  })

  onBeforeUnmount(() => {
    observer?.disconnect()
    observer = null
  })

  return revision
}
