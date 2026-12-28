# Tao Agent

用户可以从数据库、Excel 或 CSV 取数，通过对话探索数据、核对查询结果、编辑看板并发布只读分享。已保存的页面支持在没有模型和 Worker 时重新取数与筛选。

产品、设计、技术与回归要求见[项目文档](docs/README.md)。以下命令均在仓库根目录执行。

## 快速开始 · 本地开发（无需 Docker）

Linux 服务器拉取代码后，在仓库根目录执行 `bash dev-db.sh` 即可单独部署 PostgreSQL，详见[独立开发数据库](docs/develop/独立开发数据库.md)。启用后以下启动命令跳过本机数据库安装和初始化。默认流程如下。

每人用自己的系统账号和本地仓库。首次联网执行下表第一行，脚本在用户目录安装工具，按锁文件同步项目依赖，创建独立的 PostgreSQL 18 集群、数据库角色、密钥和管理员，完成迁移后在后台启动 Django API、Worker 和 Vite。无需预装 Python、Node.js、PostgreSQL、Make 或 Nginx。Windows 使用系统自带的 PowerShell，无需 WSL 或 Bash。

| 操作 | macOS 终端（Apple Silicon / Intel） | Windows x64（PowerShell 或 CMD） |
| --- | --- | --- |
| 首次安装并启动 | `./dev` | `.\dev.cmd` |
| 日常启动 | `./dev start` | `.\dev.cmd start` |
| 检查状态和登录地址 | `./dev status` | `.\dev.cmd status` |
| 重启并同步依赖、迁移 | `./dev restart` | `.\dev.cmd restart` |
| 停止并保留数据 | `./dev stop` | `.\dev.cmd stop` |
| 卸载全部本机开发环境 | `./dev clean` | `.\dev.cmd clean` |

**卸载前请备份。** 输入 `CLEAN` 确认后，启动器停止当前用户所有工作区的 API、Worker、前端和内置 PostgreSQL，永久删除整个 `~/.tao-dev`（Windows 为 `%USERPROFILE%\.tao-dev`），包括数据库、上传文件、密钥、日志和内置工具。再次启动会初始化新环境。系统安装的数据库、Docker 卷、项目依赖和用户级 uv 缓存不受影响。只清构建缓存请用 `make clean`。

### DevTools 免密切换

本机通过 `dev` 或 `dev.cmd` 启动时默认开启，内置数据库与独立开发库使用同一规则。打开登录页左下角的 Rinova 悬浮球，选择「切换账号」，点击目标账号的「登录」或「切换」。不需要密码或终端配对。切换会刷新同源标签页，请先保存编辑。

在项目根目录的 `.env` 配置 `TAO_DEVTOOLS=0` 可关闭本机面板，修改后重启。终端环境变量优先。

Docker 开发环境默认关闭。在根目录 `.env` 添加以下配置后执行 `make up`，同时重建前端和 Web。将示例域名换成浏览器实际访问的同源地址，保留原有其他配置。反向代理应保留 Host，开发服务器建议使用 HTTPS。

```dotenv
TAO_DEVTOOLS=1
TAO_PUBLIC_URL=https://dev.example.com
TAO_ALLOWED_HOSTS=dev.example.com,localhost,127.0.0.1,web
```

**只在受信任的开发环境开启。** 能访问该开发站点的人可以切换到任意启用账号，包括管理员。用 VPN 或访问白名单限制访问，禁止连接生产数据。关闭后重新构建并重启，已签发的业务会话仍需退出。正式 Web 和默认正式前端构建不包含快切入口。

**登录**　打开终端显示的地址，默认 <http://127.0.0.1:5181/>。账号为 `admin`，用本机文本编辑器打开启动时提示的 `admin` 文件查看初始密码。改密后使用新密码，后续启动不会重置已有管理员。不要把密码、密钥或数据目录发给他人。业务数据源和模型需要自行配置。

**数据与配置**　工具包括 uv、Python 3.13、Node.js 24、pnpm 12 和独立 PostgreSQL 二进制包。后端虚拟环境在 `apps/server/.venv`，前端使用工作区的 `node_modules`。运行数据在 macOS 的 `~/.tao-dev/<工作区标识>/` 或 Windows 的 `%USERPROFILE%\.tao-dev\<工作区标识>\`，以命令打印的路径为准。每个仓库路径对应一套数据库、任务、上传文件和密钥。备份前先停止服务，妥善保管整个目录。移动仓库会改变标识，回到原路径可继续使用原数据。

**日常开发**　前端支持热更新，修改后端后执行重启。启动会检查 API 健康、Worker 数据库心跳和代理会话。仅在本机 HTTP 环境关闭 Secure Cookie，服务监听 127.0.0.1。原生进程共用系统用户权限，Windows 文件解析保留进程隔离和超时，但没有 POSIX 资源上限。仅用于可信开发数据，正式部署见[Docker 开发环境](#docker-开发环境前后端联调)。

### 常见问题

- **端口被占用**　Vite、API 和数据库优先用 5181、8180 和 55432，冲突时自动另选端口。用 `status` 查看实际地址，内部端口见运行目录中的 `state.json`。无需停止其他服务。
- **登录失败或来源校验失败**　按输出地址访问，保持 `127.0.0.1` 和端口一致，避免直接访问 API。若同时运行其他本地实例，可用独立浏览器配置文件隔离同主机 Cookie。
- **首次下载失败**　检查 GitHub Releases、Python 包源和 npm 仓库的网络访问及代理设置，再执行首次命令。Windows 建议将仓库放在较短的本地路径，避免深层依赖超过系统路径限制。
- **启动失败或状态异常**　先看运行目录中的 `postgres.log`、`api.log`、`worker.log` 和 `vite.log`，排除问题后执行重启。密钥缺失时从备份恢复，切勿删除数据库或重新生成主密钥。

## 只改前端，使用模拟数据

推荐 Node.js 24.15+（24.x）和仓库指定的 pnpm 12.3.4。其他兼容版本见 [Studio 清单](apps/studio/package.json)。在支持 Bash 的终端执行：

```bash
pnpm install --frozen-lockfile
pnpm --filter @tao/studio dev:mock
```

打开 <http://127.0.0.1:5180/>。此模式用 MSW 在浏览器内模拟接口，不需要 Docker 或模型。模拟结果不能用于验证权限、数据持久化或真实查询。

## 常用命令

运行 `make` 查看帮助。`make install` 安装前端依赖，`make dev` 调用 Windows 或 macOS 本机启动器，`make dev-studio` 只启动前端。Windows 也可直接运行 `dev.cmd`。后端检查脚本需要 Bash 和 Docker。

`make build` 构建 Docker 镜像，`make build-studio` 仅构建前端。`make up` 自动补齐缺失密钥并构建启动。可用 `make logs S=web` 跟踪单个服务，或用 `make restart S=worker` 重启已有容器。`make clean` 仅清理 Studio 的 dist、Vite 缓存及后端 Ruff 和 pytest 缓存。

## Docker 开发环境（前后端联调）

准备 Docker（含 Compose v2）、Make 和 Python 3。前端由镜像构建，本机无需安装 Node.js。首次执行：

```bash
make up
make ps
```

`migrate` 成功退出、`web` 健康后，创建首个管理员。按提示输入至少 8 位、含字母和数字的非常用密码。

```bash
docker compose -f docker-compose.dev.yml exec web python manage.py create_admin \
  --login-name admin --display-name 管理员
```

打开 <http://localhost:8780/> 登录。已有启用的管理员时命令不会重置密码。自行注册的用户是普通账号。平台库随编排启动，业务数据源和模型需另行配置。源库接入和可选样本见[后端说明](apps/server/README.md)。

- `make secrets` 只补齐缺失的本机密钥。请单独备份 `deploy/secrets/`，勿提交或共享。重新生成的密钥无法解开旧数据。
- `make down` 停止并移除服务，保留数据卷。开发环境没有源码热更新，改动后重新执行 `make up` 构建并启动。

### 用 Vite 热更新前端

保持 Docker 服务运行，按上文安装前端依赖，先停止占用 5180 的模拟服务，再执行：

```bash
pnpm --filter @tao/studio dev
```

访问 <http://127.0.0.1:5180/>，`/api` 默认代理至 `http://127.0.0.1:8780`，可用 `VITE_API_TARGET` 覆盖。若浏览器在本机 HTTP 下拒收 Secure Cookie，仅在本机联调时用 `TAO_COOKIE_SECURE=0 make up` 重建服务，结束后执行 `make up` 恢复默认设置。

## 开发检查

[apps/studio](apps/studio) 使用 Vue 3、TypeScript 和 [共享 UI](packages/ui)。[apps/server](apps/server) 使用 Python 3.13 和 Django，Web 负责请求与查询，Worker 负责对话、文件解析和结构读取。

```bash
pnpm --filter @tao/studio typecheck
pnpm --filter @tao/studio build

# 首次或后端依赖变更后构建开发镜像
make dev-image
make lint-server
make test-studio T=tests/unit/renderer/format.test.ts
make test-server T="tests.test_common tests.test_schema"
```

后端开发脚本挂载当前源码，自动准备独立 PostgreSQL 测试库。按改动范围替换测试模块。接口变化时执行 `make contract`，同步检查并提交生成的 OpenAPI 和 TypeScript 类型。更多资料见[文档索引](docs/README.md)。
