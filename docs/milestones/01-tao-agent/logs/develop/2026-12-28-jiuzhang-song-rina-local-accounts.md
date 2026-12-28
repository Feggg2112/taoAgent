# 本机开发账号快切

- 角色：开发
- 人员：Rina
- 模块：apps/server、apps/studio、tools
- 里程碑：01-tao-agent

## 2026-12-28 08:07 接入 Rinova DevTools

- 分支：feature/rina
- 状态：待验证｜本机服务启用，隔离自检通过｜未操作真实账号｜交独立测试验证实际面板、权限和多标签页切回

### 过程

按 Jove 指定只做本机联调快切。只读参考 rinova-devtools Vue 适配器和插件 API。npm 1.0.1 仍声明 workspace 依赖，使用限定到适配器的 pnpm override。隔离副本先验证依赖，补齐共享 UI 后构建通过。复测空闲后核对队列、运行任务均为零，API 无活动连接，保留旧日志并优雅重载 API，Vite 自动重载。原 5181 地址和 Worker 保留，未切换真实账号、修改业务数据或重置登录。

### 改动文件

- tools/tao_local.py 在现有并行启动器上增加本机配置和禁用代理头。apps/server 下 .dockerignore、tao/settings/local.py、tao/local_urls.py、tao/audit/service.py、tests/test_local_switch.py。
- apps/studio 下 package.json、vite.config.ts、src/main.ts、src/env.d.ts、src/local-accounts.ts、src/local-accounts.test.ts、src/local-mount.test.ts，根 pnpm-workspace.yaml、pnpm-lock.yaml。本期接口契约.md 同步本机例外。

### 检查结果

make test-server 增量 tests.test_local_switch 和 tests.test_local_runtime 共 8 项通过，Studio 两项单测通过，含模拟会话挂载真实插件与网络、控制台检查。Ruff、ESLint、vue-tsc、git diff --check 通过。TAO_LOCAL_VITE=1 正式构建通过，产物无账号接口与 Rinova 标记，保留既有分块体积提示。本机开关为真，适配器模块 200，匿名访问 403、API 端口直连 404。未跑正式 E2E、未提交推送。

## 2026-12-28 08:17 全站工具与开发者授权

- 分支：feature/rina
- 状态：待验证｜已在 Edge 现有工作区确认列表和当前身份｜未切真实账号，未跑正式 E2E｜交独立测试验证实际切回和跨标签清理

### 过程

按 Jove 更新的范围取消业务角色挂载限制。登录页与工作区常驻，关闭自动半隐藏。本机终端批准浏览器指纹，最长 8 小时，允许撤销。内置六面板全部加载，配置控制账号过滤和密度，快捷操作打开快切、探测 API、清空诊断。冻结锁补丁限制网络、日志、存储和重放，未改上游。旧 Vite 预构建仍引用原版，隔离缓存后确认保护标记生效。空闲重载本机 API，保留原授权、数据库和登录。

快切过期误判源于 UUID 与外部账号编号混用。统一为业务会话的 us_ 编号，测试直接使用会话返回的身份和 CSRF。Edge 已授权工作区面板实测显示两个启用账号和当前标记，未点击账号或操作编辑器。

### 改动文件

接续上节本机路由、配置、测试、启动器、Studio 插件、Vite 配置、依赖和契约。另改 README.md、apps/studio/src/local-mount.test.ts、patches/rinova-privacy.patch、deploy/tao/proxy.Dockerfile 与 apps/web/Dockerfile，保证冻结安装可读取补丁。

### 检查结果

独立库 tests.test_local_switch 与 tests.test_local_runtime 共 10 项通过，Studio 2 项通过，类型检查、Ruff、ESLint、git diff --check 和临时正式构建通过，产物未检出快切和插件标记。隔离 Chromium 检查 1280×800、375×670、950×510 可点击，空闲不半隐藏，刷新只有一个入口。七面板可打开，网络有真实探测耗时，模拟敏感值未出现在存储与日志。未构建 Docker 镜像，未提交推送。

## 2026-12-28 08:20 精简面板与账号切换入口

- 分支：feature/rina
- 状态：开发自检通过｜五个入口及授权展开已验证｜真实账号未切换｜交独立测试复核切回与跨标签页清理

### 过程

按 Jove 最新要求移除快捷操作、配置及对应动作和旧筛选，保留账号、网络、存储、日志、设置。未授权时面板内点击开启，终端批准后确认。已授权后当前身份独立展示，其他账号提供切换、切回或停用标记。沿用本机开发者授权与审计，未改上游或服务端。

### 改动文件

apps/studio/src 下 local-accounts.ts、local-accounts.css、local-accounts.test.ts、local-mount.test.ts 及根 README.md。

### 检查结果

Studio 增量 3 项、ESLint、vue-tsc、git diff --check、临时正式构建通过，产物无快切专有标记。隔离 Chromium 在 5181 验证五个导航入口和未配对展开，模拟已配对列表验证切回可见、停用按钮不可用。未操作真实账号、未跑正式 E2E、未提交推送。
