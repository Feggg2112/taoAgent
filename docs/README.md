# Agent Studio

- 位置：`docs/`（项目级文档根；Monorepo 源码位于 `apps/api`、`apps/web`、`packages/ui` 与 `e2e`）
- 类型：有界面
- 状态：迭代中
- 当前里程碑：05-tao-agent（产品需求与技术架构方案已定稿，未排期）
- 更新时间：2026-12-27

## 现有 Demo 定位

多用户 AI 数据看板创作与查询平台。用户可注册登录并上传个人 Excel / CSV 或选用管理员开放的系统数据集，通过自然语言对话与可视化三轨编辑器共同编排多页看板，保存不可变版本并生成带密码/有效期的冻结快照只读分享链接。

## 现有 Demo 技术与功能

- **工程架构**：`pnpm workspace` + `Makefile` 管理的 Monorepo（`apps/api`、`apps/web`、`packages/ui`、`e2e`），配合三容器 Docker Compose（`web` Nginx + `api` FastAPI + `postgres:16-alpine`，对外 `127.0.0.1:8765`）与 GitHub Actions CI 门禁；本机无 Docker 时后端自动回退至 `storage/platform.db` SQLite。
- **后端（`apps/api`）**：Python 3.11 + FastAPI + SQLAlchemy 2.x + Alembic 11 张核心业务表；提供多用户认证（`scrypt` 哈希、HMAC 会话令牌、停用即时失效、无 401 红字会话探测）、环境变量管理员初始化与默认内置智能体引导、个人文件存储 + Parquet + DuckDB 参数化只读查询、外部 PostgreSQL / MySQL 受控行列白名单只读查询、系统管理全套 CRUD 与模型连通探测、多页看板协议 v1.0 服务端复验与乐观锁草稿 CRUD、多段对话持久化与 AI/离线增量规划、不可变版本发布/恢复与冻结快照只读分享（严禁匿名外分享系统数据集）。
- **共享 UI 包（`packages/ui`）**：基于 `shadcn-vue`（Reka UI 2.x + Tailwind CSS v4 + `cva`）的 14 组标准组合式基础组件，配合 `--c1 ~ --c4` 四色交响和弦变量驱动双维全局主题（`violet / blue / emerald / amber` × `light / dark / system`）与定稿品牌标志 **LOGO 06-F（交织光栅）**。
- **前端（`apps/web`）**：Vue 3 + TypeScript + Vite + Vue Router + Pinia + Axios + `@lucide/vue` + `ajv` + `@tanstack/vue-table` v9 + 按需 `echarts`，彻底采用统一多用户 AI 看板平台 SPA 路由（不保留旧单表页面）：
  - `/`（严格 `100dvh` 一屏 Bento-Weave `7:5` 开始创作台与我的看板/我的文件/智能体/我的分享/系统管理五大资源视图）；
  - `/dashboards/:id`（A-对话工作台三轨编辑器、12 类平权组件拖拽与 `3~12` 列宽自由栅格、多页原地编辑、实时字段显隐、一步窗体内全屏预览、版本历史与发布分享）；
  - `/share/:token`（访客只读快照页，锁定发布主题且不污染访客/作者个人偏好）。
- **主题与隔离**：同一浏览器按账号与未登录态独立记忆双维主题；跨用户资源严格隔离（他人资源返回 404）；分享页锁定发布主题并仅查冻结快照，不含编辑、对话或原文件下载入口。
- **范围边界**：暂不包含团队空间、细粒度成员角色配置、用户自行连接数据库、实时分享与跨源联合分析。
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
