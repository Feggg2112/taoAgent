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

## 2026-12-28 06:42 本机独立开发环境

- 开发 Rina，分支 feature/rina。Jove 指定直接开发，需求明确且不改变界面，跳过产品、设计。未提交或推送。
- 文件清单：根 README.md、tao-local、tao-local.cmd、tools/tao_local.py、tools/tao_windows_service.py、apps/studio/vite.config.ts、apps/server/tao/tasks/notify.py、apps/server/tao/sources/files/runner.py、apps/server/tests/test_local_runtime.py、本期开发任务.md 和本日志。接口未变，Docker 编排未改。
- 过程：按系统用户和仓库路径隔离 PostgreSQL、任务、上传文件、密钥和账号。脚本同步锁定依赖，创建数据库并迁移，分别配置 Web 与 Worker 角色。发现原有 Vite 占用 5180 且项目启动锁阻止共存，给本地环境单独缓存和端口，保留原服务。为 Windows 改用可由 select 等待的套接字，解析器按平台处理 POSIX 资源限制，后台服务通过停止标记进入中断处理。
- 检查结果：sh -n、git diff --check、变更 Python 文件 Ruff 检查、Studio vue-tsc --noEmit 通过。运行数据在仓库外，虚拟环境和 Vite 缓存命中忽略规则。
- 自检结果：macOS arm64 安装 uv 0.14.0、Python 3.13.18、Node.js 24.19.0、pnpm 12.3.4、PostgreSQL 18.7 及项目依赖。Django tests.test_local_runtime 4 项通过。真实迁移、重复启动、连续停止、重启复用、Worker 心跳、首页和健康检查、带 Origin 与 CSRF 的代理登录、会话读取及注销通过。主环境保留运行。用户目录与项目路径均含空格的临时副本复用 Python 下载缓存，重新安装工具和项目依赖、避让端口、建库、启动、检查和停止成功，已清理。
- Windows x64 仅交叉检查 uv 发布包校验值与布局、PostgreSQL 三个程序及 Node/npm 路径、Python 3.13 工具依赖和后端 73 个依赖的 Windows 二进制解析。未实机执行，文件解析没有 POSIX 资源上限。未跑全量、正式 E2E、外部业务库或真实模型。
- 待验证｜Mac 开发自检通过，README 已更新｜Windows 原生安装、启停和异常恢复待实测｜下一负责人为独立测试，按 T-23 回归。

## 2026-12-28 07:21 第五期 T-30 工作区与画布调优

- 开发 Rina，分支 feature/rina，模块 Studio P-06、P-07、P-11。Jove 指定直接开发，沿用第五期定稿和页面覆盖清单，跳过产品、设计。按追加意见取消保存阻断横条及占位。
- 进入草稿默认展开业务助手，三轨互斥可收起，合并顶栏，画布复用组件渲染，选中后展开属性栏。支持同一修订内的本地撤销重做、三类定义查看、全屏预览及 Esc 返回。阻断时仅从保存位置打开原因和处理操作，服务端门禁、接口契约不变。保持原有手动保存草稿。
- 文件清单（apps/studio/src 下）：layouts/AppShell.vue、features/boards/BoardDraftView.vue 和 boards.test.ts、features/chat/ChatRail.vue 和 ModelComposer.vue、editor/LowCodeEditor.vue、EditorLeftSidebar.vue、EditorCanvas.vue、types.ts、editor.test.ts、renderer/BoardRenderer.vue 和 types.ts，以及本日志。保留已有本地启动和样本变更。
- 检查结果：git diff --check、vue-tsc --noEmit、Vite 临时目录生产构建通过，存在压缩后超过 500 kB 的分块警告。tao-local status 确认原 5181 服务运行。
- 自检结果：Studio 现有测试入口增量执行 editor/editor.test.ts、features/boards/boards.test.ts、features/chat/chat.test.ts 和 renderer，7 文件 37 项通过。模拟 DOM 报 Canvas getContext 未实现，另在独立 Chromium 模拟页面检查实际图形。1440×900 三项阻断空草稿页签栏顶边 y=54，Enter 展开原因、Esc 关闭，切轨、预览、退出、280px 属性栏和 390×844 侧栏已查看。三项阻断用浏览器内临时模拟数据，不涉及用户 Excel。截图另交 Jove。
- 待验证｜独立测试按 T-23 回归真实文件、助手响应、保存与重开、不同主题和移动实机。未执行正式 E2E 或全量测试，未提交、未推送。

## 2026-12-28 07:30 第五期 T-30 新建看板首页与业务助手底栏

- 开发 Rina，分支 feature/rina，模块 Studio P-03、P-06、P-07。Jove 追加同轮修正，对照第五期定稿和 D-18，跳过产品、设计。保留此前的工作区调整，不修改服务端与接口。
- 文件清单（apps/studio/src 下）：features/chat/NewBoardHomeView.vue、ModelComposer.vue、ChatRail.vue、chat.test.ts，features/sources/FileUploadDialog.vue，layouts/SidebarNav.vue，以及本日志。
- 过程：恢复首页斜纹、聚拢动画、两段标题、三档输入状态、加号单源菜单，上传走已有选文件校验、解析和差异核对。统一底部控件排列，首页 78px 输入区，工作区 58px。模型只取启用项，空列表、未指定默认项、请求失败分别提示，切换时同步模型与可用档位，保存失败恢复服务端设置。
- 上下文容量使用 ModelOption.context_window，无完整用量时用窗口图标查看配置。历史或流式 data-usage 有真实输入量和有效总量才画环，缓存缺失时隐藏。业务助手上次请求的统计与当前模型配置分开标明，首页不估算使用量。模型不开放推理档位时隐藏，原因见窗口详情。
- 检查结果：git diff --check、vue-tsc --noEmit、Vite 临时目录生产构建通过，仍有大于 500 kB 的分块提示。本机 5181 服务正常。开发自检结果：Studio 现有入口增量覆盖 editor/editor.test.ts、features/boards/boards.test.ts、features/chat/chat.test.ts、renderer 和 features/sources/files.test.ts，8 文件 44 项通过，测试环境仍提示未实现 Canvas getContext。
- Chromium 隔离模拟页面 1440×900 首页控件中心 y=847、工作区 y=867，390×844 未选来源首页 y=805、工作区 y=811，已选来源时窄屏胶囊单独换行。使用临时模拟历史用量查看窗口、进度和缓存详情，无真实账号操作。未跑全量及正式 E2E。
- 待验证｜交独立测试回归真实账号模型能力、供应商用量、文件上传解析及首发、移动实机。未提交或推送。

## 2026-12-28 07:37 业务助手提交计划纠错

- 开发，Rina，feature/rina，05-tao-agent，apps/server。跳过产品、设计，修复内部工具与既有分析定义不一致，无对外 API 变动。
- 过程与文件（apps/server 下）：tao/agent/business.py 从 Analysis 生成工具参数，补充口径、查表、纠错指令，按轮拦截重复无效提交和超限执行。tao/catalog/ai_view.py 为可见表提取当前结构完整可见的已确认 identity。describe_tables 提供 source、grain。tao/worker/jobs/agent_turn.py 仅用看板记录回填确认，按阶段反馈安全路径和规则，不转发原始错误。tests/test_aiconfig_and_agent.py 增加订单纠错、重复、执行异常脱敏与上限覆盖。
- 自检结果：首次合成用例中未授权词被外发保护阻断，改用普通未知键单测结构错误，保留隔离用例。make test-server 增量 tests.test_aiconfig_and_agent.BusinessConversationFlowTests、tests.test_aiconfig_and_agent.ModelInputIsolationTests、tests.test_catalog.ViewsIsolationTests 共 17 项通过。隔离测试库、脚本模型，订单计数纠正后仅调用一次模拟查询。Ruff、相关差异检查通过。
- 本机排队及运行任务共 0，保留旧日志后仅优雅重载项目 Worker，原地址 5181、API、心跳、会话健康复查通过。未修改用户数据，未跑全量或正式 E2E，未提交推送。
- 待验证｜开发自检通过｜原对话次数与触发原因未证实，真实供应商工具兼容性、Excel 全量三金额及核验未实测｜交独立测试通过本机应用验证。

## 2026-12-28 07:50 第五期 T-30 窄屏工作区及执行审计走查修复

- 开发 Rina，分支 feature/rina，模块 Studio P-06、P-07、执行审计。Jove 指派按 07:45 sales-lab 走查图 A～D 和定稿直接修复，跳过产品、设计。
- 改动清单为 apps/studio/src/features/boards/BoardDraftView.vue、features/evidence/ExecutionAuditDrawer.vue 与 ExecutionAuditDrawer.test.ts（均在 apps/studio/src 下），以及本日志。保留并行的审计时间格式化修改，不改 ChatRail.vue、消息渲染与会话逻辑。接口不变。
- 窄屏顶部导航增加画布切换，将重新核对前移。短横屏左右分配问题与会话区域，问题列表独立滚动，压缩空画布留白。审计详情纳入原弹窗，停用底层操作并移除影响详情定位的平移，关闭后聚焦原行。
- 检查结果：受影响文件 git diff --check、当前工作区 vue-tsc --noEmit、Vite 临时输出构建通过，仍有超过 500 kB 分块警告。当前工作区 Studio 增量单测 boards、chat、ExecutionAuditDrawer、EvidenceDrawer 4 文件 22 项通过，模拟 DOM 提示未实现 Canvas getContext。原 5181 服务状态正常。
- 开发自检：因并行依赖安装时链接暂不可用，临时目录离线安装锁定依赖并同步当前界面源码，在独立 Chromium 模拟页面检查。667×320 展开 8 项、滚到末项、收起后发送底边均为 y=307。760×360、844×390 画布按钮完整显示，667×320 点继续创作返回对话。390×844、320×568 顶部切换、重新核对和输入控件可见。390×844 点击详情关闭及 Esc 均单次返回审计列表。
- 待验证｜交独立测试回归实际对话、移动实机及软键盘。未操作用户数据、未跑正式 E2E、未提交推送。

## 2026-12-28 07:57 第五期 T-30 上下文计数缩写

- 开发 Rina，分支 feature/rina，Studio 首页与助手输入框。Jove 明确指定展示规则，跳过产品、设计。
- 改动 apps/studio/src/features/chat 下 types.ts、ModelComposer.vue、chat.test.ts 和本日志。上下文窗口、已用、总量、剩余、缓存统一十进制 K/M，最多一位小数，999950 进位为 1M。保留未知值提示和缺失隐藏逻辑。接口、原始计数、进度、百分比和命中率算法未改，保留并行会话改动。
- 检查结果：git diff --check、Studio vue-tsc --noEmit 通过。开发自检：chat.test.ts 12 项通过，覆盖零与未知、去尾零、临界进位、浮层计数及百分比。模拟 DOM 仍提示未实现 Canvas getContext。未跑全量或正式 E2E，未提交推送。待独立测试复核真实供应商用量显示。

## 2026-12-28 07:58 业务助手布局、结果引用与对话过程修复

- 开发 Rina，feature/rina，05-tao-agent，Server 与 Studio。Jove 指派按 sales-lab 独立实测及后续反馈修复，跳过产品、设计。读完 07:40、07:41 和 07:45 记录，保留原草稿及并行的一键启动、样本、界面、上下文计数和窄屏改动。
- 已核验后仍空白、提前报完成。原 edit_page 不说明布局错误，取数成功即标为 answered，模型工具通知及兜底文案也提前宣告已展示。现在只有计划绑定并写入成功才推进问题完成。空白初稿用本轮核验输出自动生成适用的图表和明细表，合计沿用查询返回。继续走结构、引用、口径、修订号检查。已有内容不隐式覆盖，失败只反馈安全路径和规则。授权改变清除临时计划。原现场未回写。
- 口径与引用。并列口径支持 shared_analysis，同一计划、不同口径且有服务端说明和指纹时提供明确的全部确认选项，逐项原子登记，保留单选。历史卡按追问表状态恢复，已答卡隐藏，新卡定位，澄清字面换行修正。结果标题取核验列元数据，历史按授权、结构版本和执行及输出编号恢复，无可用标题用可区分序号。原指定执行只读聚合检查匹配 5 个不同中文列名，不输出原文。抽屉用当前身份和原参数重查，标明当前读取与历史依据，重查失败不显示虚构结果。审计与依据共用本地时间格式。
- 对话体验。对照 Rinova Iconfont 的 AiTurnBody、AiProcessItem、ai-markdown，Studio 采用 marked 17.0.6 语法树与 Vue 固定节点，流式逐帧合并、终态即刷，链接、图片、HTML 不执行。两类助手在真实网关请求和每次工具调用前后产生 data-process，平台固定文案展示进展与状态，禁止原始输入输出和私有推理。按首次出现顺序合并，取消或失败保留终态，展开状态不随流变化。移除固定问题栏，必要操作只在消息内出现一次。07:45 补查中审计关闭、移动导航和空画布由并行开发处理。本轮将短横屏来源和标题并排，释放原问题栏空间。
- 后端文件（apps/server 下）：tao/agent/{business,outbound,source_helper,progress}.py、tao/worker/jobs/agent_turn.py、tao/conversations/service.py、tao/tasks/lease.py、tao/api/schemas/conversations.py、tests/test_aiconfig_and_agent.py。同步本期接口契约.md 和 develop/features/05-对话分析.md。make contract 生成 apps/studio/src/contract/openapi.json 与 api/schema.d.ts。
- 前端文件（apps/studio/src 下）：features/chat/{ChatRail.vue,ChatMarkdown.vue,types.ts,useTaoChat.ts,chat.test.ts}、features/boards/BoardDraftView.vue、features/evidence/ExecutionAuditDrawer.vue、renderer/{EvidenceDrawer.vue,ExecutionResult.vue,format.ts,EvidenceDrawer.test.ts}。依赖变更 apps/studio/package.json 和 pnpm-lock.yaml。安装期间依赖链接短暂失效，按冻结锁恢复，锁文件仅保留 marked 新增项。
- 自检结果：make test-server 增量业务助手、模型隔离、数据源助手、目录隔离、会话、事件流、任务生命周期及契约导出 32 项通过。脚本模型及模拟查询覆盖合并确认、布局错误纠正不重复取数、历史标题授权变化、工具顺序及取消。Studio chat、boards、EvidenceDrawer、ExecutionAuditDrawer、format、BoardRenderer 共 6 文件 35 项通过。Ruff、vue-tsc、临时目录 Vite 生产构建、git diff --check 通过。模拟 DOM 仍有 Canvas getContext 提示，构建有大于 500 kB 分块提示。
- 本机检查队列及运行任务为零，保留旧日志，仅优雅重载项目 Worker 和 API。原 5181 地址、会话、API、Worker 心跳及 Vite 首页和对话、Markdown、结果组件请求复查正常。不改用户数据，不跑全量或正式 E2E，不提交推送。
- 待验证｜开发自检通过｜历史空草稿未自动补图，无法从缺失计划还原结果。模型供应商实际选用合并确认、真实文件逐值对账、界面流式体验和调整后短横屏仍待复测｜交独立测试走本机真实分析与普通聊天。

## 2026-12-28 08:04 首轮实时进度与助手正文引用显示

- 开发 Rina，feature/rina，05-tao-agent，Studio 对话。Jove 指派修正 sales-lab 08:01 独立复测遗留的两项聊天问题，跳过产品、设计。原 28 项对账结果来自独立复测。
- 文件（apps/studio/src 下）：features/chat/useTaoChat.ts 在历史快照就绪时立即撤下骨架，续接异常不覆盖已读历史。features/boards/BoardDraftView.vue、features/chat/ChatRail.vue 和 ChatMarkdown.vue 在助手正文的 Markdown 文本与行内代码节点按核验输出、草稿名称和类型描述解析完整编号。保留用户输入、原会话、业务引用、围栏代码块，标签不重新解析为 HTML。features/chat/chat.test.ts 增加首轮未结束时可见性、展开与重放、标题、普通词和注入隔离断言。
- 自检结果：首次断言误选用户消息，改为定位助手正文后 Studio chat、boards 增量 19 项通过，vue-tsc、临时目录 Vite 生产构建、相关 git diff --check 通过。仍有模拟 Canvas getContext 和分块大小提示。原 5181 与组件请求 200，无需重载进程。未改后端、账号、DevTools、图表或用户数据，未跑正式 E2E，未提交推送。
- 待验证｜首轮保持流打开验证工具和正文可见，断线重放不丢展开状态｜真实模型流式时序及文案待独立测试复查｜交测试复测两项聊天改动。

## 2026-12-28 08:07 订单图表显隐与独立刻度

- 开发 Rina，feature/rina，05-tao-agent T30。Jove 指派修复 sales-lab 图表两项，跳过产品、设计。
- apps/studio/src/renderer 下 components/SvgPlot.vue、echarts.ts、widgets/ChartWidget.vue、DonutWidget.vue 统一在可见时按实测尺寸绘制和调整 SVG，移除隐藏时的 480px 兜底。按单位分图，缺单位时参考订单计数标签和列类型。保留原始取数、颜色顺序和选行，空间不足时收起过长数值标签，浮层保留完整值。
- 自检结果为 BoardRenderer.test.ts、components/SvgPlot.test.ts 7 项通过，vue-tsc、图表 ESLint、Vite 临时构建和差异检查通过，仍有分块大小提示。隔离 Chromium 模拟六区金额和订单数，初始窄屏隐藏再打开、桌面、窄屏两图 SVG 均随容器 324→1320→324，六区均显示。已关闭模拟服务。
- 真实订单 Edge 刷新与更多指标组合交独立测试复核。未动接口、用户数据或本机原服务，未跑正式 E2E，未提交推送。

## 2026-12-28 08:14 连续过程分段、公开说明和本机调试明细

- 开发 Rina，feature/rina，05-tao-agent，对话分析。Jove 明确按连续过程段展开，沿用已有设计，跳过产品和设计。保留并行启动、账号、DevTools 和图表改动。
- Studio 的 features/chat/ChatRail.vue、chat.test.ts 按可见正文和独立卡片分段，移除顶部任务提示，单段一个原生按钮，工具原位更新。保持用户展开选择，覆盖首轮未结束、断线重放、历史两组过程与两段正文、可见卡片和失败。
- Server 的 tao/agent/outbound.py、progress.py、business.py、source_helper.py 从供应商响应提取明确的公开段落，经检查后附加在对应模型事件。检查了相邻项目 Iconfont 的 thoughtDelta，本项目没有直接套用通用 reasoning 字段。模型请求按次完成后下发，公开中间正文在工具前独立编号。tao/tasks/lease.py 保留异常终止前完整公开文本与过程顺序。tao/conversations/service.py 和 stream.py 统一过滤本机开发详情，依据回环开发配置和已登录会话归属。tao/api/schemas/conversations.py、Studio 的 contract/openapi.json 和 api/schema.d.ts、接口契约与开发功能文档同步。tests/test_aiconfig_and_agent.py 增加供应商样例、公私字段隔离、流与历史顺序断言。
- 自检结果：修复前端同名变量和旧选择器后，Studio chat、boards 19 项通过。后端业务、来源助手、输入隔离、会话流、生命周期和契约导出增量 29 项通过。Ruff、vue-tsc、临时目录 Vite 构建、git diff --check 通过，仍有大分块提示。两次重载前复核任务空闲，仅重载 API、Worker，原 5181 健康、会话与组件路径正常。未改用户数据，未执行正式 E2E，未提交推送。
- 待验证｜增量自检通过｜未调用真实供应商，未做真实 UI、账号切换和窄屏复测。旧记录缺失的过程不补写，未标明可展示的字段不解析｜交独立测试复查普通聊天、分析、历史和本机调试。

## 2026-12-28 08:34 第五期公司接续交付

- 开发 Rina，feature/rina。按 Jove 明确授权，将本轮全部项目改动正常提交并推送到 Feggg2112/taoAgent 同名分支。只做交付，跳过产品、设计，不改产品，不归档。
- 范围包含本机启动器、开发工具与依赖补丁、助手与会话流、工作区、编辑器、图表、审计和文件处理、契约、五万行模拟订单、开发日志、独立测试报告和复现记录。排除本机凭据、数据库、运行输出及临时排障日志。
- 交接前远端与本地基线均为 4345777。追加本节前已跟踪差异 SHA-256 与独立测试报告一致。复核模拟工作簿为一张表含表头共 50001 行。独立测试最终后端 318、前端 122 项和四库检查通过，未重复运行。真实走查结论仍为不通过，见[独立测试报告](../../测试报告.md)和[复现记录](../test/2026-12-28-jiuzhang-song-rina-sales-lab.md)。
- 待修复｜公司开发优先处理生成计划丢失未保存组件、编辑器裁切筛选菜单，交独立测试复验。
