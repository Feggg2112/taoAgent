/* ==========================================================================
   功能模块 01：账号与权限 (01-auth-permissions.js)
   覆盖：唯一账号名自主注册、登录与停用拦截、403 越权拦截页、用户与权限管理、治理审计日志。
   对应文档：design/features/01-账号与权限.md
   ========================================================================== */

/* ==========================================================================
   登录与自主注册（模拟账号，不连接认证服务）
   ========================================================================== */
/* 表单内容只留在内存，主题切换等整页重绘后回填。 */
const AUTH = { painting:false };
const AUTH_COPY = {
  login:{ title:['欢迎','回来'], sub:'登录后继续你的分析', submit:'登录', busy:'正在登录…', done:'登录成功' },
  register:{ title:['创建','账号'], sub:'用自己的 Excel / CSV 开始第一个分析', submit:'注册并进入', busy:'正在创建账号…', done:'账号已创建' }
};
function openAuth(mode = 'login') {
  Object.assign(AUTH, { mode, values:{ name:'', account:'', password:'', confirm:'' }, errors:{}, alert:'', busy:'', show:{}, submitted:false });
}
openAuth();

const authKeys = () => AUTH.mode === 'register' ? ['name','account','password','confirm'] : ['account','password'];
const authCalm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const accountTaken = account => account === ADMIN_ACCOUNT || S.users.some(u => u.account.toLowerCase() === account);

const WEAK_PASSWORDS = ['password1','passw0rd','abc12345','abcd1234','a1234567','12345678a','qwer1234','qwerty123','1q2w3e4r','admin123'];
function validateAuth(key) {
  const v = AUTH.values[key], t = v.trim(), reg = AUTH.mode === 'register';
  if (key === 'name') return !t ? '请输入姓名' : Array.from(t).length > 20 ? '姓名最多 20 个字' : '';
  if (key === 'account') return !t ? '请输入账号名' : !reg ? '' : !/^[A-Za-z][A-Za-z0-9_]{2,19}$/.test(t) ? '账号名需以字母开头，3–20 位字母、数字或下划线' : accountTaken(t.toLowerCase()) ? '该账号名已被使用' : '';
  if (key === 'password') return !v ? '请输入密码' : !reg ? '' : v.length < 8 ? '密码至少 8 位' : !(/[A-Za-z]/.test(v) && /\d/.test(v)) ? '密码需同时包含字母和数字' : WEAK_PASSWORDS.includes(v.toLowerCase()) ? '这个密码太常见，请换一个' : '';
  return !v ? '请再次输入密码' : v !== AUTH.values.password ? '两次输入的密码不一致' : '';
}
const AUTH_HINTS = { account:'以字母开头，3–20 位字母、数字或下划线', password:'至少 8 位，同时包含字母和数字' };
const authHint = key => AUTH.mode === 'register' && AUTH_HINTS[key] || '';
function authMessage(key) {
  const err = AUTH.errors[key];
  if (!err) return authHint(key);
  return esc(err) + (err === '该账号名已被使用' ? '，<button type="button" class="auth-link" data-auth-goto-login onclick="switchAuth(\'login\')">直接登录</button>' : '');
}
function setAuthError(key, error) {
  AUTH.errors[key] = error;
  const input = document.getElementById('auth_' + key), msg = document.getElementById(`auth_${key}_msg`);
  if (!input || !msg) return;
  input.setAttribute('aria-invalid', !!error);
  msg.classList.toggle('err', !!error);
  /* 内容没变就不重写：离开输入框时重写会把正在点的「直接登录」换掉，点击丢失。 */
  const next = document.createElement('div');
  next.innerHTML = authMessage(key);
  if (msg.innerHTML !== next.innerHTML) msg.innerHTML = next.innerHTML;
}

function renderAuthField(key, label, type, placeholder) {
  const pw = type === 'password', shown = !!AUTH.show[key], err = AUTH.errors[key], locked = !!AUTH.busy;
  return `<div class="auth-field">
    <label for="auth_${key}">${label}</label>
    <div class="auth-input ${pw ? 'has-eye' : ''}">
      <input id="auth_${key}" name="${key}" data-focus-key="auth_${key}" type="${pw ? (shown ? 'text' : 'password') : type}" placeholder="${placeholder}"
        autocomplete="${pw ? 'new-password' : 'off'}" autocapitalize="off" spellcheck="false" ${locked ? 'readonly' : ''}
        aria-invalid="${!!err}" aria-describedby="auth_${key}_msg" oninput="authInput(this)" onblur="authBlur(this)">
      ${pw ? `<button type="button" class="auth-eye" data-auth-eye="${key}" aria-label="${shown ? '隐藏密码' : '显示密码'}" aria-pressed="${shown}" onclick="toggleAuthPassword('${key}')">${ic(shown ? 'eyeOff' : 'eye')}</button>` : ''}
    </div>
    <div class="auth-msg ${err ? 'err' : ''}" id="auth_${key}_msg" aria-live="polite">${authMessage(key)}</div>
  </div>`;
}

function renderAuthCard() {
  const reg = AUTH.mode === 'register', copy = AUTH_COPY[AUTH.mode], off = AUTH.busy ? 'disabled' : '';
  return `<div class="auth-tabs" role="tablist" aria-label="登录或注册">
      <i aria-hidden="true"></i>
      ${[['login','登录'],['register','注册']].map(([mode, text]) => `<button type="button" role="tab" data-auth-tab="${mode}" aria-selected="${AUTH.mode === mode}" ${off} onclick="switchAuth('${mode}')">${text}</button>`).join('')}
    </div>
    ${AUTH.alert ? `<div class="auth-alert" role="alert">${ic('alert','ic-sm')}${esc(AUTH.alert)}</div>` : ''}
    <form novalidate data-auth-form onsubmit="submitAuth(event)">
      ${reg ? renderAuthField('name', '姓名', 'text', '怎么称呼你') : ''}
      ${renderAuthField('account', '账号名', 'text', reg ? '例如 zhouning' : '输入账号名')}
      ${renderAuthField('password', '密码', 'password', reg ? '设置登录密码' : '输入密码')}
      ${reg ? renderAuthField('confirm', '确认密码', 'password', '再输入一次') : ''}
      <button type="submit" class="btn btn-primary auth-submit ${AUTH.busy === 'done' ? 'done' : ''}" aria-busy="${AUTH.busy === 'loading'}">
        ${AUTH.busy === 'loading' ? `<span class="auth-spin" aria-hidden="true"></span>${copy.busy}` : AUTH.busy === 'done' ? `${ic('check','ic-sm')}${copy.done}` : copy.submit}
      </button>
    </form>
    <div class="auth-foot">${reg
      ? `统一使用唯一账号名和密码，无需邮箱或邮件验证<br>注册后为普通业务员，可上传个人文件；平台数据源由管理员授权`
      : `演示账号（口令 ${DEMO_PASSWORD}）：<button type="button" class="auth-link" data-demo-account="biz" ${off} onclick="fillDemoAccount('biz')">林夏</button> · <button type="button" class="auth-link" data-demo-account="admin" ${off} onclick="fillDemoAccount('admin')">管理员</button> · <button type="button" class="auth-link" data-demo-account="disabled" ${off} onclick="fillDemoAccount('disabled')">周宁(已停用)</button><br>自行注册或管理员新增的账号输入 8 位以上密码即可`}</div>`;
}

const authTitle = () => {
  const [a, b] = AUTH_COPY[AUTH.mode].title;
  return `<span class="ln" aria-hidden="true"><span>${a}</span></span><span class="ln accent" aria-hidden="true"><span>${b}</span></span>`;
};

function renderAuthScreen() {
  const copy = AUTH_COPY[AUTH.mode];
  return `<div class="shell">
    <header class="topbar">
      <div class="brand-btn brand-hover">${LOGO_SVG(30)}<span class="brand-title">Tao Agent</span></div>
      <div class="topbar-spacer"></div>
      ${renderThemePill()}
    </header>
    <main class="main-stage auth-stage">
      <div class="landing auth-page" data-minimal-landing data-auth-page data-auth-mode="${AUTH.mode}">
        <div class="wash" aria-hidden="true"></div>
        <canvas id="field" aria-hidden="true"></canvas>
        <div class="auth-scroll scroll">
          <div class="auth-stack">
            <div class="center">
              <div class="hero"><button class="logo-btn" type="button" aria-label="重播 Tao Agent 动画">${landingLogo(88)}</button></div>
              <h1 class="title" aria-label="${copy.title.join('')}">${authTitle()}</h1>
              <p class="auth-sub">${copy.sub}</p>
            </div>
            <div class="dock"><div class="dock-shell"><span class="glint" aria-hidden="true"></span><div data-auth-card>${renderAuthCard()}</div></div></div>
            <p class="auth-note">演示环境仅使用模拟账号，不连接认证服务，不保存密码</p>
          </div>
        </div>
      </div>
    </main>
  </div>`;
}

/* 密码只用脚本写回输入框，不拼进页面字符串。 */
function hydrateAuth() {
  document.querySelectorAll('[data-auth-form] input').forEach(input => { input.value = AUTH.values[input.name]; });
}
function paintAuth() {
  const card = document.querySelector('[data-auth-card]');
  if (!card) return;
  AUTH.painting = true;
  card.innerHTML = renderAuthCard();
  AUTH.painting = false;
  hydrateAuth();
}
function focusAuthField(key) {
  if (!key && !matchMedia('(pointer: fine)').matches) return;
  requestAnimationFrame(() => {
    const target = key || authKeys().find(k => !AUTH.values[k]) || 'password';
    document.getElementById('auth_' + target)?.focus({ preventScroll:!key });
  });
}
function nudgeAuth() {
  if (authCalm()) return;
  document.querySelector('.auth-page .dock-shell')?.animate([0,-7,6,-4,2,0].map(x => ({ transform:`translateX(${x}px)` })), { duration:300, easing:'ease-out' });
}

function authInput(input) {
  const key = input.name;
  AUTH.values[key] = input.value;
  if (AUTH.alert) { AUTH.alert = ''; document.querySelector('.auth-alert')?.remove(); }
  if (AUTH.errors[key] || AUTH.submitted) setAuthError(key, validateAuth(key));
  if (key === 'password' && AUTH.mode === 'register' && AUTH.errors.confirm) setAuthError('confirm', validateAuth('confirm'));
}
/* 只对填过内容的字段做离开校验，空字段留到提交时提示。 */
function authBlur(input) {
  if (AUTH.painting || AUTH.busy || !input.value) return;
  setAuthError(input.name, validateAuth(input.name));
}
function toggleAuthPassword(key) {
  const input = document.getElementById('auth_' + key), btn = document.querySelector(`[data-auth-eye="${key}"]`);
  const shown = AUTH.show[key] = !AUTH.show[key];
  const at = input.selectionStart;
  input.type = shown ? 'text' : 'password';
  btn.innerHTML = ic(shown ? 'eyeOff' : 'eye');
  btn.setAttribute('aria-pressed', shown);
  btn.setAttribute('aria-label', shown ? '隐藏密码' : '显示密码');
  input.focus();
  if (at !== null) input.setSelectionRange(at, at);
}
function fillDemoAccount(role) {
  const acc = role === 'admin' ? ADMIN_ACCOUNT : role === 'disabled' ? 'zhouning' : DEMO_USER.account;
  Object.assign(AUTH.values, { account: acc, password: DEMO_PASSWORD });
  Object.assign(AUTH, { errors:{}, alert:'', submitted:false });
  paintAuth();
  focusAuthField('password');
}

function switchAuth(mode) {
  if (AUTH.busy || AUTH.mode === mode) return;
  const card = document.querySelector('[data-auth-card]'), page = document.querySelector('[data-auth-page]');
  const before = card.offsetHeight;
  Object.assign(AUTH, { mode, errors:{}, alert:'', submitted:false, show:{} });
  AUTH.values.password = AUTH.values.confirm = '';
  if (mode === 'register' && ['zhouning','linxia','admin'].includes(AUTH.values.account.trim().toLowerCase())) AUTH.values.account = '';
  const copy = AUTH_COPY[mode], title = page.querySelector('.title');
  title.innerHTML = authTitle();
  title.setAttribute('aria-label', copy.title.join(''));
  page.querySelector('.auth-sub').textContent = copy.sub;
  /* 保留滑块节点，让选中背景滑过去而不是跳过去。 */
  const tabs = card.querySelector('.auth-tabs');
  paintAuth();
  tabs.querySelectorAll('button').forEach(b => b.setAttribute('aria-selected', b.dataset.authTab === mode));
  card.querySelector('.auth-tabs').replaceWith(tabs);
  void tabs.offsetWidth;
  page.dataset.authMode = mode;
  if (!authCalm()) {
    const ease = 'cubic-bezier(.22,.8,.2,1)';
    card.animate([{ height:before + 'px', overflow:'hidden' }, { height:card.offsetHeight + 'px', overflow:'hidden' }], { duration:300, easing:ease });
    card.querySelector('form').animate([{ opacity:0, transform:`translateX(${mode === 'register' ? 14 : -14}px)` }, { opacity:1, transform:'none' }], { duration:300, easing:ease });
    title.querySelectorAll('.ln>span').forEach((el, i) => el.animate([{ transform:'translateY(108%)' }, { transform:'none' }], { duration:420, delay:i * 70, easing:ease, fill:'backwards' }));
  }
  focusAuthField();
}

function submitAuth(event) {
  event.preventDefault();
  if (AUTH.busy) return;
  event.target.querySelectorAll('input').forEach(i => { AUTH.values[i.name] = i.value; });
  AUTH.submitted = true; AUTH.alert = '';
  document.querySelector('.auth-alert')?.remove();
  authKeys().forEach(key => setAuthError(key, validateAuth(key)));
  const invalid = authKeys().find(key => AUTH.errors[key]);
  if (invalid) { nudgeAuth(); document.getElementById('auth_' + invalid).focus(); return; }
  AUTH.busy = 'loading';
  paintAuth();
  setTimeout(finishAuth, 800);
}

function finishAuth() {
  const login = AUTH.values.account.trim().toLowerCase(), password = AUTH.values.password;
  let account = null;
  if (AUTH.mode === 'register') {
    const user = { id:'u_' + Date.now(), name:AUTH.values.name.trim(), account:login, role:'biz', status:'active', createdAt:'2026-12-27' };
    S.users.push(user);
    account = { user, isNew:true };
  } else {
    const user = S.users.find(u => u.account.toLowerCase() === login);
    if (user && user.status === 'disabled') {
      AUTH.busy = ''; AUTH.alert = `该账号（${user.account}）已被管理员停用，无法登录。原有效分享链接不受停用影响。`;
      paintAuth(); nudgeAuth(); focusAuthField('account');
      return;
    }
    if (user) {
      const okPw = [DEMO_USER.id, ADMIN_USER.id].includes(user.id) ? password === DEMO_PASSWORD : password.length >= 8;
      if (okPw) account = user.role === 'admin' ? { admin:true, user } : { user };
    }
  }
  if (!account) {
    AUTH.busy = ''; AUTH.alert = '账号名或密码不正确，请重新输入';
    paintAuth(); nudgeAuth(); focusAuthField('password');
    return;
  }
  AUTH.busy = 'done';
  AUTH.values.password = AUTH.values.confirm = '';
  AUTH.show = {};
  paintAuth();
  setTimeout(() => {
    const stack = document.querySelector('.auth-stack');
    if (!stack || authCalm()) return enterAccount(account);
    stack.animate([{ opacity:1, transform:'none' }, { opacity:0, transform:'translateY(-12px)' }], { duration:200, easing:'ease-in', fill:'forwards' })
      .finished.then(() => enterAccount(account), () => enterAccount(account));
  }, 420);
}

/* 换账号时清掉上一个账号的草稿、选中项和撤销记录。 */
function switchUser(userId) {
  if (S.userId === userId) return;
  S.userId = userId;
  delete S.landingChatSettings;
  Object.assign(UI, { landingDraft:'', landingSourceId:null, selectedSourceId:null, activeBoardId:myBoards()[0]?.id || null,
    chatDraft:'', boardSearch:'', pageFilters:{}, globalFilter:{ area:'全部', month:'全部', orderId:'全部', search:'' }, undoStack:[], redoStack:[] });
}

function enterAccount(account) {
  if (account.admin) {
    if (account.user) switchUser(account.user.id);
    S.role = 'admin'; UI.screen = 'admin';
  } else {
    switchUser(account.user.id); S.role = 'biz'; UI.screen = 'landing'; LANDING_MOTION.replay = true;
  }
  UI.loggedOut = false; UI.popover = null;
  openAuth();
  toast(account.admin ? `已登录为管理员（${account.user?.name || '管理员'}）` : account.isNew ? '注册成功，已以普通业务员身份登录（可上传个人文件）' : `已登录为${account.user.name}`);
  render();
  if (!account.admin && matchMedia('(pointer: fine)').matches) focusLandingInput();
}

function logoutAccount() {
  openAuth('login');
  UI.popover = null;
  UI.modal = null;
  UI.loggedOut = true;
  toast('已退出当前账号');
  render();
  focusAuthField();
}


/* 用 #login / #register 可直接打开对应页面。 */
function openAuthFromHash() {
  const mode = location.hash.slice(1);
  if (mode !== 'login' && mode !== 'register') return false;
  openAuth(mode);
  UI.loggedOut = true; UI.popover = null; UI.modal = null;
  try { history.replaceState(null, '', location.pathname + location.search); } catch (_) {}
  return true;
}

function renderForbiddenScreen() {
  return `<div class="page-view anim-view" style="display:grid;place-items:center" data-forbidden-page>
    <div class="forbidden-box">
      <div style="width:58px;height:58px;border-radius:16px;background:var(--as-danger-bg);color:var(--as-danger-ink);display:grid;place-items:center">${ic('ban','ic-lg')}</div>
      <span class="badge badge-danger">403 · 权限不足</span>
      <h1 style="margin:0;font-size:20px;font-weight:740">无权访问当前受控页面</h1>
      <p style="margin:0;font-size:13.5px;color:var(--muted-foreground);line-height:1.65">${esc(UI.forbiddenReason || '当前登录账号为普通业务员，无法访问管理员数据源配置、AI 模型配置或用户与权限治理页面。')}</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center;margin-top:6px">
        <button class="btn btn-primary" onclick="clickNewBoard()">${ic('plus','ic-sm')} 返回新建看板</button>
        <button class="btn" onclick="UI.screen='boards';render()">${ic('layout','ic-sm')} 前往我的看板</button>
      </div>
    </div>
  </div>`;
}


function openAddUserModal() {
  UI.modal = 'addUser';
  UI.modalData = { name:'', account:'', password:'', role:'biz', err:'' };
  render();
}
function submitAddUserModal() {
  const d = UI.modalData; if (!d) return;
  const name = (d.name || '').trim(), acc = (d.account || '').trim().toLowerCase(), pw = d.password || '';
  if (!name) { d.err = '请输入用户姓名'; render(); return; }
  if (!/^[a-z][a-z0-9_]{2,19}$/.test(acc)) { d.err = '账号名需以字母开头，3–20 位字母、数字或下划线（无需邮箱）'; render(); return; }
  if (S.users.some(u => u.account.toLowerCase() === acc)) { d.err = '该账号名已被占用，请更换唯一账号名'; render(); return; }
  if (pw.length < 8 || !(/[A-Za-z]/.test(pw) && /\d/.test(pw))) { d.err = '初始密码至少 8 位，需同时包含字母和数字'; render(); return; }
  const nu = { id:'u_' + Date.now(), name, account: acc, role: d.role || 'biz', status:'active', createdAt:'2026-12-27' };
  S.users.push(nu);
  addAuditRecord('添加账号', `${name} (${acc})`, '成功', `角色：${nu.role==='admin'?'平台管理员':'普通业务员'}；默认无平台数据源授权，需按需开放`);
  UI.modal = null; UI.modalData = null;
  toast(`已创建账号「${name} (${acc})」，可用该账号直接登录`);
  render();
}

function openToggleUserStatusConfirm(userId) {
  const u = S.users.find(x => x.id === userId); if (!u) return;
  const activeAdmins = S.users.filter(x => x.role === 'admin' && x.status === 'active');
  if (u.status === 'active' && u.role === 'admin' && activeAdmins.length <= 1) {
    toast('拦截：不能停用最后一名启用的平台管理员');
    return;
  }
  const summary = getUserAssetSummary(userId);
  UI.modal = 'confirmUserStatus';
  UI.modalData = { userId, nextStatus: u.status === 'active' ? 'disabled' : 'active', summary };
  render();
}
function confirmToggleUserStatus() {
  const d = UI.modalData; if (!d) return;
  const u = S.users.find(x => x.id === d.userId); if (!u) return;
  u.status = d.nextStatus;
  if (u.status === 'disabled') u.disabledAt = nowTimeStr(); else u.disabledAt = null;
  addAuditRecord(u.status==='disabled'?'停用账号':'重新启用账号', `${u.name} (${u.account})`, '成功', u.status==='disabled'?`仅阻止登录与立即失效会话，名下 ${d.summary.activeShares} 条有效分享保持可用`:'账号已恢复启用');
  UI.modal = null; UI.modalData = null;
  toast(u.status==='disabled' ? `已停用「${u.name}」，名下 ${d.summary.activeShares} 条有效分享不受影响` : `已重新启用「${u.name}」`);
  render();
}


function renderAdminUsers() {
  const tab = UI.adminUsersTab || 'list';
  const q = (UI.adminUserSearch || '').trim().toLowerCase();
  const sf = UI.adminUserStatusFilter || 'all';
  const users = S.users.filter(u =>
    (sf === 'all' || u.status === sf) &&
    (!q || u.name.toLowerCase().includes(q) || u.account.toLowerCase().includes(q))
  );

  return `<div class="page-view anim-view" data-admin-users-page>
    <div class="page-head">
      <div>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:3px">
          <h1 style="margin:0">用户与权限</h1>
          <div class="seg-tabs">
            <button class="seg-tab ${tab==='list'?'active':''}" onclick="UI.adminUsersTab='list';render()">账号与交接（${S.users.length}）</button>
            <button class="seg-tab ${tab==='audit'?'active':''}" onclick="UI.adminUsersTab='audit';render()">治理审计日志（${(S.auditRecords||[]).length}）</button>
          </div>
        </div>
        <p>统一使用唯一账号名和密码（无需邮箱）。停用仅阻止登录不撤分享；停用后可先直接撤销分享或一键交接全部资产（自动停用原账号，失败整体回退）。</p>
      </div>
      ${tab==='list' ? `<button class="btn btn-primary" data-admin-add-user onclick="openAddUserModal()">${ic('plus','ic-sm')} 添加账号</button>` : ''}
    </div>

    ${tab === 'list' ? `
      <div style="display:flex;align-items:center;gap:10px;margin-bottom:12px;flex-wrap:wrap;flex-shrink:0">
        <div style="position:relative;width:240px">
          <span style="position:absolute;left:10px;top:9px;color:var(--muted-foreground)">${ic('search','ic-sm')}</span>
          <input class="input" data-focus-key="admin_user_q" style="padding-left:32px;height:32px" placeholder="搜索姓名或账号名…" value="${esc(UI.adminUserSearch)}" oninput="UI.adminUserSearch=this.value;render()">
        </div>
        <div class="seg-tabs">
          <button class="seg-tab ${sf==='all'?'active':''}" onclick="UI.adminUserStatusFilter='all';render()">全部</button>
          <button class="seg-tab ${sf==='active'?'active':''}" onclick="UI.adminUserStatusFilter='active';render()">启用中</button>
          <button class="seg-tab ${sf==='disabled'?'active':''}" onclick="UI.adminUserStatusFilter='disabled';render()">已停用</button>
        </div>
      </div>

      <div class="table-wrap scroll" style="flex:1;min-height:0" data-admin-users-table>
        ${!users.length ? `
          <div style="padding:48px 20px;text-align:center;color:var(--muted-foreground);font-size:13px">未找到符合条件的账号 <button class="btn btn-xs" style="margin-left:8px" onclick="UI.adminUserSearch='';UI.adminUserStatusFilter='all';render()">重置筛选</button></div>
        ` : `<table class="data-table">
          <thead>
            <tr>
              <th>账号与姓名</th>
              <th>角色</th>
              <th>状态</th>
              <th>名下资产与有效分享</th>
              <th style="text-align:right">操作</th>
            </tr>
          </thead>
          <tbody>
            ${users.map(u => {
              const sum = getUserAssetSummary(u.id);
              const isDis = u.status === 'disabled';
              const hasAnyAsset = sum.boards.length + sum.personalFiles.length + sum.platformGrants.length > 0;
              return `<tr data-user-row="${esc(u.account)}">
                <td>
                  <div style="display:flex;align-items:center;gap:9px">
                    <span class="avatar-circle ${u.role==='admin'?'admin':''}" style="width:30px;height:30px;${isDis?'opacity:.5':''}">${esc(Array.from(u.name)[0])}</span>
                    <div>
                      <div style="font-weight:660;font-size:13.5px">${esc(u.name)}</div>
                      <div style="font-size:11.5px;color:var(--muted-foreground);font-family:var(--font-mono)">${esc(u.account)}</div>
                    </div>
                  </div>
                </td>
                <td><span class="badge ${u.role==='admin'?'badge-warn':'badge-primary'}">${u.role==='admin'?'平台管理员':'普通业务员'}</span></td>
                <td>
                  <span class="status-dot ${isDis?'err':'ok'}"></span>
                  <span style="font-size:12.5px;color:${isDis?'var(--as-danger-ink)':'var(--foreground)'}">${isDis?'已停用':'启用中'}</span>
                </td>
                <td style="font-size:12px;color:var(--muted-foreground)">
                  看板 <b>${sum.boards.length}</b> · 文件 <b>${sum.personalFiles.length}</b> · 源授权 <b>${sum.platformGrants.length}</b> · 有效分享 <b style="color:${sum.activeShares?'var(--primary)':'inherit'}">${sum.activeShares}</b>
                </td>
                <td style="text-align:right;white-space:nowrap">
                  <div style="display:inline-flex;gap:6px">
                    <button class="btn btn-xs" data-user-detail="${esc(u.account)}" onclick="openUserDetailModal('${u.id}')">详情与分享</button>
                    <button class="btn btn-xs btn-soft" data-user-handover="${esc(u.account)}" ${!hasAnyAsset && u.role!=='admin' ? 'disabled title="名下无可交接资产"' : ''} onclick="openHandoverModal('${u.id}')">${ic('arrowRightLeft','ic-sm')} 一键交接</button>
                    <button class="btn btn-xs ${isDis?'btn-ok':'btn-danger'}" data-user-toggle="${esc(u.account)}" onclick="openToggleUserStatusConfirm('${u.id}')">${isDis?'启用':'停用'}</button>
                  </div>
                </td>
              </tr>`;
            }).join('')}
          </tbody>
        </table>`}
      </div>
    ` : `
      <div class="table-wrap scroll" style="flex:1;min-height:0" data-admin-audit-table>
        <table class="data-table">
          <thead><tr><th>单号</th><th>时间</th><th>操作人</th><th>动作</th><th>目标对象</th><th>结果</th><th>审计摘要</th></tr></thead>
          <tbody>
            ${(S.auditRecords || []).map(r => `<tr>
              <td style="font-family:var(--font-mono);font-weight:600">${esc(r.id)}</td>
              <td style="font-family:var(--font-mono);white-space:nowrap">${esc(r.time)}</td>
              <td>${esc(r.actor)}</td>
              <td><span class="badge badge-primary">${esc(r.action)}</span></td>
              <td style="font-weight:600">${esc(r.target)}</td>
              <td><span class="badge ${r.result==='成功'?'badge-ok':'badge-danger'}">${esc(r.result)}</span></td>
              <td style="color:var(--muted-foreground)">${esc(r.detail)}</td>
            </tr>`).join('')}
          </tbody>
        </table>
      </div>
    `}
  </div>`;
}


TAO_PROTO.registerModal('addUser', () => {
  const d = UI.modalData || {};
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card" style="width:min(94vw,470px)" data-add-user-modal onclick="event.stopPropagation()">
      <div class="modal-head"><strong>添加平台账号</strong><button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:11px">
        <div class="alert alert-info" style="padding:8px 10px;font-size:12px">统一使用唯一账号名和密码（无需邮箱或邮件验证）。新普通业务员默认无平台数据源权限，需在数据源管理按账号授权。</div>
        <label class="prop-group" style="margin:0"><span class="prop-label">姓名 *</span><input class="input" data-focus-key="au_name" placeholder="例如：赵明" value="${esc(d.name||'')}" oninput="UI.modalData.name=this.value"></label>
        <label class="prop-group" style="margin:0"><span class="prop-label">唯一账号名 *（字母开头，3–20 位字母/数字/下划线）</span><input class="input" data-focus-key="au_acc" placeholder="例如：zhaoming" value="${esc(d.account||'')}" oninput="UI.modalData.account=this.value"></label>
        <label class="prop-group" style="margin:0"><span class="prop-label">初始密码 *（至少 8 位，含字母和数字）</span><input class="input" type="password" data-focus-key="au_pw" placeholder="例如：Tao2026!" value="${esc(d.password||'')}" oninput="UI.modalData.password=this.value"></label>
        <label class="prop-group" style="margin:0"><span class="prop-label">角色身份</span>
          <select class="select" onchange="UI.modalData.role=this.value">
            <option value="biz" ${d.role!=='admin'?'selected':''}>普通业务员</option>
            <option value="admin" ${d.role==='admin'?'selected':''}>平台管理员</option>
          </select>
        </label>
        ${d.err ? `<div class="alert alert-danger" style="padding:8px 10px;font-size:12px">${esc(d.err)}</div>` : ''}
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="UI.modal=null;render()">取消</button>
        <button class="btn btn-primary" data-submit-add-user onclick="submitAddUserModal()">确认创建</button>
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModal('confirmUserStatus', () => {
  const d = UI.modalData || {}, u = S.users.find(x => x.id === d.userId);
  const disabling = d.nextStatus === 'disabled';
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card" style="width:min(94vw,500px)" data-confirm-user-status onclick="event.stopPropagation()">
      <div class="modal-head"><strong>${disabling ? '确认停用账号' : '确认重新启用账号'}</strong><button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:11px;font-size:13px">
        <div>目标账号：<b>${esc(u?.name || '')}</b> <code class="en-code">${esc(u?.account || '')}</code></div>
        ${disabling ? `<ul class="confirm-impact-list">
          <li>停用<b>仅阻止该账号登录</b>并立即失效已有登录会话；</li>
          <li>名下 <b>${d.summary?.activeShares || 0} 条有效只读分享将继续可用</b>，不会因停用自动撤销（J-26）；</li>
          <li>停用后、交接前，管理员可按需在「详情与分享」直接撤销其分享，或随时执行「一键资产交接」。</li>
        </ul>` : `<div class="alert alert-ok" style="font-size:12.5px">重新启用后该账号恢复登录权；若此前已执行资产交接，原名下已转出资产不会退回。</div>`}
      </div>
      <div class="modal-foot">
        ${disabling ? `<button class="btn btn-soft" style="margin-right:auto" onclick="openHandoverModal('${u.id}')">${ic('arrowRightLeft','ic-sm')} 直接去一键交接</button>` : ''}
        <button class="btn" onclick="UI.modal=null;render()">取消</button>
        <button class="btn ${disabling?'btn-danger':'btn-ok'}" onclick="confirmToggleUserStatus()">${disabling?'确认停用':'确认启用'}</button>
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModule('01', '账号与权限');
