"""请求编号、访问日志与 CSRF。"""

import logging
import time
from inspect import iscoroutinefunction, markcoroutinefunction

from django.http import HttpRequest, HttpResponse
from django.middleware.csrf import CsrfViewMiddleware

from tao.common.context import new_request_id, request_id

log = logging.getLogger("tao.request")


class RequestLogMiddleware:
    """分配请求编号并记一行访问日志。

    只记方法、路径、状态和耗时。查询串里可能有检索词，正文里可能有密码和链接密钥，都不记。
    """

    async_capable = True
    sync_capable = False

    def __init__(self, get_response) -> None:
        self.get_response = get_response
        if iscoroutinefunction(get_response):
            markcoroutinefunction(self)

    async def __call__(self, request: HttpRequest) -> HttpResponse:
        rid = new_request_id()
        token = request_id.set(rid)
        started = time.monotonic()
        try:
            response = await self.get_response(request)
            response["X-Request-Id"] = rid
            if request.path != "/healthz":
                log.info(
                    "request",
                    extra={
                        "method": request.method,
                        "path": request.path,
                        "status": response.status_code,
                        "ms": round((time.monotonic() - started) * 1000),
                    },
                )
            return response
        finally:
            request_id.reset(token)


class CsrfMiddleware(CsrfViewMiddleware):
    """所有写请求都要带 ``X-CSRF-Token``，失败时返回统一的错误格式。

    Ninja 的视图默认豁免 CSRF，这里不理会豁免标记，避免新增接口时漏掉。
    """

    def process_view(self, request, callback, callback_args, callback_kwargs):
        def checked(*args, **kwargs):
            return None

        return super().process_view(request, checked, callback_args, callback_kwargs)

    def _reject(self, request, reason):
        from tao.api.errors import problem_response
        from tao.common.errors import Problem

        return problem_response(Problem("FORBIDDEN", "页面已过期，请刷新后重试"))
