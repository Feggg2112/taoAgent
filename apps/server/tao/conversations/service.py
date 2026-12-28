"""会话、首发创建看板、后续消息、追问回答、问题状态与任务控制。

遵循《05 对话分析 · 技术》和《04 模型与助手 · 技术》：
- 业务会话只有当前所有者可访问，管理会话只有归本人所有且本人当前是管理员才可访问，其余一律 404；
- 首发（``POST /boards``）在同一个事务内写入幂等记录、看板、草稿、会话、消息和任务，
  并发重复提交只产生一个看板；
- 遵循全局加锁顺序 ``user_account → data_source → board → board_draft → conversation → task``。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.db import IntegrityError
from django.db.models import F
from django.db.models.functions import Now

from tao.accounts import service as accounts_service
from tao.accounts.service import CurrentUser
from tao.aiconfig.models import ModelEntry
from tao.boards import service as boards_service
from tao.boards.models import Board, BoardDraft, CaliberConfirmation
from tao.catalog.resolve import has_grant
from tao.common import idempotency, limits
from tao.common.db import atomic, lock, rows
from tao.common.errors import Problem
from tao.common.ids import encode_id, new_uuid, try_decode_id
from tao.common.pagination import decode_cursor, encode_cursor
from tao.conversations.models import Clarification, Conversation, Message, QuestionItem
from tao.definitions.analysis import ANALYSIS_SCHEMA
from tao.definitions.interaction import INTERACTION_SCHEMA
from tao.definitions.page import PAGE_SCHEMA
from tao.sources.models import DataSource, SourceFileContent
from tao.tasks import service as tasks_service
from tao.tasks.models import Task

_ACTIVE_TASK_STATUSES = ("queued", "running", "waiting_user", "waiting_admin")


# ---------------------------------------------------------------- 公共校验与序列化
def has_ai_scope(source_id: UUID) -> bool:
    """检查数据源是否存在至少一张已开放且允许 AI 使用的表及其字段。"""
    found = rows(
        "SELECT EXISTS ("
        "  SELECT 1"
        "  FROM catalog_table t"
        "  JOIN catalog_field f ON f.table_id = t.id"
        "  WHERE t.source_id = %s"
        "    AND t.is_open = true AND t.ai_visible = true AND NOT t.is_missing"
        "    AND f.is_open = true AND f.ai_visible = true AND NOT f.is_missing"
        ") AS ok",
        [source_id],
    )
    return bool(found and found[0]["ok"])


def _assistant_status(source_id: UUID) -> dict[str, Any]:
    if has_ai_scope(source_id):
        return {"available": True, "reason": None}
    return {"available": False, "reason": "AI_SCOPE_EMPTY"}


def _validate_text(text: str) -> str:
    if not text or not text.strip() or len(text) > limits.MESSAGE_MAX_CHARS:
        raise Problem("VALIDATION_FAILED", "消息内容不能为空且不能超过长度上限")
    return text


def _resolve_model_entry(model_ref: str) -> ModelEntry:
    """校验模型编号存在且模型与其供应商均已启用，否则抛 422。"""
    model_uuid = try_decode_id("model", model_ref)
    if model_uuid is None:
        raise Problem("VALIDATION_FAILED", "所选模型不存在或未启用")
    entry = ModelEntry.objects.select_related("provider").filter(id=model_uuid).first()
    if entry is None or not entry.is_enabled or not entry.provider.is_enabled:
        raise Problem("VALIDATION_FAILED", "所选模型不存在或未启用")
    return entry


def _default_enabled_model() -> ModelEntry | None:
    return (
        ModelEntry.objects.select_related("provider")
        .filter(is_default=True, is_enabled=True, provider__is_enabled=True)
        .first()
    )


def _validate_model_and_effort(
    *,
    model_ref: str | None,
    reasoning_effort: str | None,
    existing_model_id: UUID | None = None,
    model_specified: bool = True,
    effort_specified: bool = True,
) -> tuple[UUID | None, str | None]:
    """校验会话的模型与推理强度配置，返回规范化后的 ``(model_uuid, reasoning_effort)``。"""
    if model_specified:
        if model_ref is None:
            new_model_uuid: UUID | None = None
            effective_model = _default_enabled_model()
        else:
            effective_model = _resolve_model_entry(model_ref)
            new_model_uuid = effective_model.id
    else:
        new_model_uuid = existing_model_id
        effective_model = (
            ModelEntry.objects.select_related("provider")
            .filter(id=existing_model_id, is_enabled=True, provider__is_enabled=True)
            .first()
            if existing_model_id is not None
            else _default_enabled_model()
        )

    if effort_specified:
        if reasoning_effort is None:
            return new_model_uuid, None
        levels = list(effective_model.reasoning_levels or []) if effective_model is not None else []
        if effective_model is None or reasoning_effort not in levels:
            raise Problem("VALIDATION_FAILED", "当前模型不支持指定的推理强度")
        return new_model_uuid, reasoning_effort

    # 仅更换模型而省略推理强度时，若旧档位不被新模型支持则自动回退默认
    if reasoning_effort is not None and effective_model is not None:
        levels = list(effective_model.reasoning_levels or [])
        if reasoning_effort not in levels:
            return new_model_uuid, None
    elif reasoning_effort is not None and effective_model is None:
        return new_model_uuid, None
    return new_model_uuid, reasoning_effort


def get_owned_conversation(user: CurrentUser, conversation_id: UUID) -> Conversation:
    """读取并校验会话归属：业务会话只认所有者，管理会话须归本人且本人当前是管理员。"""
    conv = Conversation.objects.filter(id=conversation_id).first()
    if conv is None or conv.owner_id != user.id:
        raise Problem("NOT_FOUND")
    if conv.kind == "admin" and not user.is_admin:
        raise Problem("NOT_FOUND")
    return conv


def serialize_conversation(conv: Conversation) -> dict[str, Any]:
    """组装 ``ConversationDetail`` 响应字典。"""
    return {
        "id": encode_id("conversation", conv.id),
        "kind": conv.kind,
        "board_id": encode_id("board", conv.board_id) if conv.board_id else None,
        "source_id": encode_id("source", conv.source_id),
        "model_id": encode_id("model", conv.model_id) if conv.model_id else None,
        "reasoning_effort": conv.reasoning_effort,
        "assistant": _assistant_status(conv.source_id),
    }


def serialize_task(task: Task) -> dict[str, Any]:
    """组装 ``TaskDetail`` 响应字典。"""
    return {
        "id": encode_id("task", task.id),
        "kind": task.kind,
        "status": task.status,
        "stage": task.stage,
        "conversation_id": encode_id("conversation", task.conversation_id)
        if task.conversation_id
        else None,
        "source_id": encode_id("source", task.source_id) if task.source_id else None,
        "error_code": task.error_code,
        "result": task.result,
        "cancel_requested_at": task.cancel_requested_at,
        "created_at": task.created_at,
        "started_at": task.started_at,
        "finished_at": task.finished_at,
    }


def public_chunk(chunk: dict[str, Any]) -> dict[str, Any]:
    """调用方已核验会话归属。仅回环开发服务允许会话本人查看白名单调试记录。"""
    from django.conf import settings

    local = settings.ROOT_URLCONF == "tao.local_urls" and getattr(settings, "TAO_ENV", "") == "local"
    if chunk.get("type") == "data-process" and not local:
        return {**chunk, "data": {k: v for k, v in chunk["data"].items() if k != "debug"}}
    return chunk


def serialize_message(msg: Message) -> dict[str, Any]:
    """组装 ``ChatMessage`` 响应字典。"""
    return {
        "id": encode_id("message", msg.id),
        "role": msg.role,
        "status": msg.status,
        "parts": [public_chunk(part) for part in msg.parts or []],
        "task_id": encode_id("task", msg.task_id) if msg.task_id else None,
        "created_at": msg.created_at,
    }


def serialize_question(q: QuestionItem) -> dict[str, Any]:
    """组装 ``StreamQuestionItem`` 响应字典。"""
    cond = q.conditions if isinstance(q.conditions, dict) else {}
    window = cond.get("window")
    return {
        "id": encode_id("question", q.id),
        "text": q.original_text,
        "window": str(window) if window is not None else None,
        "status": q.status,
        "reason": q.status_reason,
    }


def _unpack_clarification_options(raw: Any) -> tuple[list[dict[str, Any]], bool]:
    """兼容 ``options`` 既可存选项列表也可存带 ``free_text`` 开关的字典结构。"""
    if isinstance(raw, dict):
        items = raw.get("options") if isinstance(raw.get("options"), list) else raw.get("items")
        free_text = bool(raw.get("free_text", True))
        return list(items or []), free_text
    if isinstance(raw, list):
        return list(raw), True
    return [], True


def _serialize_clarification_option(opt: dict[str, Any]) -> dict[str, Any]:
    """剥离仅服务端使用的口径确认元数据，只保留契约声明的三个字段。"""
    raw_lines = opt.get("lines") or []
    lines = [
        {
            "item": str(line["item"]),
            "text": str(line["text"]),
            **(
                {"changed_from": line["changed_from"]}
                if line.get("changed_from") is not None
                else {}
            ),
        }
        for line in raw_lines
    ]
    return {
        "id": str(opt["id"]),
        "label": str(opt["label"]),
        "lines": lines,
    }


def serialize_clarification(clar: Clarification) -> dict[str, Any]:
    """组装 ``OpenClarification`` 响应字典。"""
    raw_options, free_text = _unpack_clarification_options(clar.options)
    return {
        "id": encode_id("clarification", clar.id),
        "kind": clar.kind,
        "prompt": clar.prompt,
        "options": [_serialize_clarification_option(opt) for opt in raw_options],
        "free_text": free_text,
        "status": clar.status,
        "question_ids": [encode_id("question", qid) for qid in (clar.question_ids or [])],
    }


def _initial_board_title(text: str) -> str:
    """看板初始标题取首条消息折叠空白后的前 40 字。"""
    compact = " ".join(text.split())
    return (compact or text)[:40]


def _create_board_and_draft(
    owner_id: UUID, source: DataSource, title: str, *, board_id: UUID
) -> Board:
    """优先调用 ``boards.service.create_board``；在看板模块尚未实现前于同一事务内兜底建空草稿。"""
    try:
        return boards_service.create_board(owner_id, source.id, title, board_id=board_id)
    except NotImplementedError:
        board = Board.objects.create(
            id=board_id,
            owner_id=owner_id,
            source_id=source.id,
            title=title,
        )
        file_version_id: UUID | None = None
        if source.kind in ("excel", "csv") and source.current_file_version_id is not None:
            if SourceFileContent.objects.filter(
                file_version_id=source.current_file_version_id
            ).exists():
                file_version_id = source.current_file_version_id
        BoardDraft.objects.create(
            board_id=board.id,
            revision=1,
            structure_id=source.current_structure_id,
            file_version_id=file_version_id,
            checked_file_version_id=file_version_id,
            analysis={
                "schema": ANALYSIS_SCHEMA,
                "timezone": source.timezone,
                "calibers": [],
                "plans": [],
            },
            page={"schema": PAGE_SCHEMA, "pages": [], "panels": []},
            interaction={"schema": INTERACTION_SCHEMA, "variables": [], "rules": []},
            updated_by_kind="user",
        )
        return board


# ---------------------------------------------------------------- 首发与会话管理
def first_send(
    user: CurrentUser,
    *,
    source_id: UUID,
    client_message_id: UUID,
    text: str,
    model_id: str | None = None,
    reasoning_effort: str | None = None,
) -> tuple[int, dict[str, str]]:
    """首发：在同一个事务里去重并创建看板、草稿、会话、消息和任务。

    首次返回 ``(201, payload)``，相同 ``client_message_id`` 且正文/来源一致返回 ``(200, payload)``，
    内容不一致返回 422 ``IDEMPOTENCY_MISMATCH``。来源未授权返回 404，维护中返回 503 ``SOURCE_PAUSED``
    且不创建任何记录。无可用模型或无 AI 范围仍照常创建，由后台任务说明原因。
    """
    _validate_text(text)
    model_uuid, clean_effort = _validate_model_and_effort(
        model_ref=model_id,
        reasoning_effort=reasoning_effort,
        model_specified=model_id is not None,
        effort_specified=reasoning_effort is not None,
    )

    idem_body = {
        "source_id": str(source_id),
        "text": text,
        "model_id": str(model_uuid) if model_uuid else None,
        "reasoning_effort": clean_effort,
    }
    idem_key = str(client_message_id)

    with atomic():
        # 严格遵循 user_account → data_source 加锁顺序
        accounts_service.assert_active(user.id)
        source = lock(DataSource, source_id, share=True)
        if (
            source.deleted_at is not None
            or source.status == "draft"
            or source.current_structure_id is None
            or not has_grant(source_id, user.id)
        ):
            raise Problem("NOT_FOUND")
        if source.status == "maintenance":
            raise Problem("SOURCE_PAUSED")

        replay = idempotency.claim(
            user.id,
            "first_send",
            idem_key,
            idem_body,
            status_code=201,
        )
        if replay is not None:
            return 200, dict(replay.response)

        board_id = new_uuid()
        conv_id = new_uuid()
        msg_id = new_uuid()

        _create_board_and_draft(user.id, source, _initial_board_title(text), board_id=board_id)
        Conversation.objects.create(
            id=conv_id,
            kind="business",
            board_id=board_id,
            source_id=source_id,
            owner_id=user.id,
            next_seq=2,
            model_id=model_uuid,
            reasoning_effort=clean_effort,
        )
        task = tasks_service.enqueue(
            "business_turn",
            created_by=user.id,
            conversation_id=conv_id,
            source_id=source_id,
        )
        Message.objects.create(
            id=msg_id,
            conversation_id=conv_id,
            seq=1,
            role="user",
            client_message_id=client_message_id,
            task_id=task.id,
            status="complete",
            parts=[{"type": "text", "text": text}],
        )

        payload = {
            "board_id": encode_id("board", board_id),
            "conversation_id": encode_id("conversation", conv_id),
            "message_id": encode_id("message", msg_id),
            "task_id": encode_id("task", task.id),
        }
        idempotency.complete(user.id, "first_send", idem_key, payload, status_code=201)
        return 201, payload


def get_admin_conversation(user: CurrentUser, source_id: UUID) -> dict[str, Any]:
    """返回管理员本人在指定平台来源的数据源助手会话，首次访问时自动创建。"""
    if not user.is_admin:
        raise Problem("FORBIDDEN")

    existing = Conversation.objects.filter(
        kind="admin", owner_id=user.id, source_id=source_id, closed_at__isnull=True
    ).first()
    if existing is not None:
        source = DataSource.objects.filter(
            id=source_id, scope="platform", deleted_at__isnull=True
        ).first()
        if source is None:
            raise Problem("NOT_FOUND")
        return serialize_conversation(existing)

    with atomic():
        accounts_service.assert_active(user.id)
        source = lock(DataSource, source_id, share=True)
        if source.deleted_at is not None or source.scope != "platform":
            raise Problem("NOT_FOUND")
        try:
            with atomic():
                conv = Conversation.objects.create(
                    kind="admin",
                    board_id=None,
                    source_id=source_id,
                    owner_id=user.id,
                    next_seq=1,
                )
        except IntegrityError as exc:
            diag = getattr(exc.__cause__, "diag", None)
            if diag is None or diag.constraint_name != "conversation_ix24":
                raise
            conv = Conversation.objects.get(
                kind="admin", owner_id=user.id, source_id=source_id, closed_at__isnull=True
            )
        return serialize_conversation(conv)


def update_conversation(
    user: CurrentUser,
    conversation_id: UUID,
    *,
    fields_set: set[str],
    model_id: str | None = None,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    """更新本会话的模型和推理强度。省略的字段不改，显式传 ``null`` 恢复默认。"""
    preview = get_owned_conversation(user, conversation_id)

    with atomic():
        accounts_service.assert_active(user.id)
        if preview.board_id is not None:
            board = lock(Board, preview.board_id, share=True)
            if board.owner_id != user.id:
                raise Problem("NOT_FOUND")
            if board.archived_at is not None:
                raise Problem("BOARD_ARCHIVED")
        conv = lock(Conversation, conversation_id)
        if conv.owner_id != user.id or (conv.kind == "admin" and not user.is_admin):
            raise Problem("NOT_FOUND")
        if conv.closed_at is not None:
            raise Problem("STATE_CONFLICT", "该会话已关闭，不能修改设置")

        model_specified = "model_id" in fields_set
        effort_specified = "reasoning_effort" in fields_set
        new_model_uuid, new_effort = _validate_model_and_effort(
            model_ref=model_id,
            reasoning_effort=reasoning_effort if effort_specified else conv.reasoning_effort,
            existing_model_id=conv.model_id,
            model_specified=model_specified,
            effort_specified=effort_specified,
        )
        Conversation.objects.filter(id=conv.id).update(
            model_id=new_model_uuid,
            reasoning_effort=new_effort,
            updated_at=Now(),
        )
        conv.model_id = new_model_uuid
        conv.reasoning_effort = new_effort
        return serialize_conversation(conv)


# ---------------------------------------------------------------- 消息、追问与问题
def _restore_result_labels(
    items: list[dict[str, Any]], conv: Conversation, user: CurrentUser
) -> None:
    """只投影同一会话、当前授权版本、已核验工具结果的输出标题，绝不读取原始参数和结果行。"""
    refs = [p["data"] for m in items for p in m["parts"] if p.get("type") == "data-result"]
    if not refs:
        return
    if not conv.board_id or not has_grant(conv.source_id, user.id):
        for ref in refs:
            ref.pop("label", None)
        return
    missing = [ref for ref in refs if not ref.get("label")]
    if not missing:
        return
    labels = rows(
        """
        SELECT msg->'payload'->>'execution_id' AS execution_ref,
               col->>'id' AS output_ref, col->>'label' AS label
        FROM agent_checkpoint cp
        JOIN data_source s ON s.id=%s AND cp.ai_scope_epoch=s.ai_scope_epoch
         AND cp.grant_epoch=s.grant_epoch AND cp.structure_id=s.current_structure_id
        CROSS JOIN LATERAL jsonb_array_elements(cp.model_messages) msg
        CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(msg->'payload'->'outputs')='array'
         THEN msg->'payload'->'outputs' ELSE '[]'::jsonb END) col
        WHERE cp.conversation_id=%s AND msg->>'kind'='tool_result' AND msg->>'tool_name'='submit_plan'
         AND msg->'payload'->'verified'='true'::jsonb AND msg->'payload'->>'execution_id'=ANY(%s)
        """,
        [conv.source_id, conv.id, list({ref["execution_id"] for ref in missing})],
    )
    by_output = {(r["execution_ref"], r["output_ref"]): r["label"] for r in labels}
    for ref in missing:
        ref["label"] = by_output.get((ref["execution_id"], ref["output_id"]))


def list_messages(
    user: CurrentUser,
    conversation_id: UUID,
    *,
    before: str | None = None,
    limit: int = limits.PAGE_DEFAULT,
) -> dict[str, Any]:
    """按时间正序分页读取历史消息，并附当前会话详情、问题清单、未回答追问和最近任务。"""
    conv = get_owned_conversation(user, conversation_id)
    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "conversation_messages", "user": user.id, "conversation": conv.id}
    before_seq = int(decode_cursor(before, bind=bind)) if before else None

    qs = Message.objects.filter(conversation_id=conv.id)
    if before_seq is not None:
        qs = qs.filter(seq__lt=before_seq)
    fetched = list(qs.order_by("-seq")[: limit + 1])
    more = len(fetched) > limit
    page_items = list(reversed(fetched[:limit]))
    next_cursor = encode_cursor(page_items[0].seq, bind=bind) if (more and page_items) else None

    questions = [
        serialize_question(q)
        for q in QuestionItem.objects.filter(conversation_id=conv.id).order_by("position", "id")
    ]
    clarifications = [
        serialize_clarification(c)
        for c in Clarification.objects.filter(conversation_id=conv.id, status="open").order_by(
            "created_at", "id"
        )
    ]
    latest_task = (
        Task.objects.filter(conversation_id=conv.id).order_by("-created_at", "-id").first()
    )

    # 历史消息中的事件快照可能仍为 open，以追问表的当前状态为准，原始消息保持不变。
    items = [serialize_message(m) for m in page_items]
    _restore_result_labels(items, conv, user)
    cards = [
        part for item in items for part in item["parts"] if part.get("type") == "data-clarification"
    ]
    if cards:
        ids = [
            uid for part in cards if (uid := try_decode_id("clarification", part.get("id") or ""))
        ]
        statuses = {
            encode_id("clarification", c.id): c.status
            for c in Clarification.objects.filter(conversation_id=conv.id, id__in=ids)
        }
        for card in cards:
            card["data"] = {**card["data"], "status": statuses.get(card.get("id"), "cancelled")}

    return {
        "items": items,
        "next_cursor": next_cursor,
        "conversation": serialize_conversation(conv),
        "questions": questions,
        "clarifications": clarifications,
        "task": serialize_task(latest_task) if latest_task is not None else None,
    }


def send_message(
    user: CurrentUser,
    conversation_id: UUID,
    *,
    client_message_id: UUID,
    text: str,
) -> dict[str, str]:
    """发送后续消息。

    按 ``client_message_id`` 幂等去重；无活动任务时新建，等待中唤醒，执行中挂入当前任务待读。
    看板已归档返回 409 ``BOARD_ARCHIVED``，来源无 AI 范围返回 409 ``AI_SCOPE_EMPTY``。
    """
    _validate_text(text)
    preview = get_owned_conversation(user, conversation_id)

    with atomic():
        accounts_service.assert_active(user.id)
        source = lock(DataSource, preview.source_id, share=True)
        if preview.board_id is not None:
            board = lock(Board, preview.board_id, share=True)
            if board.owner_id != user.id:
                raise Problem("NOT_FOUND")
            if board.archived_at is not None:
                raise Problem("BOARD_ARCHIVED")
        conv = lock(Conversation, conversation_id)
        if conv.owner_id != user.id or (conv.kind == "admin" and not user.is_admin):
            raise Problem("NOT_FOUND")
        if conv.closed_at is not None:
            raise Problem("STATE_CONFLICT", "该会话已关闭，仅可查看历史")
        if source.deleted_at is not None:
            raise Problem("NOT_FOUND")

        # 先检查 client_message_id 幂等重放
        existing = Message.objects.filter(
            conversation_id=conv.id, client_message_id=client_message_id
        ).first()
        if existing is not None:
            prev_text = (
                existing.parts[0].get("text")
                if existing.parts and isinstance(existing.parts[0], dict)
                else None
            )
            if prev_text != text:
                raise Problem("IDEMPOTENCY_MISMATCH")
            if existing.task_id is None:
                raise Problem("STATE_CONFLICT", "原消息未关联任务")
            return {
                "message_id": encode_id("message", existing.id),
                "task_id": encode_id("task", existing.task_id),
            }

        if conv.kind == "business" and not has_grant(conv.source_id, user.id):
            raise Problem("ACCESS_REVOKED")
        if not has_ai_scope(conv.source_id):
            raise Problem("AI_SCOPE_EMPTY")

        active = (
            Task.objects.select_for_update()
            .filter(conversation_id=conv.id, status__in=_ACTIVE_TASK_STATUSES)
            .first()
        )
        if active is None:
            task_kind = "business_turn" if conv.kind == "business" else "admin_turn"
            active = tasks_service.enqueue(
                task_kind,
                created_by=user.id,
                conversation_id=conv.id,
                source_id=conv.source_id,
            )
        elif active.status in ("waiting_user", "waiting_admin"):
            tasks_service.wake(active.id)

        seq = conv.next_seq
        Conversation.objects.filter(id=conv.id).update(next_seq=F("next_seq") + 1, updated_at=Now())
        msg = Message.objects.create(
            conversation_id=conv.id,
            seq=seq,
            role="user",
            client_message_id=client_message_id,
            task_id=active.id,
            status="complete",
            parts=[{"type": "text", "text": text}],
        )
        return {
            "message_id": encode_id("message", msg.id),
            "task_id": encode_id("task", active.id),
        }


def answer_clarification(
    user: CurrentUser,
    clarification_id: UUID,
    *,
    client_message_id: UUID,
    option_id: str | None = None,
    text: str | None = None,
) -> dict[str, Any]:
    """回答追问。相同回答幂等返回 200，不同内容或追问已作废返回 409 ``STATE_CONFLICT``。"""
    if (option_id is None) == (text is None):
        raise Problem("VALIDATION_FAILED", "option_id 和 text 必须且只能有一个")
    if text is not None:
        _validate_text(text)

    clar_preview = Clarification.objects.filter(id=clarification_id).first()
    if clar_preview is None:
        raise Problem("NOT_FOUND")
    conv_preview = get_owned_conversation(user, clar_preview.conversation_id)

    with atomic():
        accounts_service.assert_active(user.id)
        draft: BoardDraft | None = None
        if conv_preview.board_id is not None:
            board = lock(Board, conv_preview.board_id, share=True)
            if board.owner_id != user.id:
                raise Problem("NOT_FOUND")
            if board.archived_at is not None:
                raise Problem("BOARD_ARCHIVED")
            draft = lock(BoardDraft, conv_preview.board_id, share=True)
        conv = lock(Conversation, conv_preview.id)
        if conv.owner_id != user.id or (conv.kind == "admin" and not user.is_admin):
            raise Problem("NOT_FOUND")
        if conv.closed_at is not None:
            raise Problem("STATE_CONFLICT", "该会话已关闭，不能回答追问")

        clar = lock(Clarification, clarification_id)
        raw_options, free_text = _unpack_clarification_options(clar.options)

        matched_option: dict[str, Any] | None = None
        if option_id is not None:
            matched_option = next(
                (opt for opt in raw_options if str(opt.get("id")) == option_id), None
            )
            if matched_option is None:
                raise Problem("VALIDATION_FAILED", "所选选项不存在")
            submitted: dict[str, Any] = {"option_id": option_id}
            msg_text = str(matched_option.get("label") or option_id)
        else:
            assert text is not None
            if not free_text:
                raise Problem("VALIDATION_FAILED", "该追问不支持自由填写")
            submitted = {"text": text}
            msg_text = text

        if clar.status == "cancelled":
            raise Problem("STATE_CONFLICT", "该追问已作废")

        if clar.status == "answered":
            if clar.answer != submitted:
                raise Problem("STATE_CONFLICT", "该追问已经用其他内容回答")
            existing_msg = (
                Message.objects.filter(
                    conversation_id=conv.id, client_message_id=client_message_id
                ).first()
                or Message.objects.filter(
                    conversation_id=conv.id, role="user", task_id=clar.task_id
                )
                .order_by("-seq")
                .first()
            )
            if existing_msg is None:
                raise Problem("STATE_CONFLICT", "找不到已记录的回答消息")
            return {
                "message": serialize_message(existing_msg),
                "task_id": encode_id("task", existing_msg.task_id or clar.task_id),
            }

        # status == "open"：防 client_message_id 与会话内其他消息冲突
        dup_msg = Message.objects.filter(
            conversation_id=conv.id, client_message_id=client_message_id
        ).first()
        if dup_msg is not None:
            raise Problem("IDEMPOTENCY_MISMATCH")

        Clarification.objects.filter(id=clar.id).update(
            status="answered",
            answer=submitted,
            answered_id=user.id,
            answered_at=Now(),
        )

        # 口径类选项附带服务端生成的计算说明和指纹时，选中即追加一条口径确认记录
        confirmations = (
            (matched_option.get("confirmations") or [matched_option]) if matched_option else []
        )
        for option in confirmations:
            if not (conv.board_id and draft and option.get("caliber_id") and option.get("basis")):
                continue
            CaliberConfirmation.objects.create(
                board_id=conv.board_id,
                caliber_id=str(option["caliber_id"]),
                draft_revision=draft.revision,
                plan_ids=list(option.get("plan_ids") or []),
                summary=list(option.get("lines") or []),
                basis=dict(option["basis"]),
                clarification_id=clar.id,
                confirmed_id=user.id,
            )

        task = lock(Task, clar.task_id)
        if task.status in ("waiting_user", "waiting_admin"):
            tasks_service.wake(task.id)
            target_task_id = task.id
        elif task.status in ("queued", "running"):
            target_task_id = task.id
        else:
            active = Task.objects.filter(
                conversation_id=conv.id, status__in=_ACTIVE_TASK_STATUSES
            ).first()
            if active is not None:
                if active.status in ("waiting_user", "waiting_admin"):
                    tasks_service.wake(active.id)
                target_task_id = active.id
            else:
                new_task = tasks_service.enqueue(
                    "business_turn" if conv.kind == "business" else "admin_turn",
                    created_by=user.id,
                    conversation_id=conv.id,
                    source_id=conv.source_id,
                )
                target_task_id = new_task.id

        seq = conv.next_seq
        Conversation.objects.filter(id=conv.id).update(next_seq=F("next_seq") + 1, updated_at=Now())
        msg = Message.objects.create(
            conversation_id=conv.id,
            seq=seq,
            role="user",
            client_message_id=client_message_id,
            task_id=target_task_id,
            status="complete",
            parts=[{"type": "text", "text": msg_text}],
        )
        return {
            "message": serialize_message(msg),
            "task_id": encode_id("task", target_task_id),
        }


def update_question(
    user: CurrentUser,
    question_id: UUID,
    *,
    excluded: bool,
) -> dict[str, Any]:
    """切换问题的“本轮不处理”状态；恢复处理时按需唤醒或新建任务。"""
    q_preview = QuestionItem.objects.filter(id=question_id).first()
    if q_preview is None:
        raise Problem("NOT_FOUND")
    conv_preview = get_owned_conversation(user, q_preview.conversation_id)

    with atomic():
        accounts_service.assert_active(user.id)
        if conv_preview.board_id is not None:
            board = lock(Board, conv_preview.board_id, share=True)
            if board.owner_id != user.id:
                raise Problem("NOT_FOUND")
            if board.archived_at is not None:
                raise Problem("BOARD_ARCHIVED")
        conv = lock(Conversation, conv_preview.id)
        if conv.owner_id != user.id or (conv.kind == "admin" and not user.is_admin):
            raise Problem("NOT_FOUND")
        if conv.closed_at is not None:
            raise Problem("STATE_CONFLICT", "该会话已关闭，不能修改问题状态")

        q = lock(QuestionItem, question_id)
        if q.status in ("answered", "terminated"):
            raise Problem("STATE_CONFLICT", "已完成或已终止的问题不能修改处理状态")

        if excluded:
            if q.status == "excluded":
                return {"question": serialize_question(q), "task_id": None}
            QuestionItem.objects.filter(id=q.id).update(
                status="excluded", status_reason=None, updated_at=Now()
            )
            q.status = "excluded"
            q.status_reason = None
            return {"question": serialize_question(q), "task_id": None}

        # excluded == False：恢复处理
        if q.status != "excluded":
            active = Task.objects.filter(
                conversation_id=conv.id, status__in=_ACTIVE_TASK_STATUSES
            ).first()
            return {
                "question": serialize_question(q),
                "task_id": encode_id("task", active.id) if active is not None else None,
            }

        QuestionItem.objects.filter(id=q.id).update(
            status="pending", status_reason=None, updated_at=Now()
        )
        q.status = "pending"
        q.status_reason = None

        active = (
            Task.objects.select_for_update()
            .filter(conversation_id=conv.id, status__in=_ACTIVE_TASK_STATUSES)
            .first()
        )
        if active is None:
            task_kind = "business_turn" if conv.kind == "business" else "admin_turn"
            active = tasks_service.enqueue(
                task_kind,
                created_by=user.id,
                conversation_id=conv.id,
                source_id=conv.source_id,
            )
        elif active.status in ("waiting_user", "waiting_admin"):
            tasks_service.wake(active.id)

        return {
            "question": serialize_question(q),
            "task_id": encode_id("task", active.id),
        }


# ---------------------------------------------------------------- 任务查询与控制
def _authorize_task(user: CurrentUser, task_id: UUID) -> tuple[Task, Conversation | None]:
    """核对当前用户是否有权查看/操作指定任务，无权一律返回 404。"""
    task = Task.objects.filter(id=task_id).first()
    if task is None:
        raise Problem("NOT_FOUND")
    if task.kind in ("business_turn", "admin_turn"):
        if task.conversation_id is None:
            raise Problem("NOT_FOUND")
        conv = get_owned_conversation(user, task.conversation_id)
        return task, conv
    if task.kind in ("introspect", "model_probe"):
        if not user.is_admin:
            raise Problem("NOT_FOUND")
        return task, None
    if task.kind == "file_parse":
        if task.source_id is None:
            raise Problem("NOT_FOUND")
        source = DataSource.objects.filter(id=task.source_id).first()
        if source is None:
            raise Problem("NOT_FOUND")
        if source.scope == "platform":
            if not user.is_admin:
                raise Problem("NOT_FOUND")
        elif source.owner_id != user.id:
            raise Problem("NOT_FOUND")
        return task, None
    raise Problem("NOT_FOUND")


def get_task(user: CurrentUser, task_id: UUID) -> dict[str, Any]:
    """查询本人有权查看的任务状态。"""
    task, _ = _authorize_task(user, task_id)
    return serialize_task(task)


def cancel_task(user: CurrentUser, task_id: UUID) -> dict[str, Any]:
    """取消本人有权操作的任务。已取消再次取消返回 200，终态返回 409 ``TASK_ALREADY_FINISHED``。"""
    task, _ = _authorize_task(user, task_id)
    with atomic():
        accounts_service.assert_active(user.id)
        updated = tasks_service.cancel(task.id)
    return serialize_task(updated)


def retry_task(user: CurrentUser, task_id: UUID) -> dict[str, Any]:
    """从断点重试失败的任务。看板已归档返回 409 ``BOARD_ARCHIVED``。"""
    task, conv = _authorize_task(user, task_id)
    with atomic():
        accounts_service.assert_active(user.id)
        if conv is not None:
            if conv.closed_at is not None:
                raise Problem("STATE_CONFLICT", "该会话已关闭，不能重试任务")
            if conv.board_id is not None:
                board = lock(Board, conv.board_id, share=True)
                if board.owner_id != user.id:
                    raise Problem("NOT_FOUND")
                if board.archived_at is not None:
                    raise Problem("BOARD_ARCHIVED")
        updated = tasks_service.retry(task.id)
    return serialize_task(updated)
