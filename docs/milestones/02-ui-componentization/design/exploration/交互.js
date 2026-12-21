const $ = (s) => document.querySelector(s),
  icon = (n) =>
    `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${icons[n]}</svg>`
const fields = ['客户名称', '订单编号', '所属区域', '创建日期', '订单状态', '销售金额'],
  regions = ['华东', '华南', '华北', '西南', '华中'],
  statuses = ['已完成', '处理中', '已取消']
const names =
  '青禾科技 云帆传媒 松屿设计 星野食品 远山贸易 拾光文化 南风制造 晨曦电子 海川物流 白露家居 北辰实业 启明教育 岩川科技 清泉商贸 墨石建筑 山海零售'.split(
    ' ',
  )
let seed = 408,
  rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647
const rows = Array.from({ length: 126 }, (_, i) => [
  names[i % 16],
  'SO-26' + (1126 - i),
  regions[Math.floor(rand() ** 1.45 * 5)],
  '2026-12-' +
    String(
      18 - [7, 18, 26, 39, 45, 54, 66, 71, 81, 89, 101, 110, 116, 126].findIndex((n) => i < n),
    ).padStart(2, '0'),
  statuses[Math.floor(rand() ** 2.3 * 3)],
  Math.floor(160 + rand() * 2180) * 10,
])
const money = (x) => '¥' + Math.round(x).toLocaleString('en-US'),
  sum = (r) => r.reduce((s, x) => s + x[5], 0)
const escaped = (v) => v.replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;')
let mode,
  full = false,
  q = '',
  statusFilter = '',
  region = '',
  page = 0,
  draft = '',
  timer
let state = {
  theme: 0,
  cols: fields.map(() => true),
  sort: 3,
  dir: -1,
  compact: false,
  report: false,
  choice: 0,
}
try {
  state.theme = Number(localStorage.getItem('studio-demo-theme')) || 0
} catch {}
const past = [],
  save = () => past.push(structuredClone(state))
function tell(msg) {
  $('#notice').textContent = msg
  clearTimeout(timer)
  timer = setTimeout(() => ($('#notice').textContent = ''), 2600)
}
function undo() {
  if (past.length) {
    state = past.pop()
    page = 0
    render()
    tell('已撤销上次设计')
  }
}
function theme(v) {
  save()
  state.theme = +v
  render()
}
function resetStyle() {
  save()
  state.theme = 0
  state.compact = false
  render()
  tell('已恢复浅色和默认行距')
}
function select(label, options, value, action) {
  return `<select aria-label="${label}" onchange="${action}">${options.map((x, i) => `<option value="${i}" ${i === value ? 'selected' : ''}>${x}</option>`).join('')}</select>`
}
function route() {
  mode = ['B', 'C'].includes(location.hash.slice(1)) ? location.hash.slice(1) : 'A'
  full = false
  state.report = mode === 'C'
  state.choice = 0
  state.cols = fields.map(() => true)
  state.sort = 3
  state.dir = -1
  draft = ''
  past.length = 0
  render()
  scrollTo(0, 0)
}
onhashchange = route
function btn(n, label, action, cls = '', disabled = false) {
  return `<button class="${cls}" title="${label}" aria-label="${label}" onclick="${action}" ${disabled ? 'disabled' : ''}>${icon(n)}${cls.includes('only') ? '' : label}</button>`
}
const source = `<div class="row source">${icon('sheet')}销售订单.xlsx　/　示例数据 · 126 行</div>`
function render() {
  document.body.className = mode
  document.body.dataset.t = state.theme
  try {
    localStorage.setItem('studio-demo-theme', state.theme)
  } catch {}
  $('header').style.display = full ? 'none' : ''
  $('header').innerHTML =
    `<div class="row brand"><img alt="" src="../../../../design/logo.svg">Agent Studio</div><nav>${['A　表格直编', 'B　任务引导', 'C　看板联查'].map((x) => `<a href="#${x[0]}" class="${x[0] === mode ? 'active' : ''}">${x}</a>`).join('')}</nav><div class="row">${select('全局主题', ['浅色', '蓝白商务', '深色'], state.theme, 'theme(this.value)')}${btn('settings-2', '设计设置', 'settings()', 'only outline')}</div>`
  const tools =
    btn('undo-2', '撤销', 'undo()', 'outline only', !past.length) +
    btn('expand', '正式展示', 'present()', 'primary')
  const title = state.report ? '销售概览' : '销售订单'
  const head = `<div class="row wrap"><div class="grow"><h1>${title}</h1>${full ? '' : source}</div>${full ? btn('chevron-left', '返回设计', 'present()', 'outline') : tools}</div>`
  $('main').innerHTML =
    (full
      ? head
      : mode === 'B'
        ? intro() +
          `<div class="row section"><h2 class="grow" id="preview">页面预览</h2>${tools}</div>`
        : head + promptBar()) + '<div id="output" class="mt"></div>'
  output()
}
function present() {
  full = !full
  render()
  scrollTo(0, 0)
}
function promptBar() {
  const hints = mode === 'A' ? ['金额降序', '紧凑行距', '按区域汇总'] : ['切换深色', '返回明细']
  return `<form class="row field prompt mt" onsubmit="send();return false">${icon('sparkles')}<input class="grow" aria-label="设计指令" value="${escaped(draft)}" oninput="draft=this.value" placeholder="描述你想要的页面，例如「按金额降序」">${mode === 'B' ? '' : hints.map((x) => `<button type="button" onclick="send('${x}')">${x}</button>`).join('')}<button class="primary" aria-label="应用指令">${mode === 'B' ? '生成页面' + icon('arrow-right') : icon('arrow-up')}</button></form>`
}
const cmds = [
  '按客户名称查询订单',
  '按销售金额降序，仅展示客户名称、所属区域、销售金额',
  '按区域汇总销售金额，显示趋势图',
]
function choose(i) {
  state.choice = i
  draft = cmds[i]
  render()
  $('.prompt input').focus({ preventScroll: true })
}
function send(v = draft || (mode === 'B' ? cmds[state.choice] : '')) {
  save()
  if (/深色|蓝白|浅色/.test(v)) state.theme = v.includes('深色') ? 2 : v.includes('蓝白') ? 1 : 0
  else if (/紧凑|宽松/.test(v)) state.compact = v.includes('紧凑')
  else if (/汇总|统计|图|报表/.test(v)) state.report = true
  else if (/明细|查询|降序|升序|展示/.test(v)) {
    state.report = false
    state.cols = fields.map((x) => !v.includes('仅展示') || v.split('仅展示')[1].includes(x))
    if (!state.cols.some(Boolean)) state.cols.fill(true)
    state.sort = /金额/.test(v) ? 5 : 3
    state.dir = v.includes('升序') ? 1 : -1
  } else {
    past.pop()
    tell('示例指令可试「金额降序」「按区域汇总」「切换深色」')
    return
  }
  draft = ''
  page = 0
  render()
  tell('已应用 · ' + v)
  if (mode === 'B') $('#preview').scrollIntoView({ behavior: 'smooth' })
}
function art(i) {
  const [bg, c] = [
    ['#dcebe3', '#217866'],
    ['#f7e3d4', '#c55b31'],
    ['#e6e3f6', '#7660bc'],
  ][i]
  return `<svg class="art" viewBox="0 0 300 160"><rect width="300" height="160" fill="${bg}"/><g transform="rotate(-7 150 80)"><rect x="79" y="32" width="156" height="108" rx="9" fill="${c}" opacity=".22"/><rect x="72" y="23" width="156" height="108" rx="9" fill="white"/><rect x="88" y="39" width="56" height="8" rx="4" fill="${c}"/>${[0, 1, 2, 3].map((j) => (i === 2 ? `<rect x="${94 + j * 30}" y="${110 - [27, 40, 32, 52][j]}" width="18" height="${[27, 40, 32, 52][j]}" rx="4" fill="${c}" opacity="${0.4 + j * 0.2}"/>` : `<rect x="88" y="${59 + j * 15}" width="121" height="7" fill="${c}" opacity=".14" rx="3"/><rect x="88" y="${59 + j * 15}" width="${i ? 88 - j * 14 : 35}" height="7" rx="3" fill="${c}" opacity=".65"/>`)).join('')}</g><g fill="${c}" stroke="${c}" stroke-width="8" stroke-linecap="round">${['<path d="M218 98l26 26"/><circle cx="199" cy="80" r="28" fill="#ffffffaa"/>', '<circle cx="212" cy="93" r="29"/><path d="M212 108V79m-12 11 12-12 12 12" stroke="white" stroke-width="5"/>', '<path d="M165 74l25-25 17 10 34-31m-23 0h23v22" fill="none"/>'][i]}</g></svg>`
}
function intro() {
  return (
    `<div class="hero">${source}<h1>这份订单表，你想怎么看？</h1><p>选一个起点，再用自己的话调整。</p></div><div class="grid">${['查一笔订单', '找出大额订单', '看销售走势'].map((x, i) => `<button class="box choice ${state.choice === i ? 'active' : ''}" aria-pressed="${state.choice === i}" onclick="choose(${i})">${art(i)}<h2>${x}</h2><p>${['按客户名或单号快速检索', '按金额排名，保留三个关键字段', '汇总各区销售额和每日趋势'][i]}</p>${icon(state.choice === i ? 'circle-check' : 'arrow-right')}</button>`).join('')}</div>` +
    promptBar().replace('value=""', 'value="' + cmds[state.choice] + '"')
  )
}

function filter(k, v) {
  if (k === 0) q = v
  if (k === 1) region = regions[v - 1] || ''
  if (k === 2) statusFilter = statuses[v - 1] || ''
  if (k === 3) q = region = statusFilter = ''
  page = 0
  output()
  if (k === 0) {
    const input = $('#query')
    input.focus({ preventScroll: true })
    input.setSelectionRange(input.value.length, input.value.length)
  }
}
function sortBy(k) {
  save()
  state.dir = state.sort === k ? -state.dir : -1
  state.sort = k
  page = 0
  output()
  $('button[title="撤销"]')?.removeAttribute('disabled')
}
function output() {
  const data = rows.filter(
    (x) =>
      (!region || x[2] === region) &&
      (!statusFilter || x[4] === statusFilter) &&
      (x[0] + x[1]).toLowerCase().includes(q.trim().toLowerCase()),
  )
  const k = state.sort
  data.sort((a, b) => state.dir * (k === 5 ? a[k] - b[k] : a[k].localeCompare(b[k], 'zh')))
  const count = Math.max(1, Math.ceil(data.length / 10)),
    cols = fields.map((_, i) => i).filter((i) => state.cols[i])
  const filters = `<div class="row toolbar"><label class="field">${btn('search', '搜索', "filter(0,$('#query').value)", 'only')}<input id="query" type="search" placeholder="客户名称或订单编号" aria-label="查找订单" value="${escaped(q)}" onsearch="if(!this.value)filter(0,this.value)" onkeydown="if(event.key==='Enter'&&!event.isComposing)filter(0,this.value)"></label>${select('所属区域', ['全部区域', ...regions], regions.indexOf(region) + 1, 'filter(1,this.value)')}${select('订单状态', ['全部状态', ...statuses], statuses.indexOf(statusFilter) + 1, 'filter(2,this.value)')}<button onclick="filter(3)">重置</button><div class="grow"></div>${full ? '' : btn('sliders-horizontal', '字段', 'settings(true)', 'outline') + btn(state.report ? 'table-2' : 'chart-column', state.report ? '只看明细' : '统计报表', "send('" + (state.report ? '返回明细' : '统计报表') + "')", 'outline')}</div>`
  $('#output').innerHTML =
    `<div class="box">${filters}${state.report ? '</div>' + (data.length ? charts(data) : '') + '<div class="box mt"><div class="row pad"><h2>订单明细</h2><small>共 ' + data.length + ' 条</small></div>' : ''}
 <div class="scroll"><table class="${state.compact ? 'compact' : ''}"><thead><tr><th class="num">#</th>${cols.map((i) => `<th class="${i === 5 ? 'money' : ''}"><button onclick="sortBy(${i})">${fields[i]}${icon(i === k ? (state.dir === 1 ? 'arrow-up' : 'arrow-down') : 'arrow-up-down')}</button></th>`).join('')}</tr></thead>
 <tbody>${data
   .slice(page * 10, page * 10 + 10)
   .map(
     (x, j) =>
       `<tr><td class="num">${page * 10 + j + 1}</td>${cols.map((i) => `<td class="${['', 'id', '', '', '', 'money'][i]}">${i === 5 ? money(x[i]) : i === 4 ? `<span class="badge s${statuses.indexOf(x[i])}">${x[i]}</span>` : x[i]}</td>`).join('')}</tr>`,
   )
   .join('')}</tbody></table></div>
 ${data.length ? '' : '<div class="pad">没有匹配的订单，请调整条件或重置。</div>'}<footer class="row"><small class="grow">共 ${data.length} 条　合计　${money(sum(data))}</small>${btn('chevron-left', '上一页', 'page--;output()', 'only outline', !page)}　${page + 1} / ${count}　${btn('chevron-right', '下一页', 'page++;output()', 'only outline', page + 1 >= count)}</footer></div>`
}
function charts(data) {
  const days = Array.from({ length: 14 }, (_, i) => data.filter((x) => +x[3].slice(-2) === 5 + i))
  const total = sum(data),
    daily = days.map(sum),
    top = Math.ceil(Math.max(...daily) / 40000) * 40000
  const points = (arr, w, h, max) =>
    arr.map((x, i) => [(i * w) / 13, h - (x * h) / max].join(',')).join(' ')
  const ranks = regions
    .map((r, i) => [r, sum(data.filter((x) => x[2] === r)), i])
    .sort((a, b) => b[1] - a[1])
  return `<div class="grid mt">${['销售总额', '订单数', '平均订单金额']
    .map((name, i) => {
      const arr = [daily, days.map((x) => x.length), days.map((x) => sum(x) / (x.length || 1))][i]
      return `<div class="box metric"><small>${name}</small><div class="row"><div class="value grow">${[money(total), data.length, money(total / data.length)][i]}</div><svg viewBox="-2 -3 114 48" class="spark"><polyline points="${points(arr, 110, 42, Math.max(...arr))}" stroke="${['var(--a)', 'var(--other)', '#e19042'][i]}" fill="none" stroke-width="2.4" stroke-linejoin="round"/></svg></div></div>`
    })
    .join('')}</div>
 <div class="charts"><div class="box pad"><div class="row"><h2 class="grow">每日销售额</h2><small>2026 年 12 月 · 元</small></div>
 <svg viewBox="0 0 670 242" class="plot" role="img" aria-label="每日销售额折线图"><defs><linearGradient id="fill" x2="0" y2="1"><stop stop-color="var(--a)" stop-opacity=".27"/><stop offset="1" stop-color="var(--a)" stop-opacity=".01"/></linearGradient></defs><g transform="translate(52 14)">
 ${[0, 1, 2, 3, 4].map((i) => `<path d="M0 ${i * 48}h600" stroke="var(--line)" stroke-dasharray="4 4"/><text x="-10" y="${i * 48 + 4}" text-anchor="end" font-size="12" fill="var(--muted)">${((4 - i) * top) / 40000}万</text>`).join('')}
 <polygon points="0,192 ${points(daily, 600, 192, top)} 600,192" fill="url(#fill)"/><polyline points="${points(daily, 600, 192, top)}" fill="none" stroke="var(--a)" stroke-width="3" stroke-linejoin="round"/>
 ${daily.map((x, i) => `<circle cx="${(600 * i) / 13}" cy="${192 - (x * 192) / top}" r="4" fill="var(--paper)" stroke="var(--a)" stroke-width="2"><title>12 月 ${5 + i} 日　${money(x)}</title></circle><text x="${(600 * i) / 13}" y="218" fill="var(--muted)" text-anchor="middle" font-size="12">${5 + i}</text>`).join('')}</g></svg></div>
 <div class="box pad"><div class="row"><h2 class="grow">区域销售排名</h2><small>${region ? '再点一次取消' : '点击区域筛选'}</small></div><div class="mt">${ranks.map(([r, n, i]) => `<button class="rank" onclick="filter(1,${region === r ? 0 : i + 1})" ${n ? '' : 'disabled'}><span class="row">${r}<span class="grow"></span><b>${money(n)}</b></span><span class="track"><i style="width:${(100 * n) / ranks[0][1]}%"></i></span></button>`).join('')}</div></div></div>`
}
function settings(columns = false) {
  const d = $('dialog')
  d.innerHTML = `<div class="row"><h2 class="grow">${columns ? '显示字段' : '设计设置'}</h2>${btn('x', '关闭', "$('dialog').close()", 'only')}</div>${columns ? fields.map((x, i) => `<label><input type="checkbox" ${state.cols[i] ? 'checked' : ''}>　${x}</label>`).join('') + '<p id="error" role="alert"></p><button class="primary" onclick="applyCols()">应用字段</button>' : `<p class="mt">全局主题</p><div class="row mt">${select('全局主题', ['浅色', '蓝白商务', '深色'], state.theme, 'theme(this.value)')}<button class="outline" onclick="resetStyle();settings()">恢复默认样式</button></div><p class="mt">行距</p><div class="row mt">${select('行距', ['标准', '紧凑'], +state.compact, 'save();state.compact=!!+this.value;render()')}</div><p class="mt muted">仅演示工作台，使用模拟数据和预设指令。切换方案保留筛选条件，重置指令草稿和撤销记录。</p>`}`
  if (!d.open) d.showModal()
}
function applyCols() {
  const cols = Array.from(document.querySelectorAll('dialog input'), (x) => x.checked)
  if (!cols.some(Boolean)) {
    $('#error').textContent = '请至少保留一个字段'
    return
  }
  save()
  state.cols = cols
  $('dialog').close()
  render()
}
route()
