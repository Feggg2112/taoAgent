"""当前请求或任务的编号，贯穿日志、错误响应和执行记录。"""

import secrets
from contextvars import ContextVar

request_id: ContextVar[str | None] = ContextVar("tao_request_id", default=None)


def new_request_id() -> str:
    """生成请求编号。只用于排查，不作任何判断依据。"""
    return f"req_{secrets.token_hex(8)}"
