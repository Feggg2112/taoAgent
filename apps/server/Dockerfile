# syntax=docker/dockerfile:1
# 一份代码、两个运行镜像：web 只装公共依赖，worker 另装模型 SDK 与文件解析。
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS base
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# mssql-python 自带驱动，但 Linux 上仍要系统的 Kerberos 与 OpenSSL 动态库
RUN apt-get update \
    && apt-get install -y --no-install-recommends libkrb5-3 libgssapi-krb5-2 libltdl7 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv/server
COPY pyproject.toml uv.lock ./

# 开发与单元测试用，源码由宿主机挂载
FROM base AS dev
RUN uv sync --frozen --no-default-groups --group worker --group dev
ENV DJANGO_SETTINGS_MODULE=tao.settings.test
CMD ["bash"]

# 导入方向检查。两个运行镜像都依赖它的产物，违规导入会让构建失败，而不是等到上线后才发现
FROM dev AS check
COPY --exclude=tao/local_urls.py --exclude=tao/settings/local.py . .
RUN lint-imports > /tmp/import-check.txt || (cat /tmp/import-check.txt && exit 1)

FROM base AS web
RUN uv sync --frozen --no-default-groups
COPY --from=check /tmp/import-check.txt /opt/import-check.txt
COPY --exclude=tao/local_urls.py --exclude=tao/settings/local.py . .
# agent 包只随 Worker 发布，Web 镜像里没有它，也没有任何模型 SDK
RUN rm -rf tao/agent && useradd --uid 10001 --create-home tao \
    && mkdir -p /data/staging /data/files && chown -R tao /data
USER tao
ENV DJANGO_SETTINGS_MODULE=tao.settings.web
EXPOSE 8000
CMD ["uvicorn", "tao.asgi:application", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]

# 只有开发目标包含免密快切入口，正式 web 和 worker 均不复制。
FROM web AS web-dev
COPY tao/local_urls.py ./tao/
COPY tao/settings/local.py ./tao/settings/
ENV DJANGO_SETTINGS_MODULE=tao.settings.local TAO_ENV=development

FROM base AS worker
RUN uv sync --frozen --no-default-groups --group worker
COPY --from=check /tmp/import-check.txt /opt/import-check.txt
COPY --exclude=tao/local_urls.py --exclude=tao/settings/local.py . .
RUN useradd --uid 10001 --create-home tao \
    && mkdir -p /data/staging /data/files && chown -R tao /data
USER tao
ENV DJANGO_SETTINGS_MODULE=tao.settings.worker
CMD ["python", "-m", "tao.worker"]
