# Tao Agent 第五期后端

Python 3.13 + Django 6.1。一份代码、两个进程：Web 处理页面请求和真实取数，Worker 处理对话、文件解析和结构读取。设计见[架构设计](../../docs/milestones/05-tao-agent/架构设计.md)，写法见[工程约定](../../docs/milestones/05-tao-agent/develop/工程约定.md)。

## 启动

在仓库根目录执行。需要 Docker、Compose v2 和 Python 3，样本库见 [tools/sales](../../tools/sales/README.md)。

首次生成本机密钥，已存在的不覆盖：

```bash
python3 deploy/tao/init_secrets.py
```

构建并启动全部服务，入口 <http://localhost:8780>：

```bash
docker compose -f docker-compose.tao.yml up -d --build
```

首次启动后按[项目 README](../../README.md#前后端联调) 创建管理员。应用容器不挂载源码，修改后重新构建。

样本数据截至 2026-12-26。日期过了之后，用 `TAO_BUSINESS_NOW` 固定“本月”：

```bash
TAO_BUSINESS_NOW=2026-12-26T12:00:00 docker compose -f docker-compose.tao.yml up -d
```

停掉 Worker，已保存的页面仍能重新取数、筛选和下钻：

```bash
docker compose -f docker-compose.tao.yml stop worker
```

| 服务 | 作用 | 网络 |
| --- | --- | --- |
| `proxy` | 静态文件和反向代理，唯一对外端口 8780 | 入口、内部 |
| `web` | 接口、取数、核对、事件流。镜像里没有模型 SDK | 只在内部，访问不到外网 |
| `worker` | 对话、解析、结构读取 | 内部、外网 |
| `source-gateway` | 按名单转发到源库 | 内部、外网 |
| `db` | 平台库 PostgreSQL 18 | 只在内部 |
| `migrate` | 一次性：迁移并设置应用账号密码 | 只在内部 |

平台里登记源库时，主机填 `source-gateway`，端口与源库相同。新增源库要先在 [source-gateway.conf](../../deploy/tao/source-gateway.conf) 加一项。

`deploy/tao/secrets/` 不进代码库。主密钥丢失后，已保存的源库密码、模型密钥和分享链接都解不开，要与数据库备份分开保管。

## 检查

首次先构建开发镜像：

```bash
docker build -t tao-server-dev --target dev apps/server
```

```bash
apps/server/bin/dev python manage.py test tests.test_common tests.test_schema
```

`bin/dev` 自动准备 PostgreSQL 18 测试库，每次使用独立的库名，同时最多运行 4 个容器，其余排队，避免挤占样本库的内存。

四库逐区对账，任何一区的订单数或订单号校验和不同，都会逐行列出并以退出码 1 结束：

```bash
apps/server/bin/dev python manage.py reconcile_sources --mode probe
```

`probe` 是候选驱动直连，只说明驱动和样本一致。`app` 经过平台的来源、目录、计划编译和核对，才是应用实测。两者分开报告。
