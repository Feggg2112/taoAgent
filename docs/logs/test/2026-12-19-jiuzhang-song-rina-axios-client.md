# 前端 API 客户端引入 Axios

- 角色：测试
- 人员：Rina
- 模块：`apps/web`
- 里程碑：无

## 2026-12-19 05:19 第 1 轮增量验证

- 分支：main
- 状态：需修复｜Axios 替换本身的 T1–T8（除 UI 删除按钮）全部通过，产出测试报告 `docs/test/reports/2026-12-19-axios-client.md`｜发现存量重要缺陷 `BUG-AX-01`（`AlertDialog` 删除确认先置空 `deleteTarget` 导致未发 `DELETE`）与开发态 `BUG-AX-02`（`5173` Worker 启动失败），T9 超时分支未覆盖｜交开发修复 `BUG-AX-01`（及排查 `BUG-AX-02`）后回归验证

### 过程

1. 按工作流程先从改动范围推导正常与边界/失败用例（T1–T9），再核对开发日志与实际差异。
2. 探测到本机已运行 `8765`（FastAPI `/api/health` 200）与 `5173`（Vite dev server 200）。
3. 在 `5173` 执行 `pnpm e2e` 时发现 `GET /api/agents`、`GET /api/models` 均 200，但点击「体验示例数据」提示「解析工具启动失败」（登记 `BUG-AX-02`）。
4. 改用生产构建 `vite preview`（`4173`）执行 `pnpm e2e` 与 `pnpm e2e:csv`，均通过（`browser passed`，10k×30 首页 781ms；`CSV and XLSX passed`）。
5. 使用 Playwright 临时脚本（`4174`）验证 T3–T8：
   - T5（422 Pydantic 数组 `detail`）、T6（400 字符串 `detail`）、T7（502 HTML 非 JSON）、T8（断网）、T4（`savedId=m1` 与 `keepKey=true` 查询参数）全部通过。
   - T3 中真实 `POST /api/agents` 与 `PUT /api/agents/{id}` 成功，但点击确认删除弹窗「删除」后未发出 `DELETE` 请求；检查 `AgentsView.vue` / `ModelsView.vue` / `AlertDialog.vue` 确认系事件顺序导致 `deleteTarget` 被提前置空（登记 `BUG-AX-01`）。
6. 通过 `curl -X DELETE` 清理临时智能体并确认 `config/agents.json` 已恢复原始状态；确认无残留预览服务进程。
7. 编写测试报告 [2026-12-19-axios-client.md](../../test/reports/2026-12-19-axios-client.md)。

### 改动文件

- `docs/test/reports/2026-12-19-axios-client.md`（新增第 1 轮测试报告）
- `docs/logs/test/2026-12-19-jiuzhang-song-rina-axios-client.md`（新增测试日志）

### 检查结果

- `BASE_URL=http://127.0.0.1:4173 pnpm e2e`：通过
- `BASE_URL=http://127.0.0.1:4173 pnpm e2e:csv`：通过
- `BASE_URL=http://127.0.0.1:5173 pnpm e2e`：失败（`BUG-AX-02`）
- Axios 错误解析与参数专项（T4–T8）：通过；T3（创建/编辑通过，UI 删除失败 `BUG-AX-01`）；T9（超时分支未覆盖）
- `apps/api/tests/test_*.py`：未执行（未修改后端）

### 自检结果

- 已核对测试角色范围：未修改业务代码，临时测试数据已清理，`config/agents.json` 无残留。
- 发现的缺陷已按分级登记编号并保留证据与 `0/2` 初始复验计数。
- 未执行 `git commit` / `git push`。

## 2026-12-19 05:22 第 2 轮回归验证

- 分支：main
- 状态：需修复｜`BUG-AX-01` 已回归通过并关闭（智能体真实删除与模型 mock 删除均发出 `DELETE`），`config/agents.json` 已确认干净｜`BUG-AX-02` 第 1 次复验失败（1/2），`5173` 报错 `{(intermediate value)} is not a function`（`wrapLocalXlsxCjs()` 中 `const _mod = { exports: {} }` 后缺分号）｜交开发修复分号后进行第 3 轮回归验证

### 过程

1. 在 `http://127.0.0.1:5173` 执行 `pnpm e2e` 与 `pnpm e2e:csv`，均失败；`browser.cjs` 直接捕获页面错误 `{(intermediate value)} is not a function`，定位为 `apps/web/vite.config.ts` 包装代码缺分号触发 JS 自动分号插入（ASI）错误。`BUG-AX-02` 复验计数记为 `1/2`。
2. 在 `vite preview`（`4175`）+ 本地 `8765` 回归 `BUG-AX-01`：
   - 真实 `/api/agents` 新建 `BUG-AX-01回归智能体` 后点击确认删除，监听到 `DELETE /api/agents/91527a29c42a4115a2566ebd22764bec`，弹窗关闭且列表项移除，核查 `config/agents.json` 已干净无残留。
   - mock `/api/models` 列表与 `DELETE` 接口后点击确认删除，监听到 `DELETE /api/models/m-del-1`，弹窗关闭且列表项移除。
3. 追加第 2 轮结果至测试报告 [2026-12-19-axios-client.md](../../test/reports/2026-12-19-axios-client.md)。

### 改动文件

- `docs/test/reports/2026-12-19-axios-client.md`（追加第 2 轮回归结果）
- `docs/logs/test/2026-12-19-jiuzhang-song-rina-axios-client.md`（追加第 2 轮日志）

### 检查结果

- `BUG-AX-01`（智能体真实 UI 删除 & 模型 mock UI 删除）：通过
- `BASE_URL=http://127.0.0.1:5173 pnpm e2e`：失败（`BUG-AX-02`，1/2）
- `BASE_URL=http://127.0.0.1:5173 pnpm e2e:csv`：失败（`BUG-AX-02`，1/2）

### 自检结果

- 已核对测试角色范围：未修改业务代码，未回改第 1 轮历史记录，`config/agents.json` 无残留。
- `BUG-AX-02` 复验失败次数已按规则记为 `1/2`。
- 未执行 `git commit` / `git push`。

## 2026-12-19 05:24 第 3 轮回归验证

- 分支：main
- 状态：已完成｜`BUG-AX-02` 回归通过并关闭（复验失败计数清零 `0/2`），`5173` 开发态 `pnpm e2e` 与 `pnpm e2e:csv` 全部通过；结合第 1–2 轮结果，Axios 引入与两项缺陷均验证闭环｜T9（`ECONNABORTED` 超时分支）因默认无短超时与前端无单测 mock adapter 未覆盖，已记入报告｜无后续阻塞，交用户统一审查提交

### 过程

1. 在 `http://127.0.0.1:5173` 执行 `pnpm e2e` 与 `pnpm e2e:csv`，均通过且无控制台错误（`browser passed`，10k×30 首页 783ms；`CSV and XLSX passed`）。
2. 将 `BUG-AX-02` 标记为已关闭并将连续复验失败次数清零（`0/2`），追加第 3 轮结论（通过）至测试报告 [2026-12-19-axios-client.md](../../test/reports/2026-12-19-axios-client.md)。

### 改动文件

- `docs/test/reports/2026-12-19-axios-client.md`（追加第 3 轮回归结果）
- `docs/logs/test/2026-12-19-jiuzhang-song-rina-axios-client.md`（追加第 3 轮日志）

### 检查结果

- `BASE_URL=http://127.0.0.1:5173 pnpm e2e`：通过
- `BASE_URL=http://127.0.0.1:5173 pnpm e2e:csv`：通过

### 自检结果

- 已核对测试角色范围：未修改业务代码，未回改前两轮历史记录。
- 全部发现缺陷（`BUG-AX-01`、`BUG-AX-02`）已回归关闭。
- 未执行 `git commit` / `git push`。
