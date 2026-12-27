"""取数、候选值、执行依据、执行审计和重新核对的接口，见《06 查询与核对 · 接口》。

草稿和已保存版本两种上下文写在这里，分享的写在 ``sharing``，三者的请求和响应相同。
取数要排队，声明成异步函数，等待时不占线程。没有核对通过一律返回错误，不带任何结果行。
"""

from typing import Annotated, Any
from uuid import UUID

from asgiref.sync import sync_to_async
from ninja import Query, Router

from tao.api.deps import user_auth, user_context
from tao.api.schemas.common import Page
from tao.api.schemas.common import Problem as ProblemSchema
from tao.api.schemas.query import (
    ExecutionDetail,
    ExecutionSummary,
    MembersResponse,
    PlanDataRequest,
    PlanDataResponse,
    RecheckResponse,
)
from tao.boards import service as boards_service
from tao.boards.models import BoardDraft
from tao.common.errors import Problem
from tao.common.ids import decode_id, encode_id
from tao.common.limits import PAGE_DEFAULT, PAGE_MAX
from tao.query import audit_view
from tao.query import execute as query_execute
from tao.query import service as query_service
from tao.query.types import QueryResult, RunRequest

router = Router(tags=["query"])

#: 取数可能返回的错误：授权收回 403，核对没通过、结构或文件版本变化 409，参数不对或结果过大 422，
#: 来源繁忙 429，来源维护或连接失败 503，超时 504
DATA_ERRORS = frozenset({401, 403, 404, 409, 422, 429, 503, 504})

Keyword = Annotated[str | None, Query(max_length=100, description="只返回包含它的候选值")]

#: 核对未通过错误代码映射到重新核对响应里的 ``verification`` 结论
_ERROR_TO_VERIFICATION = {
    "VERIFICATION_FAILED": "failed",
    "VERIFICATION_INCONCLUSIVE": "inconclusive",
    "VERIFICATION_INSUFFICIENT": "insufficient",
}


def _plan_data_body(result: QueryResult, source: dict[str, Any]) -> dict[str, Any]:
    """把 ``QueryResult`` 与来源展示信息组装为 ``PlanDataResponse``。"""
    return {
        "execution_id": encode_id("execution", result.execution_id),
        "plan_id": result.plan_id,
        "verification": "passed",
        "source": source,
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
        "notices": list(result.notices),
    }


def _load_draft_context(user_id: UUID, board_id: UUID) -> tuple[boards_service.Definitions, int]:
    """确认看板归属与未归档，返回草稿定义与当前修订号。"""
    boards_service.owned_board(user_id, board_id)
    defs = boards_service.draft_definitions(board_id)
    revision = BoardDraft.objects.values_list("revision", flat=True).get(board_id=board_id)
    return defs, int(revision)


def _load_version_context(
    user_id: UUID, version_id: UUID
) -> tuple[UUID, UUID, boards_service.Definitions]:
    """确认版本归属并读取版本定义与数据绑定。"""
    version = boards_service.owned_version(user_id, version_id)
    defs = boards_service.version_definitions(version_id)
    return version.board_id, version.id, defs


# ---------------------------------------------------------------- 取数与候选值
@router.post(
    "/boards/{board_id}/draft/plans/{plan_id}/data",
    auth=user_auth,
    operation_id="query_draft_plan",
    summary="草稿取数",
    response={200: PlanDataResponse, DATA_ERRORS: ProblemSchema},
)
async def query_draft_plan(request, board_id: str, plan_id: str, body: PlanDataRequest):
    """一律记为预览。核对失败时 ``details.diff`` 给出最多 20 组差异。"""
    user = request.auth
    bid = decode_id("board", board_id)
    defs, _ = await sync_to_async(_load_draft_context)(user.id, bid)
    ctx = user_context(user, board_id=bid)
    run_req = RunRequest(
        analysis=defs.analysis,
        plan_id=plan_id,
        target=defs.target,
        purpose="preview",
        params=dict(body.params),
        page_size=body.page.size,
        cursor=body.page.cursor,
    )
    result = await query_service.run_plan(run_req, ctx)
    source = await sync_to_async(query_execute.source_summary)(defs.target)
    return _plan_data_body(result, source)


@router.post(
    "/versions/{version_id}/plans/{plan_id}/data",
    auth=user_auth,
    operation_id="query_version_plan",
    summary="已保存版本取数",
    response={200: PlanDataResponse, DATA_ERRORS: ProblemSchema},
)
async def query_version_plan(request, version_id: str, plan_id: str, body: PlanDataRequest):
    """不经过队列、Worker 和模型。``binding_no`` 已变返回 409 ``DATA_VERSION_CHANGED``，整页重新加载。"""
    user = request.auth
    vid = decode_id("version", version_id)
    bid, ver_id, defs = await sync_to_async(_load_version_context)(user.id, vid)
    if body.binding_no != defs.binding_no:
        raise Problem("DATA_VERSION_CHANGED")
    ctx = user_context(user, board_id=bid, version_id=ver_id)
    run_req = RunRequest(
        analysis=defs.analysis,
        plan_id=plan_id,
        target=defs.target,
        purpose=body.purpose,
        params=dict(body.params),
        page_size=body.page.size,
        cursor=body.page.cursor,
    )
    result = await query_service.run_plan(run_req, ctx)
    source = await sync_to_async(query_execute.source_summary)(defs.target)
    return _plan_data_body(result, source)


@router.get(
    "/boards/{board_id}/draft/plans/{plan_id}/members/{param_id}",
    auth=user_auth,
    operation_id="list_draft_members",
    summary="草稿的筛选候选值",
    response={200: MembersResponse, DATA_ERRORS: ProblemSchema},
)
async def list_draft_members(
    request, board_id: str, plan_id: str, param_id: str, q: Keyword = None
):
    """最多 200 个，受当前授权限制。"""
    user = request.auth
    bid = decode_id("board", board_id)
    defs, _ = await sync_to_async(_load_draft_context)(user.id, bid)
    ctx = user_context(user, board_id=bid)
    run_req = RunRequest(
        analysis=defs.analysis,
        plan_id=plan_id,
        target=defs.target,
        purpose="members",
    )
    items, truncated = await query_service.members_page_async(run_req, param_id, q, ctx)
    return {"items": items, "truncated": truncated}


@router.get(
    "/versions/{version_id}/plans/{plan_id}/members/{param_id}",
    auth=user_auth,
    operation_id="list_version_members",
    summary="已保存版本的筛选候选值",
    response={200: MembersResponse, DATA_ERRORS: ProblemSchema},
)
async def list_version_members(
    request, version_id: str, plan_id: str, param_id: str, q: Keyword = None
):
    """最多 200 个，受当前授权限制。"""
    user = request.auth
    vid = decode_id("version", version_id)
    bid, ver_id, defs = await sync_to_async(_load_version_context)(user.id, vid)
    ctx = user_context(user, board_id=bid, version_id=ver_id)
    run_req = RunRequest(
        analysis=defs.analysis,
        plan_id=plan_id,
        target=defs.target,
        purpose="members",
    )
    items, truncated = await query_service.members_page_async(run_req, param_id, q, ctx)
    return {"items": items, "truncated": truncated}


# ---------------------------------------------------------------- 依据与审计
@router.get(
    "/executions/{execution_id}",
    auth=user_auth,
    operation_id="get_execution",
    summary="展开一个结果的依据",
    response={200: ExecutionDetail, frozenset({401, 404}): ProblemSchema},
)
def get_execution(request, execution_id: str):
    """只有看板当前所有者能看，不返回查询结果。"""
    eid = decode_id("execution", execution_id)
    return audit_view.get_execution(eid, owner_id=request.auth.id)


@router.get(
    "/boards/{board_id}/executions",
    auth=user_auth,
    operation_id="list_executions",
    summary="看板的执行审计",
    response={200: Page[ExecutionSummary], frozenset({401, 404, 422}): ProblemSchema},
)
def list_executions(
    request,
    board_id: str,
    cursor: Annotated[str | None, Query(description="上一页返回的 next_cursor")] = None,
    limit: Annotated[int, Query(ge=1, le=PAGE_MAX)] = PAGE_DEFAULT,
):
    """从新到旧，含助手、分享访客和后台试算发起的，也含失败和被拒绝的。"""
    bid = decode_id("board", board_id)
    items, next_cursor = audit_view.list_executions(
        bid, viewer_id=request.auth.id, cursor=cursor, limit=limit
    )
    return {"items": items, "next_cursor": next_cursor}


# ---------------------------------------------------------------- 重新核对
@router.post(
    "/boards/{board_id}/draft/recheck",
    auth=user_auth,
    operation_id="recheck_draft",
    summary="重新执行并核对草稿的全部计划",
    response={200: RecheckResponse, DATA_ERRORS: ProblemSchema},
)
async def recheck_draft(request, board_id: str):
    """某份计划没有通过也返回 200，逐份写在 ``plans``。只有整体无法开始时才返回错误。

    不改三类定义，所以不带 ``If-Match``。任务取消后必须先做这一步，再确认预览才能保存。
    """
    user = request.auth
    bid = decode_id("board", board_id)
    defs, revision = await sync_to_async(_load_draft_context)(user.id, bid)
    ctx = user_context(user, board_id=bid)
    await sync_to_async(query_execute.preflight_access)(defs.target, ctx)

    plans_out: list[dict[str, Any]] = []
    for plan in defs.analysis.plans:
        run_req = RunRequest(
            analysis=defs.analysis,
            plan_id=plan.id,
            target=defs.target,
            purpose="preview",
        )
        try:
            res = await query_service.run_plan(run_req, ctx)
            plans_out.append(
                {
                    "plan_id": plan.id,
                    "execution_id": encode_id("execution", res.execution_id),
                    "verification": "passed",
                    "error_code": None,
                    "message": None,
                }
            )
        except Problem as exc:
            plans_out.append(
                {
                    "plan_id": plan.id,
                    "execution_id": exc.details.get("execution_id"),
                    "verification": _ERROR_TO_VERIFICATION.get(exc.code),
                    "error_code": exc.code,
                    "message": exc.detail,
                }
            )
    return {"revision": revision, "plans": plans_out}
