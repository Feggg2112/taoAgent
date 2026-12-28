/* ==========================================================================
   功能模块 06：查询与核对 (06-query-verify.js)
   覆盖：统一查询计划构建与执行、保存门禁、文件错连基准对照、四库实时未核实、组件级隔离计算、三类定义与执行审计弹窗。
   对应文档：design/features/06-查询与核对.md
   ========================================================================== */

/* ==========================================================================
   SAVE GATE & CORE CALCULATION ENGINE
   ========================================================================== */
function hasUnconfirmedAmbiguity(b) {
  const active = (b?.list || []).filter(x => x.use && !x.doneVer);
  if (active.some(x => x.qIndex === 3)) return true;
  if (active.some(x => x.qIndex === 0 && !(x.explicitMetric || b.metric))) return true;
  return false;
}

function getSaveBlockReason(b) {
  if (!b) return { code:'NO_BOARD', short:'无看板', msg:'未找到目标看板。' };
  if (b.step === '结束') {
    return { code:'CANCELLED', short:'任务已取消', msg:'当前任务已取消或终止，只能保留草稿，不能保存正式版本。' };
  }
  if (['口径','退单','新建'].includes(b.step) || hasUnconfirmedAmbiguity(b)) {
    return { code:'UNCONFIRMED', short:'口径未确认', msg:'存在尚未确认的计算口径，当前只能保留草稿，请先在左侧对话中明确口径并完成核对。' };
  }
  if (b.step === '等待') {
    return { code:'WAITING_REL', short:'等待关系确认', msg:'表关系尚未经管理员确认，任务已暂停，只能保留草稿，不能保存正式版本。' };
  }
  if (b.step === '拦截' || (b.lastAudit && b.lastAudit.fail)) {
    return { code:'AUDIT_FAIL', short:'核对失败', msg:'后端独立核对未通过，只能保留草稿，严禁保存正式版本。' };
  }
  if (b.step === '异常') {
    return { code:'RUNTIME_ERR', short:'执行异常', msg:'当前存在运行期或时点一致性异常，只能保留草稿，不能保存正式版本。' };
  }
  if (b.componentFaults && Object.keys(b.componentFaults).length > 0) {
    return { code:'COMPONENT_FAULT', short:'组件取数异常', msg:'画布中存在尚未核实或取数异常的组件，当前只能保留草稿，修正并核对通过后才可保存正式版本。' };
  }
  const emptyPg = (b.pages || []).find(pg => !pg.tiles.length);
  if (emptyPg) {
    return { code:'EMPTY_PAGE', short:'存在空页', msg:`页面「${emptyPg.name}」为空页，请至少保留 1 个组件后再保存正式版本。` };
  }
  if (S.schemaState !== '配置有效') {
    return { code:'SCHEMA_ERR', short:'Schema 校验失败', msg:`JSON Schema 与引用检查未通过（${S.schemaState}），只能保留草稿，不能保存正式版本。` };
  }
  const p = buildActivePlan(b);
  const prob = checkPlanProblem(p, false);
  if (prob) {
    return { code: prob.code, short: prob.title, msg:`${prob.title}，当前只能保留草稿，不能保存正式版本。` };
  }
  const res = executePlan(p);
  if (res.fail) {
    return { code:'AUDIT_FAIL', short:'核对失败', msg:'后端独立核对未通过，只能保留草稿，严禁保存正式版本。' };
  }
  return null;
}

function checkPlanProblem(p, isGuest = false) {
  const src = findSourceStrict(p?.sourceId);
  const b = findBoardStrict(p?.boardId);
  const userId = isGuest ? ownerOf(findBoardStrict(findShareStrict(UI.activeShareId)?.boardId)) : S.userId;
  if (!canUse(src, userId)) return { code:'ACCESS_REVOKED', title:'数据源授权已收回或无权访问', msg:'当前用户或分享凭据已失去该数据源访问权，系统已立即清空旧数据并拦截后续取数。' };
  if (src.maintenance) return { code:'SOURCE_PAUSED', title:'数据源临时维护中', msg:'管理员已将该数据源切换为维护模式，查询已暂停并清空旧数据。维护结束后将自动恢复，无需重新申请权限。', warnOnly:true };
  if (b && b.dataBindingDetached) return { code:'DATA_DETACHED', title:'已解除数据绑定', msg:'该看板已解除对原文件的数据绑定，可查看定义但暂不能取数。请重新绑定可用文件后核对。', warnOnly:true };
  if (p.qIndex !== 2 && !src.amountOpen) return { code:'FIELD_MISSING', title:'必需字段「金额」已移除或未授权', msg:'分析计划依赖字段「订单.金额」，当前授权目录已移除该字段，禁止用零值掩盖结果。' };
  if (p.qIndex !== 2 && p.metric !== '下单') {
    if (!src.refundOpen && !src.ownerId) return { code:'TABLE_DENIED', title:'退款表未开放', msg:'当前实收/退款口径依赖「退款」表，但该表未处于开放范围。' };
    if (src.tables && src.tables.length > 1) {
      const verConfirmed = p.fileVer === src.fileVer ? src.relStatus === '已确认' : !!src.okVer[p.fileVer];
      if (!verConfirmed) return { code:'REL_UNCONFIRMED', title:'表关系未确认或已失效', msg: src.ownerId ? '该个人文件的工作表关联尚未由文件所有者本人确认，请前往「个人文件 → 工作表关系」核实。' : (src.relStatus === '已拒绝' ? '管理员已明确拒绝「订单 ↔ 退款」候选关系，依赖该关系的查询已终止。' : '「订单 ↔ 退款」关系尚未经管理员确认，业务查询无法自动放行。') };
    }
  }
  if (p.detail && !src.detailOpen && !isGuest) return { code:'DETAIL_DENIED', title:'订单明细权限已收回', msg:'当前页面启用了订单明细，但数据源已关闭明细授权。请恢复权限或在明细表属性中关闭明细。' };
  if (src.fault === '数据库实时未核实') {
    return {
      code:'VERIFICATION_INCONCLUSIVE', warnOnly:true,
      title:'未核实 · 实时复核一次后仍不一致',
      msg:`${src.dbEngine || '数据库'}采用最新数据实时查询：首次核对不一致后已完整重算并独立复核 1 次（共 2 轮，不进行第 3 轮），结果仍未一致。当前不展示数字、仅保留草稿，禁止正式保存与分享。若两次差异相同，请优先检查表关系与计算口径。`
    };
  }
  if (src.fault === '时点不可比') return { code:'VERIFICATION_INCONCLUSIVE', title:'未核实（实时数据持续变化）', msg:'关联前基准与主查询在首次不一致后已按最新数据完整重算并复核一次，两次读取间源数据仍在变化，当前标为「未核实」，不展示数字且禁止发布。', warnOnly:true };
  if (['缺少金额字段','文件不可读','资源超限','查询超时'].includes(src.fault)) {
    return { code:'RUNTIME_ERR', title:`执行受阻 · ${src.fault}`, msg:`共享查询服务在执行阶段捕获异常「${src.fault}」，已停止受影响操作并拒绝用零值掩盖失败。修正后请重新校验。` };
  }
  return null;
}

function executePlan(p) {
  const src = findSourceStrict(p.sourceId) || S.sources[0];
  const auditFault = ['漏单','重复计入','错连分组'].includes(src.fault);
  const isAuditSample = p.auditSample || auditFault;
  let base = isAuditSample
    ? [100, 100]
    : (src.type === 'excel' ? [110 + (p.fileVer || 1) * 10, 80] : [100 + (src.addDelta || 0), 50]);
  if (!isAuditSample && p.time === '上月') base = [80, 65];
  if (!isAuditSample && p.time === '上上月') base = [90, 75];

  const items = base.map((price, idx) => ({
    id: idx === 0 ? 'A001' : 'A002',
    area: idx === 0 ? '甲区' : '乙区',
    month: monthStr(p.time),
    price,
    refunds: (p.qIndex === 2 || p.metric === '下单') ? [] : (idx === 0 ? (isAuditSample ? [10, 20] : (p.time !== '本月' ? [15] : [])) : [])
  }));

  const baseline = items.map(x => x.price - x.refunds.reduce((a, b) => a + b, 0));
  let mainNet = [...baseline];
  if (src.fault === '漏单') mainNet = [baseline[0]];
  if (src.fault === '重复计入') mainNet = [baseline[0] + 100, baseline[1]];
  if (src.fault === '错连分组') mainNet = [baseline[1], baseline[0]];

  const fail = baseline.length !== mainNet.length || baseline.some((v, i) => mainNet[i] !== v);
  return { items, baseline, mainNet, fail, faultType: src.fault, isAuditSample, readTime: new Date().toLocaleTimeString('zh-CN', { hour12:false }) };
}

function metricValue(p, item, netVal) {
  if (p.qIndex === 1) return item.price ? +(((item.price - netVal) / item.price) * 100).toFixed(2) : 0;
  if (p.qIndex === 2) return 1;
  if (p.qIndex === 4) return item.refunds.length > 0 ? 1 : 0;
  if (p.qIndex === 5) return item.price - netVal;
  return p.metric === '下单' ? item.price : netVal;
}
function fmtVal(p, v) {
  if (p.qIndex === 1) return `${+Number(v).toFixed(2)}%`;
  if (p.qIndex === 2 || p.qIndex === 4) return `${v} 单`;
  return `¥${Number(v).toLocaleString('zh-CN')}`;
}
function computeTotal(p, items, nets) {
  if (!items.length) return 0;
  if (p.qIndex === 1) {
    const gross = items.reduce((a, x) => a + x.price, 0);
    const netSum = nets.reduce((a, x) => a + x, 0);
    return gross ? +(((gross - netSum) / gross) * 100).toFixed(2) : 0;
  }
  return items.reduce((a, x, i) => a + metricValue(p, x, nets[i]), 0);
}

function buildPageRows(p, res, page) {
  const hasMonthDim = (page?.tiles || []).some(t => ['chart','donut'].includes(t.kind) && t.dim === '月份');
  if (!hasMonthDim || res.isAuditSample) {
    return res.items.map((x, idx) => ({ ...x, net: res.mainNet[idx], val: metricValue(p, x, res.mainNet[idx]) }));
  }
  const timeList = ['上上月', '上月', '本月'];
  const idPrefixes = { '上上月':'C', '上月':'B', '本月':'A' };
  const rows = [];
  for (const tl of timeList) {
    const subPlan = { ...p, time: tl };
    const subRes = tl === p.time ? res : executePlan(subPlan);
    const pref = idPrefixes[tl] || 'A';
    subRes.items.forEach((x, idx) => {
      const id = tl === '本月' ? x.id : `${pref}00${idx + 1}`;
      rows.push({ ...x, id, net: subRes.mainNet[idx], val: metricValue(subPlan, x, subRes.mainNet[idx]) });
    });
  }
  return rows;
}

function getTileFilteredRows(tile, page, allRows, flt, ignoreSelfDim = false) {
  const pageFilterNodes = (page?.tiles || []).filter(t => ['filter_bar','select_filter','search_box','segment_filter'].includes(t.kind));
  const listen = Array.isArray(tile.listenFilters) ? tile.listenFilters : null;
  // 若该组件显式取消监听所有当前页筛选器，则不受筛选器过滤（实时体现联动配置效果）
  const activeListening = !pageFilterNodes.length || !listen ? true : pageFilterNodes.some(fn => listen.includes(fn.id));
  if (!activeListening) return allRows;
  const skipArea = ignoreSelfDim && (tile.dim || '区域') === '区域';
  const skipMonth = ignoreSelfDim && tile.dim === '月份';
  const skipOrder = ignoreSelfDim && tile.dim === '订单号';
  const fArea = flt.area || '全部';
  const fMonth = flt.month || '全部';
  const fOrder = flt.orderId || '全部';
  const fSearch = (flt.search || '').trim().toLowerCase();
  return allRows.filter(x =>
    (skipArea || fArea === '全部' || x.area === fArea) &&
    (skipMonth || fMonth === '全部' || x.month === fMonth) &&
    (skipOrder || fOrder === '全部' || x.id === fOrder) &&
    (!fSearch || x.id.toLowerCase().includes(fSearch) || x.area.includes(flt.search.trim()) || x.month.includes(flt.search.trim()))
  );
}

function computeTileValue(tile, p, filtered) {
  const pre = tile.prefix || '', suf = tile.suffix || '';
  if (tile.overrideQ) {
    const subPlan = { ...p, qIndex: tile.overrideQ.qIndex, time: tile.overrideQ.time, metric: tile.overrideQ.metric || p.metric };
    const subRes = executePlan(subPlan);
    const areaSet = new Set(filtered.map(x => x.area));
    const subItems = subRes.items.map((x, i) => ({ ...x, net: subRes.mainNet[i] })).filter(x => !filtered.length ? false : areaSet.has(x.area));
    const tot = computeTotal(subPlan, subItems, subItems.map(x => x.net));
    return { display: pre + fmtVal(subPlan, tot) + suf, raw: tot, subTime: tile.overrideQ.time };
  }
  if (!filtered.length) return { display: pre + '0' + suf, raw:0 };
  if (tile.agg === '计划指标') {
    const tot = computeTotal(p, filtered, filtered.map(x => x.net));
    return { display: pre + fmtVal(p, tot) + suf, raw: tot };
  }
  if (tile.agg === '计数') return { display: `${pre}${filtered.length}${suf || ' 笔'}`, raw: filtered.length };
  if (tile.agg === '去重计数') {
    const uniq = new Set(filtered.map(x => tile.metricField==='订单号'?x.id : tile.metricField==='月份'?x.month : x.area)).size;
    return { display: `${pre}${uniq}${suf || (tile.metricField==='区域'?' 区':' 项')}`, raw: uniq };
  }
  const vals = filtered.map(x => tile.table === '退款' || tile.metricField === '退款额' ? x.refunds.reduce((a,c)=>a+c,0) : x.price);
  const sum = vals.reduce((a,c)=>a+c,0);
  const val = tile.agg === '平均值' ? +(sum / vals.length).toFixed(1) : sum;
  return { display: `${pre}¥${val.toLocaleString('zh-CN')}${suf}`, raw: val };
}

function computeTileGroups(tile, p, filtered) {
  const map = new Map();
  for (const x of filtered) {
    const key = tile.dim === '订单号' ? x.id : tile.dim === '月份' ? x.month : x.area;
    const prev = map.get(key) || { key, items:[], nets:[], val:0 };
    prev.items.push(x); prev.nets.push(x.net);
    map.set(key, prev);
  }
  return [...map.values()].map(g => {
    let val = 0, display = '';
    if (tile.agg === '计划指标') {
      val = computeTotal(p, g.items, g.nets);
      display = fmtVal(p, val);
    } else if (tile.agg === '计数') {
      val = g.items.length; display = `${val} 笔`;
    } else if (tile.agg === '去重计数') {
      val = new Set(g.items.map(x => x.id)).size; display = `${val} 项`;
    } else {
      const nums = g.items.map(x => tile.table==='退款'||tile.metricField==='退款额' ? x.refunds.reduce((a,c)=>a+c,0) : x.price);
      const s = nums.reduce((a,c)=>a+c,0);
      val = tile.agg === '平均值' ? +(s / nums.length).toFixed(1) : s;
      display = `¥${val.toLocaleString('zh-CN')}`;
    }
    return { key: g.key, val, display };
  });
}

function buildActivePlan(b) {
  const k = currentQ(b) || (b.list || []).find(x => x.use) || b.list?.[0] || { qIndex:0, time:'本月', explicitMetric:'' };
  if (b.step === '保存' && !b.dirty && b.versions.length) return b.versions[b.versions.length - 1];
  return {
    version: b.versions.length + 1,
    boardId: b.id, sourceId: b.sourceId, fileVer: b.fileVer,
    qIndex: k.qIndex, time: k.time, metric: k.explicitMetric || b.metric || '',
    layout: b.layout || '柱状图', detail: b.detail,
    title: b.title || `区域${Q_LABELS[k.qIndex] || '销售'}分析`,
    auditSample: b.auditSample,
    pages: b.pages
  };
}


function openCaliberBasisModal(tileId, isGuest = false) {
  UI.modal = 'caliberBasis';
  UI.modalData = { tileId, isGuest };
  render();
}


TAO_PROTO.registerModal('definitions', () => {
  const b = getBoard(), p = buildActivePlan(b), src = getSource(b.sourceId), pg = getActivePage(b);
  const planJson = {
    plan_id: `plan_${p.qIndex}_main`, schema_version: '05.1.0',
    source: { id: src.id, type: src.type, file_version: src.type==='excel'?`F${p.fileVer}`:null, single_source_locked: true },
    semantics: { grain: 'order_id', confirmed_relations: src.relStatus==='已确认' ? ['orders.order_id -> refunds.order_id (1:N)'] : [], formula: formulaText(p), pre_aggregate_refunds: true },
    runtime: { timezone: 'Asia/Shanghai', dynamic_window: p.time, allowed_params: ['area','search'] },
    outputs: [{ id: 'out_area', type: 'TEXT' }, { id: 'out_metric', type: 'DECIMAL' }, { id: 'out_order_cnt', type: 'INT' }]
  };
  const layoutJson = {
    page_id: pg.id, page_name: pg.name, grid_columns: 12,
    components: pg.tiles.map((t, idx) => ({
      id: t.id, type: idx===3 && S.schemaState==='无效组件' ? 'INVALID_WIDGET_X' : t.kind,
      span: t.span, plan_id: `plan_${p.qIndex}_main`,
      bind_output: idx===3 && S.schemaState==='输出 ID 缺失' ? 'out_dangling_missing' : (t.metricField || 'out_metric'),
      style: { accent: t.accentColor || 'var(--c1)', tone: t.tone || 'default', density: t.density || 'normal' }
    }))
  };
  const interJson = {
    interactions: [
      { trigger: 't_flt', action: 'filter', scope: pg.tiles.find(t=>t.kind==='filter_bar')?.scope || 'global', param_type: S.schemaState==='参数类型不匹配'?'INT_CONFLICT':'ENUM(全部|甲区|乙区)' },
      { trigger: 't_chart', action: 'cross_filter', enabled: !!pg.tiles.find(t=>t.kind==='chart')?.crossFilter },
      { trigger: 't_tbl', action: 'drilldown_orders', require_detail_permission: true, preserve_filter_on_return: true }
    ]
  };
  const code = UI.defTab === 'plan' ? planJson : UI.defTab === 'layout' ? layoutJson : interJson;
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card wide" onclick="event.stopPropagation()">
      <div class="modal-head"><div style="display:flex;align-items:center;gap:8px"><strong>三类定义分离透视（实时同步当前低代码画布）</strong><span class="badge ${S.schemaState==='配置有效'?'badge-ok':'badge-danger'}">Schema：${esc(S.schemaState)}</span></div><button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:12px">
        <div class="seg-tabs" style="width:fit-content">
          <button class="seg-tab ${UI.defTab==='plan'?'active':''}" onclick="UI.defTab='plan';render()">1. 分析定义（查询计划）</button>
          <button class="seg-tab ${UI.defTab==='layout'?'active':''}" onclick="UI.defTab='layout';render()">2. 页面定义（${pg.tiles.length} 组件）</button>
          <button class="seg-tab ${UI.defTab==='interaction'?'active':''}" onclick="UI.defTab='interaction';render()">3. 交互定义（筛选与下钻）</button>
        </div>
        ${S.schemaState !== '配置有效' ? `<div class="alert alert-danger"><div class="alert-head">${ic('alert','ic-sm')} 校验失败：${esc(S.schemaState)}</div><div>已拦截正式版本保存（仅保留草稿），修正配置即可。</div></div>` : ''}
        <pre class="code-box scroll" style="max-height:46dvh">${esc(JSON.stringify(code, null, 2))}</pre>
      </div>
      <div class="modal-foot">${S.schemaState!=='配置有效'?`<button class="btn btn-primary" onclick="S.schemaState='配置有效';toast('已修复 Schema 引用');render()">修正为合法配置</button>`:''}<button class="btn" onclick="UI.modal=null;render()">关闭</button></div>
    </div>
  </div>`;
});

TAO_PROTO.registerModal('auditLogs', () => {
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card wide" onclick="event.stopPropagation()">
      <div class="modal-head"><div style="display:flex;align-items:center;gap:8px"><strong>受控执行证据与无模型调用审计（05-06）</strong><span class="badge badge-ok">真实重查 · 零快照回放</span></div><button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body"><div class="table-wrap"><table class="data-table">
        <thead><tr><th>时间</th><th>执行者</th><th>版本</th><th>真实来源</th><th>参数</th><th>返回值</th><th>核对</th><th>模型调用</th></tr></thead>
        <tbody>${myLogs().map(l => `<tr><td style="font-family:var(--font-mono)">${l.time}</td><td>${esc(l.actor)}</td><td><span class="badge badge-primary">${l.ver}</span></td><td>${esc(l.source)}</td><td>${esc(l.params)}</td><td style="font-weight:700">${esc(l.value)}</td><td><span class="badge badge-ok">${l.check}</span></td><td><span class="badge ${l.aiCalls===0?'badge-ok':'badge-info'}">${l.aiCalls} 次</span></td></tr>`).join('')}</tbody>
      </table></div></div>
      <div class="modal-foot"><button class="btn" onclick="UI.modal=null;render()">关闭</button></div>
    </div>
  </div>`;
});

TAO_PROTO.registerModal('caliberBasis', () => {
  const d = UI.modalData || {};
  const b = UI.screen === 'guest' ? findBoardStrict(findShareStrict(UI.activeShareId)?.boardId) : getBoard();
  const p = buildActivePlan(b);
  const src = getSource(p.sourceId);
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card" style="width:min(94vw,520px)" data-caliber-basis-modal onclick="event.stopPropagation()">
      <div class="modal-head"><strong>指标口径与核对依据</strong><button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()">${ic('x','ic-sm')}</button></div>
      <div class="modal-body" style="display:flex;flex-direction:column;gap:10px;font-size:13px">
        <div class="panel-card" style="padding:12px">
          <div><b>计算口径：</b>${esc(formulaText(p))}</div>
          <div><b>统计时段：</b>${monthStr(p.time)}（业务时区 Asia/Shanghai）</div>
          <div><b>参与字段：</b>${d.isGuest ? '订单金额、退款金额、区域（访客仅见业务中文名称）' : 'orders.order_amount（金额）、refunds.refund_amount（退款额）、orders.region（区域）'}</div>
          <div><b>数据来源：</b>${d.isGuest ? esc(src.name) + '（受控只读）' : `${esc(src.name)}（${sourceTypeLabel(src)}）`}</div>
        </div>
        <div class="alert alert-ok" style="padding:9px 11px;font-size:12.5px">
          <div class="alert-head">${ic('shieldCheck','ic-sm')} 独立核对结论：通过</div>
          <div>已按业务键独立提取关联前基准，双向核对行数、唯一键数、键校验和与各分组金额。</div>
        </div>
      </div>
      <div class="modal-foot"><button class="btn btn-primary" onclick="UI.modal=null;render()">我知道了</button></div>
    </div>
  </div>`;
});

TAO_PROTO.registerModule('06', '查询与核对');
