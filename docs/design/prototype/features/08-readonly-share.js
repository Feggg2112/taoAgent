/* ==========================================================================
   功能模块 08：只读分享 (08-readonly-share.js)
   覆盖：我的分享中心、每看板唯一有效链接、分享浮层与范围更新确认、访客只读分享门禁/锁定/维护/永久失效阻断态。
   对应文档：design/features/08-只读分享.md
   ========================================================================== */

function renderMyShares() {
  const all = myShares().map(sh => ({ sh, b: findBoardStrict(sh.boardId), src: findSourceStrict(sh.sourceId), st: getShareRuntimeState(sh) }));
  const tab = UI.shareTab || 'all';
  const list = all.filter(x => tab === 'all' ? true : tab === 'active' ? x.st.status === 'active' : tab === 'paused' ? x.st.status === 'paused' : x.st.status === 'ended');

  return `<div class="page-view anim-view" data-my-shares-page>
    <div class="page-head">
      <div>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:3px">
          <h1 style="margin:0">我的分享</h1>
          <div class="seg-tabs">
            <button class="seg-tab ${tab==='all'?'active':''}" onclick="UI.shareTab='all';render()">全部（${all.length}）</button>
            <button class="seg-tab ${tab==='active'?'active':''}" onclick="UI.shareTab='active';render()">生效中（${all.filter(x=>x.st.status==='active').length}）</button>
            <button class="seg-tab ${tab==='paused'?'active':''}" onclick="UI.shareTab='paused';render()">维护暂停（${all.filter(x=>x.st.status==='paused').length}）</button>
            <button class="seg-tab ${tab==='ended'?'active':''}" onclick="UI.shareTab='ended';render()">已永久失效（${all.filter(x=>x.st.status==='ended').length}）</button>
          </div>
        </div>
        <p>每个看板最多一条有效只读链接；到期、主动撤销、看板归档或失去数据源授权均永久失效（取消延期），需重新创建新链接；来源维护仅临时暂停。</p>
      </div>
    </div>

    <div class="page-scroll scroll">
      ${!list.length ? `
        <div class="empty-state-box" data-shares-empty>
          <div class="empty-state-ico">${ic('share','ic-lg')}</div>
          <strong style="font-size:15px;color:var(--foreground)">当前分类下暂无分享链接</strong>
          <div style="font-size:13px;max-width:440px">在已保存正式版本的看板编辑器或无模型运行页顶栏点击「分享」，即可生成固定版本、带 8 位以上密码保护的只读链接。</div>
          <button class="btn btn-sm btn-primary" onclick="UI.screen='boards';render()">前往我的看板</button>
        </div>
      ` : `
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>所属看板与绑定版本</th>
              <th>数据源与允许范围</th>
              <th>密码保护</th>
              <th>当前状态</th>
              <th style="text-align:right">操作</th>
            </tr>
          </thead>
          <tbody>
            ${list.map(({ sh, b, src, st }) => `<tr>
              <td>
                <div style="font-weight:660;font-size:13.5px">${esc(b?.name || '未知看板')}</div>
                <div style="font-size:11.5px;color:var(--muted-foreground)">绑定 V${sh.version} · 创建于 ${esc(sh.createdAt || '2026-12-27')}</div>
              </td>
              <td>
                <div style="font-size:12.5px">${esc(src?.name || '已删除来源')}</div>
                <div style="font-size:11.5px;color:var(--muted-foreground)">范围：${esc(sh.area)} · ${sh.detail?'含下钻明细':'仅汇总'} · 锁定${sh.themeLock?.mode==='dark'?'深色':'浅色'}</div>
              </td>
              <td>${sh.pw ? `<span class="badge badge-primary">${ic('lock','ic-sm')} 8+位密保 · 不回显</span>` : `<span class="badge">无密码</span>`}</td>
              <td>
                <span class="badge ${st.status==='active'?'badge-ok':st.status==='paused'?'badge-warn':'badge-danger'}">${esc(st.label)}</span>
              </td>
              <td style="text-align:right;white-space:nowrap">
                <div style="display:inline-flex;gap:6px">
                  ${st.status==='active' ? `
                    <button class="btn btn-xs btn-soft" onclick="copyShareLink('${sh.id}')">${ic('copy','ic-sm')} 复制原链接</button>
                    <button class="btn btn-xs" onclick="openGuestShare('${sh.id}')">${ic('eye','ic-sm')} 访客视角</button>
                    <button class="btn btn-xs btn-danger" onclick="openRevokeShareConfirm('${sh.id}')">撤销</button>
                  ` : st.status==='paused' ? `
                    <button class="btn btn-xs" onclick="openGuestShare('${sh.id}')">查看维护态</button>
                    <button class="btn btn-xs btn-danger" onclick="openRevokeShareConfirm('${sh.id}')">撤销</button>
                  ` : `
                    <button class="btn btn-xs" onclick="openGuestShare('${sh.id}')">查看失效页</button>
                    ${b && !b.archived ? `<button class="btn btn-xs btn-primary" onclick="enterBoard('${b.id}');UI.popover='share';render()">重新创建</button>` : ''}
                  `}
                </div>
              </td>
            </tr>`).join('')}
          </tbody>
        </table>
      </div>`}
    </div>
  </div>`;
}


function copyShareLink(shareId) {
  const sh = findShareStrict(shareId);
  if (!sh) return;
  const st = getShareRuntimeState(sh);
  if (st.status !== 'active') { toast('当前分享链接不在有效状态，请重新创建新链接'); return; }
  const url = `${location.origin || 'https://tao-agent.internal'}/share/${sh.id}`;
  try { navigator.clipboard?.writeText(url); } catch (_) {}
  toast(`已复制原有效只读链接：/share/${sh.id}（不会新建重复链接）`);
}

function openRevokeShareConfirm(shareId) {
  UI.popover = null;
  UI.modal = 'confirmRevokeShare';
  UI.modalData = { shareId };
  render();
}
function confirmRevokeOwnShare() {
  const sh = findShareStrict(UI.modalData?.shareId);
  if (sh) {
    sh.revoked = true;
    sh.permanentEnded = true;
    sh.endedReason = 'revoked';
    const b = findBoardStrict(sh.boardId);
    addAuditRecord('撤销只读分享', `${b?.name || sh.id} (V${sh.version})`, '成功', '分享链接已立即永久失效，无法恢复，后续需重新创建');
    toast('分享链接已立即永久撤销（不可恢复）');
  }
  UI.modal = null; UI.modalData = null;
  render();
}

function renderSharePopover(b) {
  const latest = b.versions.at(-1);
  const src = getSource(b.sourceId);
  // 每个看板最多一条有效链接；同时展示最近一条已永久失效的记录（绝不提供延期或重新启用！）
  const boardShares = S.shares.filter(sh => sh.boardId === b.id && sh.id !== 'sh_missing_v99');
  const activeShare = boardShares.find(sh => ['active','paused','locked','detached'].includes(getShareRuntimeState(sh).status)) || null;
  const lastEnded = !activeShare ? boardShares.find(sh => getShareRuntimeState(sh).status === 'ended') : null;
  const activeSt = activeShare ? getShareRuntimeState(activeShare) : null;

  return `<div class="pop-layer" style="width:362px" data-share-popover onclick="event.stopPropagation()">
    <div class="pop-head"><span>只读分享（每看板最多 1 条有效链接）</span><button class="btn-ghost btn-icon-sm" onclick="closePop()">${ic('x','ic-sm')}</button></div>
    <div class="pop-body" style="display:flex;flex-direction:column;gap:10px">
      <div class="alert alert-warn" style="padding:8px 10px;font-size:11.5px"><div class="alert-head">${ic('alert','ic-sm')} 转发与权限风险提示</div><div>只读链接固定发布版本与允许范围，不提供个人源文件；有效期内再次分享直接复制原链接。</div></div>

      ${UI.justCreatedShare && UI.justCreatedShare.boardId === b.id ? `<div class="alert alert-ok" style="padding:9px 11px;font-size:12px">
        <div class="alert-head">${ic('check','ic-sm')} 新分享已创建（密码仅本次展示一次）</div>
        <div>链接：<code>/share/${esc(UI.justCreatedShare.id)}</code>${UI.justCreatedShare.pw ? `<br>密码：<b>${esc(UI.justCreatedShare.pw)}</b>（关闭后不再回显）` : ''}</div>
      </div>` : ''}

      ${activeShare ? `<div style="padding:11px;border-radius:10px;border:1px solid var(--border);background:var(--secondary);font-size:12.5px;display:flex;flex-direction:column;gap:7px">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px">
          <b>当前唯一链接 · 绑定 V${activeShare.version}</b>
          <span class="badge ${activeSt.status==='active'?'badge-ok':'badge-warn'}">${esc(activeSt.label)}</span>
        </div>
        <div style="font-size:11.5px;color:var(--muted-foreground)">范围：${esc(activeShare.area)} · ${activeShare.detail?'含下钻明细':'仅汇总'} · ${activeShare.pw?'已设 8+ 位密码（不回显）':'无密码'}</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button class="btn btn-xs btn-primary" data-copy-share onclick="copyShareLink('${activeShare.id}')">${ic('copy','ic-sm')} 复制原链接</button>
          <button class="btn btn-xs btn-soft" onclick="openGuestShare('${activeShare.id}')">${ic('eye','ic-sm')} 访客视角</button>
          <button class="btn btn-xs btn-danger" onclick="openRevokeShareConfirm('${activeShare.id}')">撤销（永久失效）</button>
        </div>
        <div style="font-size:11px;color:var(--muted-foreground)">提示：到期、撤销、归档或失权均永久失效（不支持延期或重新启用），过期后需重新创建新链接。</div>
      </div>` : ''}

      ${lastEnded ? `<div class="alert alert-danger" style="padding:9px 11px;font-size:12px">
        <div class="alert-head">${ic('ban','ic-sm')} 上一条分享已永久失效</div>
        <div>旧链接（绑定 V${lastEnded.version}）因撤销、到期、归档或授权变动已永久失效，不可延期或恢复，请在下方重新创建新链接。</div>
      </div>` : ''}

      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
        <label class="prop-group" style="margin:0"><span class="prop-label">绑定版本</span><select id="shVer" class="select" style="height:30px">${b.versions.map(v => `<option value="${v.version}" ${v.version===latest.version?'selected':''}>V${v.version} (${v.detail?'含明细':'仅汇总'})</option>`).join('')}</select></label>
        <label class="prop-group" style="margin:0"><span class="prop-label">允许区域</span><select id="shArea" class="select" style="height:30px"><option>全部</option><option>甲区</option><option>乙区</option></select></label>
        <label class="prop-group" style="margin:0"><span class="prop-label">有效期</span><select id="shDays" class="select" style="height:30px"><option value="7">7 天</option><option value="1">1 天</option><option value="30">30 天</option></select></label>
        <label class="prop-group" style="margin:0"><span class="prop-label">访问密码（≥8 位）</span><input id="shPw" class="input" style="height:30px" placeholder="如 Tao2026!（留空无密）" value="${activeShare?'':DEFAULT_SHARE_PW}"></label>
      </div>
      ${latest.detail && src.detailOpen ? `<label style="display:flex;align-items:center;gap:7px;font-size:12.5px;cursor:pointer"><input id="shDetail" type="checkbox" ${activeShare?.detail?'checked':''}> 允许访客下钻订单明细（须二次确认）</label>` : ''}
      <button class="btn btn-primary" data-submit-share onclick="submitShare('${b.id}')">${ic('link','ic-sm')} ${activeShare ? '更新绑定版本与范围（不新建链接）' : '创建新只读分享链接'}</button>
    </div>
  </div>`;
}

function submitShare(boardId) {
  const b = findBoardStrict(boardId);
  if (!b) return;
  const ver = Number(document.getElementById('shVer').value), area = document.getElementById('shArea').value;
  const days = Number(document.getElementById('shDays').value), pw = document.getElementById('shPw').value.trim();
  const detail = !!document.getElementById('shDetail')?.checked;
  if (pw && (pw.length < 8 || WEAK_PASSWORDS.includes(pw.toLowerCase()))) {
    toast('分享密码至少 8 位且不能使用常见弱密码（J-9）');
    return;
  }
  const activeSh = S.shares.find(x => x.boardId === boardId && x.id !== 'sh_missing_v99' && ['active','paused','locked'].includes(getShareRuntimeState(x).status));
  if (activeSh) {
    // 若扩大了版本、明细权限或区域范围，先弹出对比二次确认！
    const expanded = ver !== activeSh.version || (detail && !activeSh.detail) || (area !== activeSh.area);
    if (expanded) {
      UI.popover = null;
      UI.modal = 'confirmShareUpdate';
      UI.modalData = { shareId: activeSh.id, boardId, oldVer: activeSh.version, newVer: ver, oldArea: activeSh.area, newArea: area, oldDetail: activeSh.detail, newDetail: detail, pw: pw || activeSh.pw };
      render();
      return;
    }
    copyShareLink(activeSh.id);
    UI.popover = null; render();
    return;
  }
  const newSh = {
    id: 'sh_' + Date.now(), boardId, sourceId: b.sourceId, version: ver, area, detail, pw, pwShownOnce: true,
    expiry: Date.now() + days * 86400000, revoked: false, permanentEnded: false, endedReason: '',
    visitorFailCount: 0, visitorLockedUntil: 0,
    themeLock: { accent: S.accent, mode: resolveMode(S.mode) }, createdAt: nowTimeStr()
  };
  S.shares.unshift(newSh);
  UI.justCreatedShare = { id: newSh.id, boardId, pw };
  toast(`已创建新只读分享（绑定 V${ver}，密码仅展示一次）`);
  render();
}

function confirmShareBindingUpdate() {
  const d = UI.modalData; if (!d) return;
  const sh = findShareStrict(d.shareId); if (!sh) return;
  sh.version = d.newVer; sh.area = d.newArea; sh.detail = d.newDetail; sh.pw = d.pw;
  addAuditRecord('更新分享绑定范围', `链接 ${sh.id}`, '成功', `版本 V${d.oldVer}→V${d.newVer}，区域 ${d.oldArea}→${d.newArea}，明细 ${d.oldDetail?'开':'关'}→${d.newDetail?'开':'关'}`);
  UI.modal = null; UI.modalData = null;
  toast(`已确认更新原分享绑定至 V${d.newVer}（链接不变）`);
  render();
}


/* ==========================================================================
   VIEW 8: SAVED PAGE (NO-AI REUSE) & GUEST READ-ONLY SHARE (STRICT NO FALLBACK)
   ========================================================================== */
function renderGuestBlockedShell(badgeText, title, desc, tone = 'danger', iconName = 'shieldAlert') {
  const isWarn = tone === 'warn';
  return `<div class="shell">
    <header class="topbar">
      <div class="brand-btn">${LOGO_SVG(30)}<span class="brand-title">Tao Agent</span></div><span class="badge ${isWarn?'badge-warn':'badge-danger'}">${esc(badgeText)}</span>
      <div class="topbar-spacer"></div>
      <button class="btn btn-sm" onclick="exitGuest()">退出访客预览</button>
    </header>
    <div class="main-stage" style="display:grid;place-items:center;padding:24px">
      <div class="panel-card" style="max-width:460px;width:100%;padding:30px;text-align:center;align-items:center;gap:12px">
        <div style="width:54px;height:54px;border-radius:14px;background:${isWarn?'var(--as-warn-bg)':'var(--as-danger-bg)'};color:${isWarn?'var(--as-warn-ink)':'var(--as-danger-ink)'};display:grid;place-items:center">${ic(iconName,'ic-lg')}</div>
        <h2 style="margin:0;font-size:18px;font-weight:730">${esc(title)}</h2>
        <p style="margin:0;font-size:13.5px;color:var(--muted-foreground);line-height:1.6">${esc(desc)}</p>
        <button class="btn btn-primary" onclick="exitGuest()">返回工作区</button>
      </div>
    </div>
  </div>`;
}


function openGuestShare(shareId) {
  const sh = findShareStrict(shareId);
  UI.activeShareId = shareId;
  UI.guestPass = ''; UI.guestErr = '';
  UI.guestPassed = sh ? !sh.pw : true;
  UI.savedArea = sh ? sh.area : '全部';
  UI.savedMonth = '全部'; UI.savedOrderId = '全部';
  UI.savedSearch = ''; UI.savedDrill = ''; UI.savedPageIdx = 0;
  UI.screen = 'guest'; UI.popover = null;
  render();
}
function exitGuest() { UI.screen = S.role === 'admin' ? 'admin' : 'boards'; applyTheme(); render(); }
function verifyGuestPw() {
  const sh = findShareStrict(UI.activeShareId);
  if (!sh) { render(); return; }
  if (sh.visitorLockedUntil && sh.visitorLockedUntil > Date.now()) { render(); return; }
  if (UI.guestPass === sh.pw) {
    sh.visitorFailCount = 0;
    UI.guestPassed = true; UI.guestErr = '';
  } else {
    sh.visitorFailCount = (sh.visitorFailCount || 0) + 1;
    if (sh.visitorFailCount >= 5) {
      sh.visitorLockedUntil = Date.now() + 15 * 60000;
      UI.guestErr = '';
    } else {
      UI.guestErr = '密码错误，系统已拒绝取数。演示密码：' + sh.pw;
    }
  }
  render();
}
function revokeShare(id) { openRevokeShareConfirm(id); }

function guestSetArea(val) { UI.savedArea = val; UI.savedDrill = ''; logZeroAiQuery(true, '筛选 ' + val); render(); }

function guestToggleCrossFilter(dim, key) {
  const sh = findShareStrict(UI.activeShareId);
  const defaultArea = sh && sh.area !== '全部' ? sh.area : '全部';
  UI.savedDrill = '';
  if (dim === '月份') { UI.savedMonth = UI.savedMonth === key ? '全部' : key; logZeroAiQuery(true, '月份联动 ' + UI.savedMonth); }
  else if (dim === '订单号') { UI.savedOrderId = UI.savedOrderId === key ? '全部' : key; logZeroAiQuery(true, '订单联动 ' + UI.savedOrderId); }
  else { UI.savedArea = UI.savedArea === key ? defaultArea : key; logZeroAiQuery(true, '区域联动 ' + UI.savedArea); }
  render();
}

function guestResetFilters(defaultArea = '全部') { UI.savedArea = defaultArea; UI.savedMonth = '全部'; UI.savedOrderId = '全部'; UI.savedSearch = ''; UI.savedDrill = ''; render(); }

function guestDrill(area) { UI.savedDrill = area; logZeroAiQuery(true, '下钻 ' + area + ' 明细'); render(); }

TAO_PROTO.registerModal('confirmRevokeShare', () => {
  const sh = findShareStrict(UI.modalData?.shareId), b = findBoardStrict(sh?.boardId);
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card" style="width:min(94vw,470px)" data-confirm-revoke-modal onclick="event.stopPropagation()">
      <div class="modal-head"><strong>确认撤销只读分享</strong><button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:10px;font-size:13px">
        <div>确认立即撤销看板「<b>${esc(b?.name || '')}</b>（绑定 V${sh?.version}）」的只读分享链接吗？</div>
        <div class="alert alert-danger" style="font-size:12.5px">撤销后该链接<b>立即永久失效</b>，已打开页面的访客后续刷新或下钻都将被拒，且不可恢复或延期；日后如需分享需重新创建新链接。</div>
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="UI.modal=null;render()">取消</button>
        <button class="btn btn-danger" onclick="confirmRevokeOwnShare()">确认永久撤销</button>
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModal('confirmShareUpdate', () => {
  const d = UI.modalData || {};
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card" style="width:min(94vw,510px)" data-confirm-share-update onclick="event.stopPropagation()">
      <div class="modal-head"><strong>二次确认 · 更新分享绑定与暴露范围</strong><button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:10px;font-size:13px">
        <div>更新后将沿用原分享链接，请核对以下暴露范围变化：</div>
        <div class="table-wrap"><table class="data-table compact">
          <thead><tr><th>配置项</th><th>原分享范围</th><th>更新后范围</th></tr></thead>
          <tbody>
            <tr><td>绑定页面版本</td><td>V${d.oldVer}</td><td><b>V${d.newVer}</b></td></tr>
            <tr><td>允许查询区域</td><td>${esc(d.oldArea)}</td><td><b>${esc(d.newArea)}</b></td></tr>
            <tr><td>订单明细下钻</td><td>${d.oldDetail?'允许':'仅汇总'}</td><td><b style="color:${d.newDetail&&!d.oldDetail?'var(--as-danger-ink)':'inherit'}">${d.newDetail?'允许下钻明细':'仅汇总'}</b></td></tr>
          </tbody>
        </table></div>
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="UI.modal=null;render()">取消</button>
        <button class="btn btn-primary" onclick="confirmShareBindingUpdate()">确认更新分享绑定</button>
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModule('08', '只读分享');
