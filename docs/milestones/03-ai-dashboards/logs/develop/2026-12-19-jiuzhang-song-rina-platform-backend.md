# 阶段二：后端平台与数据底座（含 DEF-UI-02 优化）

- 角色：开发
- 人员：Rina
- 模块：`apps/api`、`apps/web`、`docker-compose.yml`、`docs/接口契约.md`
- 里程碑：03-ai-dashboards
- 关联：BE-1 ~ BE-6、DEF-UI-02

## 2026-12-19 23:52 完成阶段二后端平台底座开发与自检

- 分支：main
- 状态：待验证｜已完成 11 表 ORM + Alembic 迁移、多用户鉴权与停用即时失效、环境变量管理员初始化与旧配置幂等迁移、文件存储/Parquet/DuckDB 引擎、外部 PostgreSQL & MySQL 白名单只读适配、管理/资源路由、`docs/接口契约.md` 同步与 `DEF-UI-02` 修复；`make test-api`（13/13）、`alembic` 升降级回环、`make lint-api` 及前端检查全部通过｜待测试角色验收阶段二接口、权限隔离及真实 PostgreSQL/MySQL 联调｜交测试角色验收

### 过程

1. 核对阶段一测试报告 `docs/milestones/03-ai-dashboards/测试报告.md`，确认结论为「通过」（0 阻塞/重要缺陷，2 项建议级）；按用户确认补齐 `DEF-UI-02`（`ThemeSwitcher.vue` 增加 `:aria-pressed`）。
2. **依赖与部署配置（BE-1）**：在 `apps/api/pyproject.toml` 新增 `sqlalchemy`、`alembic`、`psycopg[binary]`、`pymysql`、`duckdb`、`pyarrow`、`openpyxl`、`python-multipart`；更新 `docker-compose.yml` 新增 `postgres:16-alpine` 服务与 `pgdata` / `storage_data` 持久卷；更新 `apps/api/Dockerfile` 启动时执行 `alembic upgrade head`。
3. **11 张核心表与迁移（BE-2）**：新增 `settings.py`、`db.py`（`JSON().with_variant(JSONB(), "postgresql")`）、`models.py`（`users`、`files`、`data_sources`、`datasets`、`ai_models`、`agents`、`dashboards`、`dashboard_versions`、`conversations`、`messages`、`dashboard_shares`）及 Alembic 迁移 `0001_initial_platform.py`。
4. **鉴权与引导迁移（BE-3）**：新增 `security.py`（标准库 `scrypt` 密码哈希、HMAC 流加密存储敏感凭据、HMAC-SHA256 会话令牌、每次请求查库校验 `is_active` 实现停用即时失效、`bootstrap_admin`、`migrate_legacy_config` 幂等迁移旧 `config/` 为系统记录）；新增 `routers/auth.py`。
5. **文件分析与 DuckDB 引擎（BE-4）**：新增 `storage.py`（逻辑 `storage_key` 与物理路径分离 + 路径穿越防护）、`file_analytics.py`（`.xlsx` / `.csv` UTF-8-BOM/GBK 解析、前导零保护、Parquet 转换、DuckDB 参数化筛选/分组聚合/排序/分页）及 `routers/files.py`（含跨用户隔离与数据集引用删除阻断 `409`）。
6. **外部数据源（PG & MySQL）与平台路由（BE-5）**：新增 `external_db.py`（支持 `postgresql` 与 `mysql`、连接测试、表/视图/列元数据发现、SQLAlchemy Core 参数化只读查询并严格强制列白名单与固定行过滤）；新增 `routers/datasets.py`、`routers/platform_agents.py`、`routers/admin.py`；在 `main.py` 通过 `lifespan` 挂载引导逻辑并保留既有单用户兼容接口。
7. **契约与自检（BE-6）**：同步更新 `docs/接口契约.md`；新增 `test_platform_auth.py`、`test_file_analytics.py`、`test_external_db.py`，完成全部检查与自检。

### 改动文件

- `apps/web/src/components/ThemeSwitcher.vue`（修复 `DEF-UI-02`：补 `:aria-pressed`）
- `apps/api/pyproject.toml`
- `apps/api/Dockerfile`
- `docker-compose.yml`
- `apps/api/alembic.ini`（新增）
- `apps/api/alembic/env.py`（新增）
- `apps/api/alembic/script.py.mako`（新增）
- `apps/api/alembic/versions/0001_initial_platform.py`（新增）
- `apps/api/app/settings.py`（新增）
- `apps/api/app/db.py`（新增）
- `apps/api/app/models.py`（新增）
- `apps/api/app/security.py`（新增）
- `apps/api/app/storage.py`（新增）
- `apps/api/app/file_analytics.py`（新增）
- `apps/api/app/external_db.py`（新增）
- `apps/api/app/routers/__init__.py`（新增）
- `apps/api/app/routers/auth.py`（新增）
- `apps/api/app/routers/files.py`（新增）
- `apps/api/app/routers/datasets.py`（新增）
- `apps/api/app/routers/platform_agents.py`（新增）
- `apps/api/app/routers/admin.py`（新增）
- `apps/api/app/main.py`
- `apps/api/tests/test_platform_auth.py`（新增）
- `apps/api/tests/test_file_analytics.py`（新增）
- `apps/api/tests/test_external_db.py`（新增）
- `docs/接口契约.md`
- `docs/milestones/03-ai-dashboards/开发任务.md`
- `docs/milestones/03-ai-dashboards/logs/develop/2026-12-19-jiuzhang-song-rina-platform-backend.md`（本日志）

### 检查结果

- `make lint-api`（`ruff check app tests` + `ruff format --check app tests`）：通过（`All checks passed! 25 files already formatted`）。
- `alembic upgrade head && alembic downgrade base && alembic upgrade head`（临时 SQLite）：通过（`ALEMBIC_ROUNDTRIP_OK`）。
- 前端 `pnpm format && pnpm typecheck && pnpm lint && pnpm format:check`：通过（`DEF-UI-02`）。
- 未执行真实 PostgreSQL / MySQL 容器联调与 E2E（交测试角色验收）。

### 自检结果

- `cd apps/api && .venv/bin/python -m unittest discover -s tests -v`：13/13 通过（0.492s），涵盖既有 5 条单测与新增 8 条平台鉴权/文件分析/外部数据源白名单单测。

## 2026-12-20 00:09 修复 DEF-BE-01 与 DEF-FE-01

- 分支：main
- 状态：待验证｜已修复重要缺陷 `DEF-BE-01`（PostgreSQL 外部库非文本列 `contains` 报 500 及查询异常兜底脱敏）与建议项 `DEF-FE-01`（`ModelsView.vue` ESLint 格式告警），`make lint-api`、`make test-api`（15/15）、`pnpm lint`（0 报错 / 0 警告）与 `pnpm format:check` 全部通过｜待测试角色使用真实 PostgreSQL 16 回归复验 `DEF-BE-01` 与 `DEF-FE-01`｜交测试角色复验

### 过程

1. 核对第 2 轮测试报告 `docs/milestones/03-ai-dashboards/测试报告.md`，确认 `DEF-UI-02` 已验证关闭，需修复重要缺陷 `DEF-BE-01`（`external_db.py` 对 `NUMERIC` 列执行 `contains` 筛选触发 `lower(numeric)` 报 500），并顺手清理建议项 `DEF-FE-01`。
2. **`DEF-BE-01` 修复**：在 `apps/api/app/external_db.py` 的 `_build_filter_clause` 中改为 `func.lower(cast(col_expr, String)).like(...)`（已验证 PostgreSQL 编译为 `CAST(... AS VARCHAR)`、MySQL 编译为 `CAST(... AS CHAR)`、SQLite 编译为 `CAST(... AS VARCHAR)`）；同时将 `query_external_table` 的数据库执行块包入 `try ... except HTTPException: raise except SQLAlchemyError`，统一转换为脱敏 HTTP `502` 防止泄露 SQL、表结构或凭据。
3. **回归单测**：在 `apps/api/tests/test_external_db.py` 新增 `test_contains_casts_non_text_columns_across_dialects`（覆盖数值列 `contains` 命中与 PG/MySQL 方言 `CAST` 校验）与 `test_sql_error_translated_to_502_without_leak`。
4. **`DEF-FE-01` 修复**：调整 `apps/web/src/views/ModelsView.vue` 中 `<DialogDescription>` 的换行格式，消除全部 5 条 ESLint 格式告警且保持 Prettier 校验通过。

### 改动文件

- `apps/api/app/external_db.py`
- `apps/api/tests/test_external_db.py`
- `apps/web/src/views/ModelsView.vue`
- `docs/milestones/03-ai-dashboards/logs/develop/2026-12-19-jiuzhang-song-rina-platform-backend.md`（追加本节）

### 检查结果

- `make lint-api`（`ruff check app tests` + `ruff format --check app tests`）：通过（25 个文件无格式差异、0 告警）。
- `pnpm lint`（ESLint）：通过（0 报错 / 0 警告）。
- `pnpm format:check`（Prettier）：通过。
- 未执行真实 PostgreSQL / MySQL 容器回归（交测试角色执行）。

### 自检结果

- `make test-api`（`unittest discover -s tests -v`）：15/15 通过（0.456s），含新增 `DEF-BE-01` 回归与异常脱敏单测。
