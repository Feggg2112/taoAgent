"""多用户智能体路由：列出内置与本人智能体，个人智能体仅归属者可改删。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AIModel, PlatformAgent, User
from ..security import get_current_user

router = APIRouter(prefix="/api/platform/agents", tags=["platform-agents"])


class AgentUpsertRequest(BaseModel):
    """创建或更新智能体的请求载荷。"""

    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=1000)
    systemPrompt: str = Field(default="", max_length=8000)
    knowledge: list[str] = Field(default_factory=list)
    fieldAliases: dict[str, str] = Field(default_factory=dict)
    modelId: str = Field(default="", max_length=64)  # '' 跟随默认，'offline' 离线，否则系统模型 ID
    tools: list[str] = Field(default_factory=list)
    defaultPageSize: int = Field(default=20, ge=1, le=200)


def serialize_agent(row: PlatformAgent) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "systemPrompt": row.system_prompt,
        "knowledge": row.knowledge_json,
        "fieldAliases": row.field_aliases_json,
        "modelId": row.model_ref,
        "tools": row.tools_json,
        "defaultPageSize": row.default_page_size,
        "isBuiltin": row.is_builtin,
        "isActive": row.is_active,
        "createdAt": row.created_at.isoformat(),
    }


def resolve_model_ref(db: Session, model_ref: str) -> tuple[str, str | None]:
    """校验智能体绑定的系统模型引用（空或 offline 直接放行）。"""
    clean = model_ref.strip()
    if not clean or clean == "offline":
        return clean, None
    model = db.get(AIModel, clean)
    if not model or not model.is_active:
        raise HTTPException(400, "所选系统模型不存在或已停用")
    return model.id, model.id


@router.get("")
def list_agents(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """返回启用的系统内置智能体与当前用户自己的智能体。"""
    rows = db.scalars(
        select(PlatformAgent)
        .where(
            PlatformAgent.is_active.is_(True),
            or_(PlatformAgent.is_builtin.is_(True), PlatformAgent.owner_id == user.id),
        )
        .order_by(PlatformAgent.is_builtin.desc(), PlatformAgent.created_at.desc())
    ).all()
    return [serialize_agent(r) for r in rows]


@router.post("", status_code=201)
def create_personal_agent(
    body: AgentUpsertRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """创建当前用户私有的智能体。"""
    model_ref, model_id = resolve_model_ref(db, body.modelId)
    row = PlatformAgent(
        name=body.name.strip(),
        description=body.description.strip(),
        system_prompt=body.systemPrompt.strip(),
        knowledge_json=body.knowledge,
        field_aliases_json=body.fieldAliases,
        model_ref=model_ref,
        model_id=model_id,
        tools_json=body.tools,
        default_page_size=body.defaultPageSize,
        is_builtin=False,
        owner_id=user.id,
        is_active=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return serialize_agent(row)


@router.put("/{agent_id}")
def update_personal_agent(
    agent_id: str,
    body: AgentUpsertRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """更新本人私有智能体（内置或他人智能体一律拒绝）。"""
    row = db.get(PlatformAgent, agent_id)
    if not row or row.is_builtin or row.owner_id != user.id:
        raise HTTPException(404, "找不到个人智能体或无权编辑")
    model_ref, model_id = resolve_model_ref(db, body.modelId)
    row.name = body.name.strip()
    row.description = body.description.strip()
    row.system_prompt = body.systemPrompt.strip()
    row.knowledge_json = body.knowledge
    row.field_aliases_json = body.fieldAliases
    row.model_ref = model_ref
    row.model_id = model_id
    row.tools_json = body.tools
    row.default_page_size = body.defaultPageSize
    db.commit()
    db.refresh(row)
    return serialize_agent(row)


@router.delete("/{agent_id}")
def delete_personal_agent(
    agent_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """删除本人私有智能体。"""
    row = db.get(PlatformAgent, agent_id)
    if not row or row.is_builtin or row.owner_id != user.id:
        raise HTTPException(404, "找不到个人智能体或无权删除")
    db.delete(row)
    db.commit()
    return {"deleted": True}
