# 01-engineering Monorepo 拆分、Vue 3 迁移与 Docker 化

- 状态：已完成
- 完成日期：2026-12-19
- 结论摘要：两轮测试报告均通过（0 遗留缺陷，第 2 轮已回归关闭建议级 `BUG-01`）。已完成 Monorepo 拆分（`apps/api`、`apps/web`、`packages/ui`、`e2e`）、设计系统（21 组件独立文档 + 品牌 `logo.svg` + `@lucide/vue` 1.x）、Vue 3 全家桶 + `shadcn-vue` 迁移、双容器 Docker 与 CI 门禁，并合入全部根层基线文档。

## 目标

按新项目的标准完成仓库工程化重构：将项目拆分为 **Monorepo**（`apps/api`、`apps/web`、`packages/ui`、`e2e`），依据设计角色交付的设计系统，使用 **Vue 3 全家桶 + TypeScript + `shadcn-vue`（Reka UI + Tailwind CSS v4）+ `@lucide/vue`** 建设共享 UI 包与前端应用，后端收敛为独立 **FastAPI API 服务**，并完成 **双容器 Docker 化**与统一开发/检查/测试/CI 基线。

## 范围

- 包含：
  - **设计系统（设计角色）**：`设计规范.md`（`--as-*` Design Tokens 与三套主题）、`design/components/` 下 21 份独立组件文档、独立品牌 `design/logo.svg` 及交互式视觉稿 `design/组件库视觉稿.html`。
  - **Monorepo 目录与工作区**：拆分为 `apps/web/`、`apps/api/`、`packages/ui/`、`e2e/`，采用 `pnpm workspace` + 根目录 `Makefile`，补齐根目录工程配置。
  - **后端独立服务化（`apps/api/`）**：迁移 `app/` 与 `tests/test_*.py`，引入 `pyproject.toml` + `pip` + `ruff` + `unittest`；移除 `StaticFiles` 托管；支持 `AGENT_STUDIO_CONFIG_DIR` 与 `ALLOWED_HOSTS` 环境变量；新增 `GET /api/health` 并同步更新 `docs/接口契约.md`。
  - **共享 UI 组件包（`packages/ui/`）**：基于 `shadcn-vue`（Reka UI + Tailwind CSS v4 + `cva`）与 `@lucide/vue`，将 `--as-*` Tokens 与三套局部主题映射为 Tailwind v4 `@theme` 与 CSS 变量，沉淀基础组件源码。
  - **前端 Vue 3 全家桶迁移（`apps/web/`）**：Vue 3 + TypeScript + Vite + Vue Router（`/`、`/agents`、`/models`）+ Pinia + Tailwind CSS v4 + `vue-tsc` + ESLint + Prettier；引入 `packages/ui`、`@lucide/vue` 与品牌 `logo.svg`；迁移 Web Worker 并保留本地 SheetJS 0.20.3；完成业务组件与三个页面迁移；移除旧 `static/`、`app/`、`tests/`、`requirements.txt` 与 `.cmd`/`.ps1` 脚本。
  - **双容器 Docker 化**：`apps/web/Dockerfile`（多阶段构建 + Nginx 反代）与 `apps/api/Dockerfile`；根目录 `docker-compose.yml`（对外 `127.0.0.1:8765:80` + `config/` 卷挂载 + 健康检查）与 `docker-compose.dev.yml`。
  - **E2E、CI 与协作配置同步**：`e2e/` 纳入 `pnpm workspace`；新增 `.github/workflows/ci.yml`；通过 `collab` 更新并重新生成 `AGENTS.md` 与 `docs/agents/`。
- 不包含：
  - 新增业务功能（如跨表、导出、历史持久化、多用户鉴权等）。
  - 引入数据库或分布式/K8s 部署编排。

## 文档

| 文档 | 负责人 |
| --- | --- |
| [设计规范.md](设计规范.md) | 设计 |
| [开发任务.md](开发任务.md) | 开发 |
| [测试用例.md](测试用例.md) | 测试 |
| [测试报告.md](测试报告.md) | 测试 |


<!-- collab:docs-3.2 -->
### Collab 3.2

- L20 · 原配置记录保留。现行配置在 `.collab/settings.json`，修改后用 Collab 重新生成 `AGENTS.md`。
