# 阶段三：页面协议与渲染器

- 角色：开发
- 人员：songjiuzhang
- 模块：`apps/api`、`apps/web`
- 里程碑：03-ai-dashboards
- 关联：PR-1 ~ PR-6
- 跳过环节：产品、设计（沿用已定稿的 03 需求文档、决策记录与 A-对话工作台设计规范中的 12 类平权组件与 12 列栅格约定）

## 2026-12-21 13:25 完成阶段三多页看板页面协议、双端校验与自研 Vue Renderer 开发与自检

- 分支：feature/rina
- 状态：待验证｜已完成多页看板协议 v1.0（12 类平权组件 + 12 列自由栅格）、后端 Pydantic 严格结构/语义/权限白名单复验与草稿 CRUD 乐观锁路由、前端 JSON Schema + Ajv 校验器、自研轻量 Vue Renderer（接入 TanStack Table v9 + Apache ECharts 按需构建与双维主题联动）及 `/renderer-preview` 演练页；后端受影响单测（9/9）、`ruff`、`pnpm typecheck`、`pnpm lint`（0 报错 / 0 警告）、变动文件 Prettier 与 `pnpm build` 全部通过｜待测试角色执行正式接口/权限验证、前端渲染器浏览器验收及既有 E2E 回归｜交测试角色验收

### 过程

1. **规划与依赖（PR-1、PR-3）**：在 `docs/milestones/03-ai-dashboards/开发任务.md` 拆解阶段三任务 `PR-1 ~ PR-6` 并同步更新里程碑索引摘要；在 `apps/web` 安装 `ajv`、`@tanstack/vue-table`（v9）与 `echarts`。
2. **后端页面协议与复验引擎（PR-1）**：新增 `apps/api/app/dashboard_protocol.py`，定义协议 `v1.0` 的严格模型（`extra="forbid"`，禁止未声明字段与 `NaN/Infinity`）、12 类平权组件注册表（`heading`、`text`、`action-button`、`filter-bar`、`select-filter`、`search-input`、`segment-filter`、`metric-card`、`line-chart`、`bar-chart`、`pie-chart`、`data-table`）、JSON Schema 导出函数及 `validate_dashboard_schema()`（独立复验页面/节点 ID 唯一性、页名唯一性、切页目标有效性、同页筛选引用合法性、当前用户数据集访问权限、开放列白名单及非数值字段禁止 `sum/avg/min/max` 聚合）。
3. **看板协议与草稿 CRUD 路由（PR-2）**：新增 `apps/api/app/routers/dashboards.py` 并挂载至 `apps/api/app/main.py`，实现 `GET /api/dashboards/protocol`、`POST /api/dashboards/validate` 与 `/api/dashboards` 草稿 CRUD（跨用户 404 隔离、`expectedRevision` 乐观锁 409 冲突保护、落库前强制协议复验 422 拦截且保留旧草稿）。
4. **前端协议、JSON Schema 与 Ajv 校验器（PR-3）**：新增 `apps/web/src/protocol/`（`types.ts`、`registry.ts`、`schema.ts`、`validator.ts`、`sample.ts`、`index.ts`），基于 Ajv 编译 Draft-07 严格 Schema，补齐跨节点语义校验、删除联动组件依赖检查 `findNodeDependents`、更换数据集影响分析 `analyzeDatasetChange` 以及覆盖 12 类组件的多页合成销售订单示例适配器。
5. **自研轻量 Vue Renderer 与 12 类组件（PR-4）**：新增 `apps/web/src/renderer/`：
   - `runtime.ts`：分离运行时筛选/排序/分页与持久化 Schema；支持查询联动、重置清空用户输入但严格保留看板与组件 `fixedFilters`、翻页不影响指标卡与图表全量汇总、去重选项缓存及后端 `/api/datasets/{id}/query` 默认适配器；
   - `echarts.ts`：按需注册 ECharts 折线/柱状/环形模块与 Canvas 渲染器，实时读取 `--c1 ~ --c4` 四色和弦与深浅模式变量；
   - `widgets/*`：实现 12 类平权组件及 `UnknownWidget.vue` 安全降级卡片，其中 `DataTableWidget.vue` 基于 `@tanstack/vue-table` v9 + `packages/ui` `Table`/`Pagination`/`Badge` 驱动受控排序与分页，统一区分加载态、空态（提供重置）与连接失败重试态；
   - `DashboardRenderer.vue`：设计态/预览态/正式展示态/只读分享态共用同一渲染内核，12 列自由栅格自适应移动端堆叠。
6. **API 扩展与演练入口（PR-5）**：在 `apps/web/src/api/client.ts` 新增看板协议、校验、草稿 CRUD 与数据集查询方法（兼容 409/422 对象型 `detail.message`）；在 `apps/web/src/router/index.ts` 注册独立演练路由 `/renderer-preview`（`RendererPreviewView.vue`），不改动既有 `/`、`/agents`、`/models` 页面行为。
7. **契约同步与单测自检（PR-6）**：同步更新 `docs/接口契约.md`，新增 `apps/api/tests/test_dashboard_protocol.py`（5 项核心场景），完成前后端开发检查与增量单测自检。

### 改动文件

- `apps/api/app/dashboard_protocol.py`（新增）
- `apps/api/app/routers/dashboards.py`（新增）
- `apps/api/app/main.py`
- `apps/api/tests/test_dashboard_protocol.py`（新增）
- `apps/web/package.json`
- `pnpm-lock.yaml`
- `apps/web/src/api/client.ts`
- `apps/web/src/router/index.ts`
- `apps/web/src/protocol/types.ts`（新增）
- `apps/web/src/protocol/registry.ts`（新增）
- `apps/web/src/protocol/schema.ts`（新增）
- `apps/web/src/protocol/validator.ts`（新增）
- `apps/web/src/protocol/sample.ts`（新增）
- `apps/web/src/protocol/index.ts`（新增）
- `apps/web/src/renderer/runtime.ts`（新增）
- `apps/web/src/renderer/echarts.ts`（新增）
- `apps/web/src/renderer/DashboardRenderer.vue`（新增）
- `apps/web/src/renderer/index.ts`（新增）
- `apps/web/src/renderer/widgets/HeadingWidget.vue`（新增）
- `apps/web/src/renderer/widgets/TextWidget.vue`（新增）
- `apps/web/src/renderer/widgets/ActionButtonWidget.vue`（新增）
- `apps/web/src/renderer/widgets/FilterBarWidget.vue`（新增）
- `apps/web/src/renderer/widgets/SelectFilterWidget.vue`（新增）
- `apps/web/src/renderer/widgets/SearchInputWidget.vue`（新增）
- `apps/web/src/renderer/widgets/SegmentFilterWidget.vue`（新增）
- `apps/web/src/renderer/widgets/MetricCardWidget.vue`（新增）
- `apps/web/src/renderer/widgets/ChartWidget.vue`（新增）
- `apps/web/src/renderer/widgets/DataTableWidget.vue`（新增）
- `apps/web/src/renderer/widgets/UnknownWidget.vue`（新增）
- `apps/web/src/views/RendererPreviewView.vue`（新增）
- `docs/接口契约.md`
- `docs/milestones/README.md`
- `docs/milestones/03-ai-dashboards/README.md`
- `docs/milestones/03-ai-dashboards/开发任务.md`
- `docs/milestones/03-ai-dashboards/logs/develop/2026-12-21-songjiuzhang-protocol-renderer.md`（本日志）

### 检查结果

- 后端 `ruff check app tests` + `ruff format --check app tests`：通过（`All checks passed! 28 files already formatted`）。
- 前端 `pnpm typecheck`：通过（0 errors）。
- 前端 `pnpm lint`：通过（0 errors / 0 warnings）。
- 前端 Prettier 校验（本步全部新增与修改文件）：通过（注：Windows 工作区下既有存量文件因 Git CRLF 检出触发行尾差异，未改写无关存量文件）。
- 前端 `pnpm build`：通过（`vite build` 成功产物生成，耗时 12.99s）。
- 未执行 E2E 与全量测试（按协作分工交测试角色执行）。

### 自检结果

- 增量后端单元测试 `python -m unittest discover -s tests -p "test_dashboard_protocol.py" -v`：5/5 通过（1.831s），覆盖 12 类组件协议校验、未知组件与脚本字段拒绝、页名/节点 ID/引用语义复验、跨用户数据集越权与非数值列聚合拦截、草稿 CRUD 与乐观锁 409 冲突。
- 受影响后端兼容单测 `python -m unittest discover -s tests -p "test_api.py" -v`：4/4 通过（0.275s），确认 `main.py` 路由挂载不影响既有单用户接口。

## 2026-12-21 14:23 修复第 4 轮缺陷 DEF-FE-02 与 DEF-FE-03

- 分支：feature/rina
- 状态：待验证｜已修复重要缺陷 `DEF-FE-02`（移除 `/renderer-preview` 重复 `<AppHeader>`，正式展示态通过 `useWorkspaceStore().formal` 联动隐藏外层顶栏与演练控制条并支持右上角「退出正式展示」/ `Esc` 返回、离开路由自动恢复）与建议项 `DEF-FE-03`（`dataAdapter` 显式追踪 `simulateError` 依赖，且 `DashboardRenderer` 监听 `dataAdapter` 变化自动递增 `queryEpoch` 触发全页重查）；`pnpm typecheck`、`pnpm lint`（0 报错 / 0 警告）、变动文件 Prettier 与 `pnpm build` 全部通过｜待测试角色对 `/renderer-preview` 复验 `DEF-FE-02` 与 `DEF-FE-03`｜交测试角色复测

### 过程

1. 核对第 4 轮测试报告 `docs/milestones/03-ai-dashboards/测试报告.md` 与测试日志 `docs/milestones/03-ai-dashboards/logs/test/2026-12-21-songjiuzhang-protocol-renderer-test.md`，确认需修复重要缺陷 `DEF-FE-02` 并一并优化建议项 `DEF-FE-03`。
2. **`DEF-FE-02` 修复**：
   - 在 `apps/web/src/views/RendererPreviewView.vue` 移除重复挂载的 `<AppHeader>`（统一由根组件 `App.vue` 承载，消除设计/预览态双顶栏）；
   - `setMode` 与 `onMounted` / `onBeforeUnmount` 同步维护 `useWorkspaceStore().formal = mode === 'present'`，进入「正式展示」时同时隐藏外层全局顶栏与演练控制条，仅在右上角保留「退出正式展示」按钮并支持 `Esc` 一键返回预览态，离开路由时自动恢复 `ws.formal = false` 避免影响其他页面。
3. **`DEF-FE-03` 修复**：
   - 在 `apps/web/src/views/RendererPreviewView.vue` 的 `dataAdapter` `computed` 中显式读取 `const shouldFail = simulateError.value` 再构造适配器，确保开关切换时产生新的 `dataAdapter` 引用；
   - 在 `apps/web/src/renderer/DashboardRenderer.vue` 中监听 `[props.schema.defaultDatasetId, props.dataAdapter]` 变化时除清空去重选项缓存外同步递增 `queryEpoch.value += 1`，保证切换模拟失败/恢复数据源时全页指标卡、图表与明细表即时重新请求。

### 改动文件

- `apps/web/src/views/RendererPreviewView.vue`
- `apps/web/src/renderer/DashboardRenderer.vue`
- `docs/milestones/03-ai-dashboards/logs/develop/2026-12-21-songjiuzhang-protocol-renderer.md`（追加本节）

### 检查结果

- `pnpm typecheck`：通过（0 errors）。
- `pnpm lint`：通过（0 errors / 0 warnings）。
- Prettier（`RendererPreviewView.vue`、`DashboardRenderer.vue`）：通过。
- `pnpm build`：通过（`vite build` 耗时 23.52s）。
- 本次改动仅涉及前端预览页与渲染器，未修改后端代码与对外接口契约；按分工未执行 E2E，交测试角色复测。

### 自检结果

- 本次无后端改动；前端无配置单测框架，已通过 `vue-tsc`、`eslint`、Prettier 与 `vite build` 静态及构建自检。
