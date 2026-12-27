"""资产交接：预览、执行和记录，对应《09 资产交接》。"""

from django.http import HttpRequest, HttpResponse
from ninja import Header, Query, Router

from tao.api import deps
from tao.api.deps import admin_auth
from tao.api.schemas.common import Page, Problem
from tao.api.schemas.handover import (
    HandoverPreview,
    HandoverRecord,
    HandoverRequest,
    HandoverResult,
)
from tao.common.ids import decode_id, try_decode_id
from tao.handover import service

router = Router(tags=["handover"], by_alias=True)


@router.post(
    "/admin/users/{id}/handover",
    auth=admin_auth,
    operation_id="hand_over_user",
    summary="预览或执行资产交接",
    response={
        200: HandoverPreview | HandoverResult,
        201: HandoverResult,
        frozenset({401, 403, 404, 409, 412, 422, 428, 503}): Problem,
    },
)
def hand_over_user(
    request: HttpRequest,
    response: HttpResponse,
    id: str,
    payload: HandoverRequest,
    if_match: str = Header(
        None, alias="If-Match", description="预览返回的 ETag，执行时必须带，缺少返回 428"
    ),
    idempotency_key: str = Header(
        None,
        alias="Idempotency-Key",
        min_length=8,
        max_length=128,
        description="执行时必须带，缺少返回 422。预览不需要",
    ),
):
    """预览返回 200 和 ``ETag``，执行成功返回 201，用同一个幂等键重复提交返回 200 和首次结果。

    重复提交要先查幂等记录，再比对 ``If-Match``：交接完成后清单已经变化，反过来会误报 412。
    """
    from_user_id = decode_id("user", id)
    to_user_id = try_decode_id("user", payload.to_user_id)
    if payload.dry_run:
        body, etag = service.preview_handover(
            from_user_id,
            to_user_id,
            with_admin=payload.with_admin,
        )
        deps.set_etag(response, etag)
        return 200, body

    key = deps.idempotency_key(request)
    expected_etag = deps.if_match_tag(request)
    status_code, result = service.execute_handover(
        request.auth.id,
        from_user_id,
        to_user_id,
        with_admin=payload.with_admin,
        expected_etag=expected_etag,
        idempotency_key=key,
        to_user_ref=payload.to_user_id,
    )
    return status_code, result


@router.get(
    "/admin/users/{id}/handovers",
    auth=admin_auth,
    operation_id="list_user_handovers",
    summary="该账号转出和转入的记录，新的在前",
    response={200: Page[HandoverRecord], frozenset({401, 403, 404, 422}): Problem},
)
def list_user_handovers(
    request: HttpRequest,
    id: str,
    cursor: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
):
    """只有成功的交接，失败的见治理审计。"""
    items, next_cursor = service.list_handovers(
        request.auth.id,
        decode_id("user", id),
        cursor=cursor,
        limit=limit,
    )
    return {"items": items, "next_cursor": next_cursor}
