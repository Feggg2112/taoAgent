/* ==========================================================================
   功能模块 07：看板编辑与复用 (07-board-editor-reuse.js)
   覆盖：低代码四栏编辑器、12 列画布拖拽与右侧属性栏、页签与版本历史、我的看板归档与恢复、停 AI 无模型独立运行页。
   对应文档：design/features/07-看板编辑与复用.md
   ========================================================================== */

function saveBoardVersion() {
  const b = getBoard();
  const block = getSaveBlockReason(b);
  if (block) {
    toast(`不能保存正式版本（${block.short}），当前仅保留草稿`);
    if (block.code === 'SCHEMA_ERR') {
      b.messages.push({ role:'ai', card:'schema_err', text: block.msg });
    } else {
      b.messages.push({ role:'ai', text:`已拦截正式版本保存：${block.msg}` });
    }
    render(); scrollChatBottom(); return;
  }
  const p = buildActivePlan(b);
  const res = executePlan(p);
  const verNum = b.versions.length + 1;
  const tblTile = b.pages.flatMap(pg => pg.tiles).find(t => t.kind === 'table');
  const savedPlan = {
    ...JSON.parse(JSON.stringify(p)),
    version: verNum,
    detail: tblTile ? !!tblTile.allowDrill : b.detail,
    pages: JSON.parse(JSON.stringify(b.pages)),
    savedAt: '2026-12-27 ' + res.readTime,
    themeLock: { accent: S.accent, mode: resolveMode(S.mode) }
  };
  b.versions.push(savedPlan);
  // 将本轮已接收并核对通过的问题全部标记为已保存该版本
  b.list.forEach(item => { if (item.use && !item.doneVer) item.doneVer = verNum; });
  b.dirty = false;
  b.step = '保存';
  const remaining = b.list.filter(x => !x.doneVer);
  b.messages.push({
    role:'ai', card:'saved_ok', savedVer: verNum,
    text:`已将三类定义（分析计划 + ${b.pages.length} 页 12 列画布布局与绑定 + 筛选联动）原子保存为正式版本 V${verNum}。${remaining.length ? `后台仍有 ${remaining.length} 项暂缓问题，可随时在对话中继续处理。` : '可直接重开无模型直查，或发布受控只读分享。'}`
  });
  toast(`已保存正式版本 V${verNum}`);
  render(); scrollChatBottom();
}


/* ==========================================================================
   LOW-CODE CANVAS & RIGHT PROPERTY PANEL OPERATIONS (Live Feedback)
   ========================================================================== */
function pushUndo(b) {
  UI.undoStack.push(JSON.stringify({ pages: b.pages, activePageId: b.activePageId, title: b.title, detail: b.detail }));
  if (UI.undoStack.length > 30) UI.undoStack.shift();
  UI.redoStack = [];
}
function undoEdit() {
  const b = getBoard(); if (!UI.undoStack.length) return;
  UI.redoStack.push(JSON.stringify({ pages: b.pages, activePageId: b.activePageId, title: b.title, detail: b.detail }));
  Object.assign(b, JSON.parse(UI.undoStack.pop()));
  b.dirty = true; toast('已撤销上一步低代码修改'); render();
}
function redoEdit() {
  const b = getBoard(); if (!UI.redoStack.length) return;
  UI.undoStack.push(JSON.stringify({ pages: b.pages, activePageId: b.activePageId, title: b.title, detail: b.detail }));
  Object.assign(b, JSON.parse(UI.redoStack.pop()));
  b.dirty = true; toast('已重做'); render();
}

function addComponentToCanvas(typeName, insertBeforeId = null) {
  const b = getBoard();
  const src = getSource(b.sourceId);
  if (!canUse(src)) { toast('当前来源未授权'); return; }
  const spec = PALETTE_GROUPS.flatMap(g => g.items).find(i => i.type === typeName) || { kind:'kpi', type:typeName, span:4 };
  pushUndo(b);
  const pg = getActivePage(b);
  const pageFilterIds = pg.tiles.filter(t => ['filter_bar','select_filter','search_box','segment_filter'].includes(t.kind)).map(t => t.id);
  const tile = {
    id: 't_' + Date.now() + '_' + Math.floor(Math.random()*99),
    kind: spec.kind,
    type: spec.type,
    title: spec.kind==='heading'?'自定义分区标题' : spec.kind==='text'?'业务口径与分析备注' : spec.kind==='action'?'快捷交互按钮' : spec.kind==='filter_bar'?'组合筛选栏' : spec.kind==='table'?'数据明细列表' : `新建${spec.type}`,
    subtitle: '点击右侧属性面板可实时调整标题、样式与绑定',
    textBody: '本页严格遵循「单源单计划 + 关联前独立核对」原则，停用 AI 后仍可实时重查与筛选。',
    btnText: '刷新重查', actionType: 'refresh',
    scope: 'global', showSearch: true, filterField: '区域',
    table: '订单', dim: '区域', metricField: '金额', agg: '计划指标',
    prefix: '', suffix: '',
    chartType: spec.chartType || '柱状图',
    crossFilter: true, showValues: true,
    showOrderId: src.detailOpen, allowDrill: src.detailOpen, amountBold: true,
    visibleCols: [...TABLE_COLS],
    listenFilters: pageFilterIds,
    accentColor: 'var(--c1)', tone: 'default', density: 'normal',
    spark: 'M2 22 L28 14 L56 17 L84 7',
    span: spec.span || 6
  };
  if (insertBeforeId) {
    const idx = pg.tiles.findIndex(t => t.id === insertBeforeId);
    if (idx >= 0) pg.tiles.splice(idx, 0, tile); else pg.tiles.push(tile);
  } else {
    pg.tiles.push(tile);
  }
  b.selectedTileId = tile.id;
  b.dirty = true;
  if (b.step === '保存') b.step = '预览';
  UI.propErr = '';
  toast(`已拖入「${spec.type}」（${tile.span} 列），右侧属性面板已展开`);
  render();
}

function moveTile(tileId, dirOrTargetId) {
  const b = getBoard();
  const pg = getActivePage(b);
  const from = pg.tiles.findIndex(t => t.id === tileId);
  if (from < 0) return;
  let to = from;
  if (dirOrTargetId === -1 || dirOrTargetId === 1) to = Math.max(0, Math.min(pg.tiles.length - 1, from + dirOrTargetId));
  else to = pg.tiles.findIndex(t => t.id === dirOrTargetId);
  if (to < 0 || to === from) return;
  pushUndo(b);
  const [moved] = pg.tiles.splice(from, 1);
  pg.tiles.splice(to, 0, moved);
  b.dirty = true;
  if (b.step === '保存') b.step = '预览';
  render();
}

function duplicateTile(tileId) {
  const b = getBoard();
  const pg = getActivePage(b);
  const idx = pg.tiles.findIndex(t => t.id === tileId);
  if (idx < 0) return;
  pushUndo(b);
  const copy = JSON.parse(JSON.stringify(pg.tiles[idx]));
  copy.id = 't_' + Date.now();
  copy.title = copy.title + '（副本）';
  pg.tiles.splice(idx + 1, 0, copy);
  b.selectedTileId = copy.id;
  b.dirty = true;
  if (b.step === '保存') b.step = '预览';
  toast('已复制组件');
  render();
}

function updateSelectedTile(patch, opts = {}) {
  const b = getBoard();
  const pg = getActivePage(b);
  const tile = pg?.tiles.find(t => t.id === b.selectedTileId);
  if (!tile) return;
  const nextField = patch.metricField ?? tile.metricField;
  const nextAgg = patch.agg ?? tile.agg;
  if (['区域','订单号','月份'].includes(nextField) && ['求和','平均值'].includes(nextAgg)) {
    UI.propErr = `字段「${nextField}」为非数值类型，无法执行「${nextAgg}」。已保持原合法配置，请改选「计数 / 去重计数」或数值字段（金额 / 退款额）。`;
    render();
    return;
  }
  UI.propErr = '';
  if (!opts.skipUndo) pushUndo(b);
  Object.assign(tile, patch);
  if (tile.kind === 'heading' && patch.title !== undefined) b.title = patch.title;
  if (tile.kind === 'table' && patch.allowDrill !== undefined) b.detail = patch.allowDrill;
  if (tile.kind === 'chart' && patch.chartType) tile.type = patch.chartType;
  if (patch.dim !== undefined) {
    const stillHasMonth = pg.tiles.some(t => ['chart','donut'].includes(t.kind) && t.dim === '月份');
    const st = getFilterState(b, pg);
    if (!stillHasMonth && st.month && st.month !== '全部') st.month = '全部';
    if (patch.dim !== '订单号' && st.orderId && st.orderId !== '全部') st.orderId = '全部';
  }
  b.dirty = true;
  if (b.step === '保存') b.step = '预览';
  render();
}

function toggleTileCol(colName) {
  const b = getBoard();
  const pg = getActivePage(b);
  const tile = pg?.tiles.find(t => t.id === b.selectedTileId);
  if (!tile || tile.kind !== 'table') return;
  const cols = Array.isArray(tile.visibleCols) ? [...tile.visibleCols] : [...TABLE_COLS];
  if (cols.includes(colName)) {
    if (cols.length <= 1) { toast('至少保留 1 个展示列'); return; }
    updateSelectedTile({ visibleCols: cols.filter(c => c !== colName) });
  } else {
    const ordered = TABLE_COLS.filter(c => cols.includes(c) || c === colName);
    updateSelectedTile({ visibleCols: ordered });
  }
}

function toggleDataRailCol(colName) {
  const b = getBoard();
  const pg = getActivePage(b);
  const tbl = pg?.tiles.find(t => t.kind === 'table');
  if (!tbl) { toast('当前页暂无数据明细表'); return; }
  const prevSel = b.selectedTileId;
  b.selectedTileId = tbl.id;
  toggleTileCol(colName);
  b.selectedTileId = prevSel;
  render();
}

function toggleListenFilter(filterId) {
  const b = getBoard();
  const pg = getActivePage(b);
  const tile = pg?.tiles.find(t => t.id === b.selectedTileId);
  if (!tile) return;
  const cur = Array.isArray(tile.listenFilters) ? [...tile.listenFilters] : pg.tiles.filter(t => ['filter_bar','select_filter','search_box','segment_filter'].includes(t.kind)).map(t => t.id);
  const next = cur.includes(filterId) ? cur.filter(x => x !== filterId) : [...cur, filterId];
  updateSelectedTile({ listenFilters: next });
}

function resetTileDefaults() {
  const b = getBoard();
  const pg = getActivePage(b);
  const tile = pg?.tiles.find(t => t.id === b.selectedTileId);
  if (!tile) return;
  const spec = PALETTE_GROUPS.flatMap(g => g.items).find(i => i.kind === tile.kind);
  updateSelectedTile({ span: spec?.span || 6, accentColor: 'var(--c1)', tone: 'default', density: 'normal' });
  toast('已恢复当前组件默认样式与列宽');
}

function removeSelectedTile() {
  const b = getBoard();
  const pg = getActivePage(b);
  pushUndo(b);
  pg.tiles = pg.tiles.filter(t => t.id !== b.selectedTileId);
  b.selectedTileId = null;
  UI.mobilePropOpen = false;
  b.dirty = true;
  if (b.step === '保存') b.step = '预览';
  toast('已从画布移除组件');
  render();
}

function startTileResize(e, tileId) {
  e.preventDefault(); e.stopPropagation();
  const b = getBoard();
  const pg = getActivePage(b);
  const tile = pg?.tiles.find(t => t.id === tileId);
  const grid = document.getElementById('mainCanvasGrid');
  if (!tile || !grid) return;
  b.selectedTileId = tileId;
  pushUndo(b);
  const startX = e.clientX;
  const startSpan = tile.span || 6;
  const colWidth = Math.max(40, grid.clientWidth / 12);
  const onMove = ev => {
    const deltaCols = Math.round((ev.clientX - startX) / colWidth);
    const nextSpan = Math.max(3, Math.min(12, startSpan + deltaCols));
    if (nextSpan !== tile.span) {
      tile.span = nextSpan;
      b.dirty = true;
      if (b.step === '保存') b.step = '预览';
      render();
    }
  };
  const onUp = () => {
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', onUp);
  };
  window.addEventListener('pointermove', onMove);
  window.addEventListener('pointerup', onUp);
}

function addCanvasPage() {
  const b = getBoard();
  pushUndo(b);
  const id = 'pg_' + Date.now();
  const name = `分析页 ${b.pages.length + 1}`;
  b.pages.push({
    id, name,
    tiles: [
      { id:'t_n1_'+Date.now(), kind:'heading', type:'标题', title: name, subtitle:'空白 12 列自由画布 · 从左侧组件库拖入任意组件开始拼装', tone:'default', density:'normal', span:12 }
    ]
  });
  b.activePageId = id;
  b.selectedTileId = null;
  b.dirty = true;
  UI.renamingPageId = id;
  render();
  requestAnimationFrame(() => { const el = document.getElementById('inlinePageInput'); if (el) { el.focus(); el.select(); } });
}
function commitPageRename(val) {
  const b = getBoard();
  const pg = b.pages.find(p => p.id === UI.renamingPageId);
  const clean = (val || '').trim();
  if (pg && clean) {
    if (b.pages.some(x => x.id !== pg.id && x.name === clean)) {
      toast('同一看板内页签不可重名');
    } else {
      pg.name = clean; b.dirty = true;
    }
  }
  UI.renamingPageId = null;
  render();
}


function openArchiveConfirm(boardId) {
  const b = findBoardStrict(boardId); if (!b) return;
  const activeShareCount = S.shares.filter(sh => sh.boardId === boardId && ['active','paused'].includes(getShareRuntimeState(sh).status)).length;
  UI.modal = 'confirmArchive';
  UI.modalData = { boardId, activeShareCount };
  render();
}
function confirmArchiveBoard() {
  const b = findBoardStrict(UI.modalData?.boardId); if (!b) return;
  b.archived = true;
  b.archivedAt = nowTimeStr();
  let ended = 0;
  S.shares.forEach(sh => {
    if (sh.boardId === b.id && !sh.permanentEnded) {
      sh.permanentEnded = true;
      sh.endedReason = 'archived';
      ended++;
    }
  });
  addAuditRecord('归档看板', b.name, '成功', `草稿、版本与会话长期保留；${ended} 条关联分享链接已立即永久失效`);
  UI.modal = null; UI.modalData = null;
  toast(ended ? `已归档「${b.name}」，${ended} 条分享链接已永久失效` : `已归档「${b.name}」（草稿、版本与会话长期保留）`);
  render();
}

function openRestoreConfirm(boardId) {
  const b = findBoardStrict(boardId); if (!b) return;
  UI.modal = 'confirmRestore';
  UI.modalData = { boardId };
  render();
}
function confirmRestoreBoard() {
  const b = findBoardStrict(UI.modalData?.boardId); if (!b) return;
  b.archived = false;
  b.archivedAt = null;
  addAuditRecord('恢复看板', b.name, '成功', '看板已恢复至活跃列表，原因归档失效的旧分享链接不会复活');
  UI.modal = null; UI.modalData = null; UI.boardTab = 'active';
  toast(`已恢复看板「${b.name}」（旧分享链接保持失效，如需分享请重新生成）`);
  render();
}


/* ==========================================================================
   VIEWS 2-6: BOARDS, CATALOG, PLACEHOLDERS, ADMIN, CONNECT, CONFIG
   ========================================================================== */
function renderBoards() {
  const isArc = UI.boardTab === 'archived';
  const activeAll = myBoards(false);
  const archivedAll = myArchivedBoards();
  const baseList = isArc ? archivedAll : activeAll;
  const list = baseList.filter(b => b.name.toLowerCase().includes(UI.boardSearch.toLowerCase()));
  return `<div class="page-view anim-view">
    <div class="page-head">
      <div>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:3px">
          <h1 style="margin:0">我的看板</h1>
          <div class="seg-tabs" data-board-tabs>
            <button class="seg-tab ${!isArc?'active':''}" data-board-tab="active" onclick="UI.boardTab='active';render()">活跃看板（${activeAll.length}）</button>
            <button class="seg-tab ${isArc?'active':''}" data-board-tab="archived" onclick="UI.boardTab='archived';render()">${ic('archive','ic-sm')} 已归档（${archivedAll.length}）</button>
          </div>
        </div>
        <p>${isArc ? '看板仅支持归档与恢复，不设删除与自动清理；草稿、历史版本与会话长期保留，归档后失效的分享链接恢复时不会复活。' : '所有会话、看板布局、字段绑定与正式版本均长期保留；点击进入编辑器继续微调或打开已保存版本无模型直查。'}</p>
      </div>
      <div style="display:flex;align-items:center;gap:10px">
        <div style="position:relative;width:220px">
          <span style="position:absolute;left:10px;top:9px;color:var(--muted-foreground)">${ic('search','ic-sm')}</span>
          <input class="input" data-focus-key="board_search" style="padding-left:32px" placeholder="搜索看板名称…" value="${esc(UI.boardSearch)}" oninput="UI.boardSearch=this.value;render()">
        </div>
        <button class="btn btn-primary" onclick="clickNewBoard()">${ic('plus','ic-sm')} 新建看板</button>
      </div>
    </div>
    <div class="page-scroll scroll">
      ${!list.length ? `
        <div class="empty-state-box" data-boards-empty>
          <div class="empty-state-ico">${ic(isArc ? 'archive' : 'layout','ic-lg')}</div>
          <strong style="font-size:15px;color:var(--foreground)">${UI.boardSearch ? `未找到包含「${esc(UI.boardSearch)}」的看板` : isArc ? '暂无已归档看板' : '还没有创建任何分析看板'}</strong>
          <div style="font-size:13px;max-width:440px">${UI.boardSearch ? '可清空搜索词查看全部看板，或新建一个分析看板。' : isArc ? '归档的看板会长期保留其草稿、历史版本与对话会话，随时可在此一键恢复。' : '点击「新建看板」选择已授权数据源或上传个人文件，发问即可生成可复用的分析页面。'}</div>
          <div style="display:flex;gap:8px;margin-top:4px">
            ${UI.boardSearch ? `<button class="btn btn-sm" onclick="UI.boardSearch='';render()">清空搜索</button>` : ''}
            ${isArc ? `<button class="btn btn-sm" onclick="UI.boardTab='active';render()">返回活跃看板</button>` : `<button class="btn btn-sm btn-primary" onclick="clickNewBoard()">${ic('plus','ic-sm')} 新建看板</button>`}
          </div>
        </div>
      ` : `
      <div class="board-grid">
        ${list.map((b, idx) => {
          const src = getSource(b.sourceId), latest = b.versions.at(-1);
          const saveBlock = getSaveBlockReason(b);
          const activeSh = S.shares.filter(sh => sh.boardId === b.id && ['active','paused'].includes(getShareRuntimeState(sh).status)).length;
          const badgeCls = isArc ? '' : b.step==='等待'?'badge-warn':b.step==='拦截'||b.step==='异常'||b.step==='结束'?'badge-danger':latest&&!b.dirty?'badge-ok':'badge-warn';
          const badgeTxt = isArc ? '已归档 · 分享失效' : saveBlock ? `草稿 · ${saveBlock.short}` : latest ? `已保存 V${latest.version}` : '草稿';
          const heights = [42, 68, 54, 88, 62, 94];
          return `<article class="board-card" data-board-card="${esc(b.id)}">
            <div class="board-thumb" onclick="${isArc ? `openRestoreConfirm('${b.id}')` : `enterBoard('${b.id}')`}" style="${isArc ? 'opacity:.76;filter:saturate(.55)' : ''}">
              <div class="mini-bars">${heights.map((h, i) => `<i style="height:${(h + idx*11)%75 + 22}%;background:${i%2?'var(--c3)':'var(--c1)'};opacity:${.45+i*.09}"></i>`).join('')}</div>
              <div class="mini-ring" style="background:conic-gradient(var(--c1) 0 58%, var(--c2) 58% 82%, var(--c3) 82% 100%)"></div>
              <span class="badge ${badgeCls}" style="position:absolute;top:10px;right:10px">${badgeTxt}</span>
            </div>
            <div style="display:flex;align-items:center;gap:6px">
              ${!isArc && UI.renamingBoardId===b.id
                ? `<input id="inlineTitleInput" class="input" style="height:28px;font-weight:650" value="${esc(b.name)}" onblur="commitBoardRename(this.value)" onkeydown="if(event.key==='Enter')this.blur()">`
                : `<button onclick="${isArc ? `openRestoreConfirm('${b.id}')` : `enterBoard('${b.id}')`}" style="font-weight:680;font-size:14.5px;text-align:left;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(b.name)}</button>`}
              ${!isArc ? `<button class="btn-ghost btn-icon-sm" onclick="startBoardRename('${b.id}')" title="原地改名">${ic('pen','ic-sm')}</button>` : ''}
            </div>
            <div style="font-size:12px;color:var(--muted-foreground)">
              ${esc(src.name)} · ${b.pages.length} 页 · ${b.versions.length} 个版本${activeSh && !isArc ? ` · ${activeSh} 条有效分享` : ''}${isArc && b.archivedAt ? ` · 归档于 ${b.archivedAt}` : ''}
            </div>
            <div style="display:flex;align-items:center;gap:6px;padding-top:6px;border-top:1px solid var(--border)">
              ${isArc ? `
                <button class="btn btn-sm btn-primary" style="flex:1" data-restore-board="${esc(b.id)}" onclick="openRestoreConfirm('${b.id}')">${ic('rotateCcw','ic-sm')} 恢复看板</button>
              ` : `
                <button class="btn btn-sm btn-soft" style="flex:1" onclick="enterBoard('${b.id}')">${ic('sparkles','ic-sm')} ${b.step==='等待'?'查看等待':'编辑画布'}</button>
                ${latest ? `<button class="btn btn-sm" onclick="openSavedPage('${b.id}',${latest.version})">${ic('eye','ic-sm')} V${latest.version}</button>` : ''}
                <button class="btn btn-sm btn-ghost" data-archive-board="${esc(b.id)}" onclick="openArchiveConfirm('${b.id}')" title="归档看板（长期保留版本与会话，关联分享立即失效）">${ic('archive','ic-sm')}</button>
              `}
            </div>
          </article>`;
        }).join('')}
        ${!isArc ? `<button class="board-card" style="border-style:dashed;justify-content:center;align-items:center;min-height:228px;color:var(--muted-foreground);background:transparent" onclick="clickNewBoard()">
          <div style="width:42px;height:42px;border-radius:12px;background:var(--accent);color:var(--primary);display:grid;place-items:center">${ic('plus','ic-lg')}</div>
          <strong style="font-size:14px;color:var(--foreground)">新建分析看板</strong>
          <span style="font-size:12px">返回首页输入首条问题，发送后创建工作区</span>
        </button>` : ''}
      </div>`}
    </div>
  </div>`;
}


/* ==========================================================================
   VIEW 7: ORIGINAL AGENT STUDIO LOW-CODE EDITOR
   (Left: Chat / Palette / Data | Middle: Pure Analysis Canvas | Right: On-Demand Property Panel)
   ========================================================================== */

function restoreVersionToDraft(boardId, verNum) {
  const b = findBoardStrict(boardId);
  const v = findVersionStrict(b, verNum);
  if (!b || !v) return;
  pushUndo(b);
  b.pages = JSON.parse(JSON.stringify(v.pages));
  b.activePageId = b.pages[0]?.id || b.activePageId;
  b.title = v.title; b.dirty = true; b.step = '预览';
  UI.popover = null;
  toast(`已将正式版本 V${verNum} 恢复至草稿，修改核对后可另存新版`);
  render();
}

function renderVersionsPopover(b) {
  const src = getSource(b.sourceId);
  return `<div class="pop-layer" style="width:326px" onclick="event.stopPropagation()">
    <div class="pop-head"><span>已保存正式版本（${b.versions.length}）</span><button class="btn-ghost btn-icon-sm" onclick="closePop()">${ic('x','ic-sm')}</button></div>
    <div class="pop-body" style="display:flex;flex-direction:column;gap:8px">
      ${[...b.versions].reverse().map(v => `<div style="padding:10px 11px;border-radius:10px;border:1px solid var(--border);background:var(--secondary);display:flex;flex-direction:column;gap:6px">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px">
          <strong style="font-size:13px">V${v.version} · ${esc(v.title)}</strong>
          ${v.dataDetached ? `<span class="badge badge-warn">已解绑</span>` : `<button class="btn btn-xs btn-primary" onclick="openSavedPage('${b.id}',${v.version})">打开复用</button>`}
        </div>
        <div style="font-size:11.5px;color:var(--muted-foreground)">${v.savedAt} · ${v.pages?.length||1} 页 · ${src.type==='excel'?'F'+v.fileVer:'实时库'} · ${v.detail?'含明细':'仅汇总'}</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button class="btn btn-xs" onclick="restoreVersionToDraft('${b.id}',${v.version})">${ic('rotateCcw','ic-sm')} 恢复为草稿</button>
          ${src.type==='excel' && !v.dataDetached ? `<button class="btn btn-xs btn-ghost" style="color:var(--destructive)" onclick="detachFileReference('${src.id}','${b.id}','version',${v.version},false)">解除数据绑定</button>` : ''}
        </div>
      </div>`).join('')}
    </div>
  </div>`;
}


function renderEditorCanvas(b) {
  const src = getSource(b.sourceId), p = buildActivePlan(b), page = getActivePage(b);
  const prob = checkPlanProblem(p, false);
  const res = !prob ? executePlan(p) : null;

  if (b.step === '等待') {
    const resolved = src.relStatus === '已确认';
    return `<div class="canvas-inner anim-view">
      <div class="panel-card" style="padding:28px;border:1.5px dashed ${resolved?'var(--success)':'var(--warning)'};background:${resolved?'var(--as-ok-bg)':'var(--as-warn-bg)'}">
        <div style="display:flex;align-items:flex-start;gap:16px;flex-wrap:wrap">
          <div style="width:48px;height:48px;border-radius:14px;background:var(--card);color:${resolved?'var(--success)':'var(--warning)'};display:grid;place-items:center;flex-shrink:0">${ic(resolved?'check':'clock','ic-lg')}</div>
          <div style="flex:1;min-width:260px">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
              <strong style="font-size:17px">${resolved ? '管理员已确认关系，等待复验恢复' : '任务已暂停 · 等待管理员确认表关系'}</strong>
              <span class="badge ${resolved?'badge-ok':'badge-warn'}">转派单 #${b.escalationId || 'REQ-0501'}</span>
            </div>
            <p style="margin:0 0 12px;font-size:13.5px;line-height:1.6">${resolved ? `「${esc(src.name)}」中 <b>订单.订单号 → 退款.订单号</b> 已由管理员确认。点击下方重新鉴权并恢复。` : `本轮分析涉及跨表实收/退款计算，但「${esc(src.name)}」中 <b>订单 ↔ 退款</b> 关系待确认。当前仅留草稿，不能保存正式版本（可在顶栏「演示工具」切管理员处理转派）。`}</p>
            <div style="display:flex;gap:8px;flex-wrap:wrap">
              ${resolved ? `<button class="btn btn-primary" onclick="handleBizMessage('恢复执行')">${ic('refresh','ic-sm')} 重新鉴权并恢复任务</button>` : `<button class="btn btn-primary" onclick="handleBizMessage('恢复执行')">${ic('refresh','ic-sm')} 检查关系是否已确认</button>`}
              <button class="btn" onclick="handleBizMessage('取消本轮')">取消本轮</button>
            </div>
          </div>
        </div>
      </div>
    </div>`;
  }

  if (b.step === '拦截' || (res && res.fail)) {
    const r = res || b.lastAudit;
    const baseSum = r.baseline.reduce((a,x)=>a+x,0), mainSum = r.mainNet.reduce((a,x)=>a+x,0);
    return `<div class="canvas-inner anim-view">
      <div class="panel-card" style="padding:24px;border:1.5px solid var(--as-danger-bd);gap:16px">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">
          <div style="display:flex;align-items:center;gap:10px">
            <div style="width:42px;height:42px;border-radius:12px;background:var(--as-danger-bg);color:var(--as-danger-ink);display:grid;place-items:center">${ic('shieldAlert','ic-lg')}</div>
            <div><h2 style="margin:0;font-size:17px;font-weight:730;color:var(--as-danger-ink)">后端独立核对未通过 · 仅留草稿，严禁保存正式版本</h2><div style="font-size:12.5px;color:var(--muted-foreground)">异常诊断：<b>${esc(r.faultType)}</b> · 对照关联前原订单键独立基准</div></div>
          </div>
          <button class="btn btn-primary" onclick="handleBizMessage('按建议修正重查')">${ic('refresh','ic-sm')} 按建议修正并重新核对</button>
        </div>
        <div class="verify-grid">
          <div class="verify-box ok">
            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px"><strong style="font-size:13.5px;color:var(--as-ok-ink)">${ic('shieldCheck','ic-sm')} 关联前独立基准（正确预期）</strong><span class="badge badge-ok">合计 ¥${baseSum}</span></div>
            <div class="table-wrap"><table class="data-table"><thead><tr><th>订单号</th><th>区域</th><th>下单</th><th>退款汇总</th><th>应得净额</th></tr></thead>
              <tbody>${r.items.map((x, i) => `<tr><td>${x.id}</td><td><b>${x.area}</b></td><td>¥${x.price}</td><td>${x.refunds.length?x.refunds.join(' + '):'无'}</td><td style="font-weight:700;color:var(--as-ok-ink)">¥${r.baseline[i]}</td></tr>`).join('')}</tbody></table></div>
          </div>
          <div class="verify-box err">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px;flex-wrap:wrap"><strong style="font-size:13.5px;color:var(--as-danger-ink);display:inline-flex;align-items:center;gap:5px">${ic('alert','ic-sm')} 待验主查询结果</strong><span class="badge badge-danger">合计 ¥${mainSum}${mainSum===baseSum?' · 总额巧合相等':''}</span></div>
            <div class="table-wrap"><table class="data-table"><thead><tr><th>分组区域</th><th>主查询返回值</th><th>与独立基准差额</th></tr></thead>
              <tbody>${r.items.map((x, i) => {
                const mv = r.mainNet[i], diff = mv===undefined?'漏单丢失':mv===r.baseline[i]?'一致':(mv-r.baseline[i]>0?`+¥${mv-r.baseline[i]}`:`-¥${r.baseline[i]-mv}`);
                return `<tr><td><b>${x.area}</b></td><td style="font-weight:700;color:${mv!==r.baseline[i]?'var(--as-danger-ink)':'inherit'}">${mv===undefined?'缺失':'¥'+mv}</td><td><span class="badge ${mv!==r.baseline[i]?'badge-danger':'badge-ok'}">${diff}</span></td></tr>`;
              }).join('')}</tbody></table></div>
          </div>
        </div>
        <div class="alert alert-info"><div class="alert-head">${ic('sparkles','ic-sm')} AI 解释与修正建议（后端复验通过前绝不作为最终值）</div><div style="font-size:12.5px">${r.faultType==='错连分组'?'总额虽均为 ¥170，但甲乙分组净额发生互换，原因在于复用错误关联。':'先按订单号汇总两笔退款（10+20），保留无退款订单，避免漏单或重复计入。'}</div></div>
      </div>
    </div>`;
  }

  if (prob || ['口径','退单','异常','结束','新建'].includes(b.step)) {
    const isWarn = prob?.warnOnly || ['口径','退单','新建'].includes(b.step);
    return `<div class="canvas-inner anim-view">
      <div class="panel-card" style="padding:36px 24px;text-align:center;align-items:center;gap:12px">
        <div style="width:52px;height:52px;border-radius:15px;background:${prob?(isWarn?'var(--as-warn-bg)':'var(--as-danger-bg)'):b.step==='结束'?'var(--as-danger-bg)':'var(--accent)'};color:${prob?(isWarn?'var(--warning)':'var(--destructive)'):b.step==='结束'?'var(--destructive)':'var(--primary)'};display:grid;place-items:center">${ic(prob||b.step==='结束'?'alert':'barChart','ic-lg')}</div>
        <h2 style="margin:0;font-size:18px;font-weight:720">${prob ? esc(prob.title) : b.step==='结束' ? '本轮任务已取消（仅留草稿）' : '等待左侧对话澄清口径（仅留草稿）'}</h2>
        <p style="margin:0;max-width:520px;font-size:13.5px;color:var(--muted-foreground)">${prob ? esc(prob.msg) : b.step==='结束' ? '当前任务已取消或被终止，只能保留草稿、不能保存正式版本。可在左侧重新发送分析问题。' : '存在歧义口径待明确，确认前不输出最终金额，当前只能保留草稿。确认并通过独立核对后，分析画布将在此呈现。'}</p>
        ${prob ? `<div style="display:flex;gap:8px;margin-top:6px"><button class="btn btn-primary" onclick="if(getSource('${src.id}').fault!=='正常')getSource('${src.id}').fault='正常';handleBizMessage('重试')">${prob.warnOnly?'重新取得两侧数据并核对':'修正后重新校验'}</button></div>` : ''}
      </div>
    </div>`;
  }

  // 纯净分析画布：只展示用户实际创建的分析内容（移除问题清单与进度卡）
  const flt = getFilterState(b, page);
  const allRows = buildPageRows(p, res, page);

  const ctx = {
    b, page, p, src, res, allRows,
    editable: !UI.previewMode, isGuest: false,
    allowAreas: ['全部','甲区','乙区'], allowDetail: src.detailOpen,
    fltState: flt,
    onAreaChange: 'editorSetArea',
    onSearchChange: 'editorSetSearch',
    onCrossFilter: 'editorToggleCrossFilter',
    onResetFilter: 'editorResetFilters',
    onDrill: null
  };

  return `<div class="canvas-inner anim-view" ondragover="event.preventDefault();if(!UI.dragOverCanvas&&UI.draggingNewType){UI.dragOverCanvas=true;render()}" ondragleave="if(event.target===this){UI.dragOverCanvas=false;render()}" ondrop="event.preventDefault();UI.dragOverCanvas=false;UI.dragOverTileId=null;if(UI.draggingNewType){addComponentToCanvas(UI.draggingNewType);UI.draggingNewType=null;}">
    ${S.schemaState !== '配置有效' ? `<div class="alert alert-danger"><div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap">
      <div><div class="alert-head">${ic('code','ic-sm')} JSON Schema 校验拦截：${esc(S.schemaState)}</div><div style="font-size:12.5px">检测到无效组件或悬空输出 ID，当前仅留草稿、禁止保存正式版本。</div></div>
      <button class="btn btn-sm btn-primary" onclick="S.schemaState='配置有效';toast('已修正页面定义引用');render()">一键修正</button>
    </div></div>` : ''}

    <div class="grid-12" id="mainCanvasGrid">
      ${page.tiles.map(t => renderEqualTile(t, ctx)).join('')}
      ${UI.dragOverCanvas && UI.draggingNewType ? `<div class="snap-ghost">放置「${esc(UI.draggingNewType)}」· 自动吸附至 12 列栅格末尾（也可拖到任意卡片上插入其前方）</div>` : ''}
      ${!page.tiles.length ? `<div class="snap-ghost" style="padding:40px">空画布 · 从左侧组件库拖入或点击任意组件开始编排</div>` : ''}
    </div>
  </div>`;
}

function renderPropertyPanelContent(b, closeHandler = 'closeRightPropPanel()') {
  const pg = getActivePage(b);
  const tile = pg?.tiles.find(t => t.id === b.selectedTileId);
  if (!tile) return '';
  const src = getSource(b.sourceId);
  const tbls = openTablesOf(src);
  const idx = pg.tiles.findIndex(t => t.id === tile.id);
  const isDataTile = ['kpi','chart','donut','table'].includes(tile.kind);
  const isFilterTile = ['filter_bar','select_filter','search_box','segment_filter'].includes(tile.kind);
  const pageFilterNodes = pg.tiles.filter(t => t.id !== tile.id && ['filter_bar','select_filter','search_box','segment_filter'].includes(t.kind));
  const spec = PALETTE_GROUPS.flatMap(g => g.items).find(i => i.kind === tile.kind);
  const curListen = Array.isArray(tile.listenFilters) ? tile.listenFilters : pageFilterNodes.map(n => n.id);
  const curCols = Array.isArray(tile.visibleCols) ? tile.visibleCols : TABLE_COLS;

  return `
    <div class="prop-head">
      <div class="prop-icon-box">${ic(spec?.icon || 'sliders','ic-sm')}</div>
      <div style="min-width:0;flex:1">
        <div style="font-size:13.5px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(tile.type)}</div>
        <div style="font-size:11.5px;color:var(--muted-foreground)">当前页第 ${idx + 1} 项 · 实时反馈</div>
      </div>
      <button class="btn-ghost btn-icon-sm" onclick="duplicateTile('${tile.id}')" title="复制组件">${ic('copy','ic-sm')}</button>
      <button class="btn-ghost btn-icon-sm" style="color:var(--destructive)" onclick="removeSelectedTile()" title="移除组件">${ic('trash','ic-sm')}</button>
      <button class="btn-ghost btn-icon-sm" onclick="${closeHandler}" title="收起属性面板">${ic('x','ic-sm')}</button>
    </div>

    <div class="prop-body scroll">
      <!-- 1. 通用内容 -->
      <div class="prop-sec">
        <div class="prop-sec-title">基础内容</div>
        <label class="prop-group"><span class="prop-label">组件标题</span>
          <input class="input" data-focus-key="prop_title" value="${esc(tile.title)}" oninput="updateSelectedTile({title:this.value},{skipUndo:true})">
        </label>
        ${tile.kind==='heading'?`<label class="prop-group"><span class="prop-label">副标题说明</span><input class="input" data-focus-key="prop_sub" value="${esc(tile.subtitle||'')}" oninput="updateSelectedTile({subtitle:this.value},{skipUndo:true})"></label>`:''}
        ${tile.kind==='text'?`<label class="prop-group"><span class="prop-label">正文内容</span><textarea class="textarea" data-focus-key="prop_body" rows="3" oninput="updateSelectedTile({textBody:this.value},{skipUndo:true})">${esc(tile.textBody||'')}</textarea></label>`:''}
        ${tile.kind==='action'?`<label class="prop-group"><span class="prop-label">按钮文案</span><input class="input" data-focus-key="prop_btn" value="${esc(tile.btnText||'')}" oninput="updateSelectedTile({btnText:this.value},{skipUndo:true})"></label>
          <label class="prop-group"><span class="prop-label">触发动作（D-17 不含保存）</span><select class="select" onchange="updateSelectedTile({actionType:this.value})">
            <option value="refresh" ${tile.actionType!=='nextPage'?'selected':''}>刷新重查数据</option>
            <option value="nextPage" ${tile.actionType==='nextPage'?'selected':''}>切换下一页签</option>
          </select></label>`:''}
      </div>

      <!-- 2. 数据绑定（单源计划复用 + 文本聚合拦截） -->
      ${isDataTile ? `<div class="prop-sec">
        <div class="prop-sec-title">数据绑定（单源授权字段）</div>
        <label class="prop-group"><span class="prop-label">绑定数据表</span>
          <select class="select" onchange="updateSelectedTile({table:this.value})">
            ${tbls.map(t => `<option ${tile.table===t.name?'selected':''}>${esc(t.name)}</option>`).join('')}
          </select>
        </label>
        ${tile.kind !== 'table' ? `
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:7px">
            <label class="prop-group"><span class="prop-label">分组维度</span>
              <select class="select" onchange="updateSelectedTile({dim:this.value})">
                ${['区域','月份','订单号'].map(x => `<option ${tile.dim===x?'selected':''}>${x}</option>`).join('')}
              </select>
            </label>
            <label class="prop-group"><span class="prop-label">度量字段</span>
              <select class="select" onchange="updateSelectedTile({metricField:this.value})">
                ${['金额','退款额','订单号','区域','月份'].map(x => `<option ${tile.metricField===x?'selected':''}>${x}</option>`).join('')}
              </select>
            </label>
          </div>
          <label class="prop-group"><span class="prop-label">聚合口径</span>
            <select class="select" onchange="updateSelectedTile({agg:this.value})">
              ${['计划指标','求和','平均值','计数','去重计数'].map(x => `<option ${tile.agg===x?'selected':''}>${x}</option>`).join('')}
            </select>
          </label>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:7px">
            <label class="prop-group"><span class="prop-label">时间字段</span>
              <select class="select" onchange="updateSelectedTile({timeField:this.value})">
                ${['月份 (order_month)','退款时间 (refunded_at)'].map(x => `<option ${(tile.timeField||'月份 (order_month)')===x?'selected':''}>${x}</option>`).join('')}
              </select>
            </label>
            <label class="prop-group"><span class="prop-label">时间范围</span>
              <select class="select" onchange="updateSelectedTile({timeRange:this.value})">
                ${['本月','上月','上上月','近 3 个月'].map(x => `<option ${(tile.timeRange||'本月')===x?'selected':''}>${x}</option>`).join('')}
              </select>
            </label>
          </div>
          ${tile.kind==='kpi' ? `<div style="display:grid;grid-template-columns:1fr 1fr;gap:7px">
            <label class="prop-group"><span class="prop-label">数值前缀</span><input class="input" data-focus-key="prop_pre" placeholder="如 ¥" value="${esc(tile.prefix||'')}" oninput="updateSelectedTile({prefix:this.value},{skipUndo:true})"></label>
            <label class="prop-group"><span class="prop-label">数值后缀</span><input class="input" data-focus-key="prop_suf" placeholder="如 元" value="${esc(tile.suffix||'')}" oninput="updateSelectedTile({suffix:this.value},{skipUndo:true})"></label>
          </div>` : ''}
        ` : `
          <div class="prop-group">
            <span class="prop-label">展示列开关（至少 1 列）</span>
            <div style="display:flex;flex-wrap:wrap;gap:5px;margin-top:2px">
              ${TABLE_COLS.map(c => `<button type="button" class="col-pill ${curCols.includes(c)?'on':''}" onclick="toggleTileCol('${c}')">${c}</button>`).join('')}
            </div>
          </div>
          <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;margin-top:6px;cursor:pointer">
            <input type="checkbox" ${tile.allowDrill?'checked':''} onchange="updateSelectedTile({allowDrill:this.checked})"> 允许订单明细展示与区域下钻
          </label>
        `}
        ${UI.propErr ? `<div class="alert alert-danger" style="padding:8px 10px;font-size:11.5px;margin-top:6px">
          <div class="alert-head">${ic('alert','ic-sm')} 字段聚合类型冲突</div>
          <div>${esc(UI.propErr)}</div>
        </div>` : ''}
      </div>` : ''}

      <!-- 3. 样式配置（实时反馈画布） -->
      <div class="prop-sec">
        <div class="prop-sec-title">样式与布局（实时反馈）</div>
        <div class="prop-group">
          <span class="prop-label"><span>占用宽度（12 列栅格）</span><b style="color:var(--primary)">${tile.span} / 12 列</b></span>
          <div class="seg-compact">
            ${SPAN_PRESETS.map(pr => `<button type="button" class="${tile.span===pr.span?'on':''}" onclick="updateSelectedTile({span:${pr.span}})">${pr.label}</button>`).join('')}
          </div>
          <input type="range" min="3" max="12" step="1" value="${tile.span}" data-focus-key="prop_span" style="width:100%;accent-color:var(--primary);margin-top:4px" oninput="updateSelectedTile({span:+this.value},{skipUndo:true})">
        </div>

        ${tile.kind === 'chart' ? `<label class="prop-group"><span class="prop-label">图表形态</span>
          <select class="select" onchange="updateSelectedTile({chartType:this.value})">
            ${['柱状图','横条图','折线图'].map(c => `<option ${tile.chartType===c?'selected':''}>${c}</option>`).join('')}
          </select>
        </label>
        <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;margin-bottom:8px;cursor:pointer">
          <input type="checkbox" ${tile.showValues?'checked':''} onchange="updateSelectedTile({showValues:this.checked})"> 显示图形数值标签
        </label>` : ''}

        ${tile.kind === 'table' ? `<label style="display:flex;align-items:center;gap:8px;font-size:12.5px;margin-bottom:8px;cursor:pointer">
          <input type="checkbox" ${tile.amountBold?'checked':''} onchange="updateSelectedTile({amountBold:this.checked})"> 金额与净额列加粗强调
        </label>` : ''}

        <div class="prop-group">
          <span class="prop-label">强调色</span>
          <div class="color-swatches">
            ${TILE_COLORS.map(tc => `<button type="button" class="swatch-btn ${(tile.accentColor||'var(--c1)')===tc.id?'on':''}" style="background:${tc.id}" title="${tc.label}" onclick="updateSelectedTile({accentColor:'${tc.id}'})"></button>`).join('')}
          </div>
        </div>

        <div style="display:grid;grid-template-columns:1fr 1fr;gap:7px">
          <label class="prop-group" style="margin:0"><span class="prop-label">卡片风格</span>
            <select class="select" onchange="updateSelectedTile({tone:this.value})">
              <option value="default" ${tile.tone!=='soft'?'selected':''}>标准卡片</option>
              <option value="soft" ${tile.tone==='soft'?'selected':''}>柔色强调</option>
            </select>
          </label>
          <label class="prop-group" style="margin:0"><span class="prop-label">间距密度</span>
            <select class="select" onchange="updateSelectedTile({density:this.value})">
              <option value="normal" ${tile.density!=='compact'?'selected':''}>舒适</option>
              <option value="compact" ${tile.density==='compact'?'selected':''}>紧凑</option>
            </select>
          </label>
        </div>
      </div>

      <!-- 4. 联动交互 -->
      ${(tile.kind === 'chart' || isFilterTile || (isDataTile && pageFilterNodes.length)) ? `<div class="prop-sec">
        <div class="prop-sec-title">筛选与联动交互</div>
        ${tile.kind === 'chart' ? `<label style="display:flex;align-items:center;gap:8px;font-size:12.5px;margin-bottom:8px;cursor:pointer">
          <input type="checkbox" ${tile.crossFilter?'checked':''} onchange="updateSelectedTile({crossFilter:this.checked})"> 点击图形联动筛选全页
        </label>` : ''}
        ${isFilterTile ? `
          <label class="prop-group"><span class="prop-label">筛选作用域</span>
            <select class="select" onchange="updateSelectedTile({scope:this.value})">
              <option value="global" ${tile.scope!=='page'?'selected':''}>全看板多页共享</option>
              <option value="page" ${tile.scope==='page'?'selected':''}>仅当前页独立生效</option>
            </select>
          </label>
          <label class="prop-group"><span class="prop-label">绑定筛选字段</span>
            <select class="select" onchange="updateSelectedTile({filterField:this.value})">
              ${['区域','订单号','月份'].map(x => `<option ${(tile.filterField||'区域')===x?'selected':''}>${x}</option>`).join('')}
            </select>
          </label>
          ${tile.kind==='filter_bar'?`<label style="display:flex;align-items:center;gap:8px;font-size:12.5px;cursor:pointer"><input type="checkbox" ${tile.showSearch?'checked':''} onchange="updateSelectedTile({showSearch:this.checked})"> 显示关键词搜索框</label>`:''}
        ` : ''}
        ${isDataTile && pageFilterNodes.length ? `<div class="prop-group" style="margin-bottom:0">
          <span class="prop-label">联动监听筛选器</span>
          <div style="display:flex;flex-direction:column;gap:5px;margin-top:2px">
            ${pageFilterNodes.map(fn => `<label style="display:flex;align-items:center;justify-content:space-between;padding:6px 8px;border:1px solid var(--border);border-radius:8px;font-size:12px;cursor:pointer;background:var(--secondary)">
              <span>${esc(fn.title || fn.type)}</span>
              <input type="checkbox" ${curListen.includes(fn.id)?'checked':''} onchange="toggleListenFilter('${fn.id}')">
            </label>`).join('')}
          </div>
        </div>` : ''}
      </div>` : ''}
    </div>

    <div class="prop-foot">
      <button class="btn btn-xs" style="flex:1" ${idx<=0?'disabled':''} onclick="moveTile('${tile.id}',-1)">${ic('arrowUp','ic-sm')} 上移</button>
      <button class="btn btn-xs" style="flex:1" ${idx>=pg.tiles.length-1?'disabled':''} onclick="moveTile('${tile.id}',1)">${ic('arrowDown','ic-sm')} 下移</button>
      <button class="btn btn-xs btn-ghost" onclick="resetTileDefaults()">恢复默认</button>
    </div>
  `;
}

function renderEditor() {
  const b = getBoard(), src = getSource(b.sourceId), openTbls = openTablesOf(src), pg = getActivePage(b);
  const selectedTile = pg?.tiles.find(t => t.id === b.selectedTileId) || null;
  const hasProp = !UI.previewMode && !!selectedTile;
  const bodyCls = UI.previewMode ? 'preview-mode' : `${UI.sideCollapsed ? 'collapsed' : ''} ${hasProp ? 'has-prop' : ''}`.trim();

  // 系统内部维护的多问题状态：仅在必要时于左侧对话区以极简一行反馈，不出现在画布中
  const multiPending = (b.list || []).filter(x => !x.doneVer);
  const multiDone = (b.list || []).filter(x => x.doneVer);
  const showMultiNote = (b.list || []).length > 1;
  const tblInPg = pg?.tiles.find(t => t.kind === 'table');
  const tblCols = Array.isArray(tblInPg?.visibleCols) ? tblInPg.visibleCols : TABLE_COLS;

  let sideHtml = '';
  if (!UI.previewMode && !UI.sideCollapsed) {
    if (UI.railTab === 'chat') {
      sideHtml = `<aside class="side-pane">
        <div class="side-head"><strong style="font-size:13.5px;display:inline-flex;align-items:center;gap:6px">${ic('sparkles','ic-sm')} 业务助手对话</strong><button class="btn-ghost btn-icon-sm" onclick="UI.sideCollapsed=true;render()" title="收起侧栏">${ic('panelClose','ic-sm')}</button></div>
        <div class="chat-ctx-bar">
          <span class="badge badge-primary" style="max-width:190px;overflow:hidden;text-overflow:ellipsis">${src.type==='excel'?ic('sheet','ic-sm'):ic('db','ic-sm')} ${esc(src.name)}</span>
          <button class="btn btn-xs" onclick="UI.railTab='data';render()">字段 ${openTbls.flatMap(t=>t.openFields).length}</button>
        </div>
        ${showMultiNote ? `<div class="chat-multi-note">
          <button type="button" class="btn-ghost" style="padding:0;font-size:11.5px;display:inline-flex;align-items:center;gap:4px;color:var(--foreground)" onclick="UI.multiQExpanded=!UI.multiQExpanded;render()">
            ${ic(UI.multiQExpanded?'chevronDown':'chevronRight','ic-sm')} 多问跟踪：共 ${b.list.length} 项（已完成 ${multiDone.length} / 待处理 ${multiPending.length}）
          </button>
          ${multiPending.some(x => !x.use) ? `<button class="btn-ghost" style="font-size:11.5px;color:var(--primary);font-weight:600;padding:0" onclick="handleBizMessage('继续下一项')">继续暂缓项</button>` : ''}
        </div>
        ${UI.multiQExpanded ? `<div class="multi-q-drawer">${b.list.map((it, idx) => `<div style="display:flex;align-items:center;justify-content:space-between;gap:6px">
          <span>${idx+1}. ${esc(it.time)}（${monthStr(it.time)}）· ${esc(it.explicitMetric||'')}${esc(it.label)}</span>
          <span class="badge ${it.doneVer?'badge-ok':it.use?'badge-primary':''}" style="font-size:10px;padding:0 6px">${it.doneVer?'已保存 V'+it.doneVer:it.use?'当前处理':'暂缓保留'}</span>
        </div>`).join('')}</div>` : ''}` : ''}
        <div class="chat-flow scroll">
          ${b.messages.map(m => m.role==='user'?`<div class="msg-user">${esc(m.text)}</div>`:`<div class="msg-ai"><div class="ai-avatar">${LOGO_SVG(18)}</div><div class="msg-ai-body"><div>${esc(m.text)}</div>${renderChatCard(m, b)}</div></div>`).join('')}
          <div style="display:flex;gap:6px;flex-wrap:wrap;padding-top:2px">
            <button class="btn btn-xs btn-ghost" onclick="handleBizMessage('查一下销售员工资')">测越权</button>
            <button class="btn btn-xs btn-ghost" onclick="handleBizMessage('把数据库和Excel联查一下')">测跨源</button>
          </div>
        </div>
        <div class="chat-composer"><div class="chat-box">
          <textarea placeholder="自由输入分析问题、澄清口径、切换图表或输入取消…" oninput="UI.chatDraft=this.value" onkeydown="if(!event.isComposing&&event.key==='Enter'&&!event.shiftKey){event.preventDefault();sendEditorChat()}">${esc(UI.chatDraft)}</textarea>
          <div class="chat-box-foot">
            ${renderAssistantInlineControls('biz')}
            <button class="btn btn-primary btn-icon-sm" style="flex-shrink:0" onclick="sendEditorChat()" title="发送">${ic('send','ic-sm')}</button>
          </div>
        </div></div>
      </aside>`;
    } else if (UI.railTab === 'palette') {
      sideHtml = `<aside class="side-pane">
        <div class="side-head"><strong style="font-size:13.5px">12 列标准组件库</strong><button class="btn-ghost btn-icon-sm" onclick="UI.sideCollapsed=true;render()" title="收起侧栏">${ic('panelClose','ic-sm')}</button></div>
        <div class="scroll" style="flex:1;padding:12px 14px">
          <div class="alert alert-info" style="padding:8px 10px;font-size:12px;margin-bottom:8px">拖入中间分析画布或单击插入；点击画布组件在右侧按需展开属性面板。</div>
          ${PALETTE_GROUPS.map(g => `<div class="pal-group-title">${g.name}（${g.items.length}）</div>
            <div class="pal-grid">${g.items.map(it => `<button class="pal-item" draggable="true" ondragstart="UI.draggingNewType='${it.type}';UI.draggingTileId=null" ondragend="UI.draggingNewType=null;UI.dragOverCanvas=false;UI.dragOverTileId=null;render()" onclick="addComponentToCanvas('${it.type}')">${ic(it.icon,'ic-sm')}<span>${it.type}</span></button>`).join('')}</div>`).join('')}
        </div>
      </aside>`;
    } else {
      sideHtml = `<aside class="side-pane">
        <div class="side-head"><strong style="font-size:13.5px">单源数据与字段（只读）</strong><button class="btn-ghost btn-icon-sm" onclick="UI.sideCollapsed=true;render()" title="收起侧栏">${ic('panelClose','ic-sm')}</button></div>
        <div class="scroll" style="flex:1;padding:12px 14px;display:flex;flex-direction:column;gap:12px">
          <div style="padding:10px 12px;border-radius:10px;background:var(--secondary);border:1px solid var(--border);font-size:12.5px"><b>${esc(src.name)}</b><div style="color:var(--muted-foreground);margin-top:2px">${src.type==='excel'?'锁定文件 F'+b.fileVer:'MySQL 只读'} · 关系：${src.relStatus}</div></div>
          ${tblInPg ? `<div><div class="prop-label" style="margin-bottom:6px"><span>明细表字段实时显隐</span></div><div style="display:flex;flex-wrap:wrap;gap:5px">${TABLE_COLS.map(c => `<button type="button" class="col-pill ${tblCols.includes(c)?'on':''}" onclick="toggleDataRailCol('${c}')">${c}</button>`).join('')}</div></div>` : ''}
          ${openTbls.map(t => `<div style="border:1px solid var(--border);border-radius:10px;padding:10px 12px"><div style="font-weight:650;font-size:13px;margin-bottom:7px;display:flex;align-items:center;gap:6px"><span>${esc(t.name)}</span>${tblEn(t)?`<code class="en-code">${esc(tblEn(t))}</code>`:''}</div><div class="field-pills">${t.openFields.map(f => `<span class="field-pill">${esc(f.name)}${fldEn(f)?` <code style="font-family:var(--font-mono);font-size:10.5px;opacity:.75">${esc(fldEn(f))}</code>`:''} <small style="opacity:.65">${f.type}</small></span>`).join('')}</div></div>`).join('')}
        </div>
      </aside>`;
    }
  }

  return `<div class="shell">
    ${!UI.previewMode ? renderTopbar('editor') : `<div class="preview-exit"><span class="badge badge-primary">窗体内全屏预览</span><button class="btn btn-sm btn-primary" onclick="UI.previewMode=false;render()">${ic('x','ic-sm')} 退出预览 (Esc)</button></div>`}
    <div class="editor-body ${bodyCls}">
      ${!UI.previewMode ? `<nav class="tri-rail" aria-label="编辑器三轨">
        ${[['chat','对话','sparkles'],['palette','组件','layout'],['data','数据','db']].map(([id,lbl,icon]) => `
          <button class="rail-btn ${UI.railTab===id&&!UI.sideCollapsed?'active':''}" onclick="if(UI.railTab==='${id}')UI.sideCollapsed=!UI.sideCollapsed;else{UI.railTab='${id}';UI.sideCollapsed=false;}render()">${ic(icon)}<span>${lbl}</span></button>
        `).join('')}
      </nav>` : ''}
      ${sideHtml}
      <section class="canvas-col">
        ${!UI.previewMode ? (b.pages.length > 1 ? `<div class="canvas-tabs" data-canvas-tabs>
          ${b.pages.map(pItem => UI.renamingPageId === pItem.id
            ? `<input id="inlinePageInput" class="input" style="width:140px;height:28px;font-size:12.5px" value="${esc(pItem.name)}" onblur="commitPageRename(this.value)" onkeydown="if(event.key==='Enter')this.blur();if(event.key==='Escape'){UI.renamingPageId=null;render()}">`
            : `<button class="page-tab ${pItem.id===b.activePageId?'active':''}" onclick="getBoard().activePageId='${pItem.id}';getBoard().selectedTileId=null;UI.mobilePropOpen=false;render()" ondblclick="UI.renamingPageId='${pItem.id}';render();requestAnimationFrame(()=>document.getElementById('inlinePageInput')?.focus())" title="双击原地改名">${esc(pItem.name)}</button>`
          ).join('')}
          <button class="btn btn-xs btn-ghost" onclick="addCanvasPage()">${ic('plus','ic-sm')} 新建页</button>
          <span style="margin-left:auto;font-size:11.5px;color:var(--muted-foreground)">点击组件在右侧配置绑定、样式与联动 · 拖右下角调列宽</span>
        </div>` : `<div class="canvas-single-bar" data-canvas-single-bar>
          <button class="btn btn-xs btn-ghost" onclick="addCanvasPage()" title="默认单页隐藏页签栏，新增第二页起显示页签栏">${ic('plus','ic-sm')} 新增页签</button>
          <span style="font-size:11.5px;color:var(--muted-foreground)">单页自动隐藏页签栏 · 点击组件在右侧展开属性配置 · 拖右下角调列宽</span>
        </div>`) : ''}
        <div class="canvas-scroll scroll" onclick="if(event.target===this&&!UI.previewMode){closeRightPropPanel()}">
          ${renderEditorCanvas(b)}
        </div>
      </section>
      ${hasProp ? `<aside class="prop-pane anim-drawer" aria-label="组件属性配置">${renderPropertyPanelContent(b, 'closeRightPropPanel()')}</aside>` : ''}
    </div>

    ${hasProp ? `<button class="btn btn-primary btn-sm mobile-prop-fab" onclick="UI.mobilePropOpen=true;render()">${ic('sliders','ic-sm')} 组件属性</button>` : ''}
    ${hasProp && UI.mobilePropOpen ? `<div class="mobile-sheet-mask" onclick="UI.mobilePropOpen=false;render()">
      <div class="mobile-sheet" onclick="event.stopPropagation()">${renderPropertyPanelContent(b, 'UI.mobilePropOpen=false;render()')}</div>
    </div>` : ''}
  </div>`;
}


function selectCanvasTile(id, e) { if (e) e.stopPropagation(); getBoard().selectedTileId = id; UI.propErr = ''; render(); }
function closeRightPropPanel() { getBoard().selectedTileId = null; UI.propErr = ''; UI.mobilePropOpen = false; render(); }
function handleTileDrop(targetTileId) {
  UI.dragOverTileId = null; UI.dragOverCanvas = false;
  if (UI.draggingNewType) { addComponentToCanvas(UI.draggingNewType, targetTileId); UI.draggingNewType = null; }
  else if (UI.draggingTileId) { moveTile(UI.draggingTileId, targetTileId); UI.draggingTileId = null; }
}
function editorSetArea(val) { const b = getBoard(); setFilterState(b, getActivePage(b), { area: val }); }
function editorSetSearch(val) { const b = getBoard(); setFilterState(b, getActivePage(b), { search: val }); }
function editorToggleCrossFilter(dim, key) {
  const b = getBoard(), pg = getActivePage(b), st = getFilterState(b, pg);
  if (dim === '月份') {
    const next = st.month === key ? '全部' : key;
    setFilterState(b, pg, { month: next });
    toast(next === '全部' ? '已取消月份联动筛选' : `已按月份联动筛选：${next}（再次点击取消）`);
  } else if (dim === '订单号') {
    const next = st.orderId === key ? '全部' : key;
    setFilterState(b, pg, { orderId: next });
    toast(next === '全部' ? '已取消订单联动筛选' : `已按订单联动筛选：${next}（再次点击取消）`);
  } else {
    const next = st.area === key ? '全部' : key;
    setFilterState(b, pg, { area: next });
    toast(next === '全部' ? '已取消区域联动筛选' : `已按区域联动筛选：${next}（再次点击取消）`);
  }
}
function editorResetFilters(defaultArea = '全部') {
  const b = getBoard();
  setFilterState(b, getActivePage(b), { area: defaultArea, month: '全部', orderId: '全部', search: '' });
}
function switchNextPage() {
  const b = getBoard();
  const idx = b.pages.findIndex(x => x.id === b.activePageId);
  b.activePageId = b.pages[(idx + 1) % b.pages.length].id;
  b.selectedTileId = null; render();
}


function renderSavedOrGuest(isGuest) {
  let b = null, p = null, src = null, sh = null;

  if (isGuest) {
    // 严禁任何静默回退与信息泄露：使用唯一裁决 getShareRuntimeState
    sh = findShareStrict(UI.activeShareId);
    if (!sh) {
      return renderGuestBlockedShell('访问失败', '分享链接已失效或不存在', '该只读分享链接不可用，请联系分享人重新创建。系统不会回退展示其他页面或版本。');
    }
    const st = getShareRuntimeState(sh);
    if (st.status === 'ended') {
      // 决策记录第四节：不显示看板名称，也不说明是撤销、归档、到期还是失权！
      return renderGuestBlockedShell('链接已失效', '分享链接已永久失效', '该只读分享链接已不可用（永久失效，无法恢复或延期），请联系分享人重新创建新的分享链接。');
    }
    if (st.status === 'missing') {
      return renderGuestBlockedShell('版本不存在', `访问失败 · 指定版本 V${sh.version} 不存在`, `该分享严格绑定版本 V${sh.version}，但对应正式版本不存在。系统已直接拒绝访问，绝不回退展示其他版本。`);
    }
    if (st.status === 'paused') {
      return renderGuestBlockedShell('维护中', '数据源临时维护中（已暂停访问）', '当前看板依赖的数据源正由管理员维护，系统已暂时清空数据并暂停取数。维护结束后原链接将自动恢复，无需重新分享。', 'warn', 'wrench');
    }
    if (st.status === 'detached') {
      return renderGuestBlockedShell('暂无数据', '绑定版本已解除数据文件关联', '该分享绑定的正式版本已解除原数据文件绑定，暂无法取数展示。系统不会改用其他版本。');
    }
    b = findBoardStrict(sh.boardId);
    p = findVersionStrict(b, sh.version);
    src = findSourceStrict(sh.sourceId);
    if (st.status === 'locked') {
      return `<div class="shell"><header class="topbar"><div class="brand-btn">${LOGO_SVG(30)}<span class="brand-title">Tao Agent</span></div><span class="badge badge-danger">暂停尝试</span><div class="topbar-spacer"></div><button class="btn btn-sm" onclick="exitGuest()">退出访客预览</button></header>
        <div class="main-stage" style="display:grid;place-items:center;padding:24px"><div class="panel-card" style="max-width:440px;width:100%;padding:28px;text-align:center;align-items:center;gap:12px" data-share-locked-card>
          <div style="width:52px;height:52px;border-radius:14px;background:var(--as-danger-bg);color:var(--as-danger-ink);display:grid;place-items:center">${ic('lock','ic-lg')}</div>
          <h2 style="margin:0;font-size:18px;font-weight:730">密码连续输错 5 次，暂停尝试 ${st.mins} 分钟</h2>
          <p style="margin:0;font-size:13px;color:var(--muted-foreground);line-height:1.6">当前访问者在该链接上触发了密码保护限次（SHARE_LOCKED），请 ${st.mins} 分钟后再试。此限制按访问者隔离，<b>不影响其他访问者正常访问</b>。</p>
          <div style="display:flex;gap:8px;margin-top:4px">
            <button class="btn btn-sm" onclick="findShareStrict('${sh.id}').visitorLockedUntil=0;findShareStrict('${sh.id}').visitorFailCount=0;render()">模拟 15 分钟后解锁</button>
            <button class="btn btn-sm btn-primary" onclick="exitGuest()">返回工作区</button>
          </div>
        </div></div></div>`;
    }
    if (sh.pw && !UI.guestPassed) {
      const remain = Math.max(0, 5 - (sh.visitorFailCount || 0));
      return `<div class="shell"><header class="topbar"><div class="brand-btn">${LOGO_SVG(30)}<span class="brand-title">Tao Agent</span></div><span class="badge badge-primary">加密只读分享</span><div class="topbar-spacer"></div><button class="btn btn-sm" onclick="exitGuest()">退出访客预览</button></header>
        <div class="main-stage" style="display:grid;place-items:center;padding:24px"><div class="panel-card" style="max-width:420px;width:100%;padding:26px;gap:14px" data-share-pw-gate>
          <div style="display:flex;align-items:center;gap:10px"><div style="width:40px;height:40px;border-radius:11px;background:var(--accent);color:var(--primary);display:grid;place-items:center">${ic('lock','ic-lg')}</div><div><h2 style="margin:0;font-size:17px">请输入分享访问密码</h2><div style="font-size:12px;color:var(--muted-foreground)">密码校验前隐藏看板名称 · 连续错 5 次暂停 15 分钟</div></div></div>
          <input class="input" type="password" data-focus-key="guest_pw" placeholder="请输入 8 位以上分享密码（演示：${esc(sh.pw)}）" value="${esc(UI.guestPass)}" oninput="UI.guestPass=this.value" onkeydown="if(event.key==='Enter')verifyGuestPw()">
          ${UI.guestErr ? `<div class="alert alert-danger" style="padding:8px 10px;font-size:12.5px">${esc(UI.guestErr)}（剩余尝试 ${remain} 次）</div>` : ''}
          <button class="btn btn-primary" onclick="verifyGuestPw()">验证并只读查看</button>
        </div></div></div>`;
    }
  } else {
    b = findBoardStrict(UI.activeSaved?.boardId);
    p = findVersionStrict(b, UI.activeSaved?.ver);
    if (!b || !p) {
      return `<div class="shell">${renderTopbar('studio')}<div class="workspace-body">${renderSidebar()}<main class="main-stage" style="display:grid;place-items:center;padding:24px">
        <div class="panel-card" style="max-width:460px;width:100%;padding:30px;text-align:center;align-items:center;gap:12px">
          <div style="width:54px;height:54px;border-radius:14px;background:var(--as-danger-bg);color:var(--as-danger-ink);display:grid;place-items:center">${ic('shieldAlert','ic-lg')}</div>
          <h2 style="margin:0;font-size:18px;font-weight:730">访问失败 · 指定版本 V${UI.activeSaved?.ver ?? '?'} 不存在</h2>
          <p style="margin:0;font-size:13.5px;color:var(--muted-foreground)">未找到请求打开的正式版本，系统不会回退展示其他版本。</p>
          <button class="btn btn-primary" onclick="UI.screen='boards';render()">返回我的看板</button>
        </div>
      </main></div></div>`;
    }
    src = findSourceStrict(p.sourceId);
  }

  const prob = checkPlanProblem(p, isGuest), res = !prob ? executePlan(p) : null;
  const allowAreas = isGuest && sh.area !== '全部' ? [sh.area] : ['全部','甲区','乙区'];
  if (!allowAreas.includes(UI.savedArea)) UI.savedArea = allowAreas[0];
  const allowDetail = p.detail && src && src.detailOpen && (!isGuest || sh.detail);
  const drillDenied = UI.savedDrill && !allowDetail;

  const savedPages = p.pages || [{ id:'pg0', name:'总览', tiles: createDefaultTiles(p.title, p.qIndex, p.layout, p.detail) }];
  const curSavedPg = savedPages[UI.savedPageIdx] || savedPages[0];

  let bodyHtml = '';
  if (prob || res?.fail || drillDenied) {
    const title = drillDenied ? '明细下钻权限已收紧或未授权' : res?.fail ? '独立核对未通过，停止展示受影响结果' : prob.title;
    const desc = drillDenied ? '当前分享凭据或源授权不允许下钻订单明细。' : res?.fail ? '后端独立基准复验失败，已阻止展示。' : prob.msg;
    bodyHtml = `<div class="panel-card" style="padding:30px;max-width:640px;margin:24px auto;text-align:center;align-items:center;gap:12px">
      <div style="width:52px;height:52px;border-radius:14px;background:var(--as-danger-bg);color:var(--as-danger-ink);display:grid;place-items:center">${ic('shieldAlert','ic-lg')}</div>
      <h2 style="margin:0;font-size:18px">${esc(title)}</h2><p style="margin:0;font-size:13.5px;color:var(--muted-foreground)">${esc(desc)}</p>
      <div style="display:flex;gap:8px;margin-top:6px"><button class="btn btn-primary" onclick="UI.savedDrill='';render()">${ic('refresh','ic-sm')} 重新复验</button></div>
    </div>`;
  } else {
    const allRows = buildPageRows(p, res, curSavedPg);
    const savedFlt = { area: UI.savedArea, month: UI.savedMonth || '全部', orderId: UI.savedOrderId || '全部', search: UI.savedSearch };
    const filtered = allRows.filter(x =>
      (savedFlt.area === '全部' || x.area === savedFlt.area) &&
      (savedFlt.month === '全部' || x.month === savedFlt.month) &&
      (savedFlt.orderId === '全部' || x.id === savedFlt.orderId) &&
      (!savedFlt.search.trim() || x.id.toLowerCase().includes(savedFlt.search.toLowerCase()) || x.area.includes(savedFlt.search))
    );

    const ctx = {
      b, page: curSavedPg, p, src, res, allRows,
      editable: false, isGuest, allowAreas, allowDetail,
      fltState: savedFlt,
      onAreaChange: isGuest ? 'guestSetArea' : 'savedSetArea',
      onSearchChange: 'savedSetSearch',
      onCrossFilter: isGuest ? 'guestToggleCrossFilter' : 'savedToggleCrossFilter',
      onResetFilter: isGuest ? 'guestResetFilters' : 'savedResetFilters',
      onDrill: isGuest ? 'guestDrill' : 'savedDrill'
    };

    bodyHtml = `<div class="canvas-inner anim-view">
      ${!S.aiEnabled && !isGuest ? `<div class="alert alert-ok"><div class="alert-head">${ic('cpu','ic-sm')} 独立复用验证模式 · AI 模型与 Agent Worker 已停用</div><div style="font-size:12.5px">由 Django Web 直接按 V${p.version} 三类定义向「${esc(src.name)}」真实重查，<b>模型调用 0 次</b>。</div></div>` : ''}
      ${!isGuest && src.type==='excel' && src.fileVer > p.fileVer ? `<div class="alert alert-warn"><div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">
        <div><div class="alert-head">${ic('sheet','ic-sm')} 文件版本隔离：当前读取绑定版本 F${p.fileVer}（管理员已登记新版 F${src.fileVer}）</div><div style="font-size:12.5px">绝不把旧文件冒充最新数据。如需切用 F${src.fileVer} 请换绑复验。</div></div>
        <button class="btn btn-sm btn-primary" onclick="rebindExcelAndRevise('${b.id}')">换绑 F${src.fileVer} 并复验</button>
      </div></div>` : ''}

      <div class="panel-card" style="flex-direction:row;align-items:center;gap:10px;flex-wrap:wrap;padding:11px 16px">
        <span class="badge badge-primary">正式版本 V${p.version}</span>
        <span class="badge badge-ok">${ic('cpu','ic-sm')} Django Web 直查 · 模型调用 0 次</span>
        <span class="badge">${src.type==='excel'?`Excel 绑定 F${p.fileVer} / 最新 F${src.fileVer}`:`实时数据库 · ${res.readTime} 读取`}</span>
        ${savedPages.length > 1 ? `<div class="seg-tabs" style="margin-left:8px">${savedPages.map((sp, si) => `<button class="seg-tab ${si===UI.savedPageIdx?'active':''}" onclick="UI.savedPageIdx=${si};UI.savedDrill='';render()">${esc(sp.name)}</button>`).join('')}</div>` : ''}
        <div style="margin-left:auto;display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn btn-sm btn-primary" onclick="refreshSaved(${isGuest})">${ic('refresh','ic-sm')} 刷新重查</button>
          ${!isGuest ? `<button class="btn btn-sm" onclick="UI.modal='auditLogs';render()">${ic('fileText','ic-sm')} 执行审计 (${myLogs().length})</button>` : ''}
        </div>
      </div>

      ${UI.savedDrill ? `<div class="panel-card" style="gap:12px">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
          <button class="btn btn-sm" onclick="UI.savedDrill='';render()">${ic('arrowLeft','ic-sm')} 返回汇总（保留原筛选：${UI.savedArea}）</button>
          <strong style="font-size:15px">${UI.savedDrill} · 订单明细下钻</strong>
          <span class="badge badge-ok">明细权限复验通过</span>
        </div>
        <div class="table-wrap"><table class="data-table">
          <thead><tr><th>订单号</th><th>区域</th><th>下单金额</th><th>关联退款明细</th><th style="text-align:right">实收净额</th></tr></thead>
          <tbody>${filtered.filter(x => x.area === UI.savedDrill).map(x => `<tr><td style="font-family:var(--font-mono);font-weight:650">${x.id}</td><td>${x.area}</td><td>¥${x.price}</td><td>${x.refunds.length?x.refunds.map(r=>'¥'+r).join(' + '):'无退款'}</td><td style="text-align:right;font-weight:700">¥${x.net}</td></tr>`).join('')}</tbody>
        </table></div>
      </div>` : `<div class="grid-12">${curSavedPg.tiles.map(t => renderEqualTile(t, ctx)).join('')}</div>`}
    </div>`;
  }

  if (isGuest) {
    return `<div class="shell">
      <header class="topbar">
        <div class="brand-btn">${LOGO_SVG(30)}<span class="brand-title">Tao Agent</span></div>
        <span class="badge badge-primary">只读分享 · 绑定 V${sh.version}</span>
        <span class="badge">允许范围：${sh.area} · ${sh.detail?'含明细':'仅汇总'}</span>
        <div class="topbar-spacer"></div>
        <button class="btn btn-sm btn-soft" onclick="exitGuest()">${ic('x','ic-sm')} 退出访客视角</button>
      </header>
      <div class="main-stage scroll" style="padding:20px clamp(16px,3vw,36px)">${bodyHtml}</div>
    </div>`;
  }

  return `<div class="shell">
    ${renderTopbar('studio')}
    <div class="workspace-body">
      ${renderSidebar()}
      <main class="main-stage">
        <div class="config-bar" style="height:48px">
          <button class="btn btn-sm btn-ghost" onclick="UI.screen='boards';render()">${ic('arrowLeft','ic-sm')} 返回看板列表</button>
          <span class="topbar-sep"></span>
          <strong style="font-size:14px">${esc(b.name)}</strong>
          <span class="badge badge-primary">V${p.version} 无模型运行态</span>
          <div style="margin-left:auto;display:flex;gap:8px">
            <button class="btn btn-sm" onclick="enterBoard('${b.id}')">${ic('pen','ic-sm')} 返回低代码编辑器另存新版</button>
            <div class="pop-wrap">
              <button class="btn btn-sm btn-soft" onclick="togglePop('share',event)">${ic('share','ic-sm')} 分享设置</button>
              ${UI.popover==='share'?renderSharePopover(b):''}
            </div>
          </div>
        </div>
        <div class="scroll" style="flex:1;min-height:0;padding:18px 24px">${bodyHtml}</div>
      </main>
    </div>
  </div>`;
}


function enterBoard(id) { S.role = 'biz'; UI.activeBoardId = id; UI.screen = 'editor'; UI.railTab = 'chat'; UI.sideCollapsed = false; UI.previewMode = false; UI.mobilePropOpen = false; UI.popover = null; render(); }
function openSavedPage(boardId, ver) { UI.activeSaved = { boardId, ver }; UI.savedPageIdx = 0; UI.savedArea = '全部'; UI.savedMonth = '全部'; UI.savedOrderId = '全部'; UI.savedSearch = ''; UI.savedDrill = ''; UI.screen = 'saved'; UI.popover = null; render(); }

function savedSetArea(val) { UI.savedArea = val; UI.savedDrill = ''; logZeroAiQuery(false, '筛选 ' + val); render(); }

function savedSetSearch(val) { UI.savedSearch = val; render(); }
function savedToggleCrossFilter(dim, key) {
  UI.savedDrill = '';
  if (dim === '月份') { UI.savedMonth = UI.savedMonth === key ? '全部' : key; logZeroAiQuery(false, '月份联动 ' + UI.savedMonth); }
  else if (dim === '订单号') { UI.savedOrderId = UI.savedOrderId === key ? '全部' : key; logZeroAiQuery(false, '订单联动 ' + UI.savedOrderId); }
  else { UI.savedArea = UI.savedArea === key ? '全部' : key; logZeroAiQuery(false, '区域联动 ' + UI.savedArea); }
  render();
}

function savedResetFilters(defaultArea = '全部') { UI.savedArea = defaultArea; UI.savedMonth = '全部'; UI.savedOrderId = '全部'; UI.savedSearch = ''; UI.savedDrill = ''; render(); }

function savedDrill(area) { UI.savedDrill = area; logZeroAiQuery(false, '下钻 ' + area + ' 明细'); render(); }

function refreshSaved(isGuest) { logZeroAiQuery(isGuest, '刷新重查 · ' + UI.savedArea); toast('已完成真实重查与独立核对（模型调用 0 次）'); render(); }

function logZeroAiQuery(isGuest, actionText) {
  const sh = isGuest ? findShareStrict(UI.activeShareId) : null;
  if (isGuest && (!sh || sh.revoked || sh.expiry <= Date.now())) return;
  const b = findBoardStrict(isGuest ? sh.boardId : UI.activeSaved?.boardId);
  const p = findVersionStrict(b, isGuest ? sh.version : UI.activeSaved?.ver);
  if (!b || !p) return;
  const src = findSourceStrict(p.sourceId);
  if (!src) return;
  const res = executePlan(p);
  const filtered = res.items.map((x, i) => ({ ...x, net: res.mainNet[i] })).filter(x => UI.savedArea === '全部' || x.area === UI.savedArea);
  S.execLogs.unshift({
    time: res.readTime, actor: isGuest ? '分享访客' : `${currentUser().name}（无模型重查）`, uid: isGuest ? ownerOf(b) : S.userId,
    ver: 'V' + p.version,
    source: `${src.name} · ${src.type==='excel'?'Excel F'+p.fileVer:'MySQL 只读'}`,
    params: `${p.time} · ${actionText}`,
    value: fmtVal(p, computeTotal(p, filtered, filtered.map(x => x.net))),
    check: res.fail ? '核对失败' : '独立核对通过', aiCalls: 0
  });
}


function startBoardRename(id) { UI.renamingBoardId = id; render(); requestAnimationFrame(() => { const inp = document.getElementById('inlineTitleInput'); if (inp) { inp.focus(); inp.select(); } }); }
function commitBoardRename(val) { const b = findBoardStrict(UI.renamingBoardId); if (b && val.trim()) b.name = val.trim(); UI.renamingBoardId = null; render(); }

TAO_PROTO.registerModal('confirmArchive', () => {
  const d = UI.modalData || {}, b = findBoardStrict(d.boardId);
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card" style="width:min(94vw,490px)" data-confirm-archive-modal onclick="event.stopPropagation()">
      <div class="modal-head"><strong>确认归档看板</strong><button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:12px">
        <div style="font-size:13.5px">确认归档看板「<b>${esc(b?.name || '')}</b>」吗？（看板无删除与自动清理，归档后随时可恢复）</div>
        <ul class="confirm-impact-list">
          <li>草稿、全部 <b>${b?.versions?.length || 0}</b> 个不可变历史版本与对话会话将<b>长期保留</b>；</li>
          <li style="color:${d.activeShareCount?'var(--as-danger-ink)':'inherit'}">名下 <b>${d.activeShareCount || 0} 条有效分享链接将立即永久失效</b>，日后恢复看板也不会复活旧链接；</li>
          <li>归档不会解除对 Excel / CSV 文件的引用保护。</li>
        </ul>
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="UI.modal=null;render()">取消</button>
        <button class="btn btn-danger" data-confirm-archive-btn onclick="confirmArchiveBoard()">${ic('archive','ic-sm')} 确认归档</button>
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModal('confirmRestore', () => {
  const b = findBoardStrict(UI.modalData?.boardId);
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card" style="width:min(94vw,470px)" data-confirm-restore-modal onclick="event.stopPropagation()">
      <div class="modal-head"><strong>确认恢复已归档看板</strong><button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:10px;font-size:13px">
        <div>确认将「<b>${esc(b?.name || '')}</b>」恢复至活跃看板列表吗？</div>
        <div class="alert alert-info" style="font-size:12.5px">全部草稿、历史版本与对话会话将完整恢复；原归档时永久失效的分享链接<b>不会恢复</b>，如需对外分享请重新创建新链接。</div>
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="UI.modal=null;render()">取消</button>
        <button class="btn btn-primary" data-confirm-restore-btn onclick="confirmRestoreBoard()">${ic('rotateCcw','ic-sm')} 确认恢复</button>
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModule('07', '看板编辑与复用');
