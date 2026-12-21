# Agent Studio

本机单用户 Excel / CSV 查询页设计器（Monorepo + Vue 3 全家桶 + `shadcn-vue` + FastAPI + Docker）。表格数据仅在浏览器 Web Worker 内存中处理，配置保存在项目本地 `config/` 目录。

## 目录结构

- `apps/web`：Vue 3 + TypeScript + Vite + Vue Router + Pinia + Axios + Tailwind CSS v4 + `@lucide/vue` 前端应用与 Web Worker（内置 SheetJS 0.20.3）
- `packages/ui`：基于 `shadcn-vue`（Reka UI + Tailwind CSS v4）的共享基础组件与 Design Tokens
- `apps/api`：Python 3.11 + FastAPI 独立 API 服务
- `e2e`：Playwright Core 浏览器与 CSV 专项 E2E 测试
- `config`：本地配置文件目录（`models.json` 已被 `.gitignore` 与 `.dockerignore` 排除）
- `docs`：产品需求、设计系统、接口契约、架构设计与测试用例文档

## 快速启动

### 方式一：Docker Compose（推荐，生产形态）

需要本机已安装 Docker 与 Docker Compose：

```bash
docker compose up -d --build
```

启动后打开 `http://127.0.0.1:8765/`（`web` 容器由 Nginx 托管前端并反代 `/api/*` 至 `api` 容器，配置目录 `./config` 自动挂载）。停止并清理：

```bash
docker compose down
```

如需容器内热更新开发（Vite `5173` + FastAPI `8765`）：

```bash
make docker-dev
```

### 方式二：本机前后端开发

需要 Python 3.11+ 与 Node.js 20+（`pnpm`）：

```bash
# 1. 创建后端虚拟环境并安装依赖
python3.11 -m venv apps/api/.venv
make install

# 2. 启动后端（端口 8765，支持热重载）
make dev-api

# 3. 另开终端启动前端（端口 5173，自动代理 /api → 8765）
make dev-web
```

打开 `http://127.0.0.1:5173/`。

## 演示

1. 点击「体验示例数据」，或上传首行是唯一、非空列名的 `.xlsx` 或 `.csv` 文件。CSV 使用半角逗号分隔，优先按 UTF-8 解码，失败时尝试 GBK。示例共 126 条，默认每页 20 条，切表会清除设计。
2. 点击快捷指令「选择字段与搜索项」并发送，也可直接输入自然语言指令（如「查询客户名称、销售金额、订单状态、创建日期，客户名称作为模糊搜索项，订单状态作为下拉框，创建日期支持时间范围查询」）。
3. 客户名称输入 `100` 后查询；再点击「蓝白商务风格」并发送，观察金额格式、表头与状态标签。点击「生成统计报表」可切换至指标卡与柱状图视图。
4. 点击「确认」进入正式展示模式，点击「← 返回设计」回到工作台；支持「撤销」与「恢复默认样式」。

未绑定模型且没有默认模型时使用确定性离线规则；完整自然语言理解与业务知识需配置模型。模型请求失败会直接提示原因，不自动回退到离线模式。

## 连接模型

进入 `/models`（「模型管理」），填写可信 OpenAI 兼容服务的 Base URL（含版本路径）与模型 ID，选择认证方式（直接保存 API Key / `OPENAI_API_KEY` / 自定义环境变量 / 无需认证）。测试连接后保存，可勾选默认模型或在 `/agents`（「智能体管理」）中绑定。

密钥以明文写入本地 `config/models.json`，分享项目时请排除此文件；接口与界面均不回显已保存密钥。该服务仅供本机单用户使用。

## 常用开发与测试命令

```bash
# 代码规范与格式检查（Python ruff + 前端 ESLint / Prettier）
make lint

# 格式化代码
make format

# 前端 TypeScript 类型检查与生产构建
make typecheck
make build

# 后端单元测试（apps/api/tests/）
make test-api

# 浏览器 E2E 与 CSV 专项测试（需先启动 8765 服务并安装本机 Chrome，可用 BASE_URL 覆盖地址）
pnpm e2e
pnpm e2e:csv
```
