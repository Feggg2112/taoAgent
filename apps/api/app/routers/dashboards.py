"""多页看板协议元数据、独立服务端复验与个人看板草稿 CRUD 路由（含乐观锁冲突检测）。"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..dashboard_protocol import (
    COMPONENT_REGISTRY,
    GRID_COLUMNS,
    PROTOCOL_VERSION,
    export_dashboard_json_schema,
    validate_dashboard_schema,
)
from ..db import get_db
from ..models import Dashboard, DashboardShare, DashboardVersion, User
from ..security import get_current_user

router = APIRouter(prefix="/api/dashboards", tags=["dashboards"])


class ValidateDashboardRequest(BaseModel):
    """看板页面协议服务端复验请求体。"""

    schemaData: dict[str, Any] = Field(alias="schema")

    model_config = {"populate_by_name": True}


class CreateDashboardRequest(BaseModel):
    """新建看板草稿请求体。"""

    title: str = Field(min_length=1, max_length=255)
    schemaData: dict[str, Any] | None = Field(default=None, alias="schema")
    themeAccent: str = Field(default="violet", max_length=32)
    themeAppearance: str = Field(default="light", max_length=16)

    model_config = {"populate_by_name": True}


class UpdateDashboardRequest(BaseModel):
    """保存看板草稿请求体（支持乐观锁 ``expectedRevision`` 防静默覆盖）。"""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    schemaData: dict[str, Any] | None = Field(default=None, alias="schema")
    expectedRevision: int = Field(ge=1)
    themeAccent: str | None = Field(default=None, max_length=32)
    themeAppearance: str | None = Field(default=None, max_length=16)

    model_config = {"populate_by_name": True}


def _default_blank_schema(title: str) -> dict[str, Any]:
    """生成合法的空白单页默认协议结构。"""
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "title": title.strip() or "未命名看板",
        "defaultDatasetId": None,
        "fixedFilters": [],
        "pages": [
            {
                "id": "page-1",
                "name": "总览",
                "columns": GRID_COLUMNS,
                "nodes": [],
            }
        ],
    }


def _publish_status(db: Session, row: Dashboard) -> str:
    """推导看板发布状态：``unpublished`` / ``published`` / ``published_with_draft``。"""
    if not row.published_version_id:
        return "unpublished"
    ver = db.get(DashboardVersion, row.published_version_id)
    if not ver:
        return "unpublished"
    if ver.schema_json == row.draft_schema_json:
        return "published"
    return "published_with_draft"


def serialize_dashboard(db: Session, row: Dashboard, *, include_schema: bool = True) -> dict:
    """序列化看板对象，附带发布状态与有效分享数量供列表与删除提示使用。"""
    active_shares = len(
        db.scalars(
            select(DashboardShare.id).where(
                DashboardShare.dashboard_id == row.id,
                DashboardShare.revoked_at.is_(None),
            )
        ).all()
    )
    payload: dict[str, Any] = {
        "id": row.id,
        "title": row.title,
        "protocolVersion": row.protocol_version,
        "revision": row.revision,
        "publishedVersionId": row.published_version_id,
        "publishStatus": _publish_status(db, row),
        "activeShareCount": active_shares,
        "themeAccent": row.theme_accent,
        "themeAppearance": row.theme_appearance,
        "createdAt": row.created_at.isoformat(),
        "updatedAt": row.updated_at.isoformat(),
    }
    if include_schema:
        payload["schema"] = row.draft_schema_json
    return payload


def _get_owned_dashboard(db: Session, dashboard_id: str, user: User) -> Dashboard:
    """校验看板归属权，他人资源统一返回 404 不泄露存在性。"""
    row = db.get(Dashboard, dashboard_id)
    if not row or row.owner_id != user.id:
        raise HTTPException(404, "找不到看板或无权访问")
    return row


@router.get("/protocol")
def get_protocol_metadata():
    """返回页面协议版本、12 列栅格、12 类组件注册表与标准 JSON Schema。"""
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "gridColumns": GRID_COLUMNS,
        "components": COMPONENT_REGISTRY,
        "jsonSchema": export_dashboard_json_schema(),
    }


@router.post("/validate")
def validate_dashboard(
    body: ValidateDashboardRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """按当前登录用户身份独立复验看板协议（结构、语义、数据集权限与字段白名单）。"""
    _, result = validate_dashboard_schema(body.schemaData, db=db, user=user)
    return result.model_dump()


@router.get("")
def list_dashboards(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """列出当前用户拥有的全部看板（按最近修改时间倒序）。"""
    rows = db.scalars(
        select(Dashboard).where(Dashboard.owner_id == user.id).order_by(Dashboard.updated_at.desc())
    ).all()
    return [serialize_dashboard(db, row, include_schema=False) for row in rows]


@router.post("", status_code=201)
def create_dashboard(
    body: CreateDashboardRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """新建看板草稿，保存前由服务端独立复验页面协议与数据集访问权限。"""
    title = body.title.strip()
    raw_schema = body.schemaData if body.schemaData is not None else _default_blank_schema(title)
    parsed, result = validate_dashboard_schema(raw_schema, db=db, user=user)
    if not result.valid or parsed is None:
        raise HTTPException(
            422,
            detail={
                "message": "页面协议校验未通过，未能保存看板",
                "issues": [issue.model_dump() for issue in result.issues],
            },
        )
    row = Dashboard(
        owner_id=user.id,
        title=title,
        protocol_version=parsed.protocolVersion,
        draft_schema_json=parsed.model_dump(),
        revision=1,
        theme_accent=body.themeAccent,
        theme_appearance=body.themeAppearance,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return serialize_dashboard(db, row)


@router.get("/{dashboard_id}")
def get_dashboard(
    dashboard_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """读取本人看板完整草稿与当前修订号。"""
    row = _get_owned_dashboard(db, dashboard_id, user)
    return serialize_dashboard(db, row)


@router.put("/{dashboard_id}")
def update_dashboard(
    dashboard_id: str,
    body: UpdateDashboardRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """更新本人看板草稿，校验乐观锁修订号并在落库前复验页面协议。"""
    row = _get_owned_dashboard(db, dashboard_id, user)
    if row.revision != body.expectedRevision:
        raise HTTPException(
            409,
            detail={
                "message": "看板已在其他窗口被更新，请先确认最新内容或另存副本",
                "currentRevision": row.revision,
            },
        )

    if body.schemaData is not None:
        parsed, result = validate_dashboard_schema(body.schemaData, db=db, user=user)
        if not result.valid or parsed is None:
            raise HTTPException(
                422,
                detail={
                    "message": "页面协议校验未通过，已保留原有草稿",
                    "issues": [issue.model_dump() for issue in result.issues],
                },
            )
        row.draft_schema_json = parsed.model_dump()
        row.protocol_version = parsed.protocolVersion

    if body.title is not None:
        row.title = body.title.strip()
    if body.themeAccent is not None:
        row.theme_accent = body.themeAccent
    if body.themeAppearance is not None:
        row.theme_appearance = body.themeAppearance

    row.revision += 1
    db.commit()
    db.refresh(row)
    return serialize_dashboard(db, row)


@router.delete("/{dashboard_id}")
def delete_dashboard(
    dashboard_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """删除本人看板（关联版本与分享记录由数据库外键级联清理）。"""
    row = _get_owned_dashboard(db, dashboard_id, user)
    db.delete(row)
    db.commit()
    return {"deleted": True}
