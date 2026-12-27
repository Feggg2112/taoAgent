# Tao Agent

第五期是后续开发基线。用户可以从数据库、Excel 或 CSV 取数，通过对话探索数据、核对查询结果、编辑看板并发布只读分享。已保存的页面支持在没有模型和 Worker 时重新取数与筛选。

当前处于开发自检后、视觉调优与独立验收前，尚未归档。以下命令均在仓库根目录执行。旧版 `apps/web`、`apps/api`、默认 `docker compose up` 和 `make docker-dev` 保留供历史参考。

## 只改前端，使用模拟数据

推荐 Node.js 24.15+（24.x）和仓库指定的 pnpm 12.3.4。其他兼容版本见 [Studio 清单](apps/studio/package.json)。在支持 Bash 的终端执行：

```bash
pnpm install --frozen-lockfile
pnpm --filter @tao/studio dev:mock
```

打开 <http://127.0.0.1:5180/>。此模式用 MSW 在浏览器内模拟接口，不需要 Docker 或模型。模拟结果不能用于验证权限、数据持久化或真实查询。

## 前后端联调

准备 Docker（含 Compose v2）、Make 和 Python 3。前端由镜像构建，本机无需安装 Node.js。首次执行：

```bash
make tao-secrets
make tao-up
docker compose -f docker-compose.tao.yml ps -a
```

`migrate` 成功退出、`web` 健康后，创建首个管理员。按提示输入至少 8 位、含字母和数字的非常用密码。

```bash
docker compose -f docker-compose.tao.yml exec web python manage.py create_admin \
  --login-name admin --display-name 管理员
```

打开 <http://localhost:8780/> 登录。已有启用的管理员时命令不会重置密码。自行注册的用户是普通账号。平台库随编排启动，业务数据源和模型需另行配置。源库接入和可选样本见[后端说明](apps/server/README.md)。

- `make tao-secrets` 只补齐缺失的本机密钥。请单独备份 `deploy/tao/secrets/`，勿提交或共享。重新生成的密钥无法解开旧数据。
- `make tao-down` 停止并移除服务，保留数据卷。第五期编排没有源码热更新，改动后重新执行 `make tao-up` 构建并启动。

### 用 Vite 热更新前端

保持 Docker 服务运行，按上文安装前端依赖，先停止占用 5180 的模拟服务，再执行：

```bash
pnpm --filter @tao/studio dev
```

访问 <http://127.0.0.1:5180/>，`/api` 默认代理至 `http://127.0.0.1:8780`，可用 `VITE_API_TARGET` 覆盖。若浏览器在本机 HTTP 下拒收 Secure Cookie，仅在本机联调时用 `TAO_COOKIE_SECURE=0 make tao-up` 重建服务，结束后执行 `make tao-up` 恢复默认设置。

## 开发检查

[apps/studio](apps/studio) 使用 Vue 3、TypeScript 和 [共享 UI](packages/ui)。[apps/server](apps/server) 使用 Python 3.13 和 Django，Web 负责请求与查询，Worker 负责对话、文件解析和结构读取。

```bash
pnpm --filter @tao/studio typecheck
pnpm --filter @tao/studio build

# 首次或后端依赖变更后构建开发镜像
docker build -t tao-server-dev --target dev apps/server
make lint-server
make test-server T="tests.test_common tests.test_schema"
```

后端开发脚本挂载当前源码，自动准备独立 PostgreSQL 测试库。按改动范围替换测试模块。接口变化时执行 `make contract`，同步检查并提交生成的 OpenAPI 和 TypeScript 类型。更多资料见[文档索引](docs/README.md)。
