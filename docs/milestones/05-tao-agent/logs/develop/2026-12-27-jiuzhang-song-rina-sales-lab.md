# 本机销售样本环境

- 角色：开发
- 人员：Rina
- 模块：tools/sales
- 里程碑：05-tao-agent
- 跳过 产品 / 设计：Jove 已指定独立环境范围，无界面变更。

## 2026-12-27 17:04 双库环境交付

- 分支：feature/rina
- 状态：已完成｜双库运行，verify.py 退出 0｜无环境阻塞｜Jove 与测试人员可直接使用样本

### 过程

检查已有容器、卷与端口，独立 Compose 启动并生成固定样本。MySQL 灌入完成后建用户时百分号参数转义报错，修复后仅补建账号，未重灌或清理。未触及平台库。

### 改动文件

tools/sales 下 compose.yaml、keys.py、lab.py、verify.py、checks.sql、README.md 和本日志。四个本地凭据文件权限 0600，已确认 Git 忽略。

### 检查结果

Ruff 检查通过。无应用改动，未执行应用构建、类型检查、全项目 lint 或正式测试。无提交推送。

### 自检结果

两库回环只读连接通过，拒绝零行 UPDATE。17 表计数及业务题一致，各 141010 单、494080 行，净额 11359881756 分，金额、履约、退款及库存来源检查异常数均为零，最低库存零。详见 tools/sales/README.md。未做逐行比对、应用联调或异机重建。

## 2026-12-27 20:21 SQL Server 与 Doris 样本准备

- 分支：feature/rina
- 状态：进行中｜原有双库和新增 SQL Server 对账成功｜Doris 镜像下载中｜Rina 继续完成同组部署和验证

### 过程

Jove 指定增加 SQL Server 2022、Doris 3.x 验收环境，跳过产品、设计，无界面或平台业务改动。利用原样本生成器与业务题。按后续要求将临时分组中的 SQL Server 挂回已有 tao05sales 项目，原卷由本地 .env 映射引用，原有 MySQL、PostgreSQL 容器不重建，临时项目已卸下。新建独立 Python 虚拟环境，不更改平台依赖。

### 改动文件

tools/sales 下 compose.yaml、extra.py、extra_keys.py、recheck.py、verify.py、README.md 与本日志。本机凭据和映射文件均已核实由 Git 忽略。

### 检查结果

Python 脚本 Ruff 校验、格式及 Compose 配置校验通过。未执行应用级构建、单测或 E2E，未提交和推送。

### 自检结果

SQL Server 2022 Developer 16.0.4335.5 实测 17 表、12 项结果及权限拒写，重启和原卷迁组后再测均通过。MySQL 和 PostgreSQL 对照同一基准通过。Doris 临时 TSV 行列数与固定基准相符，尚未完成实际导入。

## 2026-12-27 20:54 四库同组与重启复测

- 分支：feature/rina
- 状态：已完成｜tao05sales 显示 running(5)，四库共同核对退出 0｜无样本环境阻塞｜Jove 和测试人员可直接试用

### 过程

延续前一节开发任务。Docker Hub 的 Doris BE 常规拉取较慢，分段获取同一官方 ARM64 镜像并校验清单和全部分层摘要，载入后清理临时归档。FE 默认初始堆超过本机 Docker 总内存，降低初始堆并限制节点资源。导入 17 张表并配置管理密码与只读账号。重启时 BE 文件缓存触发内存保护，容器预算从 2.5 GiB 调至 4 GiB，已注册 BE 直接使用持久化信息启动，避免重新依赖空密码。

### 改动文件

tools/sales/compose.yaml、extra.py、README.md、recheck.py 和本日志。仅调整样本环境，不修改平台和产品文档。

### 检查结果

本地卷映射和全新机器默认 Compose 配置检查通过。新增凭据均为 0600 且 Git 忽略。四份变动 Python 脚本 Ruff 和格式检查通过。未跑应用构建、正式测试或 E2E，未提交推送。

### 自检结果

单独复测 Doris、重启 Doris 再测、最后一键核对四库全部通过。每库 17 表、141010 单、494080 行明细，12 组核对与固定答案一致，净实收 11359881756 分。MySQL、PostgreSQL、SQL Server 拒绝空 UPDATE，Doris 拒绝空 INSERT。原有两个容器未重建或重启。仅验证本机样本可用性，未做全量逐行哈希、跨机器重建、压测或应用层联调。

## 2026-12-28 06:54 独立 Excel 测试样本

Rina · feature/rina · 开发。按 Jove 指定原样复制样本，无需求或界面变更，跳过产品与设计。在 tools/sales/ 增加零售订单_5万笔.xlsx，更新同目录 README.md。cmp 与 SHA-256 一致，Git 未忽略。只读核对 2024–2025 年、16 列、50,000 个唯一订单、净销售额 28,108,088.64 元。已完成｜样本可供团队使用｜未执行应用导入｜后续由测试按需验证。

2026-12-28 06:55 Rina · feature/rina · 已将样本改名为 tools/sales/retail_orders_50000.xlsx，同步相邻 README.md，核对 SHA-256 一致，现行引用无遗漏。
