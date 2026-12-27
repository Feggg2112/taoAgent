API_DIR := apps/api
PYTHON ?= $(if $(wildcard $(API_DIR)/.venv/bin/python),.venv/bin/python,python3)

SERVER := apps/server/bin/dev
TAO := docker compose -f docker-compose.tao.yml

.PHONY: install install-api install-web dev-api dev-web build lint lint-api lint-web format typecheck test-api e2e e2e-csv docker-build docker-up docker-dev docker-down \
	lint-server test-server contract tao-secrets tao-up tao-down

install: install-api install-web

install-api:
	cd $(API_DIR) && $(PYTHON) -m pip install -e ".[dev]"

install-web:
	pnpm install

dev-api:
	cd $(API_DIR) && $(PYTHON) -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload

dev-web:
	pnpm dev:web

build:
	pnpm build

lint-api:
	cd $(API_DIR) && $(PYTHON) -m ruff check app tests && $(PYTHON) -m ruff format --check app tests

lint-web:
	pnpm lint && pnpm format:check

lint: lint-api lint-web lint-server

format:
	cd $(API_DIR) && $(PYTHON) -m ruff format app tests
	pnpm format

typecheck:
	pnpm typecheck

test-api:
	cd $(API_DIR) && $(PYTHON) -m unittest discover -s tests -v

e2e:
	pnpm e2e

e2e-csv:
	pnpm e2e:csv

docker-build:
	docker compose build

docker-up:
	docker compose up -d --build

docker-dev:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build

docker-down:
	docker compose down

# ---- 第五期 Tao Agent ----
lint-server:
	$(SERVER) sh -c 'ruff check . && ruff format --check . && lint-imports && python manage.py export_contract --check'

# 只跑受影响的模块：make test-server T="tests.test_common tests.test_schema"
test-server:
	$(SERVER) python manage.py test $(T)

contract:
	$(SERVER) python manage.py export_contract
	pnpm --filter @tao/studio contract:types

tao-secrets:
	python3 deploy/tao/init_secrets.py

tao-up:
	$(TAO) up -d --build

tao-down:
	$(TAO) down
