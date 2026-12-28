/** 本机联调入口。账号清单只在内存中展示，写请求沿用应用的 CSRF 和会话检查。 */
import { createVueDevtools } from '@rinova/devtools-vue'
import { watch, type App } from 'vue'
import panelStyles from './local-accounts.css?inline'
import { withTimeout } from '@/api/client'
import { useSessionStore } from '@/stores/session'

const endpoint = '/api/local/accounts'
const request = withTimeout(10000)
interface Roster {
  current: string
  start: string
  users: Array<{
    id: string
    display_name: string
    login_name: string
    role: 'admin' | 'member'
    is_active: boolean
  }>
}

function element(tag: string, kind: string, text = '') {
  const node = document.createElement(tag)
  node.className = 'tao-' + kind
  node.textContent = text
  return node
}

function action(label: string, run: () => void, primary = false) {
  const button = document.createElement('button')
  button.type = 'button'
  button.className = primary ? 'tao-action tao-primary' : 'tao-action'
  button.textContent = label
  button.onclick = run
  return button
}

export function showPairing(
  root: HTMLElement,
  command: string,
  copy: (text: string) => Promise<boolean>,
  refresh: () => void,
) {
  const card = element('section', 'pair')
  const steps = element('div', 'steps')
  const controls = element('div', 'controls')
  const copyButton = action('复制命令', async () => {
    copyButton.textContent = (await copy(command)) ? '已复制' : '请手动复制'
  })
  controls.append(copyButton, action('确认授权', refresh, true))
  steps.append(
    element('p', 'hint', '在项目根目录运行以下命令，再点击「确认授权」。'),
    element('code', 'command', command),
    controls,
  )
  const enable = action(
    '开启账号切换',
    () => {
      enable.replaceWith(steps)
      copyButton.focus()
    },
    true,
  )
  card.append(
    element('span', 'badge', '未开启'),
    element('strong', 'name', '授权当前浏览器'),
    element(
      'p',
      'hint',
      '本机终端确认后即可切换开发账号。授权最长 8 小时，仅批准你自己浏览器显示的编号。',
    ),
    enable,
  )
  root.replaceChildren(card)
}

export function showAccounts(root: HTMLElement, data: Roster, select: (id: string) => void) {
  const heading = element('div', 'heading')
  heading.append(element('strong', 'name', '当前身份'), element('span', 'badge', '账号切换已开启'))
  const list = element('section', 'list')
  const current = data.users.find((user) => user.id === data.current)
  function row(user: Roster['users'][number], active: boolean) {
    const item = element('div', active ? 'identity' : 'row')
    const info = element('div', 'info')
    const role = user.role === 'admin' ? '管理员' : '业务人员'
    info.append(
      element('strong', 'name', user.display_name),
      element('span', 'hint', '@' + user.login_name + ' · ' + role),
    )
    item.append(
      element('span', 'avatar', Array.from(user.display_name || user.login_name)[0]),
      info,
    )
    if (active) item.append(element('span', 'current', '当前'))
    else {
      const button = action(
        !user.is_active ? '已停用' : user.id === data.start ? '切回' : '切换',
        () => select(user.id),
      )
      button.disabled = !user.is_active
      button.setAttribute('aria-label', button.textContent + ' @' + user.login_name)
      item.append(button)
    }
    return item
  }
  const others = data.users.filter((user) => user.id !== data.current)
  for (const user of others) list.append(row(user, false))
  if (!others.length) list.append(element('div', 'row', '暂无其他账号'))
  root.replaceChildren(
    heading,
    current ? row(current, true) : element('div', 'identity', '尚未登录'),
    element('div', 'caption', '其他账号 · ' + others.length),
    list,
  )
}

export function installAccounts(app: App) {
  const session = useSessionStore()
  const channel = new BroadcastChannel('tao-local-accounts')
  // 整页重建，丢弃旧编辑器、事件流和路由参数。其他标签页同步退出旧身份。
  function reset() {
    session.clear()
    location.replace('/')
  }
  channel.onmessage = reset
  function restore(event: PageTransitionEvent) {
    if (event.persisted) reset()
  }
  window.addEventListener('pageshow', restore)
  const plugin = createVueDevtools({
    appName: 'Tao · 本机开发',
    autoMount: false,
    launcher: { autoTuck: false },
    storagePrefix: 'tao-rinova-v2',
    builtinPlugins: ['network', 'storage', 'console', 'settings'],
    pluginOrder: ['accounts', 'network', 'storage', 'console'],
    network: { responseBody: false, maxEntries: 100 },
    maxLogEntries: 100,
    exposeGlobal: false,
    plugins: [
      {
        id: 'accounts',
        title: '切换账号',
        icon: 'users',
        order: 0,
        subtitle: '切换会刷新所有本机标签页，请先保存编辑。',
        render(root, ctx) {
          ctx.addStyle(panelStyles)
          root.classList.add('tao-panel')
          let busy = false
          async function refresh() {
            if (busy) return
            busy = true
            root.textContent = '正在读取本机账号…'
            try {
              const device = await (
                await request('/api/local/device', { cache: 'no-store' })
              ).json()
              if (!device.allowed) {
                if (!/^[a-f0-9]{20}$/.test(device.code)) throw new Error()
                const command =
                  (navigator.platform.startsWith('Win') ? '.\\tao-local.cmd' : './tao-local') +
                  ' allow ' +
                  device.code
                showPairing(root, command, (text) => ctx.copy(text), refresh)
                return
              }
              const data: Roster = await (await request(endpoint, { cache: 'no-store' })).json()
              if (data.current !== (session.user?.id ?? '')) {
                root.textContent = '当前页面身份已过期，请刷新后再试。'
                return
              }
              showAccounts(root, data, async (target) => {
                if (busy) return
                busy = true
                root.textContent = '正在切换…'
                try {
                  await request(endpoint, {
                    method: 'POST',
                    body: new URLSearchParams({ current: data.current, target }),
                  })
                  channel.postMessage('changed')
                  reset()
                } catch {
                  root.textContent = '未能确认切换结果，请刷新页面核对身份。'
                  busy = false
                }
              })
            } catch {
              root.textContent = '无法读取账号，请重新打开面板核对本机授权。'
            } finally {
              busy = false
            }
          }
          ctx.onDispose(ctx.onActivate(refresh))
          if (ctx.isActive()) void refresh()
        },
      },
    ],
  })
  // 拒绝挂载未带隐私补丁的旧预构建，防止回退到原始报文采集。
  const tools = plugin.devtools
  if (!('taoPrivacy' in tools.network)) {
    channel.close()
    window.removeEventListener('pageshow', restore)
    console.warn('Rinova 隐私补丁未加载，请同步锁文件并更新开发服务')
    return
  }
  app.use(plugin)
  tools.mount()
  // 独立于业务角色常驻。身份变化重建面板，清除旧列表、筛选和诊断记录。
  const stop = watch(
    () => session.user?.id,
    () => {
      tools.network.clear()
      tools.destroy()
      tools.mount()
    },
  )
  function dispose() {
    stop()
    tools.destroy()
    window.removeEventListener('pageshow', restore)
    channel.close()
  }
  app.onUnmount(dispose)
  if (import.meta.hot) import.meta.hot.dispose(dispose)
}
