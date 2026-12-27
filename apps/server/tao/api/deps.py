"""路由公用的取值函数：身份、修订号、幂等键和网络地址。"""

import re
from uuid import UUID

from django.http import HttpRequest, HttpResponse

from tao.accounts.service import CurrentUser, current_user
from tao.common.access import AccessContext
from tao.common.context import request_id
from tao.common.errors import Problem


def user_auth(request: HttpRequest) -> CurrentUser:
    """已登录的用户，用作路由的 ``auth``。之后从 ``request.auth`` 取。"""
    user = current_user(request)
    if user is None:
        raise Problem("UNAUTHENTICATED")
    return user


def admin_auth(request: HttpRequest) -> CurrentUser:
    """管理员。业务人员调用管理接口返回 403。"""
    user = user_auth(request)
    if not user.is_admin:
        raise Problem("FORBIDDEN")
    return user


def client_addr(request: HttpRequest) -> str:
    """调用方的网络地址。只取代理写入的值，不信任浏览器自带的请求头。"""
    return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR") or "unknown"


def if_match(request: HttpRequest) -> int:
    """读取 ``If-Match`` 里的数字修订号，没带返回 428。"""
    raw = request.headers.get("If-Match")
    if raw is None:
        raise Problem("PRECONDITION_REQUIRED")
    found = re.fullmatch(r'(?:W/)?"?(\d{1,18})"?', raw.strip())
    if not found:
        raise Problem("REVISION_CONFLICT", "修订号不正确，请重新加载")
    return int(found[1])


def if_match_tag(request: HttpRequest) -> str:
    """读取 ``If-Match`` 里的非数字标记（如资产交接预览摘要），没带返回 428。"""
    raw = request.headers.get("If-Match")
    if raw is None:
        raise Problem("PRECONDITION_REQUIRED")
    found = re.fullmatch(r'(?:W/)?"?([A-Za-z0-9:_-]{1,128})"?', raw.strip())
    if not found:
        raise Problem("REVISION_CONFLICT", "版本标记不正确，请重新加载")
    return found[1]


def set_etag(response: HttpResponse, revision: int | str) -> None:
    """写入修订号。"""
    response["ETag"] = f'"{revision}"'


def idempotency_key(request: HttpRequest) -> str:
    """读取 ``Idempotency-Key``，保存版本、分享、上传、建来源和交接都必须带。"""
    key = (request.headers.get("Idempotency-Key") or "").strip()
    if not 8 <= len(key) <= 128:
        raise Problem("VALIDATION_FAILED", "缺少 Idempotency-Key")
    return key


def user_context(
    user: CurrentUser, *, board_id: UUID, version_id: UUID | None = None
) -> AccessContext:
    """登录用户取数时的访问上下文。"""
    return AccessContext(
        actor="user",
        process="web",
        user_id=user.id,
        session_epoch=user.session_epoch,
        board_id=board_id,
        version_id=version_id,
        request_id=request_id.get(),
    )
