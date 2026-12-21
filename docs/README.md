# Agent Studio

- 位置：`docs/`（项目级文档根；Monorepo 源码位于 `apps/api`、`apps/web`、`packages/ui` 与 `e2e`）
- 类型：有界面
- 状态：稳定
- 当前里程碑：[03-ai-dashboards](milestones/03-ai-dashboards/README.md)
- 更新时间：2026-12-19

## 定位

本机单用户的 Excel / CSV 查询页设计器。用户上传表格后，用自然语言描述字段、搜索项、过滤、样式或统计需求，由离线规则或 OpenAI 兼容模型生成可交互的查询页面；数据在浏览器内存中处理，配置保存在项目本地。

## 当前形态

- **工程架构**：`pnpm workspace` + `Makefile` 管理的 Monorepo（`apps/api`、`apps/web`、`packages/ui`、`e2e`），配合双容器 Docker（`web` Nginx + `api` FastAPI，对外 `127.0.0.1:8765`）与 GitHub Actions CI 门禁。
- **后端（`apps/api`）**：Python 3.11 + FastAPI 独立 API 服务（`pyproject.toml` + `ruff`）；提供 `/api/health`、智能体/模型 CRUD、模型连接测试与页面规划接口。配置通过 `AGENT_STUDIO_CONFIG_DIR`（默认 `config/`）以 JSON 原子写入，模型密钥对外脱敏，Host 白名单支持 `ALLOWED_HOSTS` 配置。
- **共享 UI 包（`packages/ui`）**：基于 `shadcn-vue`（Reka UI + Tailwind CSS v4 + `cva`）与 `--as-*` Design Tokens 的基础组件源码包，支持 `light` / `business-blue` / `dark` 局部三套主题。
- **前端（`apps/web`）**：Vue 3 + TypeScript + Vite + Vue Router（`/`、`/agents`、`/models`）+ Pinia + `@lucide/vue` 1.x + 独立品牌 `logo.svg`；SheetJS 0.20.3 与查询引擎运行在 Vite ESM Web Worker 中，浏览器内完成解析、过滤、分组聚合、排序与分页。
- **页面能力**：支持 `.xlsx` / `.csv` 与内置 126 条示例数据；单表明细查询与统计报表（指标卡、SVG 柱状图/折线图）；主题、列格式、条件标签、固定过滤、分页、撤销、恢复默认样式与正式展示模式。
- **智能体与模型**：智能体支持绑定指定模型、跟随默认模型或始终离线；未配置模型时使用确定性离线规则，模型请求失败不自动回退。模型支持直接保存 API Key、环境变量与无需认证，支持连接测试。
- **范围边界**：仅单表、仅本机、无导出、无设计历史持久化。
- **启动与测试**：Docker 与本地开发启动、检查及测试命令见项目根目录 [README.md](../README.md)。

## 文档索引

| 文档 | 负责人 |
| --- | --- |
| [需求文档.md](需求文档.md) | 产品 |
| [设计规范.md](设计规范.md) | 设计 |
| [接口契约.md](接口契约.md) | 开发 |
| [架构设计.md](架构设计.md) | 开发 |
| [测试用例.md](测试用例.md) | 测试 |
| [milestones/README.md](milestones/README.md)（里程碑索引） | 开发 |
