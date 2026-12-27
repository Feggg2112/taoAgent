-- 平台库首个版本：41 张业务表。字段、约束和索引与《数据模型》的数据字典逐条对应，
-- 由字典转换得到。之后的结构变化新增迁移文件，不回改本文件。

-- 用户
CREATE TABLE user_account (
  id uuid NOT NULL DEFAULT uuidv7(),
  login_name text NOT NULL,
  display_name text NOT NULL,
  password_hash text NOT NULL,
  role text NOT NULL DEFAULT 'member',
  registered_via text NOT NULL DEFAULT 'admin',
  is_active boolean NOT NULL DEFAULT true,
  session_epoch integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT user_account_pk PRIMARY KEY (id),
  CONSTRAINT user_account_uq1 UNIQUE (login_name),
  CONSTRAINT user_account_ck2 CHECK (login_name ~ '^[a-z][a-z0-9_]{2,19}$'),
  CONSTRAINT user_account_ck3 CHECK (role IN ('admin','member')),
  CONSTRAINT user_account_ck4 CHECK (registered_via IN ('self','admin'))
);

-- 限速计数
CREATE TABLE rate_counter (
  scope text NOT NULL,
  key_hash bytea NOT NULL,
  window_started_at timestamptz NOT NULL DEFAULT now(),
  hits integer NOT NULL DEFAULT 1,
  CONSTRAINT rate_counter_pk PRIMARY KEY (scope, key_hash),
  CONSTRAINT rate_counter_ck1 CHECK (scope IN ('login','register','share_visitor')),
  CONSTRAINT rate_counter_ck2 CHECK (hits > 0)
);

-- 资产交接
CREATE TABLE asset_handover (
  id uuid NOT NULL DEFAULT uuidv7(),
  from_user_id uuid NOT NULL,
  to_user_id uuid NOT NULL,
  requested_by uuid NOT NULL,
  with_admin boolean NOT NULL DEFAULT false,
  items jsonb NOT NULL,
  share_states jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT asset_handover_pk PRIMARY KEY (id),
  CONSTRAINT asset_handover_ck1 CHECK (from_user_id <> to_user_id)
);

-- 模型供应商
CREATE TABLE model_provider (
  id uuid NOT NULL DEFAULT uuidv7(),
  name text NOT NULL,
  protocol text NOT NULL,
  base_url text NOT NULL,
  key_ciphertext bytea,
  key_nonce bytea,
  key_version text,
  is_enabled boolean NOT NULL DEFAULT false,
  default_effort text NOT NULL DEFAULT 'off',
  models_fetched_at timestamptz,
  row_version integer NOT NULL DEFAULT 1,
  created_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT model_provider_pk PRIMARY KEY (id),
  CONSTRAINT model_provider_uq1 UNIQUE (name),
  CONSTRAINT model_provider_ck2 CHECK (protocol IN ('openai_compatible','anthropic_messages','gemini')),
  CONSTRAINT model_provider_ck3 CHECK (default_effort IN ('off','low','medium','high')),
  CONSTRAINT model_provider_ck4 CHECK ((key_ciphertext IS NULL) = (key_nonce IS NULL))
);

-- 可用模型
CREATE TABLE model_entry (
  id uuid NOT NULL DEFAULT uuidv7(),
  provider_id uuid NOT NULL,
  model_name text NOT NULL,
  display_name text NOT NULL,
  is_enabled boolean NOT NULL DEFAULT false,
  is_default boolean NOT NULL DEFAULT false,
  context_window integer,
  reasoning_levels text[] NOT NULL DEFAULT '{}',
  default_effort text,
  chat_check text NOT NULL DEFAULT 'untested',
  tools_check text NOT NULL DEFAULT 'untested',
  structured_check text NOT NULL DEFAULT 'untested',
  checked_at timestamptz,
  check_latency_ms integer,
  check_error_code text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT model_entry_pk PRIMARY KEY (id),
  CONSTRAINT model_entry_uq1 UNIQUE (provider_id, model_name),
  CONSTRAINT model_entry_ck2 CHECK (NOT is_default OR is_enabled),
  CONSTRAINT model_entry_ck3 CHECK (chat_check IN ('untested','passed','failed') AND tools_check IN ('untested','passed','failed') AND structured_check IN ('untested','passed','failed'))
);

-- 模型调用记录
CREATE TABLE model_call (
  id uuid NOT NULL DEFAULT uuidv7(),
  task_id uuid NOT NULL,
  model_id uuid NOT NULL,
  purpose text NOT NULL,
  status text NOT NULL,
  error_code text,
  context_refs jsonb NOT NULL DEFAULT '[]',
  ai_scope_epoch bigint,
  input_tokens integer,
  cached_tokens integer,
  output_tokens integer,
  started_at timestamptz NOT NULL DEFAULT now(),
  duration_ms integer,
  CONSTRAINT model_call_pk PRIMARY KEY (id),
  CONSTRAINT model_call_ck1 CHECK (purpose IN ('turn','capability_check')),
  CONSTRAINT model_call_ck2 CHECK (status IN ('succeeded','failed','cancelled','blocked'))
);

-- 数据源
CREATE TABLE data_source (
  id uuid NOT NULL DEFAULT uuidv7(),
  name text NOT NULL,
  kind text NOT NULL,
  scope text NOT NULL DEFAULT 'platform',
  owner_id uuid,
  status text NOT NULL DEFAULT 'draft',
  timezone text NOT NULL DEFAULT 'Asia/Shanghai',
  model_data_level text NOT NULL DEFAULT 'none',
  ai_scope_epoch bigint NOT NULL DEFAULT 1,
  current_structure_id uuid,
  current_file_version_id uuid,
  grant_epoch bigint NOT NULL DEFAULT 1,
  max_concurrency smallint NOT NULL DEFAULT 4,
  timeout_ms integer NOT NULL DEFAULT 15000,
  row_version integer NOT NULL DEFAULT 1,
  created_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz,
  CONSTRAINT data_source_pk PRIMARY KEY (id),
  CONSTRAINT data_source_ck1 CHECK (kind IN ('mysql','postgresql','sqlserver','doris','excel','csv')),
  CONSTRAINT data_source_ck2 CHECK (status IN ('draft','active','maintenance')),
  CONSTRAINT data_source_ck3 CHECK (model_data_level IN ('none','aggregates')),
  CONSTRAINT data_source_ck4 CHECK (scope IN ('platform','personal') AND (scope = 'personal') = (owner_id IS NOT NULL)),
  CONSTRAINT data_source_ck5 CHECK (scope = 'platform' OR kind IN ('excel','csv')),
  CONSTRAINT data_source_ck6 CHECK (status <> 'active' OR current_structure_id IS NOT NULL)
);

-- 数据库连接
CREATE TABLE source_connection (
  source_id uuid NOT NULL,
  host text NOT NULL,
  port integer NOT NULL,
  database_name text NOT NULL,
  schema_names text[] NOT NULL DEFAULT '{}',
  username text NOT NULL,
  secret_ciphertext bytea NOT NULL,
  secret_nonce bytea NOT NULL,
  key_version text NOT NULL,
  tls_mode text NOT NULL DEFAULT 'verify_full',
  server_version text,
  read_consistency text NOT NULL DEFAULT 'unknown',
  is_read_only boolean,
  last_checked_at timestamptz,
  last_check_code text,
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT source_connection_pk PRIMARY KEY (source_id),
  CONSTRAINT source_connection_ck1 CHECK (port BETWEEN 1 AND 65535),
  CONSTRAINT source_connection_ck2 CHECK (tls_mode IN ('disable','require','verify_full')),
  CONSTRAINT source_connection_ck3 CHECK (read_consistency IN ('transaction','statement','live','unknown'))
);

-- 文件版本
CREATE TABLE source_file_version (
  id uuid NOT NULL DEFAULT uuidv7(),
  source_id uuid NOT NULL,
  version_no integer NOT NULL,
  original_name text NOT NULL,
  format text NOT NULL,
  size_bytes bigint NOT NULL,
  sha256 text NOT NULL,
  structure_id uuid,
  status text NOT NULL DEFAULT 'uploaded',
  parse_config jsonb NOT NULL DEFAULT '{}',
  parse_report jsonb,
  data_check jsonb,
  parser_version text,
  failure_code text,
  uploaded_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  deleted_by uuid,
  deleted_at timestamptz,
  CONSTRAINT source_file_version_pk PRIMARY KEY (id),
  CONSTRAINT source_file_version_uq1 UNIQUE (source_id, version_no),
  CONSTRAINT source_file_version_ck2 CHECK (format IN ('xlsx','xls','csv')),
  CONSTRAINT source_file_version_ck3 CHECK (status IN ('uploaded','parsing','needs_action','ready','failed','deleted')),
  CONSTRAINT source_file_version_ck4 CHECK ((status = 'deleted') = (deleted_at IS NOT NULL)),
  CONSTRAINT source_file_version_ck5 CHECK (status <> 'ready' OR structure_id IS NOT NULL),
  CONSTRAINT source_file_version_uq6 UNIQUE (id, structure_id),
  CONSTRAINT source_file_version_uq7 UNIQUE (source_id, id)
);

-- 文件内容
CREATE TABLE source_file_content (
  file_version_id uuid NOT NULL,
  storage_key text NOT NULL,
  parsed_key text,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT source_file_content_pk PRIMARY KEY (file_version_id),
  CONSTRAINT source_file_content_uq1 UNIQUE (storage_key)
);

-- 结构快照
CREATE TABLE structure_revision (
  id uuid NOT NULL DEFAULT uuidv7(),
  source_id uuid NOT NULL,
  revision_no integer NOT NULL,
  snapshot jsonb NOT NULL,
  fingerprint text NOT NULL,
  diff jsonb,
  status text NOT NULL DEFAULT 'pending',
  published_by uuid,
  published_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT structure_revision_pk PRIMARY KEY (id),
  CONSTRAINT structure_revision_uq1 UNIQUE (source_id, revision_no),
  CONSTRAINT structure_revision_uq2 UNIQUE (source_id, id),
  CONSTRAINT structure_revision_ck3 CHECK (status IN ('pending','published','discarded')),
  CONSTRAINT structure_revision_ck4 CHECK (status <> 'published' OR published_at IS NOT NULL)
);

-- 表或工作表
CREATE TABLE catalog_table (
  id uuid NOT NULL DEFAULT uuidv7(),
  source_id uuid NOT NULL,
  physical_schema text NOT NULL DEFAULT '',
  physical_name text NOT NULL,
  display_name text NOT NULL,
  comment text,
  row_meaning text,
  is_open boolean NOT NULL DEFAULT false,
  allow_detail boolean NOT NULL DEFAULT false,
  ai_visible boolean NOT NULL DEFAULT false,
  allow_sampling boolean NOT NULL DEFAULT false,
  is_missing boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT catalog_table_pk PRIMARY KEY (id),
  CONSTRAINT catalog_table_uq1 UNIQUE (source_id, physical_schema, physical_name),
  CONSTRAINT catalog_table_ck2 CHECK (is_open OR NOT ai_visible)
);

-- 字段
CREATE TABLE catalog_field (
  id uuid NOT NULL DEFAULT uuidv7(),
  table_id uuid NOT NULL,
  physical_name text NOT NULL,
  display_name text NOT NULL,
  comment text,
  position integer NOT NULL,
  data_type text NOT NULL,
  physical_type text NOT NULL,
  numeric_precision integer,
  numeric_scale integer,
  is_nullable boolean NOT NULL DEFAULT true,
  is_open boolean NOT NULL DEFAULT false,
  ai_visible boolean NOT NULL DEFAULT false,
  time_basis text,
  unit_code text,
  unit_exponent smallint,
  is_missing boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT catalog_field_pk PRIMARY KEY (id),
  CONSTRAINT catalog_field_uq1 UNIQUE (table_id, physical_name),
  CONSTRAINT catalog_field_ck2 CHECK (is_open OR NOT ai_visible),
  CONSTRAINT catalog_field_ck3 CHECK (data_type IN ('text','integer','decimal','date','datetime','boolean','other')),
  CONSTRAINT catalog_field_ck4 CHECK (time_basis IS NULL OR time_basis IN ('business','utc','offset'))
);

-- 业务键
CREATE TABLE business_key (
  id uuid NOT NULL DEFAULT uuidv7(),
  table_id uuid NOT NULL,
  kind text NOT NULL,
  target_table_id uuid,
  origin text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT business_key_pk PRIMARY KEY (id),
  CONSTRAINT business_key_ck1 CHECK (kind IN ('identity','reference') AND (kind = 'reference') = (target_table_id IS NOT NULL)),
  CONSTRAINT business_key_ck2 CHECK (origin IN ('declared','inferred','manual')),
  CONSTRAINT business_key_uq3 UNIQUE (id, table_id, kind),
  CONSTRAINT business_key_uq4 UNIQUE (id, target_table_id)
);

-- 业务键的列
CREATE TABLE business_key_field (
  business_key_id uuid NOT NULL,
  position smallint NOT NULL,
  field_id uuid NOT NULL,
  target_field_id uuid,
  CONSTRAINT business_key_field_pk PRIMARY KEY (business_key_id, position)
);

-- 业务键结论
CREATE TABLE business_key_confirmation (
  id uuid NOT NULL DEFAULT uuidv7(),
  business_key_id uuid NOT NULL,
  structure_id uuid NOT NULL,
  table_id uuid NOT NULL,
  kind text NOT NULL,
  target_table_id uuid,
  status text NOT NULL,
  basis text NOT NULL DEFAULT 'manual',
  evidence jsonb NOT NULL DEFAULT '{}',
  decided_by uuid,
  decided_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT business_key_confirmation_pk PRIMARY KEY (id),
  CONSTRAINT business_key_confirmation_uq1 UNIQUE (business_key_id, structure_id),
  CONSTRAINT business_key_confirmation_ck2 CHECK ((kind = 'reference') = (target_table_id IS NOT NULL)),
  CONSTRAINT business_key_confirmation_ck3 CHECK (status IN ('confirmed','rejected')),
  CONSTRAINT business_key_confirmation_ck4 CHECK (basis IN ('declared','manual','carried_over') AND (basis = 'manual') = (decided_by IS NOT NULL))
);

-- 表关系
CREATE TABLE relation (
  id uuid NOT NULL DEFAULT uuidv7(),
  source_id uuid NOT NULL,
  from_table_id uuid NOT NULL,
  to_table_id uuid NOT NULL,
  cardinality text NOT NULL DEFAULT 'many_to_one',
  origin text NOT NULL,
  evidence jsonb NOT NULL DEFAULT '{}',
  replaces_id uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT relation_pk PRIMARY KEY (id),
  CONSTRAINT relation_ck1 CHECK (cardinality IN ('many_to_one','one_to_one')),
  CONSTRAINT relation_ck2 CHECK (origin IN ('declared','inferred','manual'))
);

-- 关系的键对
CREATE TABLE relation_key_pair (
  relation_id uuid NOT NULL,
  position smallint NOT NULL,
  from_field_id uuid NOT NULL,
  to_field_id uuid NOT NULL,
  CONSTRAINT relation_key_pair_pk PRIMARY KEY (relation_id, position)
);

-- 关系结论
CREATE TABLE relation_confirmation (
  id uuid NOT NULL DEFAULT uuidv7(),
  relation_id uuid NOT NULL,
  structure_id uuid NOT NULL,
  status text NOT NULL,
  basis text NOT NULL DEFAULT 'manual',
  evidence jsonb NOT NULL DEFAULT '{}',
  note text,
  decided_by uuid,
  decided_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT relation_confirmation_pk PRIMARY KEY (id),
  CONSTRAINT relation_confirmation_uq1 UNIQUE (relation_id, structure_id),
  CONSTRAINT relation_confirmation_ck2 CHECK (status IN ('confirmed','deferred','rejected')),
  CONSTRAINT relation_confirmation_ck3 CHECK (basis IN ('manual','carried_over') AND (basis = 'manual') = (decided_by IS NOT NULL))
);

-- 来源授权
CREATE TABLE source_grant (
  id uuid NOT NULL DEFAULT uuidv7(),
  source_id uuid NOT NULL,
  user_id uuid NOT NULL,
  granted_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  revoked_at timestamptz,
  end_reason text,
  handover_id uuid,
  CONSTRAINT source_grant_pk PRIMARY KEY (id),
  CONSTRAINT source_grant_ck1 CHECK (end_reason IN ('revoked','handover') AND (end_reason IS NULL) = (revoked_at IS NULL)),
  CONSTRAINT source_grant_ck2 CHECK (end_reason IS DISTINCT FROM 'handover' OR handover_id IS NOT NULL)
);

-- 看板
CREATE TABLE board (
  id uuid NOT NULL DEFAULT uuidv7(),
  owner_id uuid NOT NULL,
  source_id uuid NOT NULL,
  title text NOT NULL,
  latest_version_no integer NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  archived_at timestamptz,
  CONSTRAINT board_pk PRIMARY KEY (id)
);

-- 草稿
CREATE TABLE board_draft (
  board_id uuid NOT NULL,
  revision bigint NOT NULL DEFAULT 1,
  base_version_id uuid,
  structure_id uuid,
  file_version_id uuid,
  checked_file_version_id uuid,
  data_issues jsonb NOT NULL DEFAULT '[]',
  analysis jsonb NOT NULL,
  page jsonb NOT NULL,
  interaction jsonb NOT NULL,
  recheck_since timestamptz,
  updated_by_kind text NOT NULL DEFAULT 'user',
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT board_draft_pk PRIMARY KEY (board_id),
  CONSTRAINT board_draft_ck1 CHECK (updated_by_kind IN ('user','agent'))
);

-- 正式版本
CREATE TABLE board_version (
  id uuid NOT NULL DEFAULT uuidv7(),
  board_id uuid NOT NULL,
  version_no integer NOT NULL,
  source_id uuid NOT NULL,
  structure_id uuid NOT NULL,
  file_version_id uuid,
  analysis jsonb NOT NULL,
  page jsonb NOT NULL,
  interaction jsonb NOT NULL,
  content_hash text NOT NULL,
  evidence jsonb NOT NULL DEFAULT '{}',
  created_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT board_version_pk PRIMARY KEY (id),
  CONSTRAINT board_version_uq1 UNIQUE (board_id, version_no),
  CONSTRAINT board_version_uq2 UNIQUE (board_id, id),
  CONSTRAINT board_version_uq3 UNIQUE (id, source_id)
);

-- 口径确认
CREATE TABLE caliber_confirmation (
  id uuid NOT NULL DEFAULT uuidv7(),
  board_id uuid NOT NULL,
  caliber_id text NOT NULL,
  draft_revision bigint NOT NULL,
  plan_ids text[] NOT NULL,
  summary jsonb NOT NULL,
  basis jsonb NOT NULL,
  clarification_id uuid,
  confirmed_by uuid NOT NULL,
  confirmed_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT caliber_confirmation_pk PRIMARY KEY (id)
);

-- 页面版本的数据绑定
CREATE TABLE version_data_binding (
  version_id uuid NOT NULL,
  source_id uuid NOT NULL,
  file_version_id uuid,
  structure_id uuid,
  state text NOT NULL DEFAULT 'current',
  checked_file_version_id uuid NOT NULL,
  issues jsonb NOT NULL DEFAULT '[]',
  binding_no integer NOT NULL DEFAULT 1,
  switched_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT version_data_binding_pk PRIMARY KEY (version_id),
  CONSTRAINT version_data_binding_ck1 CHECK (state IN ('current','held','detached') AND (state = 'held') = (issues <> '[]'::jsonb) AND (state = 'detached') = (file_version_id IS NULL))
);

-- 版本依赖
CREATE TABLE version_dependency (
  version_id uuid NOT NULL,
  kind text NOT NULL,
  ref_id uuid NOT NULL,
  CONSTRAINT version_dependency_pk PRIMARY KEY (version_id, kind, ref_id),
  CONSTRAINT version_dependency_ck1 CHECK (kind IN ('table','field','relation','business_key'))
);

-- 分享
CREATE TABLE share_link (
  id uuid NOT NULL DEFAULT uuidv7(),
  board_id uuid NOT NULL,
  version_id uuid NOT NULL,
  created_by uuid NOT NULL,
  secret_hash bytea NOT NULL,
  secret_ciphertext bytea NOT NULL,
  secret_nonce bytea NOT NULL,
  key_version text NOT NULL,
  password_hash text,
  row_scope jsonb NOT NULL DEFAULT '[]',
  allow_detail boolean NOT NULL DEFAULT false,
  scope_revision integer NOT NULL DEFAULT 1,
  theme_accent text NOT NULL,
  theme_mode text NOT NULL,
  expires_at timestamptz,
  revoked_at timestamptz,
  revoke_reason text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT share_link_pk PRIMARY KEY (id),
  CONSTRAINT share_link_uq1 UNIQUE (secret_hash),
  CONSTRAINT share_link_ck2 CHECK (revoke_reason IN ('expired','revoked','admin_revoked','archived','access_lost') AND (revoke_reason IS NULL) = (revoked_at IS NULL))
);

-- 分享访问者
CREATE TABLE share_visitor (
  share_id uuid NOT NULL,
  visitor_hash bytea NOT NULL,
  failed_attempts smallint NOT NULL DEFAULT 0,
  locked_until timestamptz,
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT share_visitor_pk PRIMARY KEY (share_id, visitor_hash)
);

-- 会话
CREATE TABLE conversation (
  id uuid NOT NULL DEFAULT uuidv7(),
  kind text NOT NULL,
  board_id uuid,
  source_id uuid NOT NULL,
  owner_id uuid NOT NULL,
  next_seq bigint NOT NULL DEFAULT 1,
  model_id uuid,
  reasoning_effort text,
  closed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT conversation_pk PRIMARY KEY (id),
  CONSTRAINT conversation_ck1 CHECK (kind IN ('business','admin') AND (kind = 'business') = (board_id IS NOT NULL)),
  CONSTRAINT conversation_ck2 CHECK (closed_at IS NULL OR kind = 'admin')
);

-- 消息
CREATE TABLE message (
  id uuid NOT NULL DEFAULT uuidv7(),
  conversation_id uuid NOT NULL,
  seq bigint NOT NULL,
  role text NOT NULL,
  client_message_id uuid,
  task_id uuid,
  status text NOT NULL DEFAULT 'complete',
  parts jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT message_pk PRIMARY KEY (id),
  CONSTRAINT message_uq1 UNIQUE (conversation_id, seq),
  CONSTRAINT message_ck2 CHECK (role IN ('user','assistant','system') AND (role = 'user') = (client_message_id IS NOT NULL)),
  CONSTRAINT message_ck3 CHECK (status IN ('streaming','complete','aborted','failed'))
);

-- 问题
CREATE TABLE question_item (
  id uuid NOT NULL DEFAULT uuidv7(),
  conversation_id uuid NOT NULL,
  message_id uuid NOT NULL,
  position integer NOT NULL,
  original_text text NOT NULL,
  conditions jsonb NOT NULL DEFAULT '{}',
  status text NOT NULL DEFAULT 'pending',
  status_reason text,
  plan_ids text[] NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT question_item_pk PRIMARY KEY (id),
  CONSTRAINT question_item_uq1 UNIQUE (conversation_id, position),
  CONSTRAINT question_item_ck2 CHECK (status IN ('pending','active','waiting_user','waiting_admin','answered','excluded','terminated'))
);

-- 追问
CREATE TABLE clarification (
  id uuid NOT NULL DEFAULT uuidv7(),
  conversation_id uuid NOT NULL,
  task_id uuid NOT NULL,
  tool_call_id text NOT NULL,
  question_ids uuid[] NOT NULL,
  kind text NOT NULL DEFAULT 'choice',
  prompt text NOT NULL,
  options jsonb NOT NULL,
  status text NOT NULL DEFAULT 'open',
  answer jsonb,
  answered_by uuid,
  answered_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT clarification_pk PRIMARY KEY (id),
  CONSTRAINT clarification_uq1 UNIQUE (task_id, tool_call_id),
  CONSTRAINT clarification_ck2 CHECK (status IN ('open','answered','cancelled') AND (status = 'answered') = (answer IS NOT NULL)),
  CONSTRAINT clarification_ck3 CHECK (kind IN ('choice','binding','missing_input'))
);

-- 管理员待办
CREATE TABLE admin_request (
  id uuid NOT NULL DEFAULT uuidv7(),
  ticket_no bigint GENERATED ALWAYS AS IDENTITY,
  kind text NOT NULL,
  source_id uuid NOT NULL,
  task_id uuid NOT NULL,
  question_ids uuid[] NOT NULL,
  table_id uuid,
  from_table_id uuid,
  to_table_id uuid,
  reason text NOT NULL,
  requested_by uuid NOT NULL,
  status text NOT NULL DEFAULT 'open',
  relation_id uuid,
  handled_by uuid,
  handled_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT admin_request_pk PRIMARY KEY (id),
  CONSTRAINT admin_request_uq1 UNIQUE NULLS NOT DISTINCT (task_id, kind, table_id, from_table_id, to_table_id),
  CONSTRAINT admin_request_ck2 CHECK (kind IN ('relation','business_key','structure') AND (kind = 'relation') = (from_table_id IS NOT NULL AND to_table_id IS NOT NULL) AND (kind = 'relation') = (table_id IS NULL)),
  CONSTRAINT admin_request_ck3 CHECK (status IN ('open','deferred','resolved','rejected','withdrawn'))
);

-- 后台任务
CREATE TABLE task (
  id uuid NOT NULL DEFAULT uuidv7(),
  kind text NOT NULL,
  conversation_id uuid,
  source_id uuid,
  created_by uuid NOT NULL,
  status text NOT NULL DEFAULT 'queued',
  stage text,
  input jsonb NOT NULL DEFAULT '{}',
  result jsonb,
  error_code text,
  priority smallint NOT NULL DEFAULT 0,
  run_after timestamptz NOT NULL DEFAULT now(),
  attempt smallint NOT NULL DEFAULT 0,
  lease_no integer NOT NULL DEFAULT 0,
  lease_owner text,
  lease_expires_at timestamptz,
  cancel_requested_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz,
  finished_at timestamptz,
  CONSTRAINT task_pk PRIMARY KEY (id),
  CONSTRAINT task_ck1 CHECK (kind IN ('business_turn','admin_turn','file_parse','introspect','model_probe')),
  CONSTRAINT task_ck2 CHECK (status IN ('queued','running','waiting_user','waiting_admin','finished','failed','cancelled')),
  CONSTRAINT task_ck3 CHECK ((kind IN ('business_turn','admin_turn')) = (conversation_id IS NOT NULL))
);

-- 会话断点
CREATE TABLE agent_checkpoint (
  conversation_id uuid NOT NULL,
  task_id uuid NOT NULL,
  lease_no integer NOT NULL,
  step_no integer NOT NULL DEFAULT 0,
  model_messages jsonb NOT NULL,
  context_refs jsonb NOT NULL DEFAULT '[]',
  ai_scope_epoch bigint NOT NULL,
  pending_calls jsonb NOT NULL DEFAULT '[]',
  consumed_seq bigint NOT NULL DEFAULT 0,
  grant_epoch bigint NOT NULL,
  structure_id uuid,
  draft_revision bigint,
  context_tokens integer NOT NULL DEFAULT 0,
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT agent_checkpoint_pk PRIMARY KEY (conversation_id)
);

-- 进度事件
CREATE TABLE task_event (
  id bigint GENERATED ALWAYS AS IDENTITY,
  task_id uuid NOT NULL,
  message_id uuid NOT NULL,
  seq integer NOT NULL,
  chunk jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT task_event_pk PRIMARY KEY (id),
  CONSTRAINT task_event_uq1 UNIQUE (message_id, seq)
);

-- Worker 心跳
CREATE TABLE worker_heartbeat (
  worker_id text NOT NULL,
  version text NOT NULL,
  running_tasks integer NOT NULL DEFAULT 0,
  started_at timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT worker_heartbeat_pk PRIMARY KEY (worker_id)
);

-- 取数记录
CREATE TABLE query_execution (
  id uuid NOT NULL DEFAULT uuidv7(),
  purpose text NOT NULL,
  actor_kind text NOT NULL,
  user_id uuid,
  share_id uuid,
  task_id uuid,
  board_id uuid,
  version_id uuid,
  plan_id text,
  plan_hash text,
  source_id uuid NOT NULL,
  structure_id uuid,
  file_version_id uuid,
  grant_epoch bigint,
  params jsonb NOT NULL DEFAULT '{}',
  resolved_window jsonb,
  statement_hash text,
  consistency text,
  round smallint NOT NULL DEFAULT 1,
  retry_of uuid,
  status text NOT NULL DEFAULT 'queued',
  error_code text,
  row_count integer,
  result_digest text,
  process text NOT NULL,
  request_id text,
  queued_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz,
  lease_expires_at timestamptz,
  finished_at timestamptz,
  CONSTRAINT query_execution_pk PRIMARY KEY (id),
  CONSTRAINT query_execution_ck1 CHECK (actor_kind IN ('user','agent','share','system') AND (actor_kind = 'share') = (share_id IS NOT NULL)),
  CONSTRAINT query_execution_ck2 CHECK (purpose IN ('explore','members','sample','relation_probe','preview','save_check','switch_check','render','drill')),
  CONSTRAINT query_execution_ck3 CHECK (status IN ('queued','running','succeeded','failed','cancelled','rejected')),
  CONSTRAINT query_execution_ck4 CHECK (process IN ('web','worker')),
  CONSTRAINT query_execution_ck5 CHECK (round IN (1,2) AND (round = 2) = (retry_of IS NOT NULL)),
  CONSTRAINT query_execution_ck6 CHECK (round = 1 OR consistency IS DISTINCT FROM 'file')
);

-- 核对结论
CREATE TABLE verification_result (
  execution_id uuid NOT NULL,
  status text NOT NULL,
  reason_code text,
  checks jsonb NOT NULL,
  diff_sample jsonb,
  diff_expires_at timestamptz,
  baseline_hash text,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT verification_result_pk PRIMARY KEY (execution_id),
  CONSTRAINT verification_result_ck1 CHECK (status IN ('passed','failed','inconclusive','insufficient'))
);

-- 幂等记录
CREATE TABLE idempotency_record (
  user_id uuid NOT NULL,
  scope text NOT NULL,
  key text NOT NULL,
  request_hash text NOT NULL,
  status_code smallint NOT NULL,
  response jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT idempotency_record_pk PRIMARY KEY (user_id, scope, key)
);

-- 操作审计
CREATE TABLE audit_log (
  id bigint GENERATED ALWAYS AS IDENTITY,
  occurred_at timestamptz NOT NULL DEFAULT now(),
  actor_kind text NOT NULL,
  actor_id uuid,
  action text NOT NULL,
  target_kind text NOT NULL,
  target_id uuid,
  source_id uuid,
  detail jsonb NOT NULL DEFAULT '{}',
  request_id text,
  CONSTRAINT audit_log_pk PRIMARY KEY (id)
);

-- 索引
CREATE INDEX rate_counter_ix1 ON rate_counter (window_started_at); -- 清理
CREATE INDEX asset_handover_ix2 ON asset_handover (from_user_id, created_at DESC); -- 原账号的交接
CREATE UNIQUE INDEX model_entry_ix3 ON model_entry (is_default) WHERE is_default; -- 只有一个默认
CREATE INDEX model_call_ix4 ON model_call (started_at); -- 时间
CREATE INDEX model_call_ix5 ON model_call (task_id, started_at); -- 任务
CREATE UNIQUE INDEX data_source_ix6 ON data_source (name) WHERE scope = 'platform' AND deleted_at IS NULL; -- 平台来源名称唯一
CREATE UNIQUE INDEX data_source_ix7 ON data_source (owner_id, name) WHERE scope = 'personal' AND deleted_at IS NULL; -- 个人来源本人内唯一
CREATE UNIQUE INDEX structure_revision_ix8 ON structure_revision (source_id, fingerprint) WHERE status <> 'discarded'; -- 相同结构只存一份
CREATE UNIQUE INDEX business_key_confirmation_ix9 ON business_key_confirmation (table_id, structure_id) WHERE kind = 'identity' AND status = 'confirmed'; -- 每表每版一个主标识
CREATE UNIQUE INDEX business_key_confirmation_ix10 ON business_key_confirmation (table_id, target_table_id, structure_id) WHERE kind = 'reference' AND status = 'confirmed'; -- 每对表每版一个引用
CREATE INDEX relation_ix11 ON relation (source_id, from_table_id); -- 按来源查
CREATE UNIQUE INDEX source_grant_ix12 ON source_grant (user_id, source_id) WHERE revoked_at IS NULL; -- 有效授权唯一
CREATE INDEX board_ix13 ON board (owner_id, updated_at DESC, id) WHERE archived_at IS NULL; -- 我的看板
CREATE INDEX board_ix14 ON board (owner_id, archived_at DESC, id) WHERE archived_at IS NOT NULL; -- 已归档
CREATE INDEX board_ix15 ON board (source_id); -- 来源
CREATE INDEX caliber_confirmation_ix16 ON caliber_confirmation (board_id, caliber_id, confirmed_at DESC); -- 最近一次确认
CREATE INDEX version_data_binding_ix17 ON version_data_binding (file_version_id); -- 使用中的文件
CREATE INDEX version_data_binding_ix18 ON version_data_binding (source_id) WHERE state = 'held'; -- 待处理的页面
CREATE INDEX version_dependency_ix19 ON version_dependency (kind, ref_id); -- 反查
CREATE UNIQUE INDEX share_link_ix20 ON share_link (board_id) WHERE revoked_at IS NULL; -- 每个看板最多一条有效链接
CREATE INDEX share_link_ix21 ON share_link (board_id, created_at DESC); -- 看板的全部链接
CREATE INDEX share_visitor_ix22 ON share_visitor (last_seen_at); -- 清理
CREATE UNIQUE INDEX conversation_ix23 ON conversation (board_id) WHERE board_id IS NOT NULL; -- 看板唯一会话
CREATE UNIQUE INDEX conversation_ix24 ON conversation (owner_id, source_id) WHERE kind = 'admin' AND closed_at IS NULL; -- 当前管理会话唯一
CREATE UNIQUE INDEX message_ix25 ON message (conversation_id, client_message_id) WHERE client_message_id IS NOT NULL; -- 重发去重
CREATE INDEX clarification_ix26 ON clarification (conversation_id) WHERE status = 'open'; -- 未回答
CREATE INDEX admin_request_ix27 ON admin_request (source_id, created_at) WHERE status IN ('open','deferred'); -- 管理员待办
CREATE UNIQUE INDEX task_ix28 ON task (conversation_id) WHERE status IN ('queued','running','waiting_user','waiting_admin'); -- 每个会话一个活动任务
CREATE INDEX task_ix29 ON task (priority DESC, run_after) WHERE status = 'queued'; -- 领取
CREATE INDEX task_ix30 ON task (lease_expires_at) WHERE status = 'running'; -- 租约过期
CREATE INDEX task_event_ix31 ON task_event (created_at); -- 清理
CREATE UNIQUE INDEX query_execution_ix32 ON query_execution (retry_of) WHERE retry_of IS NOT NULL; -- 每轮只复核一次
CREATE INDEX query_execution_ix33 ON query_execution (board_id, plan_hash, started_at DESC); -- 看板证据
CREATE INDEX query_execution_ix34 ON query_execution (source_id, started_at DESC); -- 来源
CREATE INDEX query_execution_ix35 ON query_execution (source_id, queued_at, id) WHERE status IN ('queued','running'); -- 占用和排队
CREATE INDEX query_execution_ix36 ON query_execution (queued_at); -- 清理
CREATE INDEX verification_result_ix37 ON verification_result (diff_expires_at) WHERE diff_sample IS NOT NULL; -- 差异清理
CREATE INDEX idempotency_record_ix38 ON idempotency_record (created_at); -- 清理
CREATE INDEX audit_log_ix39 ON audit_log (target_kind, target_id, occurred_at DESC); -- 按对象查
CREATE INDEX audit_log_ix40 ON audit_log (occurred_at); -- 按时间查

-- 外键在全部表建好后添加，允许表之间互相引用
ALTER TABLE asset_handover ADD CONSTRAINT asset_handover_fk1 FOREIGN KEY (from_user_id) REFERENCES user_account (id);
ALTER TABLE asset_handover ADD CONSTRAINT asset_handover_fk2 FOREIGN KEY (to_user_id) REFERENCES user_account (id);
ALTER TABLE asset_handover ADD CONSTRAINT asset_handover_fk3 FOREIGN KEY (requested_by) REFERENCES user_account (id);
ALTER TABLE model_provider ADD CONSTRAINT model_provider_fk4 FOREIGN KEY (created_by) REFERENCES user_account (id);
ALTER TABLE model_entry ADD CONSTRAINT model_entry_fk5 FOREIGN KEY (provider_id) REFERENCES model_provider (id);
ALTER TABLE model_call ADD CONSTRAINT model_call_fk6 FOREIGN KEY (task_id) REFERENCES task (id);
ALTER TABLE model_call ADD CONSTRAINT model_call_fk7 FOREIGN KEY (model_id) REFERENCES model_entry (id);
ALTER TABLE data_source ADD CONSTRAINT data_source_fk8 FOREIGN KEY (owner_id) REFERENCES user_account (id);
ALTER TABLE data_source ADD CONSTRAINT data_source_fk9 FOREIGN KEY (current_structure_id) REFERENCES structure_revision (id);
ALTER TABLE data_source ADD CONSTRAINT data_source_fk10 FOREIGN KEY (current_file_version_id) REFERENCES source_file_version (id);
ALTER TABLE data_source ADD CONSTRAINT data_source_fk11 FOREIGN KEY (created_by) REFERENCES user_account (id);
ALTER TABLE data_source ADD CONSTRAINT data_source_fk12 FOREIGN KEY (current_file_version_id) REFERENCES source_file_content (file_version_id);
ALTER TABLE data_source ADD CONSTRAINT data_source_fk13 FOREIGN KEY (current_file_version_id, current_structure_id) REFERENCES source_file_version (id, structure_id);
ALTER TABLE source_connection ADD CONSTRAINT source_connection_fk14 FOREIGN KEY (source_id) REFERENCES data_source (id) ON DELETE CASCADE;
ALTER TABLE source_file_version ADD CONSTRAINT source_file_version_fk15 FOREIGN KEY (source_id) REFERENCES data_source (id);
ALTER TABLE source_file_version ADD CONSTRAINT source_file_version_fk16 FOREIGN KEY (uploaded_by) REFERENCES user_account (id);
ALTER TABLE source_file_version ADD CONSTRAINT source_file_version_fk17 FOREIGN KEY (deleted_by) REFERENCES user_account (id);
ALTER TABLE source_file_version ADD CONSTRAINT source_file_version_fk18 FOREIGN KEY (source_id, structure_id) REFERENCES structure_revision (source_id, id);
ALTER TABLE source_file_content ADD CONSTRAINT source_file_content_fk19 FOREIGN KEY (file_version_id) REFERENCES source_file_version (id);
ALTER TABLE structure_revision ADD CONSTRAINT structure_revision_fk20 FOREIGN KEY (source_id) REFERENCES data_source (id);
ALTER TABLE structure_revision ADD CONSTRAINT structure_revision_fk21 FOREIGN KEY (published_by) REFERENCES user_account (id);
ALTER TABLE catalog_table ADD CONSTRAINT catalog_table_fk22 FOREIGN KEY (source_id) REFERENCES data_source (id);
ALTER TABLE catalog_field ADD CONSTRAINT catalog_field_fk23 FOREIGN KEY (table_id) REFERENCES catalog_table (id);
ALTER TABLE business_key ADD CONSTRAINT business_key_fk24 FOREIGN KEY (table_id) REFERENCES catalog_table (id);
ALTER TABLE business_key ADD CONSTRAINT business_key_fk25 FOREIGN KEY (target_table_id) REFERENCES catalog_table (id);
ALTER TABLE business_key_field ADD CONSTRAINT business_key_field_fk26 FOREIGN KEY (business_key_id) REFERENCES business_key (id) ON DELETE CASCADE;
ALTER TABLE business_key_field ADD CONSTRAINT business_key_field_fk27 FOREIGN KEY (field_id) REFERENCES catalog_field (id);
ALTER TABLE business_key_field ADD CONSTRAINT business_key_field_fk28 FOREIGN KEY (target_field_id) REFERENCES catalog_field (id);
ALTER TABLE business_key_confirmation ADD CONSTRAINT business_key_confirmation_fk29 FOREIGN KEY (business_key_id) REFERENCES business_key (id);
ALTER TABLE business_key_confirmation ADD CONSTRAINT business_key_confirmation_fk30 FOREIGN KEY (structure_id) REFERENCES structure_revision (id);
ALTER TABLE business_key_confirmation ADD CONSTRAINT business_key_confirmation_fk31 FOREIGN KEY (decided_by) REFERENCES user_account (id);
ALTER TABLE business_key_confirmation ADD CONSTRAINT business_key_confirmation_fk32 FOREIGN KEY (business_key_id, table_id, kind) REFERENCES business_key (id, table_id, kind);
ALTER TABLE business_key_confirmation ADD CONSTRAINT business_key_confirmation_fk33 FOREIGN KEY (business_key_id, target_table_id) REFERENCES business_key (id, target_table_id);
ALTER TABLE relation ADD CONSTRAINT relation_fk34 FOREIGN KEY (source_id) REFERENCES data_source (id);
ALTER TABLE relation ADD CONSTRAINT relation_fk35 FOREIGN KEY (from_table_id) REFERENCES catalog_table (id);
ALTER TABLE relation ADD CONSTRAINT relation_fk36 FOREIGN KEY (to_table_id) REFERENCES catalog_table (id);
ALTER TABLE relation ADD CONSTRAINT relation_fk37 FOREIGN KEY (replaces_id) REFERENCES relation (id);
ALTER TABLE relation_key_pair ADD CONSTRAINT relation_key_pair_fk38 FOREIGN KEY (relation_id) REFERENCES relation (id) ON DELETE CASCADE;
ALTER TABLE relation_key_pair ADD CONSTRAINT relation_key_pair_fk39 FOREIGN KEY (from_field_id) REFERENCES catalog_field (id);
ALTER TABLE relation_key_pair ADD CONSTRAINT relation_key_pair_fk40 FOREIGN KEY (to_field_id) REFERENCES catalog_field (id);
ALTER TABLE relation_confirmation ADD CONSTRAINT relation_confirmation_fk41 FOREIGN KEY (relation_id) REFERENCES relation (id);
ALTER TABLE relation_confirmation ADD CONSTRAINT relation_confirmation_fk42 FOREIGN KEY (structure_id) REFERENCES structure_revision (id);
ALTER TABLE relation_confirmation ADD CONSTRAINT relation_confirmation_fk43 FOREIGN KEY (decided_by) REFERENCES user_account (id);
ALTER TABLE source_grant ADD CONSTRAINT source_grant_fk44 FOREIGN KEY (source_id) REFERENCES data_source (id);
ALTER TABLE source_grant ADD CONSTRAINT source_grant_fk45 FOREIGN KEY (user_id) REFERENCES user_account (id);
ALTER TABLE source_grant ADD CONSTRAINT source_grant_fk46 FOREIGN KEY (granted_by) REFERENCES user_account (id);
ALTER TABLE source_grant ADD CONSTRAINT source_grant_fk47 FOREIGN KEY (handover_id) REFERENCES asset_handover (id);
ALTER TABLE board ADD CONSTRAINT board_fk48 FOREIGN KEY (owner_id) REFERENCES user_account (id);
ALTER TABLE board ADD CONSTRAINT board_fk49 FOREIGN KEY (source_id) REFERENCES data_source (id);
ALTER TABLE board_draft ADD CONSTRAINT board_draft_fk50 FOREIGN KEY (board_id) REFERENCES board (id) ON DELETE CASCADE;
ALTER TABLE board_draft ADD CONSTRAINT board_draft_fk51 FOREIGN KEY (base_version_id) REFERENCES board_version (id);
ALTER TABLE board_draft ADD CONSTRAINT board_draft_fk52 FOREIGN KEY (structure_id) REFERENCES structure_revision (id);
ALTER TABLE board_draft ADD CONSTRAINT board_draft_fk53 FOREIGN KEY (file_version_id) REFERENCES source_file_content (file_version_id);
ALTER TABLE board_draft ADD CONSTRAINT board_draft_fk54 FOREIGN KEY (checked_file_version_id) REFERENCES source_file_version (id);
ALTER TABLE board_draft ADD CONSTRAINT board_draft_fk55 FOREIGN KEY (file_version_id, structure_id) REFERENCES source_file_version (id, structure_id);
ALTER TABLE board_version ADD CONSTRAINT board_version_fk56 FOREIGN KEY (board_id) REFERENCES board (id);
ALTER TABLE board_version ADD CONSTRAINT board_version_fk57 FOREIGN KEY (source_id) REFERENCES data_source (id);
ALTER TABLE board_version ADD CONSTRAINT board_version_fk58 FOREIGN KEY (structure_id) REFERENCES structure_revision (id);
ALTER TABLE board_version ADD CONSTRAINT board_version_fk59 FOREIGN KEY (file_version_id) REFERENCES source_file_version (id);
ALTER TABLE board_version ADD CONSTRAINT board_version_fk60 FOREIGN KEY (created_by) REFERENCES user_account (id);
ALTER TABLE caliber_confirmation ADD CONSTRAINT caliber_confirmation_fk61 FOREIGN KEY (board_id) REFERENCES board (id);
ALTER TABLE caliber_confirmation ADD CONSTRAINT caliber_confirmation_fk62 FOREIGN KEY (clarification_id) REFERENCES clarification (id);
ALTER TABLE caliber_confirmation ADD CONSTRAINT caliber_confirmation_fk63 FOREIGN KEY (confirmed_by) REFERENCES user_account (id);
ALTER TABLE version_data_binding ADD CONSTRAINT version_data_binding_fk64 FOREIGN KEY (version_id) REFERENCES board_version (id) ON DELETE CASCADE;
ALTER TABLE version_data_binding ADD CONSTRAINT version_data_binding_fk65 FOREIGN KEY (file_version_id) REFERENCES source_file_content (file_version_id);
ALTER TABLE version_data_binding ADD CONSTRAINT version_data_binding_fk66 FOREIGN KEY (checked_file_version_id) REFERENCES source_file_version (id);
ALTER TABLE version_data_binding ADD CONSTRAINT version_data_binding_fk67 FOREIGN KEY (version_id, source_id) REFERENCES board_version (id, source_id);
ALTER TABLE version_data_binding ADD CONSTRAINT version_data_binding_fk68 FOREIGN KEY (source_id, file_version_id) REFERENCES source_file_version (source_id, id);
ALTER TABLE version_data_binding ADD CONSTRAINT version_data_binding_fk69 FOREIGN KEY (file_version_id, structure_id) REFERENCES source_file_version (id, structure_id);
ALTER TABLE version_dependency ADD CONSTRAINT version_dependency_fk70 FOREIGN KEY (version_id) REFERENCES board_version (id) ON DELETE CASCADE;
ALTER TABLE share_link ADD CONSTRAINT share_link_fk71 FOREIGN KEY (board_id) REFERENCES board (id);
ALTER TABLE share_link ADD CONSTRAINT share_link_fk72 FOREIGN KEY (created_by) REFERENCES user_account (id);
ALTER TABLE share_link ADD CONSTRAINT share_link_fk73 FOREIGN KEY (board_id, version_id) REFERENCES board_version (board_id, id);
ALTER TABLE share_visitor ADD CONSTRAINT share_visitor_fk74 FOREIGN KEY (share_id) REFERENCES share_link (id) ON DELETE CASCADE;
ALTER TABLE conversation ADD CONSTRAINT conversation_fk75 FOREIGN KEY (board_id) REFERENCES board (id);
ALTER TABLE conversation ADD CONSTRAINT conversation_fk76 FOREIGN KEY (source_id) REFERENCES data_source (id);
ALTER TABLE conversation ADD CONSTRAINT conversation_fk77 FOREIGN KEY (owner_id) REFERENCES user_account (id);
ALTER TABLE conversation ADD CONSTRAINT conversation_fk78 FOREIGN KEY (model_id) REFERENCES model_entry (id);
ALTER TABLE message ADD CONSTRAINT message_fk79 FOREIGN KEY (conversation_id) REFERENCES conversation (id) ON DELETE CASCADE;
ALTER TABLE message ADD CONSTRAINT message_fk80 FOREIGN KEY (task_id) REFERENCES task (id);
ALTER TABLE question_item ADD CONSTRAINT question_item_fk81 FOREIGN KEY (conversation_id) REFERENCES conversation (id) ON DELETE CASCADE;
ALTER TABLE question_item ADD CONSTRAINT question_item_fk82 FOREIGN KEY (message_id) REFERENCES message (id);
ALTER TABLE clarification ADD CONSTRAINT clarification_fk83 FOREIGN KEY (conversation_id) REFERENCES conversation (id) ON DELETE CASCADE;
ALTER TABLE clarification ADD CONSTRAINT clarification_fk84 FOREIGN KEY (task_id) REFERENCES task (id);
ALTER TABLE clarification ADD CONSTRAINT clarification_fk85 FOREIGN KEY (answered_by) REFERENCES user_account (id);
ALTER TABLE admin_request ADD CONSTRAINT admin_request_fk86 FOREIGN KEY (source_id) REFERENCES data_source (id);
ALTER TABLE admin_request ADD CONSTRAINT admin_request_fk87 FOREIGN KEY (task_id) REFERENCES task (id);
ALTER TABLE admin_request ADD CONSTRAINT admin_request_fk88 FOREIGN KEY (table_id) REFERENCES catalog_table (id);
ALTER TABLE admin_request ADD CONSTRAINT admin_request_fk89 FOREIGN KEY (from_table_id) REFERENCES catalog_table (id);
ALTER TABLE admin_request ADD CONSTRAINT admin_request_fk90 FOREIGN KEY (to_table_id) REFERENCES catalog_table (id);
ALTER TABLE admin_request ADD CONSTRAINT admin_request_fk91 FOREIGN KEY (requested_by) REFERENCES user_account (id);
ALTER TABLE admin_request ADD CONSTRAINT admin_request_fk92 FOREIGN KEY (relation_id) REFERENCES relation (id);
ALTER TABLE admin_request ADD CONSTRAINT admin_request_fk93 FOREIGN KEY (handled_by) REFERENCES user_account (id);
ALTER TABLE task ADD CONSTRAINT task_fk94 FOREIGN KEY (conversation_id) REFERENCES conversation (id) ON DELETE CASCADE;
ALTER TABLE task ADD CONSTRAINT task_fk95 FOREIGN KEY (source_id) REFERENCES data_source (id);
ALTER TABLE task ADD CONSTRAINT task_fk96 FOREIGN KEY (created_by) REFERENCES user_account (id);
ALTER TABLE agent_checkpoint ADD CONSTRAINT agent_checkpoint_fk97 FOREIGN KEY (conversation_id) REFERENCES conversation (id) ON DELETE CASCADE;
ALTER TABLE agent_checkpoint ADD CONSTRAINT agent_checkpoint_fk98 FOREIGN KEY (task_id) REFERENCES task (id);
ALTER TABLE agent_checkpoint ADD CONSTRAINT agent_checkpoint_fk99 FOREIGN KEY (structure_id) REFERENCES structure_revision (id);
ALTER TABLE task_event ADD CONSTRAINT task_event_fk100 FOREIGN KEY (task_id) REFERENCES task (id) ON DELETE CASCADE;
ALTER TABLE task_event ADD CONSTRAINT task_event_fk101 FOREIGN KEY (message_id) REFERENCES message (id) ON DELETE CASCADE;
ALTER TABLE query_execution ADD CONSTRAINT query_execution_fk102 FOREIGN KEY (user_id) REFERENCES user_account (id);
ALTER TABLE query_execution ADD CONSTRAINT query_execution_fk103 FOREIGN KEY (share_id) REFERENCES share_link (id);
ALTER TABLE query_execution ADD CONSTRAINT query_execution_fk104 FOREIGN KEY (task_id) REFERENCES task (id);
ALTER TABLE query_execution ADD CONSTRAINT query_execution_fk105 FOREIGN KEY (board_id) REFERENCES board (id);
ALTER TABLE query_execution ADD CONSTRAINT query_execution_fk106 FOREIGN KEY (version_id) REFERENCES board_version (id);
ALTER TABLE query_execution ADD CONSTRAINT query_execution_fk107 FOREIGN KEY (source_id) REFERENCES data_source (id);
ALTER TABLE query_execution ADD CONSTRAINT query_execution_fk108 FOREIGN KEY (structure_id) REFERENCES structure_revision (id);
ALTER TABLE query_execution ADD CONSTRAINT query_execution_fk109 FOREIGN KEY (file_version_id) REFERENCES source_file_version (id);
ALTER TABLE query_execution ADD CONSTRAINT query_execution_fk110 FOREIGN KEY (retry_of) REFERENCES query_execution (id) ON DELETE CASCADE;
ALTER TABLE verification_result ADD CONSTRAINT verification_result_fk111 FOREIGN KEY (execution_id) REFERENCES query_execution (id) ON DELETE CASCADE;
ALTER TABLE idempotency_record ADD CONSTRAINT idempotency_record_fk112 FOREIGN KEY (user_id) REFERENCES user_account (id) ON DELETE CASCADE;
