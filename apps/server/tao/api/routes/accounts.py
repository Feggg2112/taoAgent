"""注册、登录会话、用户管理和治理审计，对应《01 账号与权限》。

来源的授权与开放范围在 catalog 的路由里。
"""

from typing import Any, Literal

from django.http import HttpRequest, HttpResponse
from ninja import Query, Router

from tao.accounts import service, users
from tao.accounts.service import CurrentUser
from tao.accounts.users import UserSummary
from tao.api.deps import admin_auth, client_addr
from tao.api.schemas.accounts import (
    AccountRegister,
    AdminUserCreate,
    AdminUserItem,
    AdminUserUpdate,
    AuditLogItem,
    SessionCreated,
    SessionCurrent,
    SessionLogin,
)
from tao.api.schemas.common import Ok, Page, Problem
from tao.audit import service as audit
from tao.common.ids import PREFIXES, decode_id, encode_id

router = Router(tags=["accounts"])


def _session_body(request: HttpRequest, response: HttpResponse, user: CurrentUser | None) -> dict:
    """会话接口的响应。里面有 CSRF 令牌，不允许任何一层缓存。"""
    response["Cache-Control"] = "no-store"
    return {
        "user": user
        and {
            "id": encode_id("user", user.id),
            "login_name": user.login_name,
            "display_name": user.display_name,
            "role": user.role,
        },
        "csrf_token": service.csrf_token(request),
    }


def _user_body(item: UserSummary) -> dict[str, Any]:
    return {
        "id": encode_id("user", item.id),
        "login_name": item.login_name,
        "display_name": item.display_name,
        "role": item.role,
        "is_active": item.is_active,
        "registered_via": item.registered_via,
        "created_at": item.created_at,
        "board_count": item.boards,
        "file_count": item.personal_files,
        "source_grant_count": item.source_grants,
        "active_share_count": item.active_shares,
        "handover_available": item.handover_available,
    }


def _audit_body(entry: audit.AuditEntry) -> dict[str, Any]:
    """没有登记前缀的对象种类只给名称，不把库里的编号直接带出去。"""
    target_id = None
    if entry.target_id is not None and entry.target_kind in PREFIXES:
        target_id = encode_id(entry.target_kind, entry.target_id)
    is_user = entry.actor_kind == "user" and entry.actor_id is not None
    return {
        "id": str(entry.id),
        "occurred_at": entry.occurred_at,
        "actor": {
            "kind": entry.actor_kind,
            "id": encode_id("user", entry.actor_id) if is_user else None,
            "name": entry.actor_name,
        },
        "action": entry.action,
        "action_label": audit.label(entry.action),
        "target": {"kind": entry.target_kind, "id": target_id, "name": entry.target_name},
        "result": entry.result,
        "reason": entry.reason,
    }


# ---------------------------------------------------------------- 注册与登录
@router.post(
    "/accounts",
    auth=None,
    operation_id="register_account",
    summary="自行注册并直接登录",
    response={201: SessionCreated, frozenset({403, 409, 422, 429}): Problem},
)
def register_account(request: HttpRequest, response: HttpResponse, payload: AccountRegister):
    """先按网络地址限速，再检查格式和弱密码。账号名已被占用返回 409 ``STATE_CONFLICT``。"""
    user = service.register(
        request,
        login_name=payload.login_name,
        password=payload.password.get_secret_value(),
        display_name=payload.display_name,
        addr=client_addr(request),
    )
    return 201, _session_body(request, response, user)


@router.post(
    "/session",
    auth=None,
    operation_id="create_session",
    summary="登录",
    response={200: SessionCreated, frozenset({401, 403, 422, 429}): Problem},
)
def create_session(request: HttpRequest, response: HttpResponse, payload: SessionLogin):
    """先计数再核对密码。账号不存在与密码不对都返回 ``LOGIN_FAILED``，密码正确才说明已停用。"""
    user = service.login(
        request,
        login_name=payload.login_name,
        password=payload.password.get_secret_value(),
        addr=client_addr(request),
    )
    return _session_body(request, response, user)


@router.get(
    "/session",
    auth=None,
    operation_id="get_session",
    summary="当前用户，未登录时为空",
    response={200: SessionCurrent},
)
def get_session(request: HttpRequest, response: HttpResponse):
    """会话已失效也按未登录返回 200，不返回 401。"""
    return _session_body(request, response, service.current_user(request))


@router.delete(
    "/session",
    auth=None,
    operation_id="delete_session",
    summary="退出",
    response={200: Ok, 403: Problem},
)
def delete_session(request: HttpRequest, response: HttpResponse):
    """会话已经失效时再退出，同样返回成功。"""
    service.logout(request)
    return {"ok": True}


# ---------------------------------------------------------------- 用户管理
@router.get(
    "/admin/users",
    auth=admin_auth,
    operation_id="list_users",
    summary="账号列表与名下资产数量",
    response={200: Page[AdminUserItem], frozenset({401, 403, 422}): Problem},
)
def list_users(
    request: HttpRequest,
    q: str | None = Query(None, max_length=100, description="按姓名或账号名搜索"),
    status: Literal["active", "disabled"] | None = Query(None, description="启用中或已停用"),
    cursor: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
):
    """只有数量，不含看板和文件的内容。"""
    items, next_cursor = users.list_users(
        request.auth, q=q, status=status, cursor=cursor, limit=limit
    )
    return {"items": [_user_body(x) for x in items], "next_cursor": next_cursor}


@router.post(
    "/admin/users",
    auth=admin_auth,
    operation_id="create_user",
    summary="添加账号",
    response={201: AdminUserItem, frozenset({401, 403, 409, 422}): Problem},
)
def create_user(request: HttpRequest, payload: AdminUserCreate):
    """账号名已被占用返回 409 ``STATE_CONFLICT``。"""
    created = users.create_user(
        request.auth,
        login_name=payload.login_name,
        password=payload.password.get_secret_value(),
        display_name=payload.display_name,
        role=payload.role,
    )
    return 201, _user_body(created)


@router.patch(
    "/admin/users/{id}",
    auth=admin_auth,
    operation_id="update_user",
    summary="改角色、停用和启用、重置密码",
    response={200: AdminUserItem, frozenset({401, 403, 404, 409, 422}): Problem},
)
def update_user(request: HttpRequest, id: str, payload: AdminUserUpdate):
    """返回名下资产的数量，停用时据此提醒是否交接。

    停用和重置密码使旧会话立即失效，看板、文件、授权和分享都不变。
    会使平台没有启用的管理员时返回 409 ``STATE_CONFLICT``。
    """
    password = payload.password
    updated = users.update_user(
        request.auth,
        decode_id("user", id),
        role=payload.role,
        is_active=payload.is_active,
        password=password.get_secret_value() if password is not None else None,
    )
    return _user_body(updated)


# ---------------------------------------------------------------- 治理审计
@router.get(
    "/admin/audit-logs",
    auth=admin_auth,
    operation_id="list_audit_logs",
    summary="治理审计，新的在前",
    response={200: Page[AuditLogItem], frozenset({401, 403, 422}): Problem},
)
def list_audit_logs(
    request: HttpRequest,
    cursor: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
):
    """只读，没有修改和删除的接口。"""
    items, next_cursor = audit.list_entries(request.auth.id, cursor=cursor, limit=limit)
    return {"items": [_audit_body(x) for x in items], "next_cursor": next_cursor}
