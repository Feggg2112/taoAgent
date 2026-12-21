"""看板不可变发布版本、历史恢复与基于冻结数据快照的只读分享路由。

核心安全边界：
- 发布前强制执行服务端协议复验并阻断空白页面；
- 恢复历史版本仅覆写草稿并递增 revision，绝不修改已发布版本或用户个人主题；
- 严禁对包含系统外部数据集的看板创建匿名分享链接（返回 403）；
- 访客接口仅读取创建分享时冻结的只读数据快照，绝不借用所有者权限回查源库/文件，
  且不暴露草稿、对话、原始文件或管理入口；过期或撤销后立即拒绝访问与取数（410）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import settings
from ..dashboard_protocol import validate_dashboard_schema
from ..db import get_db
from ..file_analytics import SUPPORTED_AGGS, SUPPORTED_OPS, query_parquet
from ..models import Dashboard, DashboardShare, DashboardVersion, Dataset, UploadedFile, User
from ..security import get_current_user, hash_password, verify_password
from ..storage import get_storage

router = APIRouter(tags=["versions-and-shares"])


class PublishDashboardRequest(BaseModel):
    """发布看板不可变版本的请求载荷（锁定发布时的色系与已解析深浅外观）。"""

    accent: Literal["violet", "blue", "emerald", "amber"] | None = None
    resolvedMode: Literal["light", "dark"] | None = None


class CreateShareRequest(BaseModel):
    """创建只读快照分享链接的请求载荷。"""

    versionId: str | None = Field(default=None, max_length=64)
    password: str | None = Field(default=None, max_length=64)
    expiresInDays: int | None = Field(default=None, ge=1, le=365)
    expiresAt: datetime | None = None


class UpdateShareRequest(BaseModel):
    """修改已有分享的密码或有效期。"""

    password: str | None = Field(default=None, max_length=64)
    clearPassword: bool = False
    expiresInDays: int | None = Field(default=None, ge=1, le=365)
    expiresAt: datetime | None = None
    clearExpiry: bool = False


class VerifySharePasswordRequest(BaseModel):
    """访客提交分享访问密码。"""

    password: str = Field(min_length=1, max_length=64)


class PublicShareQueryRequest(BaseModel):
    """访客针对冻结快照发起的只读查询载荷（仅允许查询该分享快照内的数据集与白名单列）。"""

    datasetId: str = Field(min_length=1, max_length=64)
    columns: list[str] | None = None
    filters: list[dict[str, Any]] = Field(default_factory=list)
    sort: list[dict[str, Any]] = Field(default_factory=list)
    groupBy: list[str] = Field(default_factory=list)
    metrics: list[dict[str, Any]] = Field(default_factory=list)
    page: int = Field(default=1, ge=1)
    pageSize: int = Field(default=20, ge=1, le=200)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _share_secret_key() -> bytes:
    return hashlib.sha256(f"share:{settings.get_auth_secret()}".encode()).digest()


def _issue_share_session(share: DashboardShare) -> str:
    """为通过密码验证的访客签发绑定分享 ID 与当前密码哈希的短期只读令牌。"""
    now = int(time.time())
    exp = now + 7200
    expires_utc = _as_utc(share.expires_at)
    if expires_utc is not None:
        exp = min(exp, int(expires_utc.timestamp()))
    pwd_fp = hashlib.sha256((share.password_hash or "").encode()).hexdigest()[:16]
    payload = {"sid": share.id, "pfp": pwd_fp, "exp": exp}
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).rstrip(
        b"="
    )
    sig = hmac.new(_share_secret_key(), body, hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=")
    return f"{body.decode()}.{sig_b64.decode()}"


def _verify_share_session(share: DashboardShare, token: str | None) -> bool:
    if not token:
        return False
    try:
        body_str, sig_str = token.split(".", 1)
        body = body_str.encode()
        expected = hmac.new(_share_secret_key(), body, hashlib.sha256).digest()
        pad_sig = sig_str + "=" * (-len(sig_str) % 4)
        actual = base64.urlsafe_b64decode(pad_sig.encode())
        if not hmac.compare_digest(expected, actual):
            return False
        pad_body = body_str + "=" * (-len(body_str) % 4)
        payload = json.loads(base64.urlsafe_b64decode(pad_body.encode()).decode())
        if payload.get("sid") != share.id:
            return False
        if int(payload.get("exp", 0)) < int(time.time()):
            return False
        pwd_fp = hashlib.sha256((share.password_hash or "").encode()).hexdigest()[:16]
        return hmac.compare_digest(str(payload.get("pfp", "")), pwd_fp)
    except Exception:
        return False


def _share_status(share: DashboardShare) -> Literal["active", "expired", "revoked"]:
    if share.revoked_at is not None:
        return "revoked"
    exp = _as_utc(share.expires_at)
    if exp is not None and exp <= _utcnow():
        return "expired"
    return "active"


def _serialize_version(row: DashboardVersion) -> dict[str, Any]:
    return {
        "id": row.id,
        "dashboardId": row.dashboard_id,
        "versionNumber": row.version_number,
        "datasetRefs": row.dataset_refs_json,
        "publishedAccent": row.published_accent,
        "publishedMode": row.published_mode,
        "createdAt": row.created_at.isoformat(),
    }


def _serialize_share(
    share: DashboardShare,
    dash: Dashboard | None,
    ver: DashboardVersion | None,
    *,
    raw_token: str | None = None,
) -> dict[str, Any]:
    owner_meta = (share.snapshot_json or {}).get("_ownerMeta") or {}
    share_url = f"/share/{raw_token}" if raw_token else owner_meta.get("shareUrl", "")
    return {
        "id": share.id,
        "dashboardId": share.dashboard_id,
        "dashboardTitle": dash.title if dash else "",
        "versionId": share.version_id,
        "versionNumber": ver.version_number if ver else 0,
        "publishedAccent": ver.published_accent if ver else "violet",
        "publishedMode": ver.published_mode if ver else "light",
        "hasPassword": bool(share.password_hash),
        "status": _share_status(share),
        "expiresAt": share.expires_at.isoformat() if share.expires_at else None,
        "revokedAt": share.revoked_at.isoformat() if share.revoked_at else None,
        "shareUrl": share_url,
        "createdAt": share.created_at.isoformat(),
    }


def _get_owned_dashboard(db: Session, dashboard_id: str, user: User) -> Dashboard:
    row = db.get(Dashboard, dashboard_id)
    if not row or row.owner_id != user.id:
        raise HTTPException(404, "找不到看板或无权访问")
    return row


def _resolve_active_share(db: Session, raw_token: str) -> tuple[DashboardShare, DashboardVersion]:
    """根据明文 token 定位分享记录并校验是否已撤销或已过期。"""
    share = db.scalar(
        select(DashboardShare).where(DashboardShare.token_hash == _hash_token(raw_token))
    )
    if not share:
        raise HTTPException(404, "分享链接不存在或已失效")
    status = _share_status(share)
    if status == "revoked":
        raise HTTPException(410, "该分享链接已被作者关闭")
    if status == "expired":
        raise HTTPException(410, "该分享链接已过期")
    ver = db.get(DashboardVersion, share.version_id)
    if not ver:
        raise HTTPException(404, "分享对应的看板版本不存在")
    return share, ver


def _build_frozen_snapshot(
    db: Session,
    user: User,
    ver: DashboardVersion,
    share_url: str,
) -> dict[str, Any]:
    """构建冻结快照：严禁包含系统外部数据集，仅提取个人文件数据集允许列的数据行。"""
    datasets_snapshot: dict[str, Any] = {}
    max_rows = settings.get_max_query_rows()
    storage = get_storage()

    for ds_id in ver.dataset_refs_json or []:
        ds = db.get(Dataset, ds_id)
        if not ds:
            raise HTTPException(400, f"版本引用的数据集已不存在：{ds_id}")
        if ds.source_type == "external":
            raise HTTPException(
                403,
                "系统数据集暂不允许通过匿名分享链接对外披露，请改用个人文件数据集后再分享",
            )
        if ds.owner_id != user.id:
            raise HTTPException(403, "无权分享非本人所属的数据集")

        uploaded = db.get(UploadedFile, ds.file_id or "")
        if not uploaded or uploaded.owner_id != user.id:
            raise HTTPException(404, "分享引用的个人文件已不存在")
        pq_key = (uploaded.parquet_keys_json or {}).get(ds.sheet_name)
        if not pq_key:
            raise HTTPException(404, "数据集分析副本缺失，请重新上传文件")

        # 以分页循环读取允许列快照（受 max_rows 上限保护）
        collected_rows: list[list[Any]] = []
        allowed = list(ds.allowed_columns_json or [])
        page_num = 1
        while len(collected_rows) < max_rows:
            chunk = query_parquet(
                str(storage.local_path(pq_key)),
                allowed,
                columns=allowed,
                page=page_num,
                page_size=200,
            )
            batch = chunk.get("rows") or []
            if not batch:
                break
            collected_rows.extend(batch)
            if len(collected_rows) >= int(chunk.get("total", 0)) or len(batch) < 200:
                break
            page_num += 1

        datasets_snapshot[ds.id] = {
            "id": ds.id,
            "name": ds.name,
            "allowedColumns": allowed,
            "schema": ds.schema_json or [],
            "rows": collected_rows[:max_rows],
        }

    return {
        "datasets": datasets_snapshot,
        "frozenAt": _utcnow().isoformat(),
        "_ownerMeta": {"shareUrl": share_url},
    }


def _match_snapshot_filter(row_dict: dict[str, Any], flt: dict[str, Any]) -> bool:
    field = str(flt.get("field", ""))
    op = str(flt.get("op", ""))
    value = flt.get("value")
    cell = row_dict.get(field)
    if cell is None:
        return False
    if op == "eq":
        return str(cell) == str(value)
    if op == "ne":
        return str(cell) != str(value)
    if op == "contains":
        return str(value).lower() in str(cell).lower()
    if op in ("gt", "gte", "lt", "lte"):
        try:
            a, b = float(cell), float(value)
            if op == "gt":
                return a > b
            if op == "gte":
                return a >= b
            if op == "lt":
                return a < b
            return a <= b
        except (TypeError, ValueError):
            sa, sb = str(cell), str(value)
            if op == "gt":
                return sa > sb
            if op == "gte":
                return sa >= sb
            if op == "lt":
                return sa < sb
            return sa <= sb
    return False


def _compute_snapshot_agg(rows: list[dict[str, Any]], op: str, field: str | None) -> Any:
    if op == "count":
        if not field:
            return len(rows)
        return sum(1 for r in rows if r.get(field) is not None and r.get(field) != "")
    if not field:
        return 0
    if op == "distinct":
        return len({str(r.get(field)) for r in rows if r.get(field) is not None})
    nums: list[float] = []
    for r in rows:
        v = r.get(field)
        if v is None or isinstance(v, bool):
            continue
        try:
            nums.append(float(v))
        except (TypeError, ValueError):
            continue
    if not nums:
        return 0
    if op == "sum":
        return sum(nums)
    if op == "avg":
        return sum(nums) / len(nums)
    if op == "min":
        return min(nums)
    return max(nums)


def _query_frozen_dataset(
    ds_snap: dict[str, Any],
    body: PublicShareQueryRequest,
) -> dict[str, Any]:
    """仅在冻结快照内存数据上执行只读白名单筛选、聚合、排序与分页。"""
    allowed: list[str] = list(ds_snap.get("allowedColumns") or [])
    allowed_set = set(allowed)
    raw_rows: list[list[Any]] = ds_snap.get("rows") or []

    for flt in body.filters:
        field = str(flt.get("field", ""))
        op = str(flt.get("op", ""))
        if field not in allowed_set:
            raise HTTPException(400, f"不允许过滤未开放或不存在的字段：{field}")
        if op not in SUPPORTED_OPS:
            raise HTTPException(400, f"不支持的过滤操作符：{op}")

    dict_rows = [
        {allowed[i]: (r[i] if i < len(r) else None) for i in range(len(allowed))} for r in raw_rows
    ]
    filtered = [r for r in dict_rows if all(_match_snapshot_filter(r, f) for f in body.filters)]

    page = max(1, body.page)
    page_size = max(1, min(200, body.pageSize))

    def _sort_key_val(val: Any):
        if val is None:
            return (1, 0.0, "")
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return (0, float(val), "")
        return (0, 0.0, str(val))

    if body.metrics:
        dims = body.groupBy or []
        for d in dims:
            if d not in allowed_set:
                raise HTTPException(400, f"不允许按未开放或不存在的字段分组：{d}")
        metric_labels: list[str] = []
        for m in body.metrics:
            op = str(m.get("op", ""))
            field = m.get("field")
            if op not in SUPPORTED_AGGS:
                raise HTTPException(400, f"不支持的聚合方式：{op}")
            if op != "count" and (not field or field not in allowed_set):
                raise HTTPException(400, f"不允许聚合未开放或不存在的字段：{field}")
            if field and field not in allowed_set:
                raise HTTPException(400, f"不允许聚合未开放或不存在的字段：{field}")
            metric_labels.append(str(m.get("label") or f"{op}_{field or 'rows'}"))

        totals = [
            _compute_snapshot_agg(filtered, str(m.get("op", "")), m.get("field"))
            for m in body.metrics
        ]
        if not dims:
            return {
                "columns": metric_labels,
                "rows": [totals],
                "total": 1,
                "page": 1,
                "pageSize": page_size,
                "summary": {"count": len(filtered), "totals": totals},
            }

        groups: dict[tuple, list[dict[str, Any]]] = {}
        for r in filtered:
            key = tuple(r.get(d) for d in dims)
            groups.setdefault(key, []).append(r)

        out_cols = [*dims, *metric_labels]
        out_set = set(out_cols)
        records: list[list[Any]] = []
        for bucket in groups.values():
            dim_vals = [bucket[0].get(d) for d in dims]
            agg_vals = [
                _compute_snapshot_agg(bucket, str(m.get("op", "")), m.get("field"))
                for m in body.metrics
            ]
            records.append([*dim_vals, *agg_vals])

        for srt in reversed(body.sort or []):
            s_field = str(srt.get("field", ""))
            if s_field not in out_set:
                raise HTTPException(400, f"不允许按未开放或不存在的字段排序：{s_field}")
            idx = out_cols.index(s_field)
            reverse = str(srt.get("direction", "asc")).lower() == "desc"
            records.sort(key=lambda row: _sort_key_val(row[idx]), reverse=reverse)

        start = (page - 1) * page_size
        return {
            "columns": out_cols,
            "rows": records[start : start + page_size],
            "total": len(records),
            "page": page,
            "pageSize": page_size,
            "summary": {"count": len(filtered), "totals": totals},
        }

    # 普通明细模式
    selected = body.columns if body.columns else allowed
    for col in selected:
        if col not in allowed_set:
            raise HTTPException(400, f"不允许查询未开放或不存在的字段：{col}")

    ordered = list(filtered)
    for srt in reversed(body.sort or []):
        s_field = str(srt.get("field", ""))
        if s_field not in allowed_set:
            raise HTTPException(400, f"不允许按未开放或不存在的字段排序：{s_field}")
        reverse = str(srt.get("direction", "asc")).lower() == "desc"
        ordered.sort(key=lambda r: _sort_key_val(r.get(s_field)), reverse=reverse)

    start = (page - 1) * page_size
    page_rows = [[r.get(c) for c in selected] for r in ordered[start : start + page_size]]
    return {
        "columns": selected,
        "rows": page_rows,
        "total": len(ordered),
        "page": page,
        "pageSize": page_size,
        "summary": None,
    }


# ======================== 不可变发布版本与历史恢复 ========================


@router.get("/api/dashboards/{dashboard_id}/versions")
def list_dashboard_versions(
    dashboard_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """列出本人看板的全部不可变历史发布版本（版本号倒序）。"""
    _get_owned_dashboard(db, dashboard_id, user)
    rows = db.scalars(
        select(DashboardVersion)
        .where(DashboardVersion.dashboard_id == dashboard_id)
        .order_by(DashboardVersion.version_number.desc())
    ).all()
    return [_serialize_version(r) for r in rows]


@router.post("/api/dashboards/{dashboard_id}/publish", status_code=201)
def publish_dashboard(
    dashboard_id: str,
    body: PublishDashboardRequest | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """发布当前看板草稿为不可变版本，阻断空页并锁定发布时的色系与已解析深浅外观。"""
    dash = _get_owned_dashboard(db, dashboard_id, user)
    parsed, validation = validate_dashboard_schema(dash.draft_schema_json, db=db, user=user)
    if not validation.valid or parsed is None:
        raise HTTPException(
            422,
            detail={
                "message": "当前草稿未通过协议与权限复验，无法发布",
                "issues": [issue.model_dump() for issue in validation.issues],
            },
        )
    if validation.emptyPageIds:
        raise HTTPException(400, "存在空白页面，请先添加组件或删除空页后再发布")

    max_ver = db.scalar(
        select(func.max(DashboardVersion.version_number)).where(
            DashboardVersion.dashboard_id == dash.id
        )
    )
    next_ver_num = int(max_ver or 0) + 1
    accent = (body.accent if body and body.accent else dash.theme_accent) or "violet"
    raw_mode = (
        body.resolvedMode
        if body and body.resolvedMode
        else ("dark" if dash.theme_appearance == "dark" else "light")
    )
    resolved_mode = "dark" if raw_mode == "dark" else "light"

    ver = DashboardVersion(
        dashboard_id=dash.id,
        version_number=next_ver_num,
        schema_json=parsed.model_dump(),
        dataset_refs_json=validation.datasetRefs,
        published_accent=accent,
        published_mode=resolved_mode,
        published_by=user.id,
    )
    db.add(ver)
    db.flush()
    dash.published_version_id = ver.id
    db.commit()
    db.refresh(ver)
    db.refresh(dash)
    return {
        "version": _serialize_version(ver),
        "publishedVersionId": dash.published_version_id,
        "publishStatus": "published",
    }


@router.post("/api/dashboards/{dashboard_id}/versions/{version_id}/restore")
def restore_dashboard_version(
    dashboard_id: str,
    version_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """将指定不可变历史版本恢复为新草稿（不覆写原已发布版本，不改动个人主题偏好）。"""
    dash = _get_owned_dashboard(db, dashboard_id, user)
    ver = db.get(DashboardVersion, version_id)
    if not ver or ver.dashboard_id != dash.id:
        raise HTTPException(404, "找不到指定的历史版本")

    dash.draft_schema_json = ver.schema_json
    if isinstance(ver.schema_json, dict) and ver.schema_json.get("title"):
        dash.title = str(ver.schema_json["title"])
    dash.revision += 1
    db.commit()
    db.refresh(dash)
    return {
        "id": dash.id,
        "title": dash.title,
        "revision": dash.revision,
        "publishedVersionId": dash.published_version_id,
        "restoredFromVersion": ver.version_number,
        "schema": dash.draft_schema_json,
    }


# ======================== 所有者分享管理接口 ========================


@router.get("/api/shares")
def list_my_shares(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """列出当前用户创建的全部只读分享链接。"""
    rows = db.scalars(
        select(DashboardShare)
        .join(Dashboard, Dashboard.id == DashboardShare.dashboard_id)
        .where(Dashboard.owner_id == user.id)
        .order_by(DashboardShare.created_at.desc())
    ).all()
    result = []
    for share in rows:
        dash = db.get(Dashboard, share.dashboard_id)
        ver = db.get(DashboardVersion, share.version_id)
        result.append(_serialize_share(share, dash, ver))
    return result


@router.post("/api/dashboards/{dashboard_id}/shares", status_code=201)
def create_dashboard_share(
    dashboard_id: str,
    body: CreateShareRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """基于已发布版本创建冻结快照只读分享链接（系统数据集一律拒绝匿名外部分享）。"""
    dash = _get_owned_dashboard(db, dashboard_id, user)
    target_ver_id = body.versionId or dash.published_version_id
    if not target_ver_id:
        raise HTTPException(400, "请先发布看板版本后再创建分享链接")
    ver = db.get(DashboardVersion, target_ver_id)
    if not ver or ver.dashboard_id != dash.id:
        raise HTTPException(404, "找不到要分享的已发布版本")

    raw_token = secrets.token_urlsafe(24)
    share_url = f"/share/{raw_token}"
    snapshot = _build_frozen_snapshot(db, user, ver, share_url)

    expires_at: datetime | None = None
    if body.expiresAt is not None:
        expires_at = _as_utc(body.expiresAt)
    elif body.expiresInDays is not None:
        expires_at = _utcnow() + timedelta(days=body.expiresInDays)

    pwd_hash = (
        hash_password(body.password.strip()) if body.password and body.password.strip() else None
    )

    share = DashboardShare(
        dashboard_id=dash.id,
        version_id=ver.id,
        token_hash=_hash_token(raw_token),
        password_hash=pwd_hash,
        snapshot_json=snapshot,
        expires_at=expires_at,
        created_by=user.id,
    )
    db.add(share)
    db.commit()
    db.refresh(share)
    data = _serialize_share(share, dash, ver, raw_token=raw_token)
    data["shareToken"] = raw_token
    return data


@router.patch("/api/shares/{share_id}")
def update_share(
    share_id: str,
    body: UpdateShareRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """更新本人分享链接的密码门禁或有效期。"""
    share = db.get(DashboardShare, share_id)
    if not share:
        raise HTTPException(404, "找不到分享记录")
    dash = db.get(Dashboard, share.dashboard_id)
    if not dash or dash.owner_id != user.id:
        raise HTTPException(404, "找不到分享记录或无权操作")

    if body.clearPassword:
        share.password_hash = None
    elif body.password and body.password.strip():
        share.password_hash = hash_password(body.password.strip())

    if body.clearExpiry:
        share.expires_at = None
    elif body.expiresAt is not None:
        share.expires_at = _as_utc(body.expiresAt)
    elif body.expiresInDays is not None:
        share.expires_at = _utcnow() + timedelta(days=body.expiresInDays)

    db.commit()
    db.refresh(share)
    ver = db.get(DashboardVersion, share.version_id)
    return _serialize_share(share, dash, ver)


@router.post("/api/shares/{share_id}/revoke")
def revoke_share(
    share_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """立即撤销分享链接，撤销后访客访问与取数一律拒绝。"""
    share = db.get(DashboardShare, share_id)
    if not share:
        raise HTTPException(404, "找不到分享记录")
    dash = db.get(Dashboard, share.dashboard_id)
    if not dash or dash.owner_id != user.id:
        raise HTTPException(404, "找不到分享记录或无权操作")
    if share.revoked_at is None:
        share.revoked_at = _utcnow()
        db.commit()
        db.refresh(share)
    ver = db.get(DashboardVersion, share.version_id)
    return _serialize_share(share, dash, ver)


@router.delete("/api/shares/{share_id}")
def delete_share(
    share_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """删除本人分享记录。"""
    share = db.get(DashboardShare, share_id)
    if not share:
        raise HTTPException(404, "找不到分享记录")
    dash = db.get(Dashboard, share.dashboard_id)
    if not dash or dash.owner_id != user.id:
        raise HTTPException(404, "找不到分享记录或无权操作")
    db.delete(share)
    db.commit()
    return {"deleted": True}


# ======================== 访客只读公开接口（免登录） ========================


@router.get("/api/public/shares/{token}")
def get_public_share(
    token: str,
    x_share_session: str | None = Header(default=None, alias="X-Share-Session"),
    db: Session = Depends(get_db),
):
    """访客加载只读分享页元数据：锁定发布主题；需密码且未解锁时不泄露任何 schema 与数据。"""
    share, ver = _resolve_active_share(db, token)
    dash = db.get(Dashboard, share.dashboard_id)
    title = (ver.schema_json.get("title") if isinstance(ver.schema_json, dict) else None) or (
        dash.title if dash else "共享看板"
    )

    if share.password_hash and not _verify_share_session(share, x_share_session):
        return {
            "requiresPassword": True,
            "dashboardTitle": title,
            "versionNumber": ver.version_number,
            "publishedAccent": ver.published_accent,
            "publishedMode": ver.published_mode,
        }

    datasets_snap = (share.snapshot_json or {}).get("datasets") or {}
    datasets_meta = {
        ds_id: {
            "id": ds_id,
            "name": ds_val.get("name", ""),
            "isActive": True,
            "allowedColumns": ds_val.get("allowedColumns", []),
            "schema": ds_val.get("schema", []),
        }
        for ds_id, ds_val in datasets_snap.items()
    }
    return {
        "requiresPassword": False,
        "dashboardTitle": title,
        "versionNumber": ver.version_number,
        "publishedAccent": ver.published_accent,
        "publishedMode": ver.published_mode,
        "frozenAt": (share.snapshot_json or {}).get("frozenAt"),
        "schema": ver.schema_json,
        "datasetsMeta": datasets_meta,
    }


@router.post("/api/public/shares/{token}/verify")
def verify_public_share_password(
    token: str,
    body: VerifySharePasswordRequest,
    db: Session = Depends(get_db),
):
    """校验分享访问密码并签发短期只读访客会话令牌。"""
    share, _ = _resolve_active_share(db, token)
    if not share.password_hash:
        return {"shareSession": _issue_share_session(share)}
    if not verify_password(body.password, share.password_hash):
        raise HTTPException(401, "访问密码不正确，请重试")
    return {"shareSession": _issue_share_session(share)}


@router.post("/api/public/shares/{token}/query")
def query_public_share_snapshot(
    token: str,
    body: PublicShareQueryRequest,
    x_share_session: str | None = Header(default=None, alias="X-Share-Session"),
    db: Session = Depends(get_db),
):
    """访客只读快照查询：严禁读取源库或个人文件，仅查询该分享冻结的快照数据。"""
    share, _ = _resolve_active_share(db, token)
    if share.password_hash and not _verify_share_session(share, x_share_session):
        raise HTTPException(401, "请先通过访问密码验证")

    datasets_snap = (share.snapshot_json or {}).get("datasets") or {}
    ds_snap = datasets_snap.get(body.datasetId)
    if not ds_snap:
        raise HTTPException(404, "分享快照中不包含该数据集")
    return _query_frozen_dataset(ds_snap, body)
