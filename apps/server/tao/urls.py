"""路由入口。全部接口在 /api/v1 下，健康检查单独放在 /healthz。"""

from django.http import HttpRequest, HttpResponse
from django.urls import path

from tao.api.app import api


def healthz(request: HttpRequest) -> HttpResponse:
    """进程存活检查，不访问数据库。"""
    return HttpResponse("ok", content_type="text/plain")


urlpatterns = [path("healthz", healthz), path("api/v1/", api.urls)]
