# 旧版清理

- 开发｜songjiuzhang｜feature/rina｜2026-12-28 12:58（上海时间）｜项目根目录｜01-tao-agent
- 用户决定先清理旧版，修复复验后再归档。跳过产品和设计，清理旧工程与失效入口，无业务语义或接口变化。
- 删除 01～04 里程碑、apps/api、apps/web、e2e、旧 Compose 两份配置与 config/agents.json，共 183 个已跟踪文件。保留共享 UI、第五期、根层待同步资料、原始日志、运行数据与未跟踪的本地环境。
- 更新 package.json、pnpm-workspace.yaml、pnpm-lock.yaml、Makefile、eslint.config.mjs、.dockerignore、.github/workflows/ci.yml、tools/sales/README.md、根及 docs 说明、里程碑索引与第五期 README。同步清理已失效入口，未改独立报告。
- 更新 .collab/settings.json，通过 collab 生成 AGENTS.md、角色与分工、文档结构、测试及测试报告模板，同步新模块及实际测试入口。
- 自检结果：离线重算锁文件缺少元数据，补齐后冻结安装通过。Windows 嵌套 pnpm 调用失败，根脚本改为 Node 直接运行 Studio 脚本，根构建通过（有大于 500 kB 的分块警告）。collab check、git diff --check 通过，storage 无差异。未执行全量测试、E2E、Docker 构建或远程 CI。
- 待开发修复独立报告遗留问题，交测试复验后再按规则归档。未提交、未推送。

## 2026-12-28 13:01 上海时间｜清理本机残留

开发 songjiuzhang，feature/rina，01-tao-agent。跳过产品和设计，仅清除旧应用的本地依赖、构建产物、缓存和空目录。复查 apps 仅剩 server 和 studio，e2e 目录已删除，packages/ui 清单保留。未改运行数据，未执行测试。
## 2026-12-28 13:10 上海时间｜整理 Docker 开发环境

- 开发 songjiuzhang，feature/rina，01-tao-agent，项目根目录。跳过产品和设计，仅调整工程路径。
- 将 deploy/tao 下的初始化脚本、代理配置、Dockerfile、网关配置和 secrets 目录上移至 deploy。删除无现行引用的 config（含本机旧版 models.json）。docker-compose.tao.yml 更名为 docker-compose.dev.yml，保留原服务、卷及项目名。
- 同步 Makefile、CI、.gitignore、.dockerignore、根和后端 README、第五期工程约定、任务进度及架构设计中的路径。原有历史日志不回改。
- 自检结果：js-yaml 解析通过，核对 6 个服务的构建与相对挂载路径和 5 项密钥路径。Git 忽略密钥、旧路径检索和差异检查通过。无 Docker CLI，未执行 Compose 配置校验、镜像构建或容器启动。未提交、未推送。

## 2026-12-28 13:13 上海时间｜删除旧版运行数据

开发 songjiuzhang，feature/rina，01-tao-agent，项目根目录。跳过产品和设计，按用户要求删除 storage 下的 24 个旧版数据文件，在 .gitignore 增加 /storage/。自检确认目录已移除、Git 记录 24 个删除且忽略规则生效。未操作第五期数据，未执行测试。

## 2026-12-28 13:17 上海时间｜统一 Make 开发入口

开发 songjiuzhang，feature/rina，01-tao-agent，项目根目录。跳过产品和设计，仅改工程工具。Makefile 统一启动、镜像、检查及测试入口，增加 S 服务选择和测试范围 T 校验，新增 tools/clean.mjs，更新 README.md、package.json 和 .github/workflows/ci.yml。构建前端使用 make build-studio，make build 改为构建 Compose 镜像。

开发自检通过。临时 GNU Make 4.4.1 展开目标，隔离目录实测默认帮助、缺失测试范围时停止、重复补齐密钥和四项缓存清理，模拟数据、源码及密钥保留。Git 差异检查通过。未实际运行 Docker、CI、全量测试或启动本机服务。

## 2026-12-28 13:21 上海时间｜本机入口改名

开发 songjiuzhang，feature/rina，01-tao-agent。跳过产品和设计，只同步命令名称。启动入口改为 dev、dev.cmd、tools/dev.py，更新 .gitattributes、Makefile、README、后端 local 设置说明、Studio 本机账号授权提示和单测、第五期接口契约。保留内部标识及数据路径。为保留 100755 权限，Git 暂存了 macOS 入口改名和脚本更新。

自检：Windows 帮助正常，status 识别原目录并返回未运行或未就绪。Shell 语法、两端 Make 空运行和两个前端测试文件共 3 项通过。未启动服务或在 macOS 实机执行。未提交、未推送。

## 2026-12-28 13:23 上海时间｜Windows 辅助脚本改名

开发 songjiuzhang，feature/rina，01-tao-agent。跳过产品和设计，仅将 tools/tao_windows_service.py 改为 tools/dev_windows.py 并同步 tools/dev.py 引用。两份脚本语法检查通过，临时模块收到停止标记后正常中断退出。未启动真实 API 或 Worker。

## 2026-12-28 13:29 上海时间｜本机环境卸载命令

开发 songjiuzhang，feature/rina，01-tao-agent。本机开发工具变更，跳过产品和设计，无业务接口或页面变化。dev、dev.cmd、tools/dev.py 和 README.md 增加 clean，确认后逐工作区加锁并停止服务与内置 PostgreSQL，再移除用户 .tao-dev。Windows 临时复制 uv 避免文件占用。make clean 保持原行为。

开发自检：Windows 临时用户目录验证取消、两个工作区清理、独立 PostgreSQL 实例停库及端口关闭、重复清理通过。Shell 语法通过，未在 macOS 实机执行，未启动完整应用。未删除用户真实环境，未提交或推送。
