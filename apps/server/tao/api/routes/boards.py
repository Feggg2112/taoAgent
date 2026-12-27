"""看板、草稿和版本的接口，见《07 看板编辑与复用 · 接口》。

首发 ``POST /boards`` 和确认口径写在 ``conversations``，取数和重新核对写在 ``query``，
解除和重新绑定数据写在 ``sources``。返回三类定义的接口都打开 ``by_alias`` 和 ``exclude_unset``，
读到的 JSON 与存的一致，没有写出的可选字段不会补成缺省值。
"""

from typing import Annotated

from django.http import HttpRequest, HttpResponse
from ninja import Header, Query, Router

from tao.api import deps
from tao.api.deps import set_etag, user_auth
from tao.api.schemas.boards import (
    BoardArchive,
    BoardArchived,
    BoardDetail,
    BoardRename,
    BoardSummary,
    DraftDetail,
    DraftPlanCreated,
    DraftPlanRequest,
    DraftRemap,
    DraftRevision,
    DraftSave,
    DraftSaved,
    DraftValidate,
    DraftValidated,
    VersionCreate,
    VersionCreated,
    VersionDetail,
    VersionSummary,
)
from tao.api.schemas.common import Page, Problem
from tao.boards import service
from tao.common.ids import decode_id, encode_id
from tao.common.limits import PAGE_DEFAULT, PAGE_MAX

router = Router(tags=["boards"])

#: 声明成可以省略，缺少时才能由 ``deps.if_match`` 返回 428，而不是笼统的 422
IfMatch = Annotated[
    str | None,
    Header(alias="If-Match", description="必填，草稿的修订号。缺少返回 428，不符返回 412"),
]
IdempotencyKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        min_length=8,
        max_length=128,
        description="同一次操作重试时沿用。内容不同返回 422 IDEMPOTENCY_MISMATCH",
    ),
]
Cursor = Annotated[str | None, Query(description="上一页返回的 next_cursor")]
Limit = Annotated[int, Query(ge=1, le=PAGE_MAX)]


# ---------------------------------------------------------------- 看板
@router.get(
    "/boards",
    auth=user_auth,
    operation_id="list_boards",
    summary="我的看板",
    response={200: Page[BoardSummary], frozenset({401, 422}): Problem},
)
def list_boards(
    request: HttpRequest,
    q: Annotated[str | None, Query(max_length=100, description="按名称搜索")] = None,
    archived: Annotated[bool, Query(description="为 true 时只返回已归档的")] = False,
    cursor: Cursor = None,
    limit: Limit = PAGE_DEFAULT,
):
    """按最近更新排序。只读取现状，不触发文件版本的检查和切换。"""
    items, next_cursor = service.list_boards(
        request.auth.id, q=q, archived=archived, cursor=cursor, limit=limit
    )
    return {"items": items, "next_cursor": next_cursor}


@router.get(
    "/boards/{board_id}",
    auth=user_auth,
    operation_id="get_board",
    summary="看板的名称、来源、最新版本和会话",
    response={200: BoardDetail, frozenset({401, 404}): Problem},
)
def get_board(request: HttpRequest, board_id: str):
    """已归档的也能读取，界面据此显示恢复入口。"""
    return service.get_board(decode_id("board", board_id), request.auth.id)


@router.patch(
    "/boards/{board_id}",
    auth=user_auth,
    operation_id="rename_board",
    summary="改名",
    response={200: BoardDetail, frozenset({401, 403, 404, 409, 422}): Problem},
)
def rename_board(request: HttpRequest, board_id: str, body: BoardRename):
    """只有名称可以改，后提交的生效，所以不带 ``If-Match``。"""
    return service.rename_board(decode_id("board", board_id), request.auth.id, title=body.title)


@router.post(
    "/boards/{board_id}/archive",
    auth=user_auth,
    operation_id="archive_board",
    summary="归档，全部分享立即永久失效",
    response={200: BoardArchived, frozenset({401, 403, 404, 422}): Problem},
)
def archive_board(request: HttpRequest, board_id: str, body: BoardArchive):
    """没有带 ``confirmed`` 时只返回将要失效的分享数量，不作任何改动。重复归档返回成功。"""
    return service.archive_board(
        decode_id("board", board_id), request.auth.id, confirmed=body.confirmed
    )


@router.post(
    "/boards/{board_id}/restore",
    auth=user_auth,
    operation_id="restore_board",
    summary="恢复已归档的看板",
    response={200: BoardDetail, frozenset({401, 403, 404}): Problem},
)
def restore_board(request: HttpRequest, board_id: str):
    """原来的分享仍然失效，需要重新创建。重复恢复返回成功。"""
    return service.restore_board(decode_id("board", board_id), request.auth.id)


# ---------------------------------------------------------------- 草稿
@router.get(
    "/boards/{board_id}/draft",
    auth=user_auth,
    operation_id="get_draft",
    summary="草稿的三类定义、修订号和阻断项",
    response={200: DraftDetail, frozenset({401, 404, 409}): Problem},
    by_alias=True,
    exclude_unset=True,
)
def get_draft(request: HttpRequest, response: HttpResponse, board_id: str):
    """响应头 ``ETag`` 是修订号。文件来源有新版本时，先检查再决定是否切换。"""
    detail = service.get_draft(decode_id("board", board_id), request.auth.id)
    set_etag(response, detail["revision"])
    return detail


@router.put(
    "/boards/{board_id}/draft",
    auth=user_auth,
    operation_id="save_draft",
    summary="保存页面定义和交互定义",
    response={200: DraftSaved, frozenset({401, 403, 404, 409, 412, 422, 428}): Problem},
    exclude_unset=True,
)
def save_draft(
    request: HttpRequest,
    response: HttpResponse,
    board_id: str,
    body: DraftSave,
    if_match: IfMatch = None,
):
    """修订号已变返回 412，``details`` 附最新修订号和修改者。

    只检查结构，引用错误列入 ``blockers``，不妨碍自动保存。
    """
    _ = if_match
    expected = deps.if_match(request)
    saved = service.save_draft(
        decode_id("board", board_id),
        request.auth.id,
        expected_revision=expected,
        page=body.page,
        interaction=body.interaction,
    )
    set_etag(response, saved["revision"])
    return saved


@router.post(
    "/boards/{board_id}/draft/plans",
    auth=user_auth,
    operation_id="create_draft_plan",
    summary="根据属性面板的选择生成计划",
    response={
        201: DraftPlanCreated,
        200: DraftPlanCreated,
        frozenset({401, 403, 404, 409, 412, 422, 428}): Problem,
    },
    by_alias=True,
    exclude_unset=True,
)
def create_draft_plan(
    request: HttpRequest,
    response: HttpResponse,
    board_id: str,
    body: DraftPlanRequest,
    if_match: IfMatch = None,
):
    """新计划返回 201。已有内容相同的计划时返回 200，沿用它，修订号不变。

    缺少已确认的关系返回 409 ``RELATION_UNCONFIRMED``，有多条可行路径返回 409 ``STATE_CONFLICT``
    并在 ``details.paths`` 列出，来源缺少口径需要的数据返回 409 ``CALIBER_INPUT_MISSING``。
    """
    _ = if_match
    expected = deps.if_match(request)
    created, payload = service.create_draft_plan(
        decode_id("board", board_id),
        request.auth.id,
        expected_revision=expected,
        selection=body.model_dump(mode="json"),
    )
    set_etag(response, payload["revision"])
    return (201 if created else 200), payload


@router.post(
    "/boards/{board_id}/draft/validate",
    auth=user_auth,
    operation_id="validate_draft",
    summary="只校验，不保存",
    response={200: DraftValidated, frozenset({401, 403, 404, 409, 422}): Problem},
)
def validate_draft(request: HttpRequest, board_id: str, body: DraftValidate):
    """定义有错误也返回 200，逐条列在 ``errors``。不写草稿，所以不带 ``If-Match``。"""
    errors = service.validate_draft(
        decode_id("board", board_id),
        request.auth.id,
        page=body.page,
        interaction=body.interaction,
    )
    return {"errors": errors}


@router.post(
    "/boards/{board_id}/draft/remap",
    auth=user_auth,
    operation_id="remap_draft",
    summary="换绑字段，或更换数据源",
    response={200: DraftRevision, frozenset({401, 403, 404, 409, 412, 422, 428, 503}): Problem},
)
def remap_draft(
    request: HttpRequest,
    response: HttpResponse,
    board_id: str,
    body: DraftRemap,
    if_match: IfMatch = None,
):
    """还有没对应上的内容时返回 409 ``STRUCTURE_CHANGED``，``details.issues`` 逐项列出。"""
    _ = if_match
    expected = deps.if_match(request)
    updated = service.remap_draft(
        decode_id("board", board_id),
        request.auth.id,
        expected_revision=expected,
        to_source_id=decode_id("source", body.to_source_id),
        to_file_version_id=(
            decode_id("file_version", body.to_file_version_id)
            if body.to_file_version_id is not None
            else None
        ),
        tables={pair.from_: pair.to for pair in body.tables},
        fields={pair.from_: pair.to for pair in body.fields},
    )
    set_etag(response, updated.revision)
    return {"board_id": encode_id("board", updated.board_id), "revision": updated.revision}


# ---------------------------------------------------------------- 正式版本
@router.post(
    "/boards/{board_id}/versions",
    auth=user_auth,
    operation_id="create_version",
    summary="保存正式版本",
    response={
        201: VersionCreated,
        frozenset({401, 403, 404, 409, 412, 422, 429, 503, 504}): Problem,
    },
)
def create_version(
    request: HttpRequest,
    board_id: str,
    body: VersionCreate,
    idempotency_key: IdempotencyKey,
):
    """有阻断项返回 409 ``SAVE_BLOCKED``，``details.blockers`` 逐条列出原因和位置。

    ``draft_revision`` 与当前草稿不符返回 412，要重新预览。超过 60 秒返回 504，已通过的核对结果保留。
    """
    _ = idempotency_key
    key = deps.idempotency_key(request)
    version = service.save_version(
        decode_id("board", board_id),
        request.auth.id,
        draft_revision=body.draft_revision,
        preview_confirmed=body.preview_confirmed,
        session_epoch=request.auth.session_epoch,
        idempotency_key=key,
    )
    return 201, {
        "version_id": encode_id("version", version.id),
        "version_no": version.version_no,
    }


@router.get(
    "/boards/{board_id}/versions",
    auth=user_auth,
    operation_id="list_versions",
    summary="版本列表",
    response={200: Page[VersionSummary], frozenset({401, 404, 422}): Problem},
)
def list_versions(
    request: HttpRequest, board_id: str, cursor: Cursor = None, limit: Limit = PAGE_DEFAULT
):
    """从新到旧。已归档的看板也能查看，解除数据绑定要用到。"""
    items, next_cursor = service.list_versions(
        decode_id("board", board_id), request.auth.id, cursor=cursor, limit=limit
    )
    return {"items": items, "next_cursor": next_cursor}


@router.get(
    "/versions/{version_id}",
    auth=user_auth,
    operation_id="get_version",
    summary="某个版本的三类定义和当前数据版本",
    response={200: VersionDetail, frozenset({401, 403, 404, 409}): Problem},
    by_alias=True,
    exclude_unset=True,
)
def get_version(request: HttpRequest, version_id: str):
    """不含数据，也不会改给最新版。文件来源有新版本时，先检查、试算，通过才切换。"""
    return service.get_version(decode_id("version", version_id), request.auth.id)


@router.post(
    "/versions/{version_id}/restore",
    auth=user_auth,
    operation_id="restore_version",
    summary="用旧版本覆盖草稿",
    response={200: DraftRevision, frozenset({401, 403, 404, 409, 412, 422, 428}): Problem},
)
def restore_version(
    request: HttpRequest,
    response: HttpResponse,
    version_id: str,
    if_match: IfMatch = None,
):
    """已有版本都不变。``If-Match`` 是看板当前草稿的修订号，防止盖掉没看到的修改。"""
    _ = if_match
    expected = deps.if_match(request)
    updated = service.restore_version(
        decode_id("version", version_id), request.auth.id, expected_revision=expected
    )
    set_etag(response, updated.revision)
    return {"board_id": encode_id("board", updated.board_id), "revision": updated.revision}
