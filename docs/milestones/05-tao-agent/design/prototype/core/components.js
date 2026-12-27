/* ==========================================================================
   Tao Agent 第五期原型 · 核心底座 3/4：公共组件、基础壳体与共享动效 (components.js)
   职责：LOGO 06-F 与 Lucide 图标库、Toast 与双维主题控制、顶栏/侧栏/浮层、12 列通用画布组件渲染器、统一弹窗调度器及首页/登录页斜纹动效引擎。
   依赖：core/mock-data.js, core/state.js
   ========================================================================== */

/* ==========================================================================
   ICON & BRAND LIBRARY (LOGO 06-F + Lucide 1.8px Vectors)
   ========================================================================== */
const LOGO_SVG = (size = 30, cls = '') => `<svg class="${cls}" width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" aria-hidden="true">
  <defs>
    <clipPath id="c6fClip_${size}"><circle cx="32" cy="32" r="22"/></clipPath>
    <linearGradient id="c6fDome_${size}" x1="10" y1="10" x2="52" y2="30" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="var(--c1)"/><stop offset="1" stop-color="var(--c2)"/>
    </linearGradient>
  </defs>
  <g clip-path="url(#c6fClip_${size})"><g transform="rotate(-45 32 32)">
    <rect x="4" y="6" width="56" height="24.2" fill="url(#c6fDome_${size})"/>
    <g class="c6f-r1"><rect x="2" y="33.3" width="30.5" height="4.8" rx="1.6" fill="var(--c2)"/><rect x="35.3" y="33.3" width="26" height="4.8" rx="1.6" fill="var(--c3)"/></g>
    <g class="c6f-r2"><rect x="2" y="40.9" width="23" height="3.7" rx="1.5" fill="var(--c4)"/><rect x="27.8" y="40.9" width="34" height="3.7" rx="1.5" fill="var(--c1)"/></g>
    <g class="c6f-r3"><rect x="2" y="47.3" width="33.5" height="2.6" rx="1.2" fill="var(--c3)"/><rect x="38.2" y="47.3" width="22" height="2.6" rx="1.2" fill="var(--c4)"/></g>
    <g class="c6f-r4"><rect x="8" y="52.0" width="48" height="1.6" rx=".8" fill="var(--c2)"/></g>
  </g></g>
</svg>`;

const ICONS = {
  plus:'<path d="M12 5v14M5 12h14"/>',
  sparkles:'<path d="M9.9 15.5 12 21l2.1-5.5L20 13.5l-5.9-2L12 6l-2.1 5.5L4 13.5l5.9 2Z"/><path d="M19 3v4M21 5h-4M5 3v3M6.5 4.5h-3"/>',
  bot:'<rect x="3" y="11" width="18" height="10" rx="2"/><circle cx="12" cy="5" r="2"/><path d="M12 7v4"/><line x1="8" y1="16" x2="8" y2="16.01"/><line x1="16" y1="16" x2="16" y2="16.01"/>',
  layout:'<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>',
  db:'<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.66 3.58 3 8 3s8-1.34 8-3V5"/><path d="M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3"/>',
  sheet:'<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M3 15h18M9 3v18"/>',
  share:'<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="M8.6 13.5 15.4 17.5M15.4 6.5 8.6 10.5"/>',
  link:'<path d="M10 13a5 5 0 0 0 7.5.5l2.5-2.5a5 5 0 0 0-7-7l-1.5 1.5"/><path d="M14 11a5 5 0 0 0-7.5-.5L4 13a5 5 0 0 0 7 7l1.5-1.5"/>',
  settings:'<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09c-.66 0-1.25.4-1.51 1Z"/>',
  sliders:'<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/>',
  shield:'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/>',
  shieldCheck:'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="m9 12 2 2 4-4"/>',
  shieldAlert:'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="M12 8v4M12 16h.01"/>',
  check:'<path d="m5 12 5 5L20 7"/>',
  x:'<path d="M18 6 6 18M6 6l12 12"/>',
  alert:'<path d="m10.3 3.9-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.7-3.1l-8-14a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4M12 17h.01"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  refresh:'<path d="M21 12a9 9 0 1 1-2.64-6.36L21 8"/><path d="M21 3v5h-5"/>',
  eye:'<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>',
  eyeOff:'<path d="M10.6 5.1A10 10 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-2.2 3.1M6.3 6.4C3.5 8.4 2 12 2 12s3.5 7 10 7c1.9 0 3.5-.6 4.9-1.4M9.9 9.9a3 3 0 0 0 4.2 4.2M3 3l18 18"/>',
  lock:'<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  send:'<path d="M12 19V5M5 12l7-7 7 7"/>',
  search:'<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  chevronRight:'<path d="m9 18 6-6-6-6"/>',
  chevronDown:'<path d="m6 9 6 6 6-6"/>',
  arrowLeft:'<path d="M19 12H5M12 19l-7-7 7-7"/>',
  arrowRight:'<path d="M5 12h14M12 5l7 7-7 7"/>',
  arrowUp:'<path d="M12 19V5M5 12l7-7 7 7"/>',
  arrowDown:'<path d="M12 5v14M19 12l-7 7-7-7"/>',
  grip:'<circle cx="9" cy="5" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="9" cy="19" r="1"/><circle cx="15" cy="5" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="15" cy="19" r="1"/>',
  undo:'<path d="M9 14 4 9l5-5"/><path d="M20 20v-7a4 4 0 0 0-4-4H4"/>',
  redo:'<path d="m15 14 5-5-5-5"/><path d="M4 20v-7a4 4 0 0 1 4-4h12"/>',
  history:'<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>',
  flask:'<path d="M10 2v6.5L4.7 17.7A2 2 0 0 0 6.4 21h11.2a2 2 0 0 0 1.7-3.3L14 8.5V2"/><path d="M8.5 2h7M7 15h10"/>',
  code:'<path d="m16 18 6-6-6-6M8 6l-6 6 6 6"/>',
  users:'<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
  pen:'<path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3Z"/>',
  trash:'<path d="M3 6h18M8 6V4h8v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>',
  logOut:'<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/>',
  copy:'<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  barChart:'<path d="M18 20V10M12 20V4M6 20v-6"/>',
  pieChart:'<path d="M21.21 15.89A10 10 0 1 1 8 2.83"/><path d="M22 12A10 10 0 0 0 12 2v10Z"/>',
  lineChart:'<path d="M3 3v18h18"/><path d="m19 9-5 5-4-4-3 3"/>',
  card:'<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 10h4M7 14h8"/>',
  filter:'<polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/>',
  sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
  moon:'<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79Z"/>',
  upload:'<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/>',
  panelClose:'<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18"/>',
  external:'<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>',
  layers:'<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>',
  type:'<polyline points="4 7 4 4 20 4 20 7"/><line x1="9" y1="20" x2="15" y2="20"/><line x1="12" y1="4" x2="12" y2="20"/>',
  fileText:'<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/>',
  cpu:'<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 1v3M15 1v3M9 20v3M15 20v3M20 9h3M20 14h3M1 9h3M1 14h3"/>',
  archive:'<rect x="2" y="4" width="20" height="5" rx="1"/><path d="M4 9v9a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9"/><path d="M10 13h4"/>',
  rotateCcw:'<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',
  folder:'<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
  arrowRightLeft:'<path d="m16 3 4 4-4 4"/><path d="M20 7H4"/><path d="m8 21-4-4 4-4"/><path d="M4 17h16"/>',
  wrench:'<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76Z"/>',
  ban:'<circle cx="12" cy="12" r="10"/><path d="m4.9 4.9 14.2 14.2"/>',
  info:'<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
  key:'<circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/>',
  userX:'<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><line x1="17" y1="8" x2="22" y2="13"/><line x1="22" y1="8" x2="17" y2="13"/>',
  userCheck:'<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><polyline points="16 11 18 13 22 9"/>',
  zoomIn:'<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/>',
  zoomOut:'<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="8" y1="11" x2="14" y2="11"/>'
};
const ic = (name, cls = '') => `<svg class="ic ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ''}</svg>`;
const esc = s => String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');


let toastTimer;
function toast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2800);
}

function resolveMode(mode) {
  if (mode === 'system') return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  return mode;
}
function applyTheme(accentOverride, modeOverride) {
  document.documentElement.dataset.accent = accentOverride || S.accent;
  document.documentElement.dataset.mode = modeOverride || resolveMode(S.mode);
}


/* ==========================================================================
   CONTROLLERS & MASTER RENDER (With Seamless Focus Preservation & Persistence)
   ========================================================================== */
function togglePop(name, e) { if (e) e.stopPropagation(); UI.popover = UI.popover === name ? null : name; render(); }
function closePop() { UI.popover = null; render(); }

function flashCanvas() { const g = document.getElementById('mainCanvasGrid'); if (g) { g.classList.remove('anim-flash'); void g.offsetWidth; g.classList.add('anim-flash'); } }


/* ==========================================================================
   RENDER · SHARED CHROME
   ========================================================================== */
function renderThemePopover() {
  const curAccent = ACCENTS.find(a => a.id === S.accent) || ACCENTS[0];
  return `<div class="pop-layer" style="width:276px" onclick="event.stopPropagation()">
    <div class="pop-head"><span>外观与四色和弦主题</span><button class="btn-ghost btn-icon-sm" onclick="closePop()">${ic('x','ic-sm')}</button></div>
    <div class="pop-body" style="display:flex;flex-direction:column;gap:12px">
      <div>
        <div class="prop-label" style="margin-bottom:6px">外观模式</div>
        <div class="seg-tabs" style="width:100%;display:grid;grid-template-columns:repeat(3,1fr)">
          ${[['light','浅色','sun'],['dark','深色','moon'],['system','系统','cpu']].map(([m,l,i]) => `
            <button class="seg-tab ${S.mode===m?'active':''}" style="justify-content:center" onclick="S.mode='${m}';render()">${ic(i,'ic-sm')}${l}</button>
          `).join('')}
        </div>
      </div>
      <div>
        <div class="prop-label" style="margin-bottom:6px">四色交响色系</div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
          ${ACCENTS.map(a => `
            <button onclick="S.accent='${a.id}';render()" style="padding:9px 10px;border-radius:10px;border:1.5px solid ${S.accent===a.id?'var(--primary)':'var(--border)'};background:${S.accent===a.id?'var(--accent)':'var(--secondary)'};display:flex;align-items:center;justify-content:space-between;font-size:12.5px;font-weight:600">
              <span>${a.name}</span>
              <span class="chord-dots">${a.dots.map(c => `<i style="background:${c}"></i>`).join('')}</span>
            </button>
          `).join('')}
        </div>
      </div>
      <div style="font-size:11.5px;color:var(--muted-foreground)">分享页锁定发布时的色系与深浅外观。当前：${curAccent.name}。</div>
    </div>
  </div>`;
}

function renderDemoToolsPopover() {
  const src = getSource(UI.screen === 'editor' ? getBoard().sourceId : UI.selectedSourceId);
  return `<div class="pop-layer" style="width:410px" onclick="event.stopPropagation()">
    <div class="pop-head">
      <span style="display:inline-flex;align-items:center;gap:6px">${ic('flask','ic-sm')} 演示工具（角色、页面与第五稿全状态直达）</span>
      <button class="btn-ghost btn-icon-sm" onclick="closePop()">${ic('x','ic-sm')}</button>
    </div>
    <div class="pop-body scroll" style="display:flex;flex-direction:column;gap:10px">
      <div style="padding:9px 10px;border-radius:10px;border:1px solid var(--border);background:var(--secondary);display:flex;flex-direction:column;gap:6px">
        <div style="font-size:11.5px;font-weight:700;color:var(--muted-foreground)">角色与身份切换</div>
        <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:5px">
          <button class="btn btn-xs ${S.role==='biz'&&S.userId==='u_linxia'?'btn-primary':''}" onclick="switchUser('u_linxia');switchRoleFromDemo('biz')">业务 · 林夏</button>
          <button class="btn btn-xs ${S.role==='admin'?'btn-warn':''}" onclick="switchRoleFromDemo('admin')">${ic('shield','ic-sm')} 管理员</button>
          <button class="btn btn-xs" onclick="logoutAccount()">登录 / 注册</button>
        </div>
      </div>

      <div style="display:flex;flex-direction:column;gap:5px">
        <div style="font-size:11.5px;font-weight:700;color:var(--muted-foreground)">四大横切状态直达（空态 / 异常 / 权限 / 确认）</div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:5px">
          <button class="btn btn-xs btn-soft" onclick="runScenario('empty_new_user')">空状态 · 新注册无源</button>
          <button class="btn btn-xs btn-warn" onclick="runScenario('component_states')">加载排队与组件五态</button>
          <button class="btn btn-xs btn-danger" onclick="runScenario('forbidden_403')">权限不足 · 403 拦截</button>
          <button class="btn btn-xs btn-danger" onclick="runScenario('login_disabled')">已停用账号禁登录</button>
        </div>
      </div>

      <div style="display:flex;flex-direction:column;gap:5px">
        <div style="font-size:11.5px;font-weight:700;color:var(--muted-foreground)">新增模块与第五稿复审重点</div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:5px">
          <button class="btn btn-xs btn-soft" onclick="runScenario('admin_users_handover')">${ic('arrowRightLeft','ic-sm')} 一键资产交接</button>
          <button class="btn btn-xs btn-warn" onclick="runScenario('admin_disabled_revoke')">停用账号直接撤分享</button>
          <button class="btn btn-xs btn-soft" onclick="runScenario('personal_files')">${ic('folder','ic-sm')} 个人文件与关系</button>
          <button class="btn btn-xs" onclick="runScenario('archive_restore')">${ic('archive','ic-sm')} 归档与恢复看板</button>
          <button class="btn btn-xs btn-danger" onclick="runScenario('csv_no_header_demo')">CSV 无表头拦截</button>
          <button class="btn btn-xs btn-warn" onclick="runScenario('csv_ambiguous_demo')">CSV 编码/日期核对</button>
          <button class="btn btn-xs btn-warn" onclick="runScenario('incompat_update_demo')">文件不兼容换版</button>
          <button class="btn btn-xs btn-danger" onclick="runScenario('file_ref_delete')">文件引用保护删除</button>
          <button class="btn btn-xs btn-soft" onclick="runScenario('admin_dual_switches')">双开关与并发配置</button>
          <button class="btn btn-xs" onclick="runScenario('admin_ai_locked')">未授权 AI 助手空态</button>
        </div>
      </div>

      <div style="display:flex;flex-direction:column;gap:5px">
        <div style="font-size:11.5px;font-weight:700;color:var(--muted-foreground)">对话、低代码、核对与访客分享</div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:5px">
          <button class="btn btn-xs btn-soft" onclick="runScenario('lowcode_edit')">低代码四栏编辑器</button>
          <button class="btn btn-xs btn-warn" onclick="runScenario('draft_unconfirmed')">口径澄清与公式确认</button>
          <button class="btn btn-xs btn-warn" onclick="runScenario('missing_input_caliber')">缺少必要字段拦截</button>
          <button class="btn btn-xs btn-warn" onclick="runScenario('wait_escalation')">关系缺失暂停转派</button>
          <button class="btn btn-xs btn-danger" onclick="runScenario('audit_swap')">文件错连核对拦截</button>
          <button class="btn btn-xs btn-warn" onclick="runScenario('db_live_inconclusive')">四库实时未核实</button>
          <button class="btn btn-xs btn-ok" onclick="runScenario('no_ai_reuse')">停 AI 无模型直查</button>
          <button class="btn btn-xs" onclick="runScenario('schema_err')">Schema 悬空 ID 拦截</button>
        </div>
        <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:4px;margin-top:2px">
          <button class="btn btn-xs" onclick="runScenario('guest_dark_share')">加密分享</button>
          <button class="btn btn-xs btn-danger" onclick="runScenario('share_locked_5')">错5次锁</button>
          <button class="btn btn-xs btn-warn" onclick="runScenario('share_paused_maint')">维护暂停</button>
          <button class="btn btn-xs btn-danger" onclick="runScenario('share_ended_neutral')">永久失效</button>
        </div>
      </div>

      <div style="border-top:1px solid var(--border);padding-top:8px;display:flex;flex-direction:column;gap:7px">
        <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">
          <button class="btn btn-xs ${S.aiEnabled?'btn-ok':'btn-danger'}" onclick="S.aiEnabled=!S.aiEnabled;toast(S.aiEnabled?'已恢复 AI 与 Worker':'已停用模型与 Worker');render()">${S.aiEnabled?'AI & Worker 运行中':'AI & Worker 已停用'}</button>
          ${src && src.type==='mysql'?`<button class="btn btn-xs" onclick="getSource('${src.id}').addDelta+=20;toast('源库甲区已增加 20 元，请刷新页面核对');render()">源库甲区 +20 元</button>`:''}
          <button class="btn btn-xs btn-danger" style="margin-left:auto" onclick="runScenario('reset_all')">清空并重置</button>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px">
          <label style="font-size:11px;color:var(--muted-foreground)">查询故障注入
            <select class="select" style="height:26px;font-size:11.5px;margin-top:2px" onchange="getSource('${src.id}').fault=this.value;render()">
              ${FAULTS.map(f => `<option ${src.fault===f?'selected':''}>${f}</option>`).join('')}
            </select>
          </label>
          <label style="font-size:11px;color:var(--muted-foreground)">Schema 校验
            <select class="select" style="height:26px;font-size:11.5px;margin-top:2px" onchange="S.schemaState=this.value;render()">
              ${SCHEMA_STATES.map(f => `<option ${S.schemaState===f?'selected':''}>${f}</option>`).join('')}
            </select>
          </label>
        </div>
      </div>
    </div>
  </div>`;
}


function renderIdentityPopover() {
  const isAdmin = S.role === 'admin', user = currentUser(), initial = esc(Array.from(user.name)[0]);
  return `<div class="account-pop" data-account-menu onclick="event.stopPropagation()">
    <div class="account-pop-info">
      <span class="avatar-circle ${isAdmin?'admin':''}" style="width:32px;height:32px;font-size:13px;flex-shrink:0">${isAdmin?'管':initial}</span>
      <div style="min-width:0;flex:1">
        <div style="font-weight:680;font-size:13px;line-height:1.25">${isAdmin?'管理员':esc(user.name)}</div>
        <div style="font-size:11.5px;color:var(--muted-foreground);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${isAdmin?ADMIN_ACCOUNT:esc(user.account)}</div>
      </div>
    </div>
    <div class="account-pop-sep"></div>
    <button class="account-pop-item" data-logout-btn onclick="logoutAccount()">${ic('logOut','ic-sm')} 退出登录</button>
  </div>`;
}

function renderThemePill() {
  const curAccent = ACCENTS.find(a => a.id === S.accent) || ACCENTS[0];
  return `<div class="pop-wrap">
      <button class="theme-pill" onclick="togglePop('theme',event)">
        <span class="chord-dots">${curAccent.dots.map(c => `<i style="background:${c}"></i>`).join('')}</span>
        ${ic(resolveMode(S.mode)==='dark'?'moon':'sun','ic-sm')}
        <span>${curAccent.name}</span>
      </button>
      ${UI.popover==='theme'?renderThemePopover():''}
    </div>`;
}

function renderTopbar(mode = 'studio') {
  const curAccent = ACCENTS.find(a => a.id === S.accent) || ACCENTS[0];
  const pendingEscalations = S.boards.filter(b => b.step === '等待').length;
  let leftHtml = '', centerHtml = '';

  if (mode === 'editor') {
    const b = getBoard(), src = getSource(b.sourceId);
    const saveBlock = getSaveBlockReason(b);
    const statusBadge = b.step === '等待' ? `<span class="badge badge-warn"><span class="dot dot-pulse" style="background:var(--warning)"></span>草稿 · 等待关系确认</span>`
      : b.step === '拦截' ? `<span class="badge badge-danger">${ic('shieldAlert','ic-sm')}草稿 · 核对失败</span>`
      : b.step === '结束' ? `<span class="badge badge-danger">${ic('x','ic-sm')}草稿 · 任务已取消</span>`
      : ['口径','退单','新建'].includes(b.step) || hasUnconfirmedAmbiguity(b) ? `<span class="badge badge-warn">${ic('alert','ic-sm')}草稿 · 口径未确认</span>`
      : b.step === '异常' || (b.componentFaults && Object.keys(b.componentFaults).length) ? `<span class="badge badge-warn">${ic('alert','ic-sm')}草稿 · 组件存在异常</span>`
      : b.step === '保存' && !b.dirty ? `<span class="badge badge-ok">${ic('check','ic-sm')}已保存 V${b.versions.length}</span>`
      : `<span class="badge badge-primary">草稿可保存</span>`;

    leftHtml = `
      <button class="brand-btn brand-hover" onclick="UI.screen='boards';UI.previewMode=false;render()" title="返回我的看板">
        ${LOGO_SVG(30)}<span class="brand-title">Tao Agent</span>
      </button>
      <span class="topbar-sep"></span>
      ${UI.renamingBoardId === b.id
        ? `<input id="inlineTitleInput" class="input" style="width:210px;height:30px;font-weight:650" value="${esc(b.name)}" onblur="commitBoardRename(this.value)" onkeydown="if(event.key==='Enter')this.blur();if(event.key==='Escape'){UI.renamingBoardId=null;render()}">`
        : `<button onclick="startBoardRename('${b.id}')" style="font-weight:700;font-size:14.5px;padding:4px 8px;border-radius:7px;max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="点击原地重命名">${esc(b.name)}</button>`}
      ${statusBadge}
      <span class="badge">${src.type==='excel'?ic('sheet','ic-sm'):ic('db','ic-sm')} ${esc(src.name)} ${src.type==='excel'?'F'+b.fileVer:'只读'}</span>
    `;
    const latestVer = b.versions.length;
    centerHtml = `
      <div style="display:inline-flex;border:1px solid var(--border);border-radius:8px;overflow:hidden">
        <button class="btn-ghost btn-icon-sm" ${UI.undoStack.length?'':'disabled'} onclick="undoEdit()" title="撤销 (⌘Z)">${ic('undo','ic-sm')}</button>
        <button class="btn-ghost btn-icon-sm" style="border-left:1px solid var(--border)" ${UI.redoStack.length?'':'disabled'} onclick="redoEdit()" title="重做 (⌘⇧Z)">${ic('redo','ic-sm')}</button>
      </div>
      <button class="btn btn-sm ${S.schemaState!=='配置有效'?'btn-danger':''}" onclick="UI.modal='definitions';render()">${ic('code','ic-sm')} 三类定义</button>
      <button class="btn btn-sm" onclick="UI.previewMode=true;UI.popover=null;render()">${ic('eye','ic-sm')} 预览</button>
      <button id="saveVersionBtn" class="btn btn-sm ${saveBlock ? 'btn-warn' : 'btn-primary'}" ${saveBlock ? 'disabled' : ''} title="${saveBlock ? esc(saveBlock.msg) : '保存不可变正式版本'}" onclick="saveBoardVersion()">
        ${ic('lock','ic-sm')} ${saveBlock ? '仅留草稿' : `保存 V${latestVer+1}`}
      </button>
      ${latestVer ? `<div class="pop-wrap">
        <button class="btn btn-sm" onclick="togglePop('versions',event)">${ic('history','ic-sm')} V${latestVer}</button>
        ${UI.popover==='versions'?renderVersionsPopover(b):''}
      </div>
      <div class="pop-wrap">
        <button class="btn btn-sm btn-soft" onclick="togglePop('share',event)">${ic('share','ic-sm')} 分享</button>
        ${UI.popover==='share'?renderSharePopover(b):''}
      </div>` : ''}
    `;
  } else {
    leftHtml = `
      <button class="brand-btn brand-hover" onclick="UI.screen=S.role==='admin'?'admin':'landing';render()">
        ${LOGO_SVG(30)}<span class="brand-title">Tao Agent</span>
      </button>
      ${!S.aiEnabled ? `<span class="badge badge-info">${ic('cpu','ic-sm')} AI & Worker 已停用 · 无模型复用可用</span>` : ''}
      ${pendingEscalations && S.role==='admin' ? `<button class="badge badge-warn" onclick="UI.screen='admin';render()"><span class="dot dot-pulse" style="background:var(--warning)"></span>${pendingEscalations} 项关系待确认</button>` : ''}
    `;
    centerHtml = '';
  }

  return `<header class="topbar">
    ${leftHtml}
    <div class="topbar-spacer"></div>
    ${centerHtml}
    <div class="pop-wrap">
      <button class="btn btn-sm ${S.sources.some(x=>x.fault!=='正常')||!S.aiEnabled||S.schemaState!=='配置有效'||S.role==='admin'?'btn-warn':'btn-soft'}" onclick="togglePop('demo',event)">${ic('flask','ic-sm')} 演示工具</button>
      ${UI.popover==='demo'?renderDemoToolsPopover():''}
    </div>
    ${renderThemePill()}
  </header>`;
}

function renderSidebar() {
  if (S.role === 'admin') {
    const pendingRel = S.sources.filter(s => !s.ownerId && s.relStatus === '待确认').length;
    const enabledModelCount = (S.aiProviders || []).reduce((sum, pv) => sum + (pv.enabled ? pv.models.filter(m => m.enabled).length : 0), 0);
    const adminPersonalCount = myPersonalFiles(activeActorId()).length;
    const adminProfile = currentUser().role === 'admin' ? currentUser() : ADMIN_USER;
    return `<aside class="sidebar">
      <div class="nav-section-label">平台管理空间</div>
      <button class="nav-item ${['admin','config','connect'].includes(UI.screen)?'active':''}" onclick="UI.screen='admin';UI.configDraft=null;render()">
        ${ic('db')} 数据源管理
        ${pendingRel ? `<span class="badge badge-warn" style="margin-left:auto;padding:0 6px;font-size:10.5px">${pendingRel} 待审</span>` : ''}
      </button>
      <button class="nav-item ${UI.screen==='admin_users'?'active':''}" data-nav-admin-users onclick="UI.screen='admin_users';UI.configDraft=null;render()">
        ${ic('users')} 用户与权限
        <span class="nav-count">${S.users.length}</span>
      </button>
      <button class="nav-item ${UI.screen==='ai_config'?'active':''}" onclick="UI.screen='ai_config';UI.configDraft=null;render()">
        ${ic('cpu')} AI 配置
        <span class="nav-count">${enabledModelCount}</span>
      </button>
      <div class="nav-divider"></div>
      <div class="nav-section-label">个人私有空间</div>
      <button class="nav-item ${UI.screen==='personal_files'?'active':''}" data-nav-personal-files onclick="UI.screen='personal_files';UI.configDraft=null;render()">
        ${ic('folder')} 个人文件
        <span class="nav-count">${adminPersonalCount}</span>
      </button>
      <div class="sidebar-foot">
        ${UI.popover==='identity'?renderIdentityPopover():''}
        <button class="user-card" data-sidebar-account onclick="togglePop('identity',event)">
          <span class="avatar-circle admin" style="width:30px;height:30px">管</span>
          <div style="min-width:0;flex:1">
            <div style="font-size:13px;font-weight:650;line-height:1.25">${esc(adminProfile.name)}</div>
            <div style="font-size:11.5px;color:var(--muted-foreground)">平台治理 · ${esc(adminProfile.account)}</div>
          </div>
          ${ic('chevronRight','ic-sm')}
        </button>
      </div>
    </aside>`;
  }

  const allowedCount = allowedSources().length;
  const personalCount = myPersonalFiles(S.userId).length;
  const activeShareCount = myShares().filter(sh => ['active','paused'].includes(getShareRuntimeState(sh).status)).length;
  return `<aside class="sidebar">
    <button class="new-btn ${UI.screen==='landing'?'active-ring':''}" onclick="clickNewBoard()">${ic('plus','ic-sm')} 新建看板</button>
    <button class="nav-item ${UI.screen==='boards'?'active':''}" onclick="UI.screen='boards';render()">${ic('layout')} 我的看板 <span class="nav-count">${myBoards().length}</span></button>
    <button class="nav-item ${UI.screen==='catalog'?'active':''}" onclick="UI.screen='catalog';render()">${ic('db')} 数据源 <span class="nav-count">${allowedCount}</span></button>
    <button class="nav-item ${UI.screen==='personal_files'?'active':''}" data-nav-personal-files onclick="UI.screen='personal_files';render()">${ic('folder')} 个人文件 <span class="nav-count">${personalCount}</span></button>
    <div class="nav-divider"></div>
    <button class="nav-item ${UI.screen==='my_shares'?'active':''}" data-nav-my-shares onclick="UI.screen='my_shares';render()">${ic('share')} 我的分享 <span class="nav-count">${activeShareCount}</span></button>
    <div class="sidebar-foot">
      ${UI.popover==='identity'?renderIdentityPopover():''}
      <button class="user-card" data-sidebar-account onclick="togglePop('identity',event)">
        <span class="avatar-circle" style="width:30px;height:30px">${esc(Array.from(currentUser().name)[0])}</span>
        <div style="min-width:0;flex:1">
          <div style="font-size:13px;font-weight:650;line-height:1.25;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(currentUser().name)}</div>
          <div style="font-size:11.5px;color:var(--muted-foreground)">普通业务员</div>
        </div>
        ${ic('chevronRight','ic-sm')}
      </button>
    </div>
  </aside>`;
}


/* ==========================================================================
   EQUAL-FOOTED 12-COL TILE RENDERER (Shared by Editor, Preview, Saved, Guest)
   ========================================================================== */
function renderEqualTile(tile, ctx) {
  const { b, page, p, res, allRows, editable, allowAreas, allowDetail, fltState, onAreaChange, onSearchChange, onCrossFilter, onResetFilter, onDrill } = ctx;
  const ignoreSelf = (tile.kind === 'chart' || tile.kind === 'donut') && tile.crossFilter;
  const filtered = getTileFilteredRows(tile, page, allRows, fltState, ignoreSelf);
  const selected = editable && b.selectedTileId === tile.id;
  const over = editable && UI.dragOverTileId === tile.id && UI.draggingTileId !== tile.id;
  const grip = editable ? `<span class="drag-grip" draggable="true" ondragstart="event.stopPropagation();UI.draggingTileId='${tile.id}';UI.draggingNewType=null" ondragend="UI.draggingTileId=null;UI.dragOverTileId=null;render()" title="按住手柄拖拽换位">${ic('grip','ic-sm')}</span>` : '';
  const wrapAttrs = editable
    ? `onclick="selectCanvasTile('${tile.id}',event)" ondragover="event.preventDefault();if(UI.dragOverTileId!=='${tile.id}'){UI.dragOverTileId='${tile.id}';render()}" ondrop="event.preventDefault();event.stopPropagation();handleTileDrop('${tile.id}')"`
    : '';
  const toneCls = tile.tone === 'soft' ? 'tone-soft' : '';
  const densityCls = tile.density === 'compact' ? 'density-compact' : '';
  const cls = `tile-card ${tile.kind==='heading'?'dashed':''} ${toneCls} ${densityCls} ${editable?'editable':''} ${selected?'selected':''} ${over?'drag-over-tile':''}`;
  const cfgBtn = editable ? `<button class="tile-cfg-btn" onclick="selectCanvasTile('${tile.id}',event)" title="在右侧属性面板编辑绑定、样式与联动" aria-label="编辑组件属性">${ic('sliders','ic-sm')}</button>` : '';
  const resizeEl = editable ? `<span class="tile-resize-hint">${tile.span}/12 列</span><div class="tile-resize-handle" title="横向拖拽调整 3~12 列宽" onpointerdown="startTileResize(event,'${tile.id}')"></div>` : '';
  const accentCol = tile.accentColor || 'var(--c1)';
  const effSpan = tile.span || 12;

  /* 组件级状态隔离（加载排队 >3s / 空数据 / 无覆盖 / 错误 / 未核实 / 无权 / 维护暂停）：仅影响该组件，不影响同页其他组件 */
  const cFault = b?.componentFaults?.[tile.id] || null;
  if (cFault && ['kpi','chart','donut','table'].includes(tile.kind)) {
    let stHtml = '';
    if (cFault.type === 'loading_queue') {
      stHtml = `<div class="tile-state-box info" data-tile-state="loading_queue">
        <div class="skeleton-stack" style="width:100%"><div class="skeleton-bar" style="width:55%"></div><div class="skeleton-bar" style="width:82%"></div><div class="skeleton-bar" style="width:68%"></div></div>
        <div style="font-weight:620;display:inline-flex;align-items:center;gap:5px">${ic('clock','ic-sm')} 来源较忙，正在排队（第 ${cFault.pos || 2} 位 · 已等待 >3s）</div>
        <button class="btn btn-xs" onclick="event.stopPropagation();delete getBoard().componentFaults['${tile.id}'];toast('已取数完成');render()">模拟排队完成</button>
      </div>`;
    } else if (cFault.type === 'no_coverage') {
      stHtml = `<div class="tile-state-box" data-tile-state="no_coverage">
        ${ic('clock','ic-sm')}
        <strong>该时段暂无数据覆盖</strong>
        <span>请求日期超出来源有效覆盖末日，绝不以 0 值掩盖</span>
      </div>`;
    } else if (cFault.type === 'empty') {
      stHtml = `<div class="tile-state-box" data-tile-state="empty">
        ${ic('search','ic-sm')}
        <strong>没有符合条件的数据</strong>
        <span>当前筛选条件命中 0 条记录（与「0 元」或「无覆盖」明确区分）</span>
      </div>`;
    } else if (cFault.type === 'inconclusive') {
      stHtml = `<div class="tile-state-box warn" data-tile-state="inconclusive">
        ${ic('alert','ic-sm')}
        <strong>未核实 · 不展示数字</strong>
        <span>数据库实时复核一次后仍不一致；若两次差异相同，请优先检查表关系与口径</span>
        <button class="btn btn-xs btn-primary" onclick="event.stopPropagation();delete getBoard().componentFaults['${tile.id}'];toast('已重新核对通过');render()">${ic('refresh','ic-sm')} 重新核对</button>
      </div>`;
    } else if (cFault.type === 'revoked') {
      stHtml = `<div class="tile-state-box err" data-tile-state="revoked">
        ${ic('ban','ic-sm')}
        <strong>无权访问 · 已清空旧数据</strong>
        <span>当前账号已失去该组件绑定字段的授权（ACCESS_REVOKED）</span>
      </div>`;
    } else {
      stHtml = `<div class="tile-state-box err" data-tile-state="error">
        ${ic('shieldAlert','ic-sm')}
        <strong>组件取数受阻 · 已隐藏旧值</strong>
        <span>${esc(cFault.msg || '执行异常，其余健康组件不受影响')}</span>
        <button class="btn btn-xs btn-primary" onclick="event.stopPropagation();delete getBoard().componentFaults['${tile.id}'];toast('已修复并重新取数');render()">${ic('refresh','ic-sm')} 重试此组件</button>
      </div>`;
    }
    return `<div class="${cls}" style="grid-column:span ${effSpan}" data-tile-id="${tile.id}" ${wrapAttrs}>
      ${cfgBtn}
      <div class="tile-head">${grip}<span>${esc(tile.title)}</span><span class="badge ${cFault.type==='error'||cFault.type==='revoked'?'badge-danger':cFault.type==='inconclusive'?'badge-warn':cFault.type==='loading_queue'?'badge-info':''}" style="margin-left:auto">${cFault.type==='loading_queue'?'排队中':cFault.type==='no_coverage'?'无覆盖':cFault.type==='empty'?'空数据':cFault.type==='inconclusive'?'未核实':cFault.type==='revoked'?'无权':'异常'}</span></div>
      ${stHtml}
      ${resizeEl}
    </div>`;
  }

  const basisBtn = ['kpi','chart','donut','table'].includes(tile.kind)
    ? `<button type="button" class="btn-ghost" style="padding:1px 5px;border-radius:5px;font-size:11px;color:var(--muted-foreground)" onclick="event.stopPropagation();openCaliberBasisModal('${tile.id}',${!!ctx.isGuest})" title="查看口径、字段、来源与核对依据">依据</button>`
    : '';

  let inner = '';
  if (tile.kind === 'heading') {
    inner = `
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding-right:24px">
        ${grip}
        <h1 style="margin:0;font-size:clamp(20px,2vw,25px);font-weight:740;letter-spacing:-.025em;color:${tile.accentColor && tile.accentColor!=='var(--c1)' ? tile.accentColor : 'var(--foreground)'}">${esc(tile.title)}</h1>
        <span class="badge badge-ok" title="实时状态：来自最近一次后端独立核对结果">${ic('shieldCheck','ic-sm')} 独立核对通过</span>
        ${res.isAuditSample ? `<span class="badge badge-primary">双单退款样例</span>` : ''}
      </div>
      <div style="font-size:12.5px;color:var(--muted-foreground)">${esc(formulaText(p))} · ${monthStr(p.time)} · ${esc(tile.subtitle || '')}</div>
    `;
  } else if (tile.kind === 'text') {
    inner = `
      <div class="tile-head">${grip}<span>${esc(tile.title)}</span></div>
      <div style="font-size:13px;color:var(--muted-foreground);line-height:1.65">${esc(tile.textBody || '业务口径与指标说明。')}</div>
    `;
  } else if (tile.kind === 'action') {
    const act = tile.actionType === 'nextPage' ? 'nextPage' : 'refresh';
    inner = `
      <div class="tile-head">${grip}<span>${esc(tile.title)}</span></div>
      <div style="display:flex;flex-direction:column;gap:7px">
        <button class="btn btn-primary" style="width:100%;background:${accentCol}" onclick="event.stopPropagation();${act==='nextPage'?'switchNextPage()':'toast(\'已按当前参数重新取数\');render()'}">
          ${ic(act==='nextPage'?'arrowRight':'refresh','ic-sm')} ${esc(tile.btnText || (act==='nextPage'?'切换下一页':'刷新重查'))}
        </button>
      </div>
    `;
  } else if (tile.kind === 'filter_bar') {
    inner = `
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding-right:24px">
        ${grip}
        <span style="font-size:12.5px;color:var(--muted-foreground);font-weight:600">${esc(tile.filterField || '区域')}</span>
        <select class="select" style="width:94px;height:30px;padding:0 8px" onclick="event.stopPropagation()" onchange="${onAreaChange}(this.value)">
          ${allowAreas.map(a => `<option ${fltState.area===a?'selected':''}>${a}</option>`).join('')}
        </select>
        ${tile.showSearch ? `<div style="position:relative;width:142px" onclick="event.stopPropagation()">
          <span style="position:absolute;left:8px;top:8px;color:var(--muted-foreground)">${ic('search','ic-sm')}</span>
          <input class="input" style="height:30px;padding-left:26px;font-size:12px" placeholder="搜订单/区域…" value="${esc(fltState.search)}" oninput="${onSearchChange}(this.value)">
        </div>` : ''}
        <span class="badge badge-primary">${p.time}</span>
        ${fltState.month && fltState.month !== '全部' ? `<button class="badge badge-ok" onclick="event.stopPropagation();${onCrossFilter}('月份','${esc(fltState.month)}')" title="点击取消月份联动筛选">月份：${esc(fltState.month)} ×</button>` : ''}
        ${fltState.orderId && fltState.orderId !== '全部' ? `<button class="badge badge-ok" onclick="event.stopPropagation();${onCrossFilter}('订单号','${esc(fltState.orderId)}')" title="点击取消订单联动筛选">订单：${esc(fltState.orderId)} ×</button>` : ''}
        <span class="badge">${tile.scope==='page'?'仅当前页':'全看板共享'}</span>
        <div style="margin-left:auto;display:flex;gap:6px" onclick="event.stopPropagation()">
          <button class="btn btn-sm btn-primary" onclick="toast('已按当前筛选条件联动重算全页');render()">查询</button>
          <button class="btn btn-sm" onclick="${onResetFilter}('${allowAreas[0]}')">重置</button>
        </div>
      </div>
    `;
  } else if (tile.kind === 'select_filter') {
    inner = `
      <div class="tile-head">${grip}<span>${esc(tile.title)}</span><span class="badge" style="margin-left:auto">${tile.scope==='page'?'当前页':'全局'}</span></div>
      <select class="select" onclick="event.stopPropagation()" onchange="${onAreaChange}(this.value)">
        ${allowAreas.map(a => `<option ${fltState.area===a?'selected':''}>${a}</option>`).join('')}
      </select>
    `;
  } else if (tile.kind === 'search_box') {
    inner = `
      <div class="tile-head">${grip}<span>${esc(tile.title)}</span></div>
      <div style="position:relative" onclick="event.stopPropagation()">
        <span style="position:absolute;left:9px;top:9px;color:var(--muted-foreground)">${ic('search','ic-sm')}</span>
        <input class="input" style="padding-left:30px" placeholder="输入 A001 / 甲区…" value="${esc(fltState.search)}" oninput="${onSearchChange}(this.value)">
      </div>
    `;
  } else if (tile.kind === 'segment_filter') {
    inner = `
      <div class="tile-head">${grip}<span>${esc(tile.title)}</span><span class="badge" style="margin-left:auto">联动筛选</span></div>
      <div class="seg-tabs" style="width:fit-content" onclick="event.stopPropagation()">
        ${allowAreas.map(a => `<button class="seg-tab ${fltState.area===a?'active':''}" onclick="${onAreaChange}('${a}')">${a}</button>`).join('')}
      </div>
    `;
  } else if (tile.kind === 'kpi') {
    const kv = computeTileValue(tile, p, filtered);
    const activeFilters = [fltState.area !== '全部' ? fltState.area : '', fltState.month && fltState.month !== '全部' ? fltState.month : '', fltState.orderId && fltState.orderId !== '全部' ? fltState.orderId : ''].filter(Boolean);
    const hasAnyFilter = activeFilters.length > 0;
    const filterDesc = filtered.length === allRows.length && hasAnyFilter ? '独立口径（未联动筛选）' : (hasAnyFilter ? activeFilters.join(' · ') : '全部');
    inner = `
      <div class="tile-head">${grip}<span>${esc(tile.title)}</span><span style="margin-left:auto;display:inline-flex;align-items:center;gap:4px">${basisBtn}<span class="badge" style="font-size:10.5px">${kv.subTime ? kv.subTime : esc(tile.agg)}</span></span></div>
      <div style="display:flex;align-items:flex-end;justify-content:space-between;gap:8px">
        <div>
          <div class="kpi-val" style="color:${tile.tone==='soft'?accentCol:'var(--foreground)'}">${esc(kv.display)}</div>
          <div style="font-size:12px;color:var(--muted-foreground);margin-top:4px">${esc(tile.table)}.${esc(tile.metricField)} · ${esc(filterDesc)}</div>
        </div>
        <svg width="84" height="30" viewBox="0 0 86 30"><path d="${tile.spark||'M2 22 L28 15 L56 17 L84 8'}" fill="none" stroke="${accentCol}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>
      </div>
    `;
  } else if (tile.kind === 'chart') {
    const groups = computeTileGroups(tile, p, filtered);
    const maxV = Math.max(1, ...groups.map(g => g.val));
    const ct = tile.chartType || '柱状图';
    const dim = tile.dim || '区域';
    const activeVal = dim === '月份' ? (fltState.month || '全部') : dim === '订单号' ? (fltState.orderId || '全部') : (fltState.area || '全部');
    const hasCrossActive = activeVal !== '全部';
    const clickAttr = key => tile.crossFilter ? `onclick="event.stopPropagation();${onCrossFilter}('${esc(dim)}','${esc(key)}')"` : '';
    const dimOpacity = key => (tile.crossFilter && hasCrossActive && activeVal !== key) ? 'opacity:.36;' : '';
    let viz = '';
    if (!groups.length) {
      viz = `<div style="padding:36px;text-align:center;color:var(--muted-foreground);font-size:13px">当前筛选无匹配记录</div>`;
    } else if (ct === '横条图') {
      viz = `<div style="display:flex;flex-direction:column;gap:14px;padding:10px 4px">
        ${groups.map((g, idx) => `<div data-chart-key="${esc(g.key)}" style="display:flex;align-items:center;gap:12px;cursor:${tile.crossFilter?'pointer':'default'};${dimOpacity(g.key)}" ${clickAttr(g.key)} title="${tile.crossFilter?(activeVal===g.key?'再次点击取消筛选':'点击联动筛选 '+esc(g.key)):''}">
          <b style="width:76px;font-size:12.5px;white-space:nowrap;color:${activeVal===g.key?'var(--primary)':'inherit'}">${esc(g.key)}</b>
          <div class="hbar-track" style="${activeVal===g.key?'outline:2px solid var(--c4);outline-offset:1px':''}"><div class="hbar-fill" style="width:${(g.val/maxV)*100}%;background:${idx%2?'linear-gradient(90deg,var(--c3),var(--c4))':`linear-gradient(90deg,${accentCol},var(--c3))`}"></div></div>
          ${tile.showValues?`<strong style="width:74px;text-align:right;font-size:13.5px">${g.display}</strong>`:''}
        </div>`).join('')}
      </div>`;
    } else if (ct === '折线图') {
      const pts = groups.map((g, i) => ({ x: groups.length===1?160 : 48 + (i * 224) / (groups.length - 1), y: 126 - (g.val / maxV) * 90, ...g }));
      const dPath = pts.map((pt, i) => `${i?'L':'M'}${pt.x} ${pt.y}`).join(' ');
      viz = `<svg viewBox="0 0 320 156" width="100%" height="168">
        <line x1="20" y1="130" x2="300" y2="130" stroke="var(--border)" stroke-width="1"/>
        <line x1="20" y1="80" x2="300" y2="80" stroke="var(--border)" stroke-dasharray="4 4" stroke-width="1"/>
        <path d="${dPath}" fill="none" stroke="${accentCol}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>
        ${pts.map(pt => `<g data-chart-key="${esc(pt.key)}" style="cursor:${tile.crossFilter?'pointer':'default'};${dimOpacity(pt.key)}" ${clickAttr(pt.key)}>
          <circle cx="${pt.x}" cy="${pt.y}" r="${activeVal===pt.key?8:6}" fill="${activeVal===pt.key?'var(--c4)':'var(--card)'}" stroke="${accentCol}" stroke-width="3"/>
          ${tile.showValues?`<text x="${pt.x}" y="${pt.y - 12}" text-anchor="middle" fill="var(--foreground)" font-size="12" font-weight="700">${pt.display}</text>`:''}
          <text x="${pt.x}" y="148" text-anchor="middle" fill="${activeVal===pt.key?'var(--primary)':'var(--muted-foreground)'}" font-size="11.5" font-weight="${activeVal===pt.key?'700':'500'}">${esc(pt.key)}</text>
        </g>`).join('')}
      </svg>`;
    } else {
      viz = `<div class="chart-bars">
        ${groups.map((g, idx) => `<div class="bar-col" data-chart-key="${esc(g.key)}" style="${dimOpacity(g.key)}" ${clickAttr(g.key)} title="${tile.crossFilter?(activeVal===g.key?'再次点击取消筛选':'点击联动筛选 '+esc(g.key)):''}">
          <div class="bar-pillar ${activeVal===g.key?'active-ring':''}" style="height:${Math.max(26,(g.val/maxV)*132)}px;background:${idx%2?'linear-gradient(180deg,var(--c3),color-mix(in srgb,var(--c3) 76%,var(--c1)))':`linear-gradient(180deg,${accentCol},color-mix(in srgb,${accentCol} 76%,var(--c2)))`}">${tile.showValues?g.display:''}</div>
          <span class="bar-label" style="${activeVal===g.key?'color:var(--primary);font-weight:700':''}">${esc(g.key)}</span>
        </div>`).join('')}
      </div>`;
    }
    inner = `
      <div class="tile-head">
        ${grip}<span>${esc(tile.title)}</span>
        <span style="margin-left:auto;display:inline-flex;align-items:center;gap:5px">${basisBtn}${tile.crossFilter
          ? (hasCrossActive
            ? `<button class="badge badge-ok" onclick="event.stopPropagation();${onCrossFilter}('${esc(dim)}','${esc(activeVal)}')" title="点击取消联动筛选">已联动：${esc(activeVal)} ×</button>`
            : `<span class="badge badge-primary">点击联动（${esc(dim)}）</span>`)
          : `<span class="badge">静态图</span>`}</span>
      </div>
      ${viz}
    `;
  } else if (tile.kind === 'donut') {
    const groups = computeTileGroups(tile, p, filtered);
    const dim = tile.dim || '区域';
    const activeVal = dim === '月份' ? (fltState.month || '全部') : dim === '订单号' ? (fltState.orderId || '全部') : (fltState.area || '全部');
    const sum = groups.reduce((a, g) => a + g.val, 0);
    const donutPalette = [accentCol, 'var(--c3)', 'var(--c4)', 'var(--c2)'];
    let accPct = 0;
    const stops = groups.length ? groups.map((g, idx) => {
      const start = accPct;
      const pct = sum > 0 ? (g.val / sum) * 100 : 100 / groups.length;
      accPct += pct;
      return `${donutPalette[idx % donutPalette.length]} ${start.toFixed(1)}% ${accPct.toFixed(1)}%`;
    }).join(', ') : `${accentCol} 0 100%`;
    const activeFiltered = getTileFilteredRows(tile, page, allRows, fltState, false);
    inner = `
      <div class="tile-head">${grip}<span>${esc(tile.title)}</span></div>
      <div class="donut-wrap">
        <div class="donut-ring" style="background:conic-gradient(${stops})">
          <div class="donut-hole"><span style="font-size:11px;color:var(--muted-foreground)">总计</span><strong style="font-size:15px">${fmtVal(p, computeTotal(p, activeFiltered, activeFiltered.map(x=>x.net)))}</strong></div>
        </div>
        <div style="display:flex;gap:10px;font-size:12px;flex-wrap:wrap;justify-content:center">
          ${groups.map((g, idx) => `<button type="button" style="display:inline-flex;align-items:center;gap:5px;padding:2px 6px;border-radius:6px;background:${activeVal===g.key?'var(--accent)':'transparent'};opacity:${activeVal!=='全部'&&activeVal!==g.key?'.45':'1'}" onclick="event.stopPropagation();${onCrossFilter}('${esc(dim)}','${esc(g.key)}')" title="${activeVal===g.key?'再次点击取消筛选':'点击按 '+esc(g.key)+' 联动筛选'}"><span class="dot" style="background:${donutPalette[idx % donutPalette.length]}"></span>${esc(g.key)} <b>${g.display}</b></button>`).join('')}
        </div>
      </div>
    `;
  } else if (tile.kind === 'table') {
    const canDrill = allowDetail && tile.allowDrill;
    const cols = Array.isArray(tile.visibleCols) && tile.visibleCols.length ? tile.visibleCols : TABLE_COLS;
    const showCol = name => cols.includes(name) && (name !== '订单号' || canDrill);
    inner = `
      <div class="tile-head">
        ${grip}<span>${esc(tile.title)}</span>
        <span class="badge ${canDrill?'badge-ok':''}" style="margin-left:auto">${canDrill?'支持下钻明细':'仅汇总'} · ${filtered.length} 条</span>
      </div>
      ${!filtered.length ? `<div style="padding:28px;text-align:center;color:var(--muted-foreground);font-size:13px">当前筛选无匹配记录 <button class="btn btn-xs btn-soft" style="margin-left:8px" onclick="event.stopPropagation();${onResetFilter}('${allowAreas[0]}')">重置筛选</button></div>` : `
      <div class="table-wrap"><table class="data-table ${tile.density==='compact'?'compact':''}">
        <thead><tr>
          ${showCol('订单号')?'<th>订单号</th>':''}
          ${showCol('区域')?'<th>区域</th>':''}
          ${showCol('月份')?'<th>月份</th>':''}
          ${showCol('下单金额')?'<th>下单金额</th>':''}
          ${showCol('汇总退款')?'<th>汇总退款</th>':''}
          ${showCol('净额')?`<th style="text-align:right">${Q_LABELS[p.qIndex]||'实收净额'}</th>`:''}
          ${onDrill && canDrill?'<th style="text-align:right">下钻</th>':''}
        </tr></thead>
        <tbody>${filtered.map(x => `<tr>
          ${showCol('订单号')?`<td style="font-family:var(--font-mono);font-weight:600">${x.id}</td>`:''}
          ${showCol('区域')?`<td><b>${x.area}</b></td>`:''}
          ${showCol('月份')?`<td>${x.month}</td>`:''}
          ${showCol('下单金额')?`<td style="font-weight:${tile.amountBold?'700':'400'}">¥${x.price}</td>`:''}
          ${showCol('汇总退款')?`<td>${x.refunds.length?`<span class="badge badge-warn">${x.refunds.join(' + ')}</span>`:'<span style="color:var(--muted-foreground)">无退款</span>'}</td>`:''}
          ${showCol('净额')?`<td style="text-align:right;font-weight:${tile.amountBold?'750':'500'};color:${tile.amountBold?accentCol:'inherit'}">${fmtVal(p, x.val)}</td>`:''}
          ${onDrill && canDrill ? `<td style="text-align:right"><button class="btn btn-xs btn-soft" onclick="event.stopPropagation();${onDrill}('${x.area}')">下钻明细 →</button></td>` : ''}
        </tr>`).join('')}</tbody>
      </table></div>`}
    `;
  }

  return `<div class="${cls}" style="grid-column:span ${effSpan}" data-tile-id="${tile.id}" ${wrapAttrs}>${cfgBtn}${inner}${resizeEl}</div>`;
}


/* ==========================================================================
   MODALS DISPATCHER (各功能模块通过 TAO_PROTO.registerModal 注册自身弹窗)
   ========================================================================== */
function renderModal() {
  if (!UI.modal) return '';
  const handler = TAO_PROTO.modals[UI.modal];
  return typeof handler === 'function' ? handler() : '';
}

/* ==========================================================================
   首页动效
   ========================================================================== */
let logoId = 0;
function landingLogo(size) {
  const n = ++logoId;
  const bar = (x, y, w, h, c) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${h / 3}" fill="var(--${c})"/>`;
  const row = (cls, body) => `<g class="p ${cls}"><g class="lean">${body}</g></g>`;
  return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" aria-hidden="true">
    <defs><clipPath id="lc${n}"><circle cx="32" cy="32" r="22"/></clipPath>
    <linearGradient id="lg${n}" x1="10" y1="10" x2="52" y2="30" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="var(--c1)"/><stop offset="1" stop-color="var(--c2)"/></linearGradient></defs>
    <g clip-path="url(#lc${n})"><g transform="rotate(-45 32 32)">
      ${row('dome', `<rect x="0" y="4" width="64" height="26.2" fill="url(#lg${n})"/>`)}
      ${row('r1', bar(2, 33.3, 30.5, 4.8, 'c2') + bar(35.3, 33.3, 26, 4.8, 'c3'))}
      ${row('r2', bar(2, 40.9, 23, 3.7, 'c4') + bar(27.8, 40.9, 34, 3.7, 'c1'))}
      ${row('r3', bar(2, 47.3, 33.5, 2.6, 'c3') + bar(38.2, 47.3, 22, 2.6, 'c4'))}
      ${row('r4', bar(8, 52, 48, 1.6, 'c2'))}
    </g></g></svg>`;
}


const LANDING_MOTION={reduced:matchMedia('(prefers-reduced-motion: reduce)'),dispose:null,source:null};
function syncLandingMotion(){
  const landing=document.querySelector('[data-minimal-landing]');
  const entering=!LANDING_MOTION.dispose || LANDING_MOTION.replay;
  LANDING_MOTION.replay=false;
  const attached=!entering && UI.landingSourceId && LANDING_MOTION.source!==UI.landingSourceId;
  LANDING_MOTION.dispose?.();
  LANDING_MOTION.dispose=null;
  if(!landing)return;
  LANDING_MOTION.source=UI.landingSourceId;
  const $=(s,r=landing)=>r.querySelector(s), $$=s=>Array.from(landing.querySelectorAll(s));
  const input=landing.hasAttribute('data-auth-page') ? null : $('#landingTextarea'), slow=1, reduced=()=>LANDING_MOTION.reduced.matches;
  let userFocused=false,composing=false;
const running = new Set();
const OUT = 'cubic-bezier(.22,.8,.2,1)', GLIDE = 'cubic-bezier(.32,.72,0,1)';
function anim(el, frames, {duration = 300, delay = 0, easing = OUT, fill = 'backwards', done} = {}) {
  if (!el || reduced()) { done?.(); return null; }
  const a = el.animate(frames, {duration:duration * slow, delay:delay * slow, easing, fill});
  running.add(a);
  const end = () => { running.delete(a); done?.(); };
  a.onfinish = end; a.oncancel = end;
  return a;
}
const field = (() => {
  const cv = $('#field'), g = cv.getContext('2d');
  let w = 0, h = 0, colors = [], base = '#6d51e8', dark = false, raf = 0, last = 0;
  let x = -999, y = -999, tx = -999, ty = -999, s = 0, ts = 0, q = 0, tq = 0, waves = [], box = null;
  const GAP = 28, R = 190, COS = Math.SQRT1_2;
  const smooth = (a, b, v) => { const t = Math.min(1, Math.max(0, (v - a) / (b - a))); return t * t * (3 - 2 * t); };

  function draw(now) {
    if (!w) return;
    g.clearRect(0, 0, w, h);
    g.lineCap = 'round';
    const rest = (dark ? .26 : .2) * (1 - .8 * q), cx = w / 2, cy = h * .4;
    for (let row = 0, py = GAP / 2; py < h; py += GAP, row++) {
      for (let px = (row % 2 ? GAP : GAP / 2); px < w; px += GAP) {
        const edge = smooth(.42, 1.15, Math.hypot((px - cx) / (w * .46), (py - cy) / (h * .56)));
        let lit = 0;
        if (s > .01) { const d = Math.hypot(px - x, py - y); if (d < R) lit = s * (1 - d / R) ** 2; }
        for (const wv of waves) {
          const t = (now - wv.t0) / wv.dur;
          if (t <= 0 || t >= 1) continue;
          const r = wv.max * (1 - (1 - t) ** 2.2);
          const off = Math.abs(Math.hypot(px - wv.x, py - wv.y) - r) / 70;
          if (off < 1) lit = Math.max(lit, (1 - off) ** 2 * (1 - t) * wv.power);
        }
        lit *= 1 - q;
        /* 标题与标志所在区域压低亮度，避免抢字。 */
        if (box && px > box.l && px < box.r && py > box.t && py < box.b) lit *= .22;
        const alpha = Math.min(1, rest * edge + lit * .9);
        if (alpha < .012) continue;
        const half = (4.5 + 13 * lit) / 2 * COS;
        g.globalAlpha = alpha;
        g.strokeStyle = lit > .03 ? colors[Math.floor((px + py) / (GAP * 5)) % 4] : base;
        g.lineWidth = 1.2 + 2.2 * lit;
        g.beginPath(); g.moveTo(px - half, py + half); g.lineTo(px + half, py - half); g.stroke();
      }
    }
    g.globalAlpha = 1;
  }
  function tick(now) {
    const k = 1 - Math.pow(.84, Math.min(64, now - (last || now - 16)) / 16.7);
    last = now;
    x += (tx - x) * k; y += (ty - y) * k; s += (ts - s) * k * .8; q += (tq - q) * k * .42;
    waves = waves.filter(wv => now - wv.t0 < wv.dur);
    draw(now);
    const busy = waves.length || Math.abs(tx - x) + Math.abs(ty - y) > .4 || Math.abs(ts - s) > .004 || Math.abs(tq - q) > .004;
    if (busy) raf = requestAnimationFrame(tick);
    else { s = ts; q = tq; raf = 0; last = 0; draw(now); }
  }
  const wake = () => { if (reduced()) { s = 0; q = tq; waves = []; draw(0); } else if (!raf) raf = requestAnimationFrame(tick); };
  function resize() {
    const r = cv.getBoundingClientRect();
    if (!r.width) return;
    w = r.width; h = r.height;
    const d = Math.min(devicePixelRatio || 1, 2);
    cv.width = w * d; cv.height = h * d; g.setTransform(d, 0, 0, d, 0, 0);
    const c = $('.center').getBoundingClientRect(), title = $('.title').getBoundingClientRect(), hero = $('.hero').getBoundingClientRect();
    box = {l:title.left - r.left - 30, r:title.right - r.left + 30, t:(hero.height ? hero.top : c.top) - r.top - 20, b:title.bottom - r.top + 16};
    theme();
  }
  function theme() {
    const cs = getComputedStyle(document.documentElement);
    colors = [1, 2, 3, 4].map(i => cs.getPropertyValue('--c' + i).trim());
    base = cs.getPropertyValue('--primary').trim();
    dark = document.documentElement.dataset.mode === 'dark';
    draw(performance.now());
  }
  return {
    resize, theme, dispose(){cancelAnimationFrame(raf);},
    get running() { return !!raf; },
    point(clientX, clientY) {
      const r = cv.getBoundingClientRect();
      tx = clientX - r.left; ty = clientY - r.top;
      if (s < .02) { x = tx; y = ty; }
      ts = .92; wake();
    },
    leave() { ts = 0; wake(); },
    quiet(v) { tq = v; if (v) ts = Math.min(ts, 1 - v); wake(); },
    wave(clientX, clientY, {dur = 950, max, power = .8} = {}) {
      if (reduced() || tq > .9) return;
      const r = cv.getBoundingClientRect();
      const wx = clientX - r.left, wy = clientY - r.top;
      waves.push({x:wx, y:wy, t0:performance.now(), dur:dur * slow, max:max || Math.hypot(w, h), power});
      wake();
    },
    calm() { if (waves.length) { waves = []; wake(); } }
  };
})();

/* ========== 情绪：随输入意图决定首页安静程度 ========== */
function mood() {
  const cur = input || (document.activeElement?.matches('.auth-page input') ? document.activeElement : null);
  const has = !!cur?.value.trim(), focused = !!cur && document.activeElement === cur;
  const m = composing || (has && focused) ? 'writing'
    : has || !!$('.landing-source-pop') || (focused && userFocused) ? 'attentive' : 'idle';
  if (landing.dataset.mood === m) return;
  landing.dataset.mood = m;
  field.quiet(m === 'writing' ? 1 : m === 'attentive' ? .45 : 0);
  if (m === 'writing') $('.logo-btn').style.removeProperty('--lean');
}
function playEntrance(origin) {
  if (reduced()) return;
  const o = origin || (() => { const r = landing.getBoundingClientRect(); return {x:r.left + r.width / 2, y:r.bottom}; })();
  field.wave(o.x, o.y, {dur:1150});
  const btn = $('.logo-btn');
  anim(btn, [{opacity:0, transform:'scale(.9)'}, {opacity:1, transform:'none'}], {duration:520, delay:60});
  anim($('.dome', btn), [{transform:'translateY(-30px)'}, {transform:'none'}], {duration:640, delay:80});
  [['.r1', 44, 170], ['.r2', -44, 225], ['.r3', 40, 280], ['.r4', -48, 335]].forEach(([sel, from, delay]) =>
    anim($(sel, btn), [{transform:`translateX(${from}px)`}, {transform:'none'}], {duration:560, delay}));
  $$('.ln>span').forEach((el, i) => anim(el, [{transform:'translateY(108%)'}, {transform:'none'}], {duration:620, delay:250 + i * 110}));
  anim($('.ln.accent>span'), [{backgroundPosition:'0% 0'}, {backgroundPosition:'100% 0'}], {duration:1100, delay:560, easing:'ease-in-out'});
  anim($('.dock'), [{opacity:0, transform:'translateY(20px)'}, {opacity:1, transform:'none'}], {duration:560, delay:170});
}
landing.addEventListener('pointermove', e => {
  if (reduced() || landing.dataset.mood === 'writing' || $('.landing-source-pop')) return;
  if (e.target.closest('.dock')) { field.leave(); return; }
  field.point(e.clientX, e.clientY);
  const r = $('.logo-btn').getBoundingClientRect();
  const lean = Math.max(-1, Math.min(1, (e.clientX - r.left - r.width / 2) / 420));
  $('.logo-btn').style.setProperty('--lean', lean.toFixed(3));
});
function release() { field.leave(); $('.logo-btn').style.removeProperty('--lean'); }
landing.addEventListener('pointerleave', release);
landing.addEventListener('pointerup', e => { if (e.pointerType !== 'mouse') release(); });
landing.addEventListener('pointercancel', release);

  function fastForward(){running.forEach(a=>a.finish());field.calm()}
  function syncSend(){updateLandingSendBtn()}
  const glint = () => anim($('.glint'), [{opacity:0, transform:'scaleX(.15)'}, {opacity:.9, offset:.45}, {opacity:0, transform:'scaleX(1)'}], {duration:720, delay:40});
  if (input) {
input.addEventListener('input', () => { fastForward(); syncSend(); mood(); });
input.addEventListener('compositionstart', () => { composing = true; fastForward(); mood(); });
input.addEventListener('compositionend', () => { composing = false; syncSend(); mood(); });
input.addEventListener('pointerdown', () => { userFocused = true; fastForward(); setTimeout(mood); });
input.addEventListener('focus', () => {
  mood();
  anim($('.glint'), [{opacity:0, transform:'scaleX(.15)'}, {opacity:.9, offset:.45}, {opacity:0, transform:'scaleX(1)'}], {duration:720, delay:40});
});
input.addEventListener('blur', () => { composing = false; userFocused = false; setTimeout(mood); });
  } else {
    /* 登录页有多个输入框，且表单卡会局部重绘，事件挂在舞台上。 */
    landing.addEventListener('input', () => { fastForward(); mood(); });
    landing.addEventListener('compositionstart', () => { composing = true; mood(); });
    landing.addEventListener('compositionend', () => { composing = false; mood(); });
    landing.addEventListener('pointerdown', e => { if (e.target.matches('input')) { userFocused = true; fastForward(); setTimeout(mood); } });
    landing.addEventListener('focusin', e => { if (e.target.matches('input')) { mood(); glint(); } });
    landing.addEventListener('focusout', () => { composing = false; userFocused = false; setTimeout(mood); });
  }

  const observer=new ResizeObserver(field.resize);
  observer.observe(landing);
  LANDING_MOTION.dispose=()=>{observer.disconnect();field.dispose();running.forEach(a=>a.cancel())};
  field.resize();mood();
  const replay=el=>{
    fastForward();
    const r=el?.getBoundingClientRect();
    playEntrance(r?.width?{x:r.left+r.width/2,y:r.top+r.height/2}:null);
  };
  $('.logo-btn').onclick=e=>replay(e.currentTarget);
  if(entering&&!input?.value.trim())replay(document.querySelector('.new-btn'));
  const chip=$('.landing-src-chip');
  if(attached&&chip){
    const r=chip.getBoundingClientRect();
    anim(chip,[{opacity:0,transform:'translateY(-8px)'},{opacity:1,transform:'none'}]);
    if(!input.value.trim())field.wave(r.left,r.top,{power:.7,dur:800});
  }
}

TAO_PROTO.registerCore('components');
