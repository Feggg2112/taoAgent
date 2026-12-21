# high-fidelity-ui

- 角色：开发
- 人员：songjiuzhang
- 模块：`docs/`、`packages/ui`、`apps/web`
- 里程碑：03-ai-dashboards

## 2026-12-21 16:19 重启里程碑 03 并拆解阶段六「高保真视觉与组件交互还原」开发任务

- 分支：feature/rina
- 状态：进行中｜里程碑 03 状态已重开，阶段六（HF-1 ~ HF-6）任务拆分与高保真设计稿索引已落盘｜待用户确认后开始阶段六代码实现｜开发按 HF-1 ~ HF-6 顺序执行高保真还原

### 过程

按用户指令将基于 `A-对话工作台.html` 生成的全套高保真设计文档与页面/组件 SVG 视觉稿还原工作纳入里程碑 `03-ai-dashboards` 实施：

1. 将根层 `docs/README.md`、`docs/milestones/README.md` 与 `docs/milestones/03-ai-dashboards/README.md` 的里程碑 `03-ai-dashboards` 状态由「已完成」恢复为「进行中」，保留阶段一～五全部验收记录，补充阶段六范围与结论摘要。
2. 在 `docs/milestones/03-ai-dashboards/开发任务.md` 新增 **阶段六：高保真视觉与组件交互还原（HF-1 ~ HF-6）**，将根层 4 份页面级设计文档 + 8 张页面 SVG 与 18 份组件级设计文档 + 18 张组件 SVG 拆解为 6 项有序可验收的开发任务。
3. **跨角色必要链接同步**：在 `docs/milestones/03-ai-dashboards/设计规范.md` 的「方案索引」补充指向根层高保真主规范、页面级设计文档/SVG 与组件级索引的相对链接，未修改原设计规范语义。

### 改动文件

- `docs/README.md`
- `docs/milestones/README.md`
- `docs/milestones/03-ai-dashboards/README.md`
- `docs/milestones/03-ai-dashboards/开发任务.md`
- `docs/milestones/03-ai-dashboards/设计规范.md`（仅同步必要高保真文档与 SVG 索引链接）
- `docs/milestones/03-ai-dashboards/logs/develop/2026-12-21-songjiuzhang-high-fidelity-ui.md`

### 检查结果

- 校验本次涉及的 5 份 Markdown 文档全部相对链接：`0` 处断链。
- 纯文档任务拆分与状态更新，未改动代码，未执行 Lint / 类型 / 构建与测试命令。

### 自检结果

已核对里程碑索引、当前里程碑状态、阶段六任务依赖顺序与高保真设计文档引用路径，未执行 `git commit` 或 `git push`。

## 2026-12-21 16:49 完成阶段六（HF-1 ~ HF-6）全站高保真视觉与组件交互还原

- 分支：feature/rina
- 状态：待验证｜阶段六 HF-1 ~ HF-6 全部高保真代码实现、`pnpm typecheck`、`pnpm lint`（0 errors, 0 warnings）与 `pnpm build` 已通过｜待测试角色执行高保真页面/组件交互与回归验收｜测试角色按阶段六改动范围执行实测与回归并出具报告

### 过程

严格对照根层 `docs/设计规范.md`、`docs/design/交互与状态.md`、4 份页面设计文档 + 8 张页面 SVG 与 18 份组件设计文档 + 18 张组件 SVG，在保持全部既有后端契约、账号/分享隔离逻辑与单表工作台路由（`/`、`/agents`、`/models`）零破坏的前提下，完成了阶段六 6 项任务：

1. **HF-1（令牌、全站动效与通用原子控件校准）**：
   - 在 `packages/ui/src/styles/tokens.css` 补齐阴影/字体/Studio 顶栏尺寸令牌与完整关键帧动效库（`viewEnter`、`pageSlideRight/Left`、`tilePopIn`、`popDown/Up`、`drawerIn`、`auroraDrift`、`waveBar`、`orbitSpin`、`bentoFloat`、`toastIn`、`aiPulse` 与 View Transition）。
   - 校准 `packages/ui` 的 `Button`（圆角/按压微缩/主按钮悬停微抬光晕/新增 `mini` 尺寸）、`Badge`（新增 `success` / `warning` 语义态）、`Dialog` / `AlertDialog`（`blur(3px)` 毛玻璃遮罩、圆角 `16px` 与 `tilePopIn` 入场）及 `DropdownMenuContent`（`13px` 圆角与 `popDown` 入场）。
   - 校准 `ThemeSwitcher.vue` 四色重叠圆点（`9px`、`-2.5px`、`border-[1.2px]`）、`284px` 浮层、三段 `.seg` 外观控件与 2×2 色卡；新增全局高保真胶囊 Toast（`useToast.ts` + `StudioToast.vue`）并挂入 `App.vue`；在 `apps/web/src/styles/main.css` 抽离 `.as-*` 前缀 Studio 高保真样式基元，零污染旧工作台样式。
2. **HF-2 & HF-3（Studio `100dvh` 外壳、开始创作台、资源管理视图与认证卡）**：
   - 新增 `StudioStartPane.vue` 还原 Bento-Weave `7:5` 非对称开始创作台：48px 径向网格 + 双极光柔光背景、四色斜切光栅导语、`1+2` 多色动态 SVG 情景卡片、06-F 就绪数据上下文仪器舱、瑞士编号最近工作台账与底部四色光栅顶线指令舱（含拖入上传 `.drag-over` 态与置顶固定+局部滚动附件/智能体浮层）。
   - 重构 `StudioHomeView.vue` 外壳为 `54px` 固定顶栏（LOGO 06-F + `STUDIO` 标签、单表入口、`?` 指引浮层、主题切换器、`30×30` 头像账号浮层）+ `208px` 左导航（顶部主按钮「+ 新建看板」与底部账号卡片栏），并在统一 `.pane-shell` 固定页头+局部滚动结构下高保真还原「我的看板」（缩略图表卡 + 双击/铅笔原地改名 + IME 搜索 + 虚线新建卡）、「我的文件」（`320px:1fr` 左右双栏实时前 6 行预览与 `#/T` 字段胶囊，融合个人文件与系统开放数据集）、「智能体」（单栏 / `1fr:352px` 原地滑入配置抽屉）、「我的分享」与「系统管理」（五类平级标签 + 安全边界提示条 + 右侧新增数据库连接抽屉）。
   - 升级 `AuthDialog.vue` 为高保真 `420px` 居中认证卡（LOGO 06-F + `STUDIO` 微标签 + 未登录独立 `ThemeSwitcher` + `.as-notice` 提示条 + `.as-err-box` 错误反馈）。
3. **HF-4（看板编辑器三轨、AI 对话栏、拖拽组件库与单页属性检查器）**：
   - 重构 `DashboardEditorView.vue` 为 `54px` 三簇顶栏（返回工作区、原地改名、状态胶囊、按需保存、紧凑工具簇、版本/分享/指引/账号浮层）+ `calc(100dvh - 54px)` 四栏网格（`54px` 可折叠三轨竖栏 + 可收缩二级侧栏 + 吸顶多页签与方向滑入 12 列自由画布 + 按需 `280px` 属性栏、`≤1320px` 悬浮抽屉、`≤760px` 弹窗兜底），补齐 Arm-on-Grip 左上手柄、右上设置图标、右下角斜纹指针拖拽缩放 `3~12` 列、AI 定位双次光晕脉冲、窗体内全屏预览毛玻璃退出胶囊与 `Esc` 逐层退出。
   - 重构 `EditorChatRail.vue`（5 段式纵向结构：Gemini 会话下拉、数据与「字段 N/M」实时显隐条、不对称用户气泡 + 06-F 头像 AI 回复 + 可点击定位变更胶囊 + 末条回退、按需已选组件上下文条、`@ 引用` 与智能体浮层）、`EditorPaletteRail.vue`（3 分组 12 组件双列网格带 `GripVertical` 抓握暗示）与 `EditorPropertyPanel.vue`（身份头、单页无 Tab 专属属性、`.as-seg` 预设与 `.as-col-slider` 滑块、文本聚合冲突 `.as-err-box` 拦截与单组件恢复默认）。
4. **HF-5（12 类画布平权业务组件与访客只读分享页）**：
   - 打磨 `DashboardRenderer.vue` 与全部 10 个 Widget（覆盖 12 类注册组件）：标题 H1/H2 强调竖条与编辑虚线/预览无框态、文本与操作按钮卡片、紧凑组合筛选栏与 3 类独立筛选控件（点击防误选）、指标卡四色交响迷你趋势图 `.spark`、折线/柱状图与四色环图（`--c1/--c3/--c4/--c2` + 中央总计 + 双列百分比图例）、明细表金额加粗 `750` 字重与空态重置。
   - 升级 `ShareView.vue` 为 `100dvh` 纯净独立舞台 + 右上角毛玻璃只读快照浮标（不含编辑/导航/对话/原文件下载入口）+ 高保真居中 `420px` 密码门禁。

### 改动文件

- `packages/ui/src/styles/tokens.css`
- `packages/ui/src/components/ui/button/index.ts`
- `packages/ui/src/components/ui/badge/index.ts`
- `packages/ui/src/components/ui/dialog/DialogContent.vue`
- `packages/ui/src/components/ui/alert-dialog/AlertDialogContent.vue`
- `packages/ui/src/components/ui/dropdown-menu/DropdownMenuContent.vue`
- `apps/web/src/styles/main.css`
- `apps/web/src/App.vue`
- `apps/web/src/composables/useToast.ts`（新增）
- `apps/web/src/components/StudioToast.vue`（新增）
- `apps/web/src/components/ThemeSwitcher.vue`
- `apps/web/src/components/studio/AuthDialog.vue`
- `apps/web/src/components/studio/StudioStartPane.vue`（新增）
- `apps/web/src/views/StudioHomeView.vue`
- `apps/web/src/components/editor/EditorChatRail.vue`
- `apps/web/src/components/editor/EditorPaletteRail.vue`
- `apps/web/src/components/editor/EditorPropertyPanel.vue`
- `apps/web/src/views/DashboardEditorView.vue`
- `apps/web/src/renderer/DashboardRenderer.vue`
- `apps/web/src/renderer/widgets/HeadingWidget.vue`
- `apps/web/src/renderer/widgets/TextWidget.vue`
- `apps/web/src/renderer/widgets/ActionButtonWidget.vue`
- `apps/web/src/renderer/widgets/FilterBarWidget.vue`
- `apps/web/src/renderer/widgets/SelectFilterWidget.vue`
- `apps/web/src/renderer/widgets/SearchInputWidget.vue`
- `apps/web/src/renderer/widgets/SegmentFilterWidget.vue`
- `apps/web/src/renderer/widgets/MetricCardWidget.vue`
- `apps/web/src/renderer/widgets/ChartWidget.vue`
- `apps/web/src/renderer/widgets/DataTableWidget.vue`
- `apps/web/src/views/ShareView.vue`
- `docs/milestones/03-ai-dashboards/开发任务.md`
- `docs/milestones/03-ai-dashboards/logs/develop/2026-12-21-songjiuzhang-high-fidelity-ui.md`

### 检查结果

- `pnpm typecheck`：通过（0 错误）。
- `pnpm lint`（`eslint apps/web packages/ui`）：通过（0 errors，0 warnings）。
- `pnpm build`（`vue-tsc --noEmit && vite build`）：通过（生产包构建成功）。
- 变动文件 Prettier 格式化与 ESLint 修复已完成；未修改后端代码与 `docs/接口契约.md`，无需重跑后端单元测试；按分工未执行 E2E（交测试角色验收）。

### 自检结果

- 已核对全部改动均在开发写入范围内，未触及旧单表工作台路由（`/`、`/agents`、`/models`）的业务逻辑与既有 E2E 选择器。
- 已完成任务清单状态更新与开发日志追加，未执行 `git commit` 或 `git push`。

## 2026-12-21 17:03 彻底摒弃旧单表页面与兼容代码，全站统一采用新多用户 AI 看板平台

- 分支：feature/rina
- 状态：待验证｜已按用户明确要求彻底移除旧单表工作台前后端兼容代码，根路径 `/` 统一为新多用户 AI 看板工作台，且全套前后端检查、构建与受影响单测通过｜待测试角色执行新平台全链路验收并重构旧 E2E 脚本｜测试角色按新路由（`/`、`/dashboards/:id`、`/share/:token`）验收并更新 E2E

### 过程

响应用户「彻底摒弃旧的，全部采用新的，不做兼容」的明确决策，执行全栈清理与统一：

1. **前端彻底移除旧单表工作台**：
   - 重写 `apps/web/src/router/index.ts`：统一为 `/`（`StudioHomeView`）、`/dashboards/:id`（`DashboardEditorView`）、`/share/:token`（`ShareView`）与兜底重定向 `/`，移除旧 `WorkspaceView`、`/agents`、`/models`、`/renderer-preview` 与冗余 `/studio` 并存路由。
   - 精简 `apps/web/src/App.vue`、`stores/theme.ts`、`vite.config.ts`（移除 SheetJS CJS 包装插件与 Web Worker 配置）与 `api/client.ts`（移除旧 `/api/agents`、`/api/models`、`/api/plan` 客户端方法，补全管理员全套模型/开放数据集/内置智能体 CRUD 与模型测试方法）。
   - 物理删除全部旧前端源码：4 个旧视图（`WorkspaceView`、`AgentsView`、`ModelsView`、`RendererPreviewView`）、11 个旧业务组件（`AppHeader`、`ChatBubble`、`ChatComposer`、`DataTable`、`EmptyState`、`FieldPanel`、`FileDropzone`、`MetricCard`、`PreviewToolbar`、`ReportChart`、`SearchForm`）、2 个旧 Store（`workspace.ts`、`config.ts`）、`types/spec.ts`、`utils/format.ts`、`workers/` 与 `vendor/`（含 937KB SheetJS 包）。
   - 在 `StudioHomeView.vue` 移除「单表查询台」「渲染器演练页」等旧入口，并在「系统管理」视图完整补齐数据库连接、开放数据集、AI 模型（含连通测试）与内置智能体的右侧 `352px` 原地配置抽屉与删除操作；同步修正 `DashboardEditorView.vue` 所有返回跳转至 `/`。
2. **后端彻底移除旧单用户兼容路由与遗留模块**：
   - 精简 `apps/api/app/main.py` 与 `apps/api/app/security.py`：移除旧 `/api/agents`、`/api/models`、`/api/models/test`、`/api/plan` 兼容路由与 `migrate_legacy_config`，新增 `ensure_default_builtin_agent` 幂等保障首次启动存在默认内置智能体。
   - 在 `apps/api/app/routers/admin.py` 新增 `POST /api/admin/models/{model_id}/test`，供新系统管理页测试模型连通性。
   - 物理删除旧后端模块与单测：`config_store.py`、`planner.py`、`offline.py`、`schemas.py`、`tests/test_api.py`、`tests/test_protocol.py`；同步更新 `tests/test_platform_auth.py`。
3. **契约与文档同步**：
   - 同步更新 `docs/README.md` 与 `docs/接口契约.md`，移除旧单表工作台路由与旧单用户兼容接口，补充 `POST /api/admin/models/{model_id}/test` 与统一 SPA 路由定义。

### 改动文件

- 前端修改：`apps/web/src/router/index.ts`、`apps/web/src/App.vue`、`apps/web/vite.config.ts`、`apps/web/src/stores/theme.ts`、`apps/web/src/api/client.ts`、`apps/web/src/views/StudioHomeView.vue`、`apps/web/src/views/DashboardEditorView.vue`
- 前端删除：`apps/web/src/views/{WorkspaceView,AgentsView,ModelsView,RendererPreviewView}.vue`、`apps/web/src/components/{AppHeader,ChatBubble,ChatComposer,DataTable,EmptyState,FieldPanel,FileDropzone,MetricCard,PreviewToolbar,ReportChart,SearchForm}.vue`、`apps/web/src/stores/{workspace,config}.ts`、`apps/web/src/types/spec.ts`、`apps/web/src/utils/format.ts`、`apps/web/src/workers/`、`apps/web/src/vendor/`
- 后端修改：`apps/api/app/main.py`、`apps/api/app/security.py`、`apps/api/app/routers/admin.py`、`apps/api/tests/test_platform_auth.py`
- 后端删除：`apps/api/app/{config_store,planner,offline,schemas}.py`、`apps/api/tests/{test_api,test_protocol}.py`
- 文档同步：`docs/README.md`、`docs/接口契约.md`、`docs/milestones/03-ai-dashboards/logs/develop/2026-12-21-songjiuzhang-high-fidelity-ui.md`

### 检查结果

- `pnpm typecheck`：通过（0 错误）。
- `pnpm lint`（`eslint apps/web packages/ui`）：通过（0 errors，0 warnings）。
- `pnpm build`：通过（移除了旧 937KB SheetJS Worker 产物，生产构建成功）。
- 后端 `apps/api/.venv/Scripts/python.exe -m ruff check app tests`：通过（`All checks passed!`）。

### 自检结果

- 执行受影响后端单元测试：`test_platform_auth.py`（4/4 OK）、`test_versions_shares.py`（4/4 OK）。
- 提醒下游测试角色：旧单表 E2E（`e2e/browser.cjs`、`e2e/csv.cjs`）已不再适用，需按新统一路由（`/`、`/dashboards/:id`、`/share/:token`）与高保真阶段六验收标准执行测试并更新 E2E。
- 未执行 `git commit` 或 `git push`。

## 2026-12-21 17:18 修复个人文件上传字段名错配、历史文件无数据集挂载及我的文件按钮无响应缺陷

- 分支：feature/rina
- 状态：待验证｜已修复个人文件 `name` 字段映射错配、补建孤立文件数据集及「我的文件」按钮联动与编辑器对话栏上传能力，全部前端检查与构建通过｜待复测验证上传、附件列表与建看板全链路｜测试角色或用户刷新复测文件上传与创建看板链路

### 过程

定位用户反馈的 6 项文件上传与管理异常，确认共同根因为后端 `files.py` 序列化文件名字段为 `name`，而前端 `UploadedFileRecord` 误写为 `originalName`，导致上传 201 返回后读取 `uploaded.originalName.replace(...)` 抛出异常并中断后续个人数据集创建：

1. **严格对齐前后端文件契约**：将 `apps/web/src/api/client.ts` 中 `UploadedFileRecord.originalName` 修正为 `name`，同步校准 `previewFile` 返回类型为 `{columns, rows, total, page, pageSize}`。
2. **修复上传、列表显示、删除与按钮联动（`StudioHomeView.vue`）**：
   - 将文件名称引用全部改为 `file.name`（含左侧个人文件列表、右栏实时预览标题、删除确认弹窗与 Toast 提示）。
   - 新增 `ensureFileDataset()` 并在 `refreshWorkspaceData()` 中自动为历史上已上传但缺失对应 `Dataset` 的孤立个人文件补建个人数据集，确保既有与新上传文件均立即可见于底部指令舱附件列表。
   - 新增 `createDashboardFromPreview()` 与 `usePreviewAsStartDataset()`，彻底打通「我的文件」视图的「以此数据新建看板」与「设为创作数据源」按钮。
   - 优化 `confirmDeleteFile()`：删除个人文件前先清理其关联个人数据集，避免无看板引用时因数据集外键触发 409 无法删除。
3. **补齐编辑器对话栏文件上传与拖入挂载（`EditorChatRail.vue`）**：在编辑器数据源浮层顶部增加置顶固定「上传 Excel / CSV」按钮，并支持直接向对话输入框拖入 `.xlsx / .csv` 自动上传、建数据集并挂载切换。

### 改动文件

- `apps/web/src/api/client.ts`
- `apps/web/src/views/StudioHomeView.vue`
- `apps/web/src/components/editor/EditorChatRail.vue`
- `docs/milestones/03-ai-dashboards/logs/develop/2026-12-21-songjiuzhang-high-fidelity-ui.md`

### 检查结果

- `pnpm typecheck`：通过（0 错误）。
- `pnpm lint`（`eslint apps/web packages/ui`）：通过（0 errors，0 warnings）。
- `pnpm build`：通过（生产构建成功）。

### 自检结果

- 仅涉及前端字段对齐与交互修复，未修改后端代码与接口契约，未执行 `git commit` 或 `git push`。
