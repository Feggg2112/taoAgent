"""把业务错误转成 RFC 9457 响应。未知异常只返回通用说明，细节只进服务端日志。"""

import json
import logging

from django.http import Http404, HttpRequest, HttpResponse
from ninja import NinjaAPI
from ninja.errors import HttpError
from ninja.errors import ValidationError as NinjaValidationError

from tao.common.context import request_id
from tao.common.errors import Problem

log = logging.getLogger("tao.api")


def problem_response(problem: Problem) -> HttpResponse:
    """生成 ``application/problem+json`` 响应。"""
    body = {
        "type": "about:blank",
        "title": problem.title,
        "status": problem.status,
        "code": problem.code,
        "detail": problem.detail,
        "retryable": problem.retryable,
        "request_id": request_id.get(),
        "details": problem.details,
    }
    response = HttpResponse(
        json.dumps(body, ensure_ascii=False, default=str),
        status=problem.status,
        content_type="application/problem+json",
    )
    response["Cache-Control"] = "no-store"
    if problem.retry_after is not None:
        response["Retry-After"] = str(problem.retry_after)
    return response


def install(api: NinjaAPI) -> None:
    """登记异常处理。"""

    @api.exception_handler(Problem)
    def on_problem(request: HttpRequest, exc: Problem) -> HttpResponse:
        return problem_response(exc)

    @api.exception_handler(NinjaValidationError)
    def on_invalid(request: HttpRequest, exc: NinjaValidationError) -> HttpResponse:
        # 只返回位置和原因，不回显提交的值，正文里可能有密码
        errors = [
            {
                "field": ".".join(str(x) for x in e["loc"][1:]),
                "message": e["msg"],
                "rule": e["type"],
            }
            for e in exc.errors
        ]
        return problem_response(Problem("VALIDATION_FAILED", details={"errors": errors}))

    @api.exception_handler(Http404)
    def on_missing(request: HttpRequest, exc: Http404) -> HttpResponse:
        return problem_response(Problem("NOT_FOUND"))

    @api.exception_handler(HttpError)
    def on_http(request: HttpRequest, exc: HttpError) -> HttpResponse:
        code = {401: "UNAUTHENTICATED", 403: "FORBIDDEN", 404: "NOT_FOUND"}.get(
            exc.status_code, "VALIDATION_FAILED"
        )
        return problem_response(Problem(code))

    @api.exception_handler(Exception)
    def on_unknown(request: HttpRequest, exc: Exception) -> HttpResponse:
        log.error("unhandled", exc_info=exc)
        return problem_response(Problem("INTERNAL"))
