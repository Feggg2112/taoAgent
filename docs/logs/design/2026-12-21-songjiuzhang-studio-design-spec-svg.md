# studio-design-spec-svg

- 角色：设计
- 人员：songjiuzhang
- 模块：`docs/`
- 里程碑：无

## 2026-12-21 16:12 根据 A-对话工作台 Demo 输出高保真设计文档与全套页面/组件 SVG 视觉稿

- 分支：feature/rina
- 状态：已完成｜根层设计规范、4 份页面设计文档 + 8 张页面 SVG、18 份组件设计文档 + 18 张组件 SVG 已全部就绪并通过 XML/链接/Chrome 渲染抽检｜无阻塞｜待用户审阅确认后交开发对照高保真文档与 SVG 视觉稿逐项还原实现

### 过程

对照已归档里程碑 `03-ai-dashboards` 的最终建议原型 `A-对话工作台.html` 及工程主题令牌 `packages/ui/src/styles/tokens.css`，遵循「已归档里程碑不回改、以根层基线为现行最终形态」的协作规范，将高保真设计体系完整沉淀至根层 `docs/设计规范.md` 与 `docs/design/`：

1. **主规范与品牌资产升级**：同步独立矢量 `docs/design/logo-06f.svg`（LOGO 06-F 交织光栅）；全面重写 `docs/设计规范.md` 与 `docs/design/交互与状态.md`，完整定义 Bento-Weave 06-F 设计原则、四色交响主题和弦 × 深浅外观 8 组 Design Tokens、排版/圆角/断点、内部骨骼动效、去弹窗化交互边界与全链路状态机（不链接归档里程碑）。
2. **页面级详细设计文档与高保真 SVG（4 份文档 + 8 张 `1440×900` 语义分层 SVG）**：覆盖开始创作台（7:5 非对称舞台 + 底部四色光栅指令舱）、看板编辑器（三轨 + 多页签 + 12 列全组件化画布 + 280px 单页属性栏）、组件库跨栏拖拽与双维主题/分享浮层态、我的看板、我的文件（左右双栏实时预览）、智能体与系统管理（右侧分栏配置抽屉）、访客只读分享页（星云紫深色锁定主题实装）以及登录与注册页。
3. **组件级详细设计文档与高保真 SVG（18 份文档 + 18 张组件规范 SVG）**：逐一拆解品牌标识与四色主题、顶部导航与编辑器顶栏、侧栏导航与三轨/多页签、底部指令舱与情景卡片、AI 对话工作栏、组件库与 12 列拖拽栅格、单页属性检查器、12 类画布平权业务组件（标题、文本与操作按钮、组合筛选栏、独立筛选控件组、指标卡、趋势折线与对比柱状图、环形占比图、数据明细表）以及基础原子控件（按钮与状态胶囊、表单与滑块上传区、轻量浮层与阻断对话框）。

### 改动文件

- `docs/设计规范.md`
- `docs/design/logo-06f.svg`
- `docs/design/交互与状态.md`
- `docs/design/pages/开始创作台.md`、`docs/design/pages/开始创作台.svg`
- `docs/design/pages/看板编辑器.md`、`docs/design/pages/看板编辑器.svg`、`docs/design/pages/看板编辑器-组件拖拽与浮层.svg`
- `docs/design/pages/资源管理视图.md`、`docs/design/pages/我的看板.svg`、`docs/design/pages/我的文件.svg`、`docs/design/pages/智能体与系统管理.svg`
- `docs/design/pages/预览分享与登录.md`、`docs/design/pages/访客只读分享页.svg`、`docs/design/pages/登录与注册页.svg`
- `docs/design/components/品牌标识与四色主题.md`、`docs/design/components/品牌标识与四色主题.svg`
- `docs/design/components/顶部导航与编辑器顶栏.md`、`docs/design/components/顶部导航与编辑器顶栏.svg`
- `docs/design/components/侧栏导航与三轨工具栏.md`、`docs/design/components/侧栏导航与三轨工具栏.svg`
- `docs/design/components/底部指令舱与情景卡片.md`、`docs/design/components/底部指令舱与情景卡片.svg`
- `docs/design/components/AI对话工作栏.md`、`docs/design/components/AI对话工作栏.svg`
- `docs/design/components/组件库与拖拽栅格.md`、`docs/design/components/组件库与拖拽栅格.svg`
- `docs/design/components/单页属性检查器.md`、`docs/design/components/单页属性检查器.svg`
- `docs/design/components/画布标题组件.md`、`docs/design/components/画布标题组件.svg`
- `docs/design/components/文本说明与操作按钮.md`、`docs/design/components/文本说明与操作按钮.svg`
- `docs/design/components/组合筛选栏.md`、`docs/design/components/组合筛选栏.svg`
- `docs/design/components/独立筛选控件组.md`、`docs/design/components/独立筛选控件组.svg`
- `docs/design/components/指标卡.md`、`docs/design/components/指标卡.svg`
- `docs/design/components/趋势与对比图表.md`、`docs/design/components/趋势与对比图表.svg`
- `docs/design/components/环形占比图.md`、`docs/design/components/环形占比图.svg`
- `docs/design/components/数据表格.md`、`docs/design/components/数据表格.svg`
- `docs/design/components/按钮.md`、`docs/design/components/按钮.svg`
- `docs/design/components/表单与选择控件.md`、`docs/design/components/表单与选择控件.svg`
- `docs/design/components/浮层与阻断对话框.md`、`docs/design/components/浮层与阻断对话框.svg`
- `docs/logs/design/2026-12-21-songjiuzhang-studio-design-spec-svg.md`

### 检查结果

- 全量脚本校验 `42` 份设计 Markdown 文档与 `28` 份 SVG 资产：`0` 处断链、`0` 处根层违规链接归档里程碑、`0` 处 SVG XML 语法错误。
- 使用本机 Chrome Headless 渲染抽检 `开始创作台.svg`、`看板编辑器.svg`、`访客只读分享页.svg`、`品牌标识与四色主题.svg`、`单页属性检查器.svg`，发现并修复了 `品牌标识与四色主题.svg` 动效说明卡右边距偏紧及 `单页属性检查器.svg` 第 4 列复选行宽度不齐两处微瑕，复检均已对齐无溢出。

### 自检结果

仅修改设计角色职责范围内的根层设计规范、页面/组件设计文档、SVG 视觉稿与设计日志；未修改已归档里程碑文档，未修改业务代码，未执行测试命令，未执行 `git commit` 或 `git push`。
