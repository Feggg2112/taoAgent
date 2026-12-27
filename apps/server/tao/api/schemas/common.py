"""各功能共用的响应结构。"""

from typing import Any

from ninja import Schema
from pydantic import ConfigDict


class ApiModel(Schema):
    """接口结构基类。请求里出现未知字段时拒绝，避免拼错的字段被悄悄忽略。

    Django Ninja 1.8 校验请求与响应时会通过 DjangoGetter 按属性读取字段，
    因此必须保持 ``from_attributes=True``。
    """

    model_config = ConfigDict(extra="forbid", from_attributes=True)


class Page[T](ApiModel):
    """列表的一页。``next_cursor`` 为空表示没有更多。"""

    items: list[T]
    next_cursor: str | None = None


class TaskRef(ApiModel):
    """已受理的后台任务。"""

    task_id: str


class Problem(ApiModel):
    """错误响应，``application/problem+json``。``code`` 见接口契约的错误代码表。"""

    type: str
    title: str
    status: int
    code: str
    detail: str
    retryable: bool
    request_id: str | None = None
    details: dict[str, Any] = {}


class Ok(ApiModel):
    """没有其他内容可返回的成功响应。"""

    ok: bool = True
