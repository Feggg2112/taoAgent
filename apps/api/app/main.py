"""FastAPI 应用入口，负责安全中间件、多用户 AI 看板平台路由与启动引导。"""

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import db, security
from .routers import (
    admin,
    auth,
    conversations,
    dashboards,
    datasets,
    files,
    platform_agents,
    shares,
)


def _allowed_hosts() -> list[str]:
    """从环境变量 ``ALLOWED_HOSTS`` 解析受信任主机列表，缺省仅放行本地与容器服务名。"""
    raw = os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver,api")
    hosts = [host.strip() for host in raw.split(",") if host.strip()]
    return hosts or ["localhost", "127.0.0.1", "testserver", "api"]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """应用启动时初始化平台数据库表、引导首位管理员与默认内置智能体。"""
    if os.getenv("AGENT_STUDIO_AUTO_INIT", "1") != "0":
        db.init_db()
        session = db.get_session_factory()()
        try:
            security.bootstrap_admin(session)
            security.ensure_default_builtin_agent(session)
        finally:
            session.close()
    yield


app = FastAPI(title="Agent Studio API", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=_allowed_hosts())


@app.middleware("http")
async def local_security_headers(request, call_next):
    """为所有响应注入禁缓存与本地 CSP 安全头，防止配置泄露或被外部页面嵌套。"""
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; "
        "frame-ancestors 'none'; img-src 'self' data:"
    )
    return response


# 注册多用户 AI 看板平台路由
app.include_router(auth.router)
app.include_router(files.router)
app.include_router(datasets.router)
app.include_router(platform_agents.router)
app.include_router(admin.router)
app.include_router(dashboards.router)
app.include_router(conversations.router)
app.include_router(shares.router)


@app.get("/api/health")
def health():
    """健康检查端点，供容器编排与反向代理探活。"""
    return {"status": "ok"}
