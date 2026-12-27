/* ==========================================================================
   功能模块 04：模型与助手 (04-models-assistants.js)
   覆盖：AI 供应商与模型配置、密钥只写不回显、三项能力检测、双助手隔离底栏与上下文小圆环、数据源助手对话。
   对应文档：design/features/04-模型与助手.md
   ========================================================================== */

function handleAdminChat(q) {
  const text = (q || '').trim(); const d = UI.configDraft;
  if (!text || !d) return;
  if (!sourceHasAiSchema(d)) {
    toast('当前来源尚未授权任何结构给 AI，请先在「开放范围」开启允许 AI 使用');
    return;
  }
  d.adminMsgs.push({ role:'user', text });
  const tbl = d.tables[UI.configTableIdx] || d.tables[0];
  const fld = tbl.fields[UI.configFieldIdx] || tbl.fields[0];
  let reply = '你可以询问已授权给 AI 的字段含义、验证「订单号」候选关系，或纠正关联键。';
  // J-16：未授权字段不证实存在，回答与字段不存在时完全一致
  if (/工资|薪酬/.test(text)) {
    reply = '在当前已向模型开放的目录中，没有找到与该词对应的字段或信息，无法提供解释或数据。';
  } else if (/解释|含义|用途/.test(text)) {
    if (fld.locked || !fld.open || !fld.aiOpen) {
      reply = '当前选中字段尚未加入「允许 AI 使用」白名单，数据源助手不读取其名称、注释与任何值。';
    } else {
      reply = `${tbl.enName || tbl.name}.${fld.enName || fld.name}（${fld.name} · ${fld.type}）：${fld.comment}${fld.key ? `，数据库声明为 ${fld.key === 'PK' ? '主键' : '外键'}` : '，无数据库主外键声明'}。`;
    }
  } else if (/改用区域|区域/.test(text) && !/订单号/.test(text)) {
    UI.configTab = 'relations'; UI.configEdgeIdx = 0; d.relBad = true; d.relStatus = '待确认'; d.relVerified = false;
    reply = '校验拦截：订单.区域（TEXT）与 退款.订单号（INT）类型不匹配，无法建立稳定一对多关系。建议改回「订单号」。';
  } else if (/验证|订单号|纠正|关系/.test(text)) {
    UI.configTab = 'relations'; UI.configEdgeIdx = 0; d.relBad = false; d.relVerified = true;
    if (d.relStatus === '已拒绝') d.relStatus = '待确认';
    reply = `结构校验通过：orders.order_id（INT）→ refunds.order_id（INT）类型一致，允许 1:N 关联并保留无退款订单。${d.sampleOpen ? '本地少量采样已开启（原始数据仅在本地验证，绝不外发给模型）。' : '当前未启用采样，仅做元数据校验。'}请在关系图点击「确认关系」生效。`;
  }
  d.adminMsgs.push({ role:'ai', text: reply });
  UI.adminChatDraft = ''; render();
}


/* ==========================================================================
   ADMIN AI MODEL CONFIGURATION WORKBENCH (Agent Studio Visuals)
   ========================================================================== */

function getAiProvider(id) {
  const list = S.aiProviders || [];
  return list.find(p => p.id === (id || UI.selectedProviderId)) || list[0] || null;
}

function getDefaultModelSummary() {
  const ref = S.defaultModelRef || {};
  const pv = (S.aiProviders || []).find(p => p.id === ref.providerId);
  const md = pv?.models?.find(m => m.id === ref.modelId);
  if (!pv || !md) return null;
  const eff = md.reasoningEffort === 'inherit' ? pv.reasoningEffort : md.reasoningEffort;
  return { pv, md, effort: eff };
}

function updateAiProviderField(providerId, patch) {
  const pv = getAiProvider(providerId);
  if (!pv) return;
  Object.assign(pv, patch);
  render();
}

function toggleAiProviderEnabled(providerId) {
  const pv = getAiProvider(providerId);
  if (!pv) return;
  if (pv.enabled && S.defaultModelRef?.providerId === pv.id) {
    toast('当前默认模型属于该服务商，请先将默认模型切至其他已启用模型后再停用');
    return;
  }
  pv.enabled = !pv.enabled;
  toast(`${pv.name} 已${pv.enabled ? '启用' : '停用'}`);
  render();
}

function fetchProviderModels(providerId) {
  const pv = getAiProvider(providerId);
  if (!pv) return;
  if (!pv.baseUrl?.trim() || !/^https?:\/\//i.test(pv.baseUrl.trim())) {
    toast('请先填写有效的 API 接口地址（以 http:// 或 https:// 开头）');
    return;
  }
  if (!pv.apiKey?.trim()) {
    toast('请先填写接口密钥后再获取模型列表');
    return;
  }
  const extras = pv.remoteCatalog || [];
  let added = 0;
  for (const item of extras) {
    if (!pv.models.some(m => m.id === item.id)) {
      pv.models.push({
        id: item.id, label: item.label || item.id,
        enabled: true, reasoningEffort: 'inherit',
        contextWindow: item.contextWindow || 128000,
        reasoningLevels: Array.isArray(item.reasoningLevels) ? item.reasoningLevels : ['off','low','medium','high'],
        cap: item.cap || { chat:true, tools:true, structured:true },
        test: null
      });
      added++;
    }
  }
  pv.fetchedOnce = true;
  toast(added ? `已从 ${pv.name} 拉取并新增 ${added} 个可用模型` : `${pv.name} 模型列表已是最新（共 ${pv.models.length} 个）`);
  render();
}

function testAiModelConnection(providerId, modelId) {
  const pv = getAiProvider(providerId);
  if (!pv) return;
  const targetModel = (modelId ? pv.models.find(m => m.id === modelId) : null)
    || pv.models.find(m => m.id === S.defaultModelRef?.modelId && pv.id === S.defaultModelRef?.providerId)
    || pv.models.find(m => m.enabled)
    || pv.models[0];
  if (!targetModel) {
    toast('请先获取或添加至少一个模型再执行连接测试');
    return;
  }
  const time = new Date().toLocaleTimeString('zh-CN', { hour12:false });
  const badUrl = !pv.baseUrl?.trim() || !/^https?:\/\//i.test(pv.baseUrl.trim()) || /bad|fail|err/i.test(pv.baseUrl);
  const missingKey = !pv.apiKey?.trim();

  if (badUrl || missingKey) {
    const reason = missingKey ? '未填写接口密钥（401 Unauthorized）' : '接口地址不可达或连接超时';
    const failRes = { time, latencyMs: 0, chat:'fail', tools:'fail', structured:'fail' };
    targetModel.test = failRes;
    pv.lastTest = { modelId: targetModel.id, ...failRes, note: `连接测试失败：${reason}` };
    toast(`连接测试失败：${reason}`);
    render();
    return;
  }

  const cap = targetModel.cap || { chat:true, tools:true, structured:true };
  const latencyMs = 135 + ((targetModel.id.length * 29) % 240);
  const res = {
    time, latencyMs,
    chat: cap.chat ? 'pass' : 'fail',
    tools: cap.tools ? 'pass' : 'fail',
    structured: cap.structured ? 'pass' : 'fail'
  };
  targetModel.test = res;
  const allPass = res.chat === 'pass' && res.tools === 'pass' && res.structured === 'pass';
  pv.lastTest = {
    modelId: targetModel.id, ...res,
    note: allPass
      ? `模型「${targetModel.id}」三项能力（对话、工具调用、结构化输出）全部通过，响应 ${latencyMs}ms。`
      : `模型「${targetModel.id}」对话通过，但${res.tools==='fail'?'工具调用':''}${res.tools==='fail'&&res.structured==='fail'?'与':''}${res.structured==='fail'?'结构化输出':''}未通过，建议仅作辅助或切换兼容模型。`
  };
  toast(allPass ? `${targetModel.id} 连接测试通过（${latencyMs}ms）` : `${targetModel.id} 部分能力检测未通过，请查看三项检测详情`);
  render();
}

function toggleAiModelEnabled(providerId, modelId) {
  const pv = getAiProvider(providerId);
  const md = pv?.models?.find(m => m.id === modelId);
  if (!pv || !md) return;
  const isDefault = S.defaultModelRef?.providerId === pv.id && S.defaultModelRef?.modelId === md.id;
  if (md.enabled && isDefault) {
    toast('当前模型为平台默认模型，请先将默认模型切换至其他已启用模型后再停用');
    return;
  }
  if (!md.enabled && md.test && (md.test.chat === 'fail' || md.test.tools === 'fail' || md.test.structured === 'fail')) {
    toast(`模型 ${md.id} 未全部通过「对话 / 工具调用 / 结构化输出」三项检测，禁止启用`);
    return;
  }
  md.enabled = !md.enabled;
  toast(`模型 ${md.id} 已${md.enabled ? '启用' : '停用'}`);
  render();
}

function saveNewProviderApiKey(providerId) {
  const pv = getAiProvider(providerId);
  const val = (UI.aiKeyNewDraft || '').trim();
  if (!pv || !val) { toast('请输入新的接口密钥'); return; }
  pv.apiKey = val;
  UI.aiKeyEditing = false;
  UI.aiKeyNewDraft = '';
  toast(`已加密更新「${pv.name}」接口密钥（原文不回显）`);
  render();
}

function setDefaultAiModel(providerId, modelId) {
  const pv = getAiProvider(providerId);
  const md = pv?.models?.find(m => m.id === modelId);
  if (!pv || !md) return;
  if (!pv.enabled) {
    pv.enabled = true;
  }
  if (!md.enabled) {
    toast('已停用的模型不能设为默认模型，请先启用该模型');
    return;
  }
  S.defaultModelRef = { providerId: pv.id, modelId: md.id };
  toast(`已将「${pv.name} / ${md.id}」设为平台默认模型`);
  render();
}

function setAiModelEffort(providerId, modelId, effort) {
  const pv = getAiProvider(providerId);
  const md = pv?.models?.find(m => m.id === modelId);
  if (!md) return;
  md.reasoningEffort = effort;
  toast(`已更新 ${md.id} 推理强度：${effortLabel(effort)}`);
  render();
}

function addManualAiModel(providerId) {
  const pv = getAiProvider(providerId);
  const id = (UI.aiNewModelId || '').trim();
  if (!pv || !id) { toast('请输入模型 ID'); return; }
  if (pv.models.some(m => m.id === id)) { toast('该模型 ID 已存在'); return; }
  pv.models.push({ id, label: id, enabled: true, reasoningEffort: 'inherit', contextWindow: 128000, reasoningLevels: ['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true }, test: null });
  UI.aiNewModelId = '';
  toast(`已添加模型 ${id}`);
  render();
}



function openAddProviderModal(mode = 'preset') {
  UI.aiAddProviderMode = mode;
  if (mode === 'preset') {
    const preset = PRESET_PROVIDERS.find(p => p.id === UI.aiSelectedPresetId) || PRESET_PROVIDERS[0];
    UI.aiSelectedPresetId = preset.id;
    UI.aiNewProvider = { name: preset.name, protocol: preset.protocol, baseUrl: preset.baseUrl, apiKey: '', reasoningEffort: 'medium' };
  } else {
    UI.aiNewProvider = { name: '', protocol: 'OpenAI Compatible', baseUrl: '', apiKey: '', reasoningEffort: 'medium' };
  }
  UI.modal = 'addProvider';
  render();
}

function selectPresetProvider(presetId) {
  const preset = PRESET_PROVIDERS.find(p => p.id === presetId);
  if (!preset) return;
  UI.aiSelectedPresetId = preset.id;
  UI.aiNewProvider = {
    ...UI.aiNewProvider,
    name: preset.name,
    protocol: preset.protocol,
    baseUrl: preset.baseUrl
  };
  render();
}

function switchAddProviderMode(mode) {
  UI.aiAddProviderMode = mode;
  if (mode === 'preset') {
    selectPresetProvider(UI.aiSelectedPresetId || PRESET_PROVIDERS[0].id);
  } else {
    UI.aiNewProvider = { name: '', protocol: 'OpenAI Compatible', baseUrl: '', apiKey: '', reasoningEffort: 'medium' };
    render();
  }
}

function submitNewAiProvider() {
  const f = UI.aiNewProvider;
  const name = (f.name || '').trim();
  const baseUrl = (f.baseUrl || '').trim();
  if (!name) { toast('请填写供应商名称'); return; }
  if (!baseUrl || !/^https?:\/\//i.test(baseUrl)) { toast('请填写有效的接口地址（以 http:// 或 https:// 开头）'); return; }
  const preset = UI.aiAddProviderMode === 'preset' ? PRESET_PROVIDERS.find(p => p.id === UI.aiSelectedPresetId) : null;
  const id = 'prov_' + Date.now();
  S.aiProviders.push({
    id, name, protocol: f.protocol || 'OpenAI Compatible',
    baseUrl, apiKey: (f.apiKey || '').trim(),
    enabled: true, reasoningEffort: f.reasoningEffort || 'medium', fetchedOnce: false,
    lastTest: null,
    remoteCatalog: preset?.remoteCatalog ? JSON.parse(JSON.stringify(preset.remoteCatalog)) : [
      { id: 'custom-chat-v1', label: 'Custom Chat V1', contextWindow: 128000, reasoningLevels: [], cap:{ chat:true, tools:true, structured:true } },
      { id: 'custom-reasoner-v1', label: 'Custom Reasoner V1', contextWindow: 128000, reasoningLevels: ['low','medium','high'], cap:{ chat:true, tools:true, structured:true } }
    ],
    models: []
  });
  UI.selectedProviderId = id;
  UI.modal = null;
  toast(`已添加供应商「${name}」，可点击「获取模型列表」拉取模型`);
  render();
}

/* ==========================================================================
   SHARED ASSISTANT SESSION CONTROLS (Model Picker · Reasoning Effort · Context Window)
   Unified Interaction Across Business Assistant & Admin Data Source Assistant, Isolated Per Session
   ========================================================================== */
function getModelCapabilities(model) {
  if (!model) return { contextWindow: 128000, reasoningLevels: [] };
  const id = String(model.id || '').toLowerCase();
  const contextWindow = model.contextWindow
    || (id.includes('claude') ? 200000 : id.includes('deepseek') ? 64000 : id.includes('32b') ? 32000 : 128000);
  let reasoningLevels = Array.isArray(model.reasoningLevels) ? model.reasoningLevels : null;
  if (!reasoningLevels) {
    if (/haiku|deepseek-chat|gpt-4\.1|llama/.test(id)) reasoningLevels = [];
    else if (/deepseek-reasoner/.test(id)) reasoningLevels = ['medium','high'];
    else if (/mini/.test(id)) reasoningLevels = ['low','medium','high'];
    else reasoningLevels = ['off','low','medium','high'];
  }
  return { contextWindow, reasoningLevels };
}

function getEnabledModelGroups() {
  return (S.aiProviders || [])
    .filter(pv => pv.enabled)
    .map(pv => ({
      provider: pv,
      models: (pv.models || []).filter(m => m.enabled)
    }))
    .filter(g => g.models.length > 0);
}

function getSessionChatTarget(scope) {
  if (scope === 'landing') {
    const src = UI.landingSourceId ? findSourceStrict(UI.landingSourceId) : null;
    const tblCount = src ? openTablesOf(src).length : 0;
    const draftMsgs = UI.landingDraft?.trim() ? [{ role: 'user', text: UI.landingDraft }] : [];
    return {
      getSettings: () => S.landingChatSettings || null,
      setSettings: next => { S.landingChatSettings = next; },
      messages: draftMsgs,
      baseTokens: 1600 + tblCount * 360
    };
  }
  if (scope === 'admin') {
    const draft = UI.configDraft;
    if (!draft) return null;
    return {
      getSettings: () => draft.adminChatSettings || null,
      setSettings: next => {
        draft.adminChatSettings = next;
        const orig = findSourceStrict(draft.id);
        if (orig) orig.adminChatSettings = JSON.parse(JSON.stringify(next));
      },
      messages: draft.adminMsgs || [],
      baseTokens: 2400 + (draft.tables?.length || 1) * 420
    };
  }
  const b = getBoard();
  if (!b) return null;
  return {
    getSettings: () => b.chatSettings || null,
    setSettings: next => { b.chatSettings = next; },
    messages: b.messages || [],
    baseTokens: 3200 + (b.pages?.reduce((sum, pg) => sum + (pg.tiles?.length || 0), 0) || 0) * 180
  };
}

function resolveAssistantSession(scope) {
  const groups = getEnabledModelGroups();
  const flat = groups.flatMap(g => g.models.map(m => ({ pv: g.provider, md: m })));
  const target = getSessionChatTarget(scope);
  const saved = target?.getSettings?.() || null;

  let chosen = saved
    ? flat.find(x => x.pv.id === saved.providerId && x.md.id === saved.modelId)
    : null;
  if (!chosen && S.defaultModelRef) {
    chosen = flat.find(x => x.pv.id === S.defaultModelRef.providerId && x.md.id === S.defaultModelRef.modelId);
  }
  if (!chosen) chosen = flat[0] || null;

  if (!chosen) {
    return { groups, chosen: null, caps: { contextWindow: 0, reasoningLevels: [] }, effort: null, usage: { used: 0, limit: 0, remaining: 0, pct: 0 } };
  }

  const caps = getModelCapabilities(chosen.md);
  let effort = null;
  if (caps.reasoningLevels.length > 0) {
    const preferred = saved?.reasoningEffort
      || (chosen.md.reasoningEffort === 'inherit' ? chosen.pv.reasoningEffort : chosen.md.reasoningEffort)
      || caps.reasoningLevels[0];
    effort = caps.reasoningLevels.includes(preferred) ? preferred : caps.reasoningLevels[0];
  }

  // 估算当前会话上下文用量（系统提示 + 目录/画布元数据 + 对话消息 + 工具/卡片上下文）
  const msgs = target?.messages || [];
  const msgTokens = msgs.reduce((acc, m) => {
    const chars = String(m.text || '').length;
    const cardExtra = m.card ? 380 : 0;
    return acc + Math.max(90, Math.round(chars * 2.2)) + cardExtra;
  }, 0);
  const effortExtra = effort === 'high' ? 1200 : effort === 'medium' ? 600 : effort === 'low' ? 250 : 0;
  const limit = caps.contextWindow;
  const used = Math.min(limit, (target?.baseTokens || 2400) + msgTokens + effortExtra);
  const remaining = Math.max(0, limit - used);
  const pct = limit > 0 ? Math.min(100, Math.max(1, Math.round((used / limit) * 100))) : 0;
  // 估算前缀与目录系统提示的缓存命中量与命中率
  const stablePrefix = (target?.baseTokens || 2400) + Math.round(msgTokens * 0.55);
  const cacheHit = Math.min(used, Math.max(0, Math.round(stablePrefix * 0.84)));
  const cacheRate = used > 0 ? Math.min(99, Math.round((cacheHit / used) * 100)) : 0;

  return { groups, chosen, caps, effort, usage: { used, limit, remaining, pct, cacheHit, cacheRate } };
}

function fmtTokens(n) {
  if (n >= 1000) {
    const k = n / 1000;
    return (k >= 100 ? Math.round(k) : Number(k.toFixed(1))) + 'K';
  }
  return String(n);
}

function setAssistantSessionModel(scope, combinedKey) {
  const [providerId, ...rest] = String(combinedKey || '').split('::');
  const modelId = rest.join('::');
  const groups = getEnabledModelGroups();
  const match = groups.flatMap(g => g.models.map(m => ({ pv: g.provider, md: m })))
    .find(x => x.pv.id === providerId && x.md.id === modelId);
  const target = getSessionChatTarget(scope);
  if (!match || !target) return;
  const caps = getModelCapabilities(match.md);
  const prev = target.getSettings() || {};
  let nextEffort = null;
  if (caps.reasoningLevels.length > 0) {
    const cand = prev.reasoningEffort
      || (match.md.reasoningEffort === 'inherit' ? match.pv.reasoningEffort : match.md.reasoningEffort);
    nextEffort = caps.reasoningLevels.includes(cand) ? cand : caps.reasoningLevels[0];
  }
  target.setSettings({ providerId: match.pv.id, modelId: match.md.id, reasoningEffort: nextEffort });
  toast(`${scope === 'admin' ? '数据源助手' : '业务助手'}已切换模型：${match.md.id}`);
  render();
}

function setAssistantSessionEffort(scope, effort) {
  const state = resolveAssistantSession(scope);
  const target = getSessionChatTarget(scope);
  if (!state.chosen || !target) return;
  if (!state.caps.reasoningLevels.includes(effort)) return;
  target.setSettings({
    providerId: state.chosen.pv.id,
    modelId: state.chosen.md.id,
    reasoningEffort: effort
  });
  toast(`${scope === 'admin' ? '数据源助手' : '业务助手'}推理强度已设为「${effortLabel(effort)}」`);
  render();
}

function renderAssistantInlineControls(scope) {
  const st = resolveAssistantSession(scope);
  if (!st.chosen) {
    return `<div class="chat-foot-left" data-assistant-controls="${scope}">
      <span class="badge badge-danger" style="font-size:11px">${ic('alert','ic-sm')} 无已启用模型</span>
    </div>`;
  }
  const curVal = `${st.chosen.pv.id}::${st.chosen.md.id}`;
  const showEffort = st.caps.reasoningLevels.length > 0;
  const u = st.usage;
  const ringCls = u.pct >= 90 ? 'danger' : u.pct >= 75 ? 'warn' : '';
  const r = 6.2, circ = +(2 * Math.PI * r).toFixed(2);
  const dashOffset = +(circ * (1 - Math.max(0.04, u.pct / 100))).toFixed(2);
  const ctxTitle = `上下文用量：已用 ${fmtTokens(u.used)} / 总容量 ${fmtTokens(u.limit)}，剩余 ${fmtTokens(u.remaining)}；缓存命中 ${fmtTokens(u.cacheHit)} (${u.cacheRate}%)`;

  return `<div class="chat-foot-left" data-assistant-controls="${scope}">
    <label class="chat-ctrl-pill model" title="模型选择（仅显示管理员已启用的模型 · 本会话独立保存）">
      ${ic('cpu','ic-sm')}
      <select aria-label="选择会话模型" data-assistant-model="${scope}" onchange="setAssistantSessionModel('${scope}',this.value)">
        ${st.groups.map(g => `<optgroup label="${esc(g.provider.name)}">
          ${g.models.map(m => `<option value="${esc(g.provider.id)}::${esc(m.id)}" ${curVal===`${g.provider.id}::${m.id}`?'selected':''}>${esc(m.id)}</option>`).join('')}
        </optgroup>`).join('')}
      </select>
    </label>
    ${showEffort ? `<label class="chat-ctrl-pill effort" title="推理强度（按当前模型能力展示 · 本会话独立保存）">
      ${ic('sparkles','ic-sm')}
      <select aria-label="选择推理强度" data-assistant-effort="${scope}" onchange="setAssistantSessionEffort('${scope}',this.value)">
        ${st.caps.reasoningLevels.map(lv => `<option value="${lv}" ${st.effort===lv?'selected':''}>${effortLabel(lv)}</option>`).join('')}
      </select>
    </label>` : ''}
    <span class="ctx-ring-wrap" tabindex="0" data-assistant-ctx="${scope}" aria-label="${esc(ctxTitle)}">
      <svg class="ctx-ring-svg" viewBox="0 0 16 16" aria-hidden="true">
        <circle class="ctx-ring-bg" cx="8" cy="8" r="${r}"/>
        <circle class="ctx-ring-fg ${ringCls}" cx="8" cy="8" r="${r}" stroke-dasharray="${circ}" stroke-dashoffset="${dashOffset}"/>
      </svg>
      <div class="ctx-tooltip" data-assistant-ctx-tip="${scope}">
        <div style="display:flex;align-items:center;justify-content:space-between;font-weight:680">
          <span>上下文用量</span>
          <span style="font-family:var(--font-mono);color:var(--primary)">${u.pct}%</span>
        </div>
        <div class="ctx-tip-bar"><div class="ctx-tip-bar-fill ${ringCls}" style="width:${Math.max(4, u.pct)}%"></div></div>
        <div class="ctx-tip-stats">
          <div><div class="ctx-tip-stat-lbl">已用量</div><div class="ctx-tip-stat-val">${fmtTokens(u.used)}</div></div>
          <div><div class="ctx-tip-stat-lbl">总容量</div><div class="ctx-tip-stat-val">${fmtTokens(u.limit)}</div></div>
          <div><div class="ctx-tip-stat-lbl">剩余量</div><div class="ctx-tip-stat-val">${fmtTokens(u.remaining)}</div></div>
        </div>
        <div class="ctx-tip-cache" data-assistant-ctx-cache="${scope}">
          <span style="color:var(--muted-foreground)">缓存命中 <b style="font-family:var(--font-mono);color:var(--foreground)">${fmtTokens(u.cacheHit)}</b></span>
          <span class="badge badge-ok" style="padding:0 6px;font-size:10.5px">命中率 ${u.cacheRate}%</span>
        </div>
      </div>
    </span>
  </div>`;
}

function renderCapBadge(name, status) {
  const cls = status === 'pass' ? 'badge-ok' : status === 'fail' ? 'badge-danger' : '';
  const icon = status === 'pass' ? 'check' : status === 'fail' ? 'x' : 'clock';
  const txt = status === 'pass' ? '通过' : status === 'fail' ? '失败' : '未测';
  return `<span class="badge ${cls}" style="font-size:11px;padding:1px 7px">${ic(icon,'ic-sm')} ${name}·${txt}</span>`;
}

function renderAdminAiConfig() {
  const providers = S.aiProviders || [];
  const cur = getAiProvider(UI.selectedProviderId);
  if (cur) UI.selectedProviderId = cur.id;
  const defSummary = getDefaultModelSummary();
  const q = (UI.aiModelSearch || '').trim().toLowerCase();
  const filteredModels = (cur?.models || []).filter(m => !q || m.id.toLowerCase().includes(q) || (m.label || '').toLowerCase().includes(q));
  const checkItem = (title, desc, status) => {
    const cls = status === 'pass' ? 'pass' : status === 'fail' ? 'fail' : '';
    const tag = status === 'pass' ? '通过' : status === 'fail' ? '未通过' : '待检测';
    const iconName = status === 'pass' ? 'check' : status === 'fail' ? 'alert' : 'clock';
    return `<div class="ai-check-card ${cls}">
      <div style="min-width:0">
        <div style="font-size:13px;font-weight:680;display:inline-flex;align-items:center;gap:5px">${ic(iconName,'ic-sm')} ${title}</div>
        <div style="font-size:11.5px;opacity:.82;margin-top:2px">${desc}</div>
      </div>
      <span class="badge ${status==='pass'?'badge-ok':status==='fail'?'badge-danger':''}">${tag}</span>
    </div>`;
  };

  return `<div class="page-view anim-view">
    <div class="page-head" style="margin-bottom:12px">
      <div>
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:4px">
          <h1 style="margin:0">AI 配置</h1>
          <span class="badge badge-warn">${ic('shield','ic-sm')} 管理员专属</span>
          ${defSummary ? `<span class="badge badge-primary">${ic('sparkles','ic-sm')} 默认模型：${esc(defSummary.pv.name)} / ${esc(defSummary.md.id)} · 推理强度 ${effortLabel(defSummary.effort)}</span>` : `<span class="badge badge-danger">未设置默认模型</span>`}
        </div>
        <p>统一管理模型供应商、接口密钥、模型列表拉取、推理强度、启停状态与默认模型；连接测试核验「对话」「工具调用」「结构化输出」三项平台核心能力。</p>
      </div>
    </div>

    <div class="ai-split">
      <!-- 左侧：只保留供应商列表与添加入口 -->
      <div class="panel-card" style="padding:12px;gap:10px;min-height:0;overflow:hidden">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-shrink:0">
          <span class="prop-label" style="margin:0">供应商列表（${providers.length}）</span>
          <button class="btn btn-xs btn-primary" onclick="openAddProviderModal('preset')">${ic('plus','ic-sm')} 添加供应商</button>
        </div>
        <div class="scroll" style="flex:1;min-height:0;display:flex;flex-direction:column;gap:6px">
          ${providers.map(pv => {
            const onCount = pv.models.filter(m => m.enabled).length;
            const hasDef = S.defaultModelRef?.providerId === pv.id;
            return `<button class="source-list-item ${pv.id===cur?.id?'active':''}" style="margin:0" onclick="UI.selectedProviderId='${pv.id}';UI.aiKeyEditing=false;UI.aiKeyNewDraft='';UI.aiModelSearch='';render()">
              <span class="source-icon" style="${pv.enabled?'':'opacity:.55'}">${ic('cpu')}</span>
              <div style="min-width:0;flex:1">
                <div style="display:flex;align-items:center;gap:5px">
                  <span style="font-weight:660;font-size:13.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(pv.name)}</span>
                  ${hasDef ? `<span class="badge badge-primary" style="padding:0 5px;font-size:10px">默认</span>` : ''}
                </div>
                <div style="font-size:11.5px;color:var(--muted-foreground)">已启用 ${onCount}/${pv.models.length} 模型 · 推理 ${effortLabel(pv.reasoningEffort)}</div>
              </div>
              <span class="badge ${pv.enabled?'badge-ok':''}" style="font-size:10.5px">${pv.enabled?'启用':'停用'}</span>
            </button>`;
          }).join('')}
        </div>
      </div>

      <!-- 右侧：服务商凭证、三项检测与模型启停/默认管理 -->
      <div class="scroll" style="display:flex;flex-direction:column;gap:14px;padding-right:2px">
        ${cur ? `
          <!-- 卡片 1：服务商连接、密钥与默认推理强度 -->
          <div class="panel-card" style="padding:16px 18px;gap:14px">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap">
              <div style="display:flex;align-items:center;gap:10px">
                <span class="source-icon" style="width:38px;height:38px">${ic('cpu','ic-lg')}</span>
                <div>
                  <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                    <strong style="font-size:16px">${esc(cur.name)}</strong>
                    <span class="badge">${esc(cur.protocol)}</span>
                  </div>
                  <div style="font-size:12px;color:var(--muted-foreground)">服务商级密钥加密托管，不回传业务前端</div>
                </div>
              </div>
              <div style="display:flex;align-items:center;gap:10px">
                <span style="font-size:12.5px;color:var(--muted-foreground)">服务商状态</span>
                <button type="button" class="ai-switch ${cur.enabled?'on':''}" role="switch" aria-checked="${cur.enabled}" aria-label="启停服务商" onclick="toggleAiProviderEnabled('${cur.id}')"></button>
                <span class="badge ${cur.enabled?'badge-ok':''}">${cur.enabled?'已启用':'已停用'}</span>
              </div>
            </div>

            <div style="display:grid;grid-template-columns:1.15fr 1fr;gap:12px">
              <label class="prop-group" style="margin:0">
                <span class="prop-label">接口地址（API Base URL）</span>
                <input class="input" data-focus-key="ai_base_url" value="${esc(cur.baseUrl)}" placeholder="https://api.openai.com/v1" oninput="updateAiProviderField('${cur.id}',{baseUrl:this.value})">
              </label>
              <div class="prop-group" style="margin:0">
                <span class="prop-label"><span>接口密钥（API Key · 只写不读，绝不回显原文）</span></span>
                ${UI.aiKeyEditing ? `
                  <div style="display:flex;gap:6px">
                    <input class="input" data-focus-key="ai_api_key_new" type="password" value="${esc(UI.aiKeyNewDraft)}" placeholder="输入新的 sk-... 密钥以覆盖" oninput="UI.aiKeyNewDraft=this.value">
                    <button type="button" class="btn btn-sm btn-primary" onclick="saveNewProviderApiKey('${cur.id}')">保存</button>
                    <button type="button" class="btn btn-sm" onclick="UI.aiKeyEditing=false;UI.aiKeyNewDraft='';render()">取消</button>
                  </div>
                ` : `
                  <div class="key-masked-box" data-ai-key-masked>
                    <span style="display:inline-flex;align-items:center;gap:6px;color:${cur.apiKey?'var(--as-ok-ink)':'var(--muted-foreground)'}">
                      ${ic('lock','ic-sm')} ${cur.apiKey ? '已设置（后端加密托管，不回显）' : '尚未设置密钥'}
                    </span>
                    <button type="button" class="btn btn-xs btn-soft" data-ai-key-replace onclick="UI.aiKeyEditing=true;UI.aiKeyNewDraft='';render()">${cur.apiKey ? '重新填写' : '填写密钥'}</button>
                  </div>
                `}
              </div>
            </div>

            <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding-top:4px;border-top:1px solid var(--border)">
              <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
                <span style="font-size:12.5px;font-weight:620;color:var(--muted-foreground)">默认推理强度</span>
                <div class="seg-tabs">
                  ${EFFORT_OPTIONS.map(opt => `<button type="button" class="seg-tab ${cur.reasoningEffort===opt.id?'active':''}" onclick="updateAiProviderField('${cur.id}',{reasoningEffort:'${opt.id}'});toast('${esc(cur.name)} 默认推理强度已设为「${opt.label}」')">${opt.label}</button>`).join('')}
                </div>
              </div>
              <div style="display:flex;gap:8px;flex-wrap:wrap">
                <button class="btn btn-sm" onclick="fetchProviderModels('${cur.id}')">${ic('refresh','ic-sm')} 获取模型列表</button>
                <button class="btn btn-sm btn-primary" onclick="testAiModelConnection('${cur.id}')">${ic('shieldCheck','ic-sm')} 连接测试</button>
              </div>
            </div>

            <!-- 三项能力连接测试结果：对话、工具调用、结构化输出 -->
            <div style="display:flex;flex-direction:column;gap:8px">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
                <span style="font-size:12px;font-weight:680;color:var(--muted-foreground)">能力连接检测项（对话 · 工具调用 · 结构化输出）</span>
                ${cur.lastTest ? `<span style="font-size:11.5px;color:var(--muted-foreground)">最近检测：<b>${esc(cur.lastTest.modelId)}</b> · ${cur.lastTest.time}${cur.lastTest.latencyMs?` · ${cur.lastTest.latencyMs}ms`:''}</span>` : `<span style="font-size:11.5px;color:var(--muted-foreground)">点击「连接测试」校验三项核心能力</span>`}
              </div>
              <div class="ai-check-grid">
                ${checkItem('对话', '多轮自由对话与口径澄清连通', cur.lastTest?.chat)}
                ${checkItem('工具调用', '受控目录检索与验证工具调用', cur.lastTest?.tools)}
                ${checkItem('结构化输出', '查询计划与页面 JSON 严格约束', cur.lastTest?.structured)}
              </div>
              ${cur.lastTest?.note ? `<div style="font-size:12px;color:${cur.lastTest.chat==='pass'&&cur.lastTest.tools==='pass'&&cur.lastTest.structured==='pass'?'var(--as-ok-ink)':'var(--as-danger-ink)'}">${esc(cur.lastTest.note)}</div>` : ''}
            </div>
          </div>

          <!-- 卡片 2：模型列表（启停、推理强度、单模型连接测试、设为默认模型） -->
          <div class="panel-card" style="padding:16px 18px;gap:12px">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap">
              <div>
                <strong style="font-size:14.5px">模型列表（${cur.models.length}）</strong>
                <span style="font-size:12px;color:var(--muted-foreground);margin-left:8px">支持单独启停、设置推理强度、执行三项检测与设为全局默认模型</span>
              </div>
              <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
                <input class="input" data-focus-key="ai_model_search" style="width:170px;height:30px;font-size:12px" placeholder="筛选模型 ID…" value="${esc(UI.aiModelSearch)}" oninput="UI.aiModelSearch=this.value;render()">
                <div style="display:inline-flex;gap:5px">
                  <input class="input" data-focus-key="ai_new_model" style="width:154px;height:30px;font-size:12px" placeholder="手动添加模型 ID" value="${esc(UI.aiNewModelId)}" oninput="UI.aiNewModelId=this.value" onkeydown="if(event.key==='Enter')addManualAiModel('${cur.id}')">
                  <button class="btn btn-sm" onclick="addManualAiModel('${cur.id}')">${ic('plus','ic-sm')} 添加</button>
                </div>
              </div>
            </div>

            <div style="border:1px solid var(--border);border-radius:12px;overflow:hidden;background:var(--card)">
              ${filteredModels.length ? filteredModels.map(m => {
                const isDef = S.defaultModelRef?.providerId === cur.id && S.defaultModelRef?.modelId === m.id;
                return `<div class="ai-model-row" data-model-id="${esc(m.id)}">
                  <div style="min-width:190px;flex:1">
                    <div style="display:flex;align-items:center;gap:7px;flex-wrap:wrap">
                      <strong style="font-size:13.5px;font-family:var(--font-mono)">${esc(m.id)}</strong>
                      ${isDef ? `<span class="badge badge-primary">${ic('sparkles','ic-sm')} 默认模型</span>` : ''}
                      ${!m.enabled ? `<span class="badge">已停用</span>` : ''}
                    </div>
                    <div style="display:flex;gap:5px;flex-wrap:wrap;margin-top:6px">
                      ${renderCapBadge('对话', m.test?.chat)}
                      ${renderCapBadge('工具调用', m.test?.tools)}
                      ${renderCapBadge('结构化输出', m.test?.structured)}
                      ${m.test?.latencyMs ? `<span style="font-size:11px;color:var(--muted-foreground);align-self:center;margin-left:2px">${m.test.latencyMs}ms</span>` : ''}
                    </div>
                  </div>

                  <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                    <label style="display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--muted-foreground)">
                      <span>推理强度</span>
                      <select class="select" style="width:104px;height:28px;font-size:12px;padding:0 7px" onchange="setAiModelEffort('${cur.id}','${esc(m.id)}',this.value)">
                        <option value="inherit" ${m.reasoningEffort==='inherit'?'selected':''}>跟随服务商</option>
                        ${EFFORT_OPTIONS.map(o => `<option value="${o.id}" ${m.reasoningEffort===o.id?'selected':''}>${o.label}</option>`).join('')}
                      </select>
                    </label>
                    <button class="btn btn-xs" onclick="testAiModelConnection('${cur.id}','${esc(m.id)}')">${ic('shieldCheck','ic-sm')} 测试</button>
                    ${isDef
                      ? `<span class="badge badge-ok" style="height:24px">当前默认</span>`
                      : `<button class="btn btn-xs btn-soft" ${!m.enabled?'disabled':''} onclick="setDefaultAiModel('${cur.id}','${esc(m.id)}')">设为默认</button>`}
                    <button type="button" class="ai-switch ${m.enabled?'on':''}" role="switch" aria-checked="${m.enabled}" title="${m.enabled?'点击停用模型':'点击启用模型'}" onclick="toggleAiModelEnabled('${cur.id}','${esc(m.id)}')"></button>
                  </div>
                </div>`;
              }).join('') : `<div style="padding:28px;text-align:center;color:var(--muted-foreground);font-size:13px">暂无匹配模型，可点击上方「获取模型列表」拉取远端模型或手动添加。</div>`}
            </div>
          </div>
        ` : `<div class="alert alert-warn">暂无模型服务商，请点击右上角「添加服务商」。</div>`}
      </div>
    </div>
  </div>`;
}


TAO_PROTO.registerModal('addProvider', () => {
  const isPreset = UI.aiAddProviderMode === 'preset';
  const f = UI.aiNewProvider;
  return `<div class="modal-mask" onclick="UI.modal=null;render()">
    <div class="modal-card" style="width:min(94vw,620px)" onclick="event.stopPropagation()">
      <div class="modal-head">
        <div style="display:flex;align-items:center;gap:8px">
          <strong>添加供应商</strong>
          <span class="badge badge-primary">${isPreset ? '预设自动带出协议与地址' : '自定义协议与地址'}</span>
        </div>
        <button class="btn-ghost btn-icon-sm" onclick="UI.modal=null;render()" title="关闭">${ic('x','ic-sm')}</button>
      </div>
      <div class="modal-body scroll" style="display:flex;flex-direction:column;gap:14px">
        <div class="seg-tabs" style="width:fit-content">
          <button type="button" class="seg-tab ${isPreset?'active':''}" onclick="switchAddProviderMode('preset')">${ic('sparkles','ic-sm')} 预设供应商</button>
          <button type="button" class="seg-tab ${!isPreset?'active':''}" onclick="switchAddProviderMode('custom')">${ic('settings','ic-sm')} 自定义供应商</button>
        </div>

        ${isPreset ? `<div style="display:flex;flex-direction:column;gap:7px">
          <div class="prop-label" style="margin:0">选择预设供应商（自动带出接口类型与默认地址）</div>
          <div class="preset-grid">
            ${PRESET_PROVIDERS.map(pr => `<button type="button" class="preset-card ${UI.aiSelectedPresetId===pr.id?'active':''}" data-preset-id="${pr.id}" onclick="selectPresetProvider('${pr.id}')">
              <span class="source-icon" style="width:32px;height:32px;border-radius:8px">${ic('cpu','ic-sm')}</span>
              <div style="min-width:0;flex:1">
                <div style="font-size:13px;font-weight:680;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(pr.name)}</div>
                <div style="font-size:11px;color:var(--muted-foreground);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(pr.protocol)}</div>
              </div>
            </button>`).join('')}
          </div>
        </div>` : ''}

        <div style="display:grid;grid-template-columns:1fr 1fr;gap:11px">
          <label class="prop-group" style="margin:0">
            <span class="prop-label">供应商名称</span>
            <input class="input" data-focus-key="modal_prov_name" placeholder="例如：企业私有模型网关" value="${esc(f.name)}" oninput="UI.aiNewProvider.name=this.value">
          </label>
          <label class="prop-group" style="margin:0">
            <span class="prop-label">接口类型</span>
            <select class="select" data-modal-protocol onchange="UI.aiNewProvider.protocol=this.value;render()">
              ${['OpenAI Compatible','Anthropic Messages','Gemini API'].map(p => `<option value="${p}" ${f.protocol===p?'selected':''}>${p}</option>`).join('')}
            </select>
          </label>
        </div>

        <label class="prop-group" style="margin:0">
          <span class="prop-label">接口地址（API Base URL）</span>
          <input class="input" data-focus-key="modal_prov_url" placeholder="https://api.example.com/v1" value="${esc(f.baseUrl)}" oninput="UI.aiNewProvider.baseUrl=this.value">
        </label>

        <div style="display:grid;grid-template-columns:1.25fr .75fr;gap:11px">
          <label class="prop-group" style="margin:0">
            <span class="prop-label">接口密钥（API Key）</span>
            <input class="input" data-focus-key="modal_prov_key" type="password" placeholder="请输入 sk-...（可稍后补充）" value="${esc(f.apiKey)}" oninput="UI.aiNewProvider.apiKey=this.value">
          </label>
          <label class="prop-group" style="margin:0">
            <span class="prop-label">默认推理强度</span>
            <select class="select" onchange="UI.aiNewProvider.reasoningEffort=this.value;render()">
              ${EFFORT_OPTIONS.map(o => `<option value="${o.id}" ${(f.reasoningEffort||'medium')===o.id?'selected':''}>${o.label}</option>`).join('')}
            </select>
          </label>
        </div>
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="UI.modal=null;render()">取消</button>
        <button class="btn btn-primary" onclick="submitNewAiProvider()">${ic('check','ic-sm')} 保存并添加</button>
      </div>
    </div>
  </div>`;
});

TAO_PROTO.registerModule('04', '模型与助手');
