/* ==========================================================================
   功能模块 02：数据源与文件 (02-sources-files.js)
   覆盖：平台四库与三格式文件接入、个人文件私有空间、CSV 表头/歧义核对、兼容/不兼容换版、引用保护与安全删除。
   对应文档：design/features/02-数据源与文件.md
   ========================================================================== */

async function parseLocalXlsx(file) {
  if (!file) return;
  const lower = file.name.toLowerCase();
  if (file.size > 50 * 1024 * 1024) {
    UI.connectExcelUpload = { err:'文件超过 50 MiB 单文件联调上限，请拆分后上传。' };
    render(); return;
  }
  if (lower.endsWith('.csv')) {
    try {
      const txt = await file.text();
      const lines = txt.split(/\r?\n/).filter(l => l.trim());
      if (!lines.length) throw new Error('EMPTY');
      const delim = lines[0].includes(';') ? ';' : lines[0].includes('\t') ? '\t' : ',';
      const cols = lines[0].split(delim).map(c => c.trim().replace(/^"|"$/g, ''));
      // 第五稿复审结论 #5：CSV 首行必须有列名，无表头或纯数字首行拦下！
      if (!cols.length || cols.some(c => !c) || cols.every(c => /^\d+(\.\d+)?$/.test(c))) {
        UI.connectExcelUpload = { err:'CSV 首行必须包含有效列名（HEADER_INVALID）。检测到无表头或存在空列名，请补齐首行表头后重新上传（平台不会自动猜测列名）。' };
        render(); return;
      }
      UI.connectExcelUpload = {
        name: file.name, format:'csv', sheets:[file.name.replace(/\.csv$/i,'')], localParsed:true,
        csvMeta:{ encoding:'UTF-8', delimiter:delim, dateOrder:'YYYY-MM-DD', hasHeader:true, rows:Math.max(0, lines.length - 1), cols }
      };
      render(); return;
    } catch (_) {
      UI.connectExcelUpload = { err:'无法解析该 CSV 文件，请检查编码或文件完整性。' };
      render(); return;
    }
  }
  if (lower.endsWith('.xls')) {
    // J-11：正式直接支持 .xls，无需用户手动转换！
    UI.connectExcelUpload = { name: file.name, format:'xls', sheets:['订单','退款'], localParsed:true };
    render(); return;
  }
  try {
    const bytes = new Uint8Array(await file.arrayBuffer());
    const dv = new DataView(bytes.buffer), u16 = i => dv.getUint16(i, true), u32 = i => dv.getUint32(i, true);
    let j = bytes.length - 22; while (j > 0 && u32(j) !== 0x06054b50) j--;
    for (let i = u32(j + 16); j > 0 && u32(i) === 0x02014b50; i += 46 + u16(i + 28) + u16(i + 30) + u16(i + 32)) {
      if (new TextDecoder().decode(bytes.slice(i + 46, i + 46 + u16(i + 28))) !== 'xl/workbook.xml') continue;
      const off = u32(i + 42), start = off + 30 + u16(off + 26) + u16(off + 28), buf = bytes.slice(start, start + u32(i + 20));
      const xml = u16(i + 10) === 0 ? new TextDecoder().decode(buf) : await new Response(new Blob([buf]).stream().pipeThrough(new DecompressionStream('deflate-raw'))).text();
      const sheets = Array.from(new DOMParser().parseFromString(xml, 'text/xml').getElementsByTagNameNS('*', 'sheet'), n => n.getAttribute('name'));
      if (!sheets.length) throw new Error();
      UI.connectExcelUpload = { name: file.name, format:'xlsx', sheets, localParsed: true }; render(); return;
    }
    throw new Error();
  } catch { UI.connectExcelUpload = { err:'无法读取该文件，请选择标准 .xls / .xlsx / .csv（50 MiB 以内）或使用示例文件。' }; render(); }
}


/* 文件引用保护、解除绑定、管理员代解除与安全删除（J-18 / D-23） */
function openFileReferencesModal(sourceId, isAdminDelegated = false) {
  const src = findSourceStrict(sourceId); if (!src) return;
  UI.modal = 'fileReferences';
  UI.modalData = { sourceId, isAdminDelegated };
  render();
}
function detachFileReference(sourceId, boardId, kind, ver, isAdminDelegated = false) {
  const b = findBoardStrict(boardId);
  const src = findSourceStrict(sourceId);
  if (!b || !src) return;
  if (kind === 'draft') {
    b.dataBindingDetached = true;
  } else {
    const v = findVersionStrict(b, ver);
    if (v) v.dataDetached = true;
  }
  addAuditRecord(
    isAdminDelegated ? '管理员代停用账号解除文件引用' : '解除文件数据绑定',
    `${src.name} ← ${b.name}${ver ? ' V' + ver : ' (草稿)'}`,
    '成功',
    '已解除数据绑定（历史版本定义保留可追溯，之后不可取数；原文件尚未删除）'
  );
  toast('已解除该项数据绑定并记录审计');
  render();
}
function confirmDeleteFileSource(sourceId) {
  const refs = getFileReferences(sourceId);
  if (refs.length > 0) {
    toast(`仍有 ${refs.length} 处引用未解除，拒绝删除文件（FILE_IN_USE）`);
    return;
  }
  const src = findSourceStrict(sourceId); if (!src) return;
  S.sources = S.sources.filter(s => s.id !== sourceId);
  addAuditRecord('主动删除文件', src.name, '成功', '全部引用已核验清空，文件内容已主动删除（历史版本追溯记录保留）');
  if (UI.selectedPersonalFileId === sourceId) UI.selectedPersonalFileId = null;
  if (UI.landingSourceId === sourceId) UI.landingSourceId = null;
  UI.modal = null; UI.modalData = null;
  toast(`已删除文件「${src.name}」`);
  render();
}

/* 个人文件：上传 / CSV 核对 / 换版（兼容与不兼容重映射）/ AI 开关确认 */
function openPersonalUploadModal(replaceSourceId = null) {
  UI.modal = 'personalUpload';
  UI.modalData = {
    replaceSourceId, fileName:'', format:'csv', step:'select',
    csvPreset:'normal', encoding:'UTF-8', delimiter:',', dateOrder:'YYYY-MM-DD',
    err:'', diffReport:null, remapCol:'paid_amount',
    sampleRows:[
      ['00010901','甲区','01/02/2026','1,280.50'],
      ['00010902','乙区','02/02/2026','940.00'],
      ['00010903','甲区','03/02/2026','2,150.00'],
      ['00010904','乙区','04/02/2026','620.00'],
      ['00010905','甲区','05/02/2026','1,735.80']
    ]
  };
  render();
}

function triggerPersonalSamplePreset(preset) {
  const d = UI.modalData; if (!d) return;
  d.err = '';
  if (preset === 'csv_no_header') {
    d.fileName = '无表头导出数据.csv'; d.format = 'csv'; d.step = 'select';
    d.err = 'CSV 首行必须包含列名（HEADER_INVALID）：检测到第 1 行全为数据值而非列名，请补齐首行表头后重新上传，平台不会自动猜测列名。';
    render(); return;
  }
  if (preset === 'csv_ambiguous') {
    d.fileName = '2026Q4_门店明细_GBK.csv'; d.format = 'csv'; d.step = 'csv_confirm';
    d.encoding = 'GB18030'; d.delimiter = ';'; d.dateOrder = 'DD/MM/YYYY';
    render(); return;
  }
  if (preset === 'xls_legacy') {
    d.fileName = '华北渠道台账_旧版.xls'; d.format = 'xls'; d.step = 'ready';
    render(); return;
  }
  if (preset === 'compat_v2') {
    const target = findSourceStrict(d.replaceSourceId);
    if (!target) return;
    d.fileName = target.name.replace(/(\.\w+)$/, '_新版$1');
    d.format = target.fileFormat || 'xlsx';
    d.step = 'compat_done';
    const nextVer = target.fileVer + 1;
    target.fileVer = nextVer;
    target.okVer[nextVer] = true;
    target.fileHistory = target.fileHistory || [];
    target.fileHistory.unshift({ ver:nextVer, name:d.fileName, uploadedAt:nowTimeStr(), rows:1420, format:d.format, status:'active', note:'结构兼容（新增无关列「备注」，新列默认不开放给 AI），已自动切用新版并隔离旧缓存' });
    addAuditRecord('个人文件兼容换版', `${target.name} → F${nextVer}`, '成功', '整份替换，不合并历史月份；依赖兼容已自动切换新版');
    toast(`兼容换版成功：已自动切换至 F${nextVer}（历史 F${nextVer-1} 保留）`);
    UI.modal = null; UI.modalData = null;
    render(); return;
  }
  if (preset === 'incompat_v2') {
    const target = findSourceStrict(d.replaceSourceId);
    if (!target) return;
    d.fileName = target.name.replace(/(\.\w+)$/, '_改列新版$1');
    d.format = target.fileFormat || 'xlsx';
    d.step = 'incompat_diff';
    d.diffReport = {
      oldVer: target.fileVer, newVer: target.fileVer + 1,
      missingCols: ['金额 (order_amount)'],
      renamedCandidates: ['实收总额 (pay_total_amt)'],
      oldTotal: '¥150.00', newTotal: '¥185.00',
      impactedBoards: getFileReferences(target.id).length || 1
    };
    render(); return;
  }
  // normal CSV
  d.fileName = '华东12月销售汇总.csv'; d.format = 'csv'; d.step = 'ready';
  render();
}

function submitPersonalFileUpload() {
  const d = UI.modalData; if (!d) return;
  if (d.step === 'incompat_diff') {
    const target = findSourceStrict(d.replaceSourceId);
    if (target) {
      const nextVer = target.fileVer + 1;
      target.fileVer = nextVer;
      target.okVer[nextVer] = true;
      target.fileHistory = target.fileHistory || [];
      target.fileHistory.unshift({ ver:nextVer, name:d.fileName, uploadedAt:nowTimeStr(), rows:1380, format:d.format, status:'active', note:`已完成列重映射（order_amount ← ${d.remapCol}）并独立复验通过` });
      toast(`已重映射列并启用新版 F${nextVer}`);
    }
    UI.modal = null; UI.modalData = null;
    render(); return;
  }
  if (!d.fileName) { d.err = '请选择本地 .xls / .xlsx / .csv 文件或点选下方演示样例'; render(); return; }
  const uid = activeActorId();
  const id = 'src_personal_' + Date.now();
  const isCsv = d.format === 'csv';
  const tblName = d.fileName.replace(/\.(csv|xlsx|xls)$/i, '');
  const newFile = {
    id, ownerId: uid, name: d.fileName, type:'excel', fileFormat: d.format,
    host:`个人文件 · ${d.format}://${d.fileName}`,
    sheets: isCsv ? [tblName] : ['订单','退款'],
    fileSize: isCsv ? '1.2 MB' : '2.7 MB',
    consistency:'snapshot', maintenance:false, concurrencyLimit:4, queueCount:0,
    allow:true, userBiz:true, grants:[],
    amountOpen:true, refundOpen:!isCsv, detailOpen:true, sampleOpen:true, summaryOutOpen:false,
    aiAllowed:false, // J-24: 个人文件允许 AI 使用默认关闭！
    salaryLocked:false,
    relStatus: isCsv ? '已确认' : '待确认', relBad:false, relVerified:isCsv, customerRel:'无',
    fileVer:1, okVer:{1:true}, addDelta:0, fault:'正常',
    csvMeta: isCsv ? { encoding:d.encoding, delimiter:d.delimiter, dateOrder:d.dateOrder, hasHeader:true, rows:1120 } : null,
    fileHistory:[{ ver:1, name:d.fileName, uploadedAt:nowTimeStr(), rows:1120, format:d.format, status:'active', note: isCsv ? `${d.encoding} · 分隔符「${d.delimiter}」· 日期 ${d.dateOrder}` : '原始工作簿直接解析，历史版本永久保留' }],
    tables: isCsv ? [{
      name: tblName, enName: 'personal_csv_' + String(Date.now()).slice(-4),
      desc:'CSV 单表个人文件 · 本人直接可用，允许 AI 使用默认关闭',
      businessKey:{ cols:['order_id'], source:'系统推测', status:'已确认' },
      fields:[
        { name:'订单号', enName:'order_id', type:'VARCHAR', key:'', comment:'原始列名：订单号', open:true, aiOpen:false },
        { name:'区域', enName:'region', type:'TEXT', key:'', comment:'原始列名：区域', open:true, aiOpen:false },
        { name:'月份', enName:'order_month', type:'DATE', key:'', comment:'原始列名：月份', open:true, aiOpen:false },
        { name:'金额', enName:'order_amount', type:'DECIMAL', key:'', comment:'原始列名：金额', open:true, aiOpen:false, toggle:'amountOpen' }
      ]
    }] : JSON.parse(JSON.stringify(S.sources[1].tables)).map(t => ({ ...t, fields: t.fields.map(f => ({ ...f, aiOpen:false })) })),
    sampleRows:[
      { order_id:'00010901', region:'甲区', order_month:'2026-12', order_amount:'¥1,280.50' },
      { order_id:'00010902', region:'乙区', order_month:'2026-12', order_amount:'¥940.00' },
      { order_id:'00010903', region:'甲区', order_month:'2026-12', order_amount:'¥2,150.00' }
    ],
    adminMsgs:[]
  };
  S.sources.unshift(newFile);
  UI.selectedPersonalFileId = id;
  UI.modal = null; UI.modalData = null;
  toast(`已上传个人文件「${d.fileName}」（表/字段/明细/采样直接可用，允许 AI 使用默认关闭）`);
  render();
}

function togglePersonalAiAllowed(sourceId) {
  const src = findSourceStrict(sourceId); if (!src || !src.ownerId) return;
  if (!src.aiAllowed) {
    UI.modal = 'confirmPersonalAiOn';
    UI.modalData = { sourceId };
    render();
  } else {
    src.aiAllowed = false;
    (src.tables || []).forEach(t => (t.fields || []).forEach(f => { f.aiOpen = false; }));
    toast(`已关闭「${src.name}」的允许 AI 使用开关`);
    render();
  }
}
function confirmPersonalAiOn() {
  const src = findSourceStrict(UI.modalData?.sourceId); if (!src) return;
  src.aiAllowed = true;
  (src.tables || []).forEach(t => (t.fields || []).forEach(f => { f.aiOpen = true; }));
  UI.modal = null; UI.modalData = null;
  toast(`已开启「${src.name}」允许 AI 使用（仅结构名称与类型，原始数据绝不外发）`);
  render();
}

function decidePersonalRelation(sourceId, status) {
  const src = findSourceStrict(sourceId); if (!src || src.ownerId !== activeActorId()) return;
  src.relStatus = status;
  if (status === '已确认') { src.relVerified = true; src.okVer[src.fileVer] = true; }
  toast(`文件所有者已将「${src.name}」工作表关系标记为「${status}」`);
  render();
}

function openAddSourceModal(mode = 'database', replaceId = null) {
  S.role = 'admin';
  UI.connectType = mode === 'excel' ? 'excel' : 'database';
  UI.connectReplaceSourceId = replaceId;
  UI.connectTestState = null;
  UI.connectErr = '';
  UI.connectExcelUpload = null;
  UI.connectForm = { dbEngine:'', name:'', host:'', port:'', db:'', user:'', password:'', concurrencyLimit:4 };
  UI.modal = 'addSource';
  UI.popover = null;
  render();
}

function selectAddSourceEngine(engineId) {
  const info = DB_ENGINES.find(e => e.id === engineId);
  if (!info) return;
  UI.connectForm.dbEngine = info.id;
  if (!UI.connectForm.port || DB_ENGINES.some(e => e.port === UI.connectForm.port)) {
    UI.connectForm.port = info.port;
  }
  UI.connectErr = '';
  UI.connectTestState = null;
  render();
}

function testDbConnection() {
  const f = UI.connectForm;
  if (!f.dbEngine) {
    UI.connectErr = '请先选择一种数据库类型';
    UI.connectTestState = null;
    render();
    return;
  }
  UI.connectErr = '';
  UI.connectTestState = (!f.host.trim() || /bad|fail|err/.test(f.host) || !f.port.trim()) ? 'err' : 'ok';
  render();
}

function submitAddSourceModal() {
  if (UI.connectType === 'database') {
    const f = UI.connectForm;
    if (!f.dbEngine) { UI.connectErr = '请至少选择一种数据库类型（MySQL / PostgreSQL / SQL Server / Doris）'; render(); return; }
    if (!f.name.trim()) { UI.connectErr = '请填写数据源名称'; render(); return; }
    if (!f.host.trim()) { UI.connectErr = '请填写主机地址'; render(); return; }
    if (!f.db.trim()) { UI.connectErr = '请填写数据库名'; render(); return; }
    const engInfo = DB_ENGINES.find(e => e.id === f.dbEngine) || DB_ENGINES[0];
    const port = f.port.trim() || engInfo.port;
    const newTables = JSON.parse(JSON.stringify(S.sources[0].tables.slice(0, 3))).map(t => ({
      ...t,
      fields: t.fields.map(fl => ({ ...fl, open: false, aiOpen: false })) // J-15: 平台来源业务可见与允许 AI 使用默认均关闭！
    }));
    const newSrc = {
      id: 'src_db_' + Date.now(),
      name: f.name.trim(),
      type: 'mysql',
      dbEngine: f.dbEngine,
      consistency: engInfo.consistency,
      maintenance: false,
      concurrencyLimit: Number(f.concurrencyLimit) || 4,
      queueCount: 0,
      host: `${f.host.trim()}:${port} / ${f.db.trim()}`,
      roUser: f.user.trim() || 'ro_reader',
      allow: false, userBiz: false, grants: [],
      amountOpen: false, refundOpen: false, detailOpen: false, sampleOpen: false, summaryOutOpen: false,
      aiAllowed: false,
      salaryLocked: true, relStatus: '待确认', relBad: false, relVerified: false, customerRel: '待确认',
      fileVer: 1, okVer: {}, addDelta: 0, fault: '正常',
      tables: newTables,
      adminMsgs: [{ role:'ai', text:`已接入 ${f.dbEngine} 数据源「${f.name.trim()}」（${engInfo.consistency==='live'?'实时最新数据模式':'支持一致读'}）。按安全默认策略，「业务可见」与「允许 AI 使用」均默认关闭，请核实业务标识并配置开放范围。` }]
    };
    S.sources.unshift(newSrc);
    UI.modal = null;
    UI.screen = 'admin';
    UI.connectErr = '';
    toast(`已添加 ${f.dbEngine} 数据源「${newSrc.name}」（业务可见与允许 AI 使用默认关闭）`);
    render();
    return;
  }

  const up = UI.connectExcelUpload;
  if (!up || up.err) { UI.connectErr = up?.err || '请先选择本地 .xls / .xlsx / .csv 文件或使用示例文件'; render(); return; }
  const fmt = up.format || (up.name.toLowerCase().endsWith('.csv') ? 'csv' : up.name.toLowerCase().endsWith('.xls') ? 'xls' : 'xlsx');
  if (UI.connectReplaceSourceId) {
    const old = findSourceStrict(UI.connectReplaceSourceId);
    if (old) {
      const oldIsCsv = old.fileFormat === 'csv';
      const newIsCsv = fmt === 'csv';
      if (oldIsCsv !== newIsCsv) {
        UI.connectErr = '格式不符：不能用 CSV 更新 Excel 来源，或用 Excel 更新 CSV 来源（.xls 与 .xlsx 可互换）。';
        render(); return;
      }
      const nextVer = old.fileVer + 1;
      old.name = up.name;
      old.sheets = up.sheets;
      old.fileFormat = fmt;
      old.fileVer = nextVer;
      old.relStatus = '待确认';
      old.relVerified = false;
      old.fileHistory = old.fileHistory || [];
      old.fileHistory.unshift({ ver:nextVer, name:up.name, uploadedAt:nowTimeStr(), rows:3120, format:fmt, status:'active', note:'整份替换，不合并历史月份，历史版本永久保留' });
      old.adminMsgs.push({ role:'ai', text:`已登记文件新版 F${nextVer}（${up.sheets.join('、')}）。请核实结构兼容与表关系，不兼容时受影响页面自动停在旧版。` });
      toast(`已更新为新版 F${nextVer}：${up.name}`);
    }
  } else {
    const displayName = (UI.connectForm.name || '').trim() || up.name;
    const baseTables = fmt === 'csv'
      ? JSON.parse(JSON.stringify(S.sources.find(x => x.fileFormat === 'csv')?.tables || S.sources[1].tables.slice(0,1)))
      : JSON.parse(JSON.stringify(S.sources[1].tables));
    baseTables.forEach(t => t.fields.forEach(fl => { fl.open = false; fl.aiOpen = false; }));
    S.sources.unshift({
      id: 'src_excel_' + Date.now(),
      name: displayName,
      type: 'excel',
      fileFormat: fmt,
      dbEngine: fmt.toUpperCase(),
      consistency: 'snapshot',
      maintenance: false,
      concurrencyLimit: 4,
      queueCount: 0,
      host: `受控存储 · ${fmt}://${up.name}`,
      sheets: up.sheets,
      fileSize: '2.1 MB',
      allow: false, userBiz: false, grants: [],
      amountOpen: false, refundOpen: false, detailOpen: false, sampleOpen: false, summaryOutOpen: false,
      aiAllowed: false,
      salaryLocked: true, relStatus: fmt==='csv' ? '已确认' : '待确认', relBad: false, relVerified: fmt==='csv', customerRel: '无',
      fileVer: 1, okVer: fmt==='csv' ? {1:true} : {}, addDelta: 0, fault: '正常',
      fileHistory:[{ ver:1, name:up.name, uploadedAt:nowTimeStr(), rows:1820, format:fmt, status:'active' }],
      tables: baseTables,
      adminMsgs: [{ role:'ai', text:`已登记平台共享 ${fmt.toUpperCase()} 数据源「${displayName}」（默认关闭业务可见与允许 AI 使用）。` }]
    });
    toast(`已添加 ${fmt.toUpperCase()} 平台数据源「${displayName}」（双开关默认关闭）`);
  }
  UI.modal = null;
  UI.screen = 'admin';
  UI.connectErr = '';
  render();
}


function rebindExcelAndRevise(boardId) {
  const b = findBoardStrict(boardId); if (!b) return;
  const src = getSource(b.sourceId);
  b.fileVer = src.fileVer; b.step = '预览'; b.dirty = true;
  UI.activeBoardId = boardId; UI.screen = 'editor';
  advanceBizFlow(b, true);
}
function openConnectWizard(type, replaceId = null) { openAddSourceModal(type === 'excel' ? 'excel' : 'database', replaceId); }

function renderPersonalFiles() {
  const uid = activeActorId();
  const isAdmin = S.role === 'admin';
  const files = myPersonalFiles(uid);
  let cur = files.find(f => f.id === UI.selectedPersonalFileId) || files[0] || null;
  if (cur) UI.selectedPersonalFileId = cur.id;
  const tab = UI.personalFileTab || 'schema';
  const refs = cur ? getFileReferences(cur.id) : [];

  return `<div class="page-view anim-view" data-personal-files-page>
    <div class="page-head">
      <div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <h1 style="margin:0">个人文件</h1>
          <span class="badge badge-primary">${isAdmin ? '管理员本人私有 · 与平台来源隔离' : '仅本人可见 · 无数量与容量配额'}</span>
        </div>
        <p>正式支持 .xls、.xlsx 与 CSV（首行须有列名）；表结构、明细与本地少量采样直接可用，「允许 AI 使用」默认关闭，由本人选择。</p>
      </div>
      <button class="btn btn-primary" data-personal-upload-btn onclick="openPersonalUploadModal(null)">${ic('upload','ic-sm')} 上传个人文件</button>
    </div>

    ${!files.length ? `
      <div class="empty-state-box" style="flex:1" data-personal-empty>
        <div class="empty-state-ico">${ic('folder','ic-lg')}</div>
        <strong style="font-size:15px;color:var(--foreground)">还没有上传任何个人文件</strong>
        <div style="font-size:13px;max-width:460px">上传 .xls、.xlsx 或 CSV 文件后默认仅本人可见，表、字段、明细和本地采样立即可用，单文件上限 50 MiB，历史版本长期保留。</div>
        <button class="btn btn-primary" onclick="openPersonalUploadModal(null)">${ic('upload','ic-sm')} 上传第一个个人文件</button>
      </div>
    ` : `
    <div class="catalog-split">
      <div class="panel-card scroll" style="padding:12px">
        <div class="prop-label" style="margin-bottom:8px"><span>我的私有文件（${files.length}）</span><span>不限配额</span></div>
        ${files.map(f => {
          const rCount = getFileReferences(f.id).length;
          return `<button class="source-list-item ${f.id===cur?.id?'active':''}" data-personal-file-item="${esc(f.id)}" onclick="UI.selectedPersonalFileId='${f.id}';UI.personalFileTab='schema';render()">
            <span class="source-icon excel">${ic('sheet')}</span>
            <div style="min-width:0;flex:1">
              <div style="font-weight:650;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(f.name)}</div>
              <div style="font-size:11px;color:var(--muted-foreground);display:flex;gap:6px;flex-wrap:wrap;margin-top:2px">
                <span>${esc(sourceTypeLabel(f))}</span>
                <span>${esc(f.fileSize || '1.5 MB')}</span>
                ${rCount ? `<span>· ${rCount} 引用</span>` : ''}
              </div>
            </div>
            <span class="badge ${f.aiAllowed?'badge-ok':''}" style="font-size:10px;padding:1px 6px">${f.aiAllowed?'AI 已开':'AI 关闭'}</span>
          </button>`;
        }).join('')}
      </div>

      <section class="schema-pane" data-personal-file-detail>
        ${cur ? `
          <div class="schema-head">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0">
              <span class="source-icon excel" style="width:32px;height:32px;border-radius:8px">${ic('sheet','ic-sm')}</span>
              <div>
                <div style="display:flex;align-items:center;gap:7px;flex-wrap:wrap">
                  <strong style="font-size:15.5px">${esc(cur.name)}</strong>
                  <span class="badge badge-primary">${esc(sourceTypeLabel(cur))}</span>
                  <span class="badge badge-ok">仅本人可见 · 明细/采样可用</span>
                </div>
              </div>
            </div>
            <div style="display:flex;gap:7px;flex-wrap:wrap">
              ${!isAdmin ? `<button class="btn btn-sm btn-primary" onclick="UI.selectedSourceId='${cur.id}';UI.landingSourceId='${cur.id}';clickNewBoard()">${ic('sparkles','ic-sm')} 新建看板</button>` : ''}
              <button class="btn btn-sm" data-personal-update-btn onclick="openPersonalUploadModal('${cur.id}')">${ic('upload','ic-sm')} 上传新版</button>
              <button class="btn btn-sm btn-danger" data-personal-delete-btn onclick="openFileReferencesModal('${cur.id}',false)">${ic('trash','ic-sm')} 删除${refs.length?`（${refs.length} 引用）`:''}</button>
            </div>
          </div>

          <div style="padding:10px 18px;border-bottom:1px solid var(--border);background:var(--secondary);display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;flex-shrink:0">
            <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
              <span style="font-size:12.5px;font-weight:640">允许 AI 使用结构（默认关闭）</span>
              <button type="button" class="ai-switch ${cur.aiAllowed?'on':''}" data-personal-ai-switch role="switch" aria-checked="${!!cur.aiAllowed}" onclick="togglePersonalAiAllowed('${cur.id}')"></button>
              <span style="font-size:12px;color:var(--muted-foreground)">${cur.aiAllowed ? '已向本人助手开放表名/列名/类型（原始数据与明细永不外发）' : '已关闭：手动低代码分析与本地采样照常可用，不向外部模型发送任何结构'}</span>
            </div>
            <div class="seg-tabs">
              <button class="seg-tab ${tab==='schema'?'active':''}" onclick="UI.personalFileTab='schema';render()">结构与本地采样</button>
              ${(cur.tables?.length || 0) > 1 ? `<button class="seg-tab ${tab==='relations'?'active':''}" onclick="UI.personalFileTab='relations';render()">工作表关系 ${cur.relStatus==='待确认'?'<span class="dot" style="background:var(--warning)"></span>':''}</button>` : ''}
              <button class="seg-tab ${tab==='versions'?'active':''}" onclick="UI.personalFileTab='versions';render()">版本与引用（${(cur.fileHistory||[]).length}）</button>
            </div>
          </div>

          <div class="scroll" style="flex:1;padding:16px 18px;display:flex;flex-direction:column;gap:14px">
            ${tab === 'schema' ? `
              ${cur.csvMeta ? `<div style="display:flex;gap:8px;flex-wrap:wrap;font-size:12px">
                <span class="badge">编码：${esc(cur.csvMeta.encoding)}</span>
                <span class="badge">分隔符：${cur.csvMeta.delimiter===','?'逗号 (,)':cur.csvMeta.delimiter===';'?'分号 (;)':'制表符'}</span>
                <span class="badge">日期序：${esc(cur.csvMeta.dateOrder)}</span>
                <span class="badge badge-ok">首行列名校验通过 · ${cur.csvMeta.rows} 行</span>
              </div>` : ''}
              ${(cur.tables || []).map(t => `<div class="panel-card" style="padding:13px 15px">
                <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
                  <strong style="font-size:14px">${esc(t.name)} <code class="en-code">${esc(tblEn(t))}</code></strong>
                  <span class="badge">${t.fields.length} 列 · 保留原始表头</span>
                </div>
                <div class="table-wrap"><table class="data-table compact">
                  <thead><tr><th>原始列名</th><th>标准标识</th><th>类型</th><th>说明</th></tr></thead>
                  <tbody>${t.fields.map(fl => `<tr><td style="font-weight:620">${esc(fl.name)}</td><td><code class="en-code">${esc(fldEn(fl))}</code></td><td><code class="en-code">${fl.type}</code></td><td style="color:var(--muted-foreground)">${esc(fl.comment||'—')}</td></tr>`).join('')}</tbody>
                </table></div>
              </div>`).join('')}
              <div class="panel-card" style="padding:13px 15px">
                <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
                  <strong style="font-size:13.5px">本地少量采样预览（仅本人可见，绝不外发模型）</strong>
                  <span class="badge badge-ok">直接可用</span>
                </div>
                <div class="table-wrap"><table class="data-table compact">
                  <thead><tr><th>订单号</th><th>区域</th><th>月份</th><th>金额</th></tr></thead>
                  <tbody>${(cur.sampleRows || []).map(r => `<tr><td style="font-family:var(--font-mono)">${esc(r.order_id)}</td><td>${esc(r.region)}</td><td>${esc(r.order_month)}</td><td style="font-weight:650">${esc(r.order_amount)}</td></tr>`).join('')}</tbody>
                </table></div>
              </div>
            ` : tab === 'relations' ? `
              <div class="alert alert-info">
                <div class="alert-head">${ic('shieldCheck','ic-sm')} 个人文件工作表关系由本人直接确认（J-20）</div>
                <div style="font-size:12.5px">管理员无权查看你的个人文件内容，业务助手也不会代签候选关系。请在下方核实并确认或拒绝「订单 ↔ 退款」关联。</div>
              </div>
              <div class="panel-card" style="gap:12px">
                <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px">
                  <div>
                    <strong style="font-size:14.5px">订单.订单号 (INT) → 退款.订单号 (INT)</strong>
                    <div style="font-size:12px;color:var(--muted-foreground);margin-top:2px">系统按列名与类型推测为一对多（1 : N）关联，确认前业务查询无法复用该关系</div>
                  </div>
                  <span class="badge ${cur.relStatus==='已确认'?'badge-ok':cur.relStatus==='已拒绝'?'badge-danger':'badge-warn'}">本人状态 · ${esc(cur.relStatus)}</span>
                </div>
                <div style="display:flex;gap:8px;flex-wrap:wrap">
                  <button class="btn btn-sm btn-primary" data-personal-rel-confirm onclick="decidePersonalRelation('${cur.id}','已确认')">${ic('check','ic-sm')} 本人确认关系有效</button>
                  <button class="btn btn-sm" onclick="decidePersonalRelation('${cur.id}','待确认')">暂不确认</button>
                  <button class="btn btn-sm btn-danger" onclick="decidePersonalRelation('${cur.id}','已拒绝')">拒绝该候选</button>
                </div>
              </div>
            ` : `
              <div class="panel-card" style="gap:10px">
                <div style="display:flex;align-items:center;justify-content:space-between">
                  <strong style="font-size:14px">文件版本历史（整份替换 · 长期保留不自动清理）</strong>
                  <button class="btn btn-xs btn-soft" onclick="openPersonalUploadModal('${cur.id}')">${ic('upload','ic-sm')} 上传新版整份替换</button>
                </div>
                <div class="table-wrap"><table class="data-table compact">
                  <thead><tr><th>版本</th><th>文件名</th><th>格式</th><th>上传时间</th><th>行数</th><th>说明</th></tr></thead>
                  <tbody>${(cur.fileHistory || []).map(v => `<tr>
                    <td><span class="badge ${v.ver===cur.fileVer?'badge-primary':''}">F${v.ver}${v.ver===cur.fileVer?' · 当前':''}</span></td>
                    <td style="font-weight:600">${esc(v.name)}</td>
                    <td>${esc((v.format||cur.fileFormat||'xlsx').toUpperCase())}</td>
                    <td style="font-family:var(--font-mono)">${esc(v.uploadedAt)}</td>
                    <td>${v.rows}</td>
                    <td style="color:var(--muted-foreground)">${esc(v.note||'历史保留')}</td>
                  </tr>`).join('')}</tbody>
                </table></div>
              </div>
              <div class="panel-card" style="gap:8px">
                <div style="display:flex;align-items:center;justify-content:space-between">
                  <strong style="font-size:14px">当前引用关系（含已归档看板与历史版本）</strong>
                  <button class="btn btn-xs btn-danger" onclick="openFileReferencesModal('${cur.id}',false)">检查引用并删除</button>
                </div>
                ${refs.length ? `<div style="font-size:12.5px;color:var(--muted-foreground)">该文件正被 <b>${refs.length}</b> 处看板草稿或历史版本引用。须先逐项解除数据绑定后才允许主动删除。</div>`
                  : `<div style="font-size:12.5px;color:var(--as-ok-ink)">当前无任何看板或历史版本引用，可安全主动删除。</div>`}
              </div>
            `}
          </div>
        ` : ''}
      </section>
    </div>`}
  </div>`;
}


function renderAdminSources() {
  const tab = UI.adminSourcesTab || 'platform';
  const waitingBoards = S.boards.filter(b => b.step === '等待' && !findSourceStrict(b.sourceId)?.ownerId);
  const platformSources = S.sources.filter(s => !s.ownerId);
  const otherPersonalFiles = S.sources.filter(s => !!s.ownerId && s.ownerId !== activeActorId());

  return `<div class="page-view anim-view">
    <div class="page-head">
      <div>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
          <h1 style="margin:0">数据源管理</h1>
          <div class="seg-tabs">
            <button class="seg-tab ${tab==='platform'?'active':''}" onclick="UI.adminSourcesTab='platform';render()">平台共享来源（${platformSources.length}）</button>
            <button class="seg-tab ${tab==='delegated_files'?'active':''}" onclick="UI.adminSourcesTab='delegated_files';render()">他人个人文件引用元数据（${otherPersonalFiles.length}）</button>
          </div>
        </div>
      </div>
      ${tab==='platform' ? `<button class="btn btn-primary" data-admin-add-source onclick="openAddSourceModal('database')">${ic('plus','ic-sm')} 添加数据源</button>` : ''}
    </div>

    <div style="flex:1;min-height:0;overflow:hidden;display:flex;flex-direction:column;gap:12px">
      ${tab === 'platform' ? `
        ${waitingBoards.map(wb => {
          const sObj = getSource(wb.sourceId);
          return `<div style="padding:10px 14px;border-radius:10px;background:var(--as-warn-bg);border:1px solid var(--as-warn-bd);color:var(--as-warn-ink);display:flex;align-items:center;justify-content:space-between;gap:12px;font-size:12.5px;flex-wrap:wrap;flex-shrink:0">
            <span>${ic('clock','ic-sm')} 待审核关系：${esc(S.users.find(u => u.id === ownerOf(wb))?.name || DEMO_USER.name)}在「${esc(wb.name)}」中需确认 <b>${esc(sObj.name)}</b> 的表关联</span>
            <button class="btn btn-xs btn-primary" onclick="openAdminConfig('${sObj.id}','relations')">去确认</button>
          </div>`;
        }).join('')}

        <div class="table-wrap scroll" style="flex:1;min-height:0" data-admin-source-table>
          <table class="data-table">
            <thead>
              <tr>
                <th style="width:32%">数据源</th>
                <th style="width:13%">类型与读取</th>
                <th style="width:14%">业务 / AI 开放</th>
                <th style="width:12%">并发与维护</th>
                <th style="width:11%">关联关系</th>
                <th style="text-align:right">操作</th>
              </tr>
            </thead>
            <tbody>
              ${platformSources.map(s => {
                const aiOn = sourceHasAiSchema(s);
                return `<tr data-admin-source-row="${esc(s.id)}">
                <td>
                  <div style="display:flex;align-items:center;gap:10px">
                    <span class="source-icon ${s.type==='excel'?'excel':''}" style="width:32px;height:32px;border-radius:8px">${ic(s.type==='excel'?'sheet':'db','ic-sm')}</span>
                    <div style="min-width:0">
                      <div style="font-weight:640;font-size:13.5px;color:var(--foreground);display:flex;align-items:center;gap:6px">
                        <span>${esc(s.name)}</span>
                        ${s.maintenance ? `<span class="badge badge-warn" style="padding:0 6px;font-size:10.5px">${ic('wrench','ic-sm')} 维护中</span>` : ''}
                      </div>
                      <div style="font-size:11.5px;color:var(--muted-foreground);font-family:var(--font-mono)">${esc(s.host)}</div>
                    </div>
                  </div>
                </td>
                <td>
                  <span class="badge">${esc(sourceTypeLabel(s))}</span>
                  ${s.type==='mysql' ? `<div style="font-size:11px;color:var(--muted-foreground);margin-top:3px">${s.consistency==='live'?'实时最新数据':'支持一致读'}</div>` : ''}
                </td>
                <td style="font-size:12px">
                  <div><span class="status-dot ${s.allow?'ok':'muted'}"></span>业务：${s.allow?`已开放 (${(s.grants||[]).length}人)`:'关闭'}</div>
                  <div style="color:var(--muted-foreground);margin-top:2px"><span class="status-dot ${aiOn?'ok':'muted'}"></span>AI：${aiOn?'按白名单允许':'关闭'}</div>
                </td>
                <td style="font-size:12px;color:var(--muted-foreground)">
                  <div>上限 <b>${s.concurrencyLimit || 4}</b> · 排队 ${s.queueCount || 0}</div>
                  <div style="margin-top:2px">${s.maintenance ? '<span style="color:var(--as-warn-ink);font-weight:600">已暂停访问</span>' : '正常运行'}</div>
                </td>
                <td style="font-size:12.5px;color:var(--muted-foreground)">
                  <span class="status-dot ${s.relStatus==='已确认'?'ok':s.relStatus==='已拒绝'?'err':'warn'}"></span>${esc(s.relStatus)}
                </td>
                <td style="text-align:right;white-space:nowrap">
                  <div style="display:inline-flex;gap:5px">
                    ${s.type==='excel'?`<button class="btn btn-xs" onclick="openAddSourceModal('excel','${s.id}')">上传新版</button>`:''}
                    <button class="btn btn-xs ${s.maintenance?'btn-ok':''}" onclick="openConfirmMaintenance('${s.id}')">${s.maintenance?'结束维护':'维护'}</button>
                    <button class="btn btn-xs btn-soft" onclick="openAdminConfig('${s.id}','structure')">配置</button>
                  </div>
                </td>
              </tr>`;
              }).join('')}
            </tbody>
          </table>
        </div>
      ` : `
        <div class="alert alert-info" style="flex-shrink:0">
          <div class="alert-head">${ic('shieldCheck','ic-sm')} 隐私边界：管理员绝不查看他人个人文件内容（J-18 / J-20 / D-25）</div>
          <div style="font-size:12.5px">此处仅展示文件名、所有者、大小与引用数。仅当所有者账号**已停用**时，管理员可代为解除引用并写入审计（不删除文件），或前往「用户与权限」先一键交接资产。</div>
        </div>
        <div class="table-wrap scroll" style="flex:1;min-height:0" data-admin-delegated-files>
          <table class="data-table">
            <thead><tr><th>文件名（不含内容）</th><th>所有者</th><th>账号状态</th><th>大小与版本</th><th>当前引用数</th><th style="text-align:right">治理操作</th></tr></thead>
            <tbody>
              ${otherPersonalFiles.map(f => {
                const owner = S.users.find(u => u.id === f.ownerId);
                const isDis = owner?.status === 'disabled';
                const refs = getFileReferences(f.id);
                return `<tr>
                  <td style="font-weight:640">${esc(f.name)}</td>
                  <td>${esc(owner?.name || '未知')} <code class="en-code">${esc(owner?.account || '')}</code></td>
                  <td><span class="badge ${isDis?'badge-danger':'badge-ok'}">${isDis?'已停用':'启用中'}</span></td>
                  <td style="font-size:12px;color:var(--muted-foreground)">${esc(f.fileSize || '1.5 MB')} · F${f.fileVer}</td>
                  <td><b>${refs.length}</b> 处引用</td>
                  <td style="text-align:right;white-space:nowrap">
                    ${isDis ? `
                      <div style="display:inline-flex;gap:6px">
                        <button class="btn btn-xs btn-soft" onclick="openHandoverModal('${owner.id}')">先去交接</button>
                        <button class="btn btn-xs btn-warn" onclick="openFileReferencesModal('${f.id}',true)">代解除引用</button>
                      </div>
                    ` : `<span style="font-size:11.5px;color:var(--muted-foreground)">账号启用中 · 仅本人管理</span>`}
                  </td>
                </tr>`;
              }).join('')}
            </tbody>
          </table>
        </div>
      `}
    </div>
  </div>`;
}

function renderConnectWizard() {
  return renderAdminSources();
}


TAO_PROTO.registerModal('addSource', () => {
  const isExcel = UI.connectType === 'excel';
  const f = UI.connectForm;
  const up = UI.connectExcelUpload;
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card" style="width:min(94vw,560px)" data-add-source-modal onclick="event.stopPropagation()">
      <div class="modal-head">
        <strong>${UI.connectReplaceSourceId ? '上传新版 Excel' : '添加数据源'}</strong>
        <button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button>
      </div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:14px">
        ${!UI.connectReplaceSourceId ? `<div class="seg-tabs" style="width:fit-content" data-add-source-tabs>
          <button type="button" class="seg-tab ${!isExcel?'active':''}" data-add-src-tab="database" onclick="UI.connectType='database';UI.connectErr='';UI.connectTestState=null;render()">${ic('db','ic-sm')} 数据库</button>
          <button type="button" class="seg-tab ${isExcel?'active':''}" data-add-src-tab="excel" onclick="UI.connectType='excel';UI.connectErr='';render()">${ic('sheet','ic-sm')} Excel / CSV 文件</button>
        </div>` : ''}

        ${!isExcel ? `
          <div style="display:flex;flex-direction:column;gap:6px">
            <span class="prop-label">数据库类型 *（四库均为第一期正式验收对象）</span>
            <div class="db-engine-grid" data-db-engine-grid>
              ${DB_ENGINES.map(e => `<button type="button" class="db-engine-btn ${f.dbEngine===e.id?'active':''}" data-db-engine="${esc(e.id)}" onclick="selectAddSourceEngine('${esc(e.id)}')">${esc(e.id)}</button>`).join('')}
            </div>
          </div>

          <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
            <label class="prop-group"><span class="prop-label">数据源名称 *</span><input class="input" data-focus-key="add_src_name" placeholder="如 华东销售分析库" value="${esc(f.name)}" oninput="UI.connectForm.name=this.value"></label>
            <label class="prop-group"><span class="prop-label">数据库名 *</span><input class="input" data-focus-key="add_src_db" placeholder="如 sales_dw" value="${esc(f.db)}" oninput="UI.connectForm.db=this.value"></label>
            <label class="prop-group"><span class="prop-label">主机地址 *</span><input class="input" data-focus-key="add_src_host" placeholder="如 10.20.1.15" value="${esc(f.host)}" oninput="UI.connectForm.host=this.value"></label>
            <label class="prop-group"><span class="prop-label">端口</span><input class="input" data-focus-key="add_src_port" placeholder="选择类型自动填充" value="${esc(f.port)}" oninput="UI.connectForm.port=this.value"></label>
            <label class="prop-group"><span class="prop-label">只读账号</span><input class="input" data-focus-key="add_src_user" placeholder="如 bi_reader" value="${esc(f.user)}" oninput="UI.connectForm.user=this.value"></label>
            <label class="prop-group"><span class="prop-label">密码（只写不回显）</span><input class="input" type="password" data-focus-key="add_src_pw" placeholder="后端加密托管" value="${esc(f.password||'')}" oninput="UI.connectForm.password=this.value"></label>
          </div>
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:12px;color:var(--muted-foreground)">
            <span>新建平台来源「业务可见」与「允许 AI 使用」默认均关闭</span>
            <label style="display:inline-flex;align-items:center;gap:6px">并发上限 <input type="number" class="input" style="width:64px;height:26px;text-align:center" min="1" max="20" value="${f.concurrencyLimit||4}" oninput="UI.connectForm.concurrencyLimit=+this.value||4"></label>
          </div>

          ${UI.connectTestState==='ok' ? `<div class="alert alert-ok" style="padding:8px 11px;font-size:12px">
            <div class="alert-head">${ic('check','ic-sm')} 只读连接测试通过（${esc(f.dbEngine)} · ${esc(f.host)}:${esc(f.port)}）</div>
            <div>${['SQL Server','Doris'].includes(f.dbEngine) ? '读取模式：无快照实时查询（按查询时最新数据计算，不保证同一时点，允许启用）。' : '读取模式：优先一致读，首次不一致时自动重算复核一次。'}</div>
          </div>` : ''}
          ${UI.connectTestState==='err' ? `<div style="font-size:12.5px;color:var(--destructive);display:flex;align-items:center;gap:6px">${ic('alert','ic-sm')} 连接失败，请检查主机地址与端口（拒绝可写账号）</div>` : ''}
        ` : `
          ${!UI.connectReplaceSourceId ? `<label class="prop-group"><span class="prop-label">数据源名称（可选）</span><input class="input" data-focus-key="add_src_xl_name" placeholder="留空则使用文件名" value="${esc(f.name)}" oninput="UI.connectForm.name=this.value"></label>` : ''}
          <div style="border:1.5px dashed var(--border);background:var(--secondary);border-radius:12px;padding:22px 18px;text-align:center;display:flex;flex-direction:column;align-items:center;gap:10px">
            <div style="color:var(--muted-foreground)">${ic('upload','ic-lg')}</div>
            <div style="font-size:13.5px;font-weight:600">上传 .xls / .xlsx / .csv 文件（单文件 ≤ 50 MiB）</div>
            <div style="font-size:11.5px;color:var(--muted-foreground)">CSV 首行必须包含列名；同源换版整份替换且不合并历史月份</div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center">
              <label class="btn btn-sm btn-primary" style="cursor:pointer">${ic('upload','ic-sm')} 选择本地文件<input type="file" accept=".xls,.xlsx,.csv" style="display:none" onchange="parseLocalXlsx(this.files[0])"></label>
              <button type="button" class="btn btn-sm" onclick="UI.connectExcelUpload={name:'${UI.connectReplaceSourceId?'销售台账_2026Q4_修订版.xlsx':'华南门店台账.xls'}',format:'${UI.connectReplaceSourceId?'xlsx':'xls'}',sheets:['订单','退款'],localParsed:false};UI.connectErr='';render()">示例 Excel (.xls/.xlsx)</button>
              <button type="button" class="btn btn-sm" onclick="UI.connectExcelUpload={name:'平台渠道汇总_12月.csv',format:'csv',sheets:['平台渠道汇总_12月'],localParsed:false};UI.connectErr='';render()">示例 CSV</button>
            </div>
            ${up && !up.err ? `<div style="font-size:12px;color:var(--as-ok-ink);margin-top:2px">${ic('check','ic-sm')} 已解析：${esc(up.name)}（${(up.format||'xlsx').toUpperCase()} · ${up.sheets.join('、')}）</div>` : ''}
          </div>
        `}

        ${UI.connectErr ? `<div style="font-size:12.5px;color:var(--destructive);display:flex;align-items:center;gap:6px">${ic('alert','ic-sm')} ${esc(UI.connectErr)}</div>` : ''}
      </div>
      <div class="modal-foot" style="justify-content:space-between">
        <div>${!isExcel ? `<button type="button" class="btn btn-sm" onclick="testDbConnection()">测试连接</button>` : ''}</div>
        <div style="display:flex;gap:8px">
          <button type="button" class="btn" onclick="UI.modal=null;render()">取消</button>
          <button type="button" class="btn btn-primary" data-add-source-save onclick="submitAddSourceModal()">保存</button>
        </div>
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModal('fileReferences', () => {
  const d = UI.modalData || {};
  const src = findSourceStrict(d.sourceId);
  if (!src) return '';
  const refs = getFileReferences(src.id);
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card wide" style="width:min(94vw,680px)" data-file-references-modal onclick="event.stopPropagation()">
      <div class="modal-head">
        <div style="display:flex;align-items:center;gap:8px">
          <strong>${d.isAdminDelegated ? '管理员代停用账号解除引用' : '删除前引用保护检查'} · ${esc(src.name)}</strong>
          <span class="badge ${refs.length?'badge-danger':'badge-ok'}">${refs.length ? `${refs.length} 处引用阻断删除` : '无引用 · 可删除'}</span>
        </div>
        <button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button>
      </div>
      <div class="modal-body scroll" style="display:flex;flex-direction:column;gap:12px">
        <div class="alert ${refs.length?'alert-warn':'alert-ok'}" style="font-size:12.5px">
          <div class="alert-head">${ic(refs.length?'shieldAlert':'check','ic-sm')} ${refs.length ? '存在活跃/归档看板或不可变历史版本引用，拒绝删除（FILE_IN_USE）' : '所有引用已解除，可安全主动删除文件内容'}</div>
          <div>${d.isAdminDelegated ? '管理员代停用账号解除引用将写入治理审计日志，仅解除数据绑定而不删除文件，且绝不展示个人文件内容。' : '解除数据绑定后，对应历史版本仍保留定义可追溯，但不再能继续取数；归档看板本身不解除引用。'}</div>
        </div>
        ${refs.length ? `<div class="table-wrap"><table class="data-table compact">
          <thead><tr><th>引用看板</th><th>引用位置</th><th>所有者</th><th style="text-align:right">操作</th></tr></thead>
          <tbody>${refs.map(r => `<tr>
            <td style="font-weight:620">${esc(r.boardName)}</td>
            <td><span class="badge ${r.archived?'badge-warn':''}">${esc(r.label)}</span></td>
            <td>${esc(r.ownerName)}</td>
            <td style="text-align:right"><button class="btn btn-xs btn-warn" onclick="detachFileReference('${src.id}','${r.boardId}','${r.kind}',${r.ver===null?'null':r.ver},${!!d.isAdminDelegated})">解除数据绑定</button></td>
          </tr>`).join('')}</tbody>
        </table></div>` : ''}
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="UI.modal=null;render()">关闭</button>
        ${!d.isAdminDelegated ? `<button class="btn btn-danger" data-confirm-delete-file ${refs.length?'disabled':''} onclick="confirmDeleteFileSource('${src.id}')">${ic('trash','ic-sm')} 确认永久删除文件</button>` : ''}
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModal('personalUpload', () => {
  const d = UI.modalData || {};
  const isReplace = !!d.replaceSourceId;
  const targetSrc = isReplace ? findSourceStrict(d.replaceSourceId) : null;
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card wide" style="width:min(94vw,640px)" data-personal-upload-modal onclick="event.stopPropagation()">
      <div class="modal-head">
        <strong>${isReplace ? `上传新版（整份替换）· ${esc(targetSrc?.name || '')}` : '上传个人文件（.xls / .xlsx / .csv）'}</strong>
        <button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button>
      </div>
      <div class="modal-body scroll" style="display:flex;flex-direction:column;gap:13px">
        ${d.step === 'csv_confirm' ? `
          <div class="alert alert-warn" style="font-size:12.5px">
            <div class="alert-head">${ic('alert','ic-sm')} CSV 解析存在歧义 · 请上传者确认编码、分隔符与日期顺序</div>
            <div>文件「${esc(d.fileName)}」包含中文编码与 <code>01/02/2026</code> 日期格式，平台不自动猜测，请核对下方前 5 行样例并确认。</div>
          </div>
          <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px">
            <label class="prop-group" style="margin:0"><span class="prop-label">文件编码</span>
              <select class="select" onchange="UI.modalData.encoding=this.value;render()">
                ${['UTF-8','GB18030','UTF-16'].map(x => `<option ${d.encoding===x?'selected':''}>${x}</option>`).join('')}
              </select>
            </label>
            <label class="prop-group" style="margin:0"><span class="prop-label">字段分隔符</span>
              <select class="select" onchange="UI.modalData.delimiter=this.value;render()">
                <option value="," ${d.delimiter===','?'selected':''}>逗号 (,)</option>
                <option value=";" ${d.delimiter===';'?'selected':''}>分号 (;)</option>
                <option value="\t" ${d.delimiter==='\t'?'selected':''}>制表符 (Tab)</option>
              </select>
            </label>
            <label class="prop-group" style="margin:0"><span class="prop-label">日期顺序（防日月歧义）</span>
              <select class="select" onchange="UI.modalData.dateOrder=this.value;render()">
                ${['DD/MM/YYYY','MM/DD/YYYY','YYYY-MM-DD'].map(x => `<option ${d.dateOrder===x?'selected':''}>${x}</option>`).join('')}
              </select>
            </label>
          </div>
          <div class="table-wrap"><table class="data-table compact">
            <thead><tr><th>订单号（文本保前导零）</th><th>区域</th><th>日期（按 ${esc(d.dateOrder)} 解析）</th><th>金额（千分位）</th></tr></thead>
            <tbody>${(d.sampleRows||[]).map(r => `<tr>${r.map(c=>`<td style="font-family:var(--font-mono)">${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody>
          </table></div>
        ` : d.step === 'incompat_diff' && d.diffReport ? `
          <div class="alert alert-danger" style="font-size:12.5px">
            <div class="alert-head">${ic('shieldAlert','ic-sm')} 检测到不兼容结构变化 · 已自动停在旧版 F${d.diffReport.oldVer}（禁止静默切换）</div>
            <div>新文件「${esc(d.fileName)}」缺少或改名了被引用列，影响 <b>${d.diffReport.impactedBoards}</b> 处看板/版本。请确认列映射并重新核对，或暂保旧版 F${d.diffReport.oldVer}。</div>
          </div>
          <div class="table-wrap"><table class="data-table compact">
            <thead><tr><th>差异项</th><th>原版 F${d.diffReport.oldVer}</th><th>新版 F${d.diffReport.newVer}</th></tr></thead>
            <tbody>
              <tr><td>缺失 / 改名依赖列</td><td><code>金额 (order_amount)</code></td><td style="color:var(--as-danger-ink)">缺失，疑似改名为 <code>实收总额 (pay_total_amt)</code></td></tr>
              <tr><td>金额合计试算对比</td><td><b>${d.diffReport.oldTotal}</b></td><td><b>${d.diffReport.newTotal}</b>（整份替换，不拼历史）</td></tr>
            </tbody>
          </table></div>
          <label class="prop-group" style="margin:0"><span class="prop-label">将原「金额 (order_amount)」重新映射至新版列：</span>
            <select class="select" onchange="UI.modalData.remapCol=this.value">
              <option value="pay_total_amt">实收总额 (pay_total_amt · DECIMAL)</option>
              <option value="gross_amt">下单总额 (gross_amt · DECIMAL)</option>
            </select>
          </label>
        ` : `
          <div style="border:1.5px dashed var(--border);border-radius:12px;padding:20px;background:var(--secondary);text-align:center;display:flex;flex-direction:column;align-items:center;gap:9px">
            <div style="color:var(--primary)">${ic('upload','ic-lg')}</div>
            <div style="font-size:14px;font-weight:650">${isReplace ? '选择新版文件整份替换（历史版本长期保留，不拼接历史月份）' : '支持 .xls、.xlsx、.csv（单文件 ≤ 50 MiB，不限文件数量）'}</div>
            <div style="font-size:12px;color:var(--muted-foreground)">CSV 首行必须有列名；上传后仅本人可见，允许 AI 使用默认关闭</div>
            <div style="display:flex;gap:7px;flex-wrap:wrap;justify-content:center;margin-top:4px">
              ${isReplace ? `
                <button type="button" class="btn btn-sm btn-ok" onclick="triggerPersonalSamplePreset('compat_v2')">演示：兼容新版 F${(targetSrc?.fileVer||1)+1}（自动切换）</button>
                <button type="button" class="btn btn-sm btn-warn" onclick="triggerPersonalSamplePreset('incompat_v2')">演示：改列不兼容新版（停留旧版 + 重映射）</button>
              ` : `
                <button type="button" class="btn btn-sm btn-primary" onclick="triggerPersonalSamplePreset('normal_csv')">演示：标准 CSV</button>
                <button type="button" class="btn btn-sm" onclick="triggerPersonalSamplePreset('xls_legacy')">演示：旧版 .xls 直传</button>
                <button type="button" class="btn btn-sm btn-warn" onclick="triggerPersonalSamplePreset('csv_ambiguous')">演示：CSV 编码/日期核对</button>
                <button type="button" class="btn btn-sm btn-danger" onclick="triggerPersonalSamplePreset('csv_no_header')">演示：无表头 CSV（拦截）</button>
              `}
            </div>
            ${d.fileName && !d.err ? `<div style="font-size:12.5px;color:var(--as-ok-ink);margin-top:4px">${ic('check','ic-sm')} 已就绪：<b>${esc(d.fileName)}</b>（${d.format.toUpperCase()}）</div>` : ''}
          </div>
        `}
        ${d.err ? `<div class="alert alert-danger" data-csv-header-err style="font-size:12.5px"><div class="alert-head">${ic('shieldAlert','ic-sm')} 文件校验拦截</div><div>${esc(d.err)}</div></div>` : ''}
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="UI.modal=null;render()">${d.step==='incompat_diff'?'暂保旧版 F'+d.diffReport.oldVer:'取消'}</button>
        ${d.step !== 'select' || (d.fileName && !d.err) ? `<button class="btn btn-primary" onclick="submitPersonalFileUpload()">${d.step==='incompat_diff'?'确认映射并复验启用新版':d.step==='csv_confirm'?'确认解析配置并入库':'确认上传'}</button>` : ''}
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModal('confirmPersonalAiOn', () => {
  const src = findSourceStrict(UI.modalData?.sourceId);
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card" style="width:min(94vw,490px)" data-confirm-personal-ai onclick="event.stopPropagation()">
      <div class="modal-head"><strong>开启个人文件「允许 AI 使用」确认</strong><button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:10px;font-size:13px">
        <div>即将为个人文件「<b>${esc(src?.name || '')}</b>」开启向本人助手提供表结构信息：</div>
        <ul class="confirm-impact-list">
          <li>仅发送<b>表名、原始列名、字段类型与说明</b>用于生成查询计划；</li>
          <li><b>原始数据行、个人明细与本地采样内容严禁外发</b>给任何外部模型；</li>
          <li>可随时在「个人文件」页关闭本开关。</li>
        </ul>
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="UI.modal=null;render()">保持关闭</button>
        <button class="btn btn-primary" onclick="confirmPersonalAiOn()">确认开启 AI 结构使用</button>
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModule('02', '数据源与文件');
