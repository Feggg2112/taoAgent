/* ==========================================================================
   Tao Agent 第一期原型 · 核心底座 1/4：模拟数据与静态配置 (mock-data.js)
   职责：全局原型注册表初始化、设计常量、四库/AI 预设配置、初始账号/数据源/看板/分享/UI 数据工厂。
   依赖：无（作为首个脚本加载）。
   ========================================================================== */
window.TAO_PROTO = {
  coreLoaded: ['mock-data'],
  modules: {},
  modals: {},
  registerCore(name) {
    if (!this.coreLoaded.includes(name)) this.coreLoaded.push(name);
  },
  registerModule(id, name) {
    this.modules[id] = { id, name, loaded: true };
  },
  registerModal(type, renderer) {
    this.modals[type] = renderer;
  },
  verifyLoadOrder() {
    const expectedCore = ['mock-data', 'state', 'components', 'app'];
    const expectedModules = ['01', '02', '03', '04', '05', '06', '07', '08', '09'];
    const expectedModals = [
      'addSource', 'addProvider', 'definitions', 'auditLogs', 'caliberBasis',
      'confirmArchive', 'confirmRestore', 'confirmRevokeShare', 'confirmShareUpdate',
      'confirmMaintenance', 'confirmAdminSave', 'addUser', 'confirmUserStatus',
      'userDetail', 'confirmAdminRevokeShare', 'handover',
      'fileReferences', 'personalUpload', 'confirmPersonalAiOn'
    ];
    const missingCore = expectedCore.filter(c => !this.coreLoaded.includes(c));
    const missingModules = expectedModules.filter(m => !this.modules[m]);
    const missingModals = expectedModals.filter(m => typeof this.modals[m] !== 'function');
    return {
      ok: !missingCore.length && !missingModules.length && !missingModals.length,
      coreLoaded: [...this.coreLoaded],
      moduleCount: Object.keys(this.modules).length,
      modalCount: Object.keys(this.modals).length,
      missingCore,
      missingModules,
      missingModals
    };
  }
};


/* ==========================================================================
   CONSTANTS, STORAGE & EQUAL-FOOTED 12-COL LOW-CODE PAGE MODEL
   ========================================================================== */
const STORAGE_KEY = 'tao_agent_m5_final_design_v3';

const ACCENTS = [
  { id:'violet', name:'星云紫', dots:['#6747e8','#ec4899','#06b6d4','#f59e0b'] },
  { id:'blue',   name:'商务蓝', dots:['#1d63dc','#7c3aed','#06b6d4','#f97316'] },
  { id:'emerald',name:'翡翠青', dots:['#0d9473','#0284c7','#84cc16','#f59e0b'] },
  { id:'amber',  name:'琥珀橙', dots:['#ea580c','#e11d48','#facc15','#6366f1'] }
];

const TILE_COLORS = [
  { id:'var(--c1)', label:'主色' },
  { id:'var(--c2)', label:'玫红' },
  { id:'var(--c3)', label:'青蓝' },
  { id:'var(--c4)', label:'琥珀' }
];

const SPAN_PRESETS = [
  { span:3, label:'1/4' },
  { span:4, label:'1/3' },
  { span:6, label:'1/2' },
  { span:8, label:'2/3' },
  { span:12, label:'全宽' }
];

const FAULTS = ['正常','漏单','重复计入','错连分组','数据库实时未核实','时点不可比','缺少金额字段','文件不可读','资源超限','查询超时'];
const SCHEMA_STATES = ['配置有效','无效组件','输出 ID 缺失','参数类型不匹配'];
const Q_LABELS = ['销售额','退款率','订单数','退单','退款订单数','退款金额'];
const TABLE_COLS = ['订单号','区域','月份','下单金额','汇总退款','净额'];

const PALETTE_GROUPS = [
  { name:'基础展示组件', items:[
    { type:'标题', kind:'heading', icon:'type', span:12 },
    { type:'文本说明', kind:'text', icon:'fileText', span:6 },
    { type:'操作按钮', kind:'action', icon:'sparkles', span:4 }
  ]},
  { name:'输入与筛选组件', items:[
    { type:'组合筛选栏', kind:'filter_bar', icon:'filter', span:12 },
    { type:'下拉筛选', kind:'select_filter', icon:'chevronDown', span:4 },
    { type:'搜索框', kind:'search_box', icon:'search', span:4 },
    { type:'分段切换', kind:'segment_filter', icon:'layers', span:4 }
  ]},
  { name:'数据与图表组件', items:[
    { type:'指标卡', kind:'kpi', icon:'card', span:4 },
    { type:'柱状图', kind:'chart', chartType:'柱状图', icon:'barChart', span:8 },
    { type:'横条图', kind:'chart', chartType:'横条图', icon:'barChart', span:6 },
    { type:'折线图', kind:'chart', chartType:'折线图', icon:'lineChart', span:6 },
    { type:'环形占比', kind:'donut', icon:'pieChart', span:4 },
    { type:'数据明细表', kind:'table', icon:'sheet', span:12 }
  ]}
];

function createDefaultTiles(title, qIndex = 0, chartType = '柱状图', detailEnabled = true, extraQs = []) {
  const label = Q_LABELS[qIndex] || '销售额';
  const tiles = [
    { id:'t_head', kind:'heading', type:'标题', title: title || `区域${label}经营总览`, subtitle:'已通过同一时点关联前独立基准核对 · 多组件复用统一查询计划', tone:'default', density:'normal', span:12 },
    { id:'t_flt', kind:'filter_bar', type:'组合筛选栏', title:'主筛选栏', scope:'global', showSearch:true, filterField:'区域', tone:'default', density:'normal', span:12 },
    { id:'t_kpi1', kind:'kpi', type:'指标卡', title:`${label}总计`, table:'订单', dim:'区域', metricField: qIndex===5?'退款额':'金额', agg:'计划指标', prefix:'', suffix:'', accentColor:'var(--c1)', tone:'default', density:'normal', listenFilters:['t_flt'], spark:'M2 24 L26 16 L54 19 L84 6', span:4 },
    { id:'t_kpi2', kind:'kpi', type:'指标卡', title:'命中订单笔数', table:'订单', dim:'区域', metricField:'订单号', agg:'计数', prefix:'', suffix:'', accentColor:'var(--c3)', tone:'default', density:'normal', listenFilters:['t_flt'], spark:'M2 20 L30 14 L58 15 L84 9', span:4 },
    { id:'t_kpi3', kind:'kpi', type:'指标卡', title:'覆盖业务区域', table:'订单', dim:'区域', metricField:'区域', agg:'去重计数', prefix:'', suffix:'', accentColor:'var(--c4)', tone:'default', density:'normal', listenFilters:['t_flt'], spark:'M2 22 L28 18 L56 12 L84 10', span:4 },
    { id:'t_chart', kind:'chart', type: chartType, title:`区域${label}对比`, chartType, table:'订单', dim:'区域', metricField:'金额', agg:'计划指标', accentColor:'var(--c1)', tone:'default', density:'normal', crossFilter:true, showValues:true, listenFilters:['t_flt'], span:8 },
    { id:'t_donut', kind:'donut', type:'环形占比', title: qIndex===1?'退款率分布':'区域贡献占比', table:'订单', dim:'区域', metricField:'金额', agg:'计划指标', accentColor:'var(--c1)', tone:'default', density:'normal', crossFilter:true, listenFilters:['t_flt'], span:4 },
    { id:'t_tbl', kind:'table', type:'数据明细表', title:'订单与区域明细列表', table:'订单', showOrderId:detailEnabled, allowDrill:detailEnabled, amountBold:true, tone:'default', density:'normal', visibleCols:[...TABLE_COLS], listenFilters:['t_flt'], span:12 }
  ];
  // 若本轮包含多个带各自时间范围的明确问题，为附加问题补充对应指标卡（纯分析内容，非任务清单）
  extraQs.forEach((eq, idx) => {
    const eqLabel = Q_LABELS[eq.qIndex] || '指标';
    const targetTile = tiles[3 + idx];
    if (targetTile && targetTile.kind === 'kpi') {
      targetTile.title = `${eq.time} · ${eqLabel}`;
      targetTile.overrideQ = { qIndex: eq.qIndex, time: eq.time, metric: eq.explicitMetric || '' };
      targetTile.agg = '计划指标';
    }
  });
  return tiles;
}

/* 模拟账号：统一使用唯一账号名和密码（无需邮箱或邮件验证），任何密码都不写入状态或本地存储。 */
const DEMO_USER = { id:'u_linxia', name:'林夏', account:'linxia', role:'biz', status:'active', createdAt:'2026-12-10' };
const ADMIN_USER = { id:'u_admin', name:'管理员', account:'admin', role:'admin', status:'active', createdAt:'2026-12-01' };
const ADMIN_ACCOUNT = 'admin';
const DEMO_PASSWORD = 'demo1234';
const DEFAULT_SHARE_PW = 'Tao2026!';

function createInitialState() {
  const now = Date.now();
  const srcDb = {
    id:'src_mysql_sales', name:'销售中心主库', type:'mysql', dbEngine:'MySQL',
    host:'sales-ro.internal:3306 / sales_prod', roUser:'tao_reader',
    consistency:'snapshot', maintenance:false, concurrencyLimit:4, queueCount:0,
    allow:true, userBiz:true, grants:['u_linxia','u_zhouning'],
    amountOpen:true, refundOpen:true, detailOpen:true, sampleOpen:false, summaryOutOpen:false,
    aiAllowed:true, salaryLocked:true,
    relStatus:'已确认', relBad:false, relVerified:true, customerRel:'已确认',
    fileVer:1, okVer:{1:true},
    addDelta:0, fault:'正常',
    tables:[
      { name:'订单', enName:'orders', desc:'一行一笔订单 · 核心销售事实表',
        rowMeaning:'一行一笔客户订单', amountUnit:'人民币（元）', timeMeaning:'下单归属业务月份（Asia/Shanghai）',
        businessKey:{ cols:['order_id'], source:'数据库声明', status:'已成立' },
        fields:[
          { name:'订单号', enName:'order_id', type:'INT', key:'PK', comment:'订单唯一主键', open:true, aiOpen:true },
          { name:'区域', enName:'region', type:'TEXT', key:'', comment:'销售大区（甲区 / 乙区）', open:true, aiOpen:true },
          { name:'月份', enName:'order_month', type:'DATE', key:'', comment:'归属业务月份（业务时区）', open:true, aiOpen:true },
          { name:'金额', enName:'order_amount', type:'DECIMAL', key:'', comment:'订单下单金额（元）', open:true, aiOpen:true, toggle:'amountOpen' },
          { name:'实付金额', enName:'paid_amount', type:'DECIMAL', key:'', comment:'客户实际支付金额（元）', open:true, aiOpen:true },
          { name:'客户编号', enName:'customer_id', type:'INT', key:'FK', comment:'外键关联客户档案主键', open:true, aiOpen:true },
          { name:'销售员工资', enName:'sales_salary', type:'DECIMAL', key:'', comment:'敏感薪酬字段 · 默认未开放隔离', open:false, aiOpen:false, locked:true }
        ]},
      { name:'退款', enName:'refunds', desc:'每行一笔退款流水 · 允许一单多次退款',
        rowMeaning:'一行一笔退款流水', amountUnit:'人民币（元）', timeMeaning:'退款实际入账时间',
        businessKey:{ cols:['refund_id'], source:'数据库声明', status:'已成立' },
        fields:[
          { name:'退款编号', enName:'refund_id', type:'INT', key:'PK', comment:'退款流水主键', open:true, aiOpen:true },
          { name:'订单号', enName:'order_id', type:'INT', key:'', comment:'对应原始订单号（AI 推断关联）', open:true, aiOpen:true },
          { name:'退款额', enName:'refund_amount', type:'DECIMAL', key:'', comment:'单笔退款金额（元）', open:true, aiOpen:true },
          { name:'退款时间', enName:'refunded_at', type:'DATETIME', key:'', comment:'退款入账时间', open:true, aiOpen:true }
        ]},
      { name:'客户档案', enName:'customers', desc:'客户基础信息表 · 含外键声明示例',
        rowMeaning:'一行一位登记客户', amountUnit:'无', timeMeaning:'客户首次建档日期',
        businessKey:{ cols:['customer_id'], source:'数据库声明', status:'已成立' },
        fields:[
          { name:'客户编号', enName:'customer_id', type:'INT', key:'PK', comment:'客户唯一主键', open:true, aiOpen:true },
          { name:'客户名称', enName:'customer_name', type:'TEXT', key:'', comment:'登记客户主体名称', open:true, aiOpen:true },
          { name:'客户分层', enName:'customer_tier', type:'TEXT', key:'', comment:'重点 / 标准客户分层', open:true, aiOpen:true }
        ]},
      { name:'门店目录', enName:'stores', desc:'全国门店档案 · 孤立表示例（无外键连线，全局关系图照常展示）',
        rowMeaning:'一行一家门店', amountUnit:'无', timeMeaning:'门店开业日期',
        businessKey:{ cols:['store_id'], source:'系统推测', status:'待确认' },
        fields:[
          { name:'门店编号', enName:'store_id', type:'VARCHAR', key:'', comment:'门店唯一编码（系统推测业务键）', open:true, aiOpen:true },
          { name:'门店名称', enName:'store_name', type:'TEXT', key:'', comment:'门店对外名称', open:true, aiOpen:true },
          { name:'所在城市', enName:'city', type:'TEXT', key:'', comment:'归属地级市', open:true, aiOpen:true }
        ]}
    ],
    adminMsgs:[
      { role:'ai', text:'已完成只读连接反射，共发现 4 张可见表（含孤立表 stores）。「customers ↔ orders」存在数据库声明外键；「orders ↔ refunds」已获管理员确认。stores 业务键为系统推测，可按需核实。' }
    ]
  };

  const srcExcel = {
    id:'src_excel_ledger', name:'销售台账_2026Q4.xlsx', type:'excel', fileFormat:'xlsx',
    host:'受控存储 · excel://ledger-2026q4', sheets:['订单','退款'], fileSize:'4.6 MB',
    consistency:'snapshot', maintenance:false, concurrencyLimit:4, queueCount:0,
    allow:true, userBiz:true, grants:['u_linxia'],
    amountOpen:true, refundOpen:true, detailOpen:true, sampleOpen:true, summaryOutOpen:false,
    aiAllowed:true, salaryLocked:true,
    relStatus:'待确认', relBad:false, relVerified:false, customerRel:'无',
    fileVer:1, okVer:{},
    fileHistory:[
      { ver:1, name:'销售台账_2026Q4.xlsx', uploadedAt:'2026-12-24 10:15', rows:2840, format:'xlsx', status:'active' }
    ],
    addDelta:0, fault:'正常',
    tables:[
      { name:'订单', enName:'orders', desc:'工作表「订单」· Excel 无数据库外键声明',
        rowMeaning:'一行一笔台账订单', amountUnit:'人民币（元）', timeMeaning:'台账归属月份',
        businessKey:{ cols:['order_id'], source:'系统推测', status:'已确认' },
        fields:[
          { name:'订单号', enName:'order_id', type:'INT', key:'', comment:'订单编号（工作表列 A）', open:true, aiOpen:true },
          { name:'区域', enName:'region', type:'TEXT', key:'', comment:'所属区域（工作表列 B）', open:true, aiOpen:true },
          { name:'月份', enName:'order_month', type:'DATE', key:'', comment:'归属业务月份（工作表列 C）', open:true, aiOpen:true },
          { name:'金额', enName:'order_amount', type:'DECIMAL', key:'', comment:'下单金额（工作表列 D）', open:true, aiOpen:true, toggle:'amountOpen' }
        ]},
      { name:'退款', enName:'refunds', desc:'工作表「退款」· 允许单笔订单多行退款',
        rowMeaning:'一行一笔退款记录', amountUnit:'人民币（元）', timeMeaning:'退款发生日期',
        businessKey:{ cols:['order_id','refund_amount'], source:'系统推测', status:'待确认' },
        fields:[
          { name:'订单号', enName:'order_id', type:'INT', key:'', comment:'关联订单编号（AI 推断）', open:true, aiOpen:true },
          { name:'退款额', enName:'refund_amount', type:'DECIMAL', key:'', comment:'退款金额（元）', open:true, aiOpen:true },
          { name:'退款原因', enName:'refund_reason', type:'TEXT', key:'', comment:'售后退款分类', open:true, aiOpen:true }
        ]}
    ],
    adminMsgs:[
      { role:'ai', text:'已受控解析工作簿 F1，识别「订单」「退款」2 张工作表。AI 推断「订单.订单号 → 退款.订单号」为候选关系，当前处于待确认状态，业务会话尚不能复用该关系。' }
    ]
  };

  const srcDoris = {
    id:'src_doris_ops', name:'华东运营分析库', type:'mysql', dbEngine:'Doris',
    host:'doris-fe.internal:9030 / ops_dw', roUser:'ops_ro',
    consistency:'live', maintenance:false, concurrencyLimit:2, queueCount:0,
    allow:false, userBiz:false, grants:[],
    amountOpen:false, refundOpen:false, detailOpen:false, sampleOpen:false, summaryOutOpen:false,
    aiAllowed:false, salaryLocked:true,
    relStatus:'待确认', relBad:false, relVerified:false, customerRel:'无',
    fileVer:1, okVer:{}, addDelta:0, fault:'正常',
    tables:[
      { name:'订单汇总', enName:'dwd_orders', desc:'Doris 实时明细表 · 无外键声明，按查询时最新数据实时计算',
        rowMeaning:'一行一笔渠道订单', amountUnit:'人民币（元）', timeMeaning:'订单支付时间',
        businessKey:{ cols:['order_id'], source:'系统推测', status:'待确认' },
        fields:[
          { name:'订单号', enName:'order_id', type:'BIGINT', key:'', comment:'系统推测唯一业务键（待管理员核实）', open:false, aiOpen:false },
          { name:'区域', enName:'region', type:'VARCHAR', key:'', comment:'业务大区', open:false, aiOpen:false },
          { name:'实付金额', enName:'paid_amount', type:'DECIMAL', key:'', comment:'实付金额（元）', open:false, aiOpen:false, toggle:'amountOpen' }
        ]}
    ],
    adminMsgs:[
      { role:'ai', text:'已连接 Doris 3.0.8（实时最新数据模式，无一致快照亦可启用）。新建平台来源「业务可见」与「允许 AI 使用」默认均关闭，请核实业务键后按需开放。' }
    ]
  };

  const srcHrInternal = {
    id:'src_mysql_hr_locked', name:'薪酬绩效内部库（未授权）', type:'mysql', dbEngine:'MySQL',
    host:'hr-ro.internal:3306 / hr_payroll', roUser:'hr_reader',
    consistency:'snapshot', maintenance:false, concurrencyLimit:2, queueCount:0,
    allow:false, userBiz:false, grants:[],
    amountOpen:false, refundOpen:false, detailOpen:false, sampleOpen:false, summaryOutOpen:false,
    aiAllowed:false, salaryLocked:true,
    relStatus:'待确认', relBad:false, relVerified:false, customerRel:'无',
    fileVer:1, okVer:{}, addDelta:0, fault:'正常',
    tables:[
      { name:'员工薪酬', enName:'employee_payroll', desc:'内部敏感薪酬库 · 业务可见与允许 AI 使用均关闭',
        businessKey:{ cols:['employee_id'], source:'数据库声明', status:'已成立' },
        fields:[
          { name:'工号', enName:'employee_id', type:'INT', key:'PK', comment:'员工工号', open:false, aiOpen:false },
          { name:'实发工资', enName:'net_salary', type:'DECIMAL', key:'', comment:'敏感薪酬字段', open:false, aiOpen:false, locked:true }
        ]}
    ],
    adminMsgs:[{ role:'ai', text:'该数据源「业务可见」与「允许 AI 使用」均未开启，仅管理员可本地配置。' }]
  };

  /* 个人文件（J-20, J-24, J-28）：默认仅本人可见；表/字段/明细/本地少量采样直接可用；允许 AI 使用默认关闭！ */
  const srcPersonalLinxiaCsv = {
    id:'src_personal_linxia_csv', ownerId:'u_linxia', name:'12月华东门店营收.csv',
    type:'excel', fileFormat:'csv', host:'个人文件 · csv://store_revenue_dec.csv',
    sheets:['12月华东门店营收'], fileSize:'1.8 MB',
    consistency:'snapshot', maintenance:false, concurrencyLimit:4, queueCount:0,
    allow:true, userBiz:true, grants:[],
    amountOpen:true, refundOpen:false, detailOpen:true, sampleOpen:true, summaryOutOpen:false,
    aiAllowed:false, salaryLocked:false,
    relStatus:'已确认', relBad:false, relVerified:true, customerRel:'无',
    fileVer:1, okVer:{1:true}, addDelta:0, fault:'正常',
    csvMeta:{ encoding:'UTF-8', delimiter:',', dateOrder:'YYYY-MM-DD', hasHeader:true, rows:1260 },
    fileHistory:[
      { ver:1, name:'12月华东门店营收.csv', uploadedAt:'2026-12-26 14:20', rows:1260, format:'csv', status:'active', note:'UTF-8 · 逗号分隔 · 首行列名校验通过' }
    ],
    tables:[
      { name:'12月华东门店营收', enName:'store_revenue_dec', desc:'CSV 单表文件 · 本人直接可用，明细与本地采样默认开放，允许 AI 使用默认关闭',
        businessKey:{ cols:['order_id'], source:'系统推测', status:'已确认' },
        fields:[
          { name:'订单号', enName:'order_id', type:'VARCHAR', key:'', comment:'原始列名：订单号（保留前导零）', open:true, aiOpen:false },
          { name:'区域', enName:'region', type:'TEXT', key:'', comment:'销售大区', open:true, aiOpen:false },
          { name:'月份', enName:'order_month', type:'DATE', key:'', comment:'业务月份', open:true, aiOpen:false },
          { name:'金额', enName:'order_amount', type:'DECIMAL', key:'', comment:'实付金额（元，千分位已解析）', open:true, aiOpen:false, toggle:'amountOpen' }
        ]}
    ],
    sampleRows:[
      { order_id:'00010821', region:'甲区', order_month:'2026-12', order_amount:'¥100.00' },
      { order_id:'00010822', region:'乙区', order_month:'2026-12', order_amount:'¥50.00' },
      { order_id:'00010823', region:'甲区', order_month:'2026-12', order_amount:'¥260.50' },
      { order_id:'00010824', region:'乙区', order_month:'2026-12', order_amount:'¥188.00' },
      { order_id:'00010825', region:'甲区', order_month:'2026-12', order_amount:'¥92.00' }
    ],
    adminMsgs:[]
  };

  const srcPersonalLinxiaXls = {
    id:'src_personal_linxia_xls', ownerId:'u_linxia', name:'区域预算与返点_2026.xls',
    type:'excel', fileFormat:'xls', host:'个人文件 · xls://budget_rebate_2026.xls',
    sheets:['订单','退款'], fileSize:'3.2 MB',
    consistency:'snapshot', maintenance:false, concurrencyLimit:4, queueCount:0,
    allow:true, userBiz:true, grants:[],
    amountOpen:true, refundOpen:true, detailOpen:true, sampleOpen:true, summaryOutOpen:false,
    aiAllowed:false, salaryLocked:false,
    relStatus:'待确认', relBad:false, relVerified:false, customerRel:'无',
    fileVer:1, okVer:{}, addDelta:0, fault:'正常',
    fileHistory:[
      { ver:1, name:'区域预算与返点_2026.xls', uploadedAt:'2026-12-25 11:08', rows:980, format:'xls', status:'active', note:'旧版 .xls 直接解析为 Parquet，无需手工转换' }
    ],
    tables:[
      { name:'订单', enName:'orders', desc:'工作表「订单」· 个人 .xls 多表文件',
        businessKey:{ cols:['order_id'], source:'系统推测', status:'已确认' },
        fields:[
          { name:'订单号', enName:'order_id', type:'INT', key:'', comment:'原始表头：订单号', open:true, aiOpen:false },
          { name:'区域', enName:'region', type:'TEXT', key:'', comment:'原始表头：区域', open:true, aiOpen:false },
          { name:'月份', enName:'order_month', type:'DATE', key:'', comment:'原始表头：月份', open:true, aiOpen:false },
          { name:'金额', enName:'order_amount', type:'DECIMAL', key:'', comment:'原始表头：金额', open:true, aiOpen:false, toggle:'amountOpen' }
        ]},
      { name:'退款', enName:'refunds', desc:'工作表「退款」· 存在候选工作表关联，由文件所有者本人确认（J-20）',
        businessKey:{ cols:['order_id'], source:'系统推测', status:'待确认' },
        fields:[
          { name:'订单号', enName:'order_id', type:'INT', key:'', comment:'疑似关联 订单.订单号', open:true, aiOpen:false },
          { name:'退款额', enName:'refund_amount', type:'DECIMAL', key:'', comment:'返点与冲减金额（元）', open:true, aiOpen:false }
        ]}
    ],
    sampleRows:[
      { order_id:'B101', region:'甲区', order_month:'2026-12', order_amount:'¥100.00' },
      { order_id:'B102', region:'乙区', order_month:'2026-12', order_amount:'¥80.00' },
      { order_id:'B103', region:'甲区', order_month:'2026-12', order_amount:'¥120.00' }
    ],
    adminMsgs:[]
  };

  const srcPersonalZhouning = {
    id:'src_personal_zhouning_xlsx', ownerId:'u_zhouning', name:'周宁_华南客户跟进.xlsx',
    type:'excel', fileFormat:'xlsx', host:'个人文件 · xlsx://zhouning_south_crm.xlsx',
    sheets:['订单','退款'], fileSize:'2.4 MB',
    consistency:'snapshot', maintenance:false, concurrencyLimit:4, queueCount:0,
    allow:true, userBiz:true, grants:[],
    amountOpen:true, refundOpen:true, detailOpen:true, sampleOpen:true, summaryOutOpen:false,
    aiAllowed:true, salaryLocked:false,
    relStatus:'已确认', relBad:false, relVerified:true, customerRel:'无',
    fileVer:1, okVer:{1:true}, addDelta:0, fault:'正常',
    fileHistory:[
      { ver:1, name:'周宁_华南客户跟进.xlsx', uploadedAt:'2026-12-20 09:42', rows:640, format:'xlsx', status:'active' }
    ],
    tables: JSON.parse(JSON.stringify(srcExcel.tables)),
    sampleRows:[{ order_id:'S001', region:'甲区', order_month:'2026-12', order_amount:'¥120.00' }],
    adminMsgs:[]
  };

  const srcPersonalAdminCsv = {
    id:'src_personal_admin_csv', ownerId:'u_admin', name:'管理层复盘指标_私有.csv',
    type:'excel', fileFormat:'csv', host:'个人文件 · csv://admin_private_review.csv',
    sheets:['管理层复盘指标_私有'], fileSize:'640 KB',
    consistency:'snapshot', maintenance:false, concurrencyLimit:4, queueCount:0,
    allow:true, userBiz:true, grants:[],
    amountOpen:true, refundOpen:false, detailOpen:true, sampleOpen:true, summaryOutOpen:false,
    aiAllowed:false, salaryLocked:false,
    relStatus:'已确认', relBad:false, relVerified:true, customerRel:'无',
    fileVer:1, okVer:{1:true}, addDelta:0, fault:'正常',
    csvMeta:{ encoding:'UTF-8', delimiter:',', dateOrder:'YYYY-MM-DD', hasHeader:true, rows:320 },
    fileHistory:[
      { ver:1, name:'管理层复盘指标_私有.csv', uploadedAt:'2026-12-26 16:00', rows:320, format:'csv', status:'active' }
    ],
    tables: JSON.parse(JSON.stringify(srcPersonalLinxiaCsv.tables)).map(t => ({ ...t, name:'管理层复盘指标_私有', enName:'admin_private_review' })),
    sampleRows:[{ order_id:'M001', region:'甲区', order_month:'2026-12', order_amount:'¥580.00' }],
    adminMsgs:[]
  };

  const defaultPages = [
    { id:'pg_main', name:'销售经营总览', tiles: createDefaultTiles('区域实收销售额经营总览', 0, '柱状图', true) },
    { id:'pg_sub', name:'区域对比与独立筛选', tiles: [
      { id:'t_s1', kind:'heading', type:'标题', title:'区域维度专项对比', subtitle:'独立页面筛选示例 · 点击任意组件在右侧展开属性配置', tone:'default', density:'normal', span:12 },
      { id:'t_s2', kind:'segment_filter', type:'分段切换', title:'快速切换区域', scope:'page', filterField:'区域', tone:'default', density:'normal', span:6 },
      { id:'t_s3', kind:'search_box', type:'搜索框', title:'订单号 / 区域搜索', scope:'page', filterField:'订单号', tone:'default', density:'normal', span:6 },
      { id:'t_s4', kind:'chart', type:'横条图', title:'各区实收横条对比', chartType:'横条图', table:'订单', dim:'区域', metricField:'金额', agg:'计划指标', accentColor:'var(--c1)', tone:'default', density:'normal', crossFilter:true, showValues:true, listenFilters:['t_s2','t_s3'], span:12 }
    ]}
  ];

  const v1Plan = {
    version:1, boardId:'b_sales_demo', sourceId:'src_mysql_sales', fileVer:1,
    qIndex:0, time:'本月', metric:'实收', layout:'柱状图', detail:true,
    title:'区域实收销售额经营总览', auditSample:false,
    savedAt:'2026-12-27 16:45:12', dataDetached:false,
    themeLock:{ accent:'violet', mode:'light' },
    pages: JSON.parse(JSON.stringify(defaultPages))
  };

  const board1 = {
    id:'b_sales_demo', ownerId:'u_linxia', name:'区域实收销售额经营总览', sourceId:'src_mysql_sales', fileVer:1,
    step:'保存', metric:'实收', layout:'柱状图', detail:true, title:'区域实收销售额经营总览',
    auditSample:false, dirty:false, selectedTileId:null, archived:false, archivedAt:null,
    fileBindingState:'current', heldReason:'', componentFaults:{},
    pages: JSON.parse(JSON.stringify(defaultPages)),
    activePageId:'pg_main',
    list:[
      { qIndex:0, time:'本月', label:'销售额', use:true, doneVer:1, explicitMetric:'实收' },
      { qIndex:1, time:'本月', label:'退款率', use:false, doneVer:null, explicitMetric:'' },
      { qIndex:2, time:'本月', label:'订单数', use:false, doneVer:null, explicitMetric:'' }
    ],
    messages:[
      { role:'user', text:'本月各区域销售额、退款率和订单数分别是多少？先只看实收销售额，另外两个后面再说' },
      { role:'ai', text:'收到，已先为你处理「本月 · 销售额」（实收口径，扣除每单退款），其余 2 项（本月退款率、本月订单数）已由系统内部保留待续。关联前独立基准核对通过（甲区 ¥100、乙区 ¥50，合计 ¥150），并已保存私有版本 V1。点击画布任意组件即可在右侧展开属性面板调整绑定、样式与联动。', card:'verify_ok', diffChips:['主标题','组合筛选栏','指标卡 × 3','区域对比图','明细表'] }
    ],
    versions:[v1Plan]
  };

  const board2 = {
    id:'b_excel_wait', ownerId:'u_linxia', name:'Q4 台账实收与退单排查', sourceId:'src_excel_ledger', fileVer:1,
    step:'等待', metric:'实收', layout:'横条图', detail:true, title:'Q4 台账实收与退单排查',
    auditSample:false, dirty:true, selectedTileId:null, archived:false, archivedAt:null,
    fileBindingState:'current', heldReason:'', componentFaults:{},
    pages:[{ id:'pg_w1', name:'分析主视图', tiles: createDefaultTiles('Q4 台账实收与退单排查', 0, '横条图', true) }],
    activePageId:'pg_w1',
    escalationId:'REQ-0501',
    list:[
      { qIndex:0, time:'本月', label:'销售额', use:true, doneVer:null, explicitMetric:'实收' },
      { qIndex:4, time:'上上月', label:'退款订单数', use:true, doneVer:null, explicitMetric:'' }
    ],
    messages:[
      { role:'user', text:'帮我看下销售台账本月各区实收销售额，以及上上月退款订单数' },
      { role:'ai', text:'已全部接收并保留各自时间范围（本月 · 实收销售额、上上月 · 退款订单数）。计算实收与退单需要关联工作表「订单」与「退款」，但该关系尚待管理员确认，当前任务已暂停并保留草稿。', card:'wait_escalation' }
    ],
    versions:[]
  };

  const boardArchived = {
    id:'b_linxia_archived', ownerId:'u_linxia', name:'2026 Q3 渠道实收复盘', sourceId:'src_personal_linxia_csv', fileVer:1,
    step:'保存', metric:'实收', layout:'柱状图', detail:false, title:'2026 Q3 渠道实收复盘',
    auditSample:false, dirty:false, selectedTileId:null, archived:true, archivedAt:'2026-12-25 19:20',
    fileBindingState:'current', heldReason:'', componentFaults:{},
    pages:[{ id:'pg_arc1', name:'Q3 复盘', tiles: createDefaultTiles('2026 Q3 渠道实收复盘', 0, '柱状图', false) }],
    activePageId:'pg_arc1',
    list:[{ qIndex:0, time:'上上月', label:'销售额', use:true, doneVer:1, explicitMetric:'实收' }],
    messages:[{ role:'user', text:'汇总 12月华东门店营收.csv 的各区实收金额' }, { role:'ai', text:'已完成核对并保存 V1。' }],
    versions:[{
      version:1, boardId:'b_linxia_archived', sourceId:'src_personal_linxia_csv', fileVer:1,
      qIndex:0, time:'本月', metric:'实收', layout:'柱状图', detail:false,
      title:'2026 Q3 渠道实收复盘', auditSample:false, savedAt:'2026-12-24 18:10:00', dataDetached:false,
      themeLock:{ accent:'violet', mode:'light' },
      pages:[{ id:'pg_arc1', name:'Q3 复盘', tiles: createDefaultTiles('2026 Q3 渠道实收复盘', 0, '柱状图', false) }]
    }]
  };

  const boardZhouning = {
    id:'b_zhouning_active', ownerId:'u_zhouning', name:'华南大区客户实收追踪', sourceId:'src_personal_zhouning_xlsx', fileVer:1,
    step:'保存', metric:'实收', layout:'柱状图', detail:false, title:'华南大区客户实收追踪',
    auditSample:false, dirty:false, selectedTileId:null, archived:false, archivedAt:null,
    fileBindingState:'current', heldReason:'', componentFaults:{},
    pages:[{ id:'pg_zn1', name:'华南追踪', tiles: createDefaultTiles('华南大区客户实收追踪', 0, '柱状图', false) }],
    activePageId:'pg_zn1',
    list:[{ qIndex:0, time:'本月', label:'销售额', use:true, doneVer:1, explicitMetric:'实收' }],
    messages:[{ role:'user', text:'统计周宁华南客户跟进表的本月实收金额' }, { role:'ai', text:'独立核对通过，已保存 V1。' }],
    versions:[{
      version:1, boardId:'b_zhouning_active', sourceId:'src_personal_zhouning_xlsx', fileVer:1,
      qIndex:0, time:'本月', metric:'实收', layout:'柱状图', detail:false,
      title:'华南大区客户实收追踪', auditSample:false, savedAt:'2026-12-21 15:30:00', dataDetached:false,
      themeLock:{ accent:'blue', mode:'light' },
      pages:[{ id:'pg_zn1', name:'华南追踪', tiles: createDefaultTiles('华南大区客户实收追踪', 0, '柱状图', false) }]
    }]
  };

  const share1 = {
    id:'sh_v1_summary', boardId:'b_sales_demo', sourceId:'src_mysql_sales',
    version:1, area:'全部', detail:false, pw:DEFAULT_SHARE_PW, pwShownOnce:true,
    expiry:now + 7*86400000, revoked:false, permanentEnded:false, endedReason:'',
    visitorFailCount:0, visitorLockedUntil:0,
    themeLock:{ accent:'violet', mode:'dark' },
    createdAt:'2026-12-27 16:48'
  };
  const shareArchived = {
    id:'sh_arc_ended', boardId:'b_linxia_archived', sourceId:'src_personal_linxia_csv',
    version:1, area:'全部', detail:false, pw:'', pwShownOnce:true,
    expiry:now + 3*86400000, revoked:false, permanentEnded:true, endedReason:'archived',
    visitorFailCount:0, visitorLockedUntil:0,
    themeLock:{ accent:'violet', mode:'light' },
    createdAt:'2026-12-24 18:15'
  };
  const shareZhouning = {
    id:'sh_zhouning_v1', boardId:'b_zhouning_active', sourceId:'src_personal_zhouning_xlsx',
    version:1, area:'全部', detail:false, pw:'South2026', pwShownOnce:true,
    expiry:now + 14*86400000, revoked:false, permanentEnded:false, endedReason:'',
    visitorFailCount:0, visitorLockedUntil:0,
    themeLock:{ accent:'blue', mode:'light' },
    createdAt:'2026-12-22 10:00'
  };

  return {
    users:[
      { ...ADMIN_USER },
      { ...DEMO_USER },
      { id:'u_chenmo', name:'陈默', account:'chenmo', role:'biz', status:'active', createdAt:'2026-12-12' },
      { id:'u_zhouning', name:'周宁', account:'zhouning', role:'biz', status:'disabled', disabledAt:'2026-12-26 18:30', createdAt:'2026-12-08' },
      { id:'u_linrui', name:'林睿', account:'linrui', role:'admin', status:'active', createdAt:'2026-12-05' }
    ],
    userId:DEMO_USER.id,
    role:'biz',
    accent:'violet',
    mode:'light',
    aiEnabled:true,
    schemaState:'配置有效',
    sources:[srcDb, srcExcel, srcDoris, srcHrInternal, srcPersonalLinxiaCsv, srcPersonalLinxiaXls, srcPersonalZhouning, srcPersonalAdminCsv],
    boards:[board1, board2, boardArchived, boardZhouning],
    shares:[share1, shareArchived, shareZhouning],
    aiProviders: createInitialAiProviders(),
    defaultModelRef:{ providerId:'prov_openai', modelId:'gpt-5.2' },
    execLogs:[
      { time:'16:48:10', actor:'林夏（本人）', uid:'u_linxia', ver:'V1', source:'销售中心主库 · MySQL 只读', params:'本月 · 全部区域 · 汇总', value:'¥150', check:'独立核对通过', aiCalls:0 },
      { time:'16:45:12', actor:'林夏（创作核对）', uid:'u_linxia', ver:'V1', source:'销售中心主库 · MySQL 只读', params:'本月 · 全部区域 · 实收口径', value:'¥150', check:'独立核对通过', aiCalls:1 }
    ],
    auditRecords:[
      { id:'AUD-2601', time:'2026-12-26 18:30', actor:'管理员 (admin)', action:'停用账号', target:'周宁 (zhouning)', result:'成功', detail:'仅阻止登录，名下 1 条有效分享保持可用；待安排一键资产交接' },
      { id:'AUD-2602', time:'2026-12-25 19:20', actor:'林夏 (linxia)', action:'归档看板', target:'2026 Q3 渠道实收复盘', result:'成功', detail:'看板已归档保留，1 条关联分享链接已立即永久失效' }
    ]
  };
}

function createInitialAiProviders() {
  return [
    {
      id:'prov_openai', name:'OpenAI', protocol:'OpenAI Compatible',
      baseUrl:'https://api.openai.com/v1', apiKey:'sk-proj-9f4a8c10e7b29a2f',
      enabled:true, reasoningEffort:'medium', fetchedOnce:false,
      lastTest:{ modelId:'gpt-5.2', time:'17:52:10', latencyMs:218, chat:'pass', tools:'pass', structured:'pass', note:'三项核心能力全部通过，可用于平台默认助手' },
      remoteCatalog:[
        { id:'gpt-5.2-pro', label:'GPT-5.2 Pro', contextWindow:256000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true } },
        { id:'gpt-4.1', label:'GPT-4.1', contextWindow:128000, reasoningLevels:[], cap:{ chat:true, tools:true, structured:true } }
      ],
      models:[
        { id:'gpt-5.2', label:'GPT-5.2', enabled:true, reasoningEffort:'high', contextWindow:128000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true }, test:{ time:'17:52:10', latencyMs:218, chat:'pass', tools:'pass', structured:'pass' } },
        { id:'gpt-5-mini', label:'GPT-5 Mini', enabled:true, reasoningEffort:'medium', contextWindow:128000, reasoningLevels:['low','medium','high'], cap:{ chat:true, tools:true, structured:true }, test:{ time:'17:50:04', latencyMs:142, chat:'pass', tools:'pass', structured:'pass' } },
        { id:'o3-mini', label:'o3-mini', enabled:false, reasoningEffort:'high', contextWindow:128000, reasoningLevels:['low','medium','high'], cap:{ chat:true, tools:true, structured:false }, test:null }
      ]
    },
    {
      id:'prov_anthropic', name:'Anthropic', protocol:'Anthropic Messages',
      baseUrl:'https://api.anthropic.com/v1', apiKey:'sk-ant-api03-82df1a4c1e',
      enabled:true, reasoningEffort:'medium', fetchedOnce:false,
      lastTest:{ modelId:'claude-sonnet-4-6', time:'17:46:33', latencyMs:264, chat:'pass', tools:'pass', structured:'pass', note:'对话、工具调用与结构化输出均已通过' },
      remoteCatalog:[
        { id:'claude-opus-4-6', label:'Claude Opus 4.6', contextWindow:200000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true } }
      ],
      models:[
        { id:'claude-sonnet-4-6', label:'Claude Sonnet 4.6', enabled:true, reasoningEffort:'inherit', contextWindow:200000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true }, test:{ time:'17:46:33', latencyMs:264, chat:'pass', tools:'pass', structured:'pass' } },
        { id:'claude-haiku-4-5', label:'Claude Haiku 4.5', enabled:true, reasoningEffort:'off', contextWindow:200000, reasoningLevels:[], cap:{ chat:true, tools:true, structured:true }, test:null }
      ]
    },
    {
      id:'prov_deepseek', name:'DeepSeek', protocol:'OpenAI Compatible',
      baseUrl:'https://api.deepseek.com/v1', apiKey:'sk-ds-6c91ab087b3d',
      enabled:true, reasoningEffort:'medium', fetchedOnce:false,
      lastTest:{ modelId:'deepseek-reasoner', time:'17:40:12', latencyMs:412, chat:'pass', tools:'fail', structured:'fail', note:'该推理模型对话连通，但工具调用与结构化输出未通过校验' },
      remoteCatalog:[
        { id:'deepseek-v3.2', label:'DeepSeek V3.2', contextWindow:128000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true } }
      ],
      models:[
        { id:'deepseek-chat', label:'DeepSeek Chat', enabled:true, reasoningEffort:'off', contextWindow:64000, reasoningLevels:[], cap:{ chat:true, tools:true, structured:true }, test:{ time:'17:38:05', latencyMs:188, chat:'pass', tools:'pass', structured:'pass' } },
        { id:'deepseek-reasoner', label:'DeepSeek Reasoner', enabled:true, reasoningEffort:'high', contextWindow:64000, reasoningLevels:['medium','high'], cap:{ chat:true, tools:false, structured:false }, test:{ time:'17:40:12', latencyMs:412, chat:'pass', tools:'fail', structured:'fail' } }
      ]
    },
    {
      id:'prov_custom', name:'企业私有兼容网关', protocol:'OpenAI Compatible',
      baseUrl:'https://llm.internal.demo/v1', apiKey:'',
      enabled:false, reasoningEffort:'low', fetchedOnce:false,
      lastTest:null,
      remoteCatalog:[
        { id:'qwen3-72b-instruct', label:'Qwen3 72B Instruct', contextWindow:64000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true } },
        { id:'llama-3.3-70b', label:'Llama 3.3 70B', contextWindow:64000, reasoningLevels:[], cap:{ chat:true, tools:true, structured:false } }
      ],
      models:[
        { id:'qwen3-32b-instruct', label:'Qwen3 32B Instruct', enabled:false, reasoningEffort:'inherit', contextWindow:32000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true }, test:null }
      ]
    }
  ];
}

function createInitialUI() {
  return {
    screen:'landing',
    selectedSourceId:'src_mysql_sales',
    landingSourceId:null,
    landingSending:false,
    landingSendErr:'',
    activeBoardId:'b_sales_demo',
    activeSaved:{ boardId:'b_sales_demo', ver:1 },
    savedPageIdx:0,
    activeShareId:null,
    guestPass:'', guestErr:'', guestPassed:false,
    globalFilter:{ area:'全部', month:'全部', orderId:'全部', search:'' },
    pageFilters:{},
    savedArea:'全部', savedMonth:'全部', savedOrderId:'全部', savedSearch:'', savedDrill:'',
    railTab:'chat',
    sideCollapsed:false,
    previewMode:false,
    mobilePropOpen:false,
    boardSearch:'',
    boardTab:'active',
    shareTab:'all',
    multiQExpanded:false,
    landingDraft:'',
    landingFocusHint:false,
    chatDraft:'',
    adminChatDraft:'',
    popover:null,
    modal:null,
    modalData:null,
    loggedOut:false,
    defTab:'plan',
    draggingNewType:null,
    draggingTileId:null,
    dragOverTileId:null,
    dragOverCanvas:false,
    propErr:'',
    renamingBoardId:null,
    renamingPageId:null,
    configDraft:null,
    configTab:'structure',
    configRelScope:'single',
    configTableIdx:0,
    configFieldIdx:0,
    configEdgeIdx:0,
    configOpenTables:new Set([0,1]),
    configQuery:'',
    erZoom:100,
    catalogViewTab:'schema',
    catalogOpenTables:new Set([0]),
    catalogTreeQuery:'',
    adminSourcesTab:'platform',
    adminUsersTab:'list',
    adminUserSearch:'',
    adminUserStatusFilter:'all',
    selectedPersonalFileId:null,
    personalFileTab:'schema',
    connectType:'database',
    connectReplaceSourceId:null,
    connectTestState:null,
    connectErr:'',
    connectForm:{ dbEngine:'', name:'', host:'', port:'', db:'', user:'', password:'' },
    connectExcelUpload:null,
    selectedProviderId:'prov_openai',
    aiKeyEditing:false,
    aiKeyNewDraft:'',
    aiModelSearch:'',
    aiAddProviderMode:'preset',
    aiSelectedPresetId:'openrouter',
    aiNewProvider:{ name:'OpenRouter', protocol:'OpenAI Compatible', baseUrl:'https://openrouter.ai/api/v1', apiKey:'', reasoningEffort:'medium' },
    aiNewModelId:'',
    justCreatedShare:null,
    forbiddenReason:'',
    undoStack:[], redoStack:[]
  };
}


const DEFAULT_TABLE_EN = {
  '订单':'orders', '退款':'refunds', '客户档案':'customers', '门店目录':'stores',
  '员工薪酬':'employee_payroll', '订单汇总':'dwd_orders',
  '12月华东门店营收':'store_revenue_dec', '管理层复盘指标_私有':'admin_private_review'
};
const DEFAULT_FIELD_EN = {
  '订单号':'order_id', '区域':'region', '月份':'order_month', '金额':'order_amount',
  '实付金额':'paid_amount', '客户编号':'customer_id', '销售员工资':'sales_salary',
  '退款编号':'refund_id', '退款额':'refund_amount', '退款时间':'refunded_at',
  '退款原因':'refund_reason', '客户名称':'customer_name', '客户分层':'customer_tier',
  '门店编号':'store_id', '门店名称':'store_name', '所在城市':'city',
  '工号':'employee_id', '实发工资':'net_salary'
};

const DB_ENGINES = [
  { id:'MySQL', port:'3306', consistency:'snapshot' },
  { id:'PostgreSQL', port:'5432', consistency:'snapshot' },
  { id:'SQL Server', port:'1433', consistency:'live' },
  { id:'Doris', port:'9030', consistency:'live' }
];

const EFFORT_OPTIONS = [
  { id:'off', label:'关闭' },
  { id:'low', label:'低' },
  { id:'medium', label:'中' },
  { id:'high', label:'高' }
];

const PRESET_PROVIDERS = [
  { id:'openai', name:'OpenAI', protocol:'OpenAI Compatible', baseUrl:'https://api.openai.com/v1', desc:'GPT-5 / o3 系列官方接口',
    remoteCatalog:[{ id:'gpt-5.2', label:'GPT-5.2', contextWindow:128000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true } }, { id:'gpt-5-mini', label:'GPT-5 Mini', contextWindow:128000, reasoningLevels:['low','medium','high'], cap:{ chat:true, tools:true, structured:true } }] },
  { id:'anthropic', name:'Anthropic', protocol:'Anthropic Messages', baseUrl:'https://api.anthropic.com/v1', desc:'Claude 4.6 Sonnet / Opus / Haiku',
    remoteCatalog:[{ id:'claude-sonnet-4-6', label:'Claude Sonnet 4.6', contextWindow:200000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true } }, { id:'claude-haiku-4-5', label:'Claude Haiku 4.5', contextWindow:200000, reasoningLevels:[], cap:{ chat:true, tools:true, structured:true } }] },
  { id:'deepseek', name:'DeepSeek', protocol:'OpenAI Compatible', baseUrl:'https://api.deepseek.com/v1', desc:'DeepSeek Chat / Reasoner',
    remoteCatalog:[{ id:'deepseek-chat', label:'DeepSeek Chat', contextWindow:64000, reasoningLevels:[], cap:{ chat:true, tools:true, structured:true } }, { id:'deepseek-reasoner', label:'DeepSeek Reasoner', contextWindow:64000, reasoningLevels:['medium','high'], cap:{ chat:true, tools:false, structured:false } }] },
  { id:'gemini', name:'Google Gemini', protocol:'Gemini API', baseUrl:'https://generativelanguage.googleapis.com/v1beta/openai', desc:'Gemini 2.5 Pro / Flash',
    remoteCatalog:[{ id:'gemini-2.5-pro', label:'Gemini 2.5 Pro', contextWindow:1000000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true } }, { id:'gemini-2.5-flash', label:'Gemini 2.5 Flash', contextWindow:1000000, reasoningLevels:['off','low','medium'], cap:{ chat:true, tools:true, structured:true } }] },
  { id:'dashscope', name:'阿里云百炼 (DashScope)', protocol:'OpenAI Compatible', baseUrl:'https://dashscope.aliyuncs.com/compatible-mode/v1', desc:'通义千问 Qwen3 兼容接口',
    remoteCatalog:[{ id:'qwen3-max', label:'Qwen3 Max', contextWindow:128000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true } }, { id:'qwen3-plus', label:'Qwen3 Plus', contextWindow:128000, reasoningLevels:['off','low','medium'], cap:{ chat:true, tools:true, structured:true } }] },
  { id:'openrouter', name:'OpenRouter', protocol:'OpenAI Compatible', baseUrl:'https://openrouter.ai/api/v1', desc:'统一聚合多服务商模型路由',
    remoteCatalog:[{ id:'openai/gpt-5.2', label:'OpenAI GPT-5.2', contextWindow:128000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true } }, { id:'anthropic/claude-sonnet-4.6', label:'Claude Sonnet 4.6', contextWindow:200000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true } }] },
  { id:'siliconflow', name:'硅基流动 (SiliconFlow)', protocol:'OpenAI Compatible', baseUrl:'https://api.siliconflow.cn/v1', desc:'高速开源模型托管服务',
    remoteCatalog:[{ id:'deepseek-ai/DeepSeek-V3', label:'DeepSeek-V3', contextWindow:64000, reasoningLevels:[], cap:{ chat:true, tools:true, structured:true } }, { id:'Qwen/Qwen3-72B', label:'Qwen3-72B', contextWindow:64000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true } }] },
  { id:'volcengine', name:'火山引擎方舟 (Ark)', protocol:'OpenAI Compatible', baseUrl:'https://ark.cn-beijing.volces.com/api/v3', desc:'豆包 / 企业专属推理接入点',
    remoteCatalog:[{ id:'doubao-1.5-pro-256k', label:'Doubao 1.5 Pro', contextWindow:256000, reasoningLevels:['off','low','medium','high'], cap:{ chat:true, tools:true, structured:true } }] }
];
