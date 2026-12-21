# 工程化里程碑初始化

- 角色：开发
- 人员：Rina
- 模块：`docs/`
- 里程碑：01-engineering
- 跳过环节：产品、设计（本期为项目工程化基础设施与规范建设，不涉及产品功能需求或界面视觉变化）

## 2026-12-18 19:44 创建 01-engineering 里程碑与决策记录

- 分支：main
- 状态：进行中｜已调研仓库现状并创建 `01-engineering` 里程碑文档与待定决策记录｜等待用户确认工程化范围与 D1–D6 决策｜下一负责人：用户确认后由开发冻结范围并拆分 `开发任务.md`

### 过程

- 检查 `docs/README.md`、`docs/架构设计.md`、`README.md`、`AGENTS.md` 及代码规模（手写代码共 1650 行，其中 `app/` 546 行、`static/js/` 761 行、`tests/` 189 行），确认当前缺少工程配置、lint/format、跨平台入口与 E2E 自托管机制。
- 新建项目级里程碑索引 `docs/milestones/README.md` 与 `01-engineering` 里程碑 `README.md`（目标与建议范围初稿）。
- 新建 `docs/milestones/01-engineering/决策记录.md`，列出 D1–D6 待确认取舍。
- 更新 `docs/README.md` 顶部的当前里程碑与文档索引。
- 暂未创建 `开发任务.md`，待用户确认方案后再拆解。

### 改动文件

- `docs/milestones/README.md`（新建）
- `docs/milestones/01-engineering/README.md`（新建）
- `docs/milestones/01-engineering/决策记录.md`（新建）
- `docs/README.md`（更新当前里程碑与文档索引）
- `docs/milestones/01-engineering/logs/develop/2026-12-18-jiuzhang-song-rina-engineering-milestone.md`（新建）

### 自检结果

- 纯文档变更，未修改代码；已核对新建与修改文件中的相对链接、模板字段及 `AGENTS.md` 协作规范。
- 未执行单元测试与 E2E（未涉及代码与测试脚本改动）。

## 2026-12-18 19:48 调整里程碑方向为 Monorepo + Vue 3 全家桶 + Docker

- 分支：main
- 状态：进行中｜已按用户要求将 `01-engineering` 方向调整为 Monorepo 拆分、Vue 3 全家桶迁移与 Docker 化，并重写待定决策 D1–D6｜等待用户确认 D1–D6 取舍｜下一负责人：用户确认后由开发冻结范围、拆分 `开发任务.md` 并推进实施

### 过程

- 根据用户反馈（作为新项目需拆分为 Monorepo、前端使用 Vue 3 全家桶、引入 Docker），放弃先前的无构建轻量方案。
- 核查本机环境：已安装 `pnpm`、`docker`、`docker-compose`；未安装 `uv`、`ruff`、`python`（仅有 `python3`）。核查 `static/vendor/` 为 SheetJS `0.20.3`（930KB，含 `LICENSE`、`NOTICE.txt`），后续需保留该版本避免拉取 npm 旧版 `0.18.5`。
- 更新 `docs/milestones/README.md`、`docs/milestones/01-engineering/README.md` 与 `docs/milestones/01-engineering/决策记录.md`（替换为针对 Monorepo / Vue 3 / Docker 的 D1–D6）。

### 改动文件

- `docs/milestones/README.md`（更新里程碑主题）
- `docs/milestones/01-engineering/README.md`（重写目标与范围）
- `docs/milestones/01-engineering/决策记录.md`（更新为 D0 及 D1–D6）
- `docs/milestones/01-engineering/logs/develop/2026-12-18-jiuzhang-song-rina-engineering-milestone.md`（追加本节）

### 自检结果

- 纯文档变更，未修改业务代码，已核对相对链接与模板字段；未执行单元测试与 E2E。

## 2026-12-18 19:52 冻结 D1–D6 决策并拆分开发任务，交接设计系统给设计角色

- 分支：main
- 状态：待验证｜已按用户回复冻结 D1–D6 决策、更新里程碑范围并拆分 T1–T8 开发任务，链接已核对｜D2 要求由设计角色先行建立设计系统及按组件独立的组件文档/视觉稿（T5、T6 依赖此交付）｜下一负责人：设计（产出本期 `设计规范.md` 与 `design/` 组件设计系统文档及视觉稿）；T1–T4 不阻塞，可由用户决定先切换设计或并行推进开发

### 过程

- 变更说明：依据用户确认的 D2 决策，本里程碑**恢复设计环节**（不再跳过设计）。
- 将 D1–D6 全部标记为「已决定」并写入 `docs/milestones/01-engineering/决策记录.md`（D1 TypeScript、D2 设计系统与独立组件文档、D3 pnpm workspace + Makefile、D4 双容器 Docker 对外 8765、D5 pyproject.toml + pip + ruff + unittest、D6 移除旧 `.cmd`/`.ps1` 与 `.html` 路由）。
- 更新 `docs/milestones/01-engineering/README.md` 冻结范围，并补充 `开发任务.md` 索引。
- 阅读现有 `docs/设计规范.md` 全文以确认组件清单与视觉基线，创建 `docs/milestones/01-engineering/开发任务.md`（拆分 T1–T8，明确依赖关系与可并行轨道，不含代码）。

### 改动文件

- `docs/milestones/01-engineering/决策记录.md`（冻结 D1–D6）
- `docs/milestones/01-engineering/README.md`（冻结范围并补充索引）
- `docs/milestones/01-engineering/开发任务.md`（新建）
- `docs/milestones/01-engineering/logs/develop/2026-12-18-jiuzhang-song-rina-engineering-milestone.md`（追加本节）

### 自检结果

- 纯文档变更，未修改代码；已核对相对链接与 `AGENTS.md` / `里程碑.md` 规范。
- 未执行单元测试与 E2E（尚未开始代码改动）。

## 2026-12-19 04:08 采纳 shadcn-vue（packages/ui）并更新决策与开发任务

- 分支：main
- 状态：进行中｜已更新 D2 决策（采纳 `shadcn-vue` + Reka UI + Tailwind CSS v4 放 `packages/ui`，搭配 `@lucide/vue` 1.x 与 `logo.svg`）、补充 `01-engineering/README.md` 中的 `设计规范.md` 索引并重构 `开发任务.md` 为 T1–T7｜设计交付已完成，等待用户确认后按 T1–T7 开始实施｜下一负责人：开发（用户确认后开工 T1）

### 过程

- 接收设计交付物（`设计规范.md`、21 份组件文档、`design/logo.svg`、`design/组件库视觉稿.html`）。
- 按用户选型更新 `决策记录.md` 的 D0 / D2 / D3：明确新增 Monorepo 共享包 `packages/ui` 承载 `shadcn-vue`（Reka UI + Tailwind CSS v4）基础组件与 `--as-*` Design Tokens，业务组件仍在 `apps/web/src/components/` 组合实现，全站图标统一使用 `@lucide/vue`（`^1.94.0`）。
- 更新 `01-engineering/README.md` 范围及文档索引（新增 `[设计规范.md](设计规范.md)`）。
- 调整 `开发任务.md` 为 T1–T7（合并脚手架与 `packages/ui` 初始化至 T4，明确 Docker 多阶段构建从仓库根上下文解析 `packages/ui`）。

### 改动文件

- `docs/milestones/01-engineering/决策记录.md`（更新 D0 / D2 / D3）
- `docs/milestones/01-engineering/README.md`（同步 `packages/ui`、`shadcn-vue` 与 `设计规范.md` 索引）
- `docs/milestones/01-engineering/开发任务.md`（重排为 T1–T7）
- `docs/milestones/01-engineering/logs/develop/2026-12-18-jiuzhang-song-rina-engineering-milestone.md`（追加本节）

### 自检结果

- 纯文档变更，已核对相对链接与分工边界（未改动设计文档与业务代码）；未执行单元测试与 E2E。

## 2026-12-19 04:25 完成 T1–T7 开发落地与开发自检，交接测试角色验收

- 分支：main
- 状态：待验证｜已完成 T1–T7 全部实现（Monorepo、FastAPI 独立服务、`packages/ui` shadcn-vue、`apps/web` Vue 3 全家桶 + Worker、Docker 双容器与 Compose、E2E 迁移、CI 与 `AGENTS.md` 同步），`make lint`、`make typecheck`、`pnpm build`、Worker 产物冒烟、`make test-api`（5/5）及 `docker-compose config` 全部通过｜待测试角色正式执行单元测试、Docker 容器构建/启动验证、E2E（`pnpm e2e` 与 `pnpm e2e:csv`）并出具本期 `测试报告.md`｜下一负责人：测试

### 过程

- **T1（Monorepo 骨架）**：新建 `pnpm-workspace.yaml`（管理 `apps/web`、`packages/*`、`e2e` 并声明 pnpm 12 `allowBuilds`）、根目录 `package.json`、`Makefile`（自动识别 `apps/api/.venv/bin/python`）、`.editorconfig`、`.dockerignore`、`.prettierrc.json`、`eslint.config.mjs`，扩充 `.gitignore`。
- **T2（后端服务化）**：迁移 `app/` 至 `apps/api/app/`，`tests/test_*.py` 至 `apps/api/tests/`，新建 `apps/api/pyproject.toml`（Python >=3.11 + `ruff`）；移除 `StaticFiles` 托管；支持 `AGENT_STUDIO_CONFIG_DIR` 与 `ALLOWED_HOSTS` 环境变量；新增 `GET /api/health` 及对应单元测试 `test_health`，并随代码同步更新 `docs/接口契约.md`。
- **T4（`packages/ui` 与 `apps/web` 脚手架）**：
  - 在 `packages/ui`（`@agent-studio/ui`）落地 `shadcn-vue`（Reka UI + Tailwind CSS v4 + `cva` + `clsx` + `tailwind-merge` + `@lucide/vue ^1.94.0`），映射设计系统 `--as-*` Design Tokens 与 `light` / `business-blue` / `dark` 三套局部主题，实现 `Button`、`Badge`、`Card`、`Input`、`Select`、`Textarea`、`Checkbox`、`FormField`、`Dialog`、`AlertDialog`、`Pagination`。
  - 初始化 `apps/web`（Vue 3 + TypeScript + Vite + Tailwind v4 + Vue Router + Pinia），通过 `@lucide/vue` 1.94.0 的 `setLucideProps({ size: 18, strokeWidth: 1.8 })` 统一全局图标样式，引入设计交付的 `logo.svg` 与 `sheet.svg`。
  - 迁移 `query-engine.ts` 与 `excel-parser.worker.ts`；将 SheetJS 0.20.3 保留于 `apps/web/src/vendor/xlsx.full.min.cjs`（配 `xlsx.full.min.d.cts`、`LICENSE`、`NOTICE.txt`），解决 Vite ESM Worker 下 UMD 空命名空间问题并保持严格 CSP 兼容。
- **T5（业务组件、三页面与旧文件清理）**：实现 11 个业务组件（`AppHeader`、`PreviewToolbar`、`FileDropzone`、`FieldPanel`、`ChatBubble`、`ChatComposer`、`EmptyState`、`SearchForm`、`DataTable`、`MetricCard`、`ReportChart`）与 `WorkspaceView`（`/`）、`AgentsView`（`/agents`）、`ModelsView`（`/models`）；移除旧 `app/`、`static/`、`tests/`、`requirements.txt` 及根目录 `.cmd` / `.ps1` 脚本。
- **T3（Docker 双容器）**：新建 `apps/api/Dockerfile`、`apps/web/Dockerfile`、`apps/web/nginx.conf`、`docker-compose.yml`（对外 `127.0.0.1:8765:80`，挂载 `./config:/app/config`）、`docker-compose.dev.yml`。
- **T6–T7（E2E 迁移、CI 与协议同步）**：迁移 `browser.cjs`、`csv.cjs` 至 `e2e/`（纳入 `pnpm workspace`，支持 `BASE_URL`，适配 `/agents`、`/models` 与 `[role="dialog"]` / `data-field-*`）；新增 `.github/workflows/ci.yml`；更新 `AGENTS.md`「协作配置」并用 `.agents/skills/collab/scripts/collab.py generate` 重新生成协议块与 `docs/agents/`。

### 改动文件

- 根目录工程与 Docker：`pnpm-workspace.yaml`、`package.json`、`pnpm-lock.yaml`、`Makefile`、`.editorconfig`、`.gitignore`、`.dockerignore`、`.prettierrc.json`、`eslint.config.mjs`、`docker-compose.yml`、`docker-compose.dev.yml`、`.github/workflows/ci.yml`
- 后端：`apps/api/pyproject.toml`、`apps/api/Dockerfile`、`apps/api/app/*.py`、`apps/api/tests/test_*.py`
- 共享 UI 包：`packages/ui/package.json`、`packages/ui/components.json`、`packages/ui/src/**`
- 前端：`apps/web/package.json`、`apps/web/tsconfig.json`、`apps/web/vite.config.ts`、`apps/web/index.html`、`apps/web/Dockerfile`、`apps/web/nginx.conf`、`apps/web/public/{logo.svg,sheet.svg}`、`apps/web/src/**`
- E2E 基础设施：`e2e/package.json`、`e2e/browser.cjs`、`e2e/csv.cjs`
- 契约与协作协议：`docs/接口契约.md`、`AGENTS.md`、`docs/agents/*.md`、`docs/agents/templates/*.md`
- 删除旧文件：`app/`、`static/`、`tests/`、`requirements.txt`、`start.cmd`、`status.cmd`、`stop.cmd`、`restart.cmd`、`stop-service.ps1`
- 日志：`docs/milestones/01-engineering/logs/develop/2026-12-18-jiuzhang-song-rina-engineering-milestone.md`（追加本节）

### 自检结果

- `make lint`（`ruff check` + `ruff format --check` + `eslint apps/web packages/ui` + `prettier --check`）：通过，0 错误 0 警告。
- `make typecheck`（`vue-tsc --noEmit`）：通过，0 错误。
- `pnpm build`（`vue-tsc --noEmit && vite build`）：通过（1.89s，产物 `dist/index.html`、`dist/assets/index-*.js`、`dist/assets/index-*.css`、`dist/assets/excel-parser.worker-*.js`，0 警告）。
- Web Worker 产物 Node 冒烟测试：通过（内置示例 `sheets` → `ready: 126 行` → `result: 20 行 / 126 条` 与下拉选项，0 错误）。
- `make test-api`（`apps/api/.venv/bin/python -m unittest discover -s tests -v`）：通过（5/5 OK，含新增 `test_health`）。
- `docker-compose config -q` 与 `docker-compose -f docker-compose.yml -f docker-compose.dev.yml config -q`：通过（exit 0）。
- 未执行项：按角色分工开发不执行 E2E；`docker compose build` / 容器启停联调与正式 E2E 留待测试角色验收。

## 2026-12-19 04:33 修复 BUG-01（移除 Nginx 对 `/api/` 的重复 CSP 头）

- 分支：main
- 状态：待验证｜已移除 `apps/web/nginx.conf` 中 `server` 级的冗余 `Content-Security-Policy` 声明，使 `/api/*` 仅保留 FastAPI 下发的单条 CSP，`/` 与 `/assets/` 仍各自下发完整 CSP｜待测试角色重建 `web` 镜像并回归验证 `BUG-01`｜下一负责人：测试

### 过程

- 核查 `apps/web/nginx.conf`：因 `location /api/` 未单独声明 `add_header`，会继承 `server` 块的 `Content-Security-Policy`，与 FastAPI 中间件下发的 CSP 叠加产生两条头；而 `location /assets/` 与 `location /` 已各自显式声明完整安全头。
- 删除 `server` 块中的 `Content-Security-Policy` 行，保留 `X-Content-Type-Options: nosniff` 由 `/api/` 继承，确保所有路径均仅下发单条 CSP。

### 改动文件

- `apps/web/nginx.conf`（删除 `server` 块重复 `Content-Security-Policy`）
- `docs/milestones/01-engineering/logs/develop/2026-12-18-jiuzhang-song-rina-engineering-milestone.md`（追加本节）

### 自检结果

- 仅改动 Nginx 配置 1 行，不涉及 Python/TS 代码；已核对 `location /api/`、`location /assets/`、`location /` 三段头配置无遗漏。
- 容器重建与 `/api/health`、`/`: 响应头回归交由测试角色验证。

## 2026-12-19 04:41 里程碑收尾：更新根层开发基线、清理决策记录并归档 01-engineering

- 分支：main
- 状态：已完成｜已将最终形态合入 `docs/架构设计.md`、`docs/README.md` 与根目录 `README.md`，删除已全部实现的 `决策记录.md`，并将 `01-engineering/README.md` 与 `docs/milestones/README.md` 标记为已完成归档；根层文档相对链接与零里程碑反向引用校验通过｜无待办（留待用户统一提交）｜下一负责人：用户

### 过程

- 接收设计（`docs/设计规范.md`、`docs/design/`）与测试（`docs/测试用例.md`、`docs/test/安全与配置.md`）已合入的根层基线更新。
- 改写根层 `docs/架构设计.md`、`docs/README.md` 与项目根目录 `README.md` 为现行最终形态（覆盖 Monorepo、Vue 3 全家桶、`packages/ui` `shadcn-vue`、`@lucide/vue` 1.x、FastAPI 独立服务、双容器 Docker、CI 及 `Makefile` 命令，去除过程描述，不链接回里程碑）。
- 删除已全部落地并写入基线的 `docs/milestones/01-engineering/决策记录.md`。
- 以第 1、2 轮测试报告为依据，更新 `docs/milestones/01-engineering/README.md`（状态「已完成」、完成日期 `2026-12-19`、结论摘要、文档索引）与 `docs/milestones/README.md`（当前里程碑置「无」），完成归档。

### 改动文件

- `docs/架构设计.md`（合入最终形态）
- `docs/README.md`（更新当前形态、当前里程碑置「无」、更新时间 `2026-12-19`）
- `README.md`（更新 Docker 与本地开发启动、目录说明及测试命令）
- `docs/milestones/01-engineering/决策记录.md`（已实现并清理删除）
- `docs/milestones/01-engineering/README.md`（标记已完成并补全结论摘要与索引）
- `docs/milestones/README.md`（标记 01-engineering 已完成，当前里程碑置「无」）
- `docs/milestones/01-engineering/logs/develop/2026-12-18-jiuzhang-song-rina-engineering-milestone.md`（追加本节）

### 自检结果

- 核对根层全部 Markdown 相对链接与零里程碑反向引用规则（仅 `docs/README.md` 文档索引保留 `milestones/README.md`），校验通过。
- 未改动代码或测试脚本；所有代码检查与测试验收已于前序轮次通过，未执行 commit / push。


<!-- collab:docs-3.2 -->
### Collab 3.2

- L119 · 原配置记录保留。现行配置在 `.collab/settings.json`，修改后用 Collab 重新生成 `AGENTS.md`。
