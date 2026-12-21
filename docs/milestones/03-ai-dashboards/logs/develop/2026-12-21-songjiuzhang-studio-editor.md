# 阶段四：A-对话工作台与编辑器

- 角色：开发
- 人员：songjiuzhang
- 模块：`apps/api`、`apps/web`
- 里程碑：03-ai-dashboards
- 关联：ED-1 ~ ED-6
- 跳过环节：产品、设计（沿用已定稿的 03 需求文档与 A-对话工作台交互设计规范）

## 2026-12-21 15:09 完成阶段四 Bento-Weave Studio 首页、A-对话工作台三轨编辑器与多段对话规划开发与自检

- 分支：feature/rina
- 状态：待验证｜已完成后端看板多段会话持久化与 AI/离线增量规划路由、前端认证与编辑器 Pinia Store、严格 `100dvh` 一屏 Bento-Weave `7:5` Studio 首页及资源视图、A-对话工作台三轨编辑器（多段会话 + 实时字段显隐 + `@ 引用`、12 类组件库拖拽、多页原地页签、12 列自由拖放与 `3~12` 列宽缩放、联动依赖阻断、文本列数值聚合拦截、窗体内全屏预览、共享撤销重做与 409 乐观锁冲突保护）；后端增量单测（7/7）、`ruff`、`pnpm typecheck`、`pnpm lint`（0 报错 / 0 警告）、变动文件 Prettier 与 `pnpm build` 全部通过｜待测试角色执行阶段四接口与真实浏览器专项验收及既有 E2E 回归｜交测试角色验收

### 过程

1. **规划与里程碑同步**：收口阶段三并在 `docs/milestones/03-ai-dashboards/开发任务.md` 拆解阶段四任务 `ED-1 ~ ED-6`，同步更新 `docs/milestones/03-ai-dashboards/README.md` 与 `docs/milestones/README.md`。
2. **后端多段对话与看板增量规划（ED-1）**：
   - 新增 `apps/api/app/dashboard_planner.py`：封装模型调用与确定性离线看板增量规划引擎（空白画布一键生成、增量加粗/搜索框/图表/指标卡/新建页/双维主题建议，保留已有布局与其他页面；模型调用失败直接返回错误码不自动回退离线；所有输出强制经 `validate_dashboard_schema` 服务端复验）。
   - 新增 `apps/api/app/routers/conversations.py` 并挂载至 `apps/api/app/main.py`：实现 `/api/dashboards/{id}/conversations` 与 `/api/conversations/{id}/*` 路由（跨用户 404 隔离、首条消息自动提炼标题、支持乐观锁 `expectedRevision` 409 校验）。
3. **前端 API 客户端、认证与编辑器 Store（ED-2）**：
   - 扩展 `apps/web/src/api/client.ts`：统一携带会话凭证（Bearer + Cookie）、封装 `ApiHttpError`（保留 HTTP 状态码与结构化 `detail`），补全认证、个人文件、数据集、智能体、看板会话与管理员 API。
   - 新增 `apps/web/src/stores/auth.ts`：支持注册/登录/退出、登录后按账号恢复双维主题、403 停用处理；同步在 `ThemeSwitcher.vue` 接入已登录账号主题偏好持久化。
   - 新增 `apps/web/src/stores/editor.ts`：支持 `demo` 内置多页示例与真实持久化看板双模式，维护共享撤销/重做栈（保留手动主题偏好逻辑）、12 列自由组件增删改移、删除联动依赖阻断、多页管理、实时字段显隐、更换数据集影响分析及 409 乐观锁冲突处理（支持另存副本）。
4. **Bento-Weave `7:5` 一屏 Studio 首页与资源视图（ED-3）**：
   - 新增 `apps/web/src/components/studio/AuthDialog.vue` 与 `apps/web/src/views/StudioHomeView.vue`：严格锁定 `h-dvh overflow-hidden` 一屏外壳（零外层垂直滚动条），实现左侧导航 + 开始创作 `7:5` 非对称场景卡片/数据上下文仪器舱/瑞士编号台账/底部四色光栅指令舱与置顶上传浮层（支持拖入 `.xlsx`/`.csv` 上传），以及我的看板、我的文件（含保存说明与前 20 行预览）、系统数据集、智能体与管理员系统管理视图。
5. **A-对话工作台三轨编辑器与路由衔接（ED-4、ED-5）**：
   - 新增 `EditorChatRail.vue`（多段会话菜单 + 实时字段显隐浮层 + `@ 引用` 弹窗 + LOGO 06-F 思考动画 + 错误重试）、`EditorPaletteRail.vue`（12 类组件分组拖拽库）、`EditorPropertyPanel.vue`（比例预设 + `3~12` 连续滑块 + 各组件属性 + 文本列数值聚合实时拦截 + 显式联动配置）及 `DashboardEditorView.vue`（多页双击原地改名与零弹窗新建页、12 列拖拽排布与缩放、一步窗体内全屏预览 + `Esc` 退出、脏草稿离开拦截、联动删除阻断、换源影响确认与 409 冲突弹窗）。
   - 在 `router/index.ts` 注册 `/studio` 与 `/studio/dashboards/:id`；在 `App.vue` 令 `/studio*` 路由独立接管顶栏避免双顶栏；在 `AppHeader.vue` 新增「AI 看板」入口，保持既有 `/`、`/agents`、`/models` 与 `/renderer-preview` 完全兼容。
6. **契约同步、单元测试与自检（ED-6）**：同步更新 `docs/接口契约.md`，新增 `apps/api/tests/test_conversations.py`，完成全部前后端开发检查并清零全部 ESLint 警告。

### 改动文件

- `apps/api/app/dashboard_planner.py`（新增）
- `apps/api/app/routers/conversations.py`（新增）
- `apps/api/app/main.py`
- `apps/api/tests/test_conversations.py`（新增）
- `apps/web/src/api/client.ts`
- `apps/web/src/stores/auth.ts`（新增）
- `apps/web/src/stores/editor.ts`（新增）
- `apps/web/src/components/ThemeSwitcher.vue`
- `apps/web/src/components/AppHeader.vue`
- `apps/web/src/components/studio/AuthDialog.vue`（新增）
- `apps/web/src/components/editor/EditorChatRail.vue`（新增）
- `apps/web/src/components/editor/EditorPaletteRail.vue`（新增）
- `apps/web/src/components/editor/EditorPropertyPanel.vue`（新增）
- `apps/web/src/views/StudioHomeView.vue`（新增）
- `apps/web/src/views/DashboardEditorView.vue`（新增）
- `apps/web/src/router/index.ts`
- `apps/web/src/App.vue`
- `docs/接口契约.md`
- `docs/milestones/README.md`
- `docs/milestones/03-ai-dashboards/README.md`
- `docs/milestones/03-ai-dashboards/开发任务.md`
- `docs/milestones/03-ai-dashboards/logs/develop/2026-12-21-songjiuzhang-studio-editor.md`（本日志）

### 检查结果

- 后端 `ruff check app tests` + `ruff format --check app tests`：通过（`All checks passed! 31 files already formatted`）。
- 前端 `pnpm typecheck`：通过（0 errors）。
- 前端 `pnpm lint`：通过（0 errors / 0 warnings）。
- 前端 Prettier 校验（阶段四全部新增与修改文件）：通过。
- 前端 `pnpm build`：通过（`vite build` 成功构建，耗时 19.30s）。
- 未执行全量测试与 E2E（按协作分工交测试角色执行）。

### 自检结果

- 增量后端单元测试 `python -m unittest discover -s tests -p "test_conversations.py" -v`：2/2 通过（1.811s），覆盖多段会话 CRUD 与跨用户 404 隔离、首条自动标题、离线生成与复合增量编辑、澄清保旧草稿、409 乐观锁冲突与模型失败不静默回退离线。
- 受影响后端单测 `python -m unittest discover -s tests -p "test_dashboard_protocol.py" -v`：5/5 通过（2.783s）。
