"""首发、消息、事件流、追问、问题、任务和确认口径的接口，见《05 对话分析 · 接口》。

提交和接收分开：提交只写入，事件流只读取，所以断线重连不会重复执行。
业务会话和管理会话共用这里的接口，别人的会话一律返回 404。
"""

from typing import Annotated

from django.http import HttpRequest, HttpResponse
from ninja import Query, Router

from tao.api import deps
from tao.api.deps import admin_auth, set_etag, user_auth
from tao.api.routes.boards import IfMatch
from tao.api.routes.boards import router as boards_router
from tao.api.schemas.common import Problem
from tao.api.schemas.conversations import (
    BoardCreate,
    BoardCreated,
    CaliberConfirmRequest,
    CaliberConfirmResult,
    ClarificationAnswer,
    ClarificationAnswered,
    ConversationDetail,
    ConversationUpdate,
    MessageAccepted,
    MessageHistory,
    MessageSend,
    QuestionUpdate,
    QuestionUpdated,
    TaskDetail,
)
from tao.boards import service as boards_service
from tao.common.ids import decode_id, encode_id
from tao.common.limits import PAGE_DEFAULT, PAGE_MAX
from tao.conversations import service as conv_service
from tao.conversations import stream as conv_stream

router = Router(tags=["conversations"])


# ---------------------------------------------------------------- 首发
# 登记在看板的 Router 上：Ninja 按 Router 分发，同一路径拆到两个 Router 时，GET /boards 会得到 405
@boards_router.post(
    "/boards",
    auth=user_auth,
    operation_id="create_board",
    summary="首发：同时创建看板、草稿、会话、消息和任务",
    tags=["conversations"],
    response={
        201: BoardCreated,
        200: BoardCreated,
        frozenset({401, 403, 404, 422, 503}): Problem,
    },
)
def create_board(request: HttpRequest, body: BoardCreate):
    """首次返回 201，相同的 ``client_message_id`` 再次提交返回 200，正文相同。

    没有可用模型，或来源没有授权给 AI 的内容，仍然创建成功，由任务说明原因。
    来源正在维护返回 503 ``SOURCE_PAUSED``，不创建任何记录。
    """
    return conv_service.first_send(
        request.auth,
        source_id=decode_id("source", body.source_id),
        client_message_id=body.client_message_id,
        text=body.text,
        model_id=body.model_id,
        reasoning_effort=body.reasoning_effort,
    )


# ---------------------------------------------------------------- 会话与消息
@router.get(
    "/admin/sources/{id}/conversation",
    auth=admin_auth,
    operation_id="get_admin_conversation",
    summary="本人在该来源的数据源助手会话",
    response={200: ConversationDetail, frozenset({401, 403, 404}): Problem},
)
def get_admin_conversation(request: HttpRequest, id: str):
    """首次访问时创建。来源没有授权给 AI 的内容时 ``assistant.available`` 为假。"""
    return conv_service.get_admin_conversation(request.auth, decode_id("source", id))


@router.patch(
    "/conversations/{id}",
    auth=user_auth,
    operation_id="update_conversation",
    summary="本会话使用的模型和推理强度",
    response={200: ConversationDetail, frozenset({401, 403, 404, 409, 422}): Problem},
)
def update_conversation(request: HttpRequest, id: str, body: ConversationUpdate):
    """从下一次模型请求开始生效。模型没有启用，或不支持该档位，返回 422。"""
    return conv_service.update_conversation(
        request.auth,
        decode_id("conversation", id),
        fields_set=set(body.model_fields_set),
        model_id=body.model_id,
        reasoning_effort=body.reasoning_effort,
    )


@router.get(
    "/conversations/{id}/messages",
    auth=user_auth,
    operation_id="list_messages",
    summary="历史消息，附问题清单和未回答的追问",
    response={200: MessageHistory, frozenset({401, 404, 422}): Problem},
)
def list_messages(
    request: HttpRequest,
    id: str,
    before: Annotated[
        str | None, Query(description="上一次返回的 next_cursor，省略时取最近一页")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=PAGE_MAX)] = PAGE_DEFAULT,
):
    """数字只有执行编号，前端用当前身份重新取数，授权收回后历史里的数字同样看不到。"""
    return conv_service.list_messages(
        request.auth,
        decode_id("conversation", id),
        before=before,
        limit=limit,
    )


@router.post(
    "/conversations/{id}/messages",
    auth=user_auth,
    operation_id="send_message",
    summary="发送后续消息",
    response={202: MessageAccepted, frozenset({401, 403, 404, 409, 422}): Problem},
)
def send_message(request: HttpRequest, id: str, body: MessageSend):
    """没有活动任务时新建，执行中的交给当前任务，等待中的被唤醒。

    来源没有授权给 AI 的内容返回 409 ``AI_SCOPE_EMPTY``，看板已归档返回 409 ``BOARD_ARCHIVED``。
    """
    return 202, conv_service.send_message(
        request.auth,
        decode_id("conversation", id),
        client_message_id=body.client_message_id,
        text=body.text,
    )


@router.get(
    "/conversations/{id}/stream",
    auth=user_auth,
    operation_id="stream_conversation",
    summary="当前回复的事件流",
    response={200: None, 204: None, frozenset({401, 404, 429}): Problem},
    openapi_extra={
        "responses": {
            200: {
                "description": "AI SDK 的 UI 消息流。data-* 片段的结构见 MessageHistory 的 parts",
                "content": {"text/event-stream": {"schema": {"type": "string"}}},
            }
        }
    },
)
async def stream_conversation(request: HttpRequest, id: str):
    """响应头带 ``x-vercel-ai-ui-message-stream: v1``。

    每次连接都从当前这条助手消息的开头重放，再接着推送。没有进行中的回复返回 204。
    同一用户的连接数超过上限返回 429。断开只结束这条连接，不取消任务。
    """
    return await conv_stream.open_stream(request, request.auth, decode_id("conversation", id))


# ---------------------------------------------------------------- 追问、问题与口径
@router.post(
    "/clarifications/{id}/answer",
    auth=user_auth,
    operation_id="answer_clarification",
    summary="回答追问",
    response={200: ClarificationAnswered, frozenset({401, 403, 404, 409, 422}): Problem},
)
def answer_clarification(request: HttpRequest, id: str, body: ClarificationAnswer):
    """重复提交相同回答返回 200，内容不同或追问已作废返回 409 ``STATE_CONFLICT``。"""
    return conv_service.answer_clarification(
        request.auth,
        decode_id("clarification", id),
        client_message_id=body.client_message_id,
        option_id=body.option_id,
        text=body.text,
    )


@router.patch(
    "/questions/{id}",
    auth=user_auth,
    operation_id="update_question",
    summary="标记“本轮不处理”，或恢复处理",
    response={200: QuestionUpdated, frozenset({401, 403, 404, 409, 422}): Problem},
)
def update_question(request: HttpRequest, id: str, body: QuestionUpdate):
    """已经是该状态时返回成功。已完成或已终止的问题不能标记，返回 409。"""
    return conv_service.update_question(
        request.auth,
        decode_id("question", id),
        excluded=body.excluded,
    )


@boards_router.post(
    "/boards/{board_id}/draft/calibers/{caliber_id}/confirm",
    auth=user_auth,
    operation_id="confirm_caliber",
    summary="确认计算说明",
    tags=["conversations"],
    response={200: CaliberConfirmResult, frozenset({401, 403, 404, 409, 412, 422, 428}): Problem},
)
def confirm_caliber(
    request: HttpRequest,
    response: HttpResponse,
    board_id: str,
    caliber_id: str,
    body: CaliberConfirmRequest,
    if_match: IfMatch = None,
):
    """说明在阅读期间变了返回 409 ``STATE_CONFLICT``，需要重新查看。"""
    _ = if_match
    expected = deps.if_match(request)
    board_uuid = decode_id("board", board_id)
    confirm_fn = getattr(boards_service, "confirm_caliber", None)
    if confirm_fn is None:
        raise NotImplementedError("boards.service.confirm_caliber 尚未实现")
    result = confirm_fn(
        board_uuid,
        request.auth.id,
        caliber_id=caliber_id,
        basis_digest=body.basis_digest,
        expected_revision=expected,
    )
    if isinstance(result, dict):
        confirmation_id = result["confirmation_id"]
        revision = result["revision"]
    else:
        confirmation_id = result.confirmation_id
        revision = result.revision
    if not isinstance(confirmation_id, str):
        confirmation_id = encode_id("confirmation", confirmation_id)
    set_etag(response, revision)
    return {"confirmation_id": confirmation_id, "revision": revision}


# ---------------------------------------------------------------- 任务
@router.get(
    "/tasks/{id}",
    auth=user_auth,
    operation_id="get_task",
    summary="任务状态",
    response={200: TaskDetail, frozenset({401, 404}): Problem},
)
def get_task(request: HttpRequest, id: str):
    """对话、文件解析、结构读取和模型检测的任务都从这里查，只能看自己有权看的。"""
    return conv_service.get_task(request.auth, decode_id("task", id))


@router.post(
    "/tasks/{id}/cancel",
    auth=user_auth,
    operation_id="cancel_task",
    summary="取消任务",
    response={200: TaskDetail, frozenset({401, 403, 404, 409}): Problem},
)
def cancel_task(request: HttpRequest, id: str):
    """重复取消返回同样结果。已经完成或失败的返回 409 ``TASK_ALREADY_FINISHED``，附终态。"""
    return conv_service.cancel_task(request.auth, decode_id("task", id))


@router.post(
    "/tasks/{id}/retry",
    auth=user_auth,
    operation_id="retry_task",
    summary="从断点重试失败的任务",
    response={202: TaskDetail, frozenset({401, 403, 404, 409}): Problem},
)
def retry_task(request: HttpRequest, id: str):
    """不是失败状态，或会话已有其他活动任务，返回 409 ``STATE_CONFLICT``。"""
    return 202, conv_service.retry_task(request.auth, decode_id("task", id))
