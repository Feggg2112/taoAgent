/* ==========================================================================
   Tao Agent 第一期原型 · 核心底座 4/4：跨模块场景调度、主渲染与启动器 (app.js)
   职责：演示工具跨模块一键直达、主视图分发 render()、全局事件与快捷键绑定、加载完整性自检与首屏启动。
   依赖：全部 core/* 与 features/01～09 脚本（必须最后加载）。
   ========================================================================== */

/* ==========================================================================
   DEMO TOOLS & SCENARIO ONE-CLICK TRIGGERS
   ========================================================================== */
function switchRoleFromDemo(nextRole) {
  S.role = nextRole;
  UI.popover = null;
  if (nextRole === 'admin') {
    UI.screen = 'admin';
    toast('已通过演示工具切换至「管理员受控空间」');
  } else {
    if (['admin','config','connect','ai_config','admin_users'].includes(UI.screen)) UI.screen = 'landing';
    toast(`已切回「业务人员 · ${currentUser().name}」视角（仅可见授权数据源）`);
  }
  render();
}

function runScenario(id) {
  UI.popover = null;
  if (!['reset_all','empty_new_user','forbidden_403','login_disabled'].includes(id)) switchUser(DEMO_USER.id);
  const db = findSourceStrict('src_mysql_sales') || S.sources[0];
  const xl = findSourceStrict('src_excel_ledger') || S.sources[1];
  const bDemo = findBoardStrict('b_sales_demo');
  if (bDemo) { bDemo.componentFaults = {}; bDemo.archived = false; }
  if (db) { db.maintenance = false; db.fault = '正常'; }

  if (id === 'lowcode_edit') {
    S.role = 'biz'; S.aiEnabled = true; S.schemaState = '配置有效';
    UI.activeBoardId = 'b_sales_demo';
    const b = getBoard('b_sales_demo'); b.step = '预览'; b.selectedTileId = 't_chart';
    UI.screen = 'editor'; UI.railTab = 'palette'; UI.sideCollapsed = false; UI.previewMode = false; UI.modal = null;
    toast('已打开原版低代码编辑器：左三轨 + 中画布 + 右侧按需属性面板');
  } else if (id === 'draft_unconfirmed') {
    S.role = 'biz'; S.aiEnabled = true; db.allow = true; db.relStatus = '已确认';
    UI.selectedSourceId = db.id; UI.landingSourceId = db.id;
    sendFromLanding('本月各区销售额是多少，上上月退订单多少？');
    toast('已进入口径未确认态：选项附带公式说明，仅留草稿'); return;
  } else if (id === 'missing_input_caliber') {
    S.role = 'biz'; S.aiEnabled = true;
    UI.activeBoardId = 'b_sales_demo';
    UI.screen = 'editor'; UI.railTab = 'chat'; UI.sideCollapsed = false;
    handleBizMessage('按实付减退款算本月实收（模拟缺实付字段）');
    toast('已演示「缺少必要字段」拦截：绝不用下单金额静默替代'); return;
  } else if (id === 'wait_escalation') {
    S.role = 'biz'; S.aiEnabled = true; xl.fault = '正常'; xl.relStatus = '待确认'; xl.allow = true;
    UI.activeBoardId = 'b_excel_wait'; getBoard('b_excel_wait').step = '等待';
    UI.screen = 'editor'; UI.railTab = 'chat'; UI.sideCollapsed = false; UI.previewMode = false;
    toast('已定位至「关系缺失 → 暂停转派管理员」场景（05-02 / 05-11）');
  } else if (id === 'audit_swap') {
    S.role = 'biz'; S.aiEnabled = true; db.allow = true; db.relStatus = '已确认'; db.fault = '错连分组';
    UI.activeBoardId = 'b_sales_demo';
    const b = getBoard('b_sales_demo'); b.auditSample = true; b.metric = '实收'; b.list[0].doneVer = null; b.list[0].use = true; b.selectedTileId = null;
    UI.screen = 'editor'; UI.railTab = 'chat'; UI.sideCollapsed = false; UI.previewMode = false;
    advanceBizFlow(b); toast('已触发「错连分组独立核对拦截」：只能留草稿，禁止保存正式版本'); return;
  } else if (id === 'db_live_inconclusive') {
    S.role = 'biz'; S.aiEnabled = true; db.allow = true; db.relStatus = '已确认'; db.fault = '数据库实时未核实';
    UI.activeBoardId = 'b_sales_demo';
    const b = getBoard('b_sales_demo'); b.list[0].doneVer = null; b.list[0].use = true; b.selectedTileId = null;
    UI.screen = 'editor'; UI.railTab = 'chat'; UI.sideCollapsed = false; UI.previewMode = false;
    advanceBizFlow(b); toast('已触发「四库实时复核一次后仍未核实（VERIFICATION_INCONCLUSIVE）」'); return;
  } else if (id === 'component_states') {
    S.role = 'biz'; S.aiEnabled = true; S.schemaState = '配置有效';
    UI.activeBoardId = 'b_sales_demo';
    const b = getBoard('b_sales_demo'); b.step = '预览'; b.selectedTileId = null; b.auditSample = false; b.lastAudit = null;
    b.componentFaults = {
      t_kpi1: { type:'loading_queue', pos:2 },
      t_kpi2: { type:'no_coverage' },
      t_kpi3: { type:'empty' },
      t_chart: { type:'inconclusive' },
      t_tbl: { type:'error', msg:'字段 order_amount 类型变更（STRUCTURE_CHANGED），其余健康组件照常展示' }
    };
    UI.screen = 'editor'; UI.railTab = 'chat'; UI.sideCollapsed = true; UI.previewMode = false;
    toast('已演示组件级隔离五态：排队加载 >3s / 无覆盖 / 空数据 / 未核实 / 单组件错误');
  } else if (id === 'no_ai_reuse') {
    S.role = 'biz'; S.aiEnabled = false; db.allow = true; db.relStatus = '已确认'; db.addDelta = 20;
    UI.activeSaved = { boardId:'b_sales_demo', ver:1 }; UI.savedPageIdx = 0; UI.savedArea = '全部'; UI.savedDrill = '';
    UI.screen = 'saved';
    S.execLogs.unshift({
      time: new Date().toLocaleTimeString('zh-CN',{hour12:false}),
      actor:'林夏（无模型重查）', uid:'u_linxia', ver:'V1', source:'销售中心主库 · MySQL 只读',
      params:'本月 · 全部区域 · 源库甲区 +20', value:'¥170', check:'独立核对通过', aiCalls:0
    });
    toast('已停用 AI & Worker，源库甲区 +20 → 实时直查合计 ¥170（模型调用 0 次，05-06）');
  } else if (id === 'archive_restore') {
    S.role = 'biz'; UI.screen = 'boards'; UI.boardTab = 'archived';
    toast('已进入「我的看板 → 已归档看板」：支持恢复，原失效分享不复活');
  } else if (id === 'personal_files') {
    S.role = 'biz'; UI.screen = 'personal_files'; UI.selectedPersonalFileId = 'src_personal_linxia_xls'; UI.personalFileTab = 'relations';
    toast('已进入「个人文件」：支持 .xls/.xlsx/.csv、本人确认关系与默认关闭的 AI 开关');
  } else if (id === 'csv_no_header_demo') {
    S.role = 'biz'; UI.screen = 'personal_files';
    openPersonalUploadModal(null);
    triggerPersonalSamplePreset('csv_no_header');
    toast('已演示第五稿复审结论 #5：CSV 无表头强拦截（HEADER_INVALID）'); return;
  } else if (id === 'csv_ambiguous_demo') {
    S.role = 'biz'; UI.screen = 'personal_files';
    openPersonalUploadModal(null);
    triggerPersonalSamplePreset('csv_ambiguous');
    toast('已演示 CSV 编码/分隔符/日期格式核对与前 5 行确认'); return;
  } else if (id === 'incompat_update_demo') {
    S.role = 'biz'; UI.screen = 'personal_files'; UI.selectedPersonalFileId = 'src_personal_linxia_csv';
    openPersonalUploadModal('src_personal_linxia_csv');
    triggerPersonalSamplePreset('incompat_v2');
    toast('已演示文件不兼容换版：保留旧版 F1 并展示列差异与重映射'); return;
  } else if (id === 'file_ref_delete') {
    S.role = 'biz'; UI.screen = 'personal_files'; UI.selectedPersonalFileId = 'src_personal_linxia_csv';
    openFileReferencesModal('src_personal_linxia_csv', false);
    toast('已演示文件引用保护：列出已归档看板与不可变历史版本引用，解除前禁删'); return;
  } else if (id === 'admin_users_handover') {
    S.role = 'admin'; UI.screen = 'admin_users'; UI.adminUsersTab = 'list';
    openHandoverModal('u_zhouning');
    toast('已打开「一键资产交接」dry-run 预览（周宁 → 陈默，含失败整体回退演练）'); return;
  } else if (id === 'admin_disabled_revoke') {
    S.role = 'admin'; UI.screen = 'admin_users'; UI.adminUsersTab = 'list';
    openUserDetailModal('u_zhouning');
    toast('已演示结论 #4：账号停用后交接前，管理员可直接撤销其分享且不看个人文件内容'); return;
  } else if (id === 'admin_dual_switches') {
    S.role = 'admin';
    openAdminConfig('src_mysql_sales', 'scope');
    toast('已打开「开放范围与治理」：业务可见 vs 允许 AI 使用双开关、一键同步与并发上限'); return;
  } else if (id === 'admin_ai_locked') {
    S.role = 'admin';
    openAdminConfig('src_doris_ops', 'structure');
    toast('已演示未授权 AI 的数据源助手隔离态：默认关闭双开关，手动配置照常可用'); return;
  } else if (id === 'guest_dark_share') {
    const sh = S.shares[0]; sh.permanentEnded = false; sh.revoked = false; sh.expiry = Date.now() + 7 * 86400000; sh.pw = DEFAULT_SHARE_PW; sh.version = 1; sh.visitorFailCount = 0; sh.visitorLockedUntil = 0;
    db.maintenance = false; db.allow = true; db.relStatus = '已确认';
    UI.activeShareId = sh.id; UI.guestPass = ''; UI.guestErr = ''; UI.guestPassed = false;
    UI.savedArea = sh.area; UI.savedDrill = ''; UI.savedPageIdx = 0; UI.screen = 'guest';
    toast(`已进入「深色锁定态加密分享」访客视角（8 位密码：${DEFAULT_SHARE_PW}）`);
  } else if (id === 'share_locked_5') {
    const sh = S.shares[0]; sh.permanentEnded = false; sh.revoked = false; sh.expiry = Date.now() + 7 * 86400000; sh.pw = DEFAULT_SHARE_PW;
    sh.visitorFailCount = 5; sh.visitorLockedUntil = Date.now() + 15 * 60000;
    UI.activeShareId = sh.id; UI.guestPassed = false; UI.screen = 'guest';
    toast('已演示 J-9：同一访客连续输错 5 次密码，暂停尝试 15 分钟（不影响他人）');
  } else if (id === 'share_paused_maint') {
    const sh = S.shares[0]; sh.permanentEnded = false; sh.revoked = false; sh.expiry = Date.now() + 7 * 86400000; sh.visitorLockedUntil = 0;
    db.maintenance = true;
    UI.activeShareId = sh.id; UI.guestPassed = true; UI.screen = 'guest';
    toast('已演示来源维护暂停态（SHARE_PAUSED）：维护结束后原链接自动恢复');
  } else if (id === 'share_ended_neutral') {
    const sh = S.shares.find(x => x.id === 'sh_arc_ended') || S.shares[0];
    sh.permanentEnded = true;
    UI.activeShareId = sh.id; UI.guestPassed = true; UI.screen = 'guest';
    toast('已演示永久失效态（SHARE_ENDED）：不泄露看板名，不区分撤销/归档/失权，不回退');
  } else if (id === 'share_missing_ver') {
    let shMissing = S.shares.find(x => x.id === 'sh_missing_v99');
    if (!shMissing) {
      shMissing = { id:'sh_missing_v99', boardId:'b_sales_demo', sourceId:'src_mysql_sales', version:99, area:'全部', detail:false, pw:'', expiry:Date.now()+7*86400000, revoked:false, permanentEnded:false, themeLock:{accent:'violet',mode:'dark'}, createdAt:'2026-12-27' };
      S.shares.push(shMissing);
    }
    UI.activeShareId = shMissing.id; UI.guestPassed = true; UI.screen = 'guest';
    toast('已验证：指定版本 V99 不存在，直接提示访问失败，绝不回退至 V1');
  } else if (id === 'empty_new_user') {
    let emptyU = S.users.find(u => u.account === 'newbie');
    if (!emptyU) {
      emptyU = { id:'u_newbie', name:'许晴（新注册）', account:'newbie', role:'biz', status:'active', createdAt:'2026-12-27' };
      S.users.push(emptyU);
    }
    switchUser(emptyU.id);
    S.role = 'biz'; UI.screen = 'landing'; UI.popover = 'landingSource';
    toast('已切换至新注册空权限账号：无平台数据源，可上传个人文件或联系管理员');
  } else if (id === 'forbidden_403') {
    switchUser(DEMO_USER.id);
    S.role = 'biz'; UI.screen = 'forbidden';
    UI.forbiddenReason = '你当前以普通业务员（linxia）身份登录，无权访问「管理员 · 用户与权限 / 数据源管理 / AI 配置」受控空间。';
    toast('已演示 403 权限不足拦截页');
  } else if (id === 'login_disabled') {
    openAuth('login');
    AUTH.values.account = 'zhouning';
    AUTH.values.password = DEMO_PASSWORD;
    AUTH.alert = '该账号（zhouning）已被管理员停用，无法登录。原有效只读分享不受停用影响。';
    UI.loggedOut = true; UI.popover = null; UI.modal = null;
    toast('已演示停用账号登录拦截态');
  } else if (id === 'schema_err') {
    S.role = 'biz'; S.aiEnabled = true; S.schemaState = '输出 ID 缺失';
    UI.activeBoardId = 'b_sales_demo'; UI.screen = 'editor'; UI.modal = 'definitions'; UI.defTab = 'layout';
    toast('已模拟「悬空输出 ID」Schema 校验失败（05-05）');
  } else if (id === 'reset_all') {
    try { localStorage.removeItem(STORAGE_KEY); } catch (_) {}
    S = createInitialState();
    UI = createInitialUI();
    toast('已清空本地持久化并重置全部第一期演示数据');
  }
  render();
}


function render() {
  // 保存当前正在实时输入的属性控件焦点，确保实时反馈到画布时不丢焦点
  const activeEl = document.activeElement;
  const focusKey = activeEl?.getAttribute?.('data-focus-key') || null;
  const selStart = activeEl?.selectionStart ?? null;
  const selEnd = activeEl?.selectionEnd ?? null;

  if (UI.screen === 'guest') {
    const sh = findShareStrict(UI.activeShareId);
    const st = sh ? getShareRuntimeState(sh) : null;
    if (sh?.themeLock && st && st.status === 'active') {
      applyTheme(sh.themeLock.accent, sh.themeLock.mode);
    } else {
      applyTheme();
    }
  } else {
    applyTheme();
  }

  const app = document.getElementById('app');
  let html = '';
  if (UI.loggedOut) html = renderAuthScreen();
  else if (UI.screen === 'editor') html = renderEditor();
  else if (UI.screen === 'saved') html = renderSavedOrGuest(false);
  else if (UI.screen === 'guest') html = renderSavedOrGuest(true);
  else {
    const isAdminOnlyScreen = ['admin','config','connect','ai_config','admin_users'].includes(UI.screen);
    const stage = (isAdminOnlyScreen && S.role !== 'admin') || UI.screen === 'forbidden' ? renderForbiddenScreen()
      : UI.screen === 'landing' ? renderLanding()
      : UI.screen === 'boards' ? renderBoards()
      : UI.screen === 'catalog' || UI.screen === 'catalog_detail' ? renderCatalog()
      : UI.screen === 'personal_files' ? renderPersonalFiles()
      : UI.screen === 'my_shares' || UI.screen === 'shares_placeholder' ? renderMyShares()
      : UI.screen === 'admin_users' ? renderAdminUsers()
      : UI.screen === 'connect' ? renderConnectWizard()
      : UI.screen === 'config' ? renderConfigWorkbench()
      : UI.screen === 'ai_config' ? renderAdminAiConfig()
      : renderAdminSources();
    html = `<div class="shell">${renderTopbar('studio')}<div class="workspace-body">${renderSidebar()}<main class="main-stage">${stage}</main></div></div>`;
  }
  AUTH.painting = true;
  app.innerHTML = html + renderModal();
  AUTH.painting = false;
  if (UI.loggedOut) hydrateAuth();

  if (focusKey) {
    const nextEl = document.querySelector(`[data-focus-key="${focusKey}"]`);
    if (nextEl) {
      nextEl.focus();
      if (selStart !== null && typeof nextEl.setSelectionRange === 'function') {
        try { nextEl.setSelectionRange(selStart, selEnd ?? selStart); } catch (_) {}
      }
    }
  }
  saveToStorage();
  syncLandingMotion();
}


window.addEventListener('hashchange', () => { if (openAuthFromHash()) render(); });
window.addEventListener('beforeunload', () => saveToStorage());
document.addEventListener('click', () => { if (UI.popover) { UI.popover = null; render(); } });
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') {
    if (UI.renamingBoardId || UI.renamingPageId) { UI.renamingBoardId = null; UI.renamingPageId = null; render(); return; }
    if (UI.popover) { UI.popover = null; render(); return; }
    if (UI.modal) { UI.modal = null; render(); return; }
    if (UI.previewMode) { UI.previewMode = false; render(); return; }
    if (UI.mobilePropOpen) { UI.mobilePropOpen = false; render(); return; }
    if (UI.screen === 'editor' && getBoard().selectedTileId) { closeRightPropPanel(); return; }
  }
  if ((e.metaKey || e.ctrlKey) && UI.screen === 'editor' && !['INPUT','TEXTAREA'].includes(document.activeElement?.tagName)) {
    if (e.key.toLowerCase() === 'z' && !e.shiftKey) { e.preventDefault(); undoEdit(); }
    else if ((e.key.toLowerCase() === 'z' && e.shiftKey) || e.key.toLowerCase() === 'y') { e.preventDefault(); redoEdit(); }
    else if (e.key.toLowerCase() === 's') { e.preventDefault(); saveBoardVersion(); }
  }
});


TAO_PROTO.registerCore('app');
const __protoCheck = TAO_PROTO.verifyLoadOrder();
if (!__protoCheck.ok) {
  console.error('[TaoProto] 原型模块加载不完整：', __protoCheck);
}

openAuthFromHash();
render();
if (UI.loggedOut) focusAuthField();
