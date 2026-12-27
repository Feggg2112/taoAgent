/* ==========================================================================
   Tao Agent 第五期原型 · 核心底座 2/4：共享状态与领域查询 (state.js)
   职责：全局响应式模拟状态 S / UI、localStorage 持久化、严格主键查找与跨模块共用权限/分享/引用裁决。
   依赖：core/mock-data.js
   ========================================================================== */

let S = createInitialState();
let UI = createInitialUI();

function saveToStorage() {
  try {
    const uiPersist = {
      screen: ['config','connect'].includes(UI.screen) ? (S.role === 'admin' ? 'admin' : 'landing') : UI.screen,
      selectedSourceId: UI.selectedSourceId,
      landingSourceId: UI.landingSourceId,
      activeBoardId: UI.activeBoardId,
      activeSaved: UI.activeSaved,
      savedPageIdx: UI.savedPageIdx,
      activeShareId: UI.activeShareId,
      globalFilter: UI.globalFilter,
      pageFilters: UI.pageFilters,
      savedArea: UI.savedArea,
      savedMonth: UI.savedMonth,
      savedOrderId: UI.savedOrderId,
      savedSearch: UI.savedSearch,
      savedDrill: UI.savedDrill,
      railTab: UI.railTab,
      sideCollapsed: UI.sideCollapsed,
      landingDraft: UI.landingDraft,
      chatDraft: UI.chatDraft,
      selectedProviderId: UI.selectedProviderId,
      loggedOut: UI.loggedOut
    };
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ version:3, S, UI: uiPersist }));
  } catch (_) {}
}


const tblEn = t => t?.enName || DEFAULT_TABLE_EN[t?.name] || '';
const fldEn = f => f?.enName || DEFAULT_FIELD_EN[f?.name] || '';

function ensureSchemaEnglishNames(sources) {
  (sources || []).forEach(src => {
    (src.tables || []).forEach(t => {
      if (!t.enName) t.enName = DEFAULT_TABLE_EN[t.name] || '';
      (t.fields || []).forEach(f => {
        if (!f.enName) f.enName = DEFAULT_FIELD_EN[f.name] || '';
      });
    });
  });
}

function loadFromStorage() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return;
    const parsed = JSON.parse(raw);
    if (!parsed || parsed.version !== 3 || !parsed.S || !Array.isArray(parsed.S.sources) || !Array.isArray(parsed.S.boards)) return;
    S = parsed.S;
    ensureSchemaEnglishNames(S.sources);
    if (!Array.isArray(S.users) || !S.users.length) S.users = [{ ...ADMIN_USER }, { ...DEMO_USER }];
    if (!Array.isArray(S.auditRecords)) S.auditRecords = [];
    S.userId ||= DEMO_USER.id;
    /* 早先的演示数据用邮箱登录，换成账号名并避免重名。 */
    S.users.forEach(u => {
      if (!u.account) {
        let base = String(u.email || '').split('@')[0].toLowerCase().replace(/[^a-z0-9_]/g, '');
        if (!/^[a-z]/.test(base)) base = 'user' + base;
        base = base.slice(0, 18).padEnd(3, '0');
        let name = base;
        for (let n = 2; name === ADMIN_ACCOUNT || S.users.some(o => o !== u && o.account === name); n++) name = base + n;
        u.account = name;
      }
      delete u.email;
    });
    S.sources.forEach(x => { if (!x.ownerId && String(x.id).startsWith('src_excel_user_')) x.ownerId = DEMO_USER.id; });
    if (!Array.isArray(S.aiProviders) || !S.aiProviders.length) {
      S.aiProviders = createInitialAiProviders();
    }
    if (!S.defaultModelRef || !S.defaultModelRef.providerId) {
      S.defaultModelRef = { providerId:'prov_openai', modelId:'gpt-5.2' };
    }
    if (parsed.UI && typeof parsed.UI === 'object') {
      Object.assign(UI, parsed.UI);
    }
  } catch (_) {}
}

loadFromStorage();


const sourceTypeLabel = s => {
  if (!s) return '';
  if (s.type === 'excel') {
    const fmt = (s.fileFormat || (String(s.name).toLowerCase().endsWith('.csv') ? 'csv' : String(s.name).toLowerCase().endsWith('.xls') ? 'xls' : 'xlsx')).toUpperCase();
    return `${fmt} · F${s.fileVer}`;
  }
  return s.dbEngine || 'MySQL';
};


const effortLabel = v => v === 'inherit' ? '跟随服务商' : (EFFORT_OPTIONS.find(x => x.id === v)?.label || '中');


/* ==========================================================================
   STRICT & HELPER LOOKUPS (No Silent Fallback for Shares / Versions!)
   ========================================================================== */
const findSourceStrict = id => S.sources.find(x => x.id === id) || null;
const findBoardStrict = id => S.boards.find(x => x.id === id) || null;
const findShareStrict = id => S.shares.find(x => x.id === id) || null;
const findVersionStrict = (b, ver) => (b && Array.isArray(b.versions)) ? (b.versions.find(v => v.version === ver) || null) : null;

const getSource = id => findSourceStrict(id) || S.sources[0];
const currentUser = () => S.users.find(u => u.id === S.userId) || DEMO_USER;
const activeActorId = () => S.role === 'admin' ? (currentUser().role === 'admin' ? S.userId : ADMIN_USER.id) : S.userId;
const ownerOf = item => item?.ownerId || DEMO_USER.id;
const myBoards = (includeArchived = false) => S.boards.filter(b => ownerOf(b) === S.userId && (includeArchived || !b.archived));
const myArchivedBoards = () => S.boards.filter(b => ownerOf(b) === S.userId && !!b.archived);
const myPersonalFiles = (uid = activeActorId()) => S.sources.filter(s => s.ownerId === uid);
const myShares = () => S.shares.filter(sh => {
  const b = findBoardStrict(sh.boardId);
  return b && ownerOf(b) === S.userId;
});
const myLogs = () => S.execLogs.filter(l => (l.uid || DEMO_USER.id) === S.userId);
const getBoard = id => findBoardStrict(id || UI.activeBoardId) || myBoards(true)[0] || S.boards[0];
const getActivePage = b => (b?.pages || []).find(p => p.id === b.activePageId) || b?.pages?.[0];
const currentQ = b => (b?.list || []).find(k => k.use && !k.doneVer);
const nowTimeStr = () => '2026-12-27 ' + new Date().toLocaleTimeString('zh-CN', { hour12:false }).slice(0, 5);

function addAuditRecord(action, target, result, detail) {
  const actorObj = S.role === 'admin' ? (currentUser().role === 'admin' ? currentUser() : ADMIN_USER) : currentUser();
  S.auditRecords.unshift({
    id: 'AUD-' + String(Math.floor(2700 + Math.random() * 7200)),
    time: nowTimeStr(),
    actor: `${actorObj.name} (${actorObj.account})`,
    action, target, result, detail
  });
}

/* 个人文件仅本人可用；平台来源须逐个账号授权（grants 白名单）。 */
function canUse(src, userId = S.userId) {
  if (!src) return false;
  if (src.ownerId) return src.ownerId === userId;
  if (!src.allow) return false;
  if (Array.isArray(src.grants)) return src.grants.includes(userId);
  return userId === DEMO_USER.id ? !!src.userBiz : false;
}
const allowedSources = (userId = S.userId) => S.sources.filter(s => canUse(s, userId));

/* 分享唯一实时状态裁决（严格遵循第五稿复审：到期、撤销、归档、失权均永久失效，取消延期；维护仅临时暂停；停用账号不撤销分享） */
function getShareRuntimeState(sh) {
  if (!sh) return { code:'MISSING', status:'missing', label:'链接不存在', permanent:true };
  const b = findBoardStrict(sh.boardId);
  const src = findSourceStrict(sh.sourceId);
  const ver = b ? findVersionStrict(b, sh.version) : null;
  const ownerId = b ? ownerOf(b) : null;
  const ownerHasAuth = src && ownerId ? canUse(src, ownerId) : false;

  if (sh.permanentEnded || sh.revoked) {
    return { code:'SHARE_ENDED', status:'ended', label:'已永久失效', permanent:true, reason: sh.endedReason || 'revoked' };
  }
  if (!b || !ver) {
    return { code:'VERSION_MISSING', status:'missing', label:'目标版本不存在', permanent:true };
  }
  if (b.archived) {
    sh.permanentEnded = true; sh.endedReason = 'archived';
    return { code:'SHARE_ENDED', status:'ended', label:'已永久失效', permanent:true, reason:'archived' };
  }
  if (!ownerHasAuth) {
    sh.permanentEnded = true; sh.endedReason = 'auth_revoked';
    return { code:'SHARE_ENDED', status:'ended', label:'已永久失效', permanent:true, reason:'auth_revoked' };
  }
  if (sh.expiry <= Date.now()) {
    sh.permanentEnded = true; sh.endedReason = 'expired';
    return { code:'SHARE_ENDED', status:'ended', label:'已永久失效（已到期）', permanent:true, reason:'expired' };
  }
  if (ver.dataDetached) {
    return { code:'SHARE_DETACHED', status:'detached', label:'已解除数据绑定', permanent:false };
  }
  if (src && src.maintenance) {
    return { code:'SHARE_PAUSED', status:'paused', label:'来源维护暂停', permanent:false };
  }
  if (sh.visitorLockedUntil && sh.visitorLockedUntil > Date.now()) {
    const mins = Math.max(1, Math.ceil((sh.visitorLockedUntil - Date.now()) / 60000));
    return { code:'SHARE_LOCKED', status:'locked', label:`暂停尝试（剩 ${mins} 分钟）`, permanent:false, mins };
  }
  return { code:'ACTIVE', status:'active', label:'生效中', permanent:false };
}

/* 查询某文件来源的全部引用（含活跃看板、已归档看板、草稿、不可变历史版本） */
function getFileReferences(sourceId) {
  const refs = [];
  S.boards.forEach(b => {
    const owner = S.users.find(u => u.id === ownerOf(b));
    if (b.sourceId === sourceId && !b.dataBindingDetached) {
      refs.push({
        kind: 'draft', boardId: b.id, boardName: b.name, archived: !!b.archived,
        ownerId: ownerOf(b), ownerName: owner?.name || '未知', ownerStatus: owner?.status || 'active',
        label: b.archived ? '已归档看板（草稿/定义引用）' : '活跃看板草稿',
        ver: null
      });
    }
    (b.versions || []).forEach(v => {
      if (v.sourceId === sourceId && !v.dataDetached) {
        refs.push({
          kind: 'version', boardId: b.id, boardName: b.name, archived: !!b.archived,
          ownerId: ownerOf(b), ownerName: owner?.name || '未知', ownerStatus: owner?.status || 'active',
          label: `不可变历史版本 V${v.version}${b.archived ? '（已归档）' : ''}`,
          ver: v.version
        });
      }
    });
  });
  return refs;
}

/* 统计用户资产与有效分享（用于用户列表与一键资产交接 dry-run 预览） */
function getUserAssetSummary(userId, recipientId = null) {
  const boards = S.boards.filter(b => ownerOf(b) === userId);
  const activeBoards = boards.filter(b => !b.archived);
  const archivedBoards = boards.filter(b => !!b.archived);
  const versionsCount = boards.reduce((sum, b) => sum + (b.versions?.length || 0), 0);
  const bizSessions = boards.length;
  const userObj = S.users.find(u => u.id === userId);
  const adminSessions = userObj?.role === 'admin' ? S.sources.filter(s => !s.ownerId && (s.adminMsgs?.length || 0) > 0).length : 0;
  const personalFiles = S.sources.filter(s => s.ownerId === userId);
  const platformGrants = S.sources.filter(s => !s.ownerId && canUse(s, userId));
  const userShares = S.shares.filter(sh => {
    const b = findBoardStrict(sh.boardId);
    return b && ownerOf(b) === userId;
  });
  const shareStates = userShares.map(sh => ({ sh, st: getShareRuntimeState(sh) }));
  const activeShares = shareStates.filter(x => x.st.status === 'active').length;
  const pausedShares = shareStates.filter(x => x.st.status === 'paused').length;
  const endedShares = shareStates.filter(x => x.st.status === 'ended').length;

  let duplicateFiles = [];
  if (recipientId) {
    const recNames = new Set(S.sources.filter(s => s.ownerId === recipientId).map(s => s.name));
    duplicateFiles = personalFiles.filter(f => recNames.has(f.name)).map(f => f.name);
  }
  return {
    boards, activeBoards, archivedBoards, versionsCount, bizSessions, adminSessions,
    totalSessions: bizSessions + adminSessions,
    personalFiles, platformGrants, userShares, shareStates,
    activeShares, pausedShares, endedShares, duplicateFiles
  };
}

function sourceHasAiSchema(src) {
  if (!src) return false;
  if (src.ownerId) return !!src.aiAllowed;
  return (src.tables || []).some(t => (t.fields || []).some(f => !f.locked && f.open && f.aiOpen));
}

function getFilterState(b, page) {
  const filterBar = (page?.tiles || []).find(t => ['filter_bar','segment_filter','select_filter','search_box'].includes(t.kind));
  const scope = filterBar?.scope || 'global';
  if (scope === 'page' && page) {
    UI.pageFilters[page.id] ||= { area:'全部', month:'全部', orderId:'全部', search:'' };
    if (!UI.pageFilters[page.id].month) UI.pageFilters[page.id].month = '全部';
    if (!UI.pageFilters[page.id].orderId) UI.pageFilters[page.id].orderId = '全部';
    return UI.pageFilters[page.id];
  }
  if (!UI.globalFilter.month) UI.globalFilter.month = '全部';
  if (!UI.globalFilter.orderId) UI.globalFilter.orderId = '全部';
  return UI.globalFilter;
}
function setFilterState(b, page, patch) {
  const st = getFilterState(b, page);
  Object.assign(st, patch);
  render();
}


function normalizeTimeToken(t) {
  const s = String(t || '').replace(/\s+/g, '');
  if (/上上个月|上上月|前两个月|前两月|2026年10月|10月/.test(s)) return '上上月';
  if (/上个月|上月|前一个月|前一月|2026年11月|11月/.test(s)) return '上月';
  return '本月';
}
function monthStr(timeLabel) {
  const norm = normalizeTimeToken(timeLabel);
  if (norm === '上上月') return '2026 年 10 月';
  if (norm === '上月') return '2026 年 11 月';
  return '2026 年 12 月';
}
function formulaText(p) {
  const map = [
    `销售额 · ${p.metric === '下单' ? '下单金额（不扣退款）' : '实收金额（扣除每单退款）'}`,
    '退款率 · 退款总额 ÷ 下单总额',
    '订单数 · 按订单号去重计数',
    '退单 · 待澄清口径',
    '退款订单数 · 有退款订单去重',
    '退款金额 · 按订单汇总退款'
  ];
  return map[p.qIndex] || map[0];
}


function openTablesOf(src) {
  if (!canUse(src)) return [];
  return src.tables.filter(t => t.name !== '退款' || src.refundOpen).map(t => ({
    ...t,
    openFields: t.fields.filter(f => !f.locked && (f.toggle ? src[f.toggle] : f.open))
  }));
}


TAO_PROTO.registerCore('state');
