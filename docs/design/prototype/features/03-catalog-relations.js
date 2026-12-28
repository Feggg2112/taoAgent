/* ==========================================================================
   功能模块 03：数据目录与关系 (03-catalog-relations.js)
   覆盖：业务端只读表结构展开与授权全局关系图、管理端三栏配置台、单表/全局关系图、双开关开放范围与维护治理。
   对应文档：design/features/03-数据目录与关系.md
   ========================================================================== */

/* ==========================================================================
   ADMIN CONFIG & CONNECT WIZARD ACTIONS
   ========================================================================== */
function openAdminConfig(sourceId, initialTab = 'structure') {
  const src = findSourceStrict(sourceId); if (!src) return;
  S.role = 'admin';
  UI.configDraft = JSON.parse(JSON.stringify(src));
  UI.configTab = initialTab;
  UI.configRelScope = 'single';
  UI.configTableIdx = 0; UI.configFieldIdx = 0; UI.configEdgeIdx = 0;
  UI.configOpenTables = new Set([0, 1]); UI.configQuery = '';
  UI.screen = 'config'; UI.popover = null;
  render();
}

function toggleDraftGrant(userId, on) {
  const d = UI.configDraft; if (!d) return;
  d.grants = (d.grants || []).filter(id => id !== userId);
  if (on) d.grants.push(userId);
  d.userBiz = d.grants.includes(DEMO_USER.id);
  render();
}

function toggleDraftFieldBiz(ti, fi, checked) {
  const d = UI.configDraft; if (!d) return;
  const f = d.tables?.[ti]?.fields?.[fi]; if (!f || f.locked) return;
  f.open = checked;
  if (!checked) f.aiOpen = false; // 允许 AI 使用必须以业务可见为前提（J-15）
  if (f.toggle) d[f.toggle] = checked;
  render();
}

function toggleDraftFieldAi(ti, fi, checked) {
  const d = UI.configDraft; if (!d) return;
  const f = d.tables?.[ti]?.fields?.[fi]; if (!f || f.locked || !f.open) return;
  f.aiOpen = checked;
  render();
}

function syncDraftAiToBiz() {
  const d = UI.configDraft; if (!d) return;
  (d.tables || []).forEach(t => (t.fields || []).forEach(f => {
    if (!f.locked) f.aiOpen = !!f.open;
  }));
  d.aiAllowed = sourceHasAiSchema(d);
  toast('已一键同步：允许 AI 使用范围已对齐当前业务可见范围（不含明细与汇总外发）');
  render();
}

function confirmDraftBusinessKey(ti) {
  const d = UI.configDraft; if (!d) return;
  const t = d.tables?.[ti]; if (!t || !t.businessKey) return;
  t.businessKey.status = '已确认';
  toast(`已确认表「${t.name}」的业务标识：${t.businessKey.cols.join(' + ')}`);
  render();
}

function requestSaveAdminConfig() {
  const draft = UI.configDraft; if (!draft) return;
  const orig = findSourceStrict(draft.id);
  const origGrants = orig ? (orig.grants || (orig.userBiz ? [DEMO_USER.id] : [])) : [];
  const nextGrants = draft.grants || (draft.userBiz ? [DEMO_USER.id] : []);
  const revokedUsers = origGrants.filter(uid => !nextGrants.includes(uid));
  const impactedShares = S.shares.filter(sh => {
    if (sh.sourceId !== draft.id) return false;
    const b = findBoardStrict(sh.boardId);
    if (!b || !revokedUsers.includes(ownerOf(b))) return false;
    const st = getShareRuntimeState(sh);
    return st.status === 'active' || st.status === 'paused';
  });
  const aiFields = [];
  (draft.tables || []).forEach(t => (t.fields || []).forEach(f => {
    if (!f.locked && f.open && f.aiOpen) aiFields.push(`${t.enName || t.name}.${f.enName || f.name}`);
  }));
  if (revokedUsers.length > 0 || aiFields.length > 0) {
    UI.modal = 'confirmAdminSave';
    UI.modalData = { revokedUsers, impactedSharesCount: impactedShares.length, aiFields };
    render();
    return;
  }
  saveAdminConfig();
}

function saveAdminConfig() {
  const draft = UI.configDraft; if (!draft) return;
  const orig = findSourceStrict(draft.id);
  const origGrants = orig ? (orig.grants || (orig.userBiz ? [DEMO_USER.id] : [])) : [];
  const nextGrants = draft.grants || (draft.userBiz ? [DEMO_USER.id] : []);
  const revokedUsers = origGrants.filter(uid => !nextGrants.includes(uid));

  draft.grants = nextGrants;
  draft.userBiz = nextGrants.includes(DEMO_USER.id);
  draft.allow = nextGrants.length > 0;
  draft.aiAllowed = sourceHasAiSchema(draft);
  if (draft.relStatus === '已确认') draft.okVer[draft.fileVer] = true;

  // 收回授权的同一事务里，把该用户名下依赖该来源的分享永久失效（D-26 / J-7 / J-19）
  let endedCount = 0;
  if (revokedUsers.length) {
    S.shares.forEach(sh => {
      if (sh.sourceId !== draft.id) return;
      const b = findBoardStrict(sh.boardId);
      if (b && revokedUsers.includes(ownerOf(b)) && !sh.permanentEnded) {
        sh.permanentEnded = true;
        sh.endedReason = 'auth_revoked';
        endedCount++;
      }
    });
    if (endedCount > 0) {
      addAuditRecord('收回数据源授权', draft.name, '成功', `收回 ${revokedUsers.length} 名账号授权，关联 ${endedCount} 条分享链接已永久失效（重新授权不恢复）`);
    }
  }

  const idx = S.sources.findIndex(x => x.id === draft.id);
  if (idx >= 0) S.sources[idx] = draft; else S.sources.push(draft);
  S.boards.forEach(b => {
    if (b.sourceId === draft.id && b.step === '等待' && draft.relStatus === '已拒绝') {
      b.step = '结束';
      b.messages.push({ role:'ai', card:'rel_rejected', text:'管理员已明确拒绝「订单 ↔ 退款」关系，本等待任务已终止（仅留草稿）。' });
    }
  });
  UI.configDraft = null; UI.modal = null; UI.modalData = null; UI.screen = 'admin';
  toast(endedCount ? `已保存配置「${draft.name}」，${endedCount} 条受影响分享已永久失效` : `已保存数据源配置「${draft.name}」`);
  render();
}


/* ==========================================================================
   MAINTENANCE, ARCHIVE/RESTORE, PERSONAL FILES, USER & ASSET HANDOVER ACTIONS
   ========================================================================== */
function openConfirmMaintenance(sourceId) {
  const src = findSourceStrict(sourceId); if (!src) return;
  const affectedBoards = S.boards.filter(b => b.sourceId === sourceId && !b.archived).length;
  const affectedShares = S.shares.filter(sh => sh.sourceId === sourceId && ['active','paused'].includes(getShareRuntimeState(sh).status)).length;
  UI.modal = 'confirmMaintenance';
  UI.modalData = { sourceId, nextState: !src.maintenance, affectedBoards, affectedShares };
  render();
}
function confirmToggleMaintenance() {
  const d = UI.modalData; if (!d) return;
  const src = findSourceStrict(d.sourceId); if (!src) return;
  src.maintenance = d.nextState;
  addAuditRecord(src.maintenance ? '开启来源维护' : '结束来源维护', src.name, '成功', src.maintenance ? `临时暂停 ${d.affectedBoards} 个看板与 ${d.affectedShares} 条有效分享访问` : '恢复服务，未过期且原授权持续有效的分享自动恢复');
  UI.modal = null; UI.modalData = null;
  toast(src.maintenance ? `「${src.name}」已进入维护模式，相关分享已临时暂停` : `「${src.name}」已结束维护，原有效分享已自动恢复`);
  render();
}


function getSourceRelations(src) {
  if (!src || !Array.isArray(src.tables) || src.tables.length < 2) return [];
  const rels = [];
  const hasOrders = src.tables.some(t => t.name === '订单');
  const hasRefunds = src.tables.some(t => t.name === '退款');
  const hasCustomers = src.tables.some(t => t.name === '客户档案');
  if (src.type === 'mysql' && hasCustomers && hasOrders) {
    rels.push({
      id: 'rel_cust_order',
      edgeIdx: 1,
      fromTable: '客户档案', fromField: '客户编号',
      toTable: '订单', toField: '客户编号',
      card: '1 : N',
      origin: '数据库声明',
      status: src.customerRel || '待确认',
      bad: false
    });
  }
  if (hasOrders && hasRefunds) {
    rels.push({
      id: 'rel_order_refund',
      edgeIdx: 0,
      fromTable: '订单', fromField: src.relBad ? '区域' : '订单号',
      toTable: '退款', toField: '订单号',
      card: '1 : N',
      origin: 'AI 推断',
      status: src.relStatus || '待确认',
      bad: !!src.relBad
    });
  }
  return rels;
}

function renderGlobalErGraph(src, { role = 'biz' } = {}) {
  const isAdmin = role === 'admin';
  const rawTables = isAdmin
    ? (src.tables || []).map(t => ({ ...t, displayFields: t.fields }))
    : openTablesOf(src).map(t => ({ ...t, displayFields: t.openFields }));

  const orderPriority = { '客户档案': 0, '订单': 1, '退款': 2, '门店目录': 3 };
  const tables = [...rawTables].sort((a, b) => (orderPriority[a.name] ?? 99) - (orderPriority[b.name] ?? 99));
  const tableMap = new Map(tables.map((t, idx) => [t.name, { t, idx }]));

  const allRels = getSourceRelations(src);
  const visibleRels = allRels.filter(r => {
    const a = tableMap.get(r.fromTable), b = tableMap.get(r.toTable);
    if (!a || !b) return false;
    if (!isAdmin) {
      if (r.status !== '已确认' || r.bad) return false;
      const hasA = a.t.displayFields.some(f => f.name === r.fromField);
      const hasB = b.t.displayFields.some(f => f.name === r.toField);
      if (!hasA || !hasB) return false;
    }
    return true;
  });

  if (!tables.length) {
    return `<div class="alert alert-info">当前数据源暂无可展示的表结构。</div>`;
  }

  const connectedSet = new Set(visibleRels.flatMap(r => [r.fromTable, r.toTable]));
  const connectedTables = tables.filter(t => connectedSet.has(t.name));
  const isolatedTables = tables.filter(t => !connectedSet.has(t.name));
  const isolatedCount = isolatedTables.length;
  const useTwoRows = connectedTables.length >= 2 && isolatedTables.length > 0 && tables.length >= 4;
  const compactAdmin = isAdmin && tables.length >= 3;
  const NODE_W = compactAdmin ? 152 : (tables.length >= 3 ? 186 : 228);
  const GAP = compactAdmin ? 44 : (tables.length >= 3 ? 64 : 108);
  const HEAD_H = 46;
  const ROW_H = 40;
  const ROW_GAP = 24;

  // 计算每张表的 (x, y) 坐标：连通表排主行，孤立表自动落在第二行对齐展示，零裁切！
  const posMap = new Map();
  let row1MaxH = 0;
  if (useTwoRows) {
    connectedTables.forEach((t, i) => {
      const h = HEAD_H + t.displayFields.length * ROW_H;
      row1MaxH = Math.max(row1MaxH, h);
      posMap.set(t.name, { t, x: i * (NODE_W + GAP), y: 0, idx: i });
    });
    isolatedTables.forEach((t, i) => {
      posMap.set(t.name, { t, x: i * (NODE_W + GAP), y: row1MaxH + ROW_GAP, idx: i });
    });
  } else {
    tables.forEach((t, i) => {
      const h = HEAD_H + t.displayFields.length * ROW_H;
      row1MaxH = Math.max(row1MaxH, h);
      posMap.set(t.name, { t, x: i * (NODE_W + GAP), y: 0, idx: i });
    });
  }

  const maxCols = useTwoRows ? Math.max(connectedTables.length, isolatedTables.length) : tables.length;
  const totalW = maxCols * NODE_W + Math.max(0, maxCols - 1) * GAP;
  let totalH = row1MaxH + 14;
  if (useTwoRows) {
    const row2MaxH = Math.max(...isolatedTables.map(t => HEAD_H + t.displayFields.length * ROW_H));
    totalH = row1MaxH + ROW_GAP + row2MaxH + 14;
  }
  const pillW = compactAdmin ? 40 : 48;
  const zoomPct = UI.erZoom || 100;
  const zoomScale = zoomPct / 100;

  // 收集每个字段的高亮态
  const fieldHl = new Map();
  const edgePaths = visibleRels.map(r => {
    const a = posMap.get(r.fromTable), b = posMap.get(r.toTable);
    const left = a.x <= b.x ? { ...a, field: r.fromField, card: '1' } : { ...b, field: r.toField, card: 'N' };
    const right = a.x <= b.x ? { ...b, field: r.toField, card: 'N' } : { ...a, field: r.fromField, card: '1' };
    const fIdxL = Math.max(0, left.t.displayFields.findIndex(f => f.name === left.field));
    const fIdxR = Math.max(0, right.t.displayFields.findIndex(f => f.name === right.field));
    const x1 = left.x + NODE_W;
    const y1 = left.y + HEAD_H + fIdxL * ROW_H + ROW_H / 2;
    const x2 = right.x;
    const y2 = right.y + HEAD_H + fIdxR * ROW_H + ROW_H / 2;
    const dx = Math.max(22, (x2 - x1) * 0.48);
    const isErr = r.bad || r.status === '已拒绝';
    const isOk = !r.bad && r.status === '已确认';
    const stroke = isErr ? 'var(--destructive)' : isOk ? 'var(--success)' : 'var(--primary)';
    const dash = isOk ? '0' : '6 4';
    const hlCls = isErr ? 'hl-err' : isOk ? 'hl-ok' : 'hl-warn';
    fieldHl.set(`${r.fromTable}.${r.fromField}`, hlCls);
    fieldHl.set(`${r.toTable}.${r.toField}`, hlCls);
    const mx = (x1 + x2) / 2;
    const my = (y1 + y2) / 2;
    const pillText = r.bad ? '冲突' : (isAdmin ? r.status : '已确认');
    const pillBg = isErr ? 'var(--as-danger-bg)' : isOk ? 'var(--as-ok-bg)' : 'var(--accent)';
    const pillInk = isErr ? 'var(--as-danger-ink)' : isOk ? 'var(--as-ok-ink)' : 'var(--primary)';
    const pillBd = isErr ? 'var(--as-danger-bd)' : isOk ? 'var(--as-ok-bd)' : 'var(--primary)';
    const labelY1 = y1 <= y2 ? y1 - 7 : y1 + 13;
    const labelY2 = y2 >= y1 ? y2 + 13 : y2 - 7;
    return { r, x1, y1, x2, y2, dx, mx, my, labelY1, labelY2, stroke, dash, pillText, pillBg, pillInk, pillBd, cardL: left.card, cardR: right.card };
  });

  return `
    <div class="er-legend" style="margin-bottom:10px">
      ${isAdmin ? `
        <span class="er-legend-item"><i class="er-legend-line"></i> 已确认关联</span>
        <span class="er-legend-item"><i class="er-legend-line warn"></i> 待确认候选</span>
        <span class="er-legend-item"><i class="er-legend-line err"></i> 已拒绝 / 键冲突</span>
      ` : ''}
      <span>共 ${tables.length} 张表${isolatedCount ? `（含 ${isolatedCount} 张孤立表）` : ''} · ${visibleRels.length} 条${isAdmin ? '' : '已确认'}关联</span>
      <span class="er-zoom-bar" style="margin-left:auto">
        <button type="button" class="btn-ghost btn-icon-sm" style="width:22px;height:22px" onclick="UI.erZoom=Math.max(75,(UI.erZoom||100)-15);render()" title="缩小">${ic('zoomOut','ic-sm')}</button>
        <span style="min-width:34px;text-align:center;font-family:var(--font-mono)">${zoomPct}%</span>
        <button type="button" class="btn-ghost btn-icon-sm" style="width:22px;height:22px" onclick="UI.erZoom=Math.min(125,(UI.erZoom||100)+15);render()" title="放大">${ic('zoomIn','ic-sm')}</button>
      </span>
    </div>
    <div class="global-er-canvas" data-global-er="${role}">
      <div class="global-er-stage" style="width:${Math.round(totalW*zoomScale)}px;height:${Math.round(totalH*zoomScale)}px">
        <div style="position:relative;width:${totalW}px;height:${totalH}px;transform:scale(${zoomScale});transform-origin:0 0">
        ${tables.map(t => {
          const pos = posMap.get(t.name);
          const tEn = tblEn(t);
          const isIsolated = !connectedSet.has(t.name);
          return `<div class="global-er-node" data-er-table="${esc(t.name)}" style="left:${pos.x}px;top:${pos.y}px;width:${NODE_W}px">
            <div class="global-er-node-head" style="${compactAdmin?'padding:4px 8px':''}">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:5px">
                <span style="display:inline-flex;align-items:center;gap:4px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:${compactAdmin?'12px':'13px'};font-weight:700">${ic('sheet','ic-sm')} ${esc(tEn || t.name)}</span>
                <span class="badge ${isIsolated?'badge-info':''}" style="font-size:10px;padding:1px 5px;flex-shrink:0">${isIsolated?'孤立表':t.displayFields.length+(compactAdmin?'':' 列')}</span>
              </div>
              <div style="font-size:10.5px;color:var(--muted-foreground);font-weight:500;padding-left:18px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(t.name)}</div>
            </div>
            ${t.displayFields.map(f => {
              const hl = fieldHl.get(`${t.name}.${f.name}`) || '';
              const shortType = compactAdmin ? f.type.replace('DECIMAL','DEC').replace('DATETIME','DT').replace('VARCHAR','STR') : f.type;
              const fEn = fldEn(f);
              return `<div class="global-er-row ${hl} ${f.locked?'locked':''}" data-er-field="${esc(t.name)}.${esc(f.name)}" style="${compactAdmin?'padding:3px 8px':''}">
                <div style="display:flex;align-items:center;justify-content:space-between;gap:5px;line-height:1.25">
                  <span style="font-family:var(--font-mono);font-size:${compactAdmin?'11px':'11.5px'};overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(fEn || f.name)}</span>
                  <small style="font-family:var(--font-mono);font-size:${compactAdmin?'9.5px':'10px'};opacity:.78;flex-shrink:0">${f.locked?'🔒':f.key&&src.type!=='excel'?f.key+'·':''}${shortType}</small>
                </div>
                <div style="font-size:10.5px;opacity:.75;line-height:1.15;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(f.name)}</div>
              </div>`;
            }).join('')}
          </div>`;
        }).join('')}

        <svg class="global-er-svg" width="${totalW}" height="${totalH}">
          ${edgePaths.map(ep => `
            <g class="${isAdmin?'er-edge-hit':''}" data-er-edge="${esc(ep.r.id)}" ${isAdmin ? `onclick="UI.configRelScope='single';UI.configEdgeIdx=${ep.r.edgeIdx};render()"` : ''}>
              <path d="M${ep.x1} ${ep.y1} C${ep.x1 + ep.dx} ${ep.y1}, ${ep.x2 - ep.dx} ${ep.y2}, ${ep.x2} ${ep.y2}" fill="none" stroke="${ep.stroke}" stroke-width="2.2" stroke-dasharray="${ep.dash}"/>
              <circle cx="${ep.x1 + 2}" cy="${ep.y1}" r="3.4" fill="${ep.stroke}"/>
              <circle cx="${ep.x2 - 2}" cy="${ep.y2}" r="3.4" fill="${ep.stroke}"/>
              <text x="${ep.x1 + 7}" y="${ep.labelY1}" fill="${ep.stroke}" font-size="10.5" font-weight="700">${ep.cardL}</text>
              <text x="${ep.x2 - 14}" y="${ep.labelY2}" fill="${ep.stroke}" font-size="10.5" font-weight="700">${ep.cardR}</text>
              <g transform="translate(${ep.mx}, ${ep.my})">
                <rect x="${-pillW/2}" y="-9.5" width="${pillW}" height="19" rx="9.5" fill="${ep.pillBg}" stroke="${ep.pillBd}" stroke-width="1"/>
                <text x="0" y="3.5" text-anchor="middle" fill="${ep.pillInk}" font-size="${compactAdmin?'9.5':'10'}" font-weight="700">${ep.pillText}</text>
              </g>
            </g>
          `).join('')}
        </svg>
        </div>
      </div>
    </div>
    ${!visibleRels.length ? (isAdmin
      ? `<div class="alert alert-info" style="margin-top:12px;font-size:12.5px">当前数据源暂未检测到跨表关联关系。</div>`
      : `<div style="margin-top:12px;font-size:12.5px;color:var(--muted-foreground)">暂无已确认的表关联关系。</div>`
    ) : `
      <div style="margin-top:12px;display:flex;flex-direction:column;gap:7px">
        ${visibleRels.map(r => {
          const ftEn = DEFAULT_TABLE_EN[r.fromTable] || '', ffEn = DEFAULT_FIELD_EN[r.fromField] || '';
          const ttEn = DEFAULT_TABLE_EN[r.toTable] || '', tfEn = DEFAULT_FIELD_EN[r.toField] || '';
          return `<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:9px 12px;border:1px solid var(--border);border-radius:10px;background:var(--card);font-size:12.5px;flex-wrap:wrap">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            ${isAdmin ? `<span class="badge ${r.origin==='数据库声明'?'badge-ok':'badge-primary'}">${esc(r.origin)}</span>` : ''}
            <strong>${esc(r.fromTable)}.${esc(r.fromField)} → ${esc(r.toTable)}.${esc(r.toField)}</strong>
            ${ftEn && ffEn && ttEn && tfEn ? `<code class="en-code">${esc(ftEn)}.${esc(ffEn)} → ${esc(ttEn)}.${esc(tfEn)}</code>` : ''}
            <span class="badge">${r.card}</span>
            ${isAdmin ? `<span class="badge ${r.bad||r.status==='已拒绝'?'badge-danger':r.status==='已确认'?'badge-ok':'badge-warn'}">${r.bad?'键类型冲突':'管理员 · '+r.status}</span>` : ''}
          </div>
          ${isAdmin ? `<button class="btn btn-xs btn-soft" onclick="UI.configRelScope='single';UI.configEdgeIdx=${r.edgeIdx};render()">单表关系编辑 →</button>` : ''}
        </div>`;
        }).join('')}
      </div>
    `}
  `;
}

function selectBizCatalogSource(sourceId) {
  UI.selectedSourceId = sourceId;
  UI.catalogOpenTables = new Set([0]);
  UI.catalogTreeQuery = '';
  render();
}

function toggleBizCatalogTable(idx) {
  if (!(UI.catalogOpenTables instanceof Set)) UI.catalogOpenTables = new Set([0]);
  if (UI.catalogOpenTables.has(idx)) UI.catalogOpenTables.delete(idx);
  else UI.catalogOpenTables.add(idx);
  render();
}

function toggleAllBizCatalogTables(total) {
  if (!(UI.catalogOpenTables instanceof Set)) UI.catalogOpenTables = new Set([0]);
  if (UI.catalogOpenTables.size >= total) UI.catalogOpenTables = new Set();
  else UI.catalogOpenTables = new Set(Array.from({ length: total }, (_, i) => i));
  render();
}

function renderCatalog() {
  const allowed = allowedSources();
  let cur = allowed.find(s => s.id === UI.selectedSourceId) || allowed[0] || null;
  if (cur) UI.selectedSourceId = cur.id;
  if (!(UI.catalogOpenTables instanceof Set)) UI.catalogOpenTables = new Set([0]);
  const tbls = cur ? openTablesOf(cur) : [];
  const totalFields = tbls.reduce((sum, t) => sum + t.openFields.length, 0);
  const q = (UI.catalogTreeQuery || '').trim().toLowerCase();
  const visibleTbls = tbls.map((t, idx) => {
    const tEn = tblEn(t);
    const matchTbl = !q || t.name.toLowerCase().includes(q) || tEn.toLowerCase().includes(q);
    const fields = matchTbl ? t.openFields : t.openFields.filter(f => f.name.toLowerCase().includes(q) || fldEn(f).toLowerCase().includes(q) || (f.comment || '').toLowerCase().includes(q));
    return { t, idx, fields, visible: matchTbl || fields.length > 0 };
  }).filter(item => item.visible);
  const allExpanded = tbls.length > 0 && UI.catalogOpenTables.size >= tbls.length;
  const isErTab = UI.catalogViewTab === 'er';
  const confirmedRelCount = cur ? getSourceRelations(cur).filter(r => {
    if (r.status !== '已确认' || r.bad) return false;
    const tA = tbls.find(t => t.name === r.fromTable);
    const tB = tbls.find(t => t.name === r.toTable);
    return !!(tA && tB && tA.openFields.some(f => f.name === r.fromField) && tB.openFields.some(f => f.name === r.toField));
  }).length : 0;

  return `<div class="page-view anim-view">
    <div class="page-head">
      <div><h1>数据源</h1></div>
      <div style="display:flex;gap:8px;align-items:center">
        <button class="btn" onclick="UI.screen='personal_files';render()">${ic('folder','ic-sm')} 管理个人文件</button>
        ${cur ? `<button class="btn btn-primary" ${cur.maintenance?'disabled':''} onclick="UI.selectedSourceId='${cur.id}';UI.landingSourceId='${cur.id}';clickNewBoard()">${ic('sparkles','ic-sm')} 以此源新建看板</button>` : ''}
      </div>
    </div>
    ${!allowed.length ? `
      <div class="empty-state-box" style="flex:1" data-catalog-empty>
        <div class="empty-state-ico">${ic('db','ic-lg')}</div>
        <strong style="font-size:15px;color:var(--foreground)">暂无可用数据源</strong>
        <div style="font-size:13px;max-width:460px">新注册账号默认不包含平台数据源权限，请联系管理员在「数据源管理」按账号授权；你也可以直接上传个人 Excel / CSV 文件立即分析。</div>
        <div style="display:flex;gap:8px;margin-top:4px">
          <button class="btn btn-primary" onclick="UI.screen='personal_files';openPersonalUploadModal(null)">${ic('upload','ic-sm')} 上传个人文件</button>
          <button class="btn" onclick="clickNewBoard()">返回新建看板</button>
        </div>
      </div>
    ` : `
    <div class="catalog-split">
      <div class="panel-card scroll" style="padding:12px">
        <div class="prop-label" style="margin-bottom:8px"><span>平台授权数据源（${allowed.filter(s=>!s.ownerId).length}）</span></div>
        ${allowed.filter(s=>!s.ownerId).length ? allowed.filter(s=>!s.ownerId).map(s => `
          <button class="source-list-item ${s.id===cur?.id?'active':''}" onclick="selectBizCatalogSource('${s.id}')">
            <span class="source-icon ${s.type==='excel'?'excel':''}">${ic(s.type==='excel'?'sheet':'db')}</span>
            <div style="min-width:0;flex:1">
              <div style="font-weight:650;font-size:13.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.name)}</div>
              <div style="font-size:11.5px;color:var(--muted-foreground)">${esc(sourceTypeLabel(s))}${s.maintenance?' · 维护中':''}</div>
            </div>
          </button>
        `).join('') : `<div style="font-size:12px;color:var(--muted-foreground);padding:6px 4px 10px">暂无平台授权数据源</div>`}
        <div class="prop-label" style="margin:10px 0 8px"><span>我的个人文件（${allowed.filter(s=>!!s.ownerId).length}）</span></div>
        ${allowed.filter(s=>!!s.ownerId).length ? allowed.filter(s=>!!s.ownerId).map(s => `
          <button class="source-list-item ${s.id===cur?.id?'active':''}" onclick="selectBizCatalogSource('${s.id}')">
            <span class="source-icon excel">${ic('sheet')}</span>
            <div style="min-width:0;flex:1">
              <div style="font-weight:650;font-size:13.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.name)}</div>
              <div style="font-size:11.5px;color:var(--muted-foreground)">${esc(sourceTypeLabel(s))} · 个人文件</div>
            </div>
          </button>
        `).join('') : `<div style="font-size:12px;color:var(--muted-foreground);padding:4px">暂未上传个人文件</div>`}
      </div>

      <section class="schema-pane" data-biz-schema-pane>
        ${cur ? `
          <div class="schema-head">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0">
              <span class="source-icon ${cur.type==='excel'?'excel':''}" style="width:30px;height:30px;border-radius:8px">${ic(cur.type==='excel'?'sheet':'db','ic-sm')}</span>
              <h2 style="margin:0;font-size:16.5px;font-weight:720">${esc(cur.name)}</h2>
              <span class="badge">${esc(sourceTypeLabel(cur))}</span>
              ${cur.maintenance ? `<span class="badge badge-warn">${ic('wrench','ic-sm')} 来源维护中</span>` : ''}
              <div class="seg-tabs" style="margin-left:4px" data-biz-catalog-tabs>
                <button class="seg-tab ${!isErTab?'active':''}" data-biz-cat-tab="schema" onclick="UI.catalogViewTab='schema';render()">${ic('sheet','ic-sm')} 表结构</button>
                <button class="seg-tab ${isErTab?'active':''}" data-biz-cat-tab="er" onclick="UI.catalogViewTab='er';render()">${ic('link','ic-sm')} 全局关系图</button>
              </div>
            </div>
            ${!isErTab ? `<div style="display:flex;align-items:center;gap:8px">
              <div style="position:relative;width:190px">
                <span style="position:absolute;left:9px;top:7px;color:var(--muted-foreground)">${ic('search','ic-sm')}</span>
                <input class="input" data-focus-key="cat_schema_q" style="height:30px;padding-left:28px;font-size:12px" placeholder="搜索表或字段…" value="${esc(UI.catalogTreeQuery)}" oninput="UI.catalogTreeQuery=this.value;render()">
              </div>
              ${tbls.length ? `<button class="btn btn-xs" onclick="toggleAllBizCatalogTables(${tbls.length})">${allExpanded?'全部收起':'全部展开'}</button>` : ''}
            </div>` : ''}
          </div>
          ${cur.maintenance ? `<div style="padding:9px 18px;background:var(--as-warn-bg);border-bottom:1px solid var(--as-warn-bd);color:var(--as-warn-ink);font-size:12.5px;flex-shrink:0">${ic('wrench','ic-sm')} 该数据源当前处于管理员维护状态，相关看板与分享临时暂停取数，维护结束后自动恢复。</div>` : ''}

          ${!isErTab ? `
            <div class="schema-list scroll" data-biz-schema-list>
              ${visibleTbls.length ? visibleTbls.map(({ t, idx, fields }) => {
                const isOpen = !!q || UI.catalogOpenTables.has(idx);
                const tEn = tblEn(t);
                return `<div class="schema-table-group" data-schema-group="${esc(t.name)}">
                  <button class="schema-table-row ${isOpen?'open':''}" data-schema-table="${esc(t.name)}" aria-expanded="${isOpen?'true':'false'}" onclick="toggleBizCatalogTable(${idx})">
                    ${ic(isOpen?'chevronDown':'chevronRight','ic-sm')}
                    ${ic('sheet','ic-sm')}
                    <span class="schema-table-name" style="font-family:var(--font-mono)">${esc(tEn || t.name)}</span>
                    <span class="schema-table-meta">${esc(t.name)}</span>
                    <span class="schema-table-meta" style="margin-left:auto">${fields.length} 个字段</span>
                  </button>
                  ${isOpen ? `<div class="schema-fields-wrap" data-schema-fields="${esc(t.name)}">
                    <table class="schema-fields-table">
                      <thead>
                        <tr>
                          <th style="width:24%">真实字段名</th>
                          <th style="width:22%">中文释义</th>
                          <th style="width:16%">数据类型</th>
                          <th>字段说明</th>
                        </tr>
                      </thead>
                      <tbody>
                        ${fields.map(f => `<tr>
                          <td><code class="en-code" style="color:var(--foreground);font-weight:650">${esc(fldEn(f) || f.name)}</code>${f.key && cur.type!=='excel' ? `<span class="schema-field-key">${esc(f.key)}</span>` : ''}</td>
                          <td><strong>${esc(f.name)}</strong></td>
                          <td class="schema-field-type">${esc(f.type)}</td>
                          <td style="color:var(--muted-foreground)">${esc(f.comment || '—')}</td>
                        </tr>`).join('')}
                      </tbody>
                    </table>
                  </div>` : ''}
                </div>`;
              }).join('') : `<div style="padding:36px 20px;text-align:center;color:var(--muted-foreground);font-size:13px">${tbls.length ? '未找到匹配的表或字段' : '暂无可用表结构'}</div>`}
            </div>
          ` : `
            <div class="schema-list scroll" style="padding:16px 18px" data-biz-global-er-wrap>
              ${renderGlobalErGraph(cur, { role: 'biz' })}
            </div>
          `}
        ` : ''}
      </section>
    </div>`}
  </div>`;
}


function renderConfigWorkbench() {
  const d = UI.configDraft; if (!d) return renderAdminSources();
  const q = UI.configQuery.trim().toLowerCase();
  const tbl = d.tables[UI.configTableIdx] || d.tables[0];
  const fld = tbl.fields[UI.configFieldIdx] || tbl.fields[0];
  const waitingForThis = S.boards.find(b => b.sourceId === d.id && b.step === '等待');

  let midHtml = '';
  if (UI.configTab === 'structure') {
    const tEn = tblEn(tbl);
    const bk = tbl.businessKey || { cols:['order_id'], source:'系统推测', status:'待确认' };
    midHtml = `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:10px;flex-wrap:wrap">
        <div><h2 style="margin:0;font-size:17px;font-weight:730;display:inline-flex;align-items:center;gap:8px"><code style="font-family:var(--font-mono)">${esc(tEn || tbl.name)}</code> <span style="font-weight:500;color:var(--muted-foreground);font-size:14.5px">${esc(tbl.name)}</span> <span class="badge badge-primary">${tbl.fields.length} 列</span></h2>
        <p style="margin:3px 0 0;font-size:12.5px;color:var(--muted-foreground)">${esc(tbl.desc)}</p></div>
        <button class="btn btn-sm btn-soft" onclick="UI.configTab='relations';render()">查看关系图 →</button>
      </div>
      <div class="panel-card" style="margin-bottom:12px;padding:12px 14px;gap:8px">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:13px">
            ${ic('key','ic-sm')}
            <strong>业务标识识别（J-6）：</strong>
            <code class="en-code-pill">${esc((bk.cols||[]).join(' + '))}</code>
            <span class="badge ${bk.source==='数据库声明'?'badge-ok':'badge-primary'}">${esc(bk.source)}</span>
            <span class="badge ${bk.status==='待确认'?'badge-warn':'badge-ok'}">${esc(bk.status)}</span>
          </div>
          ${bk.status==='待确认' ? `<button class="btn btn-xs btn-primary" onclick="confirmDraftBusinessKey(${UI.configTableIdx})">${ic('check','ic-sm')} 确认业务标识（可局部先开放）</button>` : `<span style="font-size:11.5px;color:var(--as-ok-ink)">已可用于独立核对</span>`}
        </div>
        <div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;font-size:12px;padding-top:6px;border-top:1px solid var(--border)">
          <label style="color:var(--muted-foreground)">每行含义<input class="input" style="height:28px;font-size:12px;margin-top:3px" value="${esc(tbl.rowMeaning||'')}" placeholder="如：一行一笔订单" oninput="UI.configDraft.tables[${UI.configTableIdx}].rowMeaning=this.value"></label>
          <label style="color:var(--muted-foreground)">金额单位<input class="input" style="height:28px;font-size:12px;margin-top:3px" value="${esc(tbl.amountUnit||'')}" placeholder="如：人民币（元）" oninput="UI.configDraft.tables[${UI.configTableIdx}].amountUnit=this.value"></label>
          <label style="color:var(--muted-foreground)">时间口径<input class="input" style="height:28px;font-size:12px;margin-top:3px" value="${esc(tbl.timeMeaning||'')}" placeholder="如：业务月份 (Asia/Shanghai)" oninput="UI.configDraft.tables[${UI.configTableIdx}].timeMeaning=this.value"></label>
        </div>
      </div>
      <div class="table-wrap" data-admin-structure-table><table class="data-table">
        <thead><tr><th>真实字段名</th><th>中文释义</th><th>类型</th><th>键声明</th><th>业务注释</th><th>业务 / AI 开放</th></tr></thead>
        <tbody>${tbl.fields.map((f, j) => {
          const isOpen = !f.locked && (f.toggle ? d[f.toggle] : f.open);
          const isAi = isOpen && !!f.aiOpen;
          return `<tr style="cursor:pointer;${UI.configFieldIdx===j?'background:var(--accent)':''}" onclick="UI.configFieldIdx=${j};render()">
            <td><code class="en-code" style="color:var(--foreground);font-weight:650">${esc(fldEn(f) || f.name)}</code></td>
            <td style="font-weight:600;white-space:nowrap">${esc(f.name)}</td>
            <td><code style="font-family:var(--font-mono);font-size:11.5px">${f.type}</code></td>
            <td>${f.key && d.type!=='excel' ? `<span class="badge ${f.key==='FK'?'badge-ok':'badge-primary'}">${f.key}</span>` : '<span style="color:var(--muted-foreground)">—</span>'}</td>
            <td style="color:var(--muted-foreground)">${esc(f.comment)}</td>
            <td>${f.locked ? `<span class="badge badge-danger">${ic('lock','ic-sm')} 敏感锁定</span>` : `<span class="badge ${isOpen?'badge-ok':''}">${isOpen?'业务开':'业务关'}</span> <span class="badge ${isAi?'badge-primary':''}">${isAi?'AI 开':'AI 关'}</span>`}</td>
          </tr>`;
        }).join('')}</tbody>
      </table></div>`;
  } else if (UI.configTab === 'relations') {
    const isGlobal = UI.configRelScope === 'global';
    const isCust = UI.configEdgeIdx === 1 && d.type === 'mysql' && d.tables.length > 2;
    const hasTwoTables = d.tables.length >= 2;
    const scopeSwitchHtml = `<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:14px;flex-wrap:wrap">
      <div class="seg-tabs" data-admin-rel-scope>
        <button class="seg-tab ${!isGlobal?'active':''}" data-admin-rel-mode="single" onclick="UI.configRelScope='single';render()">${ic('link','ic-sm')} 单表关系</button>
        <button class="seg-tab ${isGlobal?'active':''}" data-admin-rel-mode="global" onclick="UI.configRelScope='global';render()">${ic('db','ic-sm')} 全局关系图</button>
      </div>
      <span style="font-size:12px;color:var(--muted-foreground)">${isGlobal ? `全库全局视图：展示「${esc(d.name)}」全部 ${d.tables.length} 张表及全部关系` : '单表关系视图：聚焦单条关联进行核验、纠偏与确认'}</span>
    </div>`;

    if (isGlobal) {
      midHtml = scopeSwitchHtml + renderGlobalErGraph(d, { role: 'admin' });
    } else if (!hasTwoTables) {
      midHtml = scopeSwitchHtml + `<div class="alert alert-info">当前数据源仅含单表「${esc(d.tables[0].name)}」，无需跨表关联关系。</div>`;
    } else {
      const bad = !isCust && d.relBad, status = isCust ? d.customerRel : d.relStatus;
      const leftTbl = isCust ? d.tables[2] : d.tables[0], rightTbl = isCust ? d.tables[0] : d.tables[1];
      const leftIdx = isCust ? 0 : (bad ? 1 : 0), rightIdx = isCust ? 4 : (d.type === 'excel' ? 0 : 1);
      const y1 = 62 + leftIdx * 42, y2 = 62 + rightIdx * 42;
      const strokeCol = bad || status === '已拒绝' ? 'var(--destructive)' : status === '已确认' ? 'var(--success)' : 'var(--primary)';
      const dash = status === '已确认' && !bad ? '0' : '6 4';
      midHtml = scopeSwitchHtml + `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:12px;flex-wrap:wrap">
          <div style="display:flex;gap:8px">
            <button class="btn btn-sm ${!isCust?'btn-soft':''}" onclick="UI.configEdgeIdx=0;render()">订单 → 退款</button>
            ${d.type==='mysql'&&d.tables.length>2?`<button class="btn btn-sm ${isCust?'btn-soft':''}" onclick="UI.configEdgeIdx=1;render()">客户档案 → 订单</button>`:''}
          </div>
          <div style="display:flex;align-items:center;gap:7px;flex-wrap:wrap">
            <span class="badge ${isCust?'badge-ok':'badge-primary'}">${isCust ? ic('db','ic-sm')+' 数据库声明（可查事实）' : ic('sparkles','ic-sm')+' AI 推断（候选）'}</span>
            <span class="badge ${status==='已确认'?'badge-ok':status==='已拒绝'?'badge-danger':'badge-warn'}">管理员 · ${status}</span>
            <span class="badge">一对多 1 : N</span>
          </div>
        </div>
        <div class="er-canvas"><div class="er-nodes">
          <div class="er-entity">
            <div class="er-entity-head"><span>${esc(leftTbl.name)} ${tblEn(leftTbl)?`<code class="en-code">${esc(tblEn(leftTbl))}</code>`:''}</span><span class="badge">1 端</span></div>
            ${leftTbl.fields.filter(f=>!f.locked).map((f, idx) => `<div class="er-row ${idx===leftIdx?(bad?'hl-err':'hl'):''}"><div style="min-width:0;line-height:1.2"><div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(f.name)}</div>${fldEn(f)?`<div style="font-family:var(--font-mono);font-size:10.5px;opacity:.72">${esc(fldEn(f))}</div>`:''}</div><small style="font-family:var(--font-mono);opacity:.75;flex-shrink:0">${f.key&&d.type!=='excel'?f.key+'·':''}${f.type}</small></div>`).join('')}
          </div>
          <svg width="116" height="270" style="overflow:visible">
            <path d="M0 ${y1} C58 ${y1}, 58 ${y2}, 116 ${y2}" fill="none" stroke="${strokeCol}" stroke-width="2.4" stroke-dasharray="${dash}"/>
            <circle cx="4" cy="${y1}" r="4" fill="${strokeCol}"/><circle cx="112" cy="${y2}" r="4" fill="${strokeCol}"/>
            <text x="14" y="${y1 - 8}" fill="${strokeCol}" font-size="12" font-weight="700">1</text>
            <text x="92" y="${y2 - 8}" fill="${strokeCol}" font-size="12" font-weight="700">N</text>
          </svg>
          <div class="er-entity">
            <div class="er-entity-head"><span>${esc(rightTbl.name)} ${tblEn(rightTbl)?`<code class="en-code">${esc(tblEn(rightTbl))}</code>`:''}</span><span class="badge">N 端</span></div>
            ${rightTbl.fields.filter(f=>!f.locked).map((f, idx) => `<div class="er-row ${idx===rightIdx?(bad?'hl-err':'hl'):''}"><div style="min-width:0;line-height:1.2"><div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(f.name)}</div>${fldEn(f)?`<div style="font-family:var(--font-mono);font-size:10.5px;opacity:.72">${esc(fldEn(f))}</div>`:''}</div><small style="font-family:var(--font-mono);opacity:.75;flex-shrink:0">${f.key&&d.type!=='excel'?f.key+'·':''}${f.type}</small></div>`).join('')}
          </div>
        </div></div>
        <div class="panel-card" style="margin-top:14px;gap:12px">
          ${isCust ? `<div style="font-size:13px;color:var(--muted-foreground)">订单.客户编号声明引用客户档案主键。即使存在外键声明，业务助手也只能使用经管理员人工确认的关系。</div>` : `
            <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
              <span style="font-size:13px;font-weight:620">关联键纠正：</span>
              <select class="select" style="width:150px" onchange="handleAdminChat(this.value==='区域'?'改用区域':'纠正为订单号')">
                <option value="订单号" ${!bad?'selected':''}>订单.订单号 (INT)</option>
                <option value="区域" ${bad?'selected':''}>订单.区域 (TEXT)</option>
              </select>
              <span>→</span><span class="badge badge-primary">退款.订单号 (INT)</span>
            </div>
            ${bad ? `<div class="alert alert-danger"><div class="alert-head">${ic('alert','ic-sm')} 字段类型不匹配</div><div>订单.区域（TEXT）与 退款.订单号（INT）不匹配，请改回订单号。</div></div>` : ''}
          `}
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding-top:6px;border-top:1px solid var(--border)">
            <button class="btn btn-primary" ${bad?'disabled':''} onclick="adminDecideRel(${isCust},'已确认')">${ic('check','ic-sm')} 确认关系有效</button>
            <button class="btn" onclick="adminDecideRel(${isCust},'待确认')">暂不确认</button>
            <button class="btn btn-danger" onclick="adminDecideRel(${isCust},'已拒绝')">明确拒绝候选</button>
            ${waitingForThis && d.relStatus==='已确认' ? `<button class="btn btn-ok" style="margin-left:auto" onclick="saveAndReturnToBiz('${waitingForThis.id}')">保存并回到业务任务恢复 →</button>` : ''}
          </div>
        </div>`;
    }
  } else {
    const bizUsers = S.users.filter(u => u.role !== 'admin');
    const grantsArr = Array.isArray(d.grants) ? d.grants : (d.userBiz ? [DEMO_USER.id] : []);
    midHtml = `<div style="display:flex;flex-direction:column;gap:12px" data-admin-scope-panel>
      <div class="panel-card" style="gap:10px">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
          <strong style="font-size:14px">平台账号授权名单（按账号授权 · 收回立即失效关联分享）</strong>
          <span class="badge">已授权 ${grantsArr.length} 人</span>
        </div>
        <div style="display:flex;flex-direction:column;gap:7px">
          ${bizUsers.map(u => {
            const checked = grantsArr.includes(u.id);
            const activeSh = S.shares.filter(sh => sh.sourceId === d.id && ownerOf(findBoardStrict(sh.boardId)) === u.id && ['active','paused'].includes(getShareRuntimeState(sh).status)).length;
            return `<label style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 10px;border-radius:9px;background:var(--secondary);font-size:12.5px;cursor:pointer">
              <span style="display:inline-flex;align-items:center;gap:8px">
                <input type="checkbox" data-grant-user="${u.id}" ${checked?'checked':''} onchange="toggleDraftGrant('${u.id}',this.checked)">
                <b>${esc(u.name)}</b> <code class="en-code">${esc(u.account)}</code>
                ${u.status==='disabled' ? `<span class="badge badge-danger" style="font-size:10.5px;padding:0 6px">已停用</span>` : ''}
              </span>
              <span style="font-size:11.5px;color:var(--muted-foreground)">${activeSh ? `名下 ${activeSh} 条有效分享（撤权即永久失效）` : '无有效分享'}</span>
            </label>`;
          }).join('')}
        </div>
      </div>

      <div class="panel-card" style="gap:10px">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
          <div>
            <strong style="font-size:14px">双开关字段治理：业务可见 vs 允许 AI 使用（J-15）</strong>
            <div style="font-size:11.5px;color:var(--muted-foreground)">新建平台来源默认均关闭；允许 AI 使用以业务可见为前提，不含明细与汇总外发权。</div>
          </div>
          <button type="button" class="btn btn-xs btn-soft" data-sync-ai-btn onclick="syncDraftAiToBiz()">${ic('refresh','ic-sm')} 一键同步 AI = 业务可见</button>
        </div>
        <div style="border:1px solid var(--border);border-radius:10px;overflow:hidden;background:var(--card)">
          ${(d.tables || []).map((t, ti) => `
            <div style="padding:7px 11px;background:var(--as-table-head);border-bottom:1px solid var(--border);font-size:12px;font-weight:700;display:flex;align-items:center;justify-content:space-between">
              <span>${esc(tblEn(t) || t.name)} · ${esc(t.name)}</span>
              <span style="display:inline-flex;gap:28px;font-weight:600;color:var(--muted-foreground)"><span>业务可见</span><span>允许 AI 使用</span></span>
            </div>
            ${t.fields.map((f, fi) => `<div class="dual-sw-row">
              <div style="display:flex;align-items:center;gap:7px;min-width:0">
                <code class="en-code" style="color:var(--foreground)">${esc(fldEn(f) || f.name)}</code>
                <span>${esc(f.name)}</span>
                ${f.locked ? `<span class="badge badge-danger" style="font-size:10px;padding:0 6px">敏感锁定</span>` : ''}
              </div>
              <div style="display:inline-flex;align-items:center;gap:42px;flex-shrink:0">
                <input type="checkbox" ${f.locked?'disabled':''} ${!f.locked && f.open ? 'checked' : ''} onchange="toggleDraftFieldBiz(${ti},${fi},this.checked)" aria-label="${esc(f.name)} 业务可见">
                <input type="checkbox" ${f.locked || !f.open ? 'disabled' : ''} ${!f.locked && f.open && f.aiOpen ? 'checked' : ''} onchange="toggleDraftFieldAi(${ti},${fi},this.checked)" aria-label="${esc(f.name)} 允许 AI 使用">
              </div>
            </div>`).join('')}
          `).join('')}
        </div>
      </div>

      <div class="panel-card" style="gap:10px">
        <strong style="font-size:14px">明细、采样、汇总外发与来源并发治理（J-5 / J-14 / J-25）</strong>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;font-size:12.5px">
          <label style="display:flex;align-items:center;gap:8px;cursor:pointer;padding:8px 10px;border-radius:9px;background:var(--secondary)"><input type="checkbox" ${d.detailOpen?'checked':''} onchange="UI.configDraft.detailOpen=this.checked;render()"> 允许订单明细展示与下钻</label>
          <label style="display:flex;align-items:center;gap:8px;cursor:pointer;padding:8px 10px;border-radius:9px;background:var(--secondary)"><input type="checkbox" ${d.sampleOpen?'checked':''} onchange="UI.configDraft.sampleOpen=this.checked;render()"> 允许管理员本地少量采样（绝不外发）</label>
          <label style="display:flex;align-items:center;gap:8px;cursor:pointer;padding:8px 10px;border-radius:9px;background:var(--as-warn-bg);color:var(--as-warn-ink);grid-column:1/-1">
            <input type="checkbox" ${d.summaryOutOpen?'checked':''} onchange="UI.configDraft.summaryOutOpen=this.checked;render()">
            <span><b>允许向外部模型外发汇总结果（默认关闭）</b> · 原始记录与明细任何时候均严禁外发</span>
          </label>
        </div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding-top:6px;border-top:1px solid var(--border);font-size:12.5px">
          <label style="display:inline-flex;align-items:center;gap:8px">
            <b>逐来源并发上限</b>
            <input type="number" class="input" style="width:74px;height:28px;text-align:center" min="1" max="20" value="${d.concurrencyLimit || 4}" oninput="UI.configDraft.concurrencyLimit=Math.max(1,Math.min(20,+this.value||4))">
            <span style="color:var(--muted-foreground)">超额自动排队</span>
          </label>
          <label style="display:inline-flex;align-items:center;gap:8px;cursor:pointer">
            <input type="checkbox" ${d.maintenance?'checked':''} onchange="UI.configDraft.maintenance=this.checked;render()">
            <span>临时维护模式（暂停看板与分享取数）</span>
          </label>
        </div>
      </div>
    </div>`;
  }

  const aiAuthorized = sourceHasAiSchema(d);
  const fldAiOk = aiAuthorized && !fld.locked && fld.open && fld.aiOpen;

  return `<div class="config-shell anim-view">
    <div class="config-bar">
      <button class="btn btn-sm btn-ghost" onclick="UI.configDraft=null;UI.screen='admin';render()">${ic('arrowLeft','ic-sm')} 返回列表</button>
      <span class="topbar-sep"></span>
      <strong style="font-size:15px">${esc(d.name)}</strong>
      <span class="badge badge-primary">${esc(sourceTypeLabel(d))}</span>
      ${d.maintenance ? `<span class="badge badge-warn">${ic('wrench','ic-sm')} 维护中</span>` : `<span class="badge badge-warn">${ic('shield','ic-sm')} 管理配置态</span>`}
      <div style="margin-left:auto;display:flex;gap:8px">
        <button class="btn btn-sm" onclick="UI.configDraft=null;UI.screen='admin';render()">取消</button>
        <button class="btn btn-sm btn-primary" data-save-admin-config onclick="requestSaveAdminConfig()">${ic('check','ic-sm')} 保存并生效</button>
      </div>
    </div>
    <div class="config-grid">
      <section class="config-col">
        <div class="config-col-head"><strong style="font-size:13.5px;display:inline-flex;align-items:center;gap:6px">${ic(d.type==='excel'?'sheet':'db','ic-sm')} ${d.type==='excel'?'工作表对象':'数据库对象'}</strong><span class="badge">共 ${d.tables.length} 张</span></div>
        <div style="padding:10px 12px 6px"><input class="input" style="height:31px;font-size:12.5px" placeholder="搜索表或字段…" value="${esc(UI.configQuery)}" oninput="UI.configQuery=this.value;render()"></div>
        <div class="scroll" style="flex:1;padding:4px 10px 14px">
          ${d.tables.map((t, ti) => {
            const tEn = tblEn(t);
            const matchTbl = t.name.toLowerCase().includes(q) || tEn.toLowerCase().includes(q);
            const matchedFields = t.fields.map((f, fi) => ({ f, fi })).filter(x => matchTbl || x.f.name.toLowerCase().includes(q) || fldEn(x.f).toLowerCase().includes(q));
            if (!matchTbl && !matchedFields.length) return '';
            const expanded = q || UI.configOpenTables.has(ti);
            return `<div style="margin-bottom:4px">
              <button class="tree-table-btn ${UI.configTableIdx===ti?'active':''}" onclick="toggleTreeTable(${ti})">${ic(expanded?'chevronDown':'chevronRight','ic-sm')}${ic('sheet','ic-sm')}<span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(tEn || t.name)} <small style="font-size:10.5px;opacity:.68;font-weight:500">${esc(t.name)}</small></span><small style="opacity:.7">${t.fields.length}</small></button>
              ${expanded ? matchedFields.map(({ f, fi }) => {
                const fEn = fldEn(f);
                return `<button class="tree-field-btn ${UI.configTableIdx===ti&&UI.configFieldIdx===fi?'active':''}" onclick="UI.configTableIdx=${ti};UI.configFieldIdx=${fi};UI.configTab='structure';render()"><div style="flex:1;min-width:0;line-height:1.25"><div style="font-family:var(--font-mono);font-size:11.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(fEn || f.name)}</div><div style="font-size:10.5px;opacity:.7;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(f.name)}</div></div><small style="font-family:var(--font-mono);font-size:10.5px;opacity:.75;flex-shrink:0">${f.locked?'🔒':f.key&&d.type!=='excel'?f.key+'·':''}${f.type}</small></button>`;
              }).join('') : ''}
            </div>`;
          }).join('')}
        </div>
      </section>
      <section class="config-col mid">
        <div class="config-col-head" style="background:var(--card)">
          <div class="seg-tabs">
            <button class="seg-tab ${UI.configTab==='structure'?'active':''}" onclick="UI.configTab='structure';render()">${ic('sheet','ic-sm')} 表结构</button>
            <button class="seg-tab ${UI.configTab==='relations'?'active':''}" onclick="UI.configTab='relations';render()">${ic('link','ic-sm')} 关系图</button>
            <button class="seg-tab ${UI.configTab==='scope'?'active':''}" onclick="UI.configTab='scope';render()">${ic('users','ic-sm')} 开放范围与治理</button>
          </div>
          ${waitingForThis ? `<span class="badge badge-warn">转派单 #${waitingForThis.escalationId}</span>` : ''}
        </div>
        <div class="scroll" style="flex:1;padding:16px 18px">
          ${waitingForThis ? `<div class="alert alert-warn" style="margin-bottom:14px"><div class="alert-head">${ic('clock','ic-sm')} 来自业务任务 #${waitingForThis.escalationId} 的转派请求</div><div style="font-size:12.5px">林夏在「${esc(waitingForThis.name)}」中需要关联 <b>订单 ↔ 退款</b>，请核实后确认或拒绝。</div></div>` : ''}
          ${midHtml}
        </div>
      </section>
      <section class="config-col right-ai">
        <div class="config-col-head"><div><strong style="font-size:13.5px;display:inline-flex;align-items:center;gap:6px">${ic('sparkles','ic-sm')} 数据源助手</strong><div style="font-size:11px;color:var(--muted-foreground)">${aiAuthorized ? (fldAiOk ? `聚焦：${esc(tblEn(tbl)||tbl.name)}.${esc(fldEn(fld)||fld.name)}` : '当前字段未授权给 AI · 仅隔离白名单上下文') : '未开放 AI 授权 · 隔离中'}</div></div><span class="badge badge-warn">仅管理员</span></div>
        ${!aiAuthorized ? `
          <div style="flex:1;padding:24px 18px;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;gap:12px" data-admin-ai-locked>
            <div style="width:48px;height:48px;border-radius:14px;background:var(--secondary);border:1px solid var(--border);color:var(--muted-foreground);display:grid;place-items:center">${ic('lock','ic-lg')}</div>
            <strong style="font-size:14.5px">当前来源尚未授权给 AI 使用</strong>
            <p style="margin:0;font-size:12.5px;color:var(--muted-foreground);line-height:1.6">按安全默认策略（J-15），新建平台来源的「业务可见」与「允许 AI 使用」默认均关闭。未开放的表与字段绝不进入模型上下文。手动配置表结构、业务标识与关系图仍照常可用。</p>
            <button class="btn btn-sm btn-primary" onclick="UI.configTab='scope';render()">前往「开放范围与治理」配置 →</button>
          </div>
        ` : `
        <div class="chat-flow scroll">
          ${d.adminMsgs.map(m => m.role==='user'?`<div class="msg-user">${esc(m.text)}</div>`:`<div class="msg-ai"><div class="ai-avatar">${LOGO_SVG(18)}</div><div class="msg-ai-body"><div>${esc(m.text)}</div></div></div>`).join('')}
          <div style="display:flex;gap:6px;flex-wrap:wrap">
            <button class="btn btn-xs btn-soft" ${fldAiOk?'':'disabled title="当前选中字段未在 AI 白名单内"'} onclick="handleAdminChat('解释当前字段')">解释当前字段</button>
            <button class="btn btn-xs btn-soft" onclick="handleAdminChat('验证订单号')">验证订单号</button>
            <button class="btn btn-xs btn-soft" onclick="handleAdminChat('改用区域')">改用区域</button>
          </div>
        </div>
        <div class="chat-composer"><div class="chat-box">
          <textarea placeholder="询问已开放给 AI 的字段含义、验证候选或纠正关联…" oninput="UI.adminChatDraft=this.value" onkeydown="if(!event.isComposing&&event.key==='Enter'&&!event.shiftKey){event.preventDefault();handleAdminChat(this.value)}">${esc(UI.adminChatDraft)}</textarea>
          <div class="chat-box-foot">
            ${renderAssistantInlineControls('admin')}
            <button class="btn btn-primary btn-icon-sm" style="flex-shrink:0" onclick="handleAdminChat(UI.adminChatDraft)" title="发送">${ic('send','ic-sm')}</button>
          </div>
        </div></div>
        `}
      </section>
    </div>
  </div>`;
}

function toggleTreeTable(idx) {
  if (UI.configOpenTables.has(idx)) UI.configOpenTables.delete(idx); else UI.configOpenTables.add(idx);
  UI.configTableIdx = idx; UI.configFieldIdx = 0; render();
}
function adminDecideRel(isCust, status) {
  if (isCust) UI.configDraft.customerRel = status;
  else { UI.configDraft.relStatus = status; if (status==='已确认') UI.configDraft.relVerified = true; }
  UI.configDraft.adminMsgs.push({ role:'ai', text:`管理员已将关系标记为「${status}」，保存后生效。` }); render();
}
function saveAndReturnToBiz(boardId) {
  saveAdminConfig(); S.role = 'biz'; UI.activeBoardId = boardId; UI.screen = 'editor'; UI.railTab = 'chat';
  advanceBizFlow(getBoard(boardId), true);
}


TAO_PROTO.registerModal('confirmMaintenance', () => {
  const d = UI.modalData || {}, src = findSourceStrict(d.sourceId);
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card" style="width:min(94vw,480px)" data-confirm-maintenance-modal onclick="event.stopPropagation()">
      <div class="modal-head"><strong>${d.nextState ? '确认开启数据源维护模式' : '确认结束数据源维护模式'}</strong><button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:10px;font-size:13px">
        <div>数据源：<b>${esc(src?.name || '')}</b></div>
        <ul class="confirm-impact-list">
          ${d.nextState ? `
            <li>将临时暂停 <b>${d.affectedBoards} 个看板</b> 与 <b>${d.affectedShares} 条有效分享</b> 的实时取数；</li>
            <li>维护仅暂停访问，不会导致分享永久失效；维护期间已打开页面刷新将提示维护中并清空旧数据。</li>
          ` : `
            <li>恢复正常查询服务；</li>
            <li>只要原授权持续有效且链接未过期、未永久失效，原有分享链接将自动恢复访问。</li>
          `}
        </ul>
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="UI.modal=null;render()">取消</button>
        <button class="btn ${d.nextState?'btn-warn':'btn-ok'}" onclick="confirmToggleMaintenance()">${d.nextState?'确认进入维护':'确认恢复服务'}</button>
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModal('confirmAdminSave', () => {
  const d = UI.modalData || {}, draft = UI.configDraft;
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card" style="width:min(94vw,540px)" data-confirm-admin-save onclick="event.stopPropagation()">
      <div class="modal-head"><strong>保存前确认 · AI 外发白名单与授权变更影响</strong><button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:11px;font-size:13px">
        ${d.revokedUsers?.length ? `<div class="alert alert-danger" style="font-size:12.5px">
          <div class="alert-head">${ic('shieldAlert','ic-sm')} 收回授权将导致分享永久失效（D-26）</div>
          <div>本次收回了 ${d.revokedUsers.length} 名账号的来源授权，其名下 <b>${d.impactedSharesCount} 条有效分享将立即永久失效</b>，即使日后重新授权也不会恢复。</div>
        </div>` : ''}
        <div><b>将允许发送给外部模型的结构白名单（共 ${d.aiFields?.length || 0} 列，仅名称/类型/注释，原始数据与明细永不外发）：</b></div>
        <div style="max-height:130px;overflow:auto;padding:9px 11px;border-radius:10px;background:var(--secondary);border:1px solid var(--border);font-family:var(--font-mono);font-size:11.5px;line-height:1.65">
          ${d.aiFields?.length ? d.aiFields.map(x => esc(x)).join(' · ') : '（无：已关闭所有字段的 AI 使用权限）'}
        </div>
        <div style="font-size:12px;color:var(--muted-foreground)">汇总结果外发：<b>${draft?.summaryOutOpen ? '已显式授权（仅范围内汇总）' : '关闭（默认）'}</b> · 并发上限：<b>${draft?.concurrencyLimit || 4}</b></div>
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="UI.modal=null;render()">返回修改</button>
        <button class="btn btn-primary" onclick="saveAdminConfig()">${ic('check','ic-sm')} 确认保存并生效</button>
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModule('03', '数据目录与关系');
