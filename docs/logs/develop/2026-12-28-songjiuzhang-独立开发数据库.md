# 独立开发数据库

- 角色：开发
- 人员：songjiuzhang
- 模块：项目级开发环境
- 里程碑：无
- 跳过环节：产品、设计（已明确部署需求，无界面变更）

## 2026-12-28 15:01 独立 PostgreSQL 与启动器

- 分支：feature/rina
- 状态：开发完成，交测试在 Docker 与真实 SSH 隧道环境验证两端启动、登录及切换。

### 过程

保留本机默认流程和全栈 Compose。服务器只发布回环端口。独立库按集群隔离密钥及文件，事务内核对标记、空库和角色后首次创建角色，重复启动仅验证密码。共享工作区同期有其他开发工具改动，仅合并远程配置分支。

### 改动文件

tools/dev.py、dev.example.toml、deploy/postgres/compose.yaml、deploy/postgres/init.sql、.gitignore、.dockerignore、README.md、docs/develop/独立开发数据库.md 及本日志。

### 检查结果

Ruff、相关 Git 差异空白检查与忽略规则验证通过。无业务接口变更。未操作已有数据库或服务，未提交。

### 自检结果

临时 PostgreSQL 18 拒绝未标记库和已有同名角色，迁移两轮、管理员幂等、角色密码保持、LISTEN/NOTIFY、Worker 心跳通过。首次探针等待不足，延长后通过并停止临时服务。模拟子进程验证远程安装、启停不调用内置库及 Web 配置选择通过。未安装 Docker CLI，未在实际服务器、SSH 隧道或前端浏览器执行端到端验证。

## 2026-12-28 15:07 Linux 根目录部署脚本

- 分支：feature/rina
- 状态：开发完成，交测试在 Linux Docker 上核验真实部署及复用卷。

### 过程

按用户要求改为服务器拉取代码后运行 bash dev-db.sh。首次生成密码，已有卷缺失密码时停止，启动后检查 TCP 登录和专用库标记。

### 改动文件

dev-db.sh、.gitattributes、README.md、docs/develop/独立开发数据库.md 及本日志。

### 检查结果

脚本 LF 属性、Git 忽略规则、说明入口和差异空白检查通过。未提交或推送。

### 自检结果

Git Bash 语法通过。临时目录模拟 Docker 验证首次生成密码、重复运行密码不变、无效标记与缺失密码拒绝通过。Windows OpenSSL 输出为 CRLF，按 64 位十六进制内容核验。无 Docker CLI，未运行真实容器。

## 2026-12-28 15:12 独立库只读账号

- 分支：feature/rina
- 状态：开发完成，交测试在 Linux Docker 验证 psql 密码输入与真实容器登录。

### 过程

部署时创建 tao_readonly 和独立密码文件，保留已有密码。服务器和远程迁移后共用按列授权，排除 Django 会话及密码、密钥相关列。

### 改动文件

dev-db.sh、deploy/postgres/readonly.sql、tools/dev.py、.gitignore、.dockerignore、docs/develop/独立开发数据库.md 和本日志。

### 检查结果

Ruff、Bash 语法和密码忽略规则通过。无业务接口变化，未提交推送。

### 自检结果

临时 PostgreSQL 18 验证未标记角色拒绝、两轮迁移、只读查询、敏感数据拒绝。关闭默认只读后增删改、建表和调用清理函数仍被拒绝。临时实例已停止。模拟 Docker 首次部署、密码复用和密码丢失保护通过。本机无 Docker CLI，真实容器尚未验证。

## 2026-12-28 15:14 部署成功后显示数据库凭据

- 分支：feature/rina
- 状态：开发完成，交测试在可信 Linux 终端核验实际部署输出。

### 过程

按用户要求在两个账号验证成功后显示库名、账号与明文密码，提醒避免共享日志。服务器仍只部署 PostgreSQL。

### 改动文件

dev-db.sh、docs/develop/独立开发数据库.md 及本日志。

### 检查结果

核对 Compose 仅声明 db，本地启动器运行 tao.worker。未提交推送。

### 自检结果

Bash 语法和临时虚构凭据输出逐行断言通过，未读取真实密码，未执行 Docker 部署。
