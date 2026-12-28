# Tao Agent 文档

项目层 `docs/` · 现行基线 · 当前无进行中的里程碑 · 更新于 2026-12-28

业务人员从一个授权来源提问、核对并保存看板。已保存页面由 Web 直接重查，分享固定页面版本和范围。**独立测试结论为不通过**，下列验收条件和回归用例不代表已通过验证。

[启动与部署](../README.md) · [产品需求](需求文档.md) · [设计规范](设计规范.md) · [架构设计](架构设计.md) · [接口契约](接口契约.md) · [回归用例](测试用例.md)

## 功能索引

| 功能 | 产品 | 设计 | 技术 |
| --- | --- | --- | --- |
| 01-账号与权限 | [业务规则](product/features/01-账号与权限.md) | [页面与状态](design/features/01-账号与权限.md) | [实现与接口](develop/features/01-账号与权限.md) |
| 02-数据源与文件 | [业务规则](product/features/02-数据源与文件.md) | [页面与状态](design/features/02-数据源与文件.md) | [实现与接口](develop/features/02-数据源与文件.md) |
| 03-数据目录与关系 | [业务规则](product/features/03-数据目录与关系.md) | [页面与状态](design/features/03-数据目录与关系.md) | [实现与接口](develop/features/03-数据目录与关系.md) |
| 04-模型与助手 | [业务规则](product/features/04-模型与助手.md) | [页面与状态](design/features/04-模型与助手.md) | [实现与接口](develop/features/04-模型与助手.md) |
| 05-对话分析 | [业务规则](product/features/05-对话分析.md) | [页面与状态](design/features/05-对话分析.md) | [实现与接口](develop/features/05-对话分析.md) |
| 06-查询与核对 | [业务规则](product/features/06-查询与核对.md) | [页面与状态](design/features/06-查询与核对.md) | [实现与接口](develop/features/06-查询与核对.md) |
| 07-看板编辑与复用 | [业务规则](product/features/07-看板编辑与复用.md) | [页面与状态](design/features/07-看板编辑与复用.md) | [实现与接口](develop/features/07-看板编辑与复用.md) |
| 08-只读分享 | [业务规则](product/features/08-只读分享.md) | [页面与状态](design/features/08-只读分享.md) | [实现与接口](develop/features/08-只读分享.md) |
| 09-资产交接 | [业务规则](product/features/09-资产交接.md) | [页面与状态](design/features/09-资产交接.md) | [实现与接口](develop/features/09-资产交接.md) |

## 跨模块约定

- 产品与设计　[产品规则与五项补充](product/产品规则.md) · [授权与分享](product/授权与分享.md) · [视觉规范](design/视觉设计说明.md) · [页面清单](design/页面覆盖清单.md) · [交互原型](design/final-design.html) · [原型资源](design/prototype/README.md)
- 开发　[技术决策](技术决策.md) · [工程约定](develop/工程约定.md) · [数据模型](develop/shared/数据模型.md) · [任务机制](develop/shared/任务机制.md) · [权限与安全](develop/shared/权限与安全.md) · [查询与页面协议](develop/shared/查询与页面协议.md) · [四份完整计划](develop/查询计划与页面协议.md#四份计划的完整定义)
- 测试　[回归检查](test/回归检查.md) · [测试规范](agents/测试.md)
