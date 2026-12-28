.DEFAULT_GOAL := help
COMPOSE := docker compose -f docker-compose.dev.yml
SERVER := bash apps/server/bin/dev
STUDIO := pnpm --filter @tao/studio
ifeq ($(OS),Windows_NT)
PYTHON ?= py -3
LOCAL := cmd.exe /c dev.cmd
else
PYTHON ?= python3
LOCAL := ./dev
endif

.PHONY: help install dev dev-studio secrets up down restart logs ps build build-studio dev-image \
        lint lint-server format typecheck test-server test-studio contract clean

help:
	@echo Tao Agent
	@echo   install / dev / dev-studio    安装前端依赖 / 本机启动 / 仅启动前端
	@echo   secrets / up / down          补齐密钥 / 构建并启动 / 停止并保留数据卷
	@echo   build / restart / logs / ps  构建镜像 / 重启 / 跟踪日志 / 查看状态，可选 S=web
	@echo   build-studio / dev-image     构建前端 / 构建后端检查镜像
	@echo   lint / lint-server / format  前后端检查 / 后端检查 / 前后端格式化
	@echo   typecheck / contract         前端类型检查 / 同步接口契约
	@echo   test-server T=tests.test_common
	@echo   test-studio T=tests/unit/renderer/format.test.ts
	@echo   clean                        清理构建产物和工具缓存，保留数据与密钥

install:
	pnpm install --frozen-lockfile

dev:
	$(LOCAL) start

dev-studio:
	pnpm dev:studio

secrets:
	$(PYTHON) deploy/init_secrets.py

up: secrets
	$(COMPOSE) up -d --build $(S)

down:
	$(COMPOSE) down

restart:
	$(COMPOSE) restart $(S)

logs:
	$(COMPOSE) logs --tail=100 -f $(S)

ps:
	$(COMPOSE) ps -a $(S)

build:
	$(COMPOSE) build $(S)

build-studio:
	pnpm build

dev-image:
	docker build -t tao-server-dev --target dev apps/server

lint: lint-server
	pnpm lint

lint-server:
	$(SERVER) sh -c "ruff check . && ruff format --check . && lint-imports && python manage.py export_contract --check"

format:
	$(SERVER) ruff format .
	pnpm format

typecheck:
	pnpm typecheck

test-server:
	$(if $(strip $(T)),,$(error 请指定 T=tests.test_common 等测试模块，全部后端测试用 T=tests))
	$(SERVER) python manage.py test $(T)

test-studio:
	$(if $(strip $(T)),,$(error 请指定 T=tests/unit/renderer/format.test.ts 等路径，全部前端单测用 T=tests/unit))
	$(STUDIO) test -- $(T)

contract:
	$(SERVER) python manage.py export_contract
	$(STUDIO) contract:types

clean:
	node tools/clean.mjs
