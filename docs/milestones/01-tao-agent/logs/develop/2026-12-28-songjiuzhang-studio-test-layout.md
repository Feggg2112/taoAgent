# 前端测试分目录

- 开发｜songjiuzhang｜feature/rina｜2026-12-28 13:06 上海时间｜01-tao-agent｜apps/studio
- 跳过产品和设计，仅调整测试目录和发现配置。
- 将 src 下 23 个测试按原路径迁到 tests/unit，使用 @ 别名导入源码。tests/e2e/README.md 说明浏览器测试边界，目前无 E2E 用例或运行器。
- 更新 vite.config.ts、tsconfig.json、scripts/test.mjs 和 .collab/settings.json，生成 AGENTS.md 与 docs/agents/测试.md。
- 自检结果：vue-tsc 无报错，Vitest 发现 23 个文件，抽查 local-mount、renderer/format、features/accounts/ForbiddenView 共 3 个文件 9 项通过。未运行全量测试或 E2E。后续浏览器用例由测试角色负责。
