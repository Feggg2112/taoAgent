import { expect, it, vi } from 'vitest'
import { showAccounts, showPairing } from './local-accounts'

it('显示身份与状态，当前和停用账号不可点击，名称只按文本显示', () => {
  const root = document.createElement('section')
  const select = vi.fn()
  const member = {
    id: '2',
    login_name: 'member',
    display_name: '<img>',
    role: 'member',
    is_active: true,
  } as const
  const admin = { ...member, id: '1', role: 'admin', login_name: 'root' } as const
  showAccounts(
    root,
    { current: '1', start: '1', users: [admin, member, { ...member, id: '3', is_active: false }] },
    select,
  )
  expect(root.querySelector('img')).toBeNull()
  expect(root.querySelector('.tao-identity')?.textContent).toContain('@root · 管理员当前')
  expect(root.textContent).toContain('业务人员已停用')
  root.querySelectorAll('button').forEach((button) => button.click())
  expect(select.mock.calls).toEqual([['2']])
  showAccounts(root, { current: '2', start: '1', users: [admin, member] }, select)
  expect(root.textContent).toContain('管理员切回')
  expect(root.textContent).not.toContain('已停用')
})

it('未授权时在面板内开启和确认，展开步骤不触发切换', () => {
  const root = document.createElement('section')
  const confirm = vi.fn()
  showPairing(root, './tao-local allow example', vi.fn(), confirm)
  expect(root.textContent).toContain('开启账号切换')
  expect(root.querySelector('code')).toBeNull()
  root.querySelector('button')!.click()
  expect(root.querySelector('code')?.textContent).toContain('./tao-local')
  expect(confirm).not.toHaveBeenCalled()
  root.querySelector<HTMLButtonElement>('.tao-primary')!.click()
  expect(confirm).toHaveBeenCalledOnce()
})
