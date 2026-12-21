# 阶段一 UI 基础验收与 E2E 选择器更新

- 角色：测试
- 人员：Rina
- 模块：`e2e`、`packages/ui`、`apps/web`
- 里程碑：03-ai-dashboards
- 关联：UI-1 ~ UI-5

## 2026-12-19 23:17 完成阶段一 E2E 选择器适配、自动化测试与浏览器专项验收

- 分支：main
- 状态：已通过｜后端单测 5/5、更新后 `pnpm e2e` 与 `pnpm e2e:csv`、`pnpm format:check` 及 Playwright 28 项真实浏览器专项验收全部通过，无阻塞及重要缺陷｜2 项建议级事项已记入测试报告，阶段一可收口｜交用户确认并推进阶段二

### 过程

1. 核查 `AGENTS.md`、`docs/agents/角色与分工.md`、`docs/agents/测试.md`、`docs/agents/日志与提交.md`、`docs/milestones/03-ai-dashboards/开发任务.md` 及开发交接日志 `2026-12-19-jiuzhang-song-rina-ui-foundation.md`，确认当前角色为测试、不修改业务代码、不执行 commit/push。
2. 执行后端单元测试（5/5 通过）与静态遗留引用扫描（`<select`、`--as-color-`、`assets/logo.svg`、`id="pages"`、`.primary/.selected/.panel` 均 0 命中）。
3. 启动隔离端口临时服务（API `127.0.0.1:18765` + Vite Preview `127.0.0.1:15173`，避开本机 5173 已有其他项目进程），先执行原始 `pnpm e2e` 与 `pnpm e2e:csv`，复现旧选择器失效（`#search button.primary`、`#chat .error`）。
4. 按阶段一实际 DOM 结构更新 `e2e/browser.cjs` 与 `e2e/csv.cjs` 选择器（不弱化断言）：
   - `e2e/browser.cjs`：`#pages` 正则更新为 `/共 126 条 · 第 1 \/ 7 页/`；`#search button.primary` → `#search button[type="submit"]`；`.striped` → `.as-striped`；`#reportPanel .metrics` → `#reportPanel b`；`#search button:not(.primary)` → `#search button[type="button"]:has-text("重置")`（避免误点 Reka `SelectTrigger`）；`#chat .error` → `#chat [role="alert"]`。
   - `e2e/csv.cjs`：`#chat .error` → `#chat [role="alert"]`。
5. 重新运行 `pnpm format:check`、`pnpm e2e` 与 `pnpm e2e:csv` 全部通过。
6. 使用 Playwright 在真实 Chrome 中完成 28 项阶段一专项验收（双维四色主题 4×2 组合 + `system` 实时监听 + `index.html` 防闪烁与刷新持久化 + 非法存储回退、LOGO 06-F 与 `/logo.svg`、14 组 Reka UI 组件与 C2 嵌套 Esc、T4 切主题保表单状态、对话切主题/撤销保手动偏好/恢复默认样式、桌面与 390px 窄屏无横向溢出、控制台 0 报错），测试完成后已关闭临时服务并清理 `/tmp` 临时脚本。
7. 落盘里程碑测试报告 `docs/milestones/03-ai-dashboards/测试报告.md` 与本测试日志。

### 改动文件

- `e2e/browser.cjs`（适配阶段一选择器变更）
- `e2e/csv.cjs`（适配 `#chat [role="alert"]` 选择器）
- `docs/milestones/03-ai-dashboards/测试报告.md`（新建第 1 轮测试报告）
- `docs/milestones/03-ai-dashboards/logs/test/2026-12-19-jiuzhang-song-rina-ui-foundation-test.md`（本日志）

### 检查结果

- `cd apps/api && .venv/bin/python -m unittest discover -s tests -v`：通过（5/5）。
- `BASE_URL=http://127.0.0.1:15173 pnpm e2e`：通过（`browser passed`）。
- `BASE_URL=http://127.0.0.1:15173 pnpm e2e:csv`：通过（`CSV and XLSX passed`）。
- `pnpm format:check`：通过。
- Playwright 阶段一 28 项浏览器专项验收：通过（28/28，0 `console.error` / `pageerror` / HTTP ≥ 400）。

### 自检结果

- 已核对未修改任何业务代码（`packages/ui`、`apps/web`），未残留临时进程或仓内临时文件，未执行 `git commit` 或 `git push`。

