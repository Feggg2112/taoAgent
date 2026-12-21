const mode = +document.body.className[1],
  $ = (s) => document.querySelector(s)
const works = ['对话创作', '可视编排', '双稿评审']
const esc = (x) =>
  String(x)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
const icon = (name, c = '') =>
  `<svg aria-hidden="true" class="${c}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${icons[name]}</svg>`
const btn = (n, t, f, c = '', off = false) =>
  `<button type="button" class="${c}" title="${t}" aria-label="${t}" onclick="${f}" ${off ? 'disabled' : ''}>${n ? icon(n) : ''}${c.split(' ').includes('icon') ? '' : t}</button>`
const brand = `<div class="row brand"><img alt="" src="../../../../design/logo.svg"><span>Agent Studio</span></div>`
const nav = `<nav class="row switcher">${works.map((w, i) => `<a href="${w}.html" class="${mode === i ? 'on' : ''}">${icon(['messages-square', 'workflow', 'columns-2'][i])}${w}</a>`).join('')}</nav>`
const themeBtn = btn('sun-moon', '外观', 'themes()', 'icon')
const sheetIcon = `<span class="mark excel">${icon('file-spreadsheet')}</span>`
const file = `<button class="file row" onclick="sourceInfo()">${sheetIcon}<span>销售订单.xlsx<small>126 行 · 6 个字段</small></span></button>`
const agentBtn = btn('bot', 'Excel 查询助手', 'agentInfo()', 'mini')
const people =
  '青禾科技 云帆传媒 松屿设计 星野食品 远山贸易 拾光文化 南风制造 晨曦电子 海川物流 白露家居 北辰实业 启明教育 岩川科技 清泉商贸 墨石建筑 山海零售'.split(
    ' ',
  )
const regions = ['华东', '华南', '华北', '西南', '华中'],
  statuses = ['已完成', '处理中', '已取消']
const fields = ['客户名称', '订单编号', '销售金额', '订单状态', '所属区域', '创建日期']
const fieldList = `<div class="fieldlist">${fields.map((f, i) => `<div class="row">${icon(['type', 'hash', 'hash', 'list-filter', 'list-filter', 'calendar-days'][i])}<span class="flex">${f}</span><small>${['文本', '文本', '数值', '枚举', '枚举', '日期'][i]}</small></div>`).join('')}</div>`
let seed = 256
const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647
const rows = Array.from({ length: 126 }, (_, i) => [
  people[i % 16],
  'SO-' + (261126 - i),
  1000 + Math.floor(random() * 2200) * 10,
  statuses[Math.floor(random() ** 2 * 3)],
  regions[Math.floor(random() ** 1.45 * 5)],
  '2026-12-' + String(18 - Math.floor(i / 9)).padStart(2, '0'),
])
const sum = (rs) => rs.reduce((s, x) => s + x[2], 0),
  cash = (n) => '¥' + Math.round(n).toLocaleString('en-US')
const base = () => ({ region: '', status: '', sort: 0, report: false, search: true, picker: true })
let state = {
  page: base(),
  alt: { ...base(), report: true },
  choice: -1,
  review: false,
  history: [],
  theme: mode === 1 ? 'dark' : 'light',
}
let draft = mode === 1 ? '生成订单查询页，按客户名搜索，支持按状态筛选，销售金额从高到低排列。' : ''
let toggles = [true, true, true],
  correction = false,
  zoom = 1,
  hide = false,
  waiting = false,
  timer
state.page.sort = mode === 1 ? -1 : 0
let filters = {},
  back = []
try {
  state.theme = localStorage.getItem('agent-prototype-appearance') || state.theme
} catch {}
function repaint() {
  document.body.dataset.theme = state.theme
}
function overlay(title, content, wide = false) {
  const d = $('dialog')
  d.className = wide ? 'wide' : ''
  d.innerHTML =
    `<div class="row"><h2 class="flex">${title}</h2>${btn('x', '关闭', "$('dialog').close()", 'icon')}</div>` +
    content
  if (!d.open) d.showModal()
}
function notify(txt) {
  const toast = $('#toast')
  toast.textContent = txt
  clearTimeout(timer)
  timer = setTimeout(() => (toast.textContent = ''), 2700)
}
function themes() {
  overlay(
    '工作台外观',
    `<div class="col mt">${['light', 'blue', 'dark'].map((t, i) => btn(state.theme === t ? 'check' : ['sun', 'palette', 'moon'][i], ['浅色', '蓝白商务', '深色'][i], `setTheme('${t}');$('dialog').close()`, state.theme === t ? 'soft' : 'stroke')).join('')}</div>`,
  )
}
function setTheme(t) {
  state.theme = t
  repaint()
  try {
    localStorage.setItem('agent-prototype-appearance', t)
  } catch {}
}
function sourceInfo() {
  overlay(
    '销售订单.xlsx',
    `<p class="muted mt">本地示例 · 126 行 · 工作表「订单明细」</p>${fieldList}<p class="mt muted">设计演示仅使用内置数据，不读取或上传文件。</p>`,
  )
}
function agentInfo() {
  overlay(
    'Excel 查询助手',
    `<p class="mt row ready">离线演示 · 未连接模型</p><p class="mt">我可以按照示例指令筛选订单、按金额排序、生成区域统计图或切换主题。</p><div class="col mt">${['只看华东', '只看已完成', '金额降序', '按区域汇总', '返回全部明细', '切换深色'].map((t) => btn('arrow-up-right', t, `$('dialog').close();fill('${t}')`, 'stroke')).join('')}</div>`,
  )
}
function remember() {
  back.push(structuredClone(state))
}
function undo() {
  if (!back.length || waiting) return
  state = back.pop()
  setTheme(state.theme)
  draft = ''
  correction = false
  toggles = [state.page.search, state.page.picker, state.page.sort === -1]
  if (mode === 1)
    draft =
      state.history.at(-1)?.ask ||
      '生成订单查询页，按客户名搜索，支持按状态筛选，销售金额从高到低排列。'
  filters = {}
  render()
  notify('已撤销上次调整')
}
function subset(page) {
  return rows
    .filter((r) => (!page.region || r[4] === page.region) && (!page.status || page.status === r[3]))
    .sort((a, b) => (a[2] - b[2]) * page.sort)
}
function chart(data) {
  let vals = regions.map((r) => sum(data.filter((x) => x[4] === r)))
  const high = Math.max(...vals, 1)
  const colors =
    mode === 2
      ? ['#287d72', '#6fa69a', '#93baae', '#b7d0c6', '#d1e2dc']
      : Array(5).fill('var(--primary)')
  return `<div class="row stats"><div><small>销售总额</small><b>${cash(sum(data))}</b></div><div><small>订单数</small><b>${data.length}</b></div><div><small>平均订单金额</small><b>${cash(sum(data) / (data.length || 1))}</b></div></div>
 <svg class="bars" viewBox="0 0 500 223" role="img" aria-label="各区域销售额">${[0, 1, 2, 3].map((i) => `<path d="M18 ${186 - i * 48}H482" stroke="var(--line)" stroke-dasharray="4 3"/>`).join('')}
 ${vals.map((v, i) => `<g transform="translate(${66 + i * 92} 186)" text-anchor="middle" font-size="12" fill="var(--hint)"><rect x="-25" y="${(-v / high) * 140}" width="50" height="${(v / high) * 140}" rx="5" fill="${colors[i]}"><title>${regions[i]} ${cash(v)}</title></rect><text y="${(-v / high) * 140 - 10}" fill="var(--ink)">${(v / 10000).toFixed(1)}万</text><text y="22">${regions[i]}</text></g>`).join('')}</svg>`
}
function getConfig(i) {
  return i ? state.alt : state.page
}
function result(i = 0, full = false) {
  const cfg = getConfig(i),
    id = full ? 'large' : 'small' + i
  const f = (filters[id] ??= { q: '', s: '', p: 0 })
  const data = subset(cfg).filter((r) => r[0].includes(f.q) && (!f.s || r[3] === f.s))
  const count = full ? 10 : mode === 0 ? 5 : mode === 1 ? 5 : 6
  const max = Math.max(Math.ceil(data.length / count), 1)
  f.p = Math.min(f.p, max - 1)
  const cols = full ? [0, 1, 4, 5, 3, 2] : mode === 1 ? [0, 3, 2] : [0, 4, 3, 2]
  const filterBar =
    cfg.search || cfg.picker
      ? `<form class="row filters" onsubmit="lookup(event,'${id}',${i},${full})">${cfg.search ? `<input name="customer" aria-label="客户名称" placeholder="客户名称" value="${esc(f.q)}">` : ''}${cfg.picker ? `<select name="order" aria-label="订单状态"><option value="">全部状态</option>${statuses.map((s) => `<option ${f.s === s ? 'selected' : ''}>${s}</option>`).join('')}</select>` : ''}<button class="soft">查询</button></form>`
      : ''
  const table = `${filterBar}<div class="overflow"><table><thead><tr>${cols.map((k) => `<th>${fields[k]}${k === 2 && cfg.sort ? (cfg.sort === 1 ? ' ↑' : ' ↓') : ''}</th>`).join('')}</tr></thead><tbody>${data
    .slice(f.p * count, f.p * count + count)
    .map(
      (r) =>
        `<tr>${cols.map((k) => `<td>${k === 3 ? `<span class="badge b${statuses.indexOf(r[k])}">${r[k]}</span>` : k === 2 ? cash(r[k]) : r[k]}</td>`).join('')}</tr>`,
    )
    .join(
      '',
    )}</tbody></table></div>${!data.length ? '<p class="pad muted">没有匹配订单，请调整查询条件。</p>' : ''}`
  return `<div class="sheet" id="${id}">${cfg.report ? chart(data) : table}<div class="foot row mini"><span class="flex muted">共 ${data.length} 条${cfg.region ? ' · ' + cfg.region : ''}${cfg.status ? ' · ' + cfg.status : ''}</span>${cfg.report ? '按所属区域汇总' : btn('chevron-left', '上一页', `flip('${id}',${i},${full},-1)`, 'icon', !f.p) + `${f.p + 1} / ${max}` + btn('chevron-right', '下一页', `flip('${id}',${i},${full},1)`, 'icon', f.p + 1 >= max)}</div></div>`
}
function lookup(e, id, i, full) {
  e.preventDefault()
  const values = new FormData(e.target)
  filters[id] = { q: (values.get('customer') || '').trim(), s: values.get('order') || '', p: 0 }
  $('#' + id).outerHTML = result(i, full)
}
function flip(id, i, full, n) {
  filters[id].p += n
  $('#' + id).outerHTML = result(i, full)
}
function preview(i = 0) {
  filters.large = structuredClone(filters['small' + i] || { q: '', s: '', p: 0 })
  overlay(
    getConfig(i).report ? '区域销售统计' : '销售订单查询',
    `<div class="mt">${result(i, true)}</div>`,
    true,
  )
}
function fill(s) {
  draft = s
  const t = $('textarea')
  t.value = s
  t.focus()
  t.setSelectionRange(s.length, s.length)
  if (mode === 1) changed()
}
function inputBox(text, lines = 2) {
  return `<textarea aria-label="给 AI 的指令" maxlength="5000" rows="${lines}" placeholder="${text}" oninput="draft=this.value;changed()" onkeydown="if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){event.preventDefault();run()}">${esc(draft)}</textarea>`
}
function changed() {
  if (mode === 1) {
    correction = true
    $('#flag').textContent = '有改动待运行'
    if (/取消搜索|去掉搜索/.test(draft)) toggles[0] = false
    if (/取消筛选|去掉筛选/.test(draft)) toggles[1] = false
    if (/升序|从低到高/.test(draft)) toggles[2] = false
    if (/降序|从高到低/.test(draft)) toggles[2] = true
    document.querySelectorAll('.rule input').forEach((x, i) => (x.checked = toggles[i]))
  }
}
function rules(idx, on) {
  toggles[idx] = on
  correction = true
  $('#flag').textContent = '有改动待运行'
}
function run() {
  if (waiting) return
  const ask = draft.trim()
  if (!ask) {
    notify('请先输入需求，或点击助手选择示例指令')
    $('textarea').focus()
    return
  }
  const region = regions.find((r) => ask.includes(r)),
    status = statuses.find((x) => ask.includes(x))
  const theme = /深色/.test(ask)
    ? 'dark'
    : /浅色/.test(ask)
      ? 'light'
      : /蓝白/.test(ask)
        ? 'blue'
        : null
  if (
    !region &&
    !status &&
    !theme &&
    !/订单|降序|升序|金额|全部|明细|汇总|统计|柱状图|查询|从高到低|从低到高/.test(ask)
  ) {
    notify('试试「只看华东」「金额降序」或「按区域汇总」')
    return
  }
  const idx = mode === 2 ? state.choice : 0
  const targets = idx < 0 ? [0, 1] : [idx]
  function modify(p) {
    if (/全部/.test(ask)) {
      p.region = ''
      p.status = ''
    }
    if (region) p.region = region
    if (status) p.status = status
    if (/汇总|统计|柱状图/.test(ask)) p.report = true
    if (/明细|查询页/.test(ask) && !/汇总|统计|柱状图/.test(ask)) p.report = false
    if (/降序|从高到低/.test(ask)) p.sort = -1
    if (/升序|从低到高/.test(ask)) p.sort = 1
    if (mode === 1) {
      p.search = toggles[0]
      p.picker = toggles[1]
      p.sort = toggles[2] ? -1 : /升序|从低到高/.test(ask) ? 1 : 0
    }
  }
  waiting = true
  const b = $('#send')
  b.innerHTML = icon('loader', 'aiSpin') + (mode === 0 ? '' : '正在生成')
  b.disabled = true
  document
    .querySelectorAll('#root button,#root textarea,#root .rule input')
    .forEach((x) => (x.disabled = true))
  setTimeout(() => {
    remember()
    targets.forEach((i) => modify(getConfig(i)))
    if (theme) setTheme(theme)
    const p = getConfig(targets[0])
    const summary = `${p.region || '全部区域'} · ${p.status || '全部状态'} · ${subset(p).length} 条订单`
    state.history.push({ ask, summary, idx })
    if (mode === 1) {
      toggles = [p.search, p.picker, p.sort === -1]
      correction = false
    } else draft = ''
    waiting = false
    if (!theme) targets.forEach((i) => delete filters['small' + i])
    render()
    if (mode === 0) window.scrollTo({ top: document.body.scrollHeight, behavior: 'smooth' })
    else notify('已更新 · ' + summary)
  }, 650)
}

function orb() {
  return `<svg class="orb" viewBox="0 0 160 160" aria-hidden="true">
 <defs>
 <linearGradient id="silk" x1="0" y1="0" x2=".9" y2="1">
 <stop stop-color="#48defc"/><stop offset=".28" stop-color="#607bff"/><stop offset=".57" stop-color="#5832f8"/><stop offset=".8" stop-color="#a065ff"/><stop offset="1" stop-color="#f4b3ff"/></linearGradient>
 <radialGradient id="glow" cx=".33" cy=".25" r=".7"><stop stop-color="#fff" stop-opacity=".95"/><stop offset=".5" stop-color="#d3ddff" stop-opacity=".25"/><stop offset="1" stop-color="#cedaff" stop-opacity="0"/></radialGradient>
 <clipPath id="disk"><circle cx="80" cy="80" r="60"/></clipPath>
 </defs><g clip-path="url(#disk)"><circle cx="80" cy="80" r="60" fill="url(#silk)"/>
 ${Array.from({ length: 68 }, (_, i) => `<path d="M-4 ${38 + i * 1.4} C62 ${-36 + i * 1.9} 82 ${166 - i * 1.9} 161 ${27 + i * 1.4}" fill="none" stroke="white" stroke-opacity="${0.13 + Math.sin(i / 14) * 0.09}" stroke-width=".8"/>`).join('')}
 <path d="M-2 91C60 149 86 24 143 45L158 167H0Z" fill="url(#silk)" opacity=".68"/>
 ${Array.from({ length: 42 }, (_, i) => `<path d="M0 ${90 + i} C60 ${149 + i * 1.2} 86 ${24 + i * 1.4} 152 ${45 + i * 2}" stroke="#fff" stroke-opacity="${0.4 - i * 0.008}" stroke-width=".7" fill="none"/>`).join('')}
 <circle cx="80" cy="80" r="60" fill="url(#glow)"/></g>
 <path d="M80 46 Q82 76 111 79Q83 81 80 112Q77 82 49 79Q77 76 80 46" fill="white"/>
 <path d="M134 17Q135 30 147 31Q135 32 134 45Q133 32 121 31Q133 30 134 17" fill="#9365ff"/></svg>`
}
const quick = (titles) =>
  `<div class="suggestions row center">${titles.map((t, i) => btn(['text-search', 'chart-column', 'arrow-down-wide-narrow'][i], t, `fill('${['生成订单查询页，按客户名称搜索，支持筛选订单状态', '按区域汇总销售金额，画柱状图', '只看已完成的订单，金额降序'][i]}')`)).join('')}</div>`
function compose(start) {
  return `<div class="composer">${start ? file : ''}${inputBox(start ? '描述你想要的查询页，或者直接问我…' : '继续修改，例如「只看华东」', start ? 2 : 1)}
 <div class="row">${btn('paperclip', '查看上下文', 'sourceInfo()', 'icon')}${agentBtn}<span class="flex"></span>${!start ? btn('undo-2', '撤销', 'undo()', 'icon') : ''}<button class="main send" id="send" onclick="run()" aria-label="发送">${icon('arrow-up')}</button></div></div>`
}
function newChat() {
  if (state.history.length || draft) {
    overlay(
      '开始新对话？',
      '<p class="mt">当前对话和预览将清空，示例表格会保留。</p><div class="row end mt">' +
        btn('', '取消', "$('dialog').close()", 'stroke') +
        btn('', '新建对话', "$('dialog').close();clearChat()", 'main') +
        '</div>',
    )
  } else {
    toggleMobile()
    $('textarea').focus()
  }
}
function clearChat() {
  state.history = []
  state.page = base()
  back = []
  filters = {}
  draft = ''
  hide = false
  render()
}
function sidebar() {
  const history = state.history
  return `<aside ${hide ? 'style="display:none"' : ''}><div class="row">${brand}<span class="flex"></span>${btn('panel-left', '收起侧栏', 'toggleSide()', 'icon')}</div>
 ${btn('square-pen', '新建对话', 'newChat()', 'new')}
 <small>当前工作区</small><button class="soft" onclick="toggleMobile()">${icon('message-square')}订单查询设计</button>
 ${btn('layers', '页面预览', history.length ? 'preview()' : "notify('发送指令后，这里会显示生成的页面')", '', !history.length)}
 <small>上下文</small>${file}
 ${
   history.length
     ? '<small>本次对话</small>' +
       history
         .slice(-4)
         .map(
           (h, i) =>
             `<button class="history" onclick="recall(${Math.max(0, history.length - 4) + i})">${icon('corner-down-right')}<span>${esc(h.ask)}</span></button>`,
         )
         .join('')
     : ''
 }
 <div class="flex"></div>${btn('bot', '智能体与模型', 'agentInfo()')}${btn('palette', '工作台外观', 'themes()')}</aside>`
}
function recall(i) {
  fill(state.history[i].ask)
  toggleMobile()
}
function toggleMobile() {
  if (innerWidth <= 920) $('aside').classList.remove('open')
}
function toggleSide() {
  if (innerWidth <= 920) {
    $('aside').style.display = ''
    $('aside').classList.toggle('open')
  } else {
    hide = !hide
    render()
  }
}
function chat() {
  const turn = state.history.at(-1)
  return (
    sidebar() +
    `<main><header>${btn('panel-left', '切换侧栏', 'toggleSide()', 'icon openMenu')}<div class="row muted mini">${icon('bot')}Excel 查询助手</div><div class="flex"></div>${nav}<span class="flex"></span><small class="ready row optional">离线演示</small>${themeBtn}</header>` +
    (!turn
      ? `<div class="col welcome enter">${orb()}<h1>想用这份表格做什么？</h1><p>已识别销售订单的 6 个字段，可以开始设计了。</p>${compose(true)}${quick(['生成查询页', '按区域汇总', '查看已完成订单'])}</div>`
      : `<div class="talk col gap">${
          state.history.length > 1
            ? `<details><summary>之前的对话 · ${state.history.length - 1} 轮</summary>${state.history
                .slice(0, -1)
                .map((h) => `<p class="mt">${esc(h.ask)}</p><small>${h.summary}</small>`)
                .join('')}</details>`
            : ''
        }<div class="bubble">${esc(turn.ask)}</div>
 <div class="row"><span class="mark">${icon('sparkles')}</span><div>已生成${state.page.report ? '区域销售统计图' : '可交互的订单查询页'}。<br><small>${turn.summary}</small></div></div>
 <div class="enter"><div class="row sheethead"><h3 class="flex">${state.page.report ? '区域销售统计' : '销售订单查询'}</h3>${btn('expand', '展开预览', 'preview()', 'stroke')}</div>${result()}</div>
 ${quick(['返回查询页', '按区域汇总', '查看已完成订单'])}
 ${compose(false)}</div>`) +
    `<div class="note">本地示例 · 仅在当前页面保留对话</div></main>`
  )
}
function topBar(tools) {
  return `<header>${brand}${nav}<div class="row end">${tools}${themeBtn}</div></header>`
}
function scale(n) {
  zoom = n === 0 ? 1 : Math.max(0.7, Math.min(1.25, zoom + n))
  $('.flow').style.transform = 'scale(' + zoom + ')'
  $('#percent').textContent = Math.round(zoom * 100) + '%'
}
function graph() {
  const wire = '<div class="wire"><i></i></div>'
  const last = state.history.at(-1)
  return (
    topBar(
      btn('undo-2', '撤销', 'undo()', 'icon', !back.length) +
        btn('expand', '展示页面', 'preview()', 'stroke'),
    ) +
    `<main><div class="row flowhead"><h1>销售订单查询</h1>${icon('chevron-right')}<span class="muted">工作流</span><span class="flex"></span><span id="flag" class="ready row">${correction ? '有改动待运行' : '已运行 · ' + subset(state.page).length + ' 条'}</span></div>
 <div class="stage"><div class="flow" style="transform:scale(${zoom})">
 <section class="node"><div class="row nodeHead">${sheetIcon}<div class="flex"><h3>销售订单.xlsx</h3><small>126 行 · 6 个字段</small></div><span class="step">01</span></div>${fieldList}
 <div class="row foot"><span class="row ready flex">已解析</span>${btn('database', '数据源', 'sourceInfo()', 'mini')}</div></section>
 ${wire}
 <section class="node agent"><div class="row nodeHead"><span class="mark">${icon('sparkles')}</span><div class="flex"><h3>Excel 查询助手</h3><small>离线演示</small></div>${btn('settings-2', '智能体与模型', 'agentInfo()', 'icon')}<span class="step">02</span></div>
 <div class="pad">${inputBox('描述你的生成需求', 3)}
 <p class="muted mt">AI 识别的规则</p>
 ${['客户名称支持模糊搜索', '订单状态支持下拉筛选', '销售金额降序排列'].map((t, i) => `<label class="rule">${icon(['search', 'list-filter', 'arrow-down-wide-narrow'][i])}<span class="flex">${t}</span><input type="checkbox" ${toggles[i] ? 'checked' : ''} onchange="rules(${i},this.checked)"></label>`).join('')}
 <button class="main" id="send" onclick="run()">${icon('play')}重新运行</button></div></section>
 ${wire}
 <section class="node"><div class="row nodeHead"><span class="mark">${icon('panels-top-left')}</span><div class="flex"><h3>${state.page.report ? '区域销售统计' : '订单查询页'}</h3><small>结果预览</small></div>${btn('maximize-2', '放大', 'preview()', 'icon')}<span class="step">03</span></div>${result()}</section>
 </div></div>
 <footer><span class="row mini muted">${icon('workflow')}3 个节点 · 2 条连接</span><div class="row zoom">${btn('minus', '缩小', 'scale(-.1)', 'icon')}<span id="percent">${Math.round(zoom * 100)}%</span>${btn('plus', '放大', 'scale(.1)', 'icon')}${btn('scan', '还原', 'scale(0)', 'icon')}</div><span class="row end mini muted">${icon('check-check')}${last ? last.summary : '已生成查询页'}</span></footer></main>`
  )
}

function pick(i) {
  state.choice = state.choice === i ? -1 : i
  render()
}
function accept() {
  state.review = !state.review
  render()
}
function proof(i) {
  const p = getConfig(i),
    chosen = state.choice === i
  return `<article class="proof ${chosen ? 'chosen' : ''}">
 <header><div class="letter">${'AB'[i]}</div><div class="flex"><h2>${p.report ? '区域销售概览' : '订单明细查询'}</h2><small>${p.report ? '对比不同区域的销售表现' : '按客户和状态查找具体订单'}</small></div>
 ${btn('maximize-2', '放大', `preview(${i})`, 'icon')}
 ${state.review ? '' : btn(chosen ? 'check' : '', chosen ? '已选中' : '选这版', `pick(${i})`, chosen ? 'pick soft' : 'pick stroke')}</header>
 ${result(i)}</article>`
}
const sun = `<svg viewBox="0 0 60 60" class="sun" aria-hidden="true">${Array.from({ length: 15 }, (_, i) => `<path d="M30 5 L30 25" stroke="currentColor" stroke-width="5" stroke-linecap="round" transform="rotate(${i * 24} 30 30)"/>`).join('')}</svg>`
function scope() {
  overlay(
    '修改范围',
    '<div class="col mt">' +
      ['两版一起改', '仅修改 A 版', '仅修改 B 版']
        .map((s, j) =>
          btn(
            state.choice === j - 1 ? 'check' : 'columns-2',
            s,
            'state.choice=' + (j - 1) + ";$('dialog').close();render()",
            state.choice === j - 1 ? 'soft' : 'stroke',
          ),
        )
        .join('') +
      '</div>',
  )
}
function compare() {
  const c = state.choice,
    both = c === -1,
    last = state.history.at(-1)
  return (
    topBar(
      btn('file-spreadsheet', '销售订单.xlsx', 'sourceInfo()', 'mini'),
    ) +
    `<main><div class="row brief">${sun}<div class="flex"><h1>${state.review ? '我们继续打磨这一版。' : '同一份订单，两种看法。'}</h1>
 <p>${state.review ? '告诉我还需要调整什么，我会沿用已选的设计。' : '我用同一份数据做了两版。你可以一起调整，也可以选一版单独修改。'}</p></div>
 ${btn(state.review ? 'columns-2' : 'check', state.review ? '返回对比' : '采用所选方案', 'accept()', 'main', both)}</div>
 <div class="${state.review ? 'single' : 'compare'}">${state.review ? proof(c) : proof(0) + proof(1)}</div>
 <div class="ask">
 ${last ? `<p class="feedback muted">${last.idx < 0 ? '两版' : 'AB'[last.idx] + ' 版'}　·　${esc(last.ask)}　·　${last.summary}</p>` : ''}
 <div class="composer">${inputBox(both ? '告诉我怎么改两版，例如「只看华东订单」…' : '告诉我怎么修改 ' + 'AB'[c] + ' 版，例如「只看已完成的订单」…', 1)}
 <div class="row"><button class="soft" onclick="${state.review ? 'accept()' : 'scope()'}">${icon(both ? 'columns-2' : 'focus')}${both ? '两版一起改' : '仅修改 ' + 'AB'[c] + ' 版'}${!state.review ? icon('chevron-down') : ''}</button>
 <div class="optional">${agentBtn}</div><span class="flex"></span>${btn('undo-2', '撤销', 'undo()', 'icon', !back.length)}
 <button id="send" class="main" onclick="run()">继续修改 ${icon('arrow-up')}</button></div>
 </div><div class="note">Excel 查询助手 · 离线演示 · 126 条示例订单</div></div></main>`
  )
}
function render() {
  repaint()
  $('#root').innerHTML = [chat, graph, compare][mode]()
}
render()
