"""本机调试专用路由。正式 Web 路由不导入本模块。"""

import hashlib
import os
import secrets
import time
from pathlib import Path
from uuid import UUID

from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.urls import path
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from tao.accounts.models import UserAccount
from tao.accounts.service import _start_session
from tao.audit.service import record
from tao.common.ids import encode_id, try_decode_id
from tao.urls import urlpatterns as public_routes

_ORIGIN = "local_start"
_COOKIE = "tao_local_browser"
_LIFETIME = 8 * 3600
_FIELDS = ("id", "login_name", "display_name", "role", "is_active")


def _local(request: HttpRequest) -> bool:
    origin = settings.TAO_PUBLIC_URL
    return not (
        request.META.get("REMOTE_ADDR") != "127.0.0.1"
        or origin != f"http://{request.get_host()}"
        or not origin.startswith("http://127.0.0.1:")
        or request.headers.get("Origin", origin) != origin
        or request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
        or any(
            k.startswith(("HTTP_FORWARDED", "HTTP_X_FORWARDED", "HTTP_X_REAL_IP"))
            for k in request.META
        )
    )


def _browser(request: HttpRequest) -> str:
    return request.get_signed_cookie(_COOKIE, default="", max_age=_LIFETIME)


def _code(browser: str) -> str:
    # 面板只展示不可用作 Cookie 的指纹。授权由本机终端独立写入。
    return hashlib.sha256(browser.encode()).hexdigest()[:20]


def _allowed(browser: str) -> bool:
    if not browser:
        return False
    grant = Path(settings.TAO_LOCAL_GRANT)
    try:
        with grant.open("rb") as file:
            age = time.time() - os.fstat(file.fileno()).st_mtime
            return 0 <= age < _LIFETIME and file.read(21) == _code(browser).encode()
    except OSError:
        return False


@never_cache
@require_http_methods(["GET"])
def device(request: HttpRequest) -> HttpResponse:
    """独立于业务登录的浏览器配对，未授权响应不含任何账号信息。"""
    if not _local(request):
        return HttpResponse(status=404)
    existing = _browser(request)
    browser = existing or secrets.token_urlsafe(32)
    response = JsonResponse({"code": _code(browser), "allowed": _allowed(browser)})
    if not existing:
        response.set_signed_cookie(
            _COOKIE,
            browser,
            httponly=True,
            samesite="Strict",
            path="/api/local/",
            max_age=_LIFETIME,
        )
    return response


@never_cache
@require_http_methods(["HEAD", "GET", "POST"])
@transaction.atomic
def accounts(request: HttpRequest) -> HttpResponse:
    """快切能力仅取决于已配对的本机浏览器，业务请求仍按目标身份授权。"""
    if not _local(request):
        return HttpResponse(status=404)
    browser = _browser(request)
    if not _allowed(browser):
        return HttpResponse(status=403)
    session = request.session
    uid = session.get("user_id", "")
    # 有业务会话时锁住旧会话，避免多个标签同时切换。
    if (
        uid
        and not Session.objects.select_for_update()
        .filter(pk=session.session_key, expire_date__gt=timezone.now())
        .first()
    ):
        return HttpResponse(status=403)
    start = session.get(_ORIGIN, uid)
    current = encode_id("user", UUID(uid)) if uid else ""
    target = None
    if request.method == "POST":
        selected = try_decode_id("user", request.POST.get("target", ""))
        if selected is None:
            return HttpResponse(status=400)
        target = str(selected)
        if request.POST.get("current") != current or target == uid:
            return HttpResponse(status=403)

    # 按主键顺序锁定，排除停用账号和陈旧会话，查询不包含密码字段。
    users = UserAccount.objects.only(*_FIELDS, "session_epoch")
    locked = {
        str(u.id): u
        for u in users.select_for_update()
        .filter(id__in=[key for key in (uid, target) if key], is_active=True)
        .order_by("id")
    }
    if uid and (uid not in locked or locked[uid].session_epoch != session.get("session_epoch")):
        return HttpResponse(status=403)
    if request.method == "HEAD":
        return HttpResponse(status=204)
    if target is None:
        return JsonResponse(
            {
                "current": current,
                "start": encode_id("user", UUID(start)) if start else "",
                "users": [
                    {**item, "id": encode_id("user", item["id"])}
                    for item in users.order_by("login_name").values(*_FIELDS)
                ],
            }
        )
    if target not in locked:
        return HttpResponse(status=403)
    record(
        "account.local_switch",
        actor_kind="system",
        target_kind="user",
        target_id=locked[target].id,
        detail={"from": uid, "browser": _code(browser), "name": locked[target].display_name},
    )
    _start_session(request, locked[target])
    if start and target != start:
        session[_ORIGIN] = start
    return HttpResponse(status=204)


urlpatterns = [
    path("api/local/device", device),
    path("api/local/accounts", accounts),
    *public_routes,
]
