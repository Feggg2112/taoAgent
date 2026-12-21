# UI 组件化与全局主题设计规范

- 角色：设计
- 人员：Rina
- 模块：`docs/`（涉及 `packages/ui`、`apps/web`）
- 里程碑：02-ui-componentization

## 2026-12-19 05:37 完成本期设计规范与交互式 HTML 视觉稿

- 分支：main
- 状态：已完成｜已产出本期 `设计规范.md` 及可直接在浏览器打开的 `design/组件化与全局主题视觉稿.html`｜待开发角色拆分 `开发任务.md` 并落地 `packages/ui` 与 `apps/web` 改造｜交开发角色拆解任务并实现

### 过程

1. 阅读本期 `需求文档.md`、现行 `docs/设计规范.md`、`packages/ui/src/styles/tokens.css` 及关键组件规范（顶部导航、分页器、下拉选择）。
2. 定义基于 `shadcn-vue` 标准语义变量的全局三套主题色板（`light` / `business-blue` / `dark`），补齐深色模式全站画布、浮层、用户气泡、错误提示条与阴影层级，并收敛项目扩展业务 Token。
3. 明确 `packages/ui` 基础组件向标准 `shadcn-vue` 组合式模板对齐清单（新增 `DropdownMenu`、`Table`、`Label`，升级 `Select` / `Pagination` / `Dialog` / `AlertDialog` / `Card`，清理旧 Demo 兼容类与业务耦合）。
4. 设计顶栏全局主题切换器（`ThemeSwitcher`）与响应式收折规则，并产出可直接在浏览器打开验证的交互式视觉稿 `design/组件化与全局主题视觉稿.html`。

### 改动文件

- `docs/milestones/02-ui-componentization/设计规范.md`（新建本期设计规范）
- `docs/milestones/02-ui-componentization/design/组件化与全局主题视觉稿.html`（新建交互式 HTML 视觉稿）
- `docs/milestones/02-ui-componentization/logs/design/2026-12-19-jiuzhang-song-rina-ui-componentization.md`（新建设计日志）

### 检查结果

- 纯文档与静态 HTML 视觉稿变更，已核对三套主题色板对比度、相对链接与视觉稿交互脚本。

### 自检结果

- 设计角色不涉及单元测试执行。

## 2026-12-19 10:36 工作台三套候选方案评审

- 角色为设计，人员 Rina，分支 main，模块为工作台及共享控件，里程碑为 02-ui-componentization。
- 跳过产品环节，依据现有需求和用户选稿请求开展设计。比较表格直编、任务引导和看板联查三种操作起点，保留既有方案。
- 本期改动包括 `设计规范.md`、`design/exploration/` 下的方案对比.html、交互.js、图标.js、A.png、B.png、C.png 及本日志。
- 检查与自检结果为已核对相对路径、脚本语法及 Chrome 桌面和 390px 宽度排版，修正任务卡插图裁切。仅为设计演示，未执行项目单测或 E2E。
- 已完成｜三套候选稿可在本地切换｜待用户选定方向｜设计负责人据反馈收敛后再交开发。

## 2026-12-19 10:45 以 AI 工作台为中心重新选稿

- 角色为设计，人员 Rina，分支 main，模块为工作台及共享控件，里程碑为 02-ui-componentization。
- 跳过产品环节，按用户直接指令重新设计三套 AI 工作台。保留上一轮稿件，将其标记为未采纳。本次分别演示从对话生成、检查并调整规则、并排选择和修订候选稿。
- 变更为本期 `设计规范.md`、`design/ai-studio/` 内三份 HTML、工作台.css、工作台.js、图标.js、四张预览图及本日志。
- 检查与自检结果为已核对文件引用、脚本语法和 Chrome 1440px、390px 视觉稿。修正浏览器全局命名冲突和窄屏换行，复核生成查询页、关闭筛选及按范围修改候选稿后的画面。未执行项目单测或 E2E。
- 已完成｜三个独立交互 Demo 与预览可供选稿｜待用户选择交互方向｜下一负责人为设计，选定后与产品确认新增交互范围再交开发。
