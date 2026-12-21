# 阶段二后端平台与数据底座验收（含 DEF-UI-02 回归）

- 角色：测试
- 人员：Rina
- 模块：`apps/api`、`apps/web`、`e2e`
- 里程碑：03-ai-dashboards
- 关联：BE-1 ~ BE-6、DEF-UI-02、DEF-BE-01

## 2026-12-20 00:00 完成第 2 轮阶段二接口、真实 PG16 联调与前端回归验收

- 分支：main
- 状态：不通过｜完成后端单测（13/13）、`ruff` 检查、SQLite & 真实 PG16 `alembic` 回环、真实 PG16 平台与外部库 13 项接口 E2E、`DEF-UI-02` 复验及 `pnpm e2e` / `pnpm e2e:csv` 回归｜发现 1 项重要缺陷 `DEF-BE-01`（真实 PG16 外部库数值列 `contains` 筛选 500）及 1 项建议级 `DEF-FE-01`｜交开发修复 `DEF-BE-01` 后复测

### 过程

1. 核对更新后的 `开发任务.md` 与开发日志 `2026-12-19-jiuzhang-song-rina-platform-backend.md`，确认本轮验收范围为阶段二（BE-1 ~ BE-6）与阶段一建议项 `DEF-UI-02`。
2. 执行 `make test-api`（13/13 通过）、`make lint-api`（通过）、`pnpm typecheck`（通过）、`pnpm format:check`（通过）、`pnpm lint`（0 errors / 5 warnings 位于 `ModelsView.vue`）与临时 SQLite `alembic` 升降级回环（通过）。
3. 启动临时 `postgres:16-alpine` 容器（端口 15432，包含平台库 `tao_platform` 与外部业务库 `ext_biz`），先执行 PostgreSQL `alembic upgrade head -> downgrade base -> upgrade head` 通过，再启动临时 FastAPI（端口 18766）执行 13 项全链路接口 E2E：
   - 认证（Bearer + Cookie）、管理员引导与旧配置迁移、账号主题隔离、RBAC 403/401、停用即时失效、CSV/GBK/XLSX 上传与前导零保留、跨用户隔离、409 删除阻断、DuckDB 聚合、真实 PG16 外部数据源连接/元数据发现/列白名单/固定行过滤/聚合/不可达 502 脱敏均通过。
   - 在真实 PG16 外部数据源对 `NUMERIC` 列执行 `contains` 筛选时复现重要缺陷 `DEF-BE-01`（`function lower(numeric) does not exist`，HTTP 500）。
4. 启动临时 Vite dev（端口 15173）+ FastAPI（端口 18767），使用 Playwright 实测 `DEF-UI-02` 修复通过（`ThemeSwitcher.vue` 7 个按钮均带动态 `aria-pressed`），并复跑 `pnpm e2e` 与 `pnpm e2e:csv` 全部通过。
5. 追加第 2 轮结论至 `docs/milestones/03-ai-dashboards/测试报告.md` 并落盘本测试日志；所有临时容器、进程与 `/tmp` 文件均已清理。

### 改动文件

- `docs/milestones/03-ai-dashboards/测试报告.md`（追加第 2 轮验收结果与缺陷登记）
- `docs/milestones/03-ai-dashboards/logs/test/2026-12-19-jiuzhang-song-rina-platform-backend-test.md`（本日志）

### 检查结果

- `make test-api`：13/13 通过。
- `make lint-api`：通过。
- `alembic` 升降级回环（SQLite + 真实 PG16）：通过。
- 真实 PG16 平台与外部库接口 E2E：12/13 通过，1 失败（`DEF-BE-01`）。
- `DEF-UI-02` Chrome 复验 + `pnpm e2e` + `pnpm e2e:csv`：通过。
- `pnpm typecheck` / `pnpm format:check`：通过；`pnpm lint`：0 errors / 5 warnings。

### 自检结果

- 严守测试角色写入边界，未修改业务代码，未执行 `git commit` / `git push`，已核查临时 Docker 容器与端口无残留。


## 2026-12-20 00:15 完成第 3 轮 DEF-BE-01 与 DEF-FE-01 回归复测

- 分支：main
- 状态：已通过｜`make test-api`（15/15）、`make lint-api`、`pnpm typecheck`、`pnpm lint`（0 报错 / 0 警告）、`pnpm format:check`、真实 PostgreSQL 16 全类型 `contains` 与 502 异常脱敏（8/8）及 `pnpm e2e` / `pnpm e2e:csv` 全部通过，`DEF-BE-01` 与 `DEF-FE-01` 均已验证关闭｜无阻塞待办｜交用户确认收口阶段二并推进阶段三

### 过程

1. 核对开发日志 `2026-12-19-jiuzhang-song-rina-platform-backend.md` 的 `2026-12-20 00:09` 节，确认本轮修复范围为 `DEF-BE-01`（`external_db.py` 与 `test_external_db.py`）及 `DEF-FE-01`（`ModelsView.vue`），尚未进入阶段三。
2. 执行 `make test-api`（15/15 通过）、`make lint-api`（通过）、`pnpm typecheck`（通过）、`pnpm lint`（0 errors / 0 warnings，`DEF-FE-01` 关闭）、`pnpm format:check`（通过）。
3. 启动临时 `postgres:16-alpine` 容器（端口 15433）+ FastAPI（端口 18768）+ Vite dev（端口 15174），对外部 PG16 表 `sales_orders` 的 `NUMERIC`、`DATE`、`TIMESTAMP`、`INTEGER`、`BOOLEAN`、`VARCHAR` 列逐一执行 `contains` 筛选，全部返回 200 且结果准确；验证不存在表查询返回脱敏 502（无 SQL/表名/密码泄露）；验证列白名单与聚合回归通过；同时复跑 `pnpm e2e` 与 `pnpm e2e:csv` 全部通过。
4. 追加第 3 轮测试结果至 `docs/milestones/03-ai-dashboards/测试报告.md` 并追加本测试日志；清理全部临时容器、服务进程与 `/tmp` 文件。

### 改动文件

- `docs/milestones/03-ai-dashboards/测试报告.md`（追加第 3 轮复测通过结论与缺陷关闭状态）
- `docs/milestones/03-ai-dashboards/logs/test/2026-12-19-jiuzhang-song-rina-platform-backend-test.md`（追加本节）

### 检查结果

- `make test-api`：15/15 通过（0.461s）。
- `make lint-api`：通过。
- `pnpm typecheck` / `pnpm lint` / `pnpm format:check`：全部通过（0 errors / 0 warnings）。
- 真实 PostgreSQL 16 `DEF-BE-01` 复测：8/8 通过。
- `pnpm e2e` / `pnpm e2e:csv`：全部通过。

### 自检结果

- 严守测试角色权限，未修改任何业务代码，未执行 `git commit` / `git push`，已核查无残留临时容器与本地端口进程。

