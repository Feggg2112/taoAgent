# tao-agent-build

- 角色：开发
- 人员：Rina
- 模块：`apps/server`、`apps/studio`、`deploy/tao`
- 里程碑：05-tao-agent
- 关联：T-01 至 T-31，见[任务进度](../../develop/任务进度.md)
- 临时分工：Jove 于 2026-12-28 指定本会话为开发总负责人，允许并行子任务。主会话维护公共底座、迁移、依赖锁、容器配置、集成入口和文档，子任务各有互不重叠的可写范围，只交付代码与自检证据，由主会话复核。仅本次开发有效
- 跳过环节：产品、设计（需求、技术说明和视觉稿已交付，缺项由开发随功能补齐）

## 2026-12-28 00:25 T-01 工程骨架、平台库与四库对账探针

- 分支：feature/rina
- 状态：进行中｜骨架、平台库迁移、导入规则、网络隔离和四库探针对账已自检｜待办：契约、前端骨架和第一批后端、前端子任务正在并行｜下一负责人：开发总负责人

### 过程

1. Jove 确认进入正式开发，按[开发任务](../../开发任务.md)从 T-01 开始。
2. 新建 `apps/server`，依赖在 Linux 镜像里解析并锁定。平台库用 PostgreSQL 18，建表语句由数据字典转换得到，共 41 张表、112 个外键、40 个索引，与设计阶段的检查数量一致。
3. 公共底座：编号、错误代码、加密、幂等、限速、加密游标、文件存储、同事务事件和访问检查登记。
4. 本机编排独立成 `docker-compose.tao.yml`，Web 只在没有外网出口的网络里，源库经 `source-gateway` 按名单转发。
5. 三类定义的结构模型按协议写成，文档里的四份完整示例读入再写回，内容不变。
6. 补齐四库逐区对账：按区域名对齐，逐区比较订单数和订单号校验和，再横向比较四库，任何不符都逐行列出并以退出码 1 结束。
7. 实现中补充的约定登记在[任务进度 · 实现中补充的约定](../../develop/任务进度.md#实现中补充的约定)，并同步了接口契约、架构设计和协议文档。

### 改动文件

- `apps/server/`：`pyproject.toml`、`uv.lock`、`Dockerfile`、`.importlinter`、`bin/dev`、`tao/{settings,common,schema,definitions}`、各模块的表映射和接口签名、`tao/query/{reconcile.py,management}`、`tests/`
- `deploy/tao/`、`docker-compose.tao.yml`
- `docs/milestones/05-tao-agent/`：`接口契约.md`、`架构设计.md`、`develop/shared/查询与页面协议.md`、`develop/工程约定.md`、`develop/任务进度.md`

### 检查结果

| 检查 | 结果 | 类别 |
| --- | --- | --- |
| Linux 镜像（arm64，Python 3.13.11）内安装全部依赖，四种驱动连接样本库 | 四库都读出 141,010 单 | 探针 |
| Web 镜像内查找模型 SDK 与 agent 包 | 都不存在 | 实测 |
| Web 容器访问外网，经网关访问四个源库 | 外网不可达，四个端口可达 | 实测 |
| 平台库迁移，设置两个应用账号 | PostgreSQL 18 上成功 | 实测 |
| 应用账号更新 `board_version`、`audit_log`、`caliber_confirmation`，改表结构 | 都被数据库拒绝 | 单元测试 |
| 表结构与数据字典逐列比对，表映射与表结构比对 | 一致 | 单元测试 |
| 故意写入七种违规导入 | 全部使检查失败 | 实测 |
| 跨模块登记不全时启动 Web | 拒绝启动并列出缺少的项 | 实测 |
| 四库逐区对账 | 4 库 × 4 区一致，退出码 0；基准改动 1 后退出码 1 | 探针，不是应用实测 |

锁定的主要版本：Django 6.1.4、Django Ninja 1.8.0、Pydantic 2.14.4、SQLAlchemy 2.1.10、psycopg 3.3.11、PyMySQL 1.2.4、mssql-python 1.20.0、DuckDB 2.0.1、Pydantic AI 2.84.0、python-calamine 0.11.0、PyArrow 27.0.0、cryptography 51.0.1、uvicorn 0.58.0。

### 自检结果

- 单元测试 22 项通过：公共底座、平台库结构、三类定义示例、四库连通和对账规则。
- 没有修改样本库、旧应用和 `tools/sales`，没有提交或推送。
- 未验证：x86 镜像、真实模型、应用层的四库对账。

## 2026-12-28 00:33 子任务中断后分批重启

- 分支：feature/rina
- 状态：进行中｜底座保持自检通过｜待办：契约、前端骨架和先行五组后端已重启，尚未交付｜下一负责人：开发总负责人

### 过程

- 22 个并行子任务在交付前被中断，没有产生可复核的成果。留下的接口结构文件保留，由接手的子任务核对补齐。
- 改为按依赖分批，每批不超过 10 个，复核通过再开下一批。测试容器同时最多 4 个、每个限 768 MB，避免挤占样本库的内存。

### 改动文件

- `apps/server/bin/dev`、`apps/server/Dockerfile`、`apps/server/README.md`、`Makefile`、`.github/workflows/ci.yml`
- `docs/milestones/05-tao-agent/develop/任务进度.md`、本日志

### 检查结果

- 公共底座、平台库结构和对账规则的单元测试重跑通过，编排文件有效。
- 导入检查已写进镜像构建，但重建被中断，这一项未验证。

### 自检结果

- 没有提交、推送，没有改动样本库和旧应用。

## 2026-12-28 00:45 应 Jove 要求暂停开发

- 分支：feature/rina，基线 6ae1eda，全部改动未提交
- 状态：已暂停｜底座自检通过，四组子任务交付、五组停在半成品｜待办：按[任务进度 · 恢复开发从这里开始](../../develop/任务进度.md#恢复开发从这里开始)继续｜下一负责人：开发总负责人，等 Jove 通知恢复

### 过程

1. 停止两批共九组子任务。停止前已交付四组：三组接口契约，以及账号与审计的后端。
2. 没有交付的五组是前端骨架、数据源接入、目录与关系、查询编译、定义与口径。它们写到一半的文件保留在工作区，没有复核，不能当作完成。
3. 复跑测试时发现账号组用例失败。根因是主会话写的公共结构 `ApiModel` 设了 `from_attributes=False`，与 Ninja 1.8 冲突，所有带结构的请求和响应都会失败。因为已要求停下，只在临时副本里验证了改法，没有改工作区代码。
4. 四组交付报告的契约决定、风险和未完成项整理成[子任务交付与待同步契约](../../develop/子任务交付与待同步契约.md)，尚未逐条复核。
5. 停止本会话启动的平台库、源库网关和测试库容器，数据卷保留。四个样本库没有动，仍在运行。

### 改动文件

- 已交付、待复核：`apps/server/tao/api/routes/`、`apps/server/tao/api/schemas/`、`apps/server/tao/accounts/`、`apps/server/tao/audit/service.py`、`apps/server/tests/test_accounts_*.py`
- 半成品：`apps/server/tao/sources/{drivers,snapshot}.py`、`apps/server/tao/catalog/{resolve,evidence,snapshot}.py`、`apps/server/tao/query/{tree,calibers}.py`、`apps/server/tao/definitions/`、`apps/studio/`
- 前端骨架改动的根目录文件：`pnpm-lock.yaml`、`pnpm-workspace.yaml`
- 文档：里程碑 `README.md`、`docs/milestones/README.md`、`develop/任务进度.md`、`develop/子任务交付与待同步契约.md`、本日志

### 检查结果

| 检查 | 结果 |
| --- | --- |
| 账号组单元测试，工作区现状 | 未通过。46 项中 21 项失败、4 项错误，原因见过程第 3 条 |
| 同一组测试，临时副本改为 `from_attributes=True` | 46 项通过 |
| 底座、平台库结构、定义示例和对账规则，共 22 项 | 20 项通过，2 项需要样本库，本次跳过 |
| `manage.py check`、`ruff check`、八条导入规则 | 通过 |
| `ruff format --check` | 未通过，半成品里有文件未整理格式 |
| 前端类型检查 | 未通过，缺登录注册页、无权访问页和模拟服务，另有一处路由类型错误 |
| OpenAPI 导出 | 127 个接口，其中 118 个还没有实现 |

### 自检结果

- 无 AI 闭环不能运行，没有可打开的页面。四库应用实测、前端构建、镜像内的导入检查、新增的 CI 任务都没有验证。
- 没有提交、推送，没有改动样本库、`tools/sales` 和旧应用代码。


## 2026-12-28 01:22 R-01 至 R-06 恢复解阻、五组续做复核与三镜像验证

- 分支：feature/rina，全部改动未提交
- 状态：进行中｜R-01 至 R-06 全部自检通过（T-01/T-02/T-04/T-06/T-08、T-03 后端+登录注册、T-05 后端）｜待办：已启动 Batch 2（T-07/T-09/T-10/T-11/T-18/T-19/T-26 及核心管理与业务前端页），冲刺无 AI 闭环｜下一负责人：开发总负责人

### 过程

1. 按交接材料恢复本机 `db`、`source-gateway` 容器，复现并修正 `apps/server/tao/api/schemas/common.py` 中 `ApiModel` 的 `from_attributes=True`，验证 `extra="forbid"` 仍拦截未知字段；账号组 46 项与底座/结构/定义/对账 20 项单测全部通过（R-01、R-02）。
2. 逐条审查三组契约交付并同步至[接口契约](../../接口契约.md)及 01–09 技术说明：补齐 `system` 的 `operation_id`、`deps.if_match_tag`、`common/idempotency.py` `secret_fingerprint`、`CatalogTableView.physical_schema`、`ShareBindingUpdate`/`HandoverRequest` 互斥校验与 `sources.py` `Idempotency-Key` 必填声明；重导出 106 路径 / 127 操作 OpenAPI 与 JSON Schema 并生成前端 `schema.d.ts`（R-03）。
3. 提取公共真实库基类 `tests/support.py`，并行推进并主会话复核集成五组工作（R-04、R-05）：
   - 前端骨架与模拟服务：修复路由类型错误，补齐登录/注册页（P-01/P-02）、无权访问页（P-05）与完整 MSW 模拟服务（`VITE_MOCK=1` 可运行）。
   - 数据源接入（T-04）：实现四库驱动、加密凭据、只读权限探针（不尝试写入）、系统目录结构读取、只读/快照会话与跨线程取消、DuckDB 沙箱及 10 个平台数据库来源路由。
   - 目录与关系（T-05 后端）：实现结构登记与两阶段安全发布、业务/管理/AI 三视图（`ai_view` 零导入 `models`/`sources` 并过滤泄密注释）、开放范围预览与同事务撤权事件、业务标识/关系识别与确认及全部 28 个目录路由。
   - 查询编译与适配器（T-06）：实现计划业务校验、计算树、PG/MySQL 适配器（精确文本、除零安全、MD5 前 14 位校验和、5 周期时区归并）、独立基准与 `combined`/`split` 往返、精确十进制 `judge` 与 `assemble`。
   - 三类定义与口径说明（T-08）：补全全部规则与对象定位、`CROSS_SOURCE`、主次版本升级流水线、口径说明与变更失效差异，并交付前端 `src/protocol/` Ajv 校验器。
4. 主会话补充 20 条审计动作中文标签与前端 `motion.ts` 兼容守卫，完成全量静态检查、单测与 PG/MySQL/MSSQL/Doris 真实只读样本测试，随后重建并校验 `tao-agent-web`、`tao-agent-worker`、`tao-agent-proxy` 三个运行镜像（R-06）。

### 改动文件

- 后端主会话：`apps/server/tao/api/schemas/{common,catalog,sharing,handover}.py`、`apps/server/tao/api/routes/{system,sources,query}.py`、`apps/server/tao/api/deps.py`、`apps/server/tao/common/idempotency.py`、`apps/server/tao/audit/service.py`、`apps/server/tests/{support,test_contracts}.py`
- 后端模块交付：`apps/server/tao/sources/`、`apps/server/tao/catalog/`、`apps/server/tao/query/{tree,plan_check,compiled,calibers}.py`、`apps/server/tao/query/adapters/`、`apps/server/tao/definitions/`、`apps/server/tao/api/routes/{sources,catalog}.py`、`apps/server/tests/test_{sources_db,catalog,query_compile,definitions_check,calibers}.py`
- 前端交付：`apps/studio/src/contract/*`、`apps/studio/src/api/schema.d.ts`、`apps/studio/src/lib/motion.ts`、`apps/studio/src/router/*`、`apps/studio/src/features/accounts/*`、`apps/studio/src/mocks/*`、`apps/studio/src/protocol/*`
- 文档：`docs/milestones/05-tao-agent/接口契约.md`、`develop/features/01`–`09`、`develop/子任务交付与待同步契约.md`、`develop/任务进度.md`、本日志

### 检查结果

| 检查 | 结果 | 类别 |
| --- | --- | --- |
| `make lint-server`（ruff check / format / lint-imports 8 契约 / export_contract --check） | 全部通过（174 文件已格式化，199 文件 752 依赖 8/8 保持） | 静态检查 |
| `TAO_SAMPLES=pg,my` 全量后端单测（`tests`） | 184/184 通过（含 PG 16 / MySQL 8.4 连接探测、17 表结构读取、141,010 订单取数、四份示例编译与独立核对） | 单测 + 真实只读样本 |
| `TAO_SAMPLES=pg,my,ms,doris` `tests.test_sources_db` | 18/18 通过（四库只读探测、17 表读取、Doris DUP 过滤与 141,010 订单取数） | 真实只读样本 |
| `@tao/studio` typecheck / test / build / eslint | typecheck 0 错误；5 文件 46 项 Vitest 通过；正式与 `VITE_MOCK=1` 构建通过；eslint 0 error | 单测 + 构建 |
| `docker compose -f docker-compose.tao.yml build web worker proxy` | 三个镜像全部构建通过；构建期 `lint-imports` 8/8；Web 无 `tao/agent` 与模型 SDK；Worker 含 `agent`/`pydantic_ai`；Proxy 含前端产物 | 镜像实测 |

### 自检结果

- 已完成 R-01 至 R-06；无 AI 闭环尚缺 T-07 查询执行、T-09 渲染器、T-10 看板草稿版本与核心功能页面（已进入 Batch 2 并行实施）。
- 未修改样本库、`tools/sales` 与旧应用 `apps/api`、`apps/web`；未 commit、未 push、未发布部署。


## 2026-12-28 02:45 Batch 2–3 全模块集成、无 AI 闭环、四库应用级对账、性能与故障自检完成

- 分支：feature/rina，全部改动未提交
- 状态：已完成（开发阶段主功能全量自检通过）｜R-01 至 R-07 及 T-01 至 T-22、T-24 至 T-29、T-31 全部开发自检通过，127 个 API 路由已全部实装（0 占位桩）｜待办：T-30 视觉集中调优（不阻塞验收）；T-23 正式 E2E 与验收交独立测试角色｜下一负责人：用户决策 / 测试角色

### 过程

1. **Batch 2（无 AI 闭环、任务队列、分享、渲染器与核心页面）**：
   - 后端完成查询执行与审计（T-07：`tao/query/{queue,execute,audit_view,service}.py`）、看板/草稿/门禁/规划器（T-10：`tao/query/planner.py`、`tao/boards/{hooks,binding,gate,service}.py`，主会话将 `plan_hash` 统一到 `tao/query/execute.py` 单一实现并修正 `confirm_caliber` ID 编码及声明外键自动成立引用键）、任务队列/租约/SSE/Worker 主循环（T-11：`tao/tasks/`、`tao/conversations/`、`tao/worker/`）、只读分享与触发器守卫（T-18：`tao/sharing/`）。
   - 前端完成 11 组件/5 状态画布渲染器与依据抽屉（T-09：`src/renderer/`）、看板列表/草稿/运行页、执行审计抽屉、分享弹窗/我的分享/访客只读页、数据源管理与目录四页签配置台、SVG 关系图（T-26）及用户与治理审计页（P-25/P-26）。
   - 新增 `tests/test_no_ai_closed_loop.py`，在模型与 Worker 均关闭下通过真实 HTTP 接口在 PostgreSQL 16.15 与 MySQL 8.4.13 样本上跑通完整取数、独立核对、筛选联动、下钻、确认口径、保存不可变版本、刷新与重开，`ModelCall.count() == 0`、`worker_heartbeat == 0`、全部 `query_execution.process == "web"`。
2. **Batch 3（四库对账、文件/DuckDB、AI 配置与双助手、Vercel AI SDK 对话前端、低代码编辑器与资产交接）**：
   - 后端完成 SQL Server 2022 / Doris 3.0.8 方言适配器与 `manage.py reconcile_sources --app` 四库逐区应用级对账（T-22）；Excel（`.xlsx`/BIFF8 `.xls`）/CSV 受限子进程解析转 Parquet、DuckDB 适配器、换版试算与个人文件/安全删除（T-16/T-25/T-27/T-28）；AI 供应商/模型配置、唯一外呼出口 `tao/agent/outbound.py`、双助手内核与管理员待办（T-12/T-13/T-15/T-24）；单事务原子资产交接（T-31）。
   - 前端在 `apps/studio` 锁定安装 `ai@^7.1.20` 与 `@ai-sdk/vue@^4.0.210`，完成对话轨（`ChatRail.vue` + 自定义 `TaoChatTransport` 消费 8 种 `data-*` 事件与断线原地覆盖）、新建看板首页、模型管理页、个人文件与换版/引用处置页、三栏低代码编辑器（Pinia Store + `@/protocol` 实时校验 + 412 冲突保护）及资产交接弹窗/记录页。
   - 主会话完成全量跨模块集成：激活全部 6 类查询引擎适配器、注册全部 5 类 Worker 内置任务（`introspect`、`file_parse`、`model_probe`、`business_turn`、`admin_turn`）、补齐 17 条 Batch 3 审计中文标签与目录级 Parquet 清理；前端完成 `BoardDraftView`（挂载 `LowCodeEditor` + 业务 `ChatRail`）、`AdminSourceConsoleView`（挂载管理员数据源助手 `ChatRail`）与 `AdminUsersView`（挂载 `HandoverDialog`）跨页集成。
3. **镜像复验中发现并修复 Web 启动依赖耦合**：
   - 实际启动重建后的 `tao-agent-web` 生产镜像时，发现 `tao/sources/files/runner.py` 顶层导入 `parser.py` 引发 `ModuleNotFoundError: No module named 'pyarrow'`（`pyarrow`/`python-calamine` 按设计仅装于 Worker 依赖组）。
   - 主会话将 `PARSER_VERSION` 下沉至零依赖的 `tao/sources/files/__init__.py`，并将 `parser.py` 中的 `pyarrow`/`python_calamine` 改为按需延迟导入；重建后 Web 镜像在零 `tao/agent`、零模型 SDK、零 `pyarrow`/`python-calamine` 下正常启动并进入 `healthy`。
4. **T-20 故障演练与 T-21 性能实测**：
   - 整理全套自动化故障触发验证覆盖架构设计所列故障面；在四库 141,010 订单样本上实测单计划/双计划整页耗时、PostgreSQL 1/2/4 并发耗时与 20,000 行 CSV 转 Parquet 耗时，结果记入[四库实测记录](../../develop/四库实测记录.md#九2026-12-28-应用层四库逐区自动对账与-14-万订单耗时补充开发自检)。

### 改动文件

- 后端新增/集成：`apps/server/tao/{query,boards,tasks,conversations,worker,sharing,aiconfig,agent,handover,sources/files}/`、`apps/server/tao/api/routes/{query,boards,conversations,sharing,models,handover,sources}.py`、`apps/server/tao/audit/service.py`、`apps/server/tao/common/files.py`、`apps/server/tests/test_{query_exec,boards,tasks_worker,sharing,no_ai_closed_loop,four_db_adapters,files,aiconfig_and_agent,handover}.py`
- 前端新增/集成：`apps/studio/package.json`、`pnpm-lock.yaml`、`apps/studio/src/{renderer,editor}/`、`apps/studio/src/features/{boards,sharing,evidence,sources,catalog,accounts,chat,models,handover}/`、`apps/studio/src/layouts/SidebarNav.vue`、`apps/studio/src/mocks/handlers.ts`
- 文档：`docs/milestones/05-tao-agent/{README.md,develop/任务进度.md,develop/四库实测记录.md}`、`docs/milestones/README.md`、本日志

### 检查结果

| 检查 | 结果 | 类别 |
| --- | --- | --- |
| `make lint-server`（ruff check / format / lint-imports / export_contract --check） | 全部通过（216 文件已格式化；246 文件 1,388 依赖 **8/8 契约保持**；契约导出无漂移） | 静态检查 |
| `TAO_SAMPLES=pg,my,ms,doris TAO_BUSINESS_NOW=2026-12-26T12:00:00 manage.py test tests` | **304/304 全部通过**（69.5s，0 失败 0 错误，覆盖 4 库真实只读样本、无 AI 闭环、200 任务双 Worker 接管、20 线程分享并发、文件解析/DuckDB、双助手与交接回退重试） | 单测 + 真实只读样本 |
| `TAO_SAMPLES=pg,my,ms,doris manage.py reconcile_sources --app` | **退出码 0，4 库 × 4 区逐项一致**（华东 577/502032.48/19925143377196969306、华北 595/531019.99/21884980469138022411、华南 553/490704.94/19816240734910747752、西南 585/530358.46/22076443069522137791）；缺区或差异测试均非零失败 | 真实四库应用级对账 |
| `@tao/studio` typecheck / test / build / eslint | `vue-tsc --noEmit` 0 错误；**20 文件 110 项 Vitest 全过**；`vite build` 通过；`eslint apps/studio/src` **0 错误 0 告警** | 前端单测（MSW 模拟）+ 构建 |
| 三镜像重建与隔离验证（`tao-agent-web`、`tao-agent-worker`、`tao-agent-proxy`） | 全部构建通过；Web 无 `tao/agent`、无模型 SDK、无 `pyarrow`/`python-calamine` 且构建期 `lint-imports` 8/8；Worker 注册全部 5 类内置任务并含 `pydantic_ai` | 镜像实测 |
| 现场无 Worker 运行栈（`http://127.0.0.1:8780`） | `db`/`source-gateway`/`web`/`proxy` 运行正常（`web` healthy，Worker 故意停用）；`/` 返回前端 HTML，`/api/v1/system/status` 返回 `worker.online=false, model.available=false, pages.available=true`，`/api/v1/session` 正常签发 CSRF | 容器运行实测 |
| T-21 141,010 单查询与并发耗时、20k 行 CSV 耗时 | 双计划整页：PG 984.6ms / MySQL 879.5ms / SQL Server 1056.6ms / Doris 219.8ms；PG 6 次并发（1/2/4 并发）墙钟 2441 / 1241 / 853ms；20k 行 CSV 转 Parquet 6.43s | 真实样本耗时实测 |

### 自检结果与边界声明

- **区分验证级别**：
  - 真实只读验证：四库连接/只读探针/17 表结构读取/四份示例计划执行核对/应用级四库逐区对账/PG 与 MySQL 无 AI 闭环/14 万单耗时/三镜像隔离与 `127.0.0.1:8780` 实时访问。
  - 模拟验证：前端 110 项 Vitest（基于 MSW 模拟与自定义 `streamFetch`）、AI 对话与探活逻辑（模拟模型响应，未接入外网真实模型密钥）、真实写入并发（通过窗口模拟而非修改样本库）。
  - 尚未验收：T-23 正式 E2E 与十二组矩阵验收须交由独立测试角色执行；T-30 视觉集中调优尚未开始。
- **环境说明**：本机 Docker VM 总内存 7.75 GiB，四套样本库常驻占约 5.93 GiB；同时运行应用栈与全量四库压测时，Doris BE 曾短时触及 204.8 MB 低水位线，建议测试阶段为 Docker VM 预留 ≥10 GiB 内存或按需分库压测。
- 未修改样本库、`tools/sales` 与旧应用 `apps/api`、`apps/web`；未删除数据卷；未 `git commit`、未 `git push`、未发布部署。

## 2026-12-28 06:22 第五期团队开发入口与交付检查

- 分支：feature/rina
- 状态：按 Jove 本次授权提交并推送，未归档。后续由开发处理 T-30，独立测试负责 T-23。
- 过程与改动：核对启动脚本、管理员命令、依赖与代理，更新 README.md、docs/README.md、apps/server/README.md，补充 .dockerignore 和 .gitignore。随本期前后端、部署、CI、Makefile、工作区清单与锁、里程碑文档及日志一起交付。
- 检查结果：从暂存区导出干净副本，生成临时密钥、Compose 配置解析通过。检查暂存路径与敏感内容，排除本机密钥、缓存和业务数据。
- 自检结果：联网安装锁定依赖后 Studio 类型检查与构建通过，存在超过 500 kB 的分包提示。make lint-server 通过，含 8 条导入规则与契约检查。本步未启动整套服务、创建实际账号或重跑全量测试。
