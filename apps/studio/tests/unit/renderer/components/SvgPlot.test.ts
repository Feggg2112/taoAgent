import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import SvgPlot from '@/renderer/components/SvgPlot.vue'

it('隐藏时延迟绘图，显示和还原桌面后跟随容器并更新隐藏期间的数据', async () => {
  let notify!: () => void
  const disconnect = vi.fn()
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        notify = callback
      }
      observe() {}
      disconnect = disconnect
    },
  )
  const wrapper = mount(SvgPlot, { props: { buildOption: () => ({ backgroundColor: 'red' }) } })
  try {
    const el = wrapper.element
    let width = 0
    Object.defineProperties(el, { clientWidth: { get: () => width }, clientHeight: { value: 260 } })
    notify()
    expect(wrapper.find('svg').exists()).toBe(false)
    width = 324
    notify()
    expect(wrapper.get('svg').attributes('width')).toBe('324')
    width = 0
    await wrapper.setProps({ buildOption: () => ({ backgroundColor: 'blue' }) })
    width = 1264
    notify()
    expect(wrapper.get('svg').attributes('width')).toBe('1264')
    expect(wrapper.get('svg').html()).toContain('blue')
    width = 324
    notify()
    expect(wrapper.get('svg').attributes('width')).toBe('324')
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
  expect(disconnect).toHaveBeenCalledOnce()
})
