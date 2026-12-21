"""统一数据集路由（个人文件数据集 + 系统开放外部数据集）与安全只读查询入口。"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..external_db import build_external_engine, query_external_table
from ..file_analytics import query_parquet
from ..models import Dataset, DataSource, UploadedFile, User
from ..security import get_current_user
from ..storage import get_storage

router = APIRouter(prefix="/api/datasets", tags=["datasets"])


class CreateFileDatasetRequest(BaseModel):
    """基于个人上传文件创建个人数据集。"""

    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=1000)
    fileId: str
    sheetName: str = Field(default="", max_length=128)


class DatasetQueryRequest(BaseModel):
    """数据集统一查询载荷（字段与操作符均在服务端白名单严格校验）。"""

    columns: list[str] | None = None
    filters: list[dict[str, Any]] = Field(default_factory=list)
    sort: list[dict[str, Any]] = Field(default_factory=list)
    groupBy: list[str] = Field(default_factory=list)
    metrics: list[dict[str, Any]] = Field(default_factory=list)
    page: int = Field(default=1, ge=1)
    pageSize: int = Field(default=20, ge=1, le=200)


def serialize_dataset(row: Dataset) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "sourceType": row.source_type,
        "isSystem": row.source_type == "external",
        "fileId": row.file_id,
        "sheetName": row.sheet_name,
        "allowedColumns": row.allowed_columns_json,
        "schema": row.schema_json,
        "rowCount": row.row_count,
        "isActive": row.is_active,
        "createdAt": row.created_at.isoformat(),
    }


def get_accessible_dataset(db: Session, dataset_id: str, user: User) -> Dataset:
    """校验数据集访问权限：个人文件数据集仅归属者可读，外部数据集须已启用。"""
    row = db.get(Dataset, dataset_id)
    if not row:
        raise HTTPException(404, "找不到数据集")
    if row.source_type == "file":
        if row.owner_id != user.id:
            raise HTTPException(404, "找不到数据集或无权访问")
    else:
        if not row.is_active:
            raise HTTPException(403, "该系统数据集已停用")
    return row


@router.get("")
def list_datasets(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """返回当前用户可见的数据集：本人个人文件数据集 + 已启用的系统数据集。"""
    rows = db.scalars(
        select(Dataset)
        .where(
            or_(
                (Dataset.source_type == "file") & (Dataset.owner_id == user.id),
                (Dataset.source_type == "external") & Dataset.is_active.is_(True),
            )
        )
        .order_by(Dataset.created_at.desc())
    ).all()
    return [serialize_dataset(r) for r in rows]


@router.post("", status_code=201)
def create_file_dataset(
    body: CreateFileDatasetRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """基于当前用户已上传的文件工作表创建个人数据集。"""
    uploaded = db.get(UploadedFile, body.fileId)
    if not uploaded or uploaded.owner_id != user.id:
        raise HTTPException(404, "找不到文件或无权访问")
    sheets = uploaded.sheets_json or []
    if not sheets:
        raise HTTPException(400, "该文件没有有效工作表")
    target_name = body.sheetName or sheets[0]["name"]
    meta = next((s for s in sheets if s["name"] == target_name), None)
    if not meta:
        raise HTTPException(404, f"找不到工作表：{target_name}")

    allowed_cols = [c["name"] for c in meta["columns"]]
    row = Dataset(
        name=body.name.strip(),
        description=body.description.strip(),
        source_type="file",
        owner_id=user.id,
        file_id=uploaded.id,
        sheet_name=target_name,
        allowed_columns_json=allowed_cols,
        row_filters_json=[],
        schema_json=meta["columns"],
        row_count=int(meta["rowCount"]),
        is_active=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return serialize_dataset(row)


@router.get("/{dataset_id}")
def get_dataset(
    dataset_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """查看数据集元信息与开放字段。"""
    return serialize_dataset(get_accessible_dataset(db, dataset_id, user))


@router.delete("/{dataset_id}")
def delete_dataset(
    dataset_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """删除本人创建的个人数据集（系统数据集须由管理员在管理端操作）。"""
    row = db.get(Dataset, dataset_id)
    if not row or row.source_type != "file" or row.owner_id != user.id:
        raise HTTPException(404, "找不到个人数据集或无权删除")
    db.delete(row)
    db.commit()
    return {"deleted": True}


@router.post("/{dataset_id}/query")
def query_dataset(
    dataset_id: str,
    body: DatasetQueryRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """执行只读数据集查询（文件走 DuckDB，外部库走 SQLAlchemy 参数化只读连接）。"""
    ds = get_accessible_dataset(db, dataset_id, user)
    if ds.source_type == "file":
        uploaded = db.get(UploadedFile, ds.file_id or "")
        if not uploaded or uploaded.owner_id != user.id:
            raise HTTPException(404, "关联文件不存在")
        pq_key = (uploaded.parquet_keys_json or {}).get(ds.sheet_name)
        if not pq_key:
            raise HTTPException(404, "分析副本缺失，请重新上传文件")
        storage = get_storage()
        return query_parquet(
            str(storage.local_path(pq_key)),
            ds.allowed_columns_json,
            columns=body.columns,
            filters=body.filters,
            sort=body.sort,
            group_by=body.groupBy,
            metrics=body.metrics,
            page=body.page,
            page_size=body.pageSize,
        )

    source = db.get(DataSource, ds.data_source_id or "")
    if not source or not source.is_active:
        raise HTTPException(403, "关联外部数据源不可用")
    engine = build_external_engine(source)
    try:
        return query_external_table(
            engine,
            ds.table_name,
            ds.allowed_columns_json,
            columns=body.columns,
            row_filters=ds.row_filters_json,
            filters=body.filters,
            sort=body.sort,
            group_by=body.groupBy,
            metrics=body.metrics,
            page=body.page,
            page_size=body.pageSize,
        )
    finally:
        engine.dispose()
