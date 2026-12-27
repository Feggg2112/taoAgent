# Tao Agent 全流程原型

- 角色：设计　人员：Rina　分支：feature/rina
- 时间：2026-12-27 16:01（上海）　模块：平台　里程碑：05-tao-agent

## 过程与改动

Jove 指定一位设计师在原工作区制作独立原型，供本人走查。依据第五期 12 组验收条件、技术架构方案和现有交织光栅规范，沿用品牌与 Lucide 图标。新增 [离线原型](../../design/index.html)、[业务入口](../../design/home.png)、[错连拦截](../../design/audit.png)、[已保存页面](../../design/dashboard.png)。原型预设两个来源，业务与管理会话分别展示，支持重新接入、范围选择、恢复、核对、预览、保存、复用和访客模拟。

## 检查与自检

本机 Chrome 设计走查 file 与回环 HTTP 入口。数据库多问题只选销售额，管理员验证确认后恢复，错连拦截后修正为甲 70、乙 100。普通样例停模型和 Worker 后甲增加 20，合计 170。Excel 登记 F2 后旧页仍读取 F1，明确复验后新版甲区下钻 130。V2 含明细时 V1 链接仍仅汇总，错密与撤销均拒绝。查看首页与结果截图，访客页已移除管理模拟控件。

仅为本地模拟，按来源顺序编号版本，每个来源一条分享。浏览器本地存储仅供演示，同源同浏览器使用。未逐项遍历故障与所有组合，未验证真实 AI、服务、权限、文件解析或多设备。未执行正式 E2E，未修改应用、需求、架构或索引，未提交推送。待 Jove 检查，未自动交接。

## 2026-12-27 16:13 · 交互重做

设计 · Rina · feature/rina · 平台 · 05-tao-agent。Jove 试用后要求原设计师重做。参考 StudioHomeView 和 DashboardEditorView 的首条消息传递与持续创作。原地更新 [入口](../../design/index.html)，换用独立存储键，初始来源为空。加入多来源列表、配置助手、持续业务对话和分析画布，模拟工具收进抽屉。更新 home.png、audit.png、dashboard.png，新增 [配置](../../design/source.png)、[问题范围](../../design/scope.png)、[创作](../../design/studio.png)。

Chrome 离线与本机 HTTP 设计自检。从空白添加 MySQL，空值失败后填示例，暂不确认并启用，发送“本月各区销售额是多少，上上月退订单多少”，跨角色纠正、确认并恢复，按实收和退款订单笔数先后保存，上上月为 10 月、1 单。错连拦截修正，另走正常库停 AI 加 20 重开合计 170，汇总分享撤销后拒绝。Excel 示例从空白配置，键入实收和横条图，保存后上传 F2 并复验，停 AI 筛选甲区下钻 130。另用含两个工作表名的简化压缩样例核实本地名称读取。

模拟按关键词响应，每次一段当前会话，按来源顺序保存版本和一条分享。真实文件仅解析标准 XLSX 工作表名，未验证完整格式兼容，数据和表结构仍为示例。未执行正式 E2E 或逐项验收。仅设计范围，未提交、推送或交接，待 Jove 试用。

## 2026-12-27 16:16 · 走查反馈 · 待调整

设计 · Rina · feature/rina · 平台 · 05-tao-agent。Jove 在「销售中心 → 数据源管理 → 配置 → 表与字段」中看不清当前库有哪些表。参考 Navicat 的树形浏览方式，先列出当前库所有可见表，展开表节点后查看各表字段。已核对反馈路径与状态，仅追加本日志，未修改原型、正式文档或代码，未提交。

## 2026-12-27 16:22 · 配置页树形浏览反馈已调整

设计 · Rina · feature/rina · 平台 · 05-tao-agent。按 Jove 追加授权，原地调整 [配置页](../../design/index.html)，补充 [表结构](../../design/structure.png) 与 [关系图](../../design/relations.png)。对象树按表名、字段名搜索并联动结构；关系图逐对展示对应键、基数、声明或推断来源及管理员确认状态；独立助手解释字段并辅助纠正。开放范围保留在中栏页签。

隔离 Chrome 会话从空白演示来源检查字段搜索、展开选择、两组关系切换、错误关联纠正、确认与保存重开。390 像素窄屏用 Excel 示例展开、确认并重开，关系图可横向滚动。核对差异，保留原缓存键、列表与业务流程，未访问用户浏览器存储。客户档案仅展示模拟结构，真实库、任意字段关联和设备兼容性未验证。未执行正式 E2E、提交或推送，待 Jove 走查。

## 2026-12-27 16:34 · 看板会话与可编辑分析页

设计 · Rina · feature/rina · 平台 · 05-tao-agent。按 Jove 的最终入口决定，参考 StudioHomeView、DashboardEditorView 与现行设计规范。修改 [独立入口](../../design/index.html)，新增 [我的看板](../../design/boards.png)、[编辑器](../../design/editor-new.png)、[业务数据源](../../design/catalog.png)。新建看板开启独立会话。沿用本地存储键，读取此前会话和历史版本。无可用源时自动补充两类示例。清晰的多问默认依次处理，先确认销售口径，按需等待关系。组件可拖入、选中、绑定并保存。业务目录只读，保留独立管理与单页分享。

隔离 Chrome 会话走查离线入口与本机 HTTP。创建数据库和 Excel 两个看板，分别拖入组件，更换区域及退款表绑定，刷新后交替重开继续，确认消息、画布各自保留。修正组件跟随主计划丢失退款记录的问题，重新检查 Excel 上月订单数 2，绑定退款组件返回 A001 的 15 元。另从空库手动接入，关联待确认时下单额直接出图，改实收后管理员确认、恢复、保存与访客汇总，关闭金额授权后业务目录不再列出该字段。查看桌面布局和截图。

仅为本地模拟，关键词对话、预设组件与授权字段，卡面柱形为示意，版本编号及一条分享仍按来源维护。未执行正式测试、生产变更、提交或推送，待 Jove 走查。

## 2026-12-27 16:42 · 按原版 Agent Studio 布局重做

设计 · Rina · feature/rina · 平台 · 05-tao-agent。Jove 明确取消自由重排布局。对照 StudioHomeView、StudioStartPane、DashboardEditorView、编辑器侧栏、品牌与样式，在临时目录构建现有 Web，隔离浏览器中模拟接口并打开内置编辑器示例。将现有渲染结构、SVG 与样式嵌入[原型](../../design/index.html)，沿用 54px 顶栏、208px 资源侧栏、原版卡片与编辑器三轨导航。保留管理员配置及第五期单源会话、授权与组件绑定。

新增[逐屏对照](../../design/compare.html)，含 original- 和 new- 两组 home、boards、files、editor、palette PNG，另有 [new-binding.png](../../design/new-binding.png)。1440 × 940 同尺寸走查。离线从新建进入对话、生成、拖入、重开、保存和只读分享。本机 HTTP 从首页发送、切换 Excel、拖入并更换绑定、刷新核对两段会话、查看管理关系图。核实对照页切换。原版与原型数据不同，原版截图采用模拟登录与内置示例。新版单页编辑，标题与默认图表按业务场景编排，自定义组件限三种，主题账号等入口仅用于演示控制，未做完整多页和真实服务。未修改生产、需求和架构，未执行正式 E2E、提交或推送。

## 2026-12-27 16:44 · 首条消息触发创建

设计 · Rina · feature/rina · 平台 · 05-tao-agent。按 Jove 最新决定更新 [原型](../../design/index.html) 与 [对照页](../../design/compare.html)，侧栏新建只返回首页右侧内容区并聚焦原输入框。只有发送非空正文才新增会话，原消息直接进入聊天。刷新 new-home、new-boards、new-files、new-editor、new-palette、new-binding 截图，新增 [聚焦](../../design/new-compose.png) 和 [首发](../../design/new-first.png)。

隔离 Chrome 离线走查，初始页及我的看板点击新建均聚焦，纯空格禁发、回车后看板数 0，切换 Excel 后首发两问，确认口径、生成、拖入组件、刷新重开，看板数 1、原文 1 次。HTTP 从数据源页新建并回车发送数据库问题，核实对照页。未发送内容仅暂存当前页面内存，保留旧存储键与已存草稿。未改应用与正式文档，未执行正式 E2E、提交或推送。

## 2026-12-27 17:49 第五期最终设计稿七项评审意见修订与逐项复验

- 分支：`feature/rina`
- 状态：待验证｜已原地修订第五期交互设计稿、设计规范与 10 张 1440×900 高清截图并完成 48 项无头 Chrome 自动化断言与肉眼核查｜待 Joe 复审确认，暂不进入正式开发｜Joe（视觉与交互复审）

### 过程

1. 按最新 5+2 项修订要求原地更新 [final-design.html](../../design/final-design.html)，保留现有视觉系统、低代码体验与管理员三栏布局，未修改原 `index.html`、`compare.html` 及生产代码：
   - **正式版本保存门禁**：新增 `getSaveBlockReason()` 统一拦截口径未确认、任务已取消/关系被拒终止、后端独立核对失败、等待关系确认、运行期/时点异常、空页与 Schema 校验失败等状态；顶栏按钮禁用并标示「仅留草稿」，快捷键 `⌘S` 与对话保存指令同步拦截，绝不生成正式版本号。
   - **分享与版本访问严禁回退**：在访客分享与已保存版本路径全面改用严格查找（`findShareStrict` / `findBoardStrict` / `findVersionStrict` / `findSourceStrict`），分享失效（不存在）、已撤销、已过期、目标页面不存在或指定版本（如 `V99`）不存在时直接呈现访问失败阻断页，严禁回退展示其他分享或版本。
   - **本地持久化**：接入 `localStorage`（键 `tao_agent_m5_final_design_v2`）实时持久化全部会话、多问题内部状态、多页画布布局、组件绑定/样式/联动配置、正式版本、数据源配置与分享记录；刷新后状态完整保留，「演示工具」支持一键清空持久化重置。
   - **业务助手自由对话与多问时间范围**：升级 `parseQuestions()` 与 `handleBizMessage()`，以自由对话为主，明确的多个问题默认全部接收（不再强行弹出勾选框阻断）并独立保留各自时间范围（如本月与上月/上上月），仅针对存在真实口径歧义的项（如销售额实收/下单、退单笔数/金额）追问。
   - **首页与角色边界收口**：首页只留「新建看板」与已授权单源选择（移除「最近工作看板」与非新建跳转卡）；业务人员仅见已授权数据源（隐藏未授权内部库及管理员管理入口）；管理员视角切换统一移入顶栏「演示工具」；左侧「智能体」与「我的分享」设为第五期占位入口。
   - **纯净分析画布**：彻底移除分析画布里的「本会话问题清单与进度」卡片，多问题进度改由系统内部维护，仅在必要时于左侧对话区以极简一行和对话消息反馈，画布只呈现用户实际创建的分析内容。
   - **恢复原版 Agent Studio 低代码四栏交互**：左侧为 `54px` 三轨（对话/组件/数据）+ 可折叠侧栏，中间为 12 列自由分析画布（支持拖入、手柄换位、右下角拖拽调宽），右侧按需展开 `280px` 单页属性配置面板（桌面端移除居中配置弹窗，实时反馈数据绑定、聚合冲突拦截、样式与筛选联动，含无缝焦点保持；中屏 `≤1180px` 转右侧抽屉，窄屏 `≤760px` 转悬浮按钮 + 底部抽屉）。
2. 同步更新 [设计规范.md](../../设计规范.md) 与 [视觉设计说明.md](../../design/视觉设计说明.md)。
3. 使用本机无头 Chrome（Playwright Core，桌面端 `1440×900` @2x 与窄屏 `390×844`）以 `file://` 直接打开原型执行逐项验证并刷新 `design/final/` 下 10 张高清截图；根据肉眼核查微调了卡片标题栏右间距与窄屏顶栏横向排版，并复跑全部断言与重拍截图确认无误。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/设计规范.md`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 更新：`docs/milestones/05-tao-agent/design/final/01-landing.png` ~ `09-definitions-schema.png`
- 新增：`docs/milestones/05-tao-agent/design/final/10-share-blocked-no-fallback.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：`index.html`、`compare.html`、他人日志、需求文档、技术架构方案及 `apps/` / `packages/` 生产源码。

### 检查结果

- 纯设计原型与规范改动，按角色职责未运行研发构建命令，未执行正式 E2E。
- 已核对文档相对链接与图片路径完整有效。
- 已核对 `git status --short`，未执行 `git commit` 或 `git push`。

### 自检结果

- 本机无头 Chrome 逐项执行 48 项自动化断言全部通过，0 条 `console.error` / `pageerror`：
  1. 首页只留新建看板、桌面端 `100dvh` 零外层滚动、业务侧仅见已授权数据源（隐藏未授权内部库与管理员入口）、管理员切换在顶栏「演示工具」、智能体与我的分享占位入口均通过；
  2. 自由对话接收「本月各区下单额是多少，上月订单数多少？」默认全部接收并保留各自时间范围、直接出图，画布零问题清单卡片通过；
  3. 左侧三轨 + 中央纯净画布 + 右侧按需 `280px` 属性面板（桌面端无居中弹窗）、标题/列宽/样式/绑定/联动实时反馈与文本字段求和拦截通过；窄屏 `390×844` 悬浮按钮与底部属性抽屉通过；
  4. 新建对话 + 拖入与配置组件 + 保存正式版本 `V1` 后执行 `location.reload()`，会话、画布布局、绑定与已保存版本完整持久化保留通过；
  5. 口径未确认、任务已取消、后端独立核对失败三类场景均锁定「仅留草稿」且严格阻断 `saveBoardVersion()` 生成正式版本通过；
  6. 失效分享 ID、已撤销分享、指定版本 `V99` 不存在（分享访客与已保存页双路径）均直接提示访问失败且不回退展示其他分享或版本通过；
  7. 管理员三栏配置台、无 AI & Worker 停用直查（¥170 / 模型调用 0 次）、深色锁定态加密分享门禁与三类定义 Schema 拦截均复验通过。
- 限制说明：交互原型为离线本地模拟（不连接真实后端与数据库），交 Joe 复审确认前不进入正式开发。

## 2026-12-27 18:00 修复图表点击联动与「上上个月 / 上上月」时间识别

- 分支：`feature/rina`
- 状态：待验证｜已修复图表点击联动（区域/月份维度联动及再次点击取消）与时间词流式解析（「上上个月」与「上上月」同月归一、多问题独立保留时间范围），通过 67 项无头 Chrome 断言并刷新截图｜待 Joe 复审，暂不进入正式开发｜Joe（视觉与交互复审）

### 过程

1. **修复图表点击联动（区域/月份/订单号维度 + 再次点击取消筛选）**：
   - 修复 `renderEqualTile` 中图表点击事件因双引号 `JSON.stringify` 拼入 `onclick="..."` 导致的 HTML 属性截断语法缺陷，统一改用安全单引号传参调用 `editorToggleCrossFilter` / `savedToggleCrossFilter` / `guestToggleCrossFilter`。
   - 筛选状态扩展支持 `area`、`month`、`orderId` 与 `search` 多维联动；点击区域柱体/条形/折线点/环形图例时，相关指标卡、环形图与明细表同步过滤，触发图自身高亮当前选中项并柔和淡化未选中项，再点一次取消筛选。
   - 新增 `buildPageRows()`：当图表/环形图切换至「月份」维度时自动展示近 3 个月（`2026 年 10 月` / `2026 年 11 月` / `2026 年 12 月`）一致口径数据，点击任意月份按月份同步筛选相关指标与明细，再点一次取消；默认区域维度仍严格维持原当月 2 笔精确验证口径不变。
2. **修复时间识别（「上上个月」与「上上月」指向同一月份 + 多问题各自保留时间范围）**：
   - 新增统一归一化函数 `normalizeTimeToken()`，长词优先匹配 `上上个月|上上月|前两个月|2026年10月|10月` → `上上月（2026 年 10 月）`，`上个月|上月|2026年11月|11月` → `上月（2026 年 11 月）`，`这个月|当月|本月|2026年12月|12月` → `本月（2026 年 12 月）`。
   - 将 `parseQuestions()` 改为顺序流式扫描时间词与指标词，确保无论逗号、顿号或「和/以及」连接的多问题对话，每个问题均独立保留各自时间范围，且左侧对话回复附带具体年份月份便于核对。
3. 在无头 Chrome 复跑全套 67 项自动化断言（含区域点击联动/取消、切月份维度点击联动/切换/取消、`上上个月` 与 `上上月` 归一与多问独立时间范围端到端对话校验），并刷新 `design/final/` 截图肉眼复核无误。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/01-landing.png` ~ `10-share-blocked-no-fallback.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：生产源码、`index.html`、`compare.html`、需求与架构文档，未 commit / push。

### 检查结果

- 纯设计原型小改，按角色分工未跑研发构建，未执行正式 E2E，未 commit / push。

### 自检结果

- 本机无头 Chrome 67 项断言全部通过，0 条控制台/页面报错：
  - 点击「甲区」柱体：指标卡由 `¥150` / `2 笔` 同步筛选为 `¥100` / `1 笔`，明细表仅留 `A001`；再次点击「甲区」恢复 `¥150` / `2 笔` / `2 条`；
  - 切换柱状图分组维度至「月份」：展示 `2026 年 10 月`、`2026 年 11 月`、`2026 年 12 月` 三月数据（6 条明细）；点 `2026 年 12 月` 筛选为 `¥150` / `2 条`，点 `2026 年 11 月` 切至 `¥130` / `2 条`，再点一次取消筛选恢复 `¥430` / `6 条`；
  - `monthStr('上上个月') === monthStr('上上月') === '2026 年 10 月'`；自由输入「本月各区下单额是多少，上上个月订单数多少，上上月退款率多少？」准确保留 `本月（2026 年 12 月）` 并将「上上个月」与「上上月」统一识别为 `上上月（2026 年 10 月）`。

## 2026-12-27 18:09 管理员侧栏收口与 AI 配置工作台落地

- 分支：`feature/rina`
- 状态：待验证｜已将管理员侧栏收口为「数据源管理」与「AI 配置」，添加数据源时再选数据库或 Excel，并完成 Agent Studio 视觉风格的 AI 配置管理台与 80 项无头 Chrome 复验｜待 Joe 复审，暂不进入正式开发｜Joe（视觉与交互复审）

### 过程

1. **管理员侧栏收口与添加数据源选型**：
   - 管理员侧栏移除「接入数据库」「上传 Excel」两个直接入口，仅保留「数据源管理」与「AI 配置」。
   - 「数据源管理」页右上角统一收口为「+ 添加数据源」主按钮，进入接入向导后第一步以双卡片明确选择「数据库（只读连接）」或「Excel（受控文件）」再完成接入。
2. **管理员「AI 配置」工作台（沿用 Agent Studio 视觉与双维四色主题）**：
   - 左栏为模型服务商列表（内置 OpenAI、Anthropic、DeepSeek、企业私有兼容网关，支持「+ 添加服务商」原地展开表单）。
   - 右栏支持服务商启停开关、API Base URL、接口密钥（支持显隐切换与本地持久化）、默认推理强度（关闭 / 低 / 中 / 高）、「获取模型列表」拉取远端模型、「连接测试」及单模型列表（筛选、手动添加模型 ID、独立推理强度、单独测试、模型启停保护、设为平台默认模型）。
   - **三项能力检测项**：连接测试与模型行徽标统一展示**对话**、**工具调用**与**结构化输出**三项检测状态，并与本地 `localStorage` 持久化打通（兼容旧缓存自动补齐）。
3. 本轮严格只处理上述两项，其余业务首页、低代码编辑器、对话、分享与数据联动逻辑均未改动。
4. 在无头 Chrome 执行全套 80 项自动化断言，刷新 `05-admin-relations.png` 并新增 `11-admin-ai-config.png` 高清截图，肉眼复核无误。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 更新：`docs/milestones/05-tao-agent/design/final/05-admin-relations.png`（及本轮复拍图）
- 新增：`docs/milestones/05-tao-agent/design/final/11-admin-ai-config.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：其余功能页面逻辑、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与图录更新，未执行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome 80 项断言全通过，0 条控制台/页面错误：
  - 管理员侧栏仅保留「数据源管理」「AI 配置」，不含「接入数据库」「上传 Excel」；
  - 点击「+ 添加数据源」可在向导中切换选择数据库只读连接或 Excel 受控上传；
  - AI 配置完整验证：服务商切换、接口密钥、「获取模型列表」（OpenAI 3 → 5 模型）、服务商与模型级推理强度切换、三项能力连接测试（`对话` / `工具调用` / `结构化输出`，含 DeepSeek Reasoner 对话通过但工具调用与结构化输出失败场景）、模型启停（停用模型禁设默认、默认模型停用保护）、切换默认模型至 `Anthropic / claude-sonnet-4-6` 及 `location.reload()` 本地持久化全部通过；
  - 原有 67 项业务与编辑器断言零回归。

## 2026-12-27 18:14 双助手补充模型选择、推理强度与上下文窗口用量条

- 分支：`feature/rina`
- 状态：待验证｜已为业务助手与管理员数据源助手统一补充模型选择（仅显示管理员已启用模型）、按模型能力展示推理强度、上下文窗口当前用量与剩余容量，且两边各自独立保存并持久化会话设置，通过 97 项无头 Chrome 断言并刷新截图｜待 Joe 复审，暂不进入正式开发｜Joe（视觉与交互复审）

### 过程

1. **补充模型能力元数据（`contextWindow`、`reasoningLevels`）**：
   - 在 `createInitialAiProviders()` 及模型拉取/手动添加路径补充各模型的上下文窗口上限（如 128K / 200K / 64K / 32K）与推理强度支持档位（如 `gpt-5.2` / `claude-sonnet-4-6` 支持 `关闭/低/中/高`，`gpt-5-mini` 支持 `低/中/高`，`deepseek-reasoner` 仅支持 `中/高`，`deepseek-chat` / `claude-haiku-4-5` / `gpt-4.1` 不支持调档），并增加 `getModelCapabilities()` 兼容旧本地缓存。
2. **统一双助手会话控制条（`renderAssistantSessionControls()`，沿用 Agent Studio 视觉）**：
   - 同步接入编辑器左侧「业务助手对话」与管理员三栏配置台右侧「数据源助手」的 `.chat-composer` 顶部，保证两边视觉与交互完全一致：
     - **模型选择**：动态过滤 `getEnabledModelGroups()`，仅展示管理员已启用服务商下已启用的模型；在「AI 配置」中停用模型后实时移除；
     - **推理强度**：按当前所选模型能力动态展示其支持的档位；切到不支持推理强度的模型时自动隐藏，切到受限档位模型时自动收敛到合法档位；
     - **上下文窗口**：实时估算当前会话已用 token 与剩余容量（进度条 + `已用 X · 剩 Y`，悬停展示窗口上限与占比），发送消息或切换不同窗口模型时实时更新。
3. **各自独立保存会话设置与持久化**：
   - 业务助手按看板独立保存于 `board.chatSettings`；管理员数据源助手按数据源独立保存于 `source.adminChatSettings`（编辑草稿时即时同步至数据源记录）；两边修改互不影响，且自动随 `localStorage` 持久化。
4. 其余已确认设计保持不变。在无头 Chrome 完成全套 97 项自动化断言，刷新 `03-editor-chat-clarify.png` 与 `05-admin-relations.png` 等截图并肉眼核查确认。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/03-editor-chat-clarify.png` · `05-admin-relations.png`（及本轮复拍截图）
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：其他已确认页面与流程、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计交互稿补充，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **97 项断言全部通过**（`0` 控制台/页面错误）：
  - 业务助手与数据源助手均仅列出管理员已启用模型（隐藏已停用的 `o3-mini` 与停用服务商下的 `qwen3-32b-instruct`），管理员在「AI 配置」停用 `gpt-5-mini` 后立刻从助手下拉消失；
  - 推理强度严格按模型能力展示：`gpt-5.2` 显示 4 档、`deepseek-reasoner` 仅显示 2 档、`deepseek-chat` 自动隐藏；
  - 上下文窗口实时展示已用与剩余容量，发送消息后双助手用量分别实时增长（业务 `6403 → 6658`、管理 `3445 → 3625`）；
  - 业务助手设为 `claude-sonnet-4-6 + 低`、数据源助手设为 `deepseek-chat`，双方互不干扰且 `location.reload()` 后均完整保留；
  - 原有 80 项断言零回归。

## 2026-12-27 18:20 双助手输入框内嵌底部工具栏与「添加供应商」居中弹窗

- 分支：`feature/rina`
- 状态：待验证｜已将业务助手与数据源助手的模型选择、推理强度和上下文用量移入输入框内部底部工具栏（共用同一外框、移除框外独立栏），并将 AI 配置「添加供应商」改为含「预设供应商 / 自定义供应商」的居中弹窗，通过 113 项无头 Chrome 断言并刷新高清截图｜待 Joe 复审，暂不进入正式开发｜Joe（视觉与交互复审）

### 过程

1. **双助手输入框内部底部工具栏重构（业务助手 & 数据源助手 100% 统一）**：
   - 移除原本框外的独立工具栏 `.chat-ctrl-panel`，文字输入区与底部工具栏共用同一个 `.chat-box` 外框。
   - 上方为文字输入区，下方 `.chat-box-foot` 左侧依次放置模型选择（仅管理员已启用模型）、推理强度（按模型能力动态显示）与上下文用量（`已用 X / 剩 Y` + 微进度条），右侧放置发送按钮。
   - 保持两边独立保存会话设置及原有全部交互不变。
2. **AI 配置「添加供应商」居中弹窗（预设供应商 / 自定义供应商）**：
   - 左侧栏收口为只保留「供应商列表」与「+ 添加供应商」入口，移除原内联表单与多余说明卡片。
   - 点击「+ 添加供应商」弹出居中模态框（`UI.modal === 'addProvider'`），内置「预设供应商」与「自定义供应商」切换：预设项（OpenAI、Anthropic、DeepSeek、Google Gemini、阿里云百炼、OpenRouter、硅基流动、火山方舟）点选即自动带出接口类型与 Base URL，自定义模式允许全字段手动填写；配置与保存全部在弹窗内完成并持久化。
3. 无头 Chrome 全流程 113 项断言全通过，刷新 `03-editor-chat-clarify.png`、`05-admin-relations.png`、`11-admin-ai-config.png` 并新增 `12-admin-add-provider-modal.png`，肉眼核查均无误。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 更新：`docs/milestones/05-tao-agent/design/final/03-editor-chat-clarify.png` · `05-admin-relations.png` · `11-admin-ai-config.png`（及同目录复拍图）
- 新增：`docs/milestones/05-tao-agent/design/final/12-admin-add-provider-modal.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：其他已确认页面与交互逻辑、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与图录更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **113 项断言全部通过**（`0` 控制台/页面报错）：
  - 业务助手与数据源助手均无框外独立工具栏（`.chat-ctrl-panel` 数为 0），模型选择、推理强度、上下文用量与发送按钮全部内嵌在 `.chat-box .chat-box-foot` 中，双边独立保存与持久化零回归；
  - AI 配置左栏只保留供应商列表与「添加供应商」入口；
  - 「添加供应商」居中弹窗完整通过预设供应商（点选 `Google Gemini` 自动带出 `Gemini API` 与 Base URL 并保存入列）及自定义供应商（清空手动填写并保存持久化）双路径验证。

## 2026-12-27 18:26 双助手底栏单行化与上下文小圆环悬停提示

- 分支：`feature/rina`
- 状态：待验证｜已将业务助手与数据源助手输入框底部工具栏中的上下文用量改为紧凑 SVG 小圆环（悬停/聚焦浮出具体已用与剩余用量），并与模型选择、推理强度、发送按钮严格保持单行不换行（`centerY diff = 0.0px`），通过 118 项无头 Chrome 断言并刷新截图｜待 Joe 复审，暂不进入正式开发｜Joe（视觉与交互复审）

### 过程

1. 仅修改 `final-design.html` 中两个助手输入框底栏 `.chat-box-foot` 样式与 `renderAssistantInlineControls()`，其他设计保持不变：
   - `.chat-box-foot` 与 `.chat-foot-left` 设为 `flex-wrap: nowrap; align-items: center`，模型选择胶囊自适应截断，推理强度与小圆环 `flex-shrink: 0`，四项严格对齐在同一行不换行。
   - 上下文用量改为 `16×16` SVG 环形进度指示器 `.ctx-ring-wrap`，默认仅显示小圆环，鼠标悬停或键盘聚焦时向上浮出 `.ctx-tooltip` 展示具体占比、已用、剩余与窗口上限（`.chat-box` 改为 `overflow: visible` 并保留上下圆角防气泡裁切）。
2. 在无头 Chrome 复跑全套 118 项自动化断言（含双边 `getBoundingClientRect` 像素级单行对齐校验及悬停气泡显示校验），刷新 `03-editor-chat-clarify.png` 与 `05-admin-relations.png` 等截图并肉眼确认。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/03-editor-chat-clarify.png` · `05-admin-relations.png`（及本轮复拍图）
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：其他已确认页面与设计、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型微调，未执行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **118 项断言全通过**（`0` 控制台/页面报错）：业务助手与数据源助手底栏四项垂直中心偏差均为 `0.0px`（严格单行不换行），默认隐藏文字仅显小圆环，悬停后浮出已用与剩余容量详情，其余 113 项零回归。

## 2026-12-27 18:29 双助手上下文小圆环悬停详情（进度条与缓存命中）

- 分支：`feature/rina`
- 状态：待验证｜已将业务助手与数据源助手上下文小圆环的悬停详情卡升级为「进度条 + 已用量 / 总容量 / 剩余量 + 下方独立缓存命中量与命中率」，保留单行底部工具栏与其他全部设计不变，通过 120 项无头 Chrome 断言与肉眼核查｜待 Joe 最终确认｜Joe（设计评审）

### 过程

1. 在 `resolveAssistantSession()` 中补充上下文前缀缓存命中量（`cacheHit`）与命中率（`cacheRate`）计算。
2. 更新 `renderAssistantInlineControls()` 与 `.ctx-tooltip` 样式（保留单行底部工具栏与 SVG 小圆环不变）：
   - 悬停或聚焦小圆环时向上浮出详情卡：顶部标题与占比百分比 → 水平进度条（高占用切琥珀/危险红）→ 三列指标（**已用量** / **总容量** / **剩余量**）→ 分隔线下单独展示 **缓存命中量** 与 **命中率** 绿色徽标；
   - 移除 `.ctx-ring-wrap` 原生 `title` 属性（保留 `aria-label`），避免与自定义悬停卡重叠。
3. 无头 Chrome 全流程 120 项断言全通过，肉眼核查双助手悬停态截图无裁切、无重叠、严格单行对齐（`centerY diff = 0.0px`）。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：其他设计元素与文档、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型微调，未执行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **120 项断言全通过**（`0` 控制台/页面报错）：双助手底栏严格单行（`0.0px` 偏差），悬停小圆环正常浮出进度条、已用量、总容量、剩余量及独立缓存命中量与命中率。


## 2026-12-27 18:38 业务端数据源只读详情页（左表字段树 + 右类 Navicat 授权内容网格）

- 分支：`feature/rina`
- 状态：待验证｜已为业务人员端「数据源」新增打开数据库或 Excel 后的只读详情页（左侧列出授权表/工作表与开放字段，右侧以类似 Navicat 的行列网格展示所选表的授权内容），外层数据源列表与管理员配置页均未改动，通过 143 项无头 Chrome 断言并新增高清终稿截图｜待 Joe 最终复审｜Joe（设计评审）

### 过程

1. **只读详情页布局与样式（`final-design.html`）**：
   - 新增 `.biz-detail-grid`（`256px minmax(0,1fr)`）及 `.navicat-pane / .navicat-toolbar / .navicat-grid-wrap / .navicat-grid / .navicat-status` 样式，保持桌面 `100dvh` 零外层滚动，窄屏自动切上下分栏。
   - 顶栏提供「← 返回数据源列表」、源名称与类型徽标（MySQL 只读 / Excel 文件版本 `F1`）、「只读授权视图」标识、关系状态与「以此源新建看板」快捷入口。
2. **左侧授权表与字段树（`renderCatalogDetail()`）**：
   - 按管理员开放范围仅展示授权表（数据库）或授权工作表（Excel）及其开放字段（含数据类型，数据库显示 `PK / FK` 标记），彻底过滤未开放与高敏感锁定字段（如 `销售员工资`）；支持树内搜索、折叠/展开表、点击切换表，以及点击任意字段联动高亮右侧对应列。
3. **右侧类 Navicat 只读行列网格（`getAuthorizedTableRows()`）**：
   - 展示带 `#` 行号列、冻结表头（字段名 + 类型 + 排序指示）、细边框与斑马纹的数据网格；支持点击列头升/降序排序、表内关键词筛选、单元格选中高亮与「刷新」复位；底部状态栏展示当前表记录数、开放字段数、所选字段注释及只读过滤提示。
   - 严格遵守授权边界：当数据源关闭明细（`detailOpen = false`）时，仅展示授权汇总视图并自动隐藏 `订单号` 等明细列。
4. **外层数据源列表与管理员配置页不动**：
   - `renderCatalog()` 外层数据源列表布局与内容保持不动，仅在顶栏补充「打开只读详情」入口（同时支持双击列表源或点击预览表卡片直接进入只读详情页）；管理员数据源列表、三栏配置台及 AI 配置页均未改动。
5. **自动化校验与图录更新**：
   - 在无头 Chrome 执行全套 143 项断言（含 MySQL 与 Excel 只读详情、敏感字段隔离、列高亮、排序、筛选、单元格选中、刷新持久化、明细关闭权限收敛及零回归校验），新增 `docs/milestones/05-tao-agent/design/final/13-biz-source-readonly-detail.png` 并同步至 `视觉设计说明.md`。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 新增：`docs/milestones/05-tao-agent/design/final/13-biz-source-readonly-detail.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：外层数据源列表布局、管理员配置页、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与图录更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **143 项断言全通过**（`0` 控制台/页面报错）：
  - 外层数据源列表保持不动，未授权内部库不可见；
  - MySQL 与 Excel 只读详情页均以左表/字段树 + 右类 Navicat 行列网格呈现，桌面 `100dvh` 无外层滚动，严禁暴露 `销售员工资`；
  - 字段点击列高亮、表头排序、表内筛选、单元格选中、切表、刷新页面状态保持、返回外层列表及明细关闭降级为汇总视图全部通过，其余 120 项历史断言零回归。


## 2026-12-27 18:44 业务端数据源收敛为纯只读表结构展开/收起浏览（无实际数据、无预览、无卡片）

- 分支：`feature/rina`
- 状态：已完成｜已将业务端「数据源」右侧调整为平铺式只读表结构浏览（点击表名在下方展开已授权字段，再点一次收起），彻底移除实际数据展示、数据预览与表卡片，管理员端保持不变，通过 141 项无头 Chrome 断言并刷新截图｜设计稿已交付完毕，待用户确认后续安排｜用户（验收确认）

### 过程

1. **业务端「数据源」纯只读表结构重构（`final-design.html`）**：
   - 保留左侧外层已授权数据源列表不变（仅展示已授权库与 Excel，隐藏未授权内部库）。
   - 移除上一轮新增的独立类 Navicat 实际数据详情页（`renderCatalogDetail` / `getAuthorizedTableRows`），同时移除右侧原有表卡片与样例数据预览表格。
   - 右侧 `.schema-pane` 改为平铺细线分隔的只读表结构列表：每行展示表名/工作表名与已授权字段数；**点击表名在下方直接展开已授权字段**（字段名、数据类型、字段说明，数据库标注 `PK / FK`，Excel 不伪造主外键，敏感锁定字段如 `销售员工资` 彻底过滤），**再点一次收起**；支持搜索表名或授权字段及全部展开/收起；底部标明「仅提供只读表结构浏览，不展示实际数据」。
2. **管理员端保持不变**：管理员数据源管理、三栏配置台、接入向导与 AI 配置页均未作任何改动。
3. **验证与同步**：在无头 Chrome 执行全套 141 项自动化断言，刷新 `docs/milestones/05-tao-agent/design/final/13-biz-source-readonly-detail.png` 并同步更新 `视觉设计说明.md`，肉眼核查 MySQL 与 Excel 截图均无问题。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 更新：`docs/milestones/05-tao-agent/design/final/13-biz-source-readonly-detail.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：管理员端所有页面、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与图录更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **141 项断言全部通过**（`0` 控制台/页面报错）：
  - 业务端数据源外层列表保持不变，未授权库不可见；
  - 右侧无表卡片、无数据预览、无实际数据行（`A001`、`¥100`、`R101` 等均不出现），且严禁暴露 `销售员工资`；
  - MySQL 与 Excel 均支持点击表名/工作表名在下方展开已授权字段、再点一次收起，桌面 `100dvh` 零外层溢出，管理员端及其他全部既有功能零回归。


## 2026-12-27 18:53 管理端新增整库全局关系图与业务端新增授权范围全局关系图

- 分支：`feature/rina`
- 状态：已完成｜管理端数据源页面保留现有单表关系并新增整个数据库的全局关系图；业务端数据源页面保留原有表名与字段展开/收起列表，并新增授权范围内的全局关系图（仅展示所有可见表和已确认关联，不再提供单表关系图），通过 158 项无头 Chrome 断言并刷新高清终稿截图｜设计稿交付完毕｜用户（验收确认）

### 过程

1. **通用全局关系图渲染器（`getSourceRelations()` / `renderGlobalErGraph()`）**：
   - 在 `final-design.html` 新增 `.global-er-canvas / .global-er-stage / .global-er-node / .global-er-svg / .er-legend` 样式，按角色严格区分渲染范围，并针对管理端三栏窄中栏做了三表紧凑适配（`152px` 节点 + `48px` 间距）及 `1/N` 标签避让，确保 1440×900 下三张表完整展示无裁切、无重叠。
2. **管理端数据源配置台（`renderConfigWorkbench()`）**：
   - 在「关系图」页签保留原有「单表关系」（`订单 → 退款` / `客户档案 → 订单` 核验、关联键纠正、三态确认与转派恢复），新增顶部分段切换「单表关系 / 全局关系图」。
   - 「全局关系图」展示整个数据库的全部表、字段（含锁定敏感字段标注）与全部关系（实线绿=已确认、虚线紫=待确认候选、虚线红=已拒绝/冲突），点击连线或下方关系条目可直接切回「单表关系」进行编辑与确认。
3. **业务端数据源页面（`renderCatalog()`）**：
   - 保留左侧外层已授权数据源列表及右侧原有「表结构」点击表名展开/收起已授权字段列表（无实际数据、无预览、无卡片）。
   - 新增「全局关系图」只读页签（不提供单表关系图）：仅展示授权范围内的所有可见表/工作表与开放字段（严禁暴露 `销售员工资`），且**只展示已确认关联**，自动过滤待确认及已拒绝关系；当管理员确认关系或收紧开放范围时实时联动更新。
4. **全量验证与图录同步**：
   - 无头 Chrome 158 项断言全部通过（`0` 报错），新增 `14-admin-global-er.png` 与 `15-biz-global-er.png` 并肉眼复核全部截图，同步更新 `视觉设计说明.md`。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 新增：`docs/milestones/05-tao-agent/design/final/14-admin-global-er.png` · `15-biz-global-er.png`
- 更新：`docs/milestones/05-tao-agent/design/final/05-admin-relations.png` · `13-biz-source-readonly-detail.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与图录更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **158 项断言全部通过**（`0` 控制台/页面报错）：
  - 管理端同时支持「单表关系」与「全局关系图」，全库 3 张表与全部状态关系完整呈现无裁切，点击条目可跳转单表编辑；
  - 业务端保留「表结构」点击表名展开/收起已授权字段，并在「全局关系图」仅展示授权可见表与已确认关联（无单表关系、无敏感字段、无待确认候选连线）；管理员确认关系或收回表权限后业务端全局关系图实时同步。


## 2026-12-27 18:58 业务端与管理端全面补齐中英文表名与字段名

- 分支：`feature/rina`
- 状态：已完成｜业务员与管理员查看具体表及关系图时，已统一同时展示中文表名/字段名与英文表名/字段名（支持旧本地缓存自动补齐英文名），通过 163 项无头 Chrome 断言并刷新全部高清截图｜设计稿已交付，待用户确认｜用户（验收确认）

### 过程

1. **数据源模型与缓存兼容（`final-design.html`）**：
   - 为全部数据源的表和字段补充 `enName`（如 `订单 / orders`、`退款 / refunds`、`客户档案 / customers`、`员工薪酬 / employee_payroll`；字段 `order_id / region / order_month / order_amount / customer_id / sales_salary / refund_id / refund_amount / refunded_at / refund_reason / customer_name / customer_tier / employee_id / net_salary`），并在 `loadFromStorage()` 中新增 `ensureSchemaEnglishNames()` 自动兼容历史持久化数据。
2. **业务员端全部表/字段视图双语呈现**：
   - 「数据源 → 表结构」：表行展示中文名 + 英文表名徽标，展开字段表新增独立「英文字段名」列，搜索同时支持中英文表名与字段名；
   - 「数据源 → 全局关系图」：节点表头与字段行双行呈现中英文名称，关系摘要附带英文关联表达式；
   - 低代码编辑器左侧「数据」面板同步展示中英文表名与字段名。
3. **管理员端全部表/字段视图双语呈现**：
   - 左侧对象树（表与字段双语显示并支持英文检索）、中栏「表结构」（标题附英文表名徽标、明细新增「英文字段名」列、本表相关关系附英文表达式）、「关系图 → 单表关系」、「关系图 → 全局关系图」、「开放范围」及右侧数据源助手聚焦标题均同步展示中英文表名与字段名。
4. **验证与同步**：无头 Chrome 全套 163 项断言全部通过（`0` 报错），刷新 `05-admin-relations.png`、`13-biz-source-readonly-detail.png`、`14-admin-global-er.png`、`15-biz-global-er.png` 并肉眼复核无截断、无重叠。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 更新：`docs/milestones/05-tao-agent/design/final/05-admin-relations.png` · `13-biz-source-readonly-detail.png` · `14-admin-global-er.png` · `15-biz-global-er.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与图录更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **163 项断言全部通过**（`0` 控制台/页面报错）：业务端与管理端的表结构、对象树、单表关系图、全局关系图均完整展示中英文表名与字段名，敏感字段（`销售员工资 / sales_salary`）在业务端彻底隔离，历史功能零回归。


## 2026-12-27 19:30 简化业务员端数据源界面与提示文案

- 分支：`feature/rina`
- 状态：已完成｜已全面精简业务员端「数据源」页面的冗余提示、徽标与说明文案（移除「严格权限隔离」「只读目录」「仅授权范围 · 只读」及底部长条提示等），保持原有权限隔离行为、表结构展开/收起与授权范围全局关系图能力，管理员端保持未动，通过 164 项无头 Chrome 断言并刷新截图｜待用户确认｜用户（验收确认）

### 过程

1. **业务员端「数据源」界面与文案简化（`final-design.html`）**：
   - 页头收口为「数据源」+「以此源新建看板」，移除副标题长段说明。
   - 左侧列表移除「只读目录」徽标、每项的「已确认/待确认」标签以及底部的「严格权限隔离」说明卡片，标题简化为「全部数据源（2）」，每项仅保留图标、名称与类型（`MySQL` / `Excel · F1`）。
   - 右侧保留「表结构」与「全局关系图」两个视图与全部中英文表名/字段名，移除「仅授权范围 · 只读」徽标、「点击展开/点击收起」重复提示、表行中重复的「已授权」字样以及底部 `.schema-footer` 状态栏；全局关系图仅保留简洁汇总（`3 张表 · 1 条已确认关联`）与干净的关系条目，无关联时以一行轻提示呈现。
   - 数据隔离与交互能力保持不变（未授权源、敏感字段 `销售员工资 / sales_salary`、未确认关系与实际数据仍严格不展示）。
2. **管理员端未改动**。
3. **验证与同步**：无头 Chrome 全套 164 项断言全通过（`0` 报错），刷新 `13-biz-source-readonly-detail.png` 与 `15-biz-global-er.png` 并肉眼复核确认。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/13-biz-source-readonly-detail.png` · `15-biz-global-er.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：管理员端所有页面、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与截图更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **164 项断言全部通过**（`0` 控制台/页面报错）：业务员端数据源界面已移除「严格权限隔离」「只读目录」「仅授权范围」等冗余文案与状态条，同时保持权限隔离、中英文表名/字段名、表结构点击展开/收起及授权范围全局关系图功能完好，管理员端零改动。


## 2026-12-27 19:32 首页极简风格重构（移除全部卡片，居中单一提问入口）

- 分支：`feature/rina`
- 状态：已完成｜已将首页重构为极简居中风格，移除全部 Bento 场景卡片、右侧数据源与字段卡片及冗余说明徽标，仅保留品牌标题、居中提问框（内嵌已授权数据源选择与发送按钮）和 3 条轻量提示词，通过 165 项无头 Chrome 断言并刷新首页高清截图｜待用户确认｜用户（验收确认）

### 过程

1. **极简首页布局重构（`final-design.html`）**：
   - 移除原 `.bento-stage`、`.bento-left`、`.bento-right`、3 张 `.scene-card` 及右侧 2 张 `.panel-card`（数据源概要与字段胶囊卡、授权数据源列表卡），改用居中单栏留白布局（`.landing-wrap` / `.landing-hero` / `.landing-composer-box`）。
   - 视觉聚焦于品牌徽标、`今天想分析什么？` 标题及居中圆角提问框（内置紧凑数据源选择器与「发送」按钮，移除「单源约束 / 自由对话 / 未发送不建空白草稿」等冗余提示文案），下方保留 3 条轻量示例词胶囊。
   - 左侧底栏用户副标题同步精简为「业务人员」。
   - 保持权限隔离与交互行为不变：数据源下拉仅展示已授权源（隐藏未授权内部库），发送首条问题后创建看板进入编辑器。
2. **验证与同步**：无头 Chrome 全套 165 项断言全通过（`0` 报错），刷新 `01-landing.png` 并肉眼复核极简视觉效果无溢出、无杂乱元素，同步更新 `视觉设计说明.md`。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 更新：`docs/milestones/05-tao-agent/design/final/01-landing.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：编辑器、我的看板、数据源、管理员端、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与图录更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **165 项断言全部通过**（`0` 控制台/页面报错）：首页已确认零 `.scene-card`、零 `.panel-card`、桌面 `100dvh` 零外层滚动，仅暴露授权数据源，发送提问新建看板与其余全部历史功能零回归。


## 2026-12-27 19:35 新建看板首页底栏统一（模型/推理强度/上下文小圆环）与左侧上传 `+` 入口

- 分支：`feature/rina`
- 状态：已完成｜已将新建看板极简首页输入框底栏与业务/管理双助手完全统一（模型选择、推理强度、上下文小圆环及悬停详情），并在数据源下拉左侧增加 `+` 上传本地 Excel/CSV 入口，通过 171 项无头 Chrome 断言并刷新首页高清截图｜待用户确认｜用户（验收确认）

### 过程

1. **首页底栏三端统一（`final-design.html`）**：
   - 在 `getSessionChatTarget('landing')` 中接入首页会话设置（保存至 `S.landingChatSettings` 并持久化），新建看板发送首条问题时（`sendFromLanding()`）自动将所选模型与推理强度透传给新建看板的业务助手。
   - 在 `renderLanding()` 的 `.dock-bar` 中复用 `renderAssistantInlineControls('landing')`，与编辑器业务助手、管理员数据源助手保持 100% 一致：单行不换行展示「模型选择（仅管理员已启用模型）」「按能力显示的推理强度」「上下文小圆环（悬停浮出进度条、已用量/总容量/剩余量与缓存命中量/命中率）」，`.dock-composer` 设为 `overflow: visible` 防止悬停卡裁切。
2. **数据源下拉左侧新增 `+` 上传按钮（`handleLandingExcelUpload()`）**：
   - 在数据源下拉选择左侧增加紧凑 `+` 图标按钮（`data-landing-upload-btn`），触发隐藏文件选择框（支持 `.xlsx` / `.csv`，拦截旧 `.xls` 并提示转换）；上传后自动解析工作表、登记为当前用户可用 Excel 数据源并立即选中，便于直接发问新建看板。
3. **验证与同步**：无头 Chrome 全套 171 项断言全通过（`0` 报错），刷新 `01-landing.png` 并肉眼复核单行居中对齐（`centerY diff = 0.0px`），同步更新 `视觉设计说明.md`。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 更新：`docs/milestones/05-tao-agent/design/final/01-landing.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：编辑器、数据源、管理员端、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与图录更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **171 项断言全部通过**（`0` 控制台/页面报错）：新建看板首页 `+` 按钮位于数据源下拉左侧且可上传并自动选中本地 Excel/CSV，模型选择/推理强度/上下文小圆环与发送按钮严格单行对齐（`0.0px` 偏差），悬停小圆环正常浮出用量进度与缓存命中详情，历史功能零回归。


## 2026-12-27 19:38 移除右上角账号入口并补充左下角账号退出登录功能

- 分支：`feature/rina`
- 状态：已完成｜已移除顶栏右上角的重复账号入口，仅在左下角侧栏保留账号信息卡片，点击向上弹出含「退出登录」的账号菜单并支持退出后在极简登录页重新进入，通过 176 项无头 Chrome 断言并刷新全部截图｜待用户确认｜用户（验收确认）

### 过程

1. **移除顶栏右上角账号按钮（`final-design.html`）**：
   - 从 `renderTopbar()` 移除右上角 `.avatar-btn` 及对应弹层，避免与左下角账号重复展示。
2. **左下角账号菜单与退出登录（`renderSidebar()` / `renderIdentityPopover()` / `renderLoginScreen()`）**：
   - 将 `.sidebar` 设为 `overflow: visible; position: relative; z-index: 30`，在业务端与管理员端左下角 `.sidebar-foot` 内点击账号卡片向上弹出 `.account-pop`（展示头像、名称、账号邮箱与红色「退出登录」按钮）。
   - 新增 `logoutAccount()` 与极简登录页 `renderLoginScreen()`，点击「退出登录」后清晰退出当前会话，并支持一键重新登录业务人员或管理员继续体验。
3. **验证与同步**：无头 Chrome 全套 176 项断言全通过（`0` 报错），刷新 `01-landing.png` 等全套终稿截图并肉眼复核左下角弹出菜单无裁切、无遮挡。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/01-landing.png`（及本轮全量复拍终稿图）
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与截图更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **176 项断言全部通过**（`0` 控制台/页面报错）：顶栏右上角已无账号入口，左下角账号点击后向上弹出含「退出登录」的菜单且可完整走通退出与重新登录闭环，其余历史功能零回归。


## 2026-12-27 19:40 首页底栏模型/推理强度/上下文小圆环靠右贴近发送按钮

- 分支：`feature/rina`
- 状态：已完成｜已将新建看板首页底栏的模型选择、推理强度与上下文小圆环整体收口至右侧发送按钮旁，左侧保留 `+` 上传与数据源下拉，通过 177 项无头 Chrome 断言并刷新首页截图｜待用户确认｜用户（验收确认）

### 过程

1. 调整 `final-design.html` 中 `.dock-bar` / `.dock-bar-left` / `.dock-bar-right` 排布：左侧仅放置 `+` 本地上传按钮与数据源下拉选择，右侧将 `renderAssistantInlineControls('landing')`（模型选择、推理强度、上下文小圆环）紧贴 `#landingSendBtn` 发送按钮单行排布。
2. 无头 Chrome 全套 177 项断言全通过（含几何位置与单行 `0.0px` 对齐校验），刷新 `01-landing.png` 并肉眼复核无误。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/01-landing.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：其他页面与交互逻辑、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型微调，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **177 项断言全部通过**（`0` 控制台/页面报错）：首页左侧为 `+` 上传与数据源选择，右侧模型选择、推理强度、上下文小圆环紧贴发送按钮同一行对齐（`0.0px` 偏差），其余功能零回归。


## 2026-12-27 19:45 首页数据源选择与上传统一收口至 `+` 菜单并严格单源互斥

- 分支：`feature/rina`
- 状态：已完成｜已移除新建看板首页 `+` 旁的独立数据库下拉框，将「选择已有数据源」与「上传本地 Excel / CSV」全部收口到 `+` 弹出菜单内，并严格执行单源互斥（选中或上传 1 个数据源后显示可移除标签并禁用 `+`，移除后方可重选或重传），通过 181 项无头 Chrome 断言并刷新截图｜待用户确认｜用户（验收确认）

### 过程

1. **移除独立下拉、统一收口到 `+` 菜单（`final-design.html`）**：
   - 新增独立首页已选数据源状态 `UI.landingSourceId`（默认 `null`，不与「数据源」目录选中态互相干扰；在目录页点击「以此源新建看板」时自动带入绑定；创建新看板后重置）。
   - 移除 `.landing-src-select` 独立下拉框；左下角只留 `+` 按钮，点击弹出 `.landing-source-pop` 统一展示「选择已有数据源（单选）」（仅列出已授权库与 Excel）及「上传本地 Excel / CSV」。
2. **严格单源互斥锁定**：
   - 一旦通过 `+` 选择了某个数据库/Excel 或上传了本地 Excel/CSV，立即在 `+` 旁展示紧凑单源标签 `.landing-src-chip`（含 `×` 移除按钮），同时禁用 `+` 按钮，确保同一看板只能绑定单个数据源（上传 Excel 后无法再添加其他数据库或数据源）；点击 `×` 移除后 `+` 立即恢复可用。
   - 若用户未选数据源直接点击发送，自动弹出 `+` 菜单并提示先选择或上传一个数据源。
3. **验证与同步**：无头 Chrome 全套 181 项断言全通过（`0` 报错），刷新 `01-landing.png` 并肉眼复核初始态、`+` 弹出菜单态及上传后单源锁定态全部清晰无误，同步更新 `视觉设计说明.md`。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 更新：`docs/milestones/05-tao-agent/design/final/01-landing.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：编辑器、数据源页、管理员端、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与图录更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **181 项断言全部通过**（`0` 控制台/页面报错）：已确认首页无独立下拉、`+` 菜单统一展示已授权数据源与本地上传、上传 Excel 或选定数据库后 `+` 立即禁用并展示单源标签、移除后恢复可用，其余历史功能零回归。


## 2026-12-27 19:48 首页大尺寸动态主 Logo、Motion 动效与底部锚定对话框

- 分支：`feature/rina`
- 状态：已完成｜已将极简首页重排为「中央大尺寸动态 Logo + 渐变标题，最底部锚定对话框」，并加入呼吸极光光晕、双向旋转星轨环、悬浮浮标、Logo 四色条编织律动、标题流光渐变与弹性入场/悬停动效，通过 184 项无头 Chrome 断言并刷新首页终稿截图｜待用户确认｜用户（验收确认）

### 过程

1. **中央动态主视觉（`final-design.html`）**：
   - 将主 Logo 放大至 `84px` 并置于 `104px` 磨砂玻璃浮标容器（`.hero-logo-orb`）与 `144px` 动效舞台（`.hero-logo-stage`）中：
     - 背景双色极光光晕缓慢呼吸（`heroAuraBreath 7.2s`），随四色和弦主题实时联动；
     - 外层虚线星轨环顺时针旋转（`26s`）、内层细环逆时针旋转（`18s`），配发光星点；
     - Logo 浮标柔和上下悬浮（`heroLogoFloat 4.6s`），悬停时弹性放大抬升；
     - Logo 内部四色编织条（`.c6f-r1`–`.c6f-r4`）错相轻微滑动律动（`heroWeave1/2`）。
   - 放大主标题「今天想**分析什么？**」至 `28–36px`，为关键词赋予动态流光渐变（`heroTitleShimmer 6.5s`）与弹性上浮入场动效。
2. **对话框锚定最底部（`.landing-bottom-dock`）**：
   - 将 `.landing-wrap` 设为 `justify-content: space-between`，中央区域完整留给大 Logo 与标题，3 条示例提示词以错峰弹性入场与悬停上浮置于对话框上方，统一提问框（左 `+` 单源菜单/锁定、右模型/推理强度/上下文圆环/发送）紧贴视口最底部（距底 `20px`），聚焦时轻柔上浮并点亮光晕。
   - 完整保留 `prefers-reduced-motion: reduce` 降级兼容。
3. **验证与同步**：无头 Chrome 全套 184 项断言全通过（`0` 报错），刷新 `01-landing.png` 并肉眼复核大 Logo、底部锚定对话框与 `+` 弹层视觉平衡无误。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/01-landing.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：其他页面与逻辑、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与截图更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **184 项断言全部通过**（`0` 控制台/页面报错）：主 Logo 尺寸 `84px`、对话框距底 `20px`、星轨/浮标/标题流光动效生效、桌面 `100dvh` 零外层滚动，全链路零回归。


## 2026-12-27 19:52 管理端数据源管理列表简化与单步「添加数据源」居中弹窗

- 分支：`feature/rina`
- 状态：已完成｜已将管理员「数据源管理」简化为素雅平铺表格列表，并将「添加数据源」改为单步居中弹窗（支持选择 MySQL / PostgreSQL / SQL Server / Doris 必选其一及 Excel 文件，一次性填完保存后直接出现在列表中），通过 191 项无头 Chrome 断言并新增高清截图｜待用户确认｜用户（验收确认）

### 过程

1. **简化管理员「数据源管理」列表（`renderAdminSources()`）**：
   - 页头精简为「数据源管理」+「+ 添加数据源」，移除大号告警徽标、长段描述与顶栏冗余的「管理员受控空间」徽标。
   - 将原花哨的多徽标堆叠大卡片改为素雅平铺数据表（`数据源 / 类型 / 开放状态 / 关联关系 / 操作`），状态改用极简色点 + 文字，操作列收口为「配置」（Excel 源附加「上传新版」），待审核业务转派单压缩为单行提示条。
2. **新增单步居中「添加数据源」弹窗（`UI.modal === 'addSource'` / `openAddSourceModal()` / `submitAddSourceModal()`）**：
   - 取消原有整页多步向导跳转，改为居中单步弹窗，顶部支持切换「数据库 / Excel 文件」。
   - **数据库模式**：提供 **MySQL（3306）、PostgreSQL（5432）、SQL Server（1433）、Doris（9030）** 四种数据库类型（必选其一，点选自动填充默认端口，未选拦截提示），同屏填完名称、库名、主机、端口、账号、密码，支持测试连接与一键「保存」。
   - **Excel 文件模式**：支持选择本地 `.xlsx` 或使用示例文件，保存后直接新增记录（或更新新版 `F(n+1)`）。
   - 保存后自动关闭弹窗，新数据源立即出现在管理员列表中并本地持久化，且全站（含业务端目录、首页 `+` 菜单及配置台）自动展示其真实数据库类型（`PostgreSQL / SQL Server / Doris / MySQL / Excel`）。
3. **验证与同步**：无头 Chrome 全套 191 项断言全通过（`0` 报错），新增 `16-admin-sources-list.png` 与 `17-admin-add-source-modal.png` 并肉眼复核无误，同步更新 `视觉设计说明.md`。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 新增：`docs/milestones/05-tao-agent/design/final/16-admin-sources-list.png` · `17-admin-add-source-modal.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与图录更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **191 项断言全部通过**（`0` 控制台/页面报错）：管理端列表已改为简洁平铺表；添加数据源居中弹窗支持 MySQL / PostgreSQL / SQL Server / Doris 必选校验、自动填端口、一次性填完保存后直接落入列表；Excel 页签同步可用，历史功能零回归。


## 2026-12-27 19:56 导航右侧全宽铺满与严格内容区内部滚动整体优化

- 分支：`feature/rina`
- 状态：已完成｜已全面移除导航右侧各视图的居中固定最大宽度限制（全宽自适应铺满，统一 `24px` 左右边距），并收紧整屏 `100dvh` 零滚动与各页面内容区内部独立滚动（顶栏、侧栏、页头与表头保持固定，仅内容区滚动），通过 201 项无头 Chrome 断言（含 1920×1080 宽屏与长列表溢出实测）并刷新终稿截图｜待用户确认｜用户（验收确认）

### 过程

1. **移除固定中间宽度，右侧内容全宽铺满（`final-design.html`）**：
   - `.page-view` 移除 `max-width: 1360px; margin: 0 auto`，统一为 `width: 100%; padding: 20px 24px;`，覆盖「我的看板」「数据源」「智能体」「我的分享」「数据源管理」「AI 配置」全部导航页。
   - `.landing-wrap` 移除 `max-width: 840px; margin: 0 auto` 铺满主舞台，`.canvas-inner` 移除 `max-width: 1520px; margin: 0 auto` 让 12 列低代码画布与已保存运行态页全宽铺满。
2. **严格限制滚动条仅在内容区内部滚动**：
   - `.scroll` 统一补充 `min-height: 0; overscroll-behavior: contain;`；全屏外壳在桌面与窄屏均锁定 `100dvh; overflow: hidden;`。
   - 「我的看板」页头固定、仅 `.page-scroll` 内部滚动；「数据源」左右面板各自独立滚动且 `.schema-head` 固定；「数据源管理」`.table-wrap` 占满剩余高度并设 `.data-table thead th { position: sticky; top: 0 }`，仅表格行内部滚动；「AI 配置」「三栏配置台」「低代码编辑器」「已保存页」全部补齐 `min-height: 0` 防止 flex 子项撑破视口。
3. **宽屏与溢出验证**：
   - 无头 Chrome 201 项断言全部通过（`0` 报错），在 `1920×1080` 下实测「我的看板」「数据源」「管理员数据源管理」「AI 配置」均精确铺满 `1712px / 1712px`；注入 22 个看板验证整屏高度严格锁定 `1080 <= 1080` 且滚动条仅存在于 `.page-scroll` 内部（`1345 > 914`）。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/*.png`（本轮全量复拍终稿图）
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与截图更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **201 项断言全部通过**（`0` 控制台/页面报错）：1920×1080 下全部导航右侧内容 100% 全宽铺满、长列表溢出时整屏零滚动且滚动条严格限定在内部内容区，历史功能零回归。


## 2026-12-27 19:58 全站统一顶栏左上角 Logo 尺寸与 `taoAgent` 品牌标识

- 分支：`feature/rina`
- 状态：已完成｜已全站统一所有页面顶栏左上角 Logo 为 `30×30` 且统一显示 `taoAgent`（移除看板编辑器内缩小的 `24×24` 图标与「工作区」字样，同步统一访客分享页、密保页、阻断页与登录页），跨页切换坐标零偏移（`22,12` → `22,12`），通过 204 项无头 Chrome 断言并刷新全部截图｜待用户确认｜用户（验收确认）

### 过程

1. **排查并统一全站顶栏左上角品牌标识（`final-design.html`）**：
   - 看板编辑器顶栏：将原本缩小的 `LOGO_SVG(24)` + 灰色小号「工作区」统一替换为 `LOGO_SVG(30)` + `<span class="brand-title">taoAgent</span>`（点击仍返回我的看板）。
   - 主工作区 / 管理员顶栏：统一显示 `LOGO_SVG(30)` + `taoAgent`（去掉多余的 `STUDIO · M5` 标签）。
   - 访客分享页、密码校验页、访问失败阻断页及登录页：同步将原本 `28px` 的 Logo 统一为 `30×30` 并统一文案为 `taoAgent`。
2. **像素级跨页一致性验证**：
   - 在 `verify_m5_design.mjs` 新增跨页品牌坐标与尺寸断言，无头 Chrome 全套 204 项断言全通过（`0` 报错），验证首页与编辑器左上角 Logo 均为 `30×30`、坐标完全一致 `(22, 12)`、品牌文案统一为 `taoAgent`，并刷新全套终稿截图。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/*.png`（本轮全量复拍终稿图）
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与截图更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **204 项断言全部通过**（`0` 控制台/页面报错）：首页、看板编辑器、管理端与访客分享页左上角 Logo 均为 `30×30`、位置像素锁定 `(22, 12)`、品牌名统一显示 `taoAgent`，全链路零回归。


## 2026-12-27 20:01 首页视觉与动效精修（去白底裸 Logo、丰富四色流光背景、移除示例提问）

- 分支：`feature/rina`
- 状态：已完成｜已去除首页主 Logo 的白底方块与繁杂旋转虚线环，改为 `104px` 大尺寸裸 Logo 轻盈悬浮；升级为饱满通透的四色氛围流光渐变背景与缓慢云雾漂移动效；移除底部全部预设提问示例胶囊，通过 205 项无头 Chrome 断言并刷新首页高清终稿图｜待用户确认｜用户（验收确认）

### 过程

1. **去掉繁杂元素，大尺寸裸 Logo 轻盈呈现（`final-design.html`）**：
   - 移除 `.hero-logo-orb` 白色圆角方块、`.hero-orbit-outer` / `.hero-orbit-inner` 旋转虚线环及文字彩虹流光，直接展示 `104px` 裸 SVG Logo（配柔和色彩投影、6s 平滑轻悬浮及悬停微放大与内部四色条滑动）。
   - 标题收口为简洁大气的纯色「今天想分析什么？」。
2. **增强首页氛围色彩背景与缓慢流光动效**：
   - 为 `.landing-wrap` 增加多点四色交响径向氛围底色（随星云紫/深海蓝/翡翠绿/琥珀橙与深浅模式实时切换），叠加两层大尺寸柔光色块（`.landing-mesh-blob`）以 `16s / 19s` 极缓呼吸漂移；底部提问框改用半透磨砂玻璃表面承接背景色彩。
3. **移除预设示例问题**：
   - 彻底移除对话框上方的「本月各区下单额是多少…」等 3 条示例胶囊，底部仅保留纯粹的统一提问框。
4. **验证与同步**：无头 Chrome 全套 205 项断言全通过（`0` 报错），刷新 `01-landing.png` 并肉眼复核大气简洁、色彩饱满无过曝。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/01-landing.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：其他页面与逻辑、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与截图更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **205 项断言全部通过**（`0` 控制台/页面报错）：首页主 Logo 为 `104px` 无白底无旋转环、背景四色流光缓慢漂移、预设问题胶囊数为 `0`、底部提问框距底 `24px`，全链路零回归。


## 2026-12-27 20:02 全站品牌文案统一大写为 `Tao Agent`

- 分支：`feature/rina`
- 状态：已完成｜已将全站所有顶栏（主工作区、看板编辑器、管理端、访客分享/密保/阻断页）及登录页的品牌显示统一为 `Tao Agent`（保留 `30×30` 像素级一致尺寸），通过 205 项无头 Chrome 断言并刷新全套终稿截图｜待用户确认｜用户

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/*.png`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未 commit / push。


## 2026-12-27 20:13 升级首页为编排式 Motion 动效（弹簧入场、逐字揭幕、指针物理视差与流光边框）

- 分支：`feature/rina`
- 状态：已完成｜已将首页原本的轻柔浮动升级为完整的编排式 Motion 动效体系（入场弹簧序列、逐字遮罩 kinetic 揭幕、三层极光流带与鼠标跟随光标辉光、60fps 阻尼弹簧指针 3D 磁吸倾斜、裸 Logo 内部四色条斜向波纹律动、输入脉冲响应及底部提问框聚焦旋转流光边框与高光扫影），通过 206 项无头 Chrome 断言（含真实鼠标移动弹簧物理校验）并刷新首页高清终稿图｜待用户确认｜用户（验收确认）

### 过程

1. **三层动态极光背景与光标跟随辉光（`final-design.html`）**：
   - 在双层有机形变极光团（`auroraFlowA` / `auroraFlowB`）之上叠加斜向旋转极光流带（`.landing-mesh-ribbon` / `auroraRibbonSweep`）与实时响应指针的柔和光标辉光（`.landing-cursor-glow`），随四色和弦主题与深浅模式同步配色。
2. **编排式弹性入场与逐字 Kinetic 标题揭幕**：
   - 裸 `104px` Logo 以弹簧曲线入场（`heroLogoSpringIn`，含微旋落位与回弹），标题「今天想分析什么？」拆分为 8 个 `.landing-title-char` 遮罩字元按 38ms 错峰自下而上弹出（`charMaskReveal`），底部提问框同步弹性升起（`dockSpringUp`）并掠过一道玻璃高光扫影（`sheenSweep`）。
3. **60fps 指针阻尼弹簧 3D 磁吸视差与微交互反馈（`LANDING_MOTION` / `syncLandingMotion()`）**：
   - 新增基于 `requestAnimationFrame` 的弹簧阻尼引擎（`0.09` 阻尼插值驱动 `--mx / --my / --tx / --ty / --rx / --ry`），鼠标在首页移动时，裸 Logo 容器（`.hero-logo-tilt`）产生丝滑的 3D 俯仰与微幅磁吸跟随，离开或切换页面时自动平滑归位并销毁 RAF 避免后台耗电。
   - Logo 内部四条斜向色条（`.c6f-r1`–`.c6f-r4`）持续错相往复波纹律动（`heroWeaveRipple1..4`）；用户在底部提问框键入内容时触发 `pulseLandingHero()` 轻脉冲反馈；提问框聚焦时激活圆角外框旋转渐变光束（`.dock-beam-wrap` / `beamRotate`）。
   - 完整支持 `prefers-reduced-motion: reduce` 自动降级并关闭 RAF 循环。
4. **无头 Chrome 实测验证**：
   - 在 `verify_m5_design.mjs` 中模拟真实鼠标移动（`page.mouse.move(980, 260)`），验证编排动效节点与指针弹簧物理形变（`|tx| > 0.5 && |ry| > 0.5`）均真实生效；全套 **206 项断言全部通过**（`0` 控制台/页面报错），刷新 `01-landing.png` 并肉眼复核无误。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/01-landing.png`（及本轮复拍终稿图）
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：其他页面交互逻辑、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与截图更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **206 项断言全部通过**（`0` 控制台/页面报错）：已确认三层极光流带、Logo 四色条错相波纹、8 字元逐字遮罩弹入、真实鼠标移动触发 60fps 阻尼弹簧 3D 磁吸视差与光标辉光、底部提问框流光边框全部生效，且桌面 `100dvh` 零外层滚动、全链路零回归。


## 2026-12-27 20:21 精修首页飘起入场动效、放大主 Logo 与字体排版、改输入框聚焦为无旋转发光边框线

- 分支：`feature/rina`
- 状态：已完成｜已全面移除输入框旋转光框，改为聚焦时自中心向两侧亮起的无旋转发光边框线条；将主 Logo 放大至 `164px` 并设计从下方轻盈飘起的入场动画（衔接无重悬浮、60fps 3D 磁吸倾斜与点击重播）；将主标题「今天想分析什么？」放大至 `58px` 并重构中文展示字体排印（双字重对比 + 呼吸字距 + 视觉居中修正 + 逐字飘入揭幕与流光字色），通过 209 项无头 Chrome 断言并刷新终稿截图｜待用户确认｜用户（验收确认）

### 过程

1. **放大主 Logo 并设计飘起入场动效（`final-design.html`）**：
   - 裸 Logo 尺寸由 `104px` 放大至 `164px`（实际可见圆形直径约 `113px`，无白底、无旋转环），配柔光极光晕（`.hero-logo-halo`）。
   - 入场时执行 `heroLogoFloatIn`（自下方 `72px` 轻柔柔焦飘起并微弹落位）同步带动极光晕绽放（`heroHaloBloom`），落定后无缝衔接持续悬浮漂移（`heroLogoHoverDrift`）、60fps 阻尼弹簧 3D 磁吸视差与内部四色条波纹；且仅在首次进入或切换回首页（或点击 Logo 手动重播 `replayLandingEntrance()`）时触发入场，页内打开 `+` 菜单或切换模型不重复跳动。
2. **放大并重塑主标题字体与动效（「今天想分析什么？」）**：
   - 新增展示字体变量 `--font-display`，字号放大至 `clamp(44px, 4.5vw, 58px)`（1440px 视口 `58px`），优化中文字距为 `0.045em` 并对全角问号右侧留白做 `-0.34em` 光学居中修正，使标题视觉重心与上方圆形 Logo 严丝合缝居中对齐。
   - 采用双层级字重与墨色对比：「今天想」「？」采用克制精致的 `500` 字重深墨色，「分析什么」采用 `680` 字重品牌四色流光渐变墨色（深浅模式独立调优对比度）。
   - 动效编排：随 Logo 飘起后延迟 `240ms` 逐字自下而上柔焦飘入（`charFloatRise`，字间错峰 `52ms`），落定后「分析什么」持续呈现细腻柔和的丝绒流光（`titleSilkFlow`）。
3. **移除输入框旋转边框，改为聚焦发光边框线（`.dock-shell` / `.dock-glow-line`）**：
   - 彻底删除 `beamRotate` 与 `conic-gradient` 旋转效果。
   - 聚焦时平滑点亮贴合圆角的静态渐变发光细边（`borderGlowBreath`），并在顶部与底部边框边缘由中心向两侧流畅展开一道发光高亮线条（`scaleX(0) → scaleX(1)` + 柔和水平微光 `lineShimmer`），克制克己且层次清晰。
4. **无头 Chrome 实测验证**：
   - 全套 **209 项断言全部通过**（`0` 控制台/页面报错），实测确认主 Logo `168px`（含布局盒）/ 标题 `58px`、飘起入场与逐字丝绒流光生效、聚焦输入框无旋转且顶边发光线条亮起（`opacity=1`），刷新 `01-landing.png` 并肉眼复核常驻态与聚焦态细节无误。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 更新：`docs/milestones/05-tao-agent/design/final/01-landing.png`（及本轮复拍终稿图）
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：其他页面交互逻辑、`index.html`、`compare.html`、需求/架构文档及生产源码，未 commit / push。

### 检查结果

- 纯设计原型与截图更新，未运行研发构建或正式 E2E，未执行 `git commit` / `git push`。

### 自检结果

- 本机无头 Chrome **209 项断言全部通过**（`0` 控制台/页面报错）：主 Logo 放大并具备从下方飘起的入场与悬浮动效，标题放大至 `58px` 且排版/动效精细，底部输入框聚焦完全无旋转、仅以干净的发光边框线条点亮，全链路零回归。

## 2026-12-27 20:27 新建看板首页动效调整

- 角色为设计，人员 Rina，分支 feature/rina，模块为工作台首页，里程碑 05-tao-agent。Jove 直接指定设计调整，跳过产品环节，保留原有提问文案和业务逻辑。
- 修改 `design/final-design.html`，更新 `design/final/01-landing.png`，追加本日志。品牌图形分层收拢，标题与输入区错时出现。双侧曲线随指针轻移，输入时淡出，取消持续逐帧刷新与打字脉冲。仅首次进入或主动重播时播放入场，发送后编辑器即时出现并短暂淡入。
- 本地 Chrome 原型自检覆盖 1440×900 常规动态和 390×900 减少动态，均可打开来源菜单、选择来源、输入并按 Enter 进入编辑器。修正窄屏操作栏重叠和减少动态时图形角度偏差，复拍核对。未验证真机、其他浏览器和全部主题，未执行正式 E2E 或构建。
- 核对差异仅涉及首页及其发送过渡，待 Jove 视觉评审，未提交或推送。

## 2026-12-27 20:38 橘猫招呼样片

- 设计，Rina，feature/rina，05-tao-agent 吉祥物。Jove 指定独立预览，跳过产品环节。
- 新增 `design/mascot/orange-cat-wave.gif` 并追加本日志。按脚底对齐原图 16 帧，调整眨眼、歪头、挥爪和待机时长。
- FFmpeg 跨循环解码成功，核对首尾与挥爪边缘。320×320，每轮 3.48 秒。待 Jove 预览，未接入平台、修改原型或提交。

## 2026-12-27 20:44 橘猫流畅版

- 设计，Rina，feature/rina，05-tao-agent 吉祥物。Jove 指定优化样片，跳过产品环节。
- 新增 `design/mascot/orange-cat-wave-smooth.gif` 并追加本日志。双向光流补帧，单独调整爪部轨迹和眨眼。保留原版。
- 95 帧共 3.40 秒，解码 110 帧，中央脚底纵坐标稳定在 304，第二轮首帧一致。抽查中间动作，爪部快速移动略软。待 Jove 预览，未接入或提交。

## 2026-12-27 20:54 橘猫接入可运行设计原型

- 角色设计，人员 Rina，分支 feature/rina，里程碑 05-tao-agent，模块为首页、工作台和对话区。Jove 指定设计演示，跳过产品环节。
- 修改 design/final-design.html，新增 design/mascot/cat.webp 和 home、boards、catalog、editor 各 1440、390 两张 PNG，追加本日志。保留两版 GIF。透明逐帧动画按输入和对话状态响应，提供收起、关闭和恢复。
- 本机无头 Chrome 在 1440×900、390×900 验证首屏、切页、收起关闭恢复、来源弹层避让、输入和 Enter 首发、口径澄清、结果和归位，末轮无页面异常。检查截图后修正挥爪时重复露爪及窄屏卡片遮挡。核对差异仅原型及设计产物。
- 思考为演示时序，未验证真机、Safari、全部管理页。待 Jove 视觉评审，未接入生产、未提交或推送。

## 2026-12-27 21:02 橘猫左上角挂靠与状态反馈

- 设计，Rina，feature/rina，05-tao-agent 首页、工作台和管理对话。Jove 直接指定动效，跳过产品环节。
- 修改 design/final-design.html 的橘猫样式和动作，菜单向右，爪尖越线区域不接管点击。更新 design/mascot 下 home、editor、boards、catalog 两种尺寸截图，新增 admin1440.png 和 admin390.png，追加本日志。
- 本机 Chrome 1440×900、390×900 逐帧检查欢迎、待机眨眼、输入倾听归位、思考、疑惑、完成、退出。切页贴边、收起关闭恢复、选源、首发、澄清、取消、管理员发送及 Esc 菜单检查通过。核对差异仅涉及橘猫。窄屏配置页曾整体横移 15px，独立复查恢复及发送时未复现，外层内容宽度 478px，未改其他布局。未验证真机、Safari。待 Jove 评审，未提交或推送。

## 2026-12-27 21:04 首页动效另一方案（landing-motion-claude）

- 角色设计，人员 Rina，分支 feature/rina，里程碑 05-tao-agent，模块为工作台首页到对话编辑器。Jove 直接指定另做一版动效稿，跳过产品环节。以 design/final-design.html 为交互参考，未改该文件、橘猫方案和生产代码。
- 过程：单文件原生实现。新建看板后斜纹扫过、标志沿斜轨聚拢；指针只唤醒附近斜纹；开始输入后背景与品牌退后；首条有效消息发送时，标志、问题、数据源、提问框和侧栏分别归位到编辑器对应位置。
- 与参考稿的差异：触屏设备不自动聚焦；桌面发送后聚焦对话框；编辑器仅承接过渡，数据固定，无组件、数据面板和保存；不写本地存储；不含橘猫。
- 改动文件：新增 design/landing-motion-claude.html、design/landing-motion-claude-preview.mp4，追加本日志。
- 检查结果：纯设计产物，未执行构建和正式 E2E，未提交或推送。
- 自检结果：本机无头 Chrome，1440×900、390×844 触屏、1280×800 减少动态三组脚本 26、25、25 项通过；上传、重置、演示开关补测 11 项通过；另抽看深色、矮窗口、900 与 320 宽截图。空白和未选数据源不建草稿，回车后同一事件内切到编辑器。预览为无头 Chrome 实录，光标和角标由录屏脚本绘制。
- 未验证：真机、软键盘、Safari、Firefox；输入法仅模拟组字回车。
- 状态：待验证｜动效稿与预览已生成并自检｜视觉与节奏评审｜下一负责人 Jove。

## 2026-12-27 21:09 橘猫视线与连续倾听

- 设计，人员 Rina，feature/rina，05-tao-agent 对话输入区。Jove 直接反馈，跳过产品环节。
- 修改 design/final-design.html 中橘猫眼眶、瞳孔及动作逻辑。分别根据眼睛中心计算视线，输入前倾、侧头并间歇点头，组字期间保持，停输 1050ms 后回落。新增 design/mascot/gaze-1440.png、gaze-390.png、gaze-1280.png，追加本日志。
- Chrome 无头实测桌面及窄屏聚焦左右、上方视线，中文组字模拟连续输入期间动画对象保持一致，停输恢复。触屏模拟、欢迎中输入、选源首发、编辑器澄清与完成通过，1280 减少动态无转头和点头。已核对对比图和差异，未验证真实输入法、真机及 Safari。待 Jove 评审，未提交推送。

## 2026-12-27 21:17 新建看板首页与吉祥物留档

Rina · 设计 · feature/rina · 已完成，待 Jove 查看

- 过程与改动文件：design/final-design.html 采用 Claude 首页动效，保留原主题与编辑器，移除宠物。更新视觉设计说明和 final/01-landing 两种宽度截图。design/mascot/README.md 汇集概念图、动作样片、场景截图与 preview-archive.html 历史原型。本期不交付宠物。
- 检查与自检结果：Chrome 桌面 1440 与模拟窄屏 390 选源、输入、发送到编辑器通过。新链接和存档图片路径存在，当前稿无猫素材引用。未测真机或 Safari。未提交或推送。

## 2026-12-27 21:29 登录页与自主注册页

- 角色设计，人员 Rina，分支 feature/rina，里程碑 05-tao-agent，模块为登录、注册、账号与数据源授权。Jove 直接指定补齐，跳过产品环节。
- 过程：沿用新版首页的品牌色、Logo、斜纹背景与轻动效；登录与注册互切时保留邮箱、清空密码。注册后以普通业务员进入新建看板首页，可上传个人文件，授权前看不到平台数据源。密码只在内存中使用，不写本地存储，不接认证服务。首页默认打开方式、主题和编辑器不变，不含宠物。
- 为演示账号差异，看板、个人文件和审计记录按账号隔离；管理员数据源配置页可按账号授权，列表不再显示业务员的个人文件。
- 改动文件：design/final-design.html、design/视觉设计说明.md，追加本日志。
- 检查结果：纯设计产物，未执行构建和正式 E2E，未提交或推送。
- 自检结果：本机无头 Chrome，1440×900、390×844 触屏、1280×640 减少动态三组脚本各 47 项通过；另在四种窗口尺寸确认背景铺满、底部说明可滚动到达，并看过错误态与注册首屏截图。
- 未验证：真机、软键盘、输入法、Safari、Firefox。
- 状态：待验证｜登录与注册原型已生成并自检｜视觉与流程评审｜下一负责人 Jove。

## 2026-12-27 21:41 登录与注册改用账号名

- 角色设计，人员 Rina，分支 feature/rina，里程碑 05-tao-agent，模块为登录、注册和账号。Jove 要求不用邮箱，邮箱后期再说。
- 过程与改动文件：design/final-design.html 的登录、注册、账号菜单和授权列表改用账号名，旧演示数据中的邮箱自动换成账号名；更新 design/视觉设计说明.md，追加本日志。账号名规则为设计稿暂定：字母开头，3–20 位字母、数字或下划线，不区分大小写。
- 自检结果：本机无头 Chrome，1440×900、390×844 触屏、1280×640 减少动态三组脚本各 29 项通过。未验证真机、软键盘、Safari、Firefox。纯设计产物，未执行构建和正式 E2E，未提交或推送。
- 待同步：product/第五稿复审决策与四库实测.md 已写明使用账号名，但接口契约.md、决策记录.md、开发任务.md、develop/数据库设计.md 仍按邮箱登录描述，本次未改，交对应负责人。
- 状态：待验证｜账号名登录注册原型已自检｜评审原型，同步开发文档｜下一负责人 Jove。


## 2026-12-27 22:09 第五期全量视觉与交互设计补齐（对齐最新产品决策与第五稿复审结论）

- 分支：`feature/rina`
- 状态：待验证｜已完成最新产品决策（J-1～J-28）与第五稿复审结论（分享简化 + 六项结论）全量页面与四类横切状态补齐，交付可运行交互式 HTML、37 张高清视觉稿 PNG、页面覆盖清单与更新版设计规范，无头 Chrome 63 项端到端断言与逐屏肉眼复核全通过｜待用户交付复审确认，暂不进入正式开发｜用户（交付复审）

### 过程

1. 承接本轮设计交接，通读[第五期产品决策汇总](../../product/第五期产品决策汇总.md)（J-1～J-28）、[第五稿复审决策与四库实测](../../product/第五稿复审决策与四库实测.md)、[决策记录](../../决策记录.md)第三/四节与[开发任务](../../开发任务.md)第三节，完整保留现有 [final-design.html](../../design/final-design.html) 的 Bento-Weave 06-F 视觉风格、双维四色主题、斜纹聚拢新建看板首页与四栏低代码编辑体验；严格确认**本期不做宠物/吉祥物**。
2. 原地升级可运行交互式原型 [final-design.html](../../design/final-design.html)（存储键升级为 `tao_agent_m5_final_design_v3`），补齐全部页面与规则：
   - **登录与自主注册**：延续唯一账号名 + 密码（无邮箱、无邮件验证）；补充已停用账号（`zhouning`）登录拦截与说明（停用不撤销原有效分享）；支持管理员新增的任意账号按角色登录。
   - **用户与权限 & 一键资产交接**：管理员侧栏新增「用户与权限」与「治理审计日志」；支持唯一账号名添加账号、停用/启用二次确认（禁止停用最后一名启用管理员）；停用后、交接前支持管理员在「详情与分享」直接撤销其分享且不看个人文件内容（第五稿复审结论 #4）；落地一键资产交接完整流程（选启用接收人、Dry-Run 全量预览：含归档看板、**全部会话含管理会话**、历史版本、个人文件重名提示与 **AI 开关保持原值**、平台源授权合并与分享管理权；密码/密钥/登录会话不转交；管理员身份单独勾选；支持模拟 `HANDOVER_FAILED` 整体回退与同幂等键重试，确认后单事务原子转交并自动停用原账号）。
   - **个人文件（双端私有空间）**：业务员与管理员侧栏均增设「个人文件」（管理员私有文件与平台共享来源严格隔离）；正式支持 `.xls` / `.xlsx` / `.csv` 且不设数量与容量配额；表/字段/明细与本地 5 行采样直接可用，**「允许 AI 使用」默认关闭**并配开启确认；补齐 **CSV 首行无列名强拦截（`HEADER_INVALID`）**、编码/分隔符/日期歧义 5 行预览核对、多工作表本人关系确认（J-20）、整份换版兼容自动切新版与不兼容停留旧版列重映射，以及删除前全量引用检查与解除数据绑定（含管理员代停用账号解除引用审计）。
   - **数据源管理与业务端数据源**：添加数据源支持 MySQL / PostgreSQL / SQL Server / Doris（标注一致读或实时最新数据模式）与 `.xls / .xlsx / .csv`；列表展示逐源并发上限、排队数与维护开关（配影响确认）及「他人个人文件引用元数据」隔离视图；三栏配置台补齐业务标识识别与表语义、整库全局关系图（含孤立表 `stores` 无裁切双行排版与缩放）、**业务可见 vs 允许 AI 使用双开关 + 一键同步**、汇总外发（默认关闭）、保存前 AI 白名单与撤权永久失效影响确认，以及未授权 AI 时数据源助手的隔离空态。
   - **AI 模型配置**：修正密钥回显缺陷，改为**只写不读（显示「已设置」+「重新填写」覆盖）**；未全通过三项能力检测的模型禁止启用。
   - **对话分析、低代码编辑与归档恢复**：口径澄清选项下方直出公式与参与字段；新增缺失必要字段（`missing_input`）拦截卡；业务/管理助手对「工资」等未开放词保持完全静默中性回复（J-16）；补齐取消后重新核对与四库实时复核一次后仍不一致的「未核实」态；操作按钮移除保存项，属性栏增加时间字段与时间范围；单页自动隐藏页签栏（第 2 页起显示）；画布支持组件级五态隔离（排队 >3s 骨架屏、无数据覆盖、空数据、未核实、单组件错误）与「查看口径与依据」；我的看板新增「活跃 / 已归档」双视图与归档/恢复二次确认（无删除）。
   - **看板分享与访客只读页（第五稿复审简化）**：上线完整「我的分享」治理页；每看板最多 1 条有效链接，有效期内直接复制原链接，密码 ≥8 位且只展示一次；**取消「延期」与「重新启用」入口**（到期、撤销、归档、失权均永久失效，仅可重建）；访客页覆盖密码门禁、单访客连错 5 次锁定 15 分钟、来源维护琥珀色暂停态、中性永久失效态（不泄看板名与具体原因）、已解绑无数据与指定版本不存在绝不回退。
   - **四大横切状态**：全量覆盖空状态、加载排队与异常状态、403 权限不足拦截页及全部高影响操作确认弹窗。
3. 使用本机无头 Chrome（Playwright Core，`1440×900` @2x 与 `390×844` @2x）执行 63 项自动化断言并导出 37 张高清视觉稿 PNG；逐屏肉眼复核并修复全局关系图孤立表第二行无裁切排版、维护暂停态琥珀色图标、CSV 完整 5 行预览、组件异常顶栏徽标及截图瞬态 Toast 遮挡后复跑全通过。
4. 新建[页面覆盖清单.md](../../design/页面覆盖清单.md)，同步更新[视觉设计说明.md](../../design/视觉设计说明.md)与[设计规范.md](../../设计规范.md)。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`
- 新增：`docs/milestones/05-tao-agent/design/页面覆盖清单.md`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 更新：`docs/milestones/05-tao-agent/设计规范.md`
- 更新与新增：`docs/milestones/05-tao-agent/design/final/01-landing.png` ～ `36-handover-rollback.png` 及 `01-landing-390.png`（共 37 张高清视觉稿）
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`
- 未改动：历史对照原型 `index.html` / `compare.html`、`design/mascot/` 留档文件、根层设计规范基线、产品/开发文档及 `apps/` / `packages/` 生产源码。

### 检查结果

- 纯设计交付，按角色分工未运行研发构建命令，未执行正式 E2E。
- 已校验 `设计规范.md`、`视觉设计说明.md`、`页面覆盖清单.md` 全部相对链接与 37 张截图路径有效（0 断链）；确认 `final-design.html` 零 JS 语法错误、零宠物元素。
- 已核对 `git status --short`，未执行 `git commit` 或 `git push`。

### 自检结果

- 本机无头 Chrome 自动化验证 **63 项断言全部通过（0 失败、0 `console.error`、0 `pageerror`）**，所有主视口满足 `100dvh` 零外层滚动，并完成逐屏肉眼复核：
  - 覆盖登录（含停用账号拦截）/ 注册（唯一账号名无邮箱）、新注册空数据源首页、403 权限不足页、四栏低代码编辑（含单页隐页签栏、时间字段/范围、组件级五态隔离）、对话公式澄清与未开放词静默、文件核对拦截与四库实时未核实、停 AI 无模型直查、看板归档与恢复确认、个人文件（`.xls/.xlsx/.csv`、AI 默认关、本人关系确认、CSV 无表头拦截与 5 行歧义核对、不兼容换版与引用保护禁删）、业务/管理双端全局关系图（含孤立表 `stores` 无裁切）、双开关与并发/维护治理、未授权 AI 助手隔离态、AI 配置密钥不回显、用户与权限、停用账号直接撤销分享、一键资产交接（Dry-Run 预览、模拟失败整体回退 `HANDOVER_FAILED`、原子成功转交）及访客只读分享全部状态（8 位密码、连错 5 次锁 15 分钟、维护暂停、中性永久失效、版本不存在不回退）。
- 未验证项：真机触控、Safari / Firefox 兼容与真实后端联调（待交付复审通过后按排期进入后续阶段）。


## 2026-12-27 22:56 第五期设计交付按九模块重组整理与逐项核验

- 分支：`feature/rina`
- 状态：待验证｜已按最新产品决策（J-1～J-28、复审 1～6、第六稿补充 1～5）完成第五期设计交付九模块体系重组（顶层 `设计规范.md`、视觉系统 `design/视觉设计说明.md`、全量索引 `design/页面覆盖清单.md`、九篇 `design/features/01~09` 明细文档），保留 `final-design.html` 与 `design/final/` 37 张原图及全部历史资产未删，完成链接/截图/Mermaid 语法与无头 Chrome 九模块主路径 37 项核验｜待 Jove 复审九模块交付物、差异缺口台账与历史清理建议，暂不进入正式开发｜Jove（设计交付复审）

### 过程

1. 核对最新确认的[产品需求](../../需求文档.md)、[第五期产品决策汇总](../../product/第五期产品决策汇总.md)（J-1～J-28、补充 1～5）、[第五稿复审决策与四库实测](../../product/第五稿复审决策与四库实测.md)、[决策记录](../../决策记录.md)（第六稿）与[开发任务](../../开发任务.md)，并与现行唯一原型[final-design.html](../../design/final-design.html)逐项比对。
2. **重组顶层与公共设计文档**（保留既有 Agent Studio 布局、新建看板首页斜纹聚拢动效、双维四色主题与低代码右栏体验，不重做视觉，不改 `final-design.html` 路径与交互）：
   - 更新[设计规范.md](../../设计规范.md)：收口为全局设计原则、平台 Mermaid 信息架构图、跨角色主流程图、九大功能模块索引（标注尚未生成的九模块产品/技术拆分文件为「待关联」，不创建失效链接）及复审验收入口；
   - 重构[视觉设计说明.md](../../design/视觉设计说明.md)：集中维护品牌 LOGO 06-F、双维四色交响色彩令牌、排版与字阶、间距/圆角/层级、组件与画布五态、响应式断点、首页与全局动效及可访问性（A11y）约定；
   - 重构[页面覆盖清单.md](../../design/页面覆盖清单.md)：作为全量索引，分别保存功能编号（`01～09`）与原页面编号（`P-01～P-27`），登记角色、入口、状态、原型操作路径、37 张 `design/final/*.png` 截图、需求验收编号、完成度、八项核心规则核对台账（账号名注册、文件换版、双助手权限、无模型复用、分享设置可选且默认 7 天、每看板一条有效链接、归档与资产交接）、4 处原型差异（`DIFF-01～04`）与 11 项未画状态（`GAP-01～11`），以及全部 49 个历史参考/留档文件的新旧映射与建议清理清单（复审通过前不删除）。
3. **新建九篇同名模块设计文档（`design/features/`）**：
   - `01-账号与权限.md`、`02-数据源与文件.md`、`03-数据目录与关系.md`、`04-模型与助手.md`、`05-对话分析.md`、`06-查询与核对.md`、`07-看板编辑与复用.md`、`08-只读分享.md`、`09-资产交接.md`。
   - 每篇统一包含用户目标与角色边界、原型入口与复现路径、页面布局与真实截图（跨模块页面仅在一处主维护，其余交叉引用）、Mermaid 交互流程图、关键控件与反馈、空白/加载/无权限/错误/恢复五态、桌面与窄屏差异、对应需求/技术文档及验收编号（未生成拆分文件标注待关联）和本模块设计缺口清单。
4. **保持既有资产与边界不变**：完整保留 `design/final-design.html`、`design/final/` 37 张原文件名截图、`design/mascot/` 历史留档（本期不接入）以及早期原型/对照稿/实验动效，未改动业务代码与其他角色文档。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/设计规范.md`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 更新：`docs/milestones/05-tao-agent/design/页面覆盖清单.md`
- 新增：`docs/milestones/05-tao-agent/design/features/01-账号与权限.md`
- 新增：`docs/milestones/05-tao-agent/design/features/02-数据源与文件.md`
- 新增：`docs/milestones/05-tao-agent/design/features/03-数据目录与关系.md`
- 新增：`docs/milestones/05-tao-agent/design/features/04-模型与助手.md`
- 新增：`docs/milestones/05-tao-agent/design/features/05-对话分析.md`
- 新增：`docs/milestones/05-tao-agent/design/features/06-查询与核对.md`
- 新增：`docs/milestones/05-tao-agent/design/features/07-看板编辑与复用.md`
- 新增：`docs/milestones/05-tao-agent/design/features/08-只读分享.md`
- 新增：`docs/milestones/05-tao-agent/design/features/09-资产交接.md`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`（追加本节）
- 未改动：`design/final-design.html`、`design/final/*.png`、`design/mascot/`、历史对照稿、产品/开发文档及 `apps/` / `packages/` 生产源码；未执行 `git commit` / `git push`。

### 检查结果

- 纯设计文档整理与核验，按角色职责未运行研发构建命令，未执行正式 E2E。
- 自动化校验 12 篇设计文档内 **344 条相对链接**与 **37 处图片引用**：**0 断链、0 失效锚点**；37 张 `design/final/*.png` 全部有效（36 张 `2880×1800` + 1 张 `780×1688`）且 100% 归类于覆盖清单与九篇功能文档；`P-01～P-27` 覆盖完整。
- 静态语法校验全部 **11 张 Mermaid 流程图**：图表头、节点双引号、括号转义、`subgraph/end` 配对与保留字检查 **0 问题**。
- 已核对 `git status --short`，无业务代码或其他角色文件变更，无 commit / push。

### 自检结果

- **已验证**：使用本机无头 Chrome（Playwright Core）离线打开 `design/final-design.html` 验证九模块主路径与核心异常态（桌面 `1440×900` 与窄屏 `390×844`），**37/37 项断言全部通过，0 条 `console.error` / `pageerror`**，桌面 `100dvh` 零外层滚动、窄屏零横向溢出、零宠物/吉祥物元素。
- **逐项核对发现的原型差异与缺口（已如实登记，由开发补齐后统一在 `T-30` 调优）**：
  - 4 处原型与最新决策差异：`DIFF-01`（停用账号应先验密再示停用）、`DIFF-02`（已有有效链接点分享应立即复制原链接并开浮层）、`DIFF-03`（更新范围不应出现密码/有效期框且不覆写密码）、`DIFF-04`（有效期下拉补「不过期」选项且新分享密码框默认留空可选）；
  - 11 项未画状态（`GAP-01～11`）：忘记密码与登录限流、无疑点关系批量确认、部分时段数据截至标注、核对依据不足、口径变更重确差异卡、草稿自动保存/412 冲突、首发发送中与失败重试、Excel 非首行表头指定、指定区域不可限制组件清单、运行页换版/停旧版/重载态、历史文件退回启用。
- **未验证项**：离线环境未安装 `mermaid-cli (mmdc)` 或本地 Mermaid 运行时，11 张 Mermaid 图表未执行无头 SVG 实渲；真实后端/四库并发、真实模型外发报文、真实断网重连、移动端真机软键盘与 Safari / Firefox 兼容性均待开发实施与测试阶段验收。


## 2026-12-27 23:10 补齐九大功能模块 37 张纯矢量 SVG 视觉稿至 `design/features/`

- 分支：`feature/rina`
- 状态：待验证｜已按九大功能编号（`01～09`）在 `design/features/` 补齐 37 张高保真纯矢量可编辑 SVG 视觉稿（与 `design/final/` 37 张 PNG 一一对应，零栅格图与 `foreignObject`），并同步链接至 9 篇模块文档、`页面覆盖清单.md` 与 `设计规范.md`；全部 XML 校验、418 条相对链接校验及 10 张代表 SVG Chrome 渲染肉眼复核均通过｜待 Jove 复审九模块文档与 SVG 视觉稿，暂不进入正式开发｜Jove（设计交付复审）

### 过程

1. 按用户要求「设计视觉稿的 SVG 也要放在 features 里，根据功能拆分」，基于现行唯一可运行原型 [final-design.html](../../design/final-design.html) 生成 37 张语义分层纯矢量 SVG（`1440×900` 桌面 36 张 + `390×844` 窄屏 1 张），按 `01～09` 功能编号命名并存放于 `docs/milestones/05-tao-agent/design/features/`：
   - `01-账号与权限`（4 张）：登录与停用拦截、自主注册、权限不足403、用户与权限管理；
   - `02-数据源与文件`（5 张）：数据源管理列表、添加数据源弹窗、个人文件管理、CSV解析核对、引用保护删除；
   - `03-数据目录与关系`（5 张）：业务只读表结构、业务全局关系图、管理单表关系、管理全局关系图、双开关与并发治理；
   - `04-模型与助手`（3 张）：AI模型配置、添加供应商弹窗、未授权AI助手锁态；
   - `05-对话分析`（5 张）：新建看板首页、新建看板首页-窄屏、新注册空状态、口径澄清与静默隔离、关系缺失暂停转派；
   - `06-查询与核对`（3 张）：独立核对拦截、组件级隔离五态、三类定义与Schema校验；
   - `07-看板编辑与复用`（4 张）：低代码四栏编辑器、无模型独立运行、归档看板确认、已归档列表；
   - `08-只读分享`（5 张）：我的分享中心、访客深色锁定态、访客错密5次锁定、访客维护暂停态、访客版本不存在阻断；
   - `09-资产交接`（3 张）：停用账号直接撤分享、一键交接预览、交接失败整体回退。
2. 渲染抽检中发现两处细节并即时修复重导：① 补齐 Chrome 对 CSS `color-mix(in srgb, ...)` 计算输出的 `color(srgb r g b / a)` 色彩与线性渐变解析，还原柱状图渐变柱体及浅主色/信息蓝徽标底色；② 为下拉选择框与输入框增加文字裁切与紧凑胶囊箭头间距，消除属性栏长选项文字与箭头重叠。
3. 同步在 9 篇 `design/features/01-*.md` ～ `09-*.md`、[页面覆盖清单.md](../../design/页面覆盖清单.md) 及 [设计规范.md](../../设计规范.md) 中挂载同目录 SVG 视觉稿链接，保持 `design/final/*.png` 与历史参考文件原样不动。

### 改动文件

- 新增：`docs/milestones/05-tao-agent/design/features/01-*.svg` ～ `09-*.svg`（共 37 张纯矢量 SVG，总计约 1.52 MB）
- 更新：`docs/milestones/05-tao-agent/design/features/01-账号与权限.md` ～ `09-资产交接.md`（9 篇全部挂载同目录 SVG 链接）
- 更新：`docs/milestones/05-tao-agent/design/页面覆盖清单.md`
- 更新：`docs/milestones/05-tao-agent/设计规范.md`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`（追加本节）
- 未改动：`design/final-design.html`、`design/final/*.png`、历史资产、其他角色文档及生产源码；未 commit / push。

### 检查结果

- 全量 XML 与纯矢量核验：37/37 张 SVG 均通过 `xml.etree.ElementTree` 解析（0 语法错误、0 `foreignObject`、0 `data:image` 栅格嵌入）。
- 全量链接与归类核验：12 篇设计文档共 **418 条相对链接**与 **37 处 PNG 图片引用**均有效（0 断链、0 失效锚点）；37 张 SVG 在 `页面覆盖清单.md` 与九篇功能文档内 100% 归类覆盖。
- 已核对 `git status --short`，无业务代码或其他角色文件变更，无 commit / push。

### 自检结果

- **已验证**：使用无头 Chrome 回渲抽检 10 张跨模块代表 SVG（涵盖登录停用、用户管理、个人文件、双开关、管理全局关系图、AI 配置、窄屏首页、组件级五态、低代码四栏编辑器、深色访客只读分享与一键交接预览），确认柱状图渐变、圆环占比图、ER 连线、表单控件与语义色徽标均清晰对齐无裁切。
- **未验证**：其余 27 张 SVG 仅完成全量 XML 解析与同源导出引擎校验，未逐张独立打开矢量编辑器（如 Figma / Illustrator）导入复查。


## 2026-12-27 23:14 清理旧设计文档、过程/对照图片与吉祥物留档目录（仅保留最终现行版本）

- 分支：`feature/rina`
- 状态：待验证｜已按用户指令删除 `docs/milestones/05-tao-agent/design/` 内全部 49 个旧版设计文件（早期原型与 11 张过程截图、布局对照页与 13 张对照图、首页动效实验稿及视频、`design/mascot/` 21 个文件），仅保留最终现行版本 87 个设计资产（含顶层 `设计规范.md`）；同步移除 `设计规范.md`、`视觉设计说明.md`、`页面覆盖清单.md` 中的历史链接，全量核验 410 条相对链接、37 张 PNG 与 37 张 SVG 均为 0 断链/0 错误｜待 Jove 复审最终现行版本设计交付物，暂不进入正式开发｜Jove（设计交付复审）

### 过程

1. 按用户指令「把旧的设计文档和图片该删的就全删掉，我们只保留最终当前版本的内容」，删除 `docs/milestones/05-tao-agent/design/` 内全部 49 个非现行历史文件：
   - 早期交互原型与 11 张过程截图：`index.html`、`home.png`、`studio.png`、`boards.png`、`catalog.png`、`editor-new.png`、`source.png`、`structure.png`、`relations.png`、`scope.png`、`audit.png`、`dashboard.png`（12 个）；
   - 原版布局对照页与 13 张对照图：`compare.html`、`original-{home,boards,files,editor,palette}.png`（5 张）、`new-{home,boards,files,editor,palette,binding,compose,first}.png`（8 张）（14 个）；
   - 首页动效实验稿与视频：`landing-motion-claude.html`、`landing-motion-claude-preview.mp4`（2 个）；
   - 吉祥物历史探索留档整目录：`design/mascot/`（含 `README.md`、`preview-archive.html`、GIF/WEBP/PNG 共 21 个文件）。
2. 同步清理三份现行设计文档中的历史引用链接，避免产生失效链接：
   - 更新[设计规范.md](../../设计规范.md)：将第五节第 2 项改为「现行资产边界说明」，移除已删旧文件链接并更新锚点与当前阶段说明；
   - 更新[视觉设计说明.md](../../design/视觉设计说明.md)：移除页头「历史参考」失效链接行；
   - 更新[页面覆盖清单.md](../../design/页面覆盖清单.md)：更新状态行，将第四节精简为「现行最终版本资产清单」，移除旧文件映射表中的历史链接与「复审通过前不删」提示。
3. 核对跨角色文件引用：发现产品文档 `docs/milestones/05-tao-agent/product/技术详设任务书.md` 第 22 行仍引用已删除的 `../design/index.html` 与 `../design/compare.html`。按角色分工边界（设计不改产品文档）未越权修改，已在本次回复中向用户明确提示。

### 改动文件

- 删除：`docs/milestones/05-tao-agent/design/index.html` 及 11 张过程截图 PNG
- 删除：`docs/milestones/05-tao-agent/design/compare.html`、`original-*.png`（5 张）、`new-*.png`（8 张）
- 删除：`docs/milestones/05-tao-agent/design/landing-motion-claude.html`、`landing-motion-claude-preview.mp4`
- 删除：`docs/milestones/05-tao-agent/design/mascot/` 整个目录（21 个文件）
- 更新：`docs/milestones/05-tao-agent/设计规范.md`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 更新：`docs/milestones/05-tao-agent/design/页面覆盖清单.md`
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`（追加本节）
- 保留现行最终版本资产（共 87 个文件）：`设计规范.md`（1）、`design/final-design.html`（1）、`design/视觉设计说明.md`（1）、`design/页面覆盖清单.md`（1）、`design/features/01~09.md`（9）、`design/features/01~09*.svg`（37）、`design/final/*.png`（37）。
- 未改动：其他角色文档（含 `product/技术详设任务书.md`）及生产源码；未执行 `git commit` / `git push`。

### 检查结果

- 自动化脚本复验 12 篇现行设计文档：**410 条相对链接、37 处 PNG 图片引用、全部标题锚点均为 0 断链/0 失效**；
- 37 张 `design/final/*.png`（36 张 `2880×1800` + 1 张 `780×1688`）与 37 张 `design/features/*.svg`（`bad_svg_xml=0`）完整无缺且 100% 归类覆盖；11 张 Mermaid 流程图静态语法 0 问题；
- 已确认 `docs/milestones/05-tao-agent/design/` 内实际有效文件精确为 86 个（不含系统隐藏 `.DS_Store`），加上顶层 `设计规范.md` 共 87 个现行最终版本文件；
- 已核对 `git status --short`，无业务代码变更，无 commit / push。

### 自检结果

- 清理彻底、无旧设计稿残留、设计文档内零失效链接；停步等待 Jove 复审。


## 2026-12-27 23:19 删除 `design/final/` 截图目录并全面切换为纯矢量 SVG 视觉稿引用

- 分支：`feature/rina`
- 状态：待验证｜已按用户指令删除 `docs/milestones/05-tao-agent/design/final/` 整目录（37 张 PNG 截图），并将 `设计规范.md`、`页面覆盖清单.md` 及九篇 `design/features/01~09.md` 全面切换为直接内嵌与链接 `design/features/*.svg`（37 张纯矢量视觉稿）；当前现行设计交付收敛为 50 个文件（含顶层 `设计规范.md`），全量核验 411 条相对链接、37 处 SVG 嵌入、全部锚点与 11 张 Mermaid 流程图均 0 错误/0 断链｜待 Jove 复审最终现行版本设计交付物，暂不进入正式开发｜Jove（设计交付复审）

### 过程

1. 排查全里程碑文档对 `design/final/` 与 `.png` 截图的引用：确认仅存在于 11 篇现行设计文档中，`final-design.html` 及其他角色文档均无引用。
2. 删除 `docs/milestones/05-tao-agent/design/final/` 整个目录（共 37 张 PNG 截图）。
3. 同步更新 11 篇现行设计文档：
   - `design/features/01-账号与权限.md` ～ `09-资产交接.md`（9 篇）：将第三节标题统一为「页面布局与矢量视觉稿（SVG）」，37 处 Markdown 图片嵌入由 `../final/*.png` 全部切换为同目录纯矢量 SVG 内嵌与原图链接，并更新 3 处正文交叉引用至对应 `.svg` 文件；
   - [页面覆盖清单.md](../../design/页面覆盖清单.md)：全量覆盖表与汇总统计表移除 `final/` PNG 列，全面以 `features/*.svg` 登记；第四节资产清单更新为 50 个现行最终版本文件；
   - [设计规范.md](../../设计规范.md)：交付物清单移除 `design/final/*.png` 项，同步更新现行资产边界说明（50 个文件）与核验结论。

### 改动文件

- 删除：`docs/milestones/05-tao-agent/design/final/` 整个目录（37 张 PNG 截图）
- 更新：`docs/milestones/05-tao-agent/设计规范.md`
- 更新：`docs/milestones/05-tao-agent/design/页面覆盖清单.md`
- 更新：`docs/milestones/05-tao-agent/design/features/01-账号与权限.md` ～ `09-资产交接.md`（全部 9 篇）
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`（追加本节）
- 当前保留的现行最终版本资产（共 50 个文件）：`设计规范.md`（1）、`design/final-design.html`（1）、`design/视觉设计说明.md`（1）、`design/页面覆盖清单.md`（1）、`design/features/01~09.md`（9）、`design/features/01~09*.svg`（37）。
- 未改动：`design/final-design.html`、`design/视觉设计说明.md`、其他角色文档及生产源码；未执行 `git commit` / `git push`。

### 检查结果

- 自动化脚本全量复验 12 篇现行设计文档：**411 条相对链接、37 处 SVG 图片内嵌、全部标题锚点均为 0 断链/0 失效**，残留 `final/` 或 `.png` 链接为 0；
- 37 张 `design/features/*.svg` 全部通过 XML 合法性校验（0 语法错误、0 `foreignObject`、0 `data:image` 栅格嵌入），在 `页面覆盖清单.md` 与九篇功能文档内 100% 归类覆盖，`P-01～P-27` 无遗漏；
- 11 张 Mermaid 流程图静态语法检查 0 问题；
- 确认 `design/` 目录实际有效文件精确为 49 个（加上顶层 `设计规范.md` 共 50 个），`design/final/` 目录已不存在；
- 已核对 `git status --short`，无业务代码变更，无 commit / push。

### 自检结果

- 已彻底清除全部 PNG 截图并无缝切换至纯矢量 SVG 视觉稿体系，设计文档零断链、零冗余；停步等待 Jove 复审。


## 2026-12-27 23:35 模块化拆分 `final-design.html` 原型（零构建工具、保留统一入口与完整跨页交互）

- 分支：`feature/rina`
- 状态：待验证｜已将原 8,494 行单文件原型 `design/final-design.html` 按「公共样式（2）+ 核心底座（4）+ 九大功能模块脚本（9）」模块化拆分为 `design/prototype/`（含 `README.md` 共 16 个文件），保留 `design/final-design.html` 统一入口与全部既有视觉、动效及跨页面交互，不引入任何构建工具且可直接通过 `file://` 打开演示；完成加载次序/路径、`node --check`、无头 Chrome 50/50 跨页断言、19 个弹窗渲染与 4 视口原版视觉一致性核验，并同步更新目录说明、核验结论与未测项｜待 Jove 复审拆分后的可运行原型与目录说明，暂不进入正式开发｜Jove（设计交付复审）

### 过程

1. **制定零构建工具 `file://` 模块化拆分架构**：
   - 规避浏览器在 `file://` 下对 ES Module 的 CORS 拦截，入口页 `design/final-design.html` 保留原路径并采用显式顺序 `<link rel="stylesheet">` 与经典 `<script src="...">` 标签加载；
   - 在 `prototype/core/mock-data.js` 初始化全局 `window.TAO_PROTO` 注册表（登记 4 个核心底座、9 个功能模块与 19 个弹窗渲染器），将原集中式 `renderModal()` 拆解并归属至对应功能模块内通过 `TAO_PROTO.registerModal()` 自注册，由 `core/app.js` 在首屏启动前执行 `TAO_PROTO.verifyLoadOrder()` 做加载完整性自检。
2. **执行 100% 行级全覆盖拆分（CSS 684/684 行，JS 7792/7793 行，仅跳过 1 行空行）**：
   - **公共样式（`design/prototype/styles/`）**：`tokens.css`（双维四色交响 Design Tokens，99 行）、`common.css`（Reset、原子组件、壳体、首页、资源页、配置台与编辑器样式，584 行）；
   - **核心底座（`design/prototype/core/`）**：`mock-data.js`（模拟数据与配置常量，707 行）、`state.js`（共享状态 `S`/`UI`、持久化与跨模块领域辅助，310 行）、`components.js`（LOGO 06-F/图标、Toast、主题控制、顶栏/侧栏、12 列通用画布组件、弹窗调度与斜纹动效引擎，902 行）、`app.js`（演示工具场景分发、主渲染 `render()`、快捷键/全局事件与启动自检，281 行）；
   - **九大功能模块脚本（`design/prototype/features/`，与 `design/features/01～09` 一一对应）**：
     - `01-auth-permissions.js`（512 行，弹窗 `addUser` / `confirmUserStatus`）
     - `02-sources-files.js`（914 行，弹窗 `addSource` / `fileReferences` / `personalUpload` / `confirmPersonalAiOn`）
     - `03-catalog-relations.js`（878 行，弹窗 `confirmMaintenance` / `confirmAdminSave`）
     - `04-models-assistants.js`（760 行，弹窗 `addProvider`）
     - `05-chat-analysis.js`（647 行）
     - `06-query-verify.js`（333 行，弹窗 `definitions` / `auditLogs` / `caliberBasis`）
     - `07-board-editor-reuse.js`（1148 行，弹窗 `confirmArchive` / `confirmRestore`）
     - `08-readonly-share.js`（326 行，弹窗 `confirmRevokeShare` / `confirmShareUpdate`）
     - `09-asset-handover.js`（301 行，弹窗 `userDetail` / `confirmAdminRevokeShare` / `handover`）
   - 重构 `design/final-design.html` 为 34 行统一 HTML 入口。
3. **更新目录说明、核验结论与未测项**：
   - 新增 [design/prototype/README.md](../../design/prototype/README.md)，完整记录目录树、CSS/JS 15 步加载次序、19 个弹窗模块归属、验证结论与未测项；
   - 更新 [设计规范.md](../../设计规范.md)、[页面覆盖清单.md](../../design/页面覆盖清单.md) 与 [视觉设计说明.md](../../design/视觉设计说明.md)，同步资产清单（共 66 个文件）与拆分核验说明；
   - 顺带修正全量锚点巡检发现的 `design/features/03-数据目录与关系.md` 第 137 行对 `接口契约.md` 已变标题的锚点引用（改为 `#功能接口索引`）。

### 改动文件

- 更新：`docs/milestones/05-tao-agent/design/final-design.html`（重构为统一 HTML 入口，34 行）
- 新增：`docs/milestones/05-tao-agent/design/prototype/README.md`
- 新增：`docs/milestones/05-tao-agent/design/prototype/styles/tokens.css`、`common.css`
- 新增：`docs/milestones/05-tao-agent/design/prototype/core/mock-data.js`、`state.js`、`components.js`、`app.js`
- 新增：`docs/milestones/05-tao-agent/design/prototype/features/01-auth-permissions.js` ～ `09-asset-handover.js`（9 个功能脚本）
- 更新：`docs/milestones/05-tao-agent/设计规范.md`
- 更新：`docs/milestones/05-tao-agent/design/页面覆盖清单.md`
- 更新：`docs/milestones/05-tao-agent/design/视觉设计说明.md`
- 更新：`docs/milestones/05-tao-agent/design/features/03-数据目录与关系.md`（修正 `接口契约.md` 锚点）
- 更新：`docs/milestones/05-tao-agent/logs/design/2026-12-27-jiuzhang-song-rina-tao-agent.md`（追加本节）
- 未改动：其他角色文档及生产源码；未执行 `git commit` / `git push`。

### 检查结果

- 静态语法与路径核验：13 个 JS 文件全部通过 `node --check`；`final-design.html` 引用的全部 15 个样式与脚本相对路径 100% 存在；13 篇设计文档共 **420 条相对链接、37 处内嵌 SVG、全部标题锚点均为 0 断链/0 失效**，11 张 Mermaid 流程图静态检查 0 问题；现行设计交付精确为 66 个文件（`design/` 下 65 个 + 顶层 `设计规范.md`）。
- 已核对 `git status --short`，无业务代码变更，无 commit / push。

### 自检结果

- **已验证（本机无头 Chrome，直接 `file://.../design/final-design.html` 离线运行）**：
  - 加载次序与注册完整性：2 份 CSS（`tokens.css → common.css`）与 13 份 JS 按依赖次序加载生效，`TAO_PROTO.verifyLoadOrder()` 返回 `ok: true`（4 核心 + 9 模块 + 19 弹窗），**0 资源请求失败、0 `console.error`、0 `pageerror`**；
  - 跨页面关键流程：**50/50 项自动化断言全部通过**（涵盖 100dvh 零外层滚动、斜纹 Canvas 动效、翡翠青深色刷新持久化、唯一账号名注册、`#register` 锚点直达、403、四库与 CSV 核对/换版/引用保护、业务目录与 `stores` 全局图、管理双开关与白名单保存确认、AI 密钥不回显与锁态、多问口径澄清与静默隔离、**关系缺失转派→管理确认→业务恢复跨模块闭环**、核对拦截/实时未核实/组件五态/Schema 校验、低代码编辑+撤销重做+无 AI 直查 ¥170、归档确认、深色访客分享输入 8 位密码解锁及全阻断态、停用账号直接撤分享与一键交接失败回退/同幂等键重试成功、`390×844` 窄屏无横向溢出）；
  - 19 个模块弹窗全部实际调用渲染通过；
  - 与原单文件版本的 4 个关键视口（首页/低代码编辑器/管理双开关/深色访客分享）布局尺寸、主题色值与文本量 **4/4 完全一致**，并对首页动效与低代码编辑器截图做了肉眼复核。
- **未验证（未测项）**：
  - Safari / Firefox / Windows Edge 等非 Chromium 浏览器下 `file://` 实机打开与动效表现；
  - 通过系统文件选择器上传真实本地 `.xls / .xlsx / .csv` 二进制文件经 `parseLocalXlsx` 解析；
  - 移动端真机触屏拖拽、宽列拉伸与软键盘交互；
  - Mermaid 11 张图的无头实机 SVG 渲染，以及真实后端/四库并发与外部模型联调（待正式开发与测试验收）。
