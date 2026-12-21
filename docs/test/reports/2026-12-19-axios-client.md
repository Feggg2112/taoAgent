# 前端 API 客户端引入 Axios 测试报告

- 测试人员：Rina
- 分支：main
- 里程碑：无
- 范围：增量（`apps/web/package.json`、`apps/web/src/api/client.ts` 及直接调用方 `stores/config.ts`、`stores/workspace.ts` 与关联页面）

## 第 1 轮（2026-12-19）

- 验收方式：同会话自检
- 复核者及独立证据：旧记录未单列，待核实，不据此认定独立复核。
- 基线：`19a26ac`
- 被测工作区：未暂存修改含 Monorepo 迁移与本次 `README.md`、`docs/架构设计.md`；新增 `apps/`、`packages/`、`e2e/`、`pnpm-lock.yaml`、`docs/logs/develop/2026-12-19-jiuzhang-song-rina-axios-client.md` 等（`config/agents.json` 测试后已清理还原）
- 被测文件与关联日志：`apps/web/package.json`、`apps/web/src/api/client.ts`、`apps/web/src/stores/config.ts`、`apps/web/src/stores/workspace.ts`、`apps/web/src/views/AgentsView.vue`、`apps/web/src/views/ModelsView.vue`、`docs/logs/develop/2026-12-19-jiuzhang-song-rina-axios-client.md`
- 直接影响与间接影响：直接影响 `httpClient` / `apiRequest` / `api`；间接影响工作台配置初始化、自然语言规划 `POST /api/plan`、智能体管理 `/agents` 与模型管理 `/models` 的增删改查及错误提示
- 实际覆盖：生产构建（`vite preview` + 本地 `8765` FastAPI）下执行 `pnpm e2e`、`pnpm e2e:csv`、Axios 四类异常响应拦截（422 数组 / 400 字符串 / 502 HTML / 断网）、`keepKey` / `savedId` 查询参数传递、真实 `/api/agents` 创建/编辑/删除流程；开发态（`5173` Vite dev server）下确认 `/api/agents` 与 `/api/models` 并发返回 200
- 未覆盖项与原因：`ECONNABORTED` 超时分支（T9）未覆盖，因 `httpClient` 默认不设短超时且当前前端无单元测试框架直接 mock adapter；后端 `make test-api` 未执行，因本次无 `apps/api` 改动
- 剩余风险：1）`BUG-AX-01` 导致智能体/模型 UI 删除不可用（存量 `AlertDialog` 事件顺序问题，非 Axios 引入）；2）`BUG-AX-02` 导致 Vite dev server（`5173`）下 Web Worker 解析示例失败，开发调试受影响，生产构建（`vite preview`）不受影响

| 类型 | 命令 / 用例 | 结果 |
| --- | --- | --- |
| E2E | `BASE_URL=http://127.0.0.1:4173 pnpm e2e`（T1/T2 含 10k×30 与路由弹窗） | 通过（`browser passed`，10k×30 首页 781ms） |
| E2E | `BASE_URL=http://127.0.0.1:4173 pnpm e2e:csv` | 通过（`CSV and XLSX passed`） |
| E2E | `BASE_URL=http://127.0.0.1:5173 pnpm e2e`（开发态） | 失败：`/api/agents` 与 `/api/models` 均 200，但点击示例后提示「解析工具启动失败」（见 `BUG-AX-02`） |
| 专项 | T3：真实 `/api/agents` `POST` 创建 + `PUT` 编辑 | 通过 |
| 专项 | T3：真实 `/api/agents` UI 确认弹窗触发 `DELETE` | 失败：未发出 `DELETE` 请求（见 `BUG-AX-01`；已通过 `curl -X DELETE` 清理临时数据并校验 `config/agents.json`） |
| 专项 | T4：`POST /api/models/test?savedId=m1` 与 `PUT /api/models/m1?keepKey=true` | 通过 |
| 专项 | T5：422 Pydantic 数组 `detail` 解析 | 通过（`name Field required / defaultPageSize Input should be <= 200`） |
| 专项 | T6：400 字符串 `detail` 解析 | 通过（`智能体名称已存在`） |
| 专项 | T7：502 HTML 非 JSON 响应兜底 | 通过（`请求失败（502）`） |
| 专项 | T8：断网 / 连接拒绝兜底 | 通过（`网络异常或服务未启动，请稍后重试`） |
| 专项 | T9：`ECONNABORTED` 超时提示分支 | 跳过：默认无短超时且未单独配置前端单测触发 |
| 单元测试 | `apps/api/tests/test_*.py` | 跳过：本次未修改 `apps/api` |

### 缺陷

| 编号 | 级别 | 描述 | 状态 | 连续复验失败次数（N/2） | 证据 |
| --- | --- | --- | --- | --- | --- |
| BUG-AX-01 | 重要 | 存量问题（非 Axios 引入）：`AgentsView.vue` / `ModelsView.vue` 点击删除二次确认弹窗「删除」后，Reka UI `AlertDialogAction` 先触发 `update:open(false)` 将 `deleteTarget` 置空，随后 `@confirm` 执行 `confirmDelete()` 时 `if (!deleteTarget.value) return` 直接返回，导致 `DELETE /api/agents/{id}` 与 `DELETE /api/models/{id}` 请求均未发出 | 待修复 | 0/2 | Playwright 监听显示 `DELETE requests sent after clicking confirm: []`；`config/agents.json` 仍残留 `Axios测试临时智能体-已改`（已手动清理） |
| BUG-AX-02 | 建议 | 存量开发态问题（非 Axios 引入）：`vite` 开发服务（`127.0.0.1:5173`）加载 `excel-parser.worker.ts?worker_file&type=module` 后触发 `onerror`，工作台提示「解析工具启动失败」；同一代码在 `vite preview` 生产构建（`127.0.0.1:4173`）正常通过 | 待排查 | 0/2 | `5173` 控制台无 `pageerror`，网络面板 worker 与 `query-engine.ts` 均 200，但 `#chat` 输出「解析工具启动失败」；`4173` 执行 `pnpm e2e` 与 `pnpm e2e:csv` 均通过 |

## 结论

不通过（Axios 客户端本身已通过全部可执行验收项 T1–T8，但本轮实测暴露存量重要缺陷 `BUG-AX-01` 阻塞智能体与模型 UI 删除路径，需交开发修复后回归）

## 第 2 轮（2026-12-19）

- 验收方式：同会话自检
- 复核者及独立证据：旧记录未单列，待核实，不据此认定独立复核。
- 基线：`19a26ac`
- 被测工作区：在上一轮基础上新增未暂存改动 `packages/ui/src/components/ui/alert-dialog/AlertDialog.vue`、`apps/web/vite.config.ts` 与 `AGENTS.md`（已加入 `Axios` 并由 collab 重新生成）；`config/agents.json` 回归验证后干净无残留
- 被测文件与关联日志：`packages/ui/src/components/ui/alert-dialog/AlertDialog.vue`、`apps/web/vite.config.ts`、`apps/web/src/views/AgentsView.vue`、`apps/web/src/views/ModelsView.vue`、`docs/logs/develop/2026-12-19-jiuzhang-song-rina-axios-client.md`
- 直接影响与间接影响：直接影响 `AlertDialog` 确认事件顺序与 dev server 下 SheetJS `.cjs` 模块包装；间接影响智能体/模型 UI 删除确认流程与 Vite 开发态（`5173`）Excel/CSV 解析
- 实际覆盖：在 `vite preview`（`4175`）+ 本地 `8765` 回归 `BUG-AX-01`（智能体真实 CRUD 含 UI 删除、模型 mock UI 删除）；在 Vite dev server（`5173`）回归 `BUG-AX-02`（`pnpm e2e` 与 `pnpm e2e:csv`）
- 未覆盖项与原因：T9 超时分支仍未覆盖（原因同第 1 轮）；`4175` 未重复执行未受影响的 `T4–T8` 全集（仅验证本次修复影响面）
- 剩余风险：`BUG-AX-02` 修复引入 ASI 分号缺失导致开发态仍无法启动 Worker（生产构建不受影响）

| 类型 | 命令 / 用例 | 结果 |
| --- | --- | --- |
| 专项 | `BUG-AX-01`：真实 `/api/agents` 新建 → UI 确认弹窗删除 | 通过（已发出 `DELETE /api/agents/{id}`，界面移除，`config/agents.json` 无残留） |
| 专项 | `BUG-AX-01`：`/models` UI 确认弹窗删除（mock） | 通过（已发出 `DELETE /api/models/m-del-1`，弹窗关闭，列表移除） |
| E2E | `BASE_URL=http://127.0.0.1:5173 pnpm e2e`（`BUG-AX-02`） | 失败：控制台报错 `{(intermediate value)} is not a function`，仍提示「解析工具启动失败」 |
| E2E | `BASE_URL=http://127.0.0.1:5173 pnpm e2e:csv`（`BUG-AX-02`） | 失败：等待 `tbody td` 超时 |

### 缺陷

| 编号 | 级别 | 描述 | 状态 | 连续复验失败次数（N/2） | 证据 |
| --- | --- | --- | --- | --- | --- |
| BUG-AX-01 | 重要 | `AlertDialog` 确认按钮抢跑关窗导致 `DELETE` 未发出 | 已关闭（回归通过） | 0/2 | `DELETE` 请求已实际发出（智能体真实接口与模型 mock 均通过），`config/agents.json` 已还原干净 |
| BUG-AX-02 | 建议 | Vite dev server（`5173`）下 Worker 解析示例失败 | 需修复 | 1/2 | `apps/web/vite.config.ts` 中 `const _mod = { exports: {} }` 后缺分号，触发 ASI 被解析为 `{ exports: {} }(function ...)`，`browser.cjs` 捕获报错 `{(intermediate value)} is not a function` |

## 结论

有条件通过（重要缺陷 `BUG-AX-01` 已修复并回归关闭；`BUG-AX-02` 复验仍失败 `1/2`，系 `wrapLocalXlsxCjs()` 缺分号导致开发态 Worker 报错，需交回开发补齐分号后进行第 3 轮回归）

## 第 3 轮（2026-12-19）

- 验收方式：同会话自检
- 复核者及独立证据：旧记录未单列，待核实，不据此认定独立复核。
- 基线：`19a26ac`
- 被测工作区：较第 2 轮仅修改 `apps/web/vite.config.ts` 中 `wrapLocalXlsxCjs()` 包装代码分号，并追加开发日志
- 被测文件与关联日志：`apps/web/vite.config.ts`、`apps/web/src/workers/excel-parser.worker.ts`、`docs/logs/develop/2026-12-19-jiuzhang-song-rina-axios-client.md`
- 直接影响与间接影响：直接影响开发态（`5173`）本地 SheetJS `.cjs` 模块包装；间接影响开发态 Excel/CSV 解析、报表预览与管理页 E2E
- 实际覆盖：在 Vite dev server（`http://127.0.0.1:5173`）+ 本地 `8765` 后端完整执行 `pnpm e2e` 与 `pnpm e2e:csv`
- 未覆盖项与原因：T9（`ECONNABORTED` 超时分支）仍未覆盖（默认无短超时且当前无前端单测 mock adapter）
- 剩余风险：无阻塞或重要缺陷遗留

| 类型 | 命令 / 用例 | 结果 |
| --- | --- | --- |
| E2E | `BASE_URL=http://127.0.0.1:5173 pnpm e2e` | 通过（`browser passed`，10k×30 首页 783ms） |
| E2E | `BASE_URL=http://127.0.0.1:5173 pnpm e2e:csv` | 通过（`CSV and XLSX passed`） |

### 缺陷

| 编号 | 级别 | 描述 | 状态 | 连续复验失败次数（N/2） | 证据 |
| --- | --- | --- | --- | --- | --- |
| BUG-AX-01 | 重要 | `AlertDialog` 确认按钮抢跑关窗导致 `DELETE` 未发出 | 已关闭（第 2 轮通过） | 0/2 | 见第 2 轮记录 |
| BUG-AX-02 | 建议 | Vite dev server（`5173`）下 Worker 解析示例失败 | 已关闭（回归通过） | 0/2 | `5173` 执行 `pnpm e2e` 与 `pnpm e2e:csv` 均全部通过，无控制台报错 |

## 结论

通过（Axios 客户端 T1–T8 全部通过，`BUG-AX-01` 与 `BUG-AX-02` 均已修复并回归关闭，0 遗留缺陷；T9 超时分支已注明未覆盖原因）
