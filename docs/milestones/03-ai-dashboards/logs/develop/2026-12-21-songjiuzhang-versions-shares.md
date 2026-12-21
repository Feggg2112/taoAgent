# 阶段五：版本、分享与安全收口（含 DEF-FE-04 优化）

- 角色：开发
- 人员：songjiuzhang
- 模块：`apps/api`、`apps/web`
- 里程碑：03-ai-dashboards
- 关联：VS-1 ~ VS-6、DEF-FE-04、T2、T5
- 跳过环节：产品、设计（沿用已定稿的 03 需求文档、组件与全局主题专项规范及 A-对话工作台设计规范）

## 2026-12-21 15:32 完成阶段五不可变版本、快照只读分享、账号/分享主题隔离与安全收口开发与自检

- 分支：feature/rina
- 状态：待验证｜已完成不可变版本发布（空页阻断 + 锁定发布主题）与历史恢复（仅覆写草稿不改已发布版）、基于冻结快照的只读分享（禁止系统数据集匿名外分享 403、密码门禁/改密旧令牌失效、有效期与撤销即时 410、仅查冻结快照不回查源库）、无 401 控制台红字的 `/api/auth/session`（收口 `DEF-FE-04`）、按账号隔离主题记忆（T2）、分享页锁定发布主题且不污染访客/作者偏好（T5）、编辑器发布/版本/分享轻量浮层、Studio「我的分享」视图与 `/share/:token` 访客只读页；后端增量单测（8/8）、`ruff`、`pnpm typecheck`、`pnpm lint`（0 报错 / 0 警告）、变动文件 Prettier 与 `pnpm build` 全部通过｜待测试角色执行阶段五专项与安全边界验收及里程碑收口评估｜交测试角色验收

### 过程

1. **规划与里程碑同步**：收口阶段四并在 `docs/milestones/03-ai-dashboards/开发任务.md` 拆解阶段五任务 `VS-1 ~ VS-6`，同步更新 `docs/milestones/03-ai-dashboards/README.md` 与 `docs/milestones/README.md`。
2. **后端不可变版本与快照只读分享（VS-1、VS-2）**：
   - 新增 `apps/api/app/routers/shares.py` 并挂载至 `apps/api/app/main.py`：
     - `GET /api/dashboards/{id}/versions`、`POST /api/dashboards/{id}/publish`（复验协议、空页返回 400 阻断、固化 `DashboardVersion` 锁定 `publishedAccent` / `publishedMode`）、`POST /api/dashboards/{id}/versions/{vid}/restore`（仅更新草稿并递增 `revision`，原已发布版本不变）；
     - `GET /api/shares`、`POST /api/dashboards/{id}/shares`（检测引用系统外部数据集直接返回 `403` 禁止匿名外分享；读取个人文件允许列数据冻结至 `DashboardShare.snapshot_json`；支持可选密码与有效期）、`PATCH /api/shares/{id}`、`POST /api/shares/{id}/revoke`、`DELETE /api/shares/{id}`；
     - 免登录访客接口 `GET /api/public/shares/{token}`、`POST /api/public/shares/{token}/verify`、`POST /api/public/shares/{token}/query`：过期或撤销立即返回 `410`；加密分享未解锁时不泄露 `schema`；只读令牌绑定分享 ID 与密码指纹（改密即失效）；查询严格在冻结快照内存数据上执行白名单筛选/聚合/排序/分页，绝不回查源库或个人文件，也不暴露草稿、对话或原文件。
3. **无 401 会话探测（DEF-FE-04）与账号/分享主题隔离（VS-3）**：
   - 在 `apps/api/app/routers/auth.py` 新增 `GET /api/auth/session`（始终返回 HTTP 200 及 `authenticated` / `reason`），保留 `/api/auth/me` 原 401/403 严格契约；
   - 升级 `apps/web/src/stores/theme.ts` 与 `apps/web/src/stores/auth.ts`：引入按账号隔离的本地存储键（`agent-studio:user:<id>:*` 与未登录 `agent-studio:guest:*`），退出登录切回未登录独立偏好（T2）；新增 `enterIsolatedTheme` / `exitIsolatedTheme` 隔离锁，进入分享页临时渲染发布锁定主题且绝不读写本地或账号偏好，离开即无痕还原（T5）；同步 `ChartWidget.vue` 监听 `themeStore.activeAccent`。
4. **编辑器发布/版本/分享浮层与「我的分享」视图（VS-4）**：
   - 扩展 `apps/web/src/api/client.ts` 与 `apps/web/src/stores/editor.ts` 接入版本发布、历史恢复与分享管理 API；
   - 在 `DashboardEditorView.vue` 顶栏新增「版本」浮层、「发布」（成功自动弹出分享浮层）与「分享」浮层（选版本、设有效期与可选密码、复制链接、访客视角预览、关闭分享）；
   - 在 `StudioHomeView.vue` 左侧导航新增「我的分享」主视图，集中展示链接状态、锁定主题、密码标记、复制链接、访客预览与一键关闭。
5. **访客只读分享页（VS-5）**：
   - 新增 `apps/web/src/views/ShareView.vue` 并注册 `/share/:token`；在 `App.vue` 中对 `/share/` 前缀隐藏所有工作台全局导航；页面进入时锁定发布主题、卸载时自动还原；支持密码门禁、过期/撤销提示及复用 `DashboardRenderer`（`mode="share"`）执行冻结快照只读交互，不含编辑、对话或原文件下载入口。
6. **契约同步、安全单测与自检（VS-6）**：同步更新 `docs/接口契约.md`，新增 `apps/api/tests/test_versions_shares.py`，执行全部开发检查与受影响后端单测。

### 改动文件

- `apps/api/app/routers/shares.py`（新增）
- `apps/api/app/routers/auth.py`
- `apps/api/app/main.py`
- `apps/api/tests/test_versions_shares.py`（新增）
- `apps/web/src/api/client.ts`
- `apps/web/src/stores/theme.ts`
- `apps/web/src/stores/auth.ts`
- `apps/web/src/stores/editor.ts`
- `apps/web/src/renderer/widgets/ChartWidget.vue`
- `apps/web/src/views/DashboardEditorView.vue`
- `apps/web/src/views/StudioHomeView.vue`
- `apps/web/src/views/ShareView.vue`（新增）
- `apps/web/src/router/index.ts`
- `apps/web/src/App.vue`
- `docs/接口契约.md`
- `docs/milestones/README.md`
- `docs/milestones/03-ai-dashboards/README.md`
- `docs/milestones/03-ai-dashboards/开发任务.md`
- `docs/milestones/03-ai-dashboards/logs/develop/2026-12-21-songjiuzhang-versions-shares.md`（本日志）

### 检查结果

- 后端 `ruff check app tests` + `ruff format --check app tests`：通过（`All checks passed! 33 files already formatted`）。
- 前端 `pnpm typecheck`：通过（0 errors）。
- 前端 `pnpm lint`：通过（0 errors / 0 warnings）。
- 前端 Prettier 校验（阶段五全部新增与修改文件）：通过。
- 前端 `pnpm build`：通过（`vite build` 耗时 16.41s）。
- 未执行全量测试与 E2E（按协作分工交测试角色执行）。

### 自检结果

- 增量后端单元测试 `python -m unittest discover -s tests -p "test_versions_shares.py" -v`：4/4 通过（4.886s），覆盖 `/api/auth/session` 零 401 与停用提示、空页阻断发布与版本恢复不可变、系统数据集禁止匿名外分享（403）、冻结快照查询/新草稿隔离/密码门禁与改密失效/过期与撤销 410。
- 受影响后端认证单测 `python -m unittest discover -s tests -p "test_platform_auth.py" -v`：4/4 通过（4.163s）。

## 2026-12-21 15:52 完成里程碑 03-ai-dashboards 开发侧基线合入与归档收尾

- 分支：feature/rina
- 状态：已完成｜第 7 轮测试报告验收通过（0 遗留缺陷），已完成开发侧根层基线合入（`docs/README.md`、`docs/架构设计.md`、`docs/接口契约.md` 均改写为现行最终形态且不链接里程碑）、删除已全部实现的 `03-ai-dashboards/决策记录.md` 并同步清理失效链接、将 `03-ai-dashboards/README.md` 与 `docs/milestones/README.md` 归档为「已完成（2026-12-21）」｜待用户确认提交变更，以及按需由产品/设计/测试同步各自根层基线文档或决定是否开启 `04-dashboard-analysis` 评审｜交用户确认

### 过程

1. 核对第 7 轮测试报告 `docs/milestones/03-ai-dashboards/测试报告.md`，确认阶段五（VS-1 ~ VS-6）与 `DEF-FE-04` 均已验收通过，0 遗留缺陷。
2. 按 `docs/agents/里程碑.md` 收尾流程将开发侧最终形态合入根层基线：
   - 更新 `docs/README.md`：更新定位、当前形态与更新时间（`2026-12-21`），当前里程碑置为 `无`；
   - 更新 `docs/架构设计.md`：合入 11 表模型、多用户鉴权与安全边界、Parquet + DuckDB、外部 PG/MySQL、协议 v1.0 与双端校验、Vue Renderer、多段对话规划、不可变版本与冻结快照分享、双维主题与隔离及演进预留；
   - 清理 `docs/接口契约.md` 中「阶段二/三/四/五新增」等过程性表述，整理为现行最终形态。
3. 删除已全部实现的 `docs/milestones/03-ai-dashboards/决策记录.md`，同步移除/更新 `03-ai-dashboards/README.md`、`开发任务.md` 以及 `需求文档.md` 中因此失效的链接（跨角色仅同步失效链接，不改需求语义）。
4. 更新 `03-ai-dashboards/开发任务.md`、`03-ai-dashboards/README.md` 与 `docs/milestones/README.md` 为「已完成（2026-12-21）」，核对全部相对 Markdown 链接无死链。

### 改动文件

- `docs/README.md`
- `docs/架构设计.md`
- `docs/接口契约.md`
- `docs/milestones/README.md`
- `docs/milestones/03-ai-dashboards/README.md`
- `docs/milestones/03-ai-dashboards/开发任务.md`
- `docs/milestones/03-ai-dashboards/需求文档.md`（跨角色仅同步已删除 `决策记录.md` 的失效链接）
- `docs/milestones/03-ai-dashboards/决策记录.md`（已全部实现合入基线后删除）
- `docs/milestones/03-ai-dashboards/logs/develop/2026-12-21-songjiuzhang-versions-shares.md`（追加本节）

### 检查结果

- 纯文档收尾与归档变更，脚本核查全部修改文档相对链接 0 死链，根层基线 0 处违规链接里程碑。
- 未改动业务代码，未执行 `git commit` / `git push`。

### 自检结果

- 已核对开发角色写入边界与唯一跨角色链接同步原因，已遵守不改他人日志、不回改历史测试报告轮次与不自行提交规则。
