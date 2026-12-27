"""导出三类定义的 JSON Schema，前端用 Ajv 做即时检查，与服务端是同一份规则。

只有结构能写进 JSON Schema。编号是否存在、类型是否相配等由 ``check`` 检查，服务端每次写入都会再查一遍。
"""

from typing import Any, Literal

from tao.definitions.analysis import Analysis
from tao.definitions.base import Strict
from tao.definitions.interaction import Interaction
from tao.definitions.page import PageDoc

DocumentKind = Literal["analysis", "page", "interaction"]

MODELS: dict[DocumentKind, type[Strict]] = {
    "analysis": Analysis,
    "page": PageDoc,
    "interaction": Interaction,
}


def _plain(node: Any) -> Any:
    """去掉 ``discriminator``：它是 OpenAPI 的写法，Ajv 在严格模式下会拒绝编译。

    只在它与 ``oneOf`` 同级时才是关键字，避免误删同名的业务字段。
    """
    if isinstance(node, dict):
        return {
            k: _plain(v) for k, v in node.items() if not (k == "discriminator" and "oneOf" in node)
        }
    return [_plain(v) for v in node] if isinstance(node, list) else node


def json_schema(kind: DocumentKind) -> dict[str, Any]:
    """某一类定义的 JSON Schema，草案 2020-12，可以直接交给 ``ajv/dist/2020`` 编译。"""
    schema = _plain(MODELS[kind].model_json_schema(by_alias=True, mode="validation"))
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}
