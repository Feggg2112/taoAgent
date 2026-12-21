# 阶段一：UI 基础、LOGO 06-F 与双维全局主题

- 角色：开发
- 人员：Rina
- 模块：`packages/ui`、`apps/web`
- 里程碑：03-ai-dashboards
- 关联：UI-1 ~ UI-5

## 2026-12-19 22:35 完成 UI 基础阶段开发与静态检查

- 分支：main
- 状态：待验证｜已完成 `packages/ui` 标准 `shadcn-vue` 组合式组件升级、LOGO 06-F 品牌标识、双维四色交响全局主题及 `apps/web` 全站组件迁移，`typecheck` / `lint` / `format:check` / `build` 全部通过｜待测试角色更新受影响的 E2E 选择器并执行浏览器验收与三套/四色主题回归｜交测试角色验收

### 过程

1. 开工核查发现 `02-ui-componentization` 已标记「提前终止」，当前里程碑为 `03-ai-dashboards`；经用户确认后，先落地 `03-ai-dashboards` 的 UI 基础阶段，并新建 `docs/milestones/03-ai-dashboards/开发任务.md`。
2. **令牌体系重构（UI-1）**：重构 `packages/ui/src/styles/tokens.css`，以 `shadcn-vue` 标准语义变量 + `--c1~--c4` 四色交响变量实现四套色系（`violet` / `blue` / `emerald` / `amber`）× 深浅外观（`light` / `dark`，支持 `system` 解析），配置 Tailwind v4 `@custom-variant dark` 与 `@theme inline`，加入 `prefers-reduced-motion` 与 LOGO 06-F 百叶动效关键帧，移除旧 `--as-color-*` 变量。
3. **基础组件升级（UI-2）**：按 `shadcn-vue` 官方模板结构与 Reka UI 2.x 重构/新增 `Button`、`Badge`、`Card`（含 `Header`/`Title`/`Description`/`Content`/`Footer`）、`Input`、`Textarea`、`Label`、`Checkbox`、`Select`、`DropdownMenu`、`Dialog`、`AlertDialog`、`Pagination`、`Table`、`FormField`；在 `packages/ui/src/lib/utils.ts` 新增泛型 `omitKeys` 并通过 getter 传给 `useForwardProps` / `useForwardPropsEmits`，保障透传属性响应式与严格类型推导；彻底清除 `.primary` / `.selected` / `.panel` / `id="pages"` 与业务文案耦合。
4. **品牌与双维主题（UI-3）**：复制 `logo-06f.svg` 到 `apps/web/public/logo.svg`（favicon）与 `apps/web/src/assets/logo-06f.svg`，删除旧 `apps/web/src/assets/logo.svg`；新增 `BrandMark.vue`（使用 `useId()` 隔离 SVG ID、支持悬停交织与 AI 思考往复动效）；在 `apps/web/index.html` 增加首屏防闪烁同步主题恢复脚本；新增 `apps/web/src/stores/theme.ts`（`localStorage` 持久化、`matchMedia` 监听、手动变更 `manualChangeTick` 追踪）；新增 `apps/web/src/components/ThemeSwitcher.vue`（正交切换外观模式与四色和弦色系，窄屏收折为图标按钮）。
5. **业务组件与三页面迁移（UI-4）**：升级 `AppHeader.vue`、`WorkspaceView.vue`、`AgentsView.vue`、`ModelsView.vue` 及全部 10 个业务组件，全面使用新组合式基础组件与语义 Token，替换所有原生 `<select>`（对 Reka `SelectItem` 禁止空值字符串场景使用哨兵映射）；分页统计摘要下沉至 `WorkspaceView.vue`；`workspace.ts` 支持对话指令切换全局主题、撤销时保留用户后续手动切换的最新主题、以及恢复默认主题与表格样式。
6. **遗留扫描与构建检查（UI-5）**：全量扫描确认 `apps/web/src` 与 `packages/ui/src` 已无 `--as-color-`、`assets/logo.svg` 或原生 `<select>` 残留；修复 `omitKeys` 类型推导与响应式透传问题后，格式化、类型检查、ESLint 与生产构建全部通过。

### 改动文件

- `docs/milestones/03-ai-dashboards/开发任务.md`（新建阶段开发任务清单）
- `packages/ui/src/styles/tokens.css`
- `packages/ui/src/lib/utils.ts`
- `packages/ui/src/index.ts`
- `packages/ui/src/components/ui/button/*`
- `packages/ui/src/components/ui/badge/*`
- `packages/ui/src/components/ui/card/*`
- `packages/ui/src/components/ui/input/Input.vue`
- `packages/ui/src/components/ui/textarea/Textarea.vue`
- `packages/ui/src/components/ui/label/*`（新增）
- `packages/ui/src/components/ui/checkbox/Checkbox.vue`
- `packages/ui/src/components/ui/form-field/FormField.vue`
- `packages/ui/src/components/ui/table/*`（新增）
- `packages/ui/src/components/ui/select/*`（重构为 Reka UI 组合式组件）
- `packages/ui/src/components/ui/dropdown-menu/*`（新增）
- `packages/ui/src/components/ui/dialog/*`（重构为 Reka UI 组合式组件）
- `packages/ui/src/components/ui/alert-dialog/*`（重构为 Reka UI 组合式组件）
- `packages/ui/src/components/ui/pagination/*`（重构为纯净 Reka UI 组合式组件）
- `apps/web/index.html`
- `apps/web/public/logo.svg`
- `apps/web/src/assets/logo-06f.svg`（新增，删除旧 `apps/web/src/assets/logo.svg`）
- `apps/web/src/main.ts`
- `apps/web/src/App.vue`
- `apps/web/src/styles/main.css`
- `apps/web/src/utils/format.ts`
- `apps/web/src/stores/theme.ts`（新增）
- `apps/web/src/stores/workspace.ts`
- `apps/web/src/components/BrandMark.vue`（新增）
- `apps/web/src/components/ThemeSwitcher.vue`（新增）
- `apps/web/src/components/AppHeader.vue`
- `apps/web/src/components/ChatBubble.vue`
- `apps/web/src/components/ChatComposer.vue`
- `apps/web/src/components/DataTable.vue`
- `apps/web/src/components/EmptyState.vue`
- `apps/web/src/components/FieldPanel.vue`
- `apps/web/src/components/FileDropzone.vue`
- `apps/web/src/components/MetricCard.vue`
- `apps/web/src/components/PreviewToolbar.vue`
- `apps/web/src/components/ReportChart.vue`
- `apps/web/src/components/SearchForm.vue`
- `apps/web/src/views/WorkspaceView.vue`
- `apps/web/src/views/AgentsView.vue`
- `apps/web/src/views/ModelsView.vue`
- `docs/milestones/03-ai-dashboards/logs/develop/2026-12-19-jiuzhang-song-rina-ui-foundation.md`（本日志）

### 交测试角色同步的 E2E 选择器变更清单

因按规范移除旧 Demo 兼容类与原生 `<select>`，以下既有 E2E 选择器需要测试角色同步调整后执行验收：

- `e2e/browser.cjs`：
  - `#search button.primary` → `#search button[type="submit"]`
  - `#search button:not(.primary)` → `#search button[type="button"]`
  - `.striped` → `.as-striped`
  - `#chat .error` → `#chat [role="alert"]`
  - `#pages` 文本匹配由 `126 条 · 第 1 / 7` 更新为 `共 126 条 · 第 1 / 7 页`
- `e2e/csv.cjs`：
  - `#chat .error` → `#chat [role="alert"]`

### 检查结果

- 遗留引用扫描（`--as-color-`、`assets/logo.svg`、`<select`）：通过（0 命中）。
- `pnpm format`：已自动格式化 6 个文件。
- `pnpm typecheck`（`vue-tsc --noEmit`）：通过（0 错误）。
- `pnpm lint`（ESLint）：通过（0 错误 / 0 警告）。
- `pnpm format:check`（Prettier）：通过（`All matched files use Prettier code style!`）。
- `pnpm build`（`vue-tsc --noEmit && vite build`）：通过（`dist/assets/index-Cs51vnrT.css` 43.47 kB / gzip 9.15 kB，`dist/assets/index-CjPNnIqO.js` 458.30 kB / gzip 149.15 kB，耗时 2.76s）。
- 未执行后端 `make lint-api` / `make test-api`（本次无后端改动）；未执行 E2E（开发角色不执行 E2E）。

### 自检结果

- 当前前端工作区尚未配置单元测试框架（Vitest 等），未新增或执行前端单元测试；静态类型检查、代码规范检查与生产构建均通过。
