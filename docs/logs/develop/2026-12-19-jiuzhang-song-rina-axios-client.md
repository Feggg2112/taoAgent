# 前端 API 客户端引入 Axios

- 角色：开发
- 人员：Rina
- 模块：`apps/web`
- 里程碑：无
- 跳过环节：产品 / 设计（纯前端 HTTP 客户端依赖与实现替换，无界面与交互变更）

## 2026-12-19 04:53 引入 Axios 并重构 API 客户端

- 分支：main
- 状态：待验证｜已安装 `axios`（`^1.22.0`）、完成 `apps/web/src/api/client.ts` 重构并同步 `README.md` 与 `docs/架构设计.md`，前端 ESLint / Prettier / typecheck / build 全部通过｜待测试角色执行 `pnpm e2e` / `pnpm e2e:csv` 回归验证 `/api/*` 请求与错误提示｜测试角色按影响范围执行 E2E 回归

### 过程

1. 按用户确认，在 `@agent-studio/web` 引入 `axios` 依赖（`less` 暂不引入）。
2. 检查 `apps/api/app/schemas.py` 确认后端模型超时配置为 1–180 秒（默认 45 秒），因此 `httpClient` 不设置全局短超时，避免提前截断慢请求。
3. 重构 `apps/web/src/api/client.ts`：
   - 导出共享 `httpClient` 实例（`baseURL: '/api'`、`Content-Type: application/json`）。
   - 通过响应拦截器统一将错误规范化为 `Error`，保留 FastAPI 字符串/Pydantic 数组两种 `detail` 解析，并补齐超时（`ECONNABORTED`）、断网/服务未启动与非 JSON 错误响应兜底文案。
   - 保持 `apiRequest`（新增可选 `params` 参数）与 `api` 对外方法签名不变，`updateModel` 与 `testModel` 改用 `params` 传递查询参数。
   - 全仓库无其他 `fetch(` 调用，无需改动业务 Store 或组件。
4. 同步更新 `README.md` 与 `docs/架构设计.md` 中的前端技术栈与 API 层职责说明。
5. 注：因当前无后端改动，未执行 `make test-api` 与 `make lint-api`；`e2e` 留交测试角色执行。

### 改动文件

- `apps/web/package.json`（新增 `axios` 依赖 `^1.22.0`）
- `pnpm-lock.yaml`（依赖锁文件更新）
- `apps/web/src/api/client.ts`（基于 Axios 重构 `httpClient`、`apiRequest` 与错误拦截）
- `README.md`（前端技术栈补充 `Axios`）
- `docs/架构设计.md`（架构图与目录职责表补充 `Axios` / `apps/web/src/api/client.ts`）
- `docs/logs/develop/2026-12-19-jiuzhang-song-rina-axios-client.md`（新增开发日志）

### 检查结果

- `pnpm lint`（ESLint）：通过（0 报错 / 0 警告）。
- `pnpm format:check`（Prettier）：初跑提示 `client.ts` 格式差异，执行 Prettier 自动格式化后重跑通过。
- `pnpm typecheck`（`vue-tsc --noEmit`）：通过。
- `pnpm build`（`vue-tsc --noEmit && vite build`）：通过（`dist/assets/index-D5_AbqsM.js` 319.74 kB，gzip 112.30 kB）。
- `make lint-api` / `make test-api`：未执行（本次仅改动前端与文档，未触及 `apps/api`）。
- `pnpm e2e` / `pnpm e2e:csv`：未执行（按角色分工交由测试角色验证）。

### 自检结果

- 已核对角色范围：仅修改 `apps/web`、锁文件与对应现行文档/日志，未改动 `AGENTS.md` 生成块与历史里程碑。
- 已核对对外契约：`docs/接口契约.md` 无变化，业务层调用签名完全兼容。
- 已核对注释规范：`client.ts` 按 `docs/agents/代码注释规范.md` 编写简体中文 JSDoc 与关键行内说明。
- 未执行 `git commit` / `git push`，改动留待用户统一提交。

## 2026-12-19 05:21 修复 BUG-AX-01 与 BUG-AX-02

- 分支：main
- 状态：待验证｜已修复 `AlertDialog` 确认事件抢跑关窗缺陷（`BUG-AX-01`）与 Vite dev server 下本地 SheetJS `.cjs` 在 ESM Worker 中缺少 `default` 导出问题（`BUG-AX-02`），前端 ESLint / Prettier / typecheck / build 均通过｜待测试角色回归 `BUG-AX-01`（智能体/模型 UI 删除）与 `BUG-AX-02`（`5173` 开发态 `pnpm e2e`）｜测试角色执行第 2 轮回归验证

### 过程

1. **修复 `BUG-AX-01`**：
   - 检查 `reka-ui` 的 `AlertDialogAction` / `DialogClose` 源码，确认其点击后直接调用 `rootContext.onOpenChange(false)`，导致 `AgentsView.vue` 与 `ModelsView.vue` 的 `@update:open` 先把 `deleteTarget` 置空，随后 `@confirm` 退出而未发送 `DELETE` 请求。
   - 修改 `packages/ui/src/components/ui/alert-dialog/AlertDialog.vue`：移除 `AlertDialogAction` 包裹，改为 `<Button variant="primary" @click="onConfirm">`，在 `onConfirm()` 中先 `emit('confirm')` 再 `emit('update:open', false)`，确保父级同步读取到目标对象后再关闭弹窗。
2. **修复 `BUG-AX-02`**：
   - 核查 `http://127.0.0.1:5173/src/vendor/xlsx.full.min.cjs?import` 响应为未转译的原始 CJS/UMD 脚本，缺少 ESM `export default`，导致开发态 `type: 'module'` Worker 加载时报错。
   - 修改 `apps/web/vite.config.ts`：新增仅开发态生效（`apply: 'serve'`、`enforce: 'pre'`）的 `wrapLocalXlsxCjs()` 插件，拦截 `src/vendor/xlsx.full.min.cjs` 并以严格模式 ESM 包装导出 `default`；不修改第三方 `vendor/` 文件，不依赖 `eval`/`new Function`（兼容 CSP），生产构建仍走 Rollup CommonJS 插件。
   - 使用 Node 严格模式 ESM 冒烟验证包装后的 SheetJS 0.20.3 可正常执行 `book_new` / `aoa_to_sheet` / `write`（15916 字节）。
3. 注：本角色按分工不执行 E2E，回归验证交由测试角色完成。

### 改动文件

- `packages/ui/src/components/ui/alert-dialog/AlertDialog.vue`（先触发 `confirm` 再 `update:open(false)`）
- `apps/web/vite.config.ts`（新增 dev-only 插件 `wrapLocalXlsxCjs`）
- `docs/logs/develop/2026-12-19-jiuzhang-song-rina-axios-client.md`（追加修复记录）

### 检查结果

- `pnpm lint`（ESLint）：通过（0 报错 / 0 警告）。
- `pnpm format:check`（Prettier）：通过。
- `pnpm typecheck`（`vue-tsc --noEmit`）：通过。
- `pnpm build`（`vue-tsc --noEmit && vite build`）：通过（`dist/assets/index-C5p9Tj_f.js` 319.44 kB，gzip 112.29 kB）。
- `pnpm e2e` / `pnpm e2e:csv`：未执行（按角色分工留交测试角色第 2 轮回归）。

### 自检结果

- 已核对角色范围：未修改 `vendor/` 第三方文件，未修改测试报告，未触及后端。
- 已核对注释规范：新增插件与 `onConfirm` 逻辑均附简体中文意图注释。
- 未执行 `git commit` / `git push`。

## 2026-12-19 05:23 修复 BUG-AX-02 包装代码 ASI 分号缺失

- 分支：main
- 状态：待验证｜已为 `apps/web/vite.config.ts` 中 `wrapLocalXlsxCjs()` 的 ESM 包装片段补齐分号，前端 ESLint / Prettier / typecheck / build 通过｜待测试角色执行第 3 轮 `5173` 开发态 `pnpm e2e` 与 `pnpm e2e:csv` 回归｜测试角色执行第 3 轮回归验证

### 过程

1. 按第 2 轮测试报告证据（`{(intermediate value)} is not a function`），在 `apps/web/vite.config.ts` 的 `wrapLocalXlsxCjs()` 包装代码中为 `const _mod = { exports: {} };`、`;(function (...) {` 等语句补齐分号，避免触发 JS 自动分号插入（ASI）错误。
2. 沿用规则：开发不执行 E2E，留交测试角色第 3 轮回归。

### 改动文件

- `apps/web/vite.config.ts`（补齐 `wrapLocalXlsxCjs()` 包装语句分号）
- `docs/logs/develop/2026-12-19-jiuzhang-song-rina-axios-client.md`（追加修复记录）

### 检查结果

- `pnpm lint` / `pnpm format:check` / `pnpm typecheck` / `pnpm build`：全部通过（`dist/assets/index-C5p9Tj_f.js` 319.44 kB，gzip 112.29 kB）。
- `pnpm e2e` / `pnpm e2e:csv`：未执行（交由测试角色第 3 轮回归）。

### 自检结果

- 已核对角色范围：仅修改 `apps/web/vite.config.ts` 与开发日志。
- 未执行 `git commit` / `git push`。
