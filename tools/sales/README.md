# 第五期本机销售样本

四库共用原有 Docker Compose 项目 `tao05sales`，由[同一份配置](compose.yaml)管理。Doris 有 FE 和 BE 两个容器，共 5 个服务。所有对外端口仅监听宿主机回环地址，不接入平台数据库。四库统一使用库名 `sales_lab` 和只读账号 `analyst`。

| 数据库 | 回环地址 | 只读密码文件（相对本目录） | 本机现有卷 |
| --- | --- | --- | --- |
| MySQL 8.4 | 127.0.0.1:23306 | .env.my_reader | tao05sales_mydata |
| PostgreSQL 16，public | 127.0.0.1:25432 | .env.pg_reader | tao05sales_pgdata |
| SQL Server 2022，dbo | 127.0.0.1:21433 | .env.ms_reader | tao05salesextra_msdata |
| Doris 3.0.8，MySQL 协议 | 127.0.0.1:29030 | .env.doris_reader | tao05sales_femeta、tao05sales_bedata |

每个密码文件只存对应密码。管理凭据 `.env.my`、`.env.pg`、`.env.ms`、`.env.doris` 仅供初始化。妥善保管本机 8 份凭据，勿提交、截图或传给模型。重新生成不能修改卷中密码。SQL Server 沿用迁组前的卷，卷名带 extra 仅代表历史来源。本机 `.env` 通过 `SALES_MS_VOLUME=tao05salesextra_msdata` 和 `SALES_MS_EXTERNAL=true` 指向原卷，请勿删除此映射。全新机器无需创建此映射，新卷默认为 `tao05sales_msdata`。

## 已初始化服务一键复测

在仓库根目录执行以下命令。启动检查只针对已经初始化的容器，首次搭建按后面的步骤操作。仅需只读连接时直接用上表中的连接信息。

```sh
# 启动并等待四库就绪，核对 17 表、12 组业务题与只读权限
tools/sales/.venv/bin/python tools/sales/recheck.py
# 仅重启新增两库并复测
tools/sales/.venv/bin/python tools/sales/recheck.py --restart ms doris
# 不启动、不重启，仅对正在运行的库做核对，可按需选择
tools/sales/.venv/bin/python tools/sales/verify.py pg my ms doris
```

在 `tools/sales` 目录执行 `docker compose ps` 查看，`docker compose stop` 暂停，`docker compose start` 启动，`docker compose restart` 重启。不要删除卷。若只复测原有双库，可继续用 `../../apps/api/.venv/bin/python verify.py`。

## 首次搭建（仅全新空环境）

SQL Server 2022 使用 Developer 版，仅供开发测试，启动配置包含接受其许可。镜像为 linux/amd64，ARM 主机需要支持 x86 模拟。Doris 使用 [Apache Doris 3.x 快速部署](https://doris.apache.org/docs/3.x/gettingStarted/quick-start/) 的单 FE、单 BE 模式，专用网段 172.30.95.0/24，单副本，仅供本机验收。

从本目录操作。确认上述回环端口、Doris 本地 Stream Load 端口 28040、网段及卷未被占用。Python 3.11 和 Docker Compose 为前提。若仅准备原来两库，首次启动可限定服务 `docker compose up -d mysql pg`，只运行对应初始化脚本。MySQL 的自签 TLS 未校验主机名，仅限本机。

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install 'psycopg[binary]==3.3.11' 'pymysql==1.2.4' 'pymssql==2.5.0'
.venv/bin/python keys.py
.venv/bin/python extra_keys.py
docker compose config -q
docker compose up -d
docker compose ps
# 仅在新卷且服务就绪后各执行一次
.venv/bin/python lab.py pg
.venv/bin/python lab.py my
.venv/bin/python extra.py ms
.venv/bin/python extra.py doris
.venv/bin/python verify.py pg my ms doris
```

[初始化工具](extra.py) 复用 [lab.py](lab.py) 的 17 张表和种子 505，不复制原有数据库。SQL Server 使用批量复制，金额按 BIGINT、中文按 NVARCHAR 保存。Doris 用临时 TSV 逐表执行 Stream Load，拒绝过滤错误行，不创建物理外键，可验证缺少显式关系的场景。两个库都在成功导入后开放只读用户。创建数据库时遇到同名库会失败，导入中断后先核查部分数据，不可盲目重灌。

[核对工具](verify.py) 对每个引擎逐项校验 17 张表行数、[12 组查询](checks.sql)的固定答案及零行写入拒绝。Doris 以空 INSERT 验证权限，避免把表模型不支持 UPDATE 误判为拒写。读取月份时替换为对应方言。核对不覆盖逐行哈希、应用接入或并发。

## 业务口径

纯合成，人民币整数分，时间均为北京时间无时区值。截至 2026-12-26 日终，订单从 2024-01-01 起连续 1085 天，周末、618 和双十一加权，年际增长。静态样本不会跟随系统日期滚动。采购在首单前一周开始。

- 区域 → 城市 → 门店共 4 / 12 / 48，客户 24,000 人。客户所在城市与获客渠道独立于成交门店、订单渠道。商品按部门、品类、商品、SKU 展开，12 个品类、96 款、288 个 SKU。
- 141,010 单、494,080 行。行原价按数量乘单价，整单优惠按行原价占比分摊，向下取整，最后一行补尾差。取消单仍保留报价。11,416 单取消，129,560 单完成，9 单已付待发，25 单部分发货。完成表示履约完成，售后另计。
- 171,164 笔支付尝试，只计 success。25,903 单分次支付，43,229 单拆包。172,814 个包裹、453,967 条包裹明细。部分履约仅发第一行。退款关联订单行与末笔支付，14,690 笔涉及 11,755 单，其中 2,935 单多次、4,643 单跨月。含退一件入库和仅补偿，未模拟完整退货审批。
- 16 家供应商、4 个区域仓、5,134 次采购到货、461,988 笔库存流水。stock_moves 按仓和 SKU 累加 qty_delta。source_id 只做逻辑关联，receipt、dispatch、return 分别指向 purchases、shipment_items、refunds 主键。其他声明外键见 [lab.py](lab.py) 中的 @ 标记。补货按需求提前一天，未模拟在途采购。
- 边界订单 1 含一分钱额外优惠、双支付、双包裹和跨月两笔退款，订单 2 取消。先按订单分别汇总各事实表再联接，不能用金额去重代替按主键归并。

## 四库共用业务题

[checks.sql](checks.sql) 可逐条运行，返回金额单位为分。下表折算为元。

|问题|答案|
|---|---|
|全期多少订单付款，扣退款后实收多少？|129,594 单，支付 114,519,485.50，退款 920,667.94，净额 113,598,817.56|
|2024 年 2 月按资金发生月计算，前月订单影响多大？|支付 2,248,103.92，退款 18,429.36，其中前月支付对应退款 7,547.85，净额 2,229,674.56|
|2026 年 11 月 1 至 11 日华东 → 上海 → 上海中心店的成功支付？|85 单，71,207.22，未扣退款|
|订单 1 将行、支付、包裹、退款直接联接后怎样？|错误结果 8 行合计 4,274.36，正确为 1,068.59|

核对包含表行数、金额和状态约束、退款归属及时间、库存来源数量与最低余额、只读更新拒绝。按结果集对照，未逐行比较全库。

## Excel 导入测试

[retail_orders_50000.xlsx](retail_orders_50000.xlsx) 是独立的模拟数据，可直接上传测试，无需启动四库。工作表「零售订单」覆盖 2024–2025 年，共 16 列、50,000 行数据，订单号唯一，净销售额合计 28,108,088.64 元。
