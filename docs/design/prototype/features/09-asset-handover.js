/* ==========================================================================
   功能模块 09：资产交接 (09-asset-handover.js)
   覆盖：停用账号详情与交接前直接撤销分享、一键资产交接 Dry-Run 全量预览、单事务原子转交与失败整体回退。
   对应文档：design/features/09-资产交接.md
   ========================================================================== */

function openUserDetailModal(userId) {
  UI.modal = 'userDetail';
  UI.modalData = { userId };
  render();
}

/* 第五稿复审结论 #4：账号停用后、交接前，管理员可直接撤销该账号的分享（不授予查看个人文件内容权限） */
function openAdminRevokeShareConfirm(shareId, ownerId) {
  const sh = findShareStrict(shareId);
  const owner = S.users.find(u => u.id === ownerId);
  if (!sh || !owner) return;
  UI.modal = 'confirmAdminRevokeShare';
  UI.modalData = { shareId, ownerId, ownerName: owner.name, ownerAccount: owner.account };
  render();
}
function confirmAdminRevokeShare() {
  const d = UI.modalData; if (!d) return;
  const sh = findShareStrict(d.shareId); if (!sh) return;
  sh.permanentEnded = true;
  sh.revoked = true;
  sh.endedReason = 'revoked';
  const b = findBoardStrict(sh.boardId);
  addAuditRecord('管理员直接撤销停用账号分享', `${d.ownerName} · ${b?.name || sh.id}`, '成功', '停用后交接前直接撤销分享，未查看个人文件内容，链接已永久失效');
  UI.modal = 'userDetail';
  UI.modalData = { userId: d.ownerId };
  toast('已直接撤销该停用账号的分享链接（永久失效）');
  render();
}

/* 一键资产交接（J-26 + 第五稿复审结论 #1, #2, #3） */
function openHandoverModal(sourceUserId) {
  const srcUser = S.users.find(u => u.id === sourceUserId); if (!srcUser) return;
  const candidates = S.users.filter(u => u.id !== sourceUserId && u.status === 'active');
  const defaultRec = candidates.find(u => u.id === 'u_chenmo')?.id || candidates[0]?.id || '';
  const activeAdmins = S.users.filter(u => u.role === 'admin' && u.status === 'active');
  const mustTransferAdmin = srcUser.role === 'admin' && srcUser.status === 'active' && activeAdmins.length <= 1;
  UI.modal = 'handover';
  UI.modalData = {
    sourceUserId, recipientId: defaultRec,
    transferAdminRole: mustTransferAdmin, mustTransferAdmin,
    simulateFail: false, idempotencyKey: 'HND-' + Date.now().toString(36).toUpperCase(),
    phase: 'preview', result: null, err: ''
  };
  render();
}

function executeAssetHandover() {
  const d = UI.modalData; if (!d) return;
  const srcUser = S.users.find(u => u.id === d.sourceUserId);
  const recUser = S.users.find(u => u.id === d.recipientId && u.status === 'active');
  if (!srcUser || !recUser) { d.err = '请选择一名启用中的接收人'; render(); return; }
  const activeAdmins = S.users.filter(u => u.role === 'admin' && u.status === 'active');
  if (srcUser.role === 'admin' && srcUser.status === 'active' && activeAdmins.length <= 1 && !d.transferAdminRole) {
    d.err = '原账号是唯一启用的平台管理员，请勾选「同时转交平台管理员身份」后再交接';
    render(); return;
  }
  const preview = getUserAssetSummary(srcUser.id, recUser.id);
  if (d.simulateFail) {
    addAuditRecord('一键资产交接', `${srcUser.name} → ${recUser.name}`, '失败已回退', `幂等键 ${d.idempotencyKey}：模拟中途异常，事务整体回退，没有任何内容被转交`);
    d.phase = 'failed';
    d.err = '交接在转移平台来源授权步骤发生异常（HANDOVER_FAILED），数据库事务已整体回退：没有任何内容被转交，原账号与所有分享链接状态均未发生变化。';
    render(); return;
  }
  // 单事务原子顺序（D-27）：1) 停用原账号；2) 先补齐接收人授权再转移归属与结束原授权（防触发失权误撤销！）；3) 个人文件保留原 AI 开关值；4) 所有会话含管理会话统一转交
  srcUser.status = 'disabled';
  srcUser.disabledAt = srcUser.disabledAt || nowTimeStr();

  // 先给接收人补齐原账号的平台来源授权，避免改归属瞬间触发失权失效
  preview.platformGrants.forEach(s => {
    s.grants = Array.isArray(s.grants) ? s.grants : (s.userBiz ? [DEMO_USER.id] : []);
    if (!s.grants.includes(recUser.id)) s.grants.push(recUser.id);
  });
  // 转移全部看板（含已归档、历史版本与业务会话）
  preview.boards.forEach(b => { b.ownerId = recUser.id; });
  // 转移全部个人文件（保持允许 AI 使用原值，不因交接自动开启）
  preview.personalFiles.forEach(f => { f.ownerId = recUser.id; });
  // 结束原账号平台来源授权
  preview.platformGrants.forEach(s => {
    s.grants = (s.grants || []).filter(id => id !== srcUser.id);
    s.userBiz = s.grants.includes(DEMO_USER.id);
    s.allow = s.grants.length > 0;
  });
  // 可选转交平台管理员身份
  let adminTransferred = false;
  if (srcUser.role === 'admin' && d.transferAdminRole) {
    recUser.role = 'admin';
    srcUser.role = 'biz';
    adminTransferred = true;
  }
  addAuditRecord(
    '一键资产交接',
    `${srcUser.name} (${srcUser.account}) → ${recUser.name} (${recUser.account})`,
    '成功',
    `已转交 ${preview.boards.length} 个看板、${preview.totalSessions} 段会话（含管理会话）、${preview.versionsCount} 个版本、${preview.personalFiles.length} 个个人文件、${preview.platformGrants.length} 项源授权；${preview.activeShares} 条有效分享保持不变；原账号已停用${adminTransferred?'；已转交管理员身份':''}`
  );
  d.phase = 'done';
  d.result = {
    boards: preview.boards.length, sessions: preview.totalSessions, adminSessions: preview.adminSessions,
    versions: preview.versionsCount, files: preview.personalFiles.length, grants: preview.platformGrants.length,
    activeShares: preview.activeShares, pausedShares: preview.pausedShares, endedShares: preview.endedShares,
    adminTransferred, recName: recUser.name, recRole: recUser.role
  };
  toast(`资产交接完成：全部资产已原子转交给「${recUser.name}」`);
  render();
}


TAO_PROTO.registerModal('userDetail', () => {
  const u = S.users.find(x => x.id === UI.modalData?.userId);
  if (!u) return '';
  const sum = getUserAssetSummary(u.id);
  const isDis = u.status === 'disabled';
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card wide" data-user-detail-modal onclick="event.stopPropagation()">
      <div class="modal-head">
        <div style="display:flex;align-items:center;gap:9px">
          <strong>账号详情与治理 · ${esc(u.name)}</strong>
          <code class="en-code-pill">${esc(u.account)}</code>
          <span class="badge ${isDis?'badge-danger':'badge-ok'}">${isDis?'已停用':'启用中'}</span>
        </div>
        <button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button>
      </div>
      <div class="modal-body scroll" style="display:flex;flex-direction:column;gap:14px">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding:11px 13px;border-radius:11px;background:var(--secondary);border:1px solid var(--border);font-size:12.5px">
          <span>看板 <b>${sum.boards.length}</b> · 会话 <b>${sum.totalSessions}</b> · 个人文件 <b>${sum.personalFiles.length}</b> · 平台源授权 <b>${sum.platformGrants.length}</b></span>
          <button class="btn btn-xs btn-primary" onclick="openHandoverModal('${u.id}')">${ic('arrowRightLeft','ic-sm')} 一键资产交接</button>
        </div>

        <div class="panel-card" style="padding:13px 15px;gap:9px">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
            <strong style="font-size:14px">名下分享链接（${sum.shareStates.length}）</strong>
            ${isDis ? `<span class="badge badge-warn">已停用账号 · 管理员可在交接前直接撤销（结论 #4）</span>` : `<span class="badge">启用中账号 · 由本人管理</span>`}
          </div>
          ${!sum.shareStates.length ? `<div style="font-size:12.5px;color:var(--muted-foreground)">该账号名下暂无分享链接。</div>` : `
            <div class="table-wrap"><table class="data-table compact">
              <thead><tr><th>看板</th><th>版本与范围</th><th>状态</th><th style="text-align:right">治理操作</th></tr></thead>
              <tbody>${sum.shareStates.map(({ sh, st }) => {
                const b = findBoardStrict(sh.boardId);
                return `<tr>
                  <td style="font-weight:620">${esc(b?.name || sh.id)}</td>
                  <td>V${sh.version} · ${esc(sh.area)} · ${sh.detail?'含明细':'仅汇总'}</td>
                  <td><span class="badge ${st.status==='active'?'badge-ok':st.status==='paused'?'badge-warn':'badge-danger'}">${esc(st.label)}</span></td>
                  <td style="text-align:right">
                    ${isDis && ['active','paused'].includes(st.status)
                      ? `<button class="btn btn-xs btn-danger" data-admin-revoke-share="${esc(sh.id)}" onclick="openAdminRevokeShareConfirm('${sh.id}','${u.id}')">直接撤销分享</button>`
                      : `<span style="font-size:11.5px;color:var(--muted-foreground)">${st.status==='ended'?'已永久失效':'—'}</span>`}
                  </td>
                </tr>`;
              }).join('')}</tbody>
            </table></div>
          `}
        </div>

        <div class="panel-card" style="padding:13px 15px;gap:9px">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
            <strong style="font-size:14px">个人文件元数据（${sum.personalFiles.length} · 严禁查看文件内容）</strong>
            <span class="badge badge-info">仅文件名 / 大小 / 引用数</span>
          </div>
          ${!sum.personalFiles.length ? `<div style="font-size:12.5px;color:var(--muted-foreground)">名下无个人文件。</div>` : `
            <div class="table-wrap"><table class="data-table compact">
              <thead><tr><th>文件名</th><th>版本与大小</th><th>AI 使用开关</th><th>引用数</th><th style="text-align:right">操作</th></tr></thead>
              <tbody>${sum.personalFiles.map(f => {
                const rc = getFileReferences(f.id).length;
                return `<tr>
                  <td style="font-weight:600">${esc(f.name)}</td>
                  <td>F${f.fileVer} · ${esc(f.fileSize||'1.5 MB')}</td>
                  <td><span class="badge ${f.aiAllowed?'badge-ok':''}">${f.aiAllowed?'开启（交接保持原值）':'关闭（交接保持原值）'}</span></td>
                  <td><b>${rc}</b> 处</td>
                  <td style="text-align:right">${isDis ? `<button class="btn btn-xs btn-warn" onclick="openFileReferencesModal('${f.id}',true)">代解除引用</button>` : '<span style="font-size:11.5px;color:var(--muted-foreground)">仅本人操作</span>'}</td>
                </tr>`;
              }).join('')}</tbody>
            </table></div>
          `}
        </div>
      </div>
      <div class="modal-foot"><button class="btn" onclick="UI.modal=null;render()">关闭</button></div>
    </div>
  </div>`;
});

TAO_PROTO.registerModal('confirmAdminRevokeShare', () => {
  const d = UI.modalData || {};
  return `<div class="modal-mask" onclick="UI.modal='userDetail';UI.modalData={userId:'${d.ownerId}'};render()">
    <div class="modal-card" style="width:min(94vw,480px)" data-confirm-admin-revoke onclick="event.stopPropagation()">
      <div class="modal-head"><strong>确认直接撤销停用账号的分享</strong><button class="btn-ghost btn-icon-sm" onclick="UI.modal='userDetail';UI.modalData={userId:'${d.ownerId}'};render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:10px;font-size:13px">
        <div>确认直接撤销已停用账号「<b>${esc(d.ownerName)} (${esc(d.ownerAccount)})</b>」的分享链接 <code>${esc(d.shareId)}</code> 吗？</div>
        <ul class="confirm-impact-list">
          <li>无需先完成资产交接即可立即令该链接<b>永久失效</b>；</li>
          <li>本操作<b>不授予</b>管理员查看该账号个人文件内容的权限，并全程记入治理审计日志。</li>
        </ul>
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="UI.modal='userDetail';UI.modalData={userId:'${d.ownerId}'};render()">取消</button>
        <button class="btn btn-danger" onclick="confirmAdminRevokeShare()">确认撤销并记审计</button>
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModal('handover', () => {
  const d = UI.modalData || {};
  const srcUser = S.users.find(u => u.id === d.sourceUserId);
  const candidates = S.users.filter(u => u.id !== d.sourceUserId && u.status === 'active');
  const recUser = S.users.find(u => u.id === d.recipientId);
  const sum = srcUser ? getUserAssetSummary(srcUser.id, recUser?.id) : null;
  if (!srcUser || !sum) return '';

  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card wide" style="width:min(94vw,760px)" data-handover-modal onclick="event.stopPropagation()">
      <div class="modal-head">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <strong>一键资产交接 · ${esc(srcUser.name)}（${esc(srcUser.account)}）</strong>
          <span class="badge badge-primary">单事务原子执行 · 幂等键 ${esc(d.idempotencyKey)}</span>
        </div>
        <button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button>
      </div>
      <div class="modal-body scroll" style="display:flex;flex-direction:column;gap:13px">
        ${d.phase === 'done' && d.result ? `
          <div class="alert alert-ok" data-handover-success>
            <div class="alert-head">${ic('check','ic-sm')} 一键资产交接已完成 · 全部内容已原子转交给「${esc(d.result.recName)}」</div>
            <div style="font-size:12.5px">原账号「${esc(srcUser.name)}」已处于停用态且名下资产已清零，全部原有效分享保持原链接与范围未发生误撤销。</div>
          </div>
          <div class="handover-grid">
            <div class="handover-stat"><strong>${d.result.boards}</strong><span>已转交看板（含归档）</span></div>
            <div class="handover-stat"><strong>${d.result.sessions}</strong><span>已转交全部会话（含管理会话）</span></div>
            <div class="handover-stat"><strong>${d.result.versions}</strong><span>已转交历史版本</span></div>
            <div class="handover-stat"><strong>${d.result.files}</strong><span>已转交个人文件（AI 开关保留原值）</span></div>
            <div class="handover-stat"><strong>${d.result.grants}</strong><span>已合并平台数据源权限</span></div>
            <div class="handover-stat"><strong>${d.result.activeShares} 有效 / ${d.result.pausedShares} 暂停</strong><span>分享管理权（链接不变）</span></div>
          </div>
        ` : `
          ${d.phase === 'failed' ? `<div class="alert alert-danger" data-handover-rollback>
            <div class="alert-head">${ic('shieldAlert','ic-sm')} 交接失败 · 事务已整体回退</div>
            <div style="font-size:12.5px">${esc(d.err)}</div>
          </div>` : ''}

          <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px">
            <div class="panel-card" style="padding:11px 13px;gap:4px">
              <span class="prop-label" style="margin:0">转出账号（确认后将自动停用）</span>
              <div style="font-size:14px;font-weight:700">${esc(srcUser.name)} <code class="en-code">${esc(srcUser.account)}</code></div>
              <div style="font-size:12px;color:var(--muted-foreground)">${srcUser.role==='admin'?'平台管理员':'普通业务员'} · 当前${srcUser.status==='disabled'?'已停用':'启用中（交接同事务自动停用）'}</div>
            </div>
            <div class="panel-card" style="padding:11px 13px;gap:6px">
              <label class="prop-group" style="margin:0">
                <span class="prop-label">选择接收人（仅启用中账号） *</span>
                <select class="select" data-handover-recipient onchange="UI.modalData.recipientId=this.value;UI.modalData.phase='preview';UI.modalData.err='';render()">
                  ${candidates.map(c => `<option value="${c.id}" ${c.id===d.recipientId?'selected':''}>${esc(c.name)} (${esc(c.account)}) · ${c.role==='admin'?'管理员':'普通业务员'}</option>`).join('')}
                </select>
              </label>
            </div>
          </div>

          <div style="font-size:12px;font-weight:700;color:var(--muted-foreground)">转交清单预览（Dry-Run · 尚未产生任何改动）</div>
          <div class="handover-grid">
            <div class="handover-stat"><strong>${sum.boards.length}</strong><span>看板（活跃 ${sum.activeBoards.length} / 归档 ${sum.archivedBoards.length}）</span></div>
            <div class="handover-stat"><strong>${sum.totalSessions}</strong><span>全部会话（含管理会话 ${sum.adminSessions}）</span></div>
            <div class="handover-stat"><strong>${sum.versionsCount}</strong><span>不可变历史版本</span></div>
            <div class="handover-stat"><strong>${sum.personalFiles.length}</strong><span>个人文件及数据（保留 AI 开关原值）</span></div>
            <div class="handover-stat"><strong>${sum.platformGrants.length}</strong><span>平台数据源授权（自动去重合并）</span></div>
            <div class="handover-stat"><strong>${sum.activeShares} 有效 · ${sum.pausedShares} 暂停 · ${sum.endedShares} 失效</strong><span>分享管理权（原链接不变）</span></div>
          </div>

          ${sum.duplicateFiles.length ? `<div class="alert alert-warn" style="padding:9px 11px;font-size:12px"><div class="alert-head">${ic('alert','ic-sm')} 重名个人文件提示</div><div>接收人名下已存在同名文件：${sum.duplicateFiles.map(esc).join('、')}，系统按稳定文件 ID 区分保留，不覆盖。</div></div>` : ''}

          <ul class="confirm-impact-list">
            <li><b>所有会话统一转交（含管理会话，结论 #2）</b>：${recUser?.role!=='admin' && !d.transferAdminRole ? '接收人为普通业务员，接手后读取管理会话内容与使用工具仍按其当前有效权限受控检查。' : '接收人按接手后有效权限查看与复用。'}</li>
            <li><b>个人文件 AI 开关保持原值（结论 #3）</b>：已关闭的绝不因交接自动开启，接收人接手后可随时关闭。</li>
            <li><b>不转交敏感凭据</b>：登录密码、API 密钥与登录会话<b>不转交</b>；原有效分享不会触发原账号失权误撤销。</li>
          </ul>

          ${srcUser.role === 'admin' ? `<label style="display:flex;align-items:center;gap:8px;padding:10px 12px;border-radius:10px;background:var(--as-warn-bg);border:1px solid var(--as-warn-bd);color:var(--as-warn-ink);font-size:12.5px;cursor:pointer">
            <input type="checkbox" ${d.transferAdminRole?'checked':''} onchange="UI.modalData.transferAdminRole=this.checked;UI.modalData.err='';render()">
            <span><b>同时转交平台管理员身份</b>（接收人升级为平台管理员，原账号降为普通账号${d.mustTransferAdmin?' · 必选，至少保留 1 名启用管理员':''}）</span>
          </label>` : ''}

          <label style="display:flex;align-items:center;gap:8px;font-size:12px;color:var(--muted-foreground);cursor:pointer">
            <input type="checkbox" data-handover-sim-fail ${d.simulateFail?'checked':''} onchange="UI.modalData.simulateFail=this.checked;render()">
            <span>演示选项：模拟交接中途发生数据库异常（验证整体回退、零部分转交与同幂等键重试）</span>
          </label>

          ${d.err && d.phase !== 'failed' ? `<div class="alert alert-danger" style="padding:8px 10px;font-size:12px">${esc(d.err)}</div>` : ''}
        `}
      </div>
      <div class="modal-foot">
        ${d.phase === 'done'
          ? `<button class="btn btn-primary" onclick="UI.modal=null;render()">完成并返回列表</button>`
          : `<button class="btn" onclick="UI.modal=null;render()">取消</button>
             <button class="btn btn-primary" data-confirm-handover-btn onclick="executeAssetHandover()">${d.phase==='failed'?'使用同一幂等键重试交接':'一次确认 · 执行交接并停用原账号'}</button>`}
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModule('09', '资产交接');
