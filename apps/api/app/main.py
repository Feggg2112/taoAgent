"""FastAPI 应用入口，负责安全中间件、多用户平台路由、兼容单用户配置接口与启动引导。"""

import os
from contextlib import asynccontextmanager
from time import monotonic

from fastapi import FastAPI, HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import config_store as store
from . import db, model_client, planner, security
from .routers import admin, auth, datasets, files, platform_agents
from .schemas import Agent, Model, RequestPlan


def _allowed_hosts() -> list[str]:
    """从环境变量 ``ALLOWED_HOSTS`` 解析受信任主机列表，缺省仅放行本地与容器服务名。"""
    raw = os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver,api")
    hosts = [host.strip() for host in raw.split(",") if host.strip()]
    return hosts or ["localhost", "127.0.0.1", "testserver", "api"]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """应用启动时初始化平台表（按需）、引导首位管理员并幂等迁移旧本地 JSON 配置。"""
    if os.getenv("AGENT_STUDIO_AUTO_INIT", "1") != "0":
        db.init_db()
        session = db.get_session_factory()()
        try:
            admin_user = security.bootstrap_admin(session)
            security.migrate_legacy_config(session, admin_user.id if admin_user else None)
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


# 注册多用户平台与数据底座路由（阶段二）
app.include_router(auth.router)
app.include_router(files.router)
app.include_router(datasets.router)
app.include_router(platform_agents.router)
app.include_router(admin.router)


def public(kind: str, item: dict):
    """对模型配置脱敏，移除 ``apiKey`` 明文并替换为布尔标记 ``hasApiKey``。"""
    if kind != "models":
        return item
    data = item.copy()
    data["hasApiKey"] = bool(data.pop("apiKey", None))
    return data


def resolve_key(data: Model, saved_id: str):
    """在保留原有密钥场景下回填已保存的 API Key，并防止更换服务地址时误带旧密钥。"""
    if saved_id and not data.apiKey and not data.keyEnv:
        saved = store.get("models", saved_id)
        saved_url = Model.model_validate({k: v for k, v in saved.items() if k != "id"}).baseUrl
        if str(data.baseUrl) != str(saved_url):
            raise HTTPException(400, "更换服务地址后请重新输入 API Key")
        data.apiKey = saved.get("apiKey", "")
        if not data.apiKey:
            raise HTTPException(400, "请填写 API Key")
    if data.apiKey:
        data.keyEnv = ""
    return data


def register(kind: str, schema):
    """为指定配置集合注册统一的 GET/POST/PUT/DELETE CRUD 路由（保留单用户兼容）。"""
    path = "/api/" + kind

    @app.get(path)
    def listing():
        return [public(kind, item) for item in store.read(kind)]

    @app.post(path)
    def create(data: schema):
        return public(kind, store.save(kind, data))

    @app.put(path + "/{key}")
    def update(key: str, data: schema, keepKey: bool = False):
        with store.lock:
            if kind == "models" and keepKey:
                resolve_key(data, key)
            return public(kind, store.save(kind, data, key))

    @app.delete(path + "/{key}")
    def delete(key: str):
        return store.save(kind, key=key)


register("agents", Agent)
register("models", Model)


@app.get("/api/health")
def health():
    """健康检查端点，供容器编排与反向代理探活。"""
    return {"status": "ok"}


@app.post("/api/models/test")
async def test_connection(data: Model, savedId: str = ""):
    """探测模型服务的连通性与 JSON 输出能力，返回往返耗时（毫秒）。"""
    resolve_key(data, savedId)
    start = monotonic()
    result = await model_client.complete(
        data, [{"role": "user", "content": 'Return only JSON {"ok":true}'}]
    )
    if result.get("ok") is not True:
        raise HTTPException(502, "返回的 JSON 不符合测试约定")
    return {"ms": round((monotonic() - start) * 1000)}


@app.post("/api/plan")
async def plan(data: RequestPlan):
    """根据当前页面配置、字段元数据与自然语言指令生成新的页面规划或澄清问题。"""
    return await planner.plan(data)
