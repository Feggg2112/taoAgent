# Tao Agent 第五期可运行原型拆分说明

- **统一演示入口**：[../final-design.html](../final-design.html)（保留原路径，**支持双击或 `file://` 直接打开，无需安装依赖、无需构建工具、无需本地静态服务器**）
- **视觉与交互基线**：完整保留原版 Agent Studio 视觉、双维四色主题、新建看板首页斜纹动效、低代码四栏编辑器与全部跨模块交互闭环。
- **关联文档**：[全局设计规范](../../设计规范.md) · [视觉设计说明](../视觉设计说明.md) · [页面覆盖清单](../页面覆盖清单.md) · 九大模块明细 `../features/01-*.md` ～ `09-*.md`

---

## 一、目录结构

```text
design/
├── final-design.html                     # 统一 HTML 入口（顺序加载样式、核心底座、九模块与启动器）
└── prototype/
    ├── README.md                         # 本文件：原型拆分结构、加载次序与验证说明
    ├── styles/                           # 公共样式（原生 CSS，按令牌 → 通用顺序加载）
    │   ├── tokens.css                    # 四色交响 × 浅/深/跟随系统 Design Tokens
    │   └── common.css                    # Reset、原子组件、壳体、首页、资源页、配置台与编辑器样式
    ├── core/                             # 公共底座（纯原生顺序脚本，无 ES Module CORS 限制）
    │   ├── mock-data.js                  # 模拟数据与静态配置、TAO_PROTO 全局模块/弹窗注册表
    │   ├── state.js                      # 共享状态 S / UI、localStorage 持久化、领域查找与权限裁决
    │   ├── components.js                 # 图标与 LOGO 06-F、Toast、主题控制、顶栏/侧栏、12 列通用组件渲染器、弹窗调度器与首页动效
    │   └── app.js                        # 跨模块场景一键直达、主渲染循环 render()、全局快捷键、加载自检与首屏启动
    └── features/                         # 九大功能模块脚本（编号与 design/features/01～09 一一对应）
        ├── 01-auth-permissions.js        # 01 账号与权限（登录/注册/停用拦截/403/用户管理/治理审计）
        ├── 02-sources-files.js           # 02 数据源与文件（平台来源/四库接入/个人文件/CSV 核对/换版与引用保护）
        ├── 03-catalog-relations.js       # 03 数据目录与关系（业务表结构与全局 ER 图/管理三栏配置台/双开关与维护）
        ├── 04-models-assistants.js       # 04 模型与助手（AI 配置/添加供应商/双助手底栏与小圆环/数据源助手对话）
        ├── 05-chat-analysis.js           # 05 对话分析（新建看板首页/单源互斥/多问澄清/静默隔离/关系缺失转派恢复）
        ├── 06-query-verify.js            # 06 查询与核对（保存门禁/计划执行/独立核对引擎/三类定义与审计弹窗）
        ├── 07-board-editor-reuse.js      # 07 看板编辑与复用（四栏编辑器/属性栏/页签版本/归档恢复/无模型运行页）
        ├── 08-readonly-share.js          # 08 只读分享（我的分享中心/分享浮层/访客门禁/锁 15 分钟/维护与永久失效）
        └── 09-asset-handover.js          # 09 资产交接（停用账号直接撤分享/一键交接 Dry-Run/原子转交与失败回退）
```

---

## 二、加载次序与依赖约定

为保障离线双击 `final-design.html`（`file://` 协议）时**不触发浏览器的 ES Module 跨域拦截（CORS）**，入口页采用原生顺序 `<link>` 与经典 `<script src="...">` 标签加载，依赖顺序不可颠倒：

| 阶段 | 文件相对路径（相对 `design/final-design.html`） | 职责与前置依赖 | 注册项 |
| :---: | --- | --- | --- |
| **CSS 1** | `prototype/styles/tokens.css` | 双维四色交响 CSS 变量令牌 | — |
| **CSS 2** | `prototype/styles/common.css` | 依赖 `tokens.css`，提供全站壳体、组件、动效与响应式样式 | — |
| **JS 1** | `prototype/core/mock-data.js` | 初始化 `window.TAO_PROTO`、枚举常量、四库/AI 预设与初始数据工厂 | `core: mock-data` |
| **JS 2** | `prototype/core/state.js` | 依赖 `mock-data.js`；初始化 `S`/`UI`、读取 `localStorage`、提供领域查找与裁决函数 | `core: state` |
| **JS 3** | `prototype/core/components.js` | 依赖 `mock-data.js`、`state.js`；提供公共图标、壳体、12 列通用组件、弹窗调度器与首页动效 | `core: components` |
| **JS 4** | `prototype/features/01-auth-permissions.js` | 账号注册/登录、403、用户与权限管理 | `module: 01` · 弹窗 `addUser`、`confirmUserStatus` |
| **JS 5** | `prototype/features/02-sources-files.js` | 平台数据源、个人文件、CSV 核对与换版、引用保护删除 | `module: 02` · 弹窗 `addSource`、`fileReferences`、`personalUpload`、`confirmPersonalAiOn` |
| **JS 6** | `prototype/features/03-catalog-relations.js` | 业务只读结构与全局关系图、管理三栏配置台、双开关与维护模式 | `module: 03` · 弹窗 `confirmMaintenance`、`confirmAdminSave` |
| **JS 7** | `prototype/features/04-models-assistants.js` | AI 供应商与模型配置、双助手底栏、数据源助手对话 | `module: 04` · 弹窗 `addProvider` |
| **JS 8** | `prototype/features/05-chat-analysis.js` | 新建看板首页、单源互斥、自由多问、口径澄清、静默隔离与转派恢复 | `module: 05` |
| **JS 9** | `prototype/features/06-query-verify.js` | 保存门禁、查询执行、独立核对引擎与口径依据 | `module: 06` · 弹窗 `definitions`、`auditLogs`、`caliberBasis` |
| **JS 10** | `prototype/features/07-board-editor-reuse.js` | 四栏低代码编辑器、页签版本、归档恢复与停 AI 无模型独立运行页 | `module: 07` · 弹窗 `confirmArchive`、`confirmRestore` |
| **JS 11** | `prototype/features/08-readonly-share.js` | 我的分享中心、分享浮层与访客只读分享全部状态 | `module: 08` · 弹窗 `confirmRevokeShare`、`confirmShareUpdate` |
| **JS 12** | `prototype/features/09-asset-handover.js` | 停用账号详情直撤分享、一键交接 Dry-Run 与失败整体回退 | `module: 09` · 弹窗 `userDetail`、`confirmAdminRevokeShare`、`handover` |
| **JS 13** | `prototype/core/app.js` | **必须最后加载**：校验 4 核心 + 9 模块 + 19 弹窗加载完整，绑定全局事件并执行首次 `render()` | `core: app` |

> [!TIP]
> 在浏览器开发者工具控制台可执行 `window.TAO_PROTO.verifyLoadOrder()`，随时自检核心底座、九大模块与全部 19 个弹窗渲染器是否全部注册到位。

---

## 三、验证结果与未测项

### 1. 已验证项

- **行级完整性与语法校验**：原 `final-design.html` CSS（684/684 行）与 JS（7792/7793 行，仅跳过 1 行空行）100% 映射至拆分文件，无遗漏无重复；13 个 `.js` 文件全部通过 `node --check` 静态语法检查。
- **直接打开与加载次序校验（`file://` 无头 Chrome）**：直接加载 `file://.../design/final-design.html`，2 个样式表与 13 个脚本全部按序加载并生效，`TAO_PROTO.verifyLoadOrder()` 返回 `ok: true`（4 核心 + 9 模块 + 19 弹窗），**0 资源请求失败、0 `console.error`、0 `pageerror`**。
- **九大模块与跨页面关键流程校验（50/50 断言全通过）**：
  - 壳体与视觉：桌面 `1440×900` 严守 `100dvh` 零外层滚动（顶栏 54px + 侧栏 208px）、首页斜纹 Canvas 动效初始化正常、翡翠青深色主题跨刷新 `localStorage` 持久化正常、`390×844` 窄屏无横向溢出；
  - 跨模块流程：唯一账号名注册直入无源首页、`#register` 锚点直达、403 越权拦截、四库弹窗与 CSV 无表头/5 行核对/不兼容换版/引用保护删除、业务目录敏感字段隔离与含 `stores` 全局关系图、管理双开关与白名单保存确认、AI 密钥不回显与未授权锁态、多问口径澄清与静默隔离、**关系缺失转派 → 管理员确认 → 一键恢复业务任务闭环**、文件错连拦截/四库未核实/组件级五态/Schema 校验、低代码编辑+撤销重做+停 AI 无模型直查 ¥170、归档确认、深色加密访客分享输入 8 位密码解锁及错 5 次锁/维护暂停/中性永久失效/V99 拒访不回退、停用账号直接撤分享与一键交接失败回退/同幂等键重试成功；
  - 19 个弹窗全部经实际调用验证正常渲染；
  - **视觉对照一致性**：与拆分前原单文件在 4 个关键视口（新建看板首页、低代码四栏编辑器、管理双开关配置台、深色访客分享页）逐项比对主题色值、布局尺寸与文本量，**4/4 完全一致**，并对首页与低代码编辑器截图进行了肉眼复核。

### 2. 未验证项（未测项）

- **非 Chromium 浏览器 `file://` 实机验证**：本次自动化核验仅在本机 Google Chrome（Chromium 内核）完成，未在 Safari、Firefox 或 Windows Edge 下实机验证 `file://` 打开与动效渲染；
- **真实本地文件上传交互**：未通过系统文件选择器实测上传真实 `.xls / .xlsx / .csv` 二进制文件经 `parseLocalXlsx` 解析（本次验证覆盖的是内置示例预设与校验弹窗路径）；
- **复杂拖拽与真机触控**：未在真实触屏移动设备上测试画布组件拖拽排序、宽列拉伸句柄与虚拟软键盘弹出交互；
- **真实后端/数据库与外部模型联调**：原型全部使用本地模拟数据与 `localStorage`，真实四库并发查询、外部大模型真实报文过滤及多端并发写入留待正式开发与测试验收阶段（`T-01～T-31`）。
