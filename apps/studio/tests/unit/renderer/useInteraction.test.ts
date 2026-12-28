/** `useInteraction` 多页签、作用域与五类交互规则引擎单元测试。 */
import { describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import type { Interaction, PageDoc } from '@/protocol'
import { useInteraction } from '@/renderer/useInteraction'

const multiPageDoc: PageDoc = {
  schema: 'tao.page/1.0',
  pages: [
    {
      id: 'pg_main',
      title: '经营总览',
      widgets: [
        {
          id: 'wg_filter',
          type: 'filter_bar',
          v: 1,
          span: 12,
          props: {
            controls: [
              { kind: 'select', variable_id: 'va_region' },
              { kind: 'search', variable_id: 'va_keyword' },
            ],
          },
        },
        {
          id: 'wg_net',
          type: 'kpi',
          v: 1,
          span: 4,
          props: { title: '本月实收' },
          binding: { plan_id: 'pl_sales', rows: 'total', value: 'ou_net' },
        },
        {
          id: 'wg_bar',
          type: 'chart',
          v: 1,
          span: 8,
          props: { title: '各区实收', variant: 'column', highlight_variable_id: 'va_region' },
          binding: { plan_id: 'pl_sales', rows: 'groups', category: 'ou_region', values: ['ou_net'] },
        },
      ],
    },
    {
      id: 'pg_region',
      title: '区域对比',
      widgets: [
        {
          id: 'wg_trend',
          type: 'chart',
          v: 1,
          span: 12,
          props: { title: '近三月实收', variant: 'line', highlight_variable_id: 'va_month' },
          binding: { plan_id: 'pl_trend', rows: 'groups', category: 'ou_month', values: ['ou_net'] },
        },
        {
          id: 'wg_region_table',
          type: 'table',
          v: 1,
          span: 12,
          props: { title: '区域汇总', row_action_label: '查看订单' },
          binding: { plan_id: 'pl_sales', rows: 'groups', columns: ['ou_region', 'ou_net'] },
        },
        {
          id: 'wg_refresh',
          type: 'action',
          v: 1,
          span: 3,
          props: { label: '刷新数据', kind: 'refresh' },
        },
        {
          id: 'wg_next',
          type: 'action',
          v: 1,
          span: 3,
          props: { label: '返回总览', kind: 'next_page' },
        },
      ],
    },
  ],
  panels: [
    {
      id: 'pn_orders',
      title: '订单明细',
      widgets: [
        {
          id: 'wg_drill',
          type: 'table',
          v: 1,
          span: 12,
          props: { title: '订单明细' },
          binding: { plan_id: 'pl_detail', rows: 'groups', columns: ['ou_order', 'ou_net'] },
        },
      ],
    },
  ],
}

const sampleInteraction: Interaction = {
  schema: 'tao.interaction/1.0',
  variables: [
    {
      id: 'va_region',
      type: 'member',
      label: '区域',
      scope: { kind: 'board' },
      default: null,
      members_from: { plan_id: 'pl_sales', param_id: 'pa_region' },
      targets: [
        { widget_id: 'wg_net', param_id: 'pa_region' },
        { widget_id: 'wg_region_table', param_id: 'pa_region' },
      ],
    },
    {
      id: 'va_keyword',
      type: 'search',
      label: '订单号',
      scope: { kind: 'page', page_id: 'pg_main' },
      default: 'ORD',
      targets: [
        { widget_id: 'wg_net', param_id: 'pa_keyword' },
        { widget_id: 'wg_region_table', param_id: 'pa_keyword' },
      ],
    },
    {
      id: 'va_month',
      type: 'time_window',
      label: '月份',
      scope: { kind: 'page', page_id: 'pg_region' },
      default: null,
      targets: [{ widget_id: 'wg_region_table', param_id: 'pa_month' }],
    },
  ],
  rules: [
    {
      id: 'ir_bar_select',
      on: { widget_id: 'wg_bar', event: 'select' },
      do: { action: 'set_variable', variable_id: 'va_region', from_output: 'ou_region', toggle: true },
    },
    {
      id: 'ir_trend_select',
      on: { widget_id: 'wg_trend', event: 'select' },
      do: { action: 'set_variable', variable_id: 'va_month', from_output: 'ou_month', toggle: true },
    },
    {
      id: 'ir_reset',
      on: { widget_id: 'wg_filter', event: 'reset' },
      do: { action: 'reset_variables', variable_ids: ['va_region', 'va_keyword'] },
    },
    {
      id: 'ir_drill',
      on: { widget_id: 'wg_region_table', event: 'row_action' },
      do: {
        action: 'open_panel',
        panel_id: 'pn_orders',
        title_output: 'ou_region',
        map: [
          { widget_id: 'wg_drill', param_id: 'pa_region', from_output: 'ou_region' },
          { widget_id: 'wg_drill', param_id: 'pa_month', from_param: 'pa_month' },
        ],
        back: { focus_widget_id: 'wg_region_table' },
      },
    },
    {
      id: 'ir_refresh',
      on: { widget_id: 'wg_refresh', event: 'click' },
      do: { action: 'refresh' },
    },
    {
      id: 'ir_go_main',
      on: { widget_id: 'wg_next', event: 'click' },
      do: { action: 'go_to_page', page_id: 'pg_main' },
    },
  ],
}

describe('useInteraction 交互引擎', () => {
  it('按页签数决定是否显示页签栏，并支持变量作用域与参数解析', () => {
    const singlePage: PageDoc = {
      schema: 'tao.page/1.0',
      pages: [multiPageDoc.pages![0]!],
    }
    const singleEngine = useInteraction(singlePage, sampleInteraction)
    expect(singleEngine.showTabs.value).toBe(false)

    const engine = useInteraction(multiPageDoc, sampleInteraction)
    expect(engine.showTabs.value).toBe(true)
    expect(engine.activePageId.value).toBe('pg_main')

    // 初始值：va_keyword 默认 'ORD' 仅在 pg_main 生效，不应影响 pg_region 的组件
    expect(engine.resolveWidgetParams('wg_net', 'pg_main')).toEqual({ pa_keyword: 'ORD' })
    expect(engine.resolveWidgetParams('wg_region_table', 'pg_region')).toEqual({})

    // board 作用域变量在所有页签生效
    engine.setVariableValue('va_region', ['甲'])
    expect(engine.resolveWidgetParams('wg_net', 'pg_main')).toEqual({
      pa_keyword: 'ORD',
      pa_region: ['甲'],
    })
    expect(engine.resolveWidgetParams('wg_region_table', 'pg_region')).toEqual({
      pa_region: ['甲'],
    })
    // 未加入 targets 的组件不受影响
    expect(engine.resolveWidgetParams('wg_bar', 'pg_main')).toEqual({})
  })

  it('set_variable 支持成员与时间范围赋值及 toggle 二次点击取消', () => {
    const engine = useInteraction(multiPageDoc, sampleInteraction)

    // 首次点击甲区柱子：赋值并高亮
    engine.dispatchEvent('wg_bar', 'select', { row: { ou_region: '甲' } })
    expect(engine.getVariableValue('va_region')).toEqual(['甲'])
    expect(engine.getHighlightValues('va_region')).toEqual(['甲'])

    // 二次点击同一项：toggle 清空
    engine.dispatchEvent('wg_bar', 'select', { row: { ou_region: '甲' } })
    expect(engine.getVariableValue('va_region')).toBeNull()
    expect(engine.getHighlightValues('va_region')).toEqual([])

    // 点击趋势折线图月份：转为 AbsoluteWindow，二次点击取消
    engine.dispatchEvent('wg_trend', 'select', { row: { ou_month: '2026-10' } })
    expect(engine.getVariableValue('va_month')).toEqual({ unit: 'month', at: '2026-10', length: 1 })
    expect(engine.getHighlightValues('va_month')).toEqual(['2026-10'])

    engine.dispatchEvent('wg_trend', 'select', { row: { ou_month: '2026-10' } })
    expect(engine.getVariableValue('va_month')).toBeNull()
  })

  it('reset_variables 恢复指定变量默认值且不污染原始定义', () => {
    const engine = useInteraction(multiPageDoc, sampleInteraction)
    engine.setVariableValue('va_region', ['华东', '华南'])
    engine.setVariableValue('va_keyword', 'SO-999')
    engine.setVariableValue('va_month', { unit: 'month', at: '2026-11', length: 1 })

    engine.dispatchEvent('wg_filter', 'reset')
    expect(engine.getVariableValue('va_region')).toBeNull()
    expect(engine.getVariableValue('va_keyword')).toBe('ORD')
    // 未列入 variable_ids 的变量保持原值
    expect(engine.getVariableValue('va_month')).toEqual({ unit: 'month', at: '2026-11', length: 1 })
  })

  it('open_panel 正确映射 from_output/from_param 与 title_output，关闭时保留筛选并恢复滚动与焦点', async () => {
    let scrollPos = 360
    const restoreScrollTop = vi.fn((top: number) => {
      scrollPos = top
    })
    const focusWidget = vi.fn()
    const onRefresh = vi.fn()

    const engine = useInteraction(multiPageDoc, sampleInteraction, {
      getScrollTop: () => scrollPos,
      restoreScrollTop,
      focusWidget,
      onRefresh,
    })

    engine.setActivePage('pg_region')
    engine.setVariableValue('va_region', ['乙'])
    engine.setVariableValue('va_month', { unit: 'month', at: '2026-10', length: 1 })

    const currentParams = engine.resolveWidgetParams('wg_region_table', 'pg_region')
    engine.dispatchEvent('wg_region_table', 'row_action', {
      row: { ou_region: '甲', ou_net: '70.00' },
      currentParams,
      columns: [
        { id: 'ou_region', type: 'text', label: '区域' },
        { id: 'ou_net', type: 'decimal', label: '实收' },
      ],
    })

    expect(engine.activePanel.value).not.toBeNull()
    expect(engine.activePanel.value?.panelId).toBe('pn_orders')
    expect(engine.activePanel.value?.subtitle).toBe('甲')
    expect(engine.activePanel.value?.widgetParams.wg_drill).toEqual({
      pa_region: ['甲'],
      pa_month: { unit: 'month', at: '2026-10', length: 1 },
    })

    // 下钻覆盖参数优先级高于普通变量
    expect(
      engine.resolveWidgetParams('wg_drill', null, engine.activePanel.value?.widgetParams.wg_drill),
    ).toEqual({
      pa_month: { unit: 'month', at: '2026-10', length: 1 },
      pa_region: ['甲'],
    })

    // 模拟下钻期间滚动变动，关闭面板后恢复原滚动与原焦点，且原变量筛选完全保留
    scrollPos = 0
    engine.closePanel()
    await nextTick()

    expect(engine.activePanel.value).toBeNull()
    expect(engine.getVariableValue('va_region')).toEqual(['乙'])
    expect(engine.getVariableValue('va_month')).toEqual({ unit: 'month', at: '2026-10', length: 1 })
    expect(restoreScrollTop).toHaveBeenCalledWith(360)
    expect(focusWidget).toHaveBeenCalledWith('wg_region_table')

    // 验证 refresh 与 go_to_page 规则
    engine.dispatchEvent('wg_refresh', 'click')
    expect(engine.refreshVersion.value).toBe(1)
    expect(onRefresh).toHaveBeenCalledTimes(1)

    engine.dispatchEvent('wg_next', 'click')
    expect(engine.activePageId.value).toBe('pg_main')
  })
})
