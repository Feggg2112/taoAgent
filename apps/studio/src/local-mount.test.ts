import { createApp } from 'vue'
import { expect, it, vi } from 'vitest'
import { installAccounts } from './local-accounts'
vi.mock('@/stores/session', () => ({ useSessionStore: () => ({ user: { id: '1' } }) }))
vi.mock('@/api/client', () => ({
  withTimeout: () => async () =>
    new Response(
      JSON.stringify({
        current: '1',
        start: '1',
        allowed: true,
        users: [
          { id: '1', role: 'admin', is_active: true, login_name: 'sample', display_name: '联调' },
        ],
      }),
    ),
}))
it('通过 Vue 适配器打开本机面板，仅采集安全元数据', async () => {
  const app = createApp({ render: () => null })
  const original = [fetch, XMLHttpRequest.prototype.open, console.log]
  app.mount(document.createElement('div'))
  installAccounts(app)
  const tools = app.config.globalProperties.$devtools
  await vi.waitFor(() => expect(tools.mounted).toBe(true))
  tools.open('accounts')
  expect(
    tools
      .listPlugins()
      .map((p) => p.id)
      .sort(),
  ).toEqual(['accounts', 'console', 'network', 'settings', 'storage'])
  const xhr = new XMLHttpRequest()
  xhr.open('POST', '/api/v1/accounts/secret?token=secret')
  xhr.setRequestHeader('Authorization', 'secret')
  const entry = tools.network.entries()[0]!
  expect(JSON.stringify(entry)).not.toContain('secret')
  expect(await tools.network.replay(entry.id, { method: 'POST' })).toBeUndefined()
  await vi.waitFor(() =>
    expect(
      Array.from(document.querySelectorAll('*')).some((el) =>
        el.shadowRoot?.textContent?.includes('@sample'),
      ),
    ).toBe(true),
  )
  app.unmount()
  expect([fetch, XMLHttpRequest.prototype.open, console.log]).toEqual(original)
})
