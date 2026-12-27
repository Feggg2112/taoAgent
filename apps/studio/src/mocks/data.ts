/**
 * 模拟服务的内存数据集与可变状态。
 * 浏览器演示模式与 Vitest 单测共用这一份基线，测试间通过 `resetMockState()` 彻底复原。
 */
import type { ServerErrorCode } from '@/api/problem'
import type { components } from '@/api/schema'

type Schemas = components['schemas']

/** 模拟账号记录，比接口返回的 `SessionUser` 多出密码与启停状态。 */
export interface MockAccount {
  /** 账号编号，`us_` 开头。 */
  id: string
  /** 唯一账号名，统一存小写。 */
  login_name: string
  /** 姓名。 */
  display_name: string
  /** 角色。 */
  role: 'admin' | 'member'
  /** 是否启用。 */
  is_active: boolean
  /** 注册方式。 */
  registered_via: 'self' | 'admin'
  /** 模拟明文密码（仅存在于模拟层，真实后端只存摘要）。 */
  password: string
  /** 创建时间。 */
  created_at: string
}

/** 模拟平台数据源记录。 */
export interface MockPlatformSource {
  /** 列表与详情公共结构。 */
  detail: Schemas['AdminSourceDetail']
  /** 乐观锁修订号。 */
  revision: number
  /** 管理端表与字段配置。 */
  tables: Schemas['AdminTableDetail'][]
  /** 管理端表间关系。 */
  relations: Schemas['RelationDetail'][]
  /** 已授权账号编号集合。 */
  grantedUserIds: string[]
}

/** 模拟个人文件数据源记录。 */
export interface MockPersonalSource {
  /** 所有者账号编号。 */
  ownerId: string
  /** 业务员个人文件列表项。 */
  item: Schemas['MySourceItem']
  /** 管理员可见的元数据项（不含 AI 开关、结构与内容）。 */
  adminMeta: Schemas['PersonalFileItem']
}

/** 模拟看板记录。 */
export interface MockBoard {
  /** 所有者账号编号。 */
  ownerId: string
  /** 看板详情。 */
  detail: Schemas['BoardDetail']
  /** 是否持有数据绑定。 */
  dataHeld: boolean
  /** 草稿内容。 */
  draft: Schemas['DraftDetail']
  /** 已保存版本列表（新版本在前）。 */
  versions: Schemas['VersionDetail'][]
  /** 执行记录列表。 */
  executions: Schemas['ExecutionDetail'][]
}

/** 模拟分享记录。 */
export interface MockShare {
  /** 所有者账号编号。 */
  ownerId: string
  /** 分享列表项。 */
  item: Schemas['ShareItem']
  /** 访问密钥。 */
  secret: string
  /** 可选访问密码。 */
  password: string | null
  /** 分享锁定主题。 */
  theme: Schemas['ShareTheme']
  /** 展示用口径说明。 */
  calibers: Schemas['ShareCaliber'][]
}

/** 限速窗口计数。 */
export interface RateCounter {
  /** 当前窗口内已累计次数。 */
  hits: number
  /** 窗口重置时间戳（毫秒）。 */
  resetAt: number
}

/** 可以按功能域注入模拟错误的键名。 */
export type MockErrorScope =
  | 'session'
  | 'systemStatus'
  | 'sources'
  | 'catalog'
  | 'boards'
  | 'draft'
  | 'versions'
  | 'query'
  | 'shares'
  | 'models'
  | 'adminUsers'
  | 'auditLogs'

/** 错误注入配置：支持直接给错误代码或补充说明与等待秒数。 */
export type MockErrorOverride =
  | ServerErrorCode
  | {
      /** 错误代码。 */
      code: ServerErrorCode
      /** 可选用户提示。 */
      detail?: string
      /** 可选 `Retry-After` 秒数。 */
      retryAfter?: number
      /** 可选补充字段。 */
      details?: Record<string, unknown>
    }

/** 模拟服务运行期全部状态。 */
export interface MockState {
  /** 当前登录账号编号，未登录时为 `null`。 */
  currentUserId: string | null
  /** 当前有效的 CSRF 令牌。 */
  csrfToken: string
  /** 令牌递增序号，确保每次登录/注册/退出都轮换令牌。 */
  csrfSeq: number
  /** 新增实体的递增序号。 */
  entitySeq: number
  /** 账号列表。 */
  accounts: MockAccount[]
  /** 登录失败限速表，键为小写账号名。 */
  loginFailures: Map<string, RateCounter>
  /** 注册频率计数。 */
  registerCounter: RateCounter | null
  /** 分享访客输错密码计数。 */
  sharePasswordFailures: Map<string, RateCounter>
  /** 已通过密码校验的分享编号集合。 */
  unlockedShares: Set<string>
  /** 系统状态（Worker 与默认模型）。 */
  systemStatus: Schemas['SystemStatus']
  /** 平台数据源。 */
  platformSources: MockPlatformSource[]
  /** 个人文件来源。 */
  personalSources: MockPersonalSource[]
  /** 管理员待办列表。 */
  adminRequests: Schemas['AdminRequestItem'][]
  /** 看板与草稿、版本、执行记录。 */
  boards: MockBoard[]
  /** 分享链接。 */
  shares: MockShare[]
  /** 模型供应商与模型配置。 */
  modelProviders: Schemas['ModelProviderDetail'][]
  /** 治理审计日志（新的在前）。 */
  auditLogs: Schemas['AuditLogItem'][]
  /** 按功能域注入的错误响应，方便调试和单测触发异常态。 */
  errorOverrides: Partial<Record<MockErrorScope, MockErrorOverride>>
}

/** 模拟账号默认口令，满足至少 8 位且同时含字母和数字。 */
export const MOCK_PASSWORD = 'demo1234'

/** 与后端 `tao/common/passwords.py` 一致的常见弱密码黑名单。 */
export const WEAK_PASSWORDS = new Set([
  'password',
  'password1',
  'passw0rd',
  'p@ssw0rd',
  '12345678',
  '123456789',
  '1234567890',
  '11111111',
  '00000000',
  '88888888',
  'qwertyui',
  'qwerty123',
  'qwer1234',
  '1qaz2wsx',
  'abc12345',
  'abcd1234',
  'a1234567',
  'a12345678',
  'aa123456',
  'admin123',
  'admin1234',
  'administrator',
  'iloveyou',
  'letmein1',
  'welcome1',
  'woaini1314',
  'zxcvbnm1',
  'test1234',
  'changeme',
])

const BASE_TIME = '2026-12-27T10:00:00+08:00'

function buildSamplePageDoc(): Schemas['PageDoc'] {
  return {
    schema: 'tao.page/1.0',
    pages: [
      {
        id: 'pg_overview',
        title: '区域销售总览',
        widgets: [
          {
            id: 'wg_kpi_net',
            v: 1,
            type: 'kpi',
            span: 4,
            binding: { plan_id: 'pl_region_sales', rows: 'total', value: 'ou_net_amount' },
            props: {
              title: 'Q4 净实付总额',
              prefix: '¥',
            },
          },
          {
            id: 'wg_bar_region',
            v: 1,
            type: 'chart',
            span: 8,
            binding: {
              plan_id: 'pl_region_sales',
              rows: 'groups',
              category: 'ou_region',
              values: ['ou_net_amount'],
            },
            props: {
              title: '各区域净实付分布',
              variant: 'column',
              show_values: true,
            },
          },
        ],
      },
    ],
  }
}

function buildSampleAnalysis(): Schemas['Analysis'] {
  return {
    schema: 'tao.analysis/1.0',
    timezone: 'Asia/Shanghai',
    calibers: [
      {
        id: 'cb_net_amount',
        term: '净实付金额',
        statement: '按已支付订单实付金额减去已确认退款金额汇总',
        inputs: [
          { id: 'in_paid', meaning: '订单实付金额' },
          { id: 'in_refund', meaning: '订单退款金额', when_missing: '0' },
        ],
        value: {
          op: 'sub',
          args: [{ input: 'in_paid' }, { input: 'in_refund' }],
        },
        aggregate: 'sum',
        confirmed: {
          confirmation_id: 'cc_net_amount_1',
          basis: { in_paid: 'orders.paid_amount', in_refund: 'refunds.refund_amount' },
        },
      },
    ],
    plans: [],
  }
}

function buildSampleInteraction(): Schemas['Interaction'] {
  return {
    schema: 'tao.interaction/1.0',
    variables: [],
    rules: [],
  }
}

function createInitialState(): MockState {
  const accounts: MockAccount[] = [
    {
      id: 'us_linxia',
      login_name: 'linxia',
      display_name: '林夏',
      role: 'member',
      is_active: true,
      registered_via: 'self',
      password: MOCK_PASSWORD,
      created_at: '2026-12-10T09:15:00+08:00',
    },
    {
      id: 'us_admin',
      login_name: 'admin',
      display_name: '系统管理员',
      role: 'admin',
      is_active: true,
      registered_via: 'admin',
      password: MOCK_PASSWORD,
      created_at: '2026-12-01T08:00:00+08:00',
    },
    {
      id: 'us_zhouning',
      login_name: 'zhouning',
      display_name: '周宁',
      role: 'member',
      is_active: false,
      registered_via: 'admin',
      password: MOCK_PASSWORD,
      created_at: '2026-12-05T14:20:00+08:00',
    },
    {
      id: 'us_zhaoming',
      login_name: 'zhaoming',
      display_name: '赵明',
      role: 'member',
      is_active: true,
      registered_via: 'self',
      password: MOCK_PASSWORD,
      created_at: '2026-12-20T16:30:00+08:00',
    },
  ]

  const salesTables: Schemas['AdminTableDetail'][] = [
    {
      id: 'tb_orders',
      name: '订单表',
      physical_schema: 'public',
      physical_name: 'orders',
      comment: '销售主订单',
      row_meaning: '每行一笔订单',
      is_open: true,
      allow_detail: true,
      allow_sampling: true,
      ai_visible: true,
      ready: true,
      is_missing: false,
      fields: [
        {
          id: 'fd_order_id',
          name: '订单号',
          physical_name: 'order_id',
          type: 'text',
          physical_type: 'varchar(32)',
          nullable: false,
          key: 'primary',
          comment: '唯一订单编号',
          is_open: true,
          ai_visible: true,
          time_basis: null,
          unit_code: null,
          unit_exponent: null,
          is_missing: false,
        },
        {
          id: 'fd_order_region',
          name: '销售大区',
          physical_name: 'region',
          type: 'text',
          physical_type: 'varchar(32)',
          nullable: false,
          key: null,
          comment: '华东/华南/华北/西南',
          is_open: true,
          ai_visible: true,
          time_basis: null,
          unit_code: null,
          unit_exponent: null,
          is_missing: false,
        },
        {
          id: 'fd_order_paid',
          name: '实付金额',
          physical_name: 'paid_amount',
          type: 'decimal',
          physical_type: 'numeric(14,2)',
          nullable: false,
          key: null,
          comment: '单位元',
          is_open: true,
          ai_visible: true,
          time_basis: null,
          unit_code: 'CNY',
          unit_exponent: 0,
          is_missing: false,
        },
        {
          id: 'fd_order_at',
          name: '下单时间',
          physical_name: 'ordered_at',
          type: 'datetime',
          physical_type: 'timestamptz',
          nullable: false,
          key: null,
          comment: null,
          is_open: true,
          ai_visible: true,
          time_basis: 'business',
          unit_code: null,
          unit_exponent: null,
          is_missing: false,
        },
      ],
    },
    {
      id: 'tb_refunds',
      name: '退款表',
      physical_schema: 'public',
      physical_name: 'refunds',
      comment: '订单退款记录',
      row_meaning: '每行一笔退款单',
      is_open: true,
      allow_detail: false,
      allow_sampling: true,
      ai_visible: true,
      ready: true,
      is_missing: false,
      fields: [
        {
          id: 'fd_refund_id',
          name: '退款单号',
          physical_name: 'refund_id',
          type: 'text',
          physical_type: 'varchar(32)',
          nullable: false,
          key: 'primary',
          comment: null,
          is_open: true,
          ai_visible: true,
          time_basis: null,
          unit_code: null,
          unit_exponent: null,
          is_missing: false,
        },
        {
          id: 'fd_refund_order_id',
          name: '原订单号',
          physical_name: 'order_id',
          type: 'text',
          physical_type: 'varchar(32)',
          nullable: false,
          key: 'foreign',
          comment: null,
          is_open: true,
          ai_visible: true,
          time_basis: null,
          unit_code: null,
          unit_exponent: null,
          is_missing: false,
        },
        {
          id: 'fd_refund_amount',
          name: '退款金额',
          physical_name: 'refund_amount',
          type: 'decimal',
          physical_type: 'numeric(14,2)',
          nullable: false,
          key: null,
          comment: null,
          is_open: true,
          ai_visible: true,
          time_basis: null,
          unit_code: 'CNY',
          unit_exponent: 0,
          is_missing: false,
        },
      ],
    },
  ]

  const salesRelations: Schemas['RelationDetail'][] = [
    {
      id: 'rl_refund_order',
      from_table: 'tb_refunds',
      to_table: 'tb_orders',
      cardinality: 'many_to_one',
      origin: 'declared',
      keys: [{ from_field: 'fd_refund_order_id', to_field: 'fd_order_id' }],
      status: 'confirmed',
      basis: 'manual',
      doubts: [],
      evidence: {
        types_match: true,
        target_unique: true,
        from_rows: 1240,
        matched_rows: 1240,
        null_keys: 0,
      },
      replaces_id: null,
      note: '外键已核实',
      decided_by: '系统管理员',
      decided_at: BASE_TIME,
    },
  ]

  const platformSources: MockPlatformSource[] = [
    {
      revision: 3,
      grantedUserIds: ['us_linxia', 'us_zhouning'],
      tables: salesTables,
      relations: salesRelations,
      detail: {
        id: 'sr_pg_sales',
        name: '销售订单库',
        kind: 'postgresql',
        status: 'active',
        open_tables: 2,
        granted_users: 2,
        ai_enabled: true,
        max_concurrency: 4,
        queued: 0,
        pending_relations: 0,
        open_requests: 0,
        read_consistency: 'transaction',
        current_file: null,
        latest_file: null,
        timezone: 'Asia/Shanghai',
        timeout_ms: 15_000,
        model_data_level: 'none',
        connection: {
          host: 'pg-readonly.internal',
          port: 5432,
          database_name: 'sales_prod',
          schema_names: ['public'],
          username: 'tao_reader',
          tls_mode: 'require',
          password_set: true,
          server_version: 'PostgreSQL 16.4',
          read_only: true,
          consistency: 'transaction',
          checked_at: BASE_TIME,
          check_code: null,
        },
        current_structure: { id: 'st_pg_sales_3', structure_no: 3, created_at: BASE_TIME },
        pending_structure: null,
        grants: [
          {
            user_id: 'us_linxia',
            login_name: 'linxia',
            display_name: '林夏',
            is_active: true,
            active_shares: 1,
          },
          {
            user_id: 'us_zhouning',
            login_name: 'zhouning',
            display_name: '周宁',
            is_active: false,
            active_shares: 1,
          },
        ],
      },
    },
    {
      revision: 1,
      grantedUserIds: ['us_linxia'],
      tables: [],
      relations: [],
      detail: {
        id: 'sr_ms_paused',
        name: '财务总账（维护中）',
        kind: 'sqlserver',
        status: 'maintenance',
        open_tables: 1,
        granted_users: 1,
        ai_enabled: false,
        max_concurrency: 4,
        queued: 0,
        pending_relations: 1,
        open_requests: 1,
        read_consistency: 'live',
        current_file: null,
        latest_file: null,
        timezone: 'Asia/Shanghai',
        timeout_ms: 15_000,
        model_data_level: 'none',
        connection: {
          host: 'mssql-readonly.internal',
          port: 1433,
          database_name: 'finance_dw',
          schema_names: ['dbo'],
          username: 'tao_reader',
          tls_mode: 'require',
          password_set: true,
          server_version: 'SQL Server 2022',
          read_only: true,
          consistency: 'live',
          checked_at: BASE_TIME,
          check_code: null,
        },
        current_structure: { id: 'st_ms_paused_1', structure_no: 1, created_at: BASE_TIME },
        pending_structure: null,
        grants: [
          {
            user_id: 'us_linxia',
            login_name: 'linxia',
            display_name: '林夏',
            is_active: true,
            active_shares: 0,
          },
        ],
      },
    },
  ]

  const q4File: Schemas['FileVersionItem'] = {
    id: 'fv_q4_csv_1',
    file_version_no: 1,
    is_current: true,
    original_name: '华东Q4销售明细.csv',
    format: 'csv',
    size_bytes: 184_320,
    status: 'ready',
    failure_code: null,
    row_count: 1420,
    csv: {
      encoding: 'utf-8',
      encoding_guessed: false,
      delimiter: ',',
      date_order: 'ymd',
    },
    uploaded_by: '林夏',
    uploaded_at: BASE_TIME,
    deleted_at: null,
  }

  const personalSources: MockPersonalSource[] = [
    {
      ownerId: 'us_linxia',
      item: {
        id: 'sr_my_q4_csv',
        name: '华东Q4销售明细',
        kind: 'csv',
        status: 'active',
        ai_enabled: false,
        doubts: 0,
        reference_count: 0,
        current_file: q4File,
        latest_file: q4File,
      },
      adminMeta: {
        source_id: 'sr_my_q4_csv',
        name: '华东Q4销售明细',
        owner: {
          id: 'us_linxia',
          login_name: 'linxia',
          display_name: '林夏',
          is_active: true,
        },
        size_bytes: q4File.size_bytes,
        reference_count: 0,
        files: [
          {
            file_version_id: q4File.id,
            name: q4File.original_name,
            size_bytes: q4File.size_bytes,
            reference_count: 0,
          },
        ],
      },
    },
  ]

  const adminRequests: Schemas['AdminRequestItem'][] = [
    {
      id: 'rq_rel_1',
      ticket_no: 101,
      kind: 'relation',
      source: { id: 'sr_ms_paused', name: '财务总账（维护中）' },
      table: null,
      from_table: { id: 'tb_voucher', name: '凭证表', physical_name: 'vouchers' },
      to_table: { id: 'tb_subject', name: '科目表', physical_name: 'subjects' },
      reason: '业务分析需要关联凭证与科目表，请核实关联字段',
      status: 'open',
      relation_id: 'rl_voucher_subject',
      created_at: BASE_TIME,
      handled_at: null,
    },
  ]

  const salesBoardSource: Schemas['BoardSource'] = {
    id: 'sr_pg_sales',
    name: '销售订单库',
    kind: 'postgresql',
  }

  const sampleExecution: Schemas['ExecutionDetail'] = {
    id: 'ex_sales_q4_1',
    board_id: 'bd_sales_q4',
    version_id: 'vr_sales_q4_v2',
    version_no: 2,
    plan_id: 'pl_region_sales',
    plan_title: '各区域 Q4 净实付汇总',
    purpose: 'render',
    actor: { kind: 'user', name: '林夏' },
    process: 'web',
    source: { id: 'sr_pg_sales', name: '销售订单库', file_version_no: null },
    params: { quarter: '2026-Q4' },
    window: { from: '2026-10-01', to: '2027-01-01' },
    status: 'succeeded',
    error_code: null,
    reason_code: null,
    verification: 'passed',
    round: 1,
    retry_of: null,
    read_mode: 'snapshot',
    row_count: 4,
    queued_at: BASE_TIME,
    read_at: BASE_TIME,
    finished_at: BASE_TIME,
    calibers: [
      {
        caliber_id: 'cb_net_amount',
        term: '净实付金额',
        statement: '实付金额减去已确认退款金额',
        lines: [{ item: '计算公式', text: 'sum(orders.paid_amount) - sum(refunds.refund_amount)' }],
      },
    ],
    fields: [
      {
        table_name: '订单表',
        table_physical_name: 'orders',
        name: '实付金额',
        physical_name: 'paid_amount',
      },
      {
        table_name: '退款表',
        table_physical_name: 'refunds',
        name: '退款金额',
        physical_name: 'refund_amount',
      },
    ],
    checks: [
      {
        code: 'totals',
        label: '总额独立核对',
        result: 'passed',
        baseline: '512800.00',
        actual: '512800.00',
        note: null,
      },
    ],
    unverified: [],
    diff: [],
  }

  const boards: MockBoard[] = [
    {
      ownerId: 'us_linxia',
      dataHeld: true,
      detail: {
        id: 'bd_sales_q4',
        title: 'Q4 区域销售复盘',
        source: salesBoardSource,
        latest_version: { id: 'vr_sales_q4_v2', version_no: 2 },
        conversation_id: 'cv_sales_q4',
        created_at: '2026-12-18T10:00:00+08:00',
        updated_at: BASE_TIME,
        archived_at: null,
      },
      draft: {
        revision: 4,
        updated_by: 'user',
        analysis: buildSampleAnalysis(),
        page: buildSamplePageDoc(),
        interaction: buildSampleInteraction(),
        explanations: [
          {
            caliber_id: 'cb_net_amount',
            confirmed: true,
            basis_digest: 'sha256:mock_net_amount_v1',
            plan_ids: ['pl_region_sales'],
            lines: [{ item: '净实付金额', text: '实付金额 - 退款金额' }],
          },
        ],
        blockers: [],
        saved_version_no: 2,
        data: null,
      },
      versions: [
        {
          id: 'vr_sales_q4_v2',
          board_id: 'bd_sales_q4',
          version_no: 2,
          source: salesBoardSource,
          created_at: BASE_TIME,
          analysis: buildSampleAnalysis(),
          page: buildSamplePageDoc(),
          interaction: buildSampleInteraction(),
          data: null,
        },
      ],
      executions: [sampleExecution],
    },
    {
      ownerId: 'us_linxia',
      dataHeld: true,
      detail: {
        id: 'bd_refund_check',
        title: '退款口径核对草稿',
        source: salesBoardSource,
        latest_version: null,
        conversation_id: 'cv_refund_check',
        created_at: '2026-12-26T15:00:00+08:00',
        updated_at: BASE_TIME,
        archived_at: null,
      },
      draft: {
        revision: 2,
        updated_by: 'agent',
        analysis: buildSampleAnalysis(),
        page: buildSamplePageDoc(),
        interaction: buildSampleInteraction(),
        explanations: [
          {
            caliber_id: 'cb_net_amount',
            confirmed: false,
            basis_digest: 'sha256:mock_refund_pending',
            plan_ids: ['pl_verify_failed'],
            lines: [{ item: '待确认口径', text: '是否包含部分退款订单' }],
          },
        ],
        blockers: [
          {
            code: 'CALIBER_UNCONFIRMED',
            message: '净实付金额口径尚未确认，当前仅留草稿',
            caliber_id: 'cb_net_amount',
          },
        ],
        saved_version_no: null,
        data: null,
      },
      versions: [],
      executions: [],
    },
    {
      ownerId: 'us_linxia',
      dataHeld: false,
      detail: {
        id: 'bd_archived_demo',
        title: '2025 年度复盘（已归档）',
        source: salesBoardSource,
        latest_version: { id: 'vr_2025_v1', version_no: 1 },
        conversation_id: 'cv_2025_archived',
        created_at: '2026-01-10T09:00:00+08:00',
        updated_at: '2026-12-15T18:00:00+08:00',
        archived_at: '2026-12-15T18:00:00+08:00',
      },
      draft: {
        revision: 1,
        updated_by: 'user',
        analysis: buildSampleAnalysis(),
        page: buildSamplePageDoc(),
        interaction: buildSampleInteraction(),
        explanations: [],
        blockers: [],
        saved_version_no: 1,
        data: null,
      },
      versions: [],
      executions: [],
    },
  ]

  const shares: MockShare[] = [
    {
      ownerId: 'us_linxia',
      secret: 'sec_sales_q4',
      password: null,
      theme: { accent: 'violet', mode: 'light' },
      calibers: [
        {
          term: '净实付金额',
          statement: '实付金额减去已确认退款金额',
          plan_ids: ['pl_region_sales'],
        },
      ],
      item: {
        share_id: 'sh_sales_q4',
        board: { id: 'bd_sales_q4', title: 'Q4 区域销售复盘', archived: false },
        version: { id: 'vr_sales_q4_v2', version_no: 2 },
        source: salesBoardSource,
        row_scope: [{ field: 'region', name: '销售大区', in: ['华东', '华南'] }],
        allow_detail: false,
        has_password: false,
        state: 'ok',
        end_reason: null,
        created_at: BASE_TIME,
        expires_at: '2027-01-03T10:00:00+08:00',
        ended_at: null,
        revision: 1,
      },
    },
    {
      ownerId: 'us_zhouning',
      secret: 'sec_sales_pw',
      password: 'Share2026!',
      theme: { accent: 'blue', mode: 'dark' },
      calibers: [],
      item: {
        share_id: 'sh_sales_pw',
        board: { id: 'bd_sales_q4', title: '华东销售周报（加密）', archived: false },
        version: { id: 'vr_sales_q4_v2', version_no: 2 },
        source: salesBoardSource,
        row_scope: [],
        allow_detail: false,
        has_password: true,
        state: 'ok',
        end_reason: null,
        created_at: BASE_TIME,
        expires_at: '2027-01-10T10:00:00+08:00',
        ended_at: null,
        revision: 1,
      },
    },
    {
      ownerId: 'us_linxia',
      secret: 'sec_paused',
      password: null,
      theme: { accent: 'emerald', mode: 'light' },
      calibers: [],
      item: {
        share_id: 'sh_paused',
        board: { id: 'bd_sales_q4', title: '财务总账只读页', archived: false },
        version: { id: 'vr_sales_q4_v2', version_no: 2 },
        source: { id: 'sr_ms_paused', name: '财务总账（维护中）', kind: 'sqlserver' },
        row_scope: [],
        allow_detail: false,
        has_password: false,
        state: 'paused',
        end_reason: null,
        created_at: BASE_TIME,
        expires_at: null,
        ended_at: null,
        revision: 1,
      },
    },
    {
      ownerId: 'us_linxia',
      secret: 'sec_ended',
      password: null,
      theme: { accent: 'amber', mode: 'light' },
      calibers: [],
      item: {
        share_id: 'sh_ended',
        board: { id: 'bd_archived_demo', title: '2025 年度复盘（已归档）', archived: true },
        version: { id: 'vr_2025_v1', version_no: 1 },
        source: salesBoardSource,
        row_scope: [],
        allow_detail: false,
        has_password: false,
        state: 'ended',
        end_reason: 'archived',
        created_at: '2026-12-01T10:00:00+08:00',
        expires_at: null,
        ended_at: '2026-12-15T18:00:00+08:00',
        revision: 2,
      },
    },
  ]

  const modelProviders: Schemas['ModelProviderDetail'][] = [
    {
      id: 'mp_deepseek',
      name: 'DeepSeek 官方',
      protocol: 'openai_compatible',
      base_url: 'https://api.deepseek.com/v1',
      has_key: true,
      is_enabled: true,
      default_effort: 'medium',
      models_fetched_at: BASE_TIME,
      revision: 2,
      models: [
        {
          id: 'md_deepseek_chat',
          model_name: 'deepseek-chat',
          display_name: 'DeepSeek V3',
          is_enabled: true,
          is_default: true,
          context_window: 128_000,
          reasoning_levels: ['off', 'low', 'medium'],
          default_effort: 'medium',
          checks: {
            chat: 'passed',
            tools: 'passed',
            structured: 'passed',
            checked_at: BASE_TIME,
            latency_ms: 420,
            error_code: null,
          },
        },
        {
          id: 'md_deepseek_reasoner',
          model_name: 'deepseek-reasoner',
          display_name: 'DeepSeek R1',
          is_enabled: true,
          is_default: false,
          context_window: 128_000,
          reasoning_levels: ['low', 'medium', 'high'],
          default_effort: 'high',
          checks: {
            chat: 'passed',
            tools: 'passed',
            structured: 'passed',
            checked_at: BASE_TIME,
            latency_ms: 880,
            error_code: null,
          },
        },
      ],
    },
  ]

  const auditLogs: Schemas['AuditLogItem'][] = [
    {
      id: 'au_1003',
      occurred_at: '2026-12-26T16:40:00+08:00',
      actor: { kind: 'user', id: 'us_admin', name: '系统管理员' },
      action: 'user.disable',
      action_label: '停用账号',
      target: { kind: 'user', id: 'us_zhouning', name: '周宁 (zhouning)' },
      result: 'succeeded',
      reason: '仅阻止登录，原有 1 条有效分享保持可用',
    },
    {
      id: 'au_1002',
      occurred_at: '2026-12-25T11:15:00+08:00',
      actor: { kind: 'user', id: 'us_admin', name: '系统管理员' },
      action: 'source.access_policy',
      action_label: '更新开放范围',
      target: { kind: 'source', id: 'sr_pg_sales', name: '销售订单库' },
      result: 'succeeded',
      reason: '授权林夏、周宁读取订单表与退款表',
    },
    {
      id: 'au_1001',
      occurred_at: '2026-12-20T16:30:00+08:00',
      actor: { kind: 'user', id: 'us_zhaoming', name: '赵明' },
      action: 'account.register',
      action_label: '自行注册',
      target: { kind: 'user', id: 'us_zhaoming', name: '赵明 (zhaoming)' },
      result: 'succeeded',
      reason: '默认普通业务员，无平台数据源授权',
    },
  ]

  return {
    currentUserId: null,
    csrfToken: 'csrf_mock_1',
    csrfSeq: 1,
    entitySeq: 100,
    accounts,
    loginFailures: new Map(),
    registerCounter: null,
    sharePasswordFailures: new Map(),
    unlockedShares: new Set(),
    systemStatus: {
      worker: { online: true, last_seen_at: BASE_TIME },
      model: { available: true, reason: null },
      pages: { available: true },
    },
    platformSources,
    personalSources,
    adminRequests,
    boards,
    shares,
    modelProviders,
    auditLogs,
    errorOverrides: {},
  }
}

/** 模拟服务共享状态实例。 */
export const mockState: MockState = createInitialState()

/** 将全部模拟数据、会话、限速与错误注入重置为初始基线。 */
export function resetMockState(): void {
  const fresh = createInitialState()
  Object.assign(mockState, fresh)
}

/** 生成新的模拟 CSRF 令牌并写入状态。 */
export function rotateCsrfToken(): string {
  mockState.csrfToken = `csrf_mock_${++mockState.csrfSeq}`
  return mockState.csrfToken
}

/** 按登录名或编号查找账号。 */
export function findAccount(loginNameOrId: string): MockAccount | undefined {
  const key = loginNameOrId.trim().toLowerCase()
  return mockState.accounts.find(
    (item) => item.id === loginNameOrId || item.login_name.toLowerCase() === key,
  )
}

/** 取得当前登录且处于启用状态的账号；未登录或已停用时返回 `null`。 */
export function getCurrentAccount(): MockAccount | null {
  if (!mockState.currentUserId) return null
  const found = mockState.accounts.find((item) => item.id === mockState.currentUserId)
  return found && found.is_active ? found : null
}

/** 把内部模拟账号投影成会话接口返回的 `SessionUser`。 */
export function toSessionUser(account: MockAccount): Schemas['SessionUser'] {
  return {
    id: account.id,
    login_name: account.login_name,
    display_name: account.display_name,
    role: account.role,
  }
}

/** 汇总某账号名下的资产与分享数量，构造管理员用户列表项。 */
export function toAdminUserItem(account: MockAccount): Schemas['AdminUserItem'] {
  const boardCount = mockState.boards.filter((item) => item.ownerId === account.id).length
  const fileCount = mockState.personalSources.filter((item) => item.ownerId === account.id).length
  const sourceGrantCount = mockState.platformSources.filter((item) =>
    item.grantedUserIds.includes(account.id),
  ).length
  const activeShareCount = mockState.shares.filter(
    (item) => item.ownerId === account.id && item.item.state !== 'ended',
  ).length
  return {
    id: account.id,
    login_name: account.login_name,
    display_name: account.display_name,
    role: account.role,
    is_active: account.is_active,
    registered_via: account.registered_via,
    created_at: account.created_at,
    board_count: boardCount,
    file_count: fileCount,
    source_grant_count: sourceGrantCount,
    active_share_count: activeShareCount,
    handover_available: boardCount + fileCount + sourceGrantCount > 0 || account.role === 'admin',
  }
}

/** 追加一条治理审计记录到列表头部。 */
export function appendAuditLog(entry: Omit<Schemas['AuditLogItem'], 'id' | 'occurred_at'>): void {
  mockState.auditLogs.unshift({
    id: `au_${++mockState.entitySeq}`,
    occurred_at: new Date().toISOString(),
    ...entry,
  })
}

/** 测试或开发调试用：直接切换当前模拟登录账号，传入 `null` 退出。 */
export function setMockUser(loginNameOrId: string | null): void {
  if (loginNameOrId === null) {
    mockState.currentUserId = null
    rotateCsrfToken()
    return
  }
  const account = findAccount(loginNameOrId)
  if (!account) throw new Error(`未知模拟账号：${loginNameOrId}`)
  mockState.currentUserId = account.id
  rotateCsrfToken()
}

/** 测试或开发调试用：覆盖系统状态（如模拟 Worker 离线或无可用模型）。 */
export function setMockSystemStatus(patch: {
  worker?: Partial<Schemas['WorkerStatus']>
  model?: Partial<Schemas['ModelStatus']>
  pages?: Partial<Schemas['PageStatus']>
}): void {
  if (patch.worker) mockState.systemStatus.worker = { ...mockState.systemStatus.worker, ...patch.worker }
  if (patch.model) mockState.systemStatus.model = { ...mockState.systemStatus.model, ...patch.model }
  if (patch.pages) mockState.systemStatus.pages = { ...mockState.systemStatus.pages, ...patch.pages }
}

/** 测试或开发调试用：为某个功能域注入指定错误代码，传 `null` 解除。 */
export function setMockError(scope: MockErrorScope, override: MockErrorOverride | null): void {
  if (override === null) {
    delete mockState.errorOverrides[scope]
    return
  }
  mockState.errorOverrides[scope] = override
}

/** 清除全部功能域错误注入。 */
export function clearMockErrors(): void {
  mockState.errorOverrides = {}
}
