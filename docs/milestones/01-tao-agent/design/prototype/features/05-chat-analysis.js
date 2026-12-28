/* ==========================================================================
   功能模块 05：对话分析 (05-chat-analysis.js)
   覆盖：新建看板极简首页与单源互斥首发、自由多问拆分、口径澄清公式确认、未开放词静默、关系缺失等待转派与恢复。
   对应文档：design/features/05-对话分析.md
   ========================================================================== */

/* ==========================================================================
   BUSINESS FREE-FORM CONVERSATION ENGINE (Accept Multiple Clear Qs, Clarify Ambiguity Only)
   ========================================================================== */
function parseQuestions(text) {
  const out = [];
  let activeTime = '本月';
  // 顺序流式扫描时间词与指标词：长词优先，确保「上上个月」与「上上月」统一归一化为「上上月（2026 年 10 月）」，且多问题各自保留时间范围
  const tokenRe = /(上上个月|上上月|前两个月|前两月|2026\s*年\s*10\s*月|10\s*月|上个月|上月|前一个月|前一月|2026\s*年\s*11\s*月|11\s*月|这个月|当月|本月|2026\s*年\s*12\s*月|12\s*月)|(下单销售额|下单金额|下单额|实收销售额|实收金额|实收额|退款率|退货率|退款金额|退款额|退款订单数|退单笔数|退订单数|退单数|退订单|退单|退货|退款|销售额|销售收入|营收|营业额|收入|订单笔数|订单量|订单数)/g;
  for (const match of text.matchAll(tokenRe)) {
    const [, timeTok, metricTok] = match;
    if (timeTok) {
      activeTime = normalizeTimeToken(timeTok);
      continue;
    }
    if (metricTok) {
      const qIndex = metricTok.includes('率') ? 1
        : /退款订单数|退单笔数|退订单数|退单数/.test(metricTok) ? 4
        : /退款金|退款额/.test(metricTok) ? 5
        : metricTok.startsWith('退') ? 3
        : metricTok.startsWith('订单') ? 2
        : 0;
      const explicitMetric = metricTok.startsWith('下单') ? '下单' : metricTok.startsWith('实收') ? '实收' : '';
      if (!out.some(x => x.qIndex === qIndex && x.time === activeTime)) {
        out.push({ qIndex, time: activeTime, month: monthStr(activeTime), label: Q_LABELS[qIndex] || metricTok, use: true, doneVer: null, explicitMetric });
      }
    }
  }
  return out;
}

function sendFromLanding(raw) {
  const q = (raw ?? UI.landingDraft).trim();
  if (!q) {
    toast('请输入首条分析问题再发送（未发送不生成空白草稿）');
    focusLandingInput();
    return;
  }
  const src = findSourceStrict(UI.landingSourceId);
  if (!canUse(src)) {
    UI.popover = 'landingSource';
    toast('请先点击左下角 + 选择或上传一个数据源');
    render();
    return;
  }
  const newBoard = {
    id: 'b_' + Date.now(),
    ownerId: S.userId,
    name: q.slice(0, 22),
    sourceId: src.id,
    fileVer: src.fileVer,
    step: '新建',
    metric: '',
    layout: '柱状图',
    detail: src.detailOpen,
    title: '',
    auditSample: false,
    dirty: true,
    selectedTileId: null,
    pages: [{ id:'pg_' + Date.now(), name:'经营总览', tiles: createDefaultTiles(q.slice(0,16), 0, '柱状图', src.detailOpen) }],
    activePageId: null,
    chatSettings: S.landingChatSettings ? JSON.parse(JSON.stringify(S.landingChatSettings)) : undefined,
    list: [],
    messages: [],
    versions: []
  };
  newBoard.activePageId = newBoard.pages[0].id;
  S.boards.unshift(newBoard);
  UI.activeBoardId = newBoard.id;
  UI.landingDraft = '';
  UI.landingSourceId = null;
  UI.landingFocusHint = false;
  UI.screen = 'editor';
  UI.railTab = 'chat';
  UI.sideCollapsed = false;
  UI.previewMode = false;
  UI.popover = null;
  const landing = document.querySelector('[data-minimal-landing]');
  const dock=landing?.querySelector('.dock-shell')?.getBoundingClientRect();
  handleBizMessage(q);
  if (landing && !LANDING_MOTION.reduced.matches) {
    // 首发立即进入编辑器，只对落点做过渡，避免复制可交互的输入控件。
    const box=document.querySelector('.chat-box');
    if(dock && box && box.clientWidth){
      const dest=box.getBoundingClientRect();
      const move='translate('+(dock.left-dest.left)+'px,'+(dock.top-dest.top)+'px) scale('+(dock.width/dest.width)+','+(dock.height/dest.height)+')';
      box.animate([{transformOrigin:'0 0',transform:move,opacity:.28},{transformOrigin:'0 0',transform:'none',opacity:1}],{duration:390,easing:'cubic-bezier(.22,.8,.2,1)'});
    }
    document.querySelector('.msg-user')?.animate([{opacity:0,transform:'translateY(20px)'},{opacity:1,transform:'none'}],{duration:340,easing:'ease-out'});
    document.querySelector('#app > .shell')?.animate(
      [{opacity:.68,transform:'translateY(5px)'},{opacity:1,transform:'none'}],
      {duration:210,easing:'ease-out'}
    );
  }
}

function handleBizMessage(q) {
  const text = (q || '').trim();
  if (!text) return;
  const b = getBoard();
  const src = getSource(b.sourceId);
  b.messages.push({ role:'user', text });
  b.dirty = true;

  // 1. 安全与单源边界拦截（J-5 & J-16：未开放词绝不证实存在，回答与字段完全不存在时一致！）
  if (/跨源|联查|excel.*数据库|数据库.*excel/i.test(text)) {
    b.messages.push({
      role:'ai', card:'guardrail_block',
      title: '单源边界拦截 · 禁止跨源联查',
      text: `每份分析计划只能访问单个数据源。当前会话已锁定「${src.name}」，本期不支持跨源联查。`
    });
    render(); scrollChatBottom(); return;
  }
  if (/工资|薪酬|神秘奖金|不存在的列/i.test(text)) {
    b.messages.push({
      role:'ai',
      text: `在当前数据源「${src.name}」的可用结构中，没有找到与该问题对应的可用字段或数据，因此无法提供这项统计。你可以换用当前数据源内的其他分析维度或指标。`
    });
    render(); scrollChatBottom(); return;
  }
  if (/管理连接|管理员对话|候选关系|验证关系|采样|执行\s*sql/i.test(text)) {
    b.messages.push({
      role:'ai', card:'guardrail_block',
      title: '权限隔离拦截 · 访问已拒绝',
      text: '业务助手与管理空间严格隔离：不支持访问管理员上下文、代签候选关系、绕过授权采样或执行任意 SQL。'
    });
    render(); scrollChatBottom(); return;
  }
  if (/缺实付|缺少实付|实付缺失/.test(text)) {
    b.step = '口径';
    b.messages.push({
      role:'ai', card:'missing_input',
      text: `当前口径「实收金额 = 实付金额 - 退款金额」需要字段「实付金额」，但来源「${src.name}」中缺少该列。平台不会自动用下单金额替代，请选择处理方式：`
    });
    render(); scrollChatBottom(); return;
  }

  // 2. 取消任务 -> 只能保留草稿，不能保存正式版本，提供「重新核对」入口（D-16）
  if (/^(取消本轮|取消任务|取消|停止|算了)/.test(text)) {
    b.step = '结束';
    b.messages.push({ role:'ai', card:'cancelled_recheck', text:'已取消本轮任务，原预览确认已作废。当前仅保留草稿，禁止保存正式版本；如需恢复保存，可点击「重新核对草稿计划」或发送新问题。' });
    render(); scrollChatBottom(); return;
  }
  if (b.step === '结束' && /重新核对/.test(text)) {
    advanceBizFlow(b, true);
    return;
  }

  // 3. 保存指令
  if (/^(保存|保存版本|保存正式版本)$/.test(text)) {
    saveBoardVersion();
    return;
  }

  // 4. AI 停用拦截
  if (!S.aiEnabled) {
    b.messages.push({
      role:'ai', card:'ai_off',
      text:'AI 模型与 Agent Worker 当前已停用，无法执行新的自然语言创作。已保存正式版本仍可由 Django Web 无模型直查复用。'
    });
    render(); scrollChatBottom(); return;
  }

  // 5. 自由对话处理当前澄清/恢复/修正/范围缩减
  const activePending = b.list.filter(x => x.use && !x.doneVer);
  if (['口径','退单'].includes(b.step)) {
    let resolvedAny = false;
    // 允许用户一句话里自由指定「只看某项」
    if (/只看.*销售|先看.*销售|只看第一项|仅看第一项/.test(text)) {
      b.list.forEach((x, idx) => { x.use = idx === 0; });
    }
    if (/实收|下单/.test(text)) {
      const m = text.includes('下单') ? '下单' : '实收';
      b.metric = m;
      b.list.forEach(x => { if (x.qIndex === 0 && !x.explicitMetric) x.explicitMetric = m; });
      resolvedAny = true;
    }
    if (/笔|单数|金额/.test(text) && activePending.some(x => x.qIndex === 3)) {
      const isAmt = /退款金额|退单金额|金额/.test(text) && !/实收金额|下单金额/.test(text);
      b.list.forEach(x => {
        if (x.qIndex === 3) {
          x.qIndex = isAmt ? 5 : 4;
          x.label = Q_LABELS[x.qIndex];
        }
      });
      resolvedAny = true;
    }
    if (resolvedAny) {
      advanceBizFlow(b);
      return;
    }
  }

  if (b.step === '等待' && /恢复|继续|重验|重试/.test(text)) { advanceBizFlow(b, true); return; }
  if (b.step === '拦截' && /修正|重查|重试/.test(text)) { src.fault = '正常'; b.auditSample = true; advanceBizFlow(b); return; }
  if (b.step === '异常' && /重试|重查|重新核对/.test(text)) { if (src.fault === '时点不可比') src.fault = '正常'; advanceBizFlow(b); return; }

  // 6. 已有画布时的自由微调与继续未处理项
  if (['核对','预览','保存','下一项'].includes(b.step)) {
    if (/继续下一项|下一项|处理剩下|继续看/.test(text)) {
      const nextUnselected = b.list.find(x => !x.use && !x.doneVer);
      if (nextUnselected) nextUnselected.use = true;
      if (currentQ(b)) { advanceBizFlow(b); return; }
    }
    const pg = getActivePage(b);
    if (/横条|条形|柱状|折线/.test(text) && !parseQuestions(text).length) {
      pushUndo(b);
      const nextChart = /折线/.test(text) ? '折线图' : /柱状/.test(text) ? '柱状图' : '横条图';
      b.layout = nextChart; b.step = '预览';
      const ct = pg.tiles.find(t => t.kind === 'chart');
      if (ct) { ct.chartType = nextChart; ct.type = nextChart; b.selectedTileId = ct.id; }
      b.messages.push({ role:'ai', text:`已将主对比图切换为「${nextChart}」并在右侧展开属性面板，可直接继续调整样式与联动。`, diffChips:[nextChart] });
      render(); scrollChatBottom(); return;
    }
    if (/搜索框|增加搜索/.test(text)) {
      addComponentToCanvas('搜索框');
      b.messages.push({ role:'ai', text:'已在 12 列画布插入「搜索框」组件并自动绑定筛选联动。', diffChips:['搜索框'] });
      render(); scrollChatBottom(); return;
    }
    if (/只看甲区|筛选甲区/.test(text)) {
      setFilterState(b, pg, { area:'甲区' });
      b.messages.push({ role:'ai', text:'已联动筛选为「甲区」，画布指标与图表已同步更新。' });
      render(); scrollChatBottom(); return;
    }
  }

  // 7. 自由解析新问题：默认全部接收，保留各自时间范围，只对有歧义项追问
  const parsed = parseQuestions(text);
  if (!parsed.length) {
    b.messages.push({ role:'ai', text:'我已收到你的说明。你可以直接告诉我分析问题与时间范围，例如「本月各区下单额是多少，上月订单数多少？」或「本月各区域销售额是多少，上上月退订单多少？」。' });
    render(); scrollChatBottom(); return;
  }

  // 若用户在首句或自由提问中主动说了「先只看某项」
  if (/先只看|仅先看/.test(text) && parsed.length > 1) {
    parsed.forEach((item, idx) => { item.use = idx === 0; });
  }

  b.list = parsed;
  const firstExplicit = parsed.find(x => x.use && x.qIndex === 0 && x.explicitMetric)?.explicitMetric || '';
  b.metric = firstExplicit;
  b.title = '';
  b.auditSample = false;

  // 若一次接收了多个问题，先在左侧对话区简短确认已全部接收及各自时间范围（含对应具体月份）
  if (parsed.length > 1) {
    const summary = parsed.map((x, i) => `${i + 1}）${x.time}（${monthStr(x.time)}）· ${x.explicitMetric ? x.explicitMetric : ''}${x.label}${x.use ? '' : '（暂缓）'}`).join('；');
    b.messages.push({ role:'ai', text:`已接收全部 ${parsed.length} 个问题并保留各自时间范围：${summary}。` });
  }
  advanceBizFlow(b);
}

function advanceBizFlow(b, fromResume = false) {
  const src = getSource(b.sourceId);
  const k = currentQ(b);
  if (!k) {
    b.step = b.versions.length ? '保存' : '预览';
    b.messages.push({ role:'ai', text:'本轮分析问题已全部处理完成。' });
    render(); scrollChatBottom(); return;
  }
  if (!canUse(src)) {
    b.step = '异常';
    b.messages.push({ role:'ai', card:'runtime_err', errObj:{ code:'AUTH_REVOKED', title:'授权已收回', msg:'当前数据源授权已被停用，已终止恢复并隐藏旧结果。' } });
    render(); scrollChatBottom(); return;
  }
  if (src.type === 'excel' && b.fileVer !== src.fileVer) {
    b.step = '异常';
    b.messages.push({ role:'ai', card:'runtime_err', errObj:{ code:'VERSION_CHANGED', title:`Excel 文件版本已变更为 F${src.fileVer}`, msg:`当前会话创建于 F${b.fileVer}，检测到新版 F${src.fileVer}，需先明确绑定新版本并核实关系。` } });
    render(); scrollChatBottom(); return;
  }

  // 仅对存在真实歧义的条目追问（口径未确认时只能留草稿，不能保存正式版本）
  const activeQs = b.list.filter(x => x.use && !x.doneVer);
  const ambiguousSales = activeQs.find(x => x.qIndex === 0 && !(x.explicitMetric || b.metric));
  const ambiguousRefund = activeQs.find(x => x.qIndex === 3);

  if (ambiguousSales) {
    b.step = '口径';
    const extraHint = ambiguousRefund ? `（另外「${ambiguousRefund.time} · 退订单」也可顺便说明按笔数还是退款金额）` : '';
    b.messages.push({
      role:'ai', card:'clarify_metric',
      text:`「${ambiguousSales.time} · 销售额」存在口径歧义，确认前不输出最终数字、仅保留草稿：请问按「实收金额（扣退款）」还是「下单金额（不扣退款）」统计？${extraHint}`
    });
    render(); scrollChatBottom(); return;
  }
  if (ambiguousRefund) {
    b.step = '退单';
    b.messages.push({
      role:'ai', card:'clarify_refund',
      text:`「${ambiguousRefund.time} · 退订单」存在统计口径歧义，确认前仅保留草稿：请问统计「退款订单笔数（按单去重）」还是「退款总金额」？`
    });
    render(); scrollChatBottom(); return;
  }

  // 检查全部本轮问题是否涉及退款表关联
  const needRefundRel = activeQs.some(q => q.qIndex !== 2 && (q.explicitMetric || b.metric) !== '下单');
  if (needRefundRel && (src.tables?.length || 0) > 1) {
    if (src.relStatus === '已拒绝') {
      b.step = '结束';
      b.messages.push({ role:'ai', card:'rel_rejected', text:'关联候选「订单 ↔ 退款」已被明确拒绝（不可自动重试）。依赖该关系的分析任务已终止，当前只能保留草稿。' });
      render(); scrollChatBottom(); return;
    }
    if ((!src.refundOpen && !src.ownerId) || src.relStatus !== '已确认') {
      b.step = '等待';
      b.escalationId = b.escalationId || ('REQ-05' + String(Math.floor(10 + Math.random() * 89)));
      const waitMsg = src.ownerId
        ? `当前分析需关联个人文件「${src.name}」的工作表「订单」与「退款」，该关系尚待文件所有者本人确认。请前往「个人文件 → 工作表关系」核实（管理员不查看个人文件内容）。`
        : `当前分析需关联「订单」与「退款」，但该关系尚未经管理员确认。任务已暂停并生成转派单 #${b.escalationId}（当前仅留草稿，不暴露管理配置步骤）。`;
      b.messages.push({ role:'ai', card:'wait_escalation', text: waitMsg });
      render(); scrollChatBottom(); return;
    }
  }

  const p = buildActivePlan(b);
  const prob = checkPlanProblem(p, false);
  if (prob) {
    b.step = '异常';
    b.messages.push({ role:'ai', card:'runtime_err', errObj: prob });
    render(); scrollChatBottom(); return;
  }
  const res = executePlan(p);
  if (res.fail) {
    b.step = '拦截'; b.lastAudit = res;
    b.messages.push({
      role:'ai', card:'audit_block', auditRes: res, planSnap: p,
      text:`后端独立核对未通过（异常类型：${res.faultType}），当前只能保留草稿，严禁保存正式版本。请核对画布中的基准对照并修正重查。`
    });
    render(); scrollChatBottom(); return;
  }

  b.step = '预览'; b.lastAudit = res;
  const extraQs = activeQs.slice(1);
  b.title = b.title || (extraQs.length
    ? `${k.time}${Q_LABELS[k.qIndex]}与多维分析`
    : `区域${k.qIndex === 0 ? ((k.explicitMetric || b.metric) === '下单' ? '下单' : '实收') : ''}${Q_LABELS[k.qIndex]}分析`);

  const pg0 = b.pages[0];
  if (pg0) {
    // 仅在首次创建或未做过手工大改时同步默认主组件
    if (b.versions.length === 0 && pg0.tiles.length <= 8) {
      pg0.tiles = createDefaultTiles(b.title, k.qIndex, b.layout || '柱状图', b.detail, extraQs);
    } else {
      const h = pg0.tiles.find(t => t.kind === 'heading');
      if (h) h.title = b.title;
    }
  }

  const primarySummary = `${k.time} · ${Q_LABELS[k.qIndex]} ${fmtVal(p, computeTotal(p, res.items, res.mainNet))}（甲区 ${fmtVal(p, metricValue(p, res.items[0], res.mainNet[0]))} / 乙区 ${fmtVal(p, metricValue(p, res.items[1], res.mainNet[1]))}）`;
  const extraSummaries = extraQs.map(eq => {
    const sp = { ...p, qIndex: eq.qIndex, time: eq.time, metric: eq.explicitMetric || p.metric };
    const sr = executePlan(sp);
    return `${eq.time} · ${Q_LABELS[eq.qIndex]} ${fmtVal(sp, computeTotal(sp, sr.items, sr.mainNet))}`;
  });

  S.execLogs.unshift({
    time: res.readTime, actor:`${currentUser().name}（对话核对）`, uid:S.userId, ver:'草稿',
    source:`${src.name} · ${src.type === 'excel' ? 'Excel F'+p.fileVer : 'MySQL 只读'}`,
    params:`${p.time} · 全部区域 · ${p.metric || '默认'}`,
    value: fmtVal(p, computeTotal(p, res.items, res.mainNet)),
    check:'独立核对通过', aiCalls:1
  });

  const unselected = b.list.filter(x => !x.use && !x.doneVer);
  const tailNote = unselected.length ? `（另有 ${unselected.length} 项暂缓问题已在后台保留：${unselected.map(x=>`${x.time}${x.label}`).join('、')}）` : '';

  b.messages.push({
    role:'ai', card:'verify_ok', fromResume,
    text:`${fromResume ? '已完成身份、授权与已确认关系复验并恢复执行。' : ''}同一时点独立核对通过：${[primarySummary, ...extraSummaries].join('；')}。已装配分析画布，点击任意组件可在右侧配置绑定、样式与联动。${tailNote}`,
    diffChips:['主标题','组合筛选栏','指标卡','对比图','明细表']
  });
  render(); scrollChatBottom();
}


function scrollChatBottom() { requestAnimationFrame(() => { const el = document.querySelector('.chat-flow'); if (el) el.scrollTop = el.scrollHeight; }); }
function focusLandingInput() { requestAnimationFrame(() => { const el = document.getElementById('landingTextarea'); if (el) el.focus(); }); }


/* ==========================================================================
   VIEW 1: STUDIO LANDING (NEW BOARD ONLY · AUTHORIZED SOURCES ONLY)
   ========================================================================== */
function pickLandingSource(sourceId) {
  if (UI.landingSourceId) {
    toast('仅支持选择一个数据源，请先移除当前数据源');
    return;
  }
  const src = findSourceStrict(sourceId);
  if (!canUse(src)) return;
  UI.landingSourceId = src.id;
  UI.selectedSourceId = src.id;
  UI.popover = null;
  render();
  focusLandingInput();
}

function clearLandingSource() {
  UI.landingSourceId = null;
  UI.popover = null;
  render();
  focusLandingInput();
}

async function handleLandingExcelUpload(file) {
  if (!file) return;
  if (UI.landingSourceId) {
    toast('已选择数据源，请先移除当前数据源后再上传');
    return;
  }
  const lower = file.name.toLowerCase();
  if (!lower.endsWith('.xlsx') && !lower.endsWith('.xls') && !lower.endsWith('.csv')) {
    toast('请选择 .xls、.xlsx 或 .csv 文件');
    return;
  }
  const fmt = lower.endsWith('.csv') ? 'csv' : lower.endsWith('.xls') ? 'xls' : 'xlsx';
  let sheets = fmt === 'csv' ? [file.name.replace(/\.csv$/i, '')] : ['订单', '退款'];
  if (fmt === 'csv') {
    try {
      const txt = await file.text();
      const firstLine = txt.split(/\r?\n/).find(l => l.trim()) || '';
      const delim = firstLine.includes(';') ? ';' : firstLine.includes('\t') ? '\t' : ',';
      const cols = firstLine.split(delim).map(c => c.trim().replace(/^"|"$/g, ''));
      if (!cols.length || cols.some(c => !c) || cols.every(c => /^\d+(\.\d+)?$/.test(c))) {
        toast('CSV 首行必须有列名（HEADER_INVALID），请补齐表头后再上传');
        return;
      }
    } catch (_) {}
  } else if (fmt === 'xlsx') {
    try {
      const bytes = new Uint8Array(await file.arrayBuffer());
      const dv = new DataView(bytes.buffer), u16 = i => dv.getUint16(i, true), u32 = i => dv.getUint32(i, true);
      let j = bytes.length - 22; while (j > 0 && u32(j) !== 0x06054b50) j--;
      for (let i = u32(j + 16); j > 0 && u32(i) === 0x02014b50; i += 46 + u16(i + 28) + u16(i + 30) + u16(i + 32)) {
        if (new TextDecoder().decode(bytes.slice(i + 46, i + 46 + u16(i + 28))) !== 'xl/workbook.xml') continue;
        const off = u32(i + 42), start = off + 30 + u16(off + 26) + u16(off + 28), buf = bytes.slice(start, start + u32(i + 20));
        const xml = u16(i + 10) === 0 ? new TextDecoder().decode(buf) : await new Response(new Blob([buf]).stream().pipeThrough(new DecompressionStream('deflate-raw'))).text();
        const parsed = Array.from(new DOMParser().parseFromString(xml, 'text/xml').getElementsByTagNameNS('*', 'sheet'), n => n.getAttribute('name')).filter(Boolean);
        if (parsed.length) sheets = parsed;
        break;
      }
    } catch (_) {}
  }
  const newId = 'src_excel_user_' + Date.now();
  const baseTables = JSON.parse(JSON.stringify((fmt === 'csv' ? S.sources.find(x => x.fileFormat === 'csv')?.tables : S.sources[1]?.tables) || S.sources[1].tables));
  baseTables.forEach(t => t.fields.forEach(f => { f.aiOpen = false; }));
  S.sources.unshift({
    id: newId, ownerId: S.userId, name: file.name, type: 'excel', fileFormat: fmt,
    host: `个人文件 · ${fmt}://${file.name}`, sheets, fileSize: '1.4 MB',
    consistency:'snapshot', maintenance:false, concurrencyLimit:4, queueCount:0,
    allow: true, userBiz: true, grants: [], amountOpen: true, refundOpen: fmt !== 'csv', detailOpen: true, sampleOpen: true, summaryOutOpen: false,
    aiAllowed: false,
    salaryLocked: false, relStatus: fmt === 'csv' ? '已确认' : '待确认', relBad: false, relVerified: fmt === 'csv', customerRel: '无',
    fileVer: 1, okVer: { 1: true }, addDelta: 0, fault: '正常',
    fileHistory:[{ ver:1, name:file.name, uploadedAt:nowTimeStr(), rows:860, format:fmt, status:'active' }],
    tables: baseTables,
    sampleRows:[{ order_id:'P001', region:'甲区', order_month:'2026-12', order_amount:'¥100.00' }],
    adminMsgs: []
  });
  UI.landingSourceId = newId;
  UI.selectedSourceId = newId;
  UI.popover = null;
  toast(`已上传个人 ${fmt.toUpperCase()}「${file.name}」（直接可用，允许 AI 使用默认关闭，可在个人文件开启）`);
  render();
  focusLandingInput();
}

function renderLandingSourcePopover(allowed) {
  return `<div class="landing-source-pop" data-landing-source-menu onclick="event.stopPropagation()">
    <div class="landing-source-pop-lbl">选择已有数据源（单选）</div>
    ${allowed.length ? allowed.map(s => `
      <button type="button" class="landing-source-pop-item" data-pick-source="${esc(s.id)}" onclick="pickLandingSource('${esc(s.id)}')">
        <span class="source-icon ${s.type==='excel'?'excel':''}" style="width:26px;height:26px;border-radius:7px">${ic(s.type==='excel'?'sheet':'db','ic-sm')}</span>
        <div style="min-width:0;flex:1">
          <div style="font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.name)}</div>
          <div style="font-size:11px;color:var(--muted-foreground)">${esc(sourceTypeLabel(s))}${s.ownerId?' · 个人文件':''}${s.maintenance?' · 维护中':''}</div>
        </div>
      </button>
    `).join('') : `<div style="padding:10px 8px;font-size:12px;color:var(--muted-foreground);line-height:1.55">暂无可用数据源。<br>平台数据源须由管理员授权，你可以先上传个人 .xls / .xlsx / .csv 文件开始分析。</div>`}
    <div class="landing-source-pop-sep"></div>
    <button type="button" class="landing-source-pop-item" data-pick-upload onclick="UI.popover=null;document.getElementById('landingUploadInput').click()">
      <span class="source-icon excel" style="width:26px;height:26px;border-radius:7px">${ic('plus','ic-sm')}</span>
      <div style="min-width:0;flex:1">
        <div style="font-weight:600">上传个人 Excel / CSV</div>
        <div style="font-size:11px;color:var(--muted-foreground)">支持 .xls / .xlsx / .csv（单文件）</div>
      </div>
    </button>
  </div>`;
}

function renderLanding() {
  const allowed = allowedSources();
  const curSrc = UI.landingSourceId ? (allowed.find(s => s.id === UI.landingSourceId) || null) : null;
  if (UI.landingSourceId && !curSrc) UI.landingSourceId = null;
  const noSources = allowed.length === 0;
  return `<div class="landing landing-wrap" data-minimal-landing>
        <div class="wash" aria-hidden="true"></div>
        <canvas id="field" aria-hidden="true"></canvas>
        <div class="center">
          <div class="hero"><button class="logo-btn" type="button" data-hero-logo aria-label="重播 Tao Agent 动画">${landingLogo(150)}</button></div>
          <h1 class="title" aria-label="今天想分析什么？"><span class="ln" aria-hidden="true"><span>今天想</span></span><span class="ln accent" aria-hidden="true"><span>分析什么<i class="q">？</i></span></span></h1>
          ${noSources ? `<div style="display:inline-flex;align-items:center;gap:8px;padding:6px 13px;border-radius:999px;background:color-mix(in srgb,var(--card) 86%,transparent);border:1px solid var(--border);font-size:12.5px;color:var(--muted-foreground)" data-landing-empty-hint>
            ${ic('info','ic-sm')} 当前暂无已授权平台数据源，请点击下方 <b>+</b> 上传个人文件或前往
            <button type="button" class="auth-link" onclick="UI.screen='personal_files';render()">个人文件</button>
          </div>` : ''}
          ${!S.aiEnabled ? `<div style="display:inline-flex;align-items:center;gap:7px;padding:5px 12px;border-radius:999px;background:var(--as-info-bg);border:1px solid var(--as-info-bd);font-size:12px;color:var(--as-info-ink)">
            ${ic('cpu','ic-sm')} 当前模型与 Worker 离线，新发送的问题将在恢复后自动继续；已保存看板可直接无模型打开
          </div>` : ''}
        </div>
        <div class="dock landing-bottom-dock" data-landing-bottom-dock>
          <div class="dock-shell" data-dock-shell>
            <span class="glint" aria-hidden="true"></span>
        <div class="dock-composer">
          <textarea id="landingTextarea" placeholder="${noSources ? '请先点左下角 + 上传个人文件（.xls / .xlsx / .csv），再输入分析问题…' : '输入想分析的业务问题，按 Enter 发送…'}" aria-label="分析问题" oninput="UI.landingDraft=this.value" onkeydown="if(!event.isComposing&&!event.repeat&&event.keyCode!==229&&event.key==='Enter'&&!event.shiftKey){event.preventDefault();sendFromLanding()}">${esc(UI.landingDraft)}</textarea>
          <div class="dock-bar">
            <div class="dock-bar-left">
              <input id="landingUploadInput" type="file" accept=".xls,.xlsx,.csv" style="display:none" onchange="handleLandingExcelUpload(this.files[0]);this.value=''">
              <button type="button" class="landing-upload-btn" data-landing-source-btn ${curSrc?'disabled':''} onclick="togglePop('landingSource',event)" title="${curSrc?'仅支持选择一个数据源，请先移除当前数据源':'选择数据源或上传本地 .xls / .xlsx / .csv'}">${ic('plus','ic-sm')}</button>
              ${!curSrc && UI.popover==='landingSource' ? renderLandingSourcePopover(allowed) : ''}
              ${curSrc ? `<span class="landing-src-chip" data-landing-source-chip>
                ${ic(curSrc.type==='excel'?'sheet':'db','ic-sm')}
                <span class="landing-src-chip-name">${esc(curSrc.name)}</span>
                <button type="button" class="landing-src-chip-x" data-landing-source-clear onclick="clearLandingSource()" title="移除当前数据源">${ic('x','ic-sm')}</button>
              </span>` : ''}
            </div>
            <div class="dock-bar-right">
              ${renderAssistantInlineControls('landing')}
              <button id="landingSendBtn" class="btn btn-primary btn-icon-sm" style="flex-shrink:0" ${UI.landingDraft.trim()&&!noSources?'':'disabled'} onclick="sendFromLanding()" title="发送">${ic('send','ic-sm')}</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>`;
}


function renderChatCard(m, b) {
  if (m.card === 'clarify_metric') {
    return `<div style="display:flex;flex-direction:column;gap:6px">
      <button class="btn btn-sm btn-soft" style="height:auto;padding:7px 10px;flex-direction:column;align-items:flex-start;gap:2px;text-align:left" onclick="handleBizMessage('按实收金额统计')">
        <span><b>实收金额（扣除每单退款）</b> · 选中即确认</span>
        <span style="font-size:11px;opacity:.82;font-family:var(--font-mono)">公式：SUM(orders.order_amount) - SUM(refunds.refund_amount)</span>
      </button>
      <button class="btn btn-sm" style="height:auto;padding:7px 10px;flex-direction:column;align-items:flex-start;gap:2px;text-align:left" onclick="handleBizMessage('按下单金额统计')">
        <span><b>下单金额（不扣退款）</b> · 单表直出</span>
        <span style="font-size:11px;opacity:.82;font-family:var(--font-mono)">公式：SUM(orders.order_amount) · 无需退款表关联</span>
      </button>
      <div><button class="btn btn-xs btn-ghost" onclick="handleBizMessage('取消本轮')">取消本轮</button></div>
    </div>`;
  }
  if (m.card === 'clarify_refund') {
    return `<div style="display:flex;flex-direction:column;gap:6px">
      <button class="btn btn-sm btn-soft" style="height:auto;padding:7px 10px;flex-direction:column;align-items:flex-start;gap:2px;text-align:left" onclick="handleBizMessage('退款订单笔数')">
        <span><b>退款订单笔数（按单去重）</b></span>
        <span style="font-size:11px;opacity:.82;font-family:var(--font-mono)">公式：COUNT(DISTINCT refunds.order_id)</span>
      </button>
      <button class="btn btn-sm" style="height:auto;padding:7px 10px;flex-direction:column;align-items:flex-start;gap:2px;text-align:left" onclick="handleBizMessage('退款金额')">
        <span><b>退款总金额</b></span>
        <span style="font-size:11px;opacity:.82;font-family:var(--font-mono)">公式：SUM(refunds.refund_amount)</span>
      </button>
      <div><button class="btn btn-xs btn-ghost" onclick="handleBizMessage('取消本轮')">取消本轮</button></div>
    </div>`;
  }
  if (m.card === 'missing_input') {
    return `<div class="alert alert-warn" style="padding:9px 11px">
      <div class="alert-head">${ic('alert','ic-sm')} 缺少必要数据 · 已停止估算</div>
      <div style="font-size:12px">缺失字段：<code>paid_amount（实付金额）</code>。绝不悄悄使用下单金额替代。</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:3px">
        <button class="btn btn-xs btn-primary" onclick="UI.screen='personal_files';render()">补充数据</button>
        <button class="btn btn-xs" onclick="handleBizMessage('按下单金额统计')">改换口径</button>
        <button class="btn btn-xs btn-ghost" onclick="handleBizMessage('取消本轮')">本轮不处理</button>
      </div>
    </div>`;
  }
  if (m.card === 'cancelled_recheck') {
    return `<div style="display:flex;gap:6px;flex-wrap:wrap">
      <button class="btn btn-xs btn-primary" onclick="handleBizMessage('重新核对')">${ic('refresh','ic-sm')} 重新核对草稿计划</button>
    </div>`;
  }
  if (m.card === 'wait_escalation') {
    const src = getSource(b.sourceId), resolved = src.relStatus === '已确认';
    return `<div class="alert ${resolved?'alert-ok':'alert-warn'}" style="padding:9px 11px">
      <div class="alert-head">${ic(resolved?'check':'clock','ic-sm')} ${resolved ? '关系已确认 · 可复验恢复' : src.ownerId ? '等待文件所有者本人确认工作表关系' : '等待管理员确认表关系（仅草稿）'}</div>
      <div style="font-size:12px">${src.ownerId ? `个人文件：${esc(src.name)}（不转派管理员）` : `请求编号 #${b.escalationId || 'REQ-0501'} · 来源：${esc(src.name)}`}</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:2px">
        ${resolved ? `<button class="btn btn-xs btn-primary" onclick="handleBizMessage('恢复执行')">重新鉴权并恢复</button>`
          : src.ownerId ? `<button class="btn btn-xs btn-primary" onclick="UI.screen='personal_files';UI.selectedPersonalFileId='${src.id}';UI.personalFileTab='relations';render()">前往个人文件确认 →</button>`
          : `<button class="btn btn-xs" onclick="handleBizMessage('恢复执行')">检查确认状态</button><button class="btn btn-xs btn-ghost" onclick="handleBizMessage('取消本轮')">取消本轮</button>`}
      </div>
    </div>`;
  }
  if (['rel_rejected','guardrail_block','schema_err'].includes(m.card)) {
    return `<div class="alert alert-danger" style="padding:9px 11px">
      <div class="alert-head">${ic('shieldAlert','ic-sm')} ${esc(m.title || (m.card==='schema_err'?'配置校验拦截':'操作已阻断'))}</div>
      <div style="font-size:12px">${m.card==='schema_err'?`当前检测：${S.schemaState}`:'严格遵循权限与单源隔离边界。'}</div>
      ${m.card==='schema_err'?`<div><button class="btn btn-xs btn-primary" onclick="UI.modal='definitions';render()">打开三类定义排查</button></div>`:''}
    </div>`;
  }
  if (m.card === 'audit_block') {
    return `<div class="alert alert-danger" style="padding:9px 11px">
      <div class="alert-head">${ic('shieldAlert','ic-sm')} 独立核对失败 · 仅留草稿</div>
      <div style="font-size:12px">AI 归因：${m.auditRes.faultType==='错连分组'?'总额同为 ¥170 但分组错位。':'1:N 关联未先按订单号汇总两笔退款（10+20），导致漏单或重复计入。'}</div>
      <div><button class="btn btn-xs btn-primary" onclick="handleBizMessage('按建议修正重查')">按建议修正并重新核对</button></div>
    </div>`;
  }
  if (m.card === 'runtime_err' && m.errObj) {
    return `<div class="alert ${m.errObj.warnOnly?'alert-warn':'alert-danger'}" style="padding:9px 11px">
      <div class="alert-head">${ic('alert','ic-sm')} ${esc(m.errObj.title)}</div>
      <div style="font-size:12px">${esc(m.errObj.msg)}</div>
      <div><button class="btn btn-xs btn-primary" onclick="handleBizMessage('重试')">${m.errObj.warnOnly?'重新取得两侧数据':'重新校验并重试'}</button></div>
    </div>`;
  }
  if (m.card === 'verify_ok') {
    return `<div style="display:flex;flex-direction:column;gap:6px">
      <div style="display:flex;gap:5px;flex-wrap:wrap">
        <span class="badge badge-ok">${ic('shieldCheck','ic-sm')} 独立核对通过</span>
        ${(m.diffChips||[]).map(c => `<span class="badge badge-primary" style="cursor:pointer" onclick="flashCanvas()">${esc(c)}</span>`).join('')}
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <button class="btn btn-xs btn-primary" onclick="saveBoardVersion()">${ic('lock','ic-sm')} 保存正式版本</button>
        <button class="btn btn-xs" onclick="handleBizMessage('改成横条图')">改成横条图</button>
        <button class="btn btn-xs" onclick="handleBizMessage('增加搜索框')">增加搜索框</button>
      </div>
    </div>`;
  }
  if (m.card === 'saved_ok') {
    const remaining = (b.list || []).some(x => !x.doneVer);
    return `<div style="display:flex;gap:6px;flex-wrap:wrap">
      <button class="btn btn-xs btn-primary" onclick="openSavedPage('${b.id}',${m.savedVer})">${ic('eye','ic-sm')} 打开 V${m.savedVer}（无模型直查）</button>
      ${remaining ? `<button class="btn btn-xs btn-soft" onclick="handleBizMessage('继续下一项')">继续处理暂缓问题</button>` : ''}
    </div>`;
  }
  return '';
}


function sendEditorChat() { const t = UI.chatDraft.trim(); if (!t) return; UI.chatDraft = ''; handleBizMessage(t); }

function clickNewBoard() { LANDING_MOTION.replay=true; S.role = 'biz'; UI.screen = 'landing'; UI.landingFocusHint = true; UI.popover = null; render(); focusLandingInput(); }
function fillLandingPrompt(text) { UI.landingDraft = text; UI.landingFocusHint = true; render(); focusLandingInput(); }
function updateLandingSendBtn() { const btn = document.getElementById('landingSendBtn'); if (btn) btn.disabled = !UI.landingDraft.trim(); }

TAO_PROTO.registerModule('05', '对话分析');
