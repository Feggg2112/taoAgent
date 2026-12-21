# 01-engineering 工程化重构验收测试

- 角色：测试
- 人员：Rina
- 模块：`docs/`
- 里程碑：01-engineering

## 2026-12-19 04:31 完成第 1 轮独立验收测试，结论：通过

- 分支：main
- 状态：已完成｜已完成 `测试用例.md` 推导、`make lint`、`pnpm typecheck`、`pnpm build`、后端单元测试（5/5）、安全头与非法 Host 校验、真实 Docker 双容器构建启停及全套 Playwright E2E（含补充的统计报表回归路径），出具第 1 轮 `测试报告.md`（结论：通过，仅 1 条建议级 `BUG-01`）｜无阻塞｜下一负责人：用户确认后可进入 `01-engineering` 里程碑收尾（各角色合入根层基线文档并归档）

### 过程

- 审阅 `docs/agents/测试.md`、`docs/需求文档.md`、`docs/接口契约.md`、`docs/测试用例.md` 及 `01-engineering` 范围与开发交接日志，先从需求与契约推导 23 条本期测试用例并写入 `docs/milestones/01-engineering/测试用例.md`。
- 独立执行静态检查、类型检查、生产构建与后端增量单元测试（`test_api.py` 4 项、`test_protocol.py` 1 项）及安全头/非法 Host 校验，全部通过。
- 执行 `docker compose up -d --build` 真实构建并启动双容器（`taoagent-api-1` Healthy、`taoagent-web-1` Started），验证 `/api/health`、`/api/agents`（挂载 `./config/agents.json`）及 `/`、`/agents`、`/models` SPA 路由与响应头。
- 在 `e2e/browser.cjs` 补充统计报表（`#reportDemo` → 指标卡与 SVG 柱状图 → `返回明细` → 撤销链路）验证以覆盖 `TC-E2E-08`，通过 Prettier 格式检查。
- 针对真实 Docker 服务 `http://127.0.0.1:8765` 执行 `pnpm e2e` 与 `pnpm e2e:csv`，全部通过（10k×30 首屏 784 ms，0 `pageerror`）。
- 执行 `docker compose down` 清理测试容器与网络，并撰写 `docs/milestones/01-engineering/测试报告.md`。

### 改动文件

- `docs/milestones/01-engineering/测试用例.md`（新建）
- `docs/milestones/01-engineering/测试报告.md`（新建）
- `e2e/browser.cjs`（补充统计报表与返回明细 E2E 断言）
- `docs/milestones/01-engineering/logs/test/2026-12-19-jiuzhang-song-rina-engineering-test.md`（新建）

### 自检结果

- `make lint`、`pnpm typecheck`、`pnpm build`、`pnpm format:check`：通过。
- `test_api.py`（4/4）与 `test_protocol.py`（1/1）：通过。
- Docker 双容器构建、健康检查与路由反代：通过；发现 1 条建议级重复 CSP 头（`BUG-01`，不阻塞）。
- `pnpm e2e` 与 `pnpm e2e:csv`：通过。
- 测试后已执行 `docker compose down` 释放 8765 端口。

## 2026-12-19 04:36 完成第 2 轮 BUG-01 回归验收，全部缺陷关闭

- 分支：main
- 状态：已完成｜已重建 `web` 容器验证 `/api/health`、`/`、`/agents` 均仅返回单条 `Content-Security-Policy` 且 `pnpm e2e` 回归通过，`BUG-01` 关闭（0/2），容器已清理｜无遗留缺陷，可进入里程碑收尾归档｜下一负责人：用户确认后按角色执行 `01-engineering` 里程碑收尾

### 过程

- 执行 `docker compose up -d --build` 重建并启动双容器（`taoagent-api-1` Healthy、`taoagent-web-1` Started）。
- 使用 `curl -sSD - -o /dev/null` 验证 `GET /api/health`、`GET /`、`GET /agents`：均返回 HTTP 200，每个响应仅包含 1 条 `Content-Security-Policy`，且保留 `Cache-Control: no-store` 与 `X-Content-Type-Options: nosniff`。
- 执行增量 `pnpm e2e` 回归，确认 Worker 与全部主路径仍通过（10k×30 首屏 786 ms，0 `pageerror`）。
- 执行 `docker compose down` 清理容器与网络，在 `测试报告.md` 追加第 2 轮回归记录并关闭 `BUG-01`。

### 改动文件

- `docs/milestones/01-engineering/测试报告.md`（追加第 2 轮回归）
- `docs/milestones/01-engineering/logs/test/2026-12-19-jiuzhang-song-rina-engineering-test.md`（追加本节）

### 自检结果

- `GET /api/health`、`/`、`/agents` 响应头回归：通过（0 重复头）。
- `pnpm e2e` 回归：通过。
- 测试容器已 `docker compose down` 清理。

## 2026-12-19 04:38 里程碑收尾：长期回归用例合入根层基线

- 分支：main
- 状态：已完成｜已将长期回归测试环境、自动化脚本映射及安全/健康检查/Docker/工程门禁用例合入根层 `docs/测试用例.md` 与 `docs/test/安全与配置.md`，无里程碑反向引用｜无阻塞｜下一负责人：开发（合入 `docs/架构设计.md`、`docs/README.md`、根目录 `README.md`，清理 `决策记录.md` 并完成 `01-engineering` 归档）

### 过程

- 更新 `docs/测试用例.md` 为现行最终形态：同步工程检查命令、后端单测路径（`apps/api/tests/test_*.py`）、E2E 路径与命令（`e2e/browser.cjs`、`e2e/csv.cjs`、`pnpm e2e`、`pnpm e2e:csv`），更新自动化对照表（纳入 `/api/health` 与统计报表回归）并移除已消除的旧 `#paint` 差异说明。
- 更新 `docs/test/安全与配置.md` 为现行最终形态：同步 `ALLOWED_HOSTS`、单条 CSP 校验、SPA 路由、`/api/health`、双容器 Docker 与 `make lint` / `pnpm typecheck` / `pnpm build` 门禁用例（TC-C-01 ~ TC-C-09）。

### 改动文件

- `docs/测试用例.md`（合入最终形态）
- `docs/test/安全与配置.md`（合入最终形态）
- `docs/milestones/01-engineering/logs/test/2026-12-19-jiuzhang-song-rina-engineering-test.md`（追加本节）

### 自检结果

- 已核对 `docs/测试用例.md` 与 `docs/test/安全与配置.md` 中的相对链接与命令一致性，无里程碑反向引用。


<!-- collab:docs-3.2 -->
### Collab 3.2

- L8 · 同一 AI 切换角色仍属自检，独立复核者及证据待核实。
