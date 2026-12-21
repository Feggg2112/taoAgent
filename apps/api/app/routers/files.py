"""个人文件上传、预览与安全删除路由（原件 + Parquet 分离存储，严禁跨用户访问）。"""

from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..file_analytics import ingest_file, query_parquet
from ..models import Dataset, UploadedFile, User
from ..security import get_current_user
from ..storage import get_storage

router = APIRouter(prefix="/api/files", tags=["files"])

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB 单文件上传上限


def _serialize_file(row: UploadedFile) -> dict:
    return {
        "id": row.id,
        "name": row.original_name,
        "fileExt": row.file_ext,
        "byteSize": row.byte_size,
        "sheets": row.sheets_json,
        "status": row.status,
        "errorMessage": row.error_message,
        "createdAt": row.created_at.isoformat(),
    }


def _get_owned_file(db: Session, file_id: str, owner_id: str) -> UploadedFile:
    row = db.get(UploadedFile, file_id)
    if not row or row.owner_id != owner_id:
        raise HTTPException(404, "找不到文件或无权访问")
    return row


@router.get("")
def list_files(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """列出当前用户自己的上传文件（管理员亦不返回他人私有文件）。"""
    rows = db.scalars(
        select(UploadedFile)
        .where(UploadedFile.owner_id == user.id)
        .order_by(UploadedFile.created_at.desc())
    ).all()
    return [_serialize_file(r) for r in rows]


@router.post("", status_code=201)
async def upload_file(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """上传 `.xlsx` 或 `.csv` 文件，解析工作表并生成 Parquet 分析副本。"""
    filename = Path(file.filename or "").name
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in ("xlsx", "csv"):
        raise HTTPException(400, "仅支持上传 .xlsx 或 .csv 文件")
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "文件大小超过 50MB 限制")

    storage = get_storage()
    storage_key, parquet_keys, sheets_meta = ingest_file(raw, ext, user.id, storage)
    row = UploadedFile(
        owner_id=user.id,
        original_name=filename or f"upload.{ext}",
        mime_type=file.content_type or "",
        file_ext=ext,
        byte_size=len(raw),
        storage_key=storage_key,
        parquet_keys_json=parquet_keys,
        sheets_json=sheets_meta,
        status="ready",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _serialize_file(row)


@router.get("/{file_id}/preview")
def preview_file(
    file_id: str,
    sheet: str = Query(default=""),
    limit: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """预览本人上传文件的指定工作表前 N 行数据。"""
    row = _get_owned_file(db, file_id, user.id)
    sheets = row.sheets_json or []
    if not sheets:
        raise HTTPException(400, "文件尚未包含有效工作表")
    target_sheet = sheet or sheets[0]["name"]
    sheet_meta = next((s for s in sheets if s["name"] == target_sheet), None)
    if not sheet_meta:
        raise HTTPException(404, f"找不到工作表：{target_sheet}")
    pq_key = (row.parquet_keys_json or {}).get(target_sheet)
    if not pq_key:
        raise HTTPException(404, "缺少分析副本，请重新上传文件")
    storage = get_storage()
    allowed = [c["name"] for c in sheet_meta["columns"]]
    return query_parquet(
        str(storage.local_path(pq_key)),
        allowed,
        page=1,
        page_size=limit,
    )


@router.delete("/{file_id}")
def delete_file(
    file_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """删除本人文件；若仍被数据集引用则返回受影响列表并阻断删除。"""
    row = _get_owned_file(db, file_id, user.id)
    deps = db.scalars(select(Dataset).where(Dataset.file_id == row.id)).all()
    if deps:
        raise HTTPException(
            409,
            {
                "message": "文件仍被数据集引用，请先删除对应数据集",
                "datasets": [{"id": d.id, "name": d.name} for d in deps],
            },
        )
    storage = get_storage()
    storage.delete(row.storage_key)
    for pq_key in (row.parquet_keys_json or {}).values():
        storage.delete(pq_key)
    db.delete(row)
    db.commit()
    return {"deleted": True}
