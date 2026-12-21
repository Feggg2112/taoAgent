"""看板多段对话会话与消息持久化路由，支持基于最新草稿的 AI/离线增量规划。"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..dashboard_planner import make_conversation_title, plan_dashboard_change
from ..db import get_db
from ..models import Conversation, Dashboard, Message, User
from ..security import get_current_user

router = APIRouter(tags=["conversations"])


class CreateConversationRequest(BaseModel):
    """在指定看板下新建对话会话。"""

    title: str = Field(default="新对话", min_length=1, max_length=255)
    agentId: str | None = Field(default=None, max_length=64)


class RenameConversationRequest(BaseModel):
    """原地重命名对话会话。"""

    title: str = Field(min_length=1, max_length=255)


class SendConversationMessageRequest(BaseModel):
    """发送自然语言指令并基于当前看板草稿执行增量规划。"""

    content: str = Field(min_length=1, max_length=5000)
    activePageId: str | None = Field(default=None, max_length=64)
    agentId: str | None = Field(default=None, max_length=64)
    currentSchema: dict[str, Any] | None = None
    applyToDraft: bool = False
    expectedRevision: int | None = Field(default=None, ge=1)


def _serialize_conversation(row: Conversation) -> dict:
    return {
        "id": row.id,
        "dashboardId": row.dashboard_id,
        "title": row.title,
        "agentId": row.agent_id,
        "createdAt": row.created_at.isoformat(),
        "updatedAt": row.updated_at.isoformat(),
    }


def _serialize_message(row: Message) -> dict:
    return {
        "id": row.id,
        "conversationId": row.conversation_id,
        "role": row.role,
        "content": row.content,
        "patch": row.patch_json,
        "appliedRevision": row.applied_revision,
        "createdAt": row.created_at.isoformat(),
    }


def _get_owned_dashboard(db: Session, dashboard_id: str, user: User) -> Dashboard:
    row = db.get(Dashboard, dashboard_id)
    if not row or row.owner_id != user.id:
        raise HTTPException(404, "找不到看板或无权访问")
    return row


def _get_owned_conversation(db: Session, conversation_id: str, user: User) -> Conversation:
    row = db.get(Conversation, conversation_id)
    if not row or row.owner_id != user.id:
        raise HTTPException(404, "找不到对话会话或无权访问")
    return row


@router.get("/api/dashboards/{dashboard_id}/conversations")
def list_dashboard_conversations(
    dashboard_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """列出当前用户指定看板的全部对话会话（按最近更新时间倒序）。"""
    _get_owned_dashboard(db, dashboard_id, user)
    rows = db.scalars(
        select(Conversation)
        .where(Conversation.owner_id == user.id, Conversation.dashboard_id == dashboard_id)
        .order_by(Conversation.updated_at.desc())
    ).all()
    return [_serialize_conversation(r) for r in rows]


@router.post("/api/dashboards/{dashboard_id}/conversations", status_code=201)
def create_dashboard_conversation(
    dashboard_id: str,
    body: CreateConversationRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """在当前用户看板下开启新对话会话。"""
    _get_owned_dashboard(db, dashboard_id, user)
    row = Conversation(
        owner_id=user.id,
        dashboard_id=dashboard_id,
        title=body.title.strip() or "新对话",
        agent_id=body.agentId or None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _serialize_conversation(row)


@router.patch("/api/conversations/{conversation_id}")
def rename_conversation(
    conversation_id: str,
    body: RenameConversationRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """原地重命名本人对话会话。"""
    row = _get_owned_conversation(db, conversation_id, user)
    row.title = body.title.strip()
    db.commit()
    db.refresh(row)
    return _serialize_conversation(row)


@router.delete("/api/conversations/{conversation_id}")
def delete_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """删除本人对话会话及其关联消息。"""
    row = _get_owned_conversation(db, conversation_id, user)
    db.delete(row)
    db.commit()
    return {"deleted": True}


@router.get("/api/conversations/{conversation_id}/messages")
def list_conversation_messages(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """按时间正序返回本人会话的全部历史消息。"""
    _get_owned_conversation(db, conversation_id, user)
    rows = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc())
    ).all()
    return [_serialize_message(r) for r in rows]


@router.post("/api/conversations/{conversation_id}/messages")
async def send_conversation_message(
    conversation_id: str,
    body: SendConversationMessageRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """发送用户消息并调用看板增量规划引擎；模型失败直接报错且保留原草稿。"""
    conv = _get_owned_conversation(db, conversation_id, user)
    dash = db.get(Dashboard, conv.dashboard_id) if conv.dashboard_id else None
    if dash and dash.owner_id != user.id:
        raise HTTPException(404, "关联看板不存在或无权访问")

    base_schema = (
        body.currentSchema
        if body.currentSchema is not None
        else (dash.draft_schema_json if dash else None)
    )
    if not isinstance(base_schema, dict):
        raise HTTPException(400, "缺少可用的看板草稿协议")

    # 首条消息自动提炼会话标题
    existing_count = len(
        db.scalars(select(Message.id).where(Message.conversation_id == conv.id)).all()
    )
    if existing_count == 0 and conv.title == "新对话":
        conv.title = make_conversation_title(body.content)

    user_msg = Message(
        conversation_id=conv.id,
        role="user",
        content=body.content.strip(),
    )
    db.add(user_msg)
    db.flush()

    try:
        plan_res = await plan_dashboard_change(
            db,
            user,
            schema=base_schema,
            active_page_id=body.activePageId,
            question=body.content,
            agent_id=body.agentId or conv.agent_id,
        )
    except HTTPException as exc:
        # 记录错误消息便于追溯，不覆盖草稿也不自动回退离线
        err_msg = Message(
            conversation_id=conv.id,
            role="error",
            content=str(exc.detail),
        )
        db.add(err_msg)
        db.commit()
        raise

    applied_rev: int | None = None
    next_schema = plan_res.get("schema")
    if next_schema is not None and body.applyToDraft and dash is not None:
        if body.expectedRevision is not None and dash.revision != body.expectedRevision:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "message": "看板已在其他窗口被更新，请先确认最新内容后再应用对话修改",
                    "currentRevision": dash.revision,
                },
            )
        dash.draft_schema_json = next_schema
        dash.revision += 1
        applied_rev = dash.revision

    reply_text = plan_res.get("clarify") or plan_res.get("summary") or "已完成处理。"
    assistant_msg = Message(
        conversation_id=conv.id,
        role="assistant",
        content=reply_text,
        patch_json={"themeAction": plan_res.get("themeAction")}
        if plan_res.get("themeAction")
        else None,
        applied_revision=applied_rev,
    )
    db.add(assistant_msg)
    db.commit()
    db.refresh(conv)
    db.refresh(user_msg)
    db.refresh(assistant_msg)

    return {
        "conversation": _serialize_conversation(conv),
        "userMessage": _serialize_message(user_msg),
        "assistantMessage": _serialize_message(assistant_msg),
        "schema": next_schema,
        "clarify": plan_res.get("clarify"),
        "summary": plan_res.get("summary"),
        "themeAction": plan_res.get("themeAction"),
        "revision": dash.revision if dash else None,
    }
