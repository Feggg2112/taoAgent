"""开发调试专用路由。正式 Web 路由不导入本模块。"""

from urllib.parse import urlsplit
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
_FIELDS = ("id", "login_name", "display_name", "role", "is_active")


def _development_request(request: HttpRequest) -> bool:
    """部署开发环境允许同源反代，本机入口只允许直连回环地址。"""
    mode = getattr(settings, "TAO_ENV", "")
    if not getattr(settings, "TAO_DEVTOOLS", False) or mode not in {"local", "development"}:
        return False
    origin = settings.TAO_PUBLIC_URL.rstrip("/")
    url = urlsplit(origin)
    if (
        url.scheme not in {"http", "https"}
        or url.netloc != request.get_host()
        or request.headers.get("Origin", origin) != origin
        or request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
    ):
        return False
    if mode == "development":
        return True
    return (
        url.hostname == "127.0.0.1"
        and request.META.get("REMOTE_ADDR") == "127.0.0.1"
        and not any(
            k.startswith(("HTTP_FORWARDED", "HTTP_X_FORWARDED", "HTTP_X_REAL_IP"))
            for k in request.META
        )
    )


@never_cache
@require_http_methods(["HEAD", "GET", "POST"])
@transaction.atomic
def accounts(request: HttpRequest) -> HttpResponse:
    """开发面板可从匿名会话选择启用账号，业务请求仍按目标身份授权。"""
    if not _development_request(request):
        return HttpResponse(status=404)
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
        detail={"from": uid, "name": locked[target].display_name},
    )
    _start_session(request, locked[target])
    if start and target != start:
        session[_ORIGIN] = start
    return HttpResponse(status=204)


urlpatterns = [
    path("api/local/accounts", accounts),
    *public_routes,
]
