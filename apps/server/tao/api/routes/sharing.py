"""分享：所有者管理、访客访问和管理员撤销，对应《08 只读分享》。

访客接口声明为 ``auth=None``，由函数自己校验路径限定在该分享下的访客 Cookie，不接受登录会话。
没有访客会话，或更新绑定后旧会话已失效，返回 401 ``UNAUTHENTICATED``，前端重新提交密钥。
"""

from asgiref.sync import sync_to_async
from django.http import HttpRequest, HttpResponse
from ninja import Header, Query, Router

from tao.api import deps
from tao.api.deps import admin_auth, client_addr, set_etag, user_auth
from tao.api.errors import problem_response
from tao.api.schemas.common import Ok, Page, Problem
from tao.api.schemas.query import MembersResponse, PlanDataRequest, PlanDataResponse
from tao.api.schemas.sharing import (
    AdminShareItem,
    BoardShare,
    ShareBindingResult,
    ShareBindingUpdate,
    ShareCreate,
    ShareEnded,
    ShareItem,
    ShareLinkResult,
    SharePage,
    ShareSessionCreate,
    ShareState,
)
from tao.common import limits
from tao.common.errors import Problem as DomainProblem
from tao.common.ids import decode_id, encode_id
from tao.query import service as query_service
from tao.sharing import guest, service

router = Router(tags=["sharing"], by_alias=True)


# ---------------------------------------------------------------- 所有者
@router.get(
    "/shares",
    auth=user_auth,
    operation_id="list_shares",
    summary="我的分享，含已失效的，新的在前",
    response={200: Page[ShareItem], frozenset({401, 422}): Problem},
)
def list_shares(
    request: HttpRequest,
    state: Query[ShareState | None] = None,
    cursor: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
):
    """按看板的当前所有者查找，不按创建人。``state`` 是链接现在的状态，省略为全部。不含链接本身。"""
    items, next_cursor = service.list_shares(
        request.auth.id, state=state, cursor=cursor, limit=limit
    )
    return {"items": items, "next_cursor": next_cursor}


@router.get(
    "/boards/{board_id}/share",
    auth=user_auth,
    operation_id="get_board_share",
    summary="看板当前的链接，以及上一条为什么失效",
    response={200: BoardShare, frozenset({401, 404}): Problem},
)
def get_board_share(request: HttpRequest, response: HttpResponse, board_id: str):
    """有当前链接时，响应头 ``ETag`` 是它的修订号。不含链接本身。"""
    body, revision = service.get_board_share(request.auth.id, decode_id("board", board_id))
    if revision is not None:
        set_etag(response, revision)
    return body


@router.post(
    "/boards/{board_id}/share",
    auth=user_auth,
    operation_id="share_board",
    summary="分享：有有效链接就返回它，没有才创建",
    response={
        200: ShareLinkResult,
        201: ShareLinkResult,
        frozenset({401, 403, 404, 409, 422}): Problem,
    },
)
def share_board(
    request: HttpRequest,
    response: HttpResponse,
    board_id: str,
    payload: ShareCreate | None = None,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=128),
):
    """正文可以省略，表示只复制已有的链接，没有时返回 409 ``SHARE_SETTINGS_REQUIRED``。

    新建返回 201，返回原链接为 200。响应带 ``Cache-Control: no-store``。
    有计划不能按 ``row_scope`` 过滤时返回 422，``details.widgets`` 列出相关组件。
    """
    response["Cache-Control"] = "no-store"
    status_code, body = service.share_board(
        request.auth,
        decode_id("board", board_id),
        payload=payload,
        idempotency_key=idempotency_key.strip(),
    )
    return status_code, body


@router.put(
    "/shares/{share_id}/binding",
    auth=user_auth,
    operation_id="update_share_binding",
    summary="更新绑定的版本和范围",
    response={
        200: ShareBindingResult,
        frozenset({401, 403, 404, 409, 412, 422, 428}): Problem,
    },
)
def update_share_binding(
    request: HttpRequest,
    response: HttpResponse,
    share_id: str,
    payload: ShareBindingUpdate,
    if_match: str = Header(None, alias="If-Match", description="链接的修订号，缺少返回 428"),
):
    """链接和密码不变。预览和确认都要带 ``If-Match``，响应头 ``ETag`` 是最新修订号。"""
    expected_revision = deps.if_match(request)
    body, revision = service.update_share_binding(
        request.auth,
        decode_id("share", share_id),
        version_id=decode_id("version", payload.version_id),
        row_scope=payload.row_scope,
        allow_detail=payload.allow_detail,
        dry_run=payload.dry_run,
        confirmed=payload.confirmed,
        expected_revision=expected_revision,
    )
    set_etag(response, revision)
    return body


@router.post(
    "/shares/{share_id}/revoke",
    auth=user_auth,
    operation_id="revoke_share",
    summary="取消分享，不可恢复",
    response={200: ShareEnded, frozenset({401, 403, 404}): Problem},
)
def revoke_share(request: HttpRequest, share_id: str):
    """重复取消返回同样的结果。"""
    return service.revoke_share(request.auth, decode_id("share", share_id))


# ---------------------------------------------------------------- 访客
@router.post(
    "/share/{share_id}/session",
    auth=None,
    operation_id="create_share_session",
    summary="访客提交密钥和密码，换取 Cookie",
    response={
        200: Ok,
        frozenset({401, 403, 404, 409, 410, 422, 429, 503}): Problem,
    },
)
def create_share_session(
    request: HttpRequest, response: HttpResponse, share_id: str, payload: ShareSessionCreate
):
    """分享不存在与密钥不对都返回 404。

    设了密码但没有提交，返回 401 ``SHARE_PASSWORD_REQUIRED``，不带看板名称。
    输错返回 401 ``SHARE_PASSWORD_WRONG``，``details.remaining_attempts`` 是剩余次数。
    """
    outcome = guest.create_share_session(
        request,
        decode_id("share", share_id),
        secret=payload.secret.get_secret_value(),
        password=payload.password.get_secret_value() if payload.password is not None else None,
        addr=client_addr(request),
    )
    if outcome.problem is not None:
        # 密码校验失败或需密码时一并下发访客标识 Cookie，保证后续尝试沿用同一访问者计数
        err = problem_response(outcome.problem)
        guest.apply_cookies(err, outcome)
        return err
    response["Cache-Control"] = "no-store"
    guest.apply_cookies(response, outcome)
    return {"ok": True}


@router.get(
    "/share/{share_id}/page",
    auth=None,
    operation_id="get_share_page",
    summary="访客读取页面定义和锁定的主题",
    exclude_unset=True,
    response={200: SharePage, frozenset({401, 404, 409, 410, 503}): Problem},
)
def get_share_page(request: HttpRequest, response: HttpResponse, share_id: str):
    """不含数据、计划全文、物理表名和停在旧版的原因。"""
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    return guest.get_share_page(request, decode_id("share", share_id))


@router.post(
    "/share/{share_id}/plans/{plan_id}/data",
    auth=None,
    operation_id="query_share_plan",
    summary="访客取数",
    response={
        200: PlanDataResponse,
        frozenset({401, 403, 404, 409, 410, 422, 429, 503, 504}): Problem,
    },
)
async def query_share_plan(
    request: HttpRequest, share_id: str, plan_id: str, payload: PlanDataRequest
):
    """固定范围由服务端强制加入，再与提交的参数取交集。核对不通过时不返回差异。"""
    prepared = await sync_to_async(guest.prepare_plan_query)(
        request,
        decode_id("share", share_id),
        plan_id,
        purpose=payload.purpose,
        params=payload.params,
        page_size=payload.page.size,
        cursor=payload.page.cursor,
        binding_no=payload.binding_no,
        check_detail=True,
    )
    try:
        result = await query_service.run_plan(prepared.run_request, prepared.ctx)
    except DomainProblem as exc:
        raise guest.sanitize_guest_problem(exc) from None

    return {
        "execution_id": encode_id("execution", result.execution_id),
        "plan_id": result.plan_id,
        "verification": "passed",
        "source": {
            "id": encode_id("source", prepared.source.id),
            "name": prepared.source.name,
            "file_version_no": prepared.file_version_no,
        },
        "read_at": result.read_at,
        "read_mode": result.read_mode,
        "rounds": result.rounds,
        "window": result.window,
        "coverage": result.coverage,
        "columns": [
            {
                "id": col.id,
                "type": col.type,
                "label": col.label,
                "unit": col.unit,
                "digits": col.digits,
            }
            for col in result.columns
        ],
        "rows": result.rows,
        "totals": result.totals,
        "truncated": result.truncated,
        "next_cursor": result.next_cursor,
        "notices": [],
    }


@router.get(
    "/share/{share_id}/plans/{plan_id}/members/{param_id}",
    auth=None,
    operation_id="list_share_plan_members",
    summary="访客的筛选候选值，限分享范围内",
    response={
        200: MembersResponse,
        frozenset({401, 403, 404, 409, 410, 422, 429, 503, 504}): Problem,
    },
)
async def list_share_plan_members(
    request: HttpRequest,
    share_id: str,
    plan_id: str,
    param_id: str,
    q: str | None = Query(None, max_length=100, description="按文字缩小候选范围"),
):
    """最多 200 个。"""
    prepared = await sync_to_async(guest.prepare_plan_query)(
        request,
        decode_id("share", share_id),
        plan_id,
        purpose="members",
        check_detail=True,
    )
    items = await sync_to_async(query_service.members)(
        prepared.run_request, param_id, q, prepared.ctx
    )
    return {
        "items": items[: limits.MEMBERS_MAX],
        "truncated": len(items) >= limits.MEMBERS_MAX,
    }


# ---------------------------------------------------------------- 管理员撤销
@router.get(
    "/admin/users/{id}/shares",
    auth=admin_auth,
    operation_id="list_user_shares",
    summary="某个账号名下的有效链接",
    response={200: Page[AdminShareItem], frozenset({401, 403, 404, 422}): Problem},
)
def list_user_shares(
    request: HttpRequest,
    id: str,
    cursor: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
):
    """不含链接本身、页面内容和文件内容。"""
    items, next_cursor = service.list_user_shares(
        request.auth.id, decode_id("user", id), cursor=cursor, limit=limit
    )
    return {"items": items, "next_cursor": next_cursor}


@router.post(
    "/admin/shares/{share_id}/revoke",
    auth=admin_auth,
    operation_id="admin_revoke_share",
    summary="管理员撤销已停用账号的链接",
    response={200: ShareEnded, frozenset({401, 403, 404, 409}): Problem},
)
def admin_revoke_share(request: HttpRequest, share_id: str):
    """所有者的账号仍启用时返回 409 ``STATE_CONFLICT``。重复撤销返回同样的结果。"""
    return service.admin_revoke_share(request.auth, decode_id("share", share_id))
