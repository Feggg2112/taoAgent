"""接口总入口。每个功能一个路由文件，在这里登记前缀。"""

from importlib import import_module
from importlib.util import find_spec

from ninja import NinjaAPI

from tao.api.errors import install

api = NinjaAPI(
    title="Tao Agent",
    version="1.0",
    description="第五期接口。约定见 docs/milestones/05-tao-agent/接口契约.md",
    urls_namespace="tao",
    docs_url=None,
    openapi_url="/openapi.json",
)
install(api)

#: 路由文件，文件内用完整路径声明，前缀统一为空
ROUTES = (
    "system", "accounts", "sources", "catalog", "models", "conversations",
    "query", "boards", "sharing", "handover",
)  # fmt: skip

for _name in ROUTES:
    if find_spec(f"tao.api.routes.{_name}"):
        api.add_router("", import_module(f"tao.api.routes.{_name}").router)
