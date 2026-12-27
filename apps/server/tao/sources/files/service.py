"""文件版本、个人文件来源、引用保护、代为解除、安全删除与兼容页自动切换服务。

遵循模块导入边界：本模块不导入 ``catalog``、``boards``、``query``、``tasks``、``accounts``，
跨表只读查询与数据绑定更新走平台库原生 SQL，任务入队与试算由上层（``api`` / ``worker``）
通过回调注入，所有写入事务严格遵循
``user_account → data_source → board → board_draft → version_data_binding`` 加锁顺序。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Literal
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import F, Max
from django.db.models.functions import Now

from tao.audit import service as audit
from tao.common import idempotency, limits
from tao.common.db import CHANNEL_AI_SCOPE, atomic, execute, lock, notify, rows
from tao.common.errors import Problem
from tao.common.files import FileStore, store
from tao.common.ids import encode_id, new_uuid
from tao.common.pagination import decode_cursor, encode_cursor
from tao.sources.files import runner
from tao.sources.models import (
    DataSource,
    SourceFileContent,
    SourceFileVersion,
    StructureRevision,
)

log = logging.getLogger("tao.sources")

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_EXT_TO_FORMAT: dict[str, tuple[Literal["xlsx", "xls", "csv"], Literal["excel", "csv"]]] = {
    ".xlsx": ("xlsx", "excel"),
    ".xls": ("xls", "excel"),
    ".csv": ("csv", "csv"),
}
_VALID_ENCODINGS = frozenset({"utf-8", "gb18030", "utf-16"})
_VALID_DELIMITERS = frozenset({",", "\t", ";", "|"})
_VALID_DATE_ORDERS = frozenset({"ymd", "dmy", "mdy"})
_VALID_COL_TYPES = frozenset({"text", "decimal", "date", "datetime", "boolean"})


@dataclass(frozen=True, slots=True)
class StagedUpload:
    """已流式落入暂存目录并通过格式与 50 MiB 上限校验的上传文件。"""

    original_name: str
    format: Literal["xlsx", "xls", "csv"]
    kind: Literal["excel", "csv"]
    storage_key: str
    size_bytes: int
    sha256: str


class _HashingStream:
    """单趟流式读取并同步计算 SHA-256，避免超大文件二次读盘。"""

    def __init__(self, stream: BinaryIO) -> None:
        self._stream = stream
        self._hash = hashlib.sha256()

    def read(self, size: int = -1) -> bytes:
        chunk = self._stream.read(size)
        if chunk:
            self._hash.update(chunk)
        return chunk

    @property
    def hexdigest(self) -> str:
        return self._hash.hexdigest()


# ---------------------------------------------------------------- 参数与磁盘辅助
def _validation_error(field: str, message: str, rule: str = "invalid_value") -> Problem:
    return Problem(
        "VALIDATION_FAILED",
        message,
        details={"errors": [{"field": field, "message": message, "rule": rule}]},
    )


def _clean_source_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned or len(cleaned) > 100 or _CONTROL_RE.search(cleaned):
        raise _validation_error("name", "文件来源名称须为 1 至 100 个可见字符")
    return cleaned


def _clean_original_name(raw_name: str | None) -> str:
    base = Path((raw_name or "").replace("\\", "/")).name.strip()
    base = _CONTROL_RE.sub("", base)
    if not base:
        raise _validation_error("file", "缺少有效的文件名")
    return base[:255]


def _parse_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        return json.loads(value)
    return value


def _assert_active_user(user_id: UUID, *, require_admin: bool = False) -> None:
    """事务内以共享锁确认操作账号仍启用，遵循 ``user_account → data_source`` 加锁顺序。"""
    found = rows(
        "SELECT is_active, role FROM user_account WHERE id = %s FOR SHARE",
        [user_id],
    )
    if not found or not found[0]["is_active"]:
        raise Problem("ACCOUNT_DISABLED", "账号已停用，不能继续操作")
    if require_admin and found[0]["role"] != "admin":
        raise Problem("FORBIDDEN")


def remove_disk_files(storage_key: str | None, parsed_key: str | None) -> None:
    """在数据库事务提交后删除原始文件与解析结果目录（忽略已缺失路径）。"""
    fs = store()
    if storage_key:
        try:
            fs.remove(storage_key)
        except OSError:
            log.warning("file_remove_raw_failed", extra={"storage_key": storage_key})
    if parsed_key:
        try:
            parsed_path = fs.final_path(parsed_key)
            if parsed_path.is_dir():
                shutil.rmtree(parsed_path, ignore_errors=True)
            else:
                fs.remove(parsed_key)
        except (OSError, ValueError):
            log.warning("file_remove_parsed_failed", extra={"parsed_key": parsed_key})


def resolve_raw_path(storage_key: str) -> Path | None:
    """定位原始文件在磁盘上的实际位置（优先正式目录，尚未提升时回退暂存目录）。"""
    fs = store()
    try:
        final_p = fs.final_path(storage_key)
        if final_p.is_file():
            return final_p
        staging_p = fs.staging_path(storage_key)
        if staging_p.is_file():
            return staging_p
    except ValueError:
        return None
    return None


def stage_upload(
    stream: BinaryIO,
    raw_filename: str | None,
    *,
    reported_size: int | None = None,
    expected_kind: Literal["excel", "csv"] | None = None,
) -> StagedUpload:
    """校验扩展名、格式匹配与 50 MiB 大小上限，并将上传流写入暂存随机路径。"""
    original_name = _clean_original_name(raw_filename)
    ext = Path(original_name).suffix.lower()
    matched = _EXT_TO_FORMAT.get(ext)
    if matched is None:
        raise _validation_error("file", "仅支持上传 .xlsx、.xls 和 .csv 文件")
    fmt, kind = matched
    if expected_kind is not None and kind != expected_kind:
        if expected_kind == "excel":
            raise _validation_error("file", "Excel 数据源只能用 .xls 或 .xlsx 文件更新")
        raise _validation_error("file", "CSV 数据源只能用 .csv 文件更新")

    if reported_size is not None and reported_size > limits.FILE_MAX_BYTES:
        raise Problem(
            "VALIDATION_FAILED",
            f"文件不能超过 {limits.FILE_MAX_BYTES // 1024 // 1024} MB",
        )

    storage_key = FileStore.new_key(f".{fmt}")
    hasher = _HashingStream(stream)
    fs = store()
    size_bytes = fs.save_staging(storage_key, hasher, max_bytes=limits.FILE_MAX_BYTES)
    if size_bytes <= 0:
        fs.remove(storage_key)
        raise _validation_error("file", "上传的文件不能为空")

    return StagedUpload(
        original_name=original_name,
        format=fmt,
        kind=kind,
        storage_key=storage_key,
        size_bytes=size_bytes,
        sha256=hasher.hexdigest,
    )


def _check_source_scope(
    source: DataSource | None,
    *,
    scope: Literal["platform", "personal", "admin"],
    actor_id: UUID,
) -> DataSource:
    if source is None or source.deleted_at is not None:
        raise Problem("NOT_FOUND")
    if scope == "platform":
        if source.scope != "platform":
            raise Problem("NOT_FOUND")
    elif scope == "personal":
        if source.scope != "personal" or source.owner_id != actor_id:
            raise Problem("NOT_FOUND")
    return source


def _is_personal_name_conflict(exc: IntegrityError) -> bool:
    diag = getattr(exc.__cause__, "diag", None)
    return diag is not None and diag.constraint_name == "data_source_ix7"


# ---------------------------------------------------------------- 上传与个人来源创建
def upload_file_version(
    actor_id: UUID,
    source_id: UUID,
    *,
    scope: Literal["platform", "personal"],
    staged: StagedUpload,
    idempotency_key: str,
    enqueue_parse: Callable[[UUID, UUID], UUID],
) -> dict[str, Any]:
    """为已有平台或个人文件来源登记新文件版本并入队解析任务（带幂等）。"""
    idem_body = {
        "source_id": str(source_id),
        "original_name": staged.original_name,
        "format": staged.format,
        "size_bytes": staged.size_bytes,
        "sha256": staged.sha256,
    }
    try:
        with atomic():
            _assert_active_user(actor_id, require_admin=(scope == "platform"))
            replay = idempotency.claim(
                actor_id,
                f"{scope}.file_upload",
                idempotency_key,
                idem_body,
                status_code=202,
            )
            if replay is not None:
                # 重复提交直接清理新暂存文件并返回首次结果
                remove_disk_files(staged.storage_key, None)
                return dict(replay.response)

            source = _check_source_scope(
                lock(DataSource, source_id), scope=scope, actor_id=actor_id
            )
            if source.kind not in ("excel", "csv"):
                raise Problem("STATE_CONFLICT", "数据库来源不能上传文件")
            if staged.kind != source.kind:
                msg = (
                    "Excel 数据源只能用 .xls 或 .xlsx 文件更新"
                    if source.kind == "excel"
                    else "CSV 数据源只能用 .csv 文件更新"
                )
                raise _validation_error("file", msg)

            same_as = (
                SourceFileVersion.objects.filter(source_id=source.id, sha256=staged.sha256)
                .exclude(status="deleted")
                .order_by("-version_no")
                .values_list("version_no", flat=True)
                .first()
            )
            next_no = (
                SourceFileVersion.objects.filter(source_id=source.id).aggregate(
                    m=Max("version_no")
                )["m"]
                or 0
            ) + 1

            fv_id = new_uuid()
            SourceFileVersion.objects.create(
                id=fv_id,
                source_id=source.id,
                version_no=next_no,
                original_name=staged.original_name,
                format=staged.format,
                size_bytes=staged.size_bytes,
                sha256=staged.sha256,
                status="uploaded",
                parse_config={},
                uploaded_id=actor_id,
            )
            SourceFileContent.objects.create(
                file_version_id=fv_id,
                storage_key=staged.storage_key,
                parsed_key=None,
            )
            task_id = enqueue_parse(source.id, fv_id)

            response = {
                "task_id": encode_id("task", task_id),
                "source_id": encode_id("source", source.id),
                "file_version_id": encode_id("file_version", fv_id),
                "file_version_no": next_no,
                "same_as_version_no": same_as,
            }
            idempotency.complete(
                actor_id, f"{scope}.file_upload", idempotency_key, response, status_code=202
            )
            audit.record(
                "file.upload",
                target_kind="file_version",
                target_id=fv_id,
                actor_id=actor_id,
                source_id=source.id,
                detail={
                    "name": staged.original_name,
                    "file_version_no": next_no,
                    "format": staged.format,
                    "size_bytes": staged.size_bytes,
                },
            )
            return response
    except BaseException:
        remove_disk_files(staged.storage_key, None)
        raise


def create_personal_source(
    actor_id: UUID,
    *,
    name: str | None,
    staged: StagedUpload,
    idempotency_key: str,
    enqueue_parse: Callable[[UUID, UUID], UUID],
) -> dict[str, Any]:
    """新建个人文件来源并上传 F1、入队后台解析（带幂等与本人内重名 409 检查）。"""
    default_name = staged.original_name[:100]
    clean_name = _clean_source_name(name if name is not None else default_name)
    idem_body = {
        "name": clean_name,
        "original_name": staged.original_name,
        "format": staged.format,
        "size_bytes": staged.size_bytes,
        "sha256": staged.sha256,
    }
    try:
        with atomic():
            _assert_active_user(actor_id)
            replay = idempotency.claim(
                actor_id,
                "my_source.create",
                idempotency_key,
                idem_body,
                status_code=202,
            )
            if replay is not None:
                remove_disk_files(staged.storage_key, None)
                return dict(replay.response)

            source_id = new_uuid()
            try:
                with atomic():
                    DataSource.objects.create(
                        id=source_id,
                        name=clean_name,
                        kind=staged.kind,
                        scope="personal",
                        owner_id=actor_id,
                        status="draft",
                        timezone="Asia/Shanghai",
                        model_data_level="none",
                        max_concurrency=4,
                        timeout_ms=limits.READ_TIMEOUT_MS,
                        created_id=actor_id,
                    )
            except IntegrityError as exc:
                if _is_personal_name_conflict(exc):
                    raise Problem("STATE_CONFLICT", "已存在同名的个人文件，请更换名称") from None
                raise

            fv_id = new_uuid()
            SourceFileVersion.objects.create(
                id=fv_id,
                source_id=source_id,
                version_no=1,
                original_name=staged.original_name,
                format=staged.format,
                size_bytes=staged.size_bytes,
                sha256=staged.sha256,
                status="uploaded",
                parse_config={},
                uploaded_id=actor_id,
            )
            SourceFileContent.objects.create(
                file_version_id=fv_id,
                storage_key=staged.storage_key,
                parsed_key=None,
            )
            task_id = enqueue_parse(source_id, fv_id)

            response = {
                "task_id": encode_id("task", task_id),
                "source_id": encode_id("source", source_id),
                "file_version_id": encode_id("file_version", fv_id),
                "file_version_no": 1,
                "same_as_version_no": None,
            }
            idempotency.complete(
                actor_id, "my_source.create", idempotency_key, response, status_code=202
            )
            audit.record(
                "my_source.create",
                target_kind="source",
                target_id=source_id,
                actor_id=actor_id,
                source_id=source_id,
                detail={
                    "name": clean_name,
                    "kind": staged.kind,
                    "original_name": staged.original_name,
                },
            )
            return response
    except BaseException:
        remove_disk_files(staged.storage_key, None)
        raise


# ---------------------------------------------------------------- 文件版本与个人文件查询
def format_file_version_row(row: dict[str, Any], current_id: UUID | None) -> dict[str, Any]:
    """将数据库文件版本行转为 ``FileVersionItem`` 字典。"""
    report = _parse_json(row.get("parse_report"), None)
    row_count = report.get("row_count") if isinstance(report, dict) else None
    csv_info = report.get("csv") if (isinstance(report, dict) and row["format"] == "csv") else None
    return {
        "id": encode_id("file_version", row["id"]),
        "file_version_no": row["version_no"],
        "is_current": row["id"] == current_id,
        "original_name": row["original_name"],
        "format": row["format"],
        "size_bytes": row["size_bytes"],
        "status": row["status"],
        "failure_code": row["failure_code"],
        "row_count": row_count,
        "csv": csv_info,
        "uploaded_by": row["uploaded_by"],
        "uploaded_at": row["created_at"],
        "deleted_at": row["deleted_at"],
    }


def get_file_version_item(fv_id: UUID) -> dict[str, Any]:
    """按编号读取单个文件版本的 ``FileVersionItem`` 字典。"""
    found = rows(
        """
        SELECT fv.id, fv.source_id, fv.version_no, fv.original_name, fv.format, fv.size_bytes,
               fv.status, fv.failure_code, fv.parse_report, fv.created_at, fv.deleted_at,
               u.display_name AS uploaded_by, s.current_file_version_id
        FROM source_file_version fv
        JOIN data_source s ON s.id = fv.source_id
        JOIN user_account u ON u.id = fv.uploaded_by
        WHERE fv.id = %s
        """,
        [fv_id],
    )
    if not found:
        raise Problem("NOT_FOUND")
    return format_file_version_row(found[0], found[0]["current_file_version_id"])


def list_file_versions(
    viewer_id: UUID,
    source_id: UUID,
    *,
    scope: Literal["platform", "personal"],
    cursor: str | None = None,
    limit: int = limits.PAGE_DEFAULT,
) -> tuple[list[dict[str, Any]], str | None]:
    """分页列出某来源的全部文件版本（新在前，含已删除记录）。"""
    source = _check_source_scope(
        DataSource.objects.filter(id=source_id).first(),
        scope=scope,
        actor_id=viewer_id,
    )
    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": f"{scope}_file_versions", "user": viewer_id, "source": source_id}
    before_no: int | None = None
    if cursor:
        try:
            before_no = int(decode_cursor(cursor, bind=bind))
        except (TypeError, ValueError):
            raise Problem("VALIDATION_FAILED", "翻页位置已失效，请从第一页重新加载") from None

    found = rows(
        """
        SELECT fv.id, fv.source_id, fv.version_no, fv.original_name, fv.format, fv.size_bytes,
               fv.status, fv.failure_code, fv.parse_report, fv.created_at, fv.deleted_at,
               u.display_name AS uploaded_by
        FROM source_file_version fv
        JOIN user_account u ON u.id = fv.uploaded_by
        WHERE fv.source_id = %(source_id)s
          AND (%(before_no)s::integer IS NULL OR fv.version_no < %(before_no)s)
        ORDER BY fv.version_no DESC
        LIMIT %(limit)s
        """,
        {"source_id": source.id, "before_no": before_no, "limit": limit + 1},
    )
    page = found[:limit]
    more = len(found) > limit
    items = [format_file_version_row(r, source.current_file_version_id) for r in page]
    next_cursor = encode_cursor(page[-1]["version_no"], bind=bind) if more else None
    return items, next_cursor


_MY_SOURCES_SQL = """
WITH page AS (
  SELECT d.id, d.name, d.kind, d.status, d.timezone, d.model_data_level, d.row_version,
         d.current_structure_id, d.current_file_version_id
  FROM data_source d
  WHERE d.scope = 'personal'
    AND d.owner_id = %(owner_id)s
    AND d.deleted_at IS NULL
    AND (%(id)s::uuid IS NULL OR d.id = %(id)s)
    AND (%(before)s::uuid IS NULL OR d.id < %(before)s)
  ORDER BY d.id DESC
  LIMIT %(limit)s
)
SELECT p.*,
  (EXISTS (SELECT 1 FROM catalog_table t
           WHERE t.source_id = p.id AND t.ai_visible AND NOT t.is_missing)
   OR EXISTS (SELECT 1 FROM catalog_field f
              JOIN catalog_table t ON t.id = f.table_id
              WHERE t.source_id = p.id AND f.ai_visible AND NOT f.is_missing AND NOT t.is_missing)
  ) AS ai_enabled,
  CASE WHEN p.current_structure_id IS NULL THEN 0 ELSE (
    (SELECT count(*) FROM business_key bk
     JOIN catalog_table t ON t.id = bk.table_id
     WHERE t.source_id = p.id AND NOT t.is_missing
       AND NOT EXISTS (
         SELECT 1 FROM business_key_confirmation bkc
         WHERE bkc.business_key_id = bk.id AND bkc.structure_id = p.current_structure_id
       ))
    +
    (SELECT count(*) FROM relation r
     JOIN catalog_table ft ON ft.id = r.from_table_id
     JOIN catalog_table tt ON tt.id = r.to_table_id
     WHERE r.source_id = p.id AND NOT ft.is_missing AND NOT tt.is_missing
       AND NOT EXISTS (SELECT 1 FROM relation r2 WHERE r2.replaces_id = r.id)
       AND NOT EXISTS (
         SELECT 1 FROM relation_confirmation rc
         WHERE rc.relation_id = r.id AND rc.structure_id = p.current_structure_id
       ))
  ) END AS doubts,
  (SELECT count(*) FROM (
     SELECT DISTINCT bd.board_id, fv.id AS fv_id
     FROM source_file_version fv
     JOIN source_file_content sfc ON sfc.file_version_id = fv.id
     JOIN board_draft bd ON bd.file_version_id = fv.id
     WHERE fv.source_id = p.id
     UNION
     SELECT DISTINCT bv.board_id, fv.id AS fv_id
     FROM source_file_version fv
     JOIN source_file_content sfc ON sfc.file_version_id = fv.id
     JOIN version_data_binding vdb ON vdb.file_version_id = fv.id
     JOIN board_version bv ON bv.id = vdb.version_id
     WHERE fv.source_id = p.id
   ) refs) AS reference_count
FROM page p
ORDER BY p.id DESC
"""


def _load_source_file_refs(
    source_rows: list[dict[str, Any]],
) -> tuple[dict[UUID, dict[str, Any]], dict[UUID, dict[str, Any]]]:
    source_ids = [r["id"] for r in source_rows]
    if not source_ids:
        return {}, {}
    current_by_source = {r["id"]: r["current_file_version_id"] for r in source_rows}
    wanted_current = [fid for fid in current_by_source.values() if fid is not None]
    current_map: dict[UUID, dict[str, Any]] = {}
    if wanted_current:
        for r in rows(
            """
            SELECT fv.id, fv.source_id, fv.version_no, fv.original_name, fv.format, fv.size_bytes,
                   fv.status, fv.failure_code, fv.parse_report, fv.created_at, fv.deleted_at,
                   u.display_name AS uploaded_by
            FROM source_file_version fv
            JOIN user_account u ON u.id = fv.uploaded_by
            WHERE fv.id = ANY(%(ids)s)
            """,
            {"ids": wanted_current},
        ):
            sid = r["source_id"]
            current_map[sid] = format_file_version_row(r, current_by_source.get(sid))

    latest_map: dict[UUID, dict[str, Any]] = {}
    for r in rows(
        """
        SELECT DISTINCT ON (fv.source_id)
               fv.id, fv.source_id, fv.version_no, fv.original_name, fv.format, fv.size_bytes,
               fv.status, fv.failure_code, fv.parse_report, fv.created_at, fv.deleted_at,
               u.display_name AS uploaded_by
        FROM source_file_version fv
        JOIN user_account u ON u.id = fv.uploaded_by
        WHERE fv.source_id = ANY(%(source_ids)s)
        ORDER BY fv.source_id, fv.version_no DESC
        """,
        {"source_ids": source_ids},
    ):
        sid = r["source_id"]
        latest_map[sid] = format_file_version_row(r, current_by_source.get(sid))
    return current_map, latest_map


def list_my_sources(
    owner_id: UUID, *, cursor: str | None = None, limit: int = limits.PAGE_DEFAULT
) -> tuple[list[dict[str, Any]], str | None]:
    """分页列出本人名下的个人文件来源。"""
    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "my_sources", "user": owner_id}
    before = UUID(decode_cursor(cursor, bind=bind)) if cursor else None
    found = rows(
        _MY_SOURCES_SQL,
        {"owner_id": owner_id, "id": None, "before": before, "limit": limit + 1},
    )
    page = found[:limit]
    more = len(found) > limit
    current_map, latest_map = _load_source_file_refs(page)

    items = [
        {
            "id": encode_id("source", r["id"]),
            "name": r["name"],
            "kind": r["kind"],
            "status": r["status"],
            "ai_enabled": bool(r["ai_enabled"]),
            "doubts": int(r["doubts"]),
            "reference_count": int(r["reference_count"]),
            "current_file": current_map.get(r["id"]),
            "latest_file": latest_map[r["id"]],
        }
        for r in page
        if r["id"] in latest_map
    ]
    next_cursor = encode_cursor(str(page[-1]["id"]), bind=bind) if more else None
    return items, next_cursor


def get_my_source(owner_id: UUID, source_id: UUID) -> tuple[dict[str, Any], int]:
    """读取本人个人文件详情及修订号（供 ``ETag`` 使用）；非本人或不存在返回 404。"""
    found = rows(
        _MY_SOURCES_SQL,
        {"owner_id": owner_id, "id": source_id, "before": None, "limit": 1},
    )
    if not found:
        raise Problem("NOT_FOUND")
    r = found[0]
    current_map, latest_map = _load_source_file_refs(found)
    if r["id"] not in latest_map:
        raise Problem("NOT_FOUND")
    detail = {
        "id": encode_id("source", r["id"]),
        "name": r["name"],
        "kind": r["kind"],
        "status": r["status"],
        "ai_enabled": bool(r["ai_enabled"]),
        "doubts": int(r["doubts"]),
        "reference_count": int(r["reference_count"]),
        "current_file": current_map.get(r["id"]),
        "latest_file": latest_map[r["id"]],
        "timezone": r["timezone"],
        "model_data_level": r["model_data_level"],
    }
    return detail, int(r["row_version"])


def list_admin_personal_files(
    viewer_id: UUID, *, cursor: str | None = None, limit: int = limits.PAGE_DEFAULT
) -> tuple[list[dict[str, Any]], str | None]:
    """管理员视角列出全部个人文件：仅返名称、所有者、大小、引用数及操作编号。

    严禁返回版本号、AI 开关、汇总外发级别、表结构和文件内容。
    """
    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "admin_personal_files", "user": viewer_id}
    before = UUID(decode_cursor(cursor, bind=bind)) if cursor else None
    sources = rows(
        """
        SELECT d.id, d.name,
               u.id AS owner_id, u.login_name, u.display_name, u.is_active
        FROM data_source d
        JOIN user_account u ON u.id = d.owner_id
        WHERE d.scope = 'personal'
          AND d.deleted_at IS NULL
          AND (%(before)s::uuid IS NULL OR d.id < %(before)s)
        ORDER BY d.id DESC
        LIMIT %(limit)s
        """,
        {"before": before, "limit": limit + 1},
    )
    page = sources[:limit]
    more = len(sources) > limit
    source_ids = [r["id"] for r in page]

    files_by_source: dict[UUID, list[dict[str, Any]]] = {sid: [] for sid in source_ids}
    if source_ids:
        file_rows = rows(
            """
            SELECT fv.id, fv.source_id, fv.original_name, fv.size_bytes,
                   (SELECT count(*) FROM (
                      SELECT board_id FROM board_draft WHERE file_version_id = fv.id
                      UNION
                      SELECT bv.board_id
                      FROM version_data_binding vdb
                      JOIN board_version bv ON bv.id = vdb.version_id
                      WHERE vdb.file_version_id = fv.id
                    ) b) AS reference_count
            FROM source_file_version fv
            JOIN source_file_content sfc ON sfc.file_version_id = fv.id
            WHERE fv.source_id = ANY(%(source_ids)s)
            ORDER BY fv.source_id, fv.version_no DESC
            """,
            {"source_ids": source_ids},
        )
        for fr in file_rows:
            files_by_source[fr["source_id"]].append(
                {
                    "file_version_id": encode_id("file_version", fr["id"]),
                    "name": fr["original_name"],
                    "size_bytes": int(fr["size_bytes"]),
                    "reference_count": int(fr["reference_count"]),
                }
            )

    items = []
    for r in page:
        files = files_by_source[r["id"]]
        items.append(
            {
                "source_id": encode_id("source", r["id"]),
                "name": r["name"],
                "owner": {
                    "id": encode_id("user", r["owner_id"]),
                    "login_name": r["login_name"],
                    "display_name": r["display_name"],
                    "is_active": bool(r["is_active"]),
                },
                "size_bytes": sum(f["size_bytes"] for f in files),
                "reference_count": sum(f["reference_count"] for f in files),
                "files": files,
            }
        )
    next_cursor = encode_cursor(str(page[-1]["id"]), bind=bind) if more else None
    return items, next_cursor


def update_admin_personal_file(
    actor_id: UUID, source_id: UUID, *, model_data_level: Literal["none", "aggregates"]
) -> dict[str, Any]:
    """管理员修改个人文件唯一允许修改的设置：是否允许向模型发送汇总结果。"""
    if model_data_level not in ("none", "aggregates"):
        raise _validation_error("model_data_level", "不支持的汇总外发级别")
    with atomic():
        _assert_active_user(actor_id, require_admin=True)
        source = lock(DataSource, source_id)
        if source.scope != "personal" or source.deleted_at is not None:
            raise Problem("NOT_FOUND")
        if source.model_data_level != model_data_level:
            old_level = source.model_data_level
            updates: dict[str, Any] = {
                "model_data_level": model_data_level,
                "row_version": F("row_version") + 1,
                "updated_at": Now(),
            }
            revoked = old_level == "aggregates" and model_data_level == "none"
            if revoked:
                updates["ai_scope_epoch"] = F("ai_scope_epoch") + 1
            DataSource.objects.filter(id=source.id).update(**updates)
            if revoked:
                notify(CHANNEL_AI_SCOPE, str(source.id))
            audit.record(
                "personal_file.update",
                target_kind="source",
                target_id=source.id,
                actor_id=actor_id,
                source_id=source.id,
                detail={"name": source.name, "from": old_level, "to": model_data_level},
            )
    return {"model_data_level": model_data_level}


# ---------------------------------------------------------------- 解析配置与差异读取
def validate_parse_config(file_format: str, config: dict[str, Any]) -> dict[str, Any]:
    """按文件格式校验 ``ParseConfig`` 专属字段，用错返回 422。"""
    encoding = config.get("encoding")
    delimiter = config.get("delimiter")
    date_order = config.get("date_order")
    header_rows = list(config.get("header_rows") or [])
    column_types = list(config.get("column_types") or [])

    if encoding is not None and encoding not in _VALID_ENCODINGS:
        raise _validation_error("encoding", "不支持的文件编码")
    if delimiter is not None and delimiter not in _VALID_DELIMITERS:
        raise _validation_error("delimiter", "不支持的分隔符")
    if date_order is not None and date_order not in _VALID_DATE_ORDERS:
        raise _validation_error("date_order", "不支持的日期顺序")

    if file_format == "csv":
        if header_rows:
            raise _validation_error("header_rows", "CSV 首行必须是列名，不能指定表头行")
    else:
        if encoding is not None:
            raise _validation_error("encoding", "Excel 文件不需要指定编码")
        if delimiter is not None:
            raise _validation_error("delimiter", "Excel 文件不需要指定分隔符")

    seen_sheets: set[str] = set()
    clean_headers: list[dict[str, Any]] = []
    for item in header_rows:
        sheet = (item.get("sheet") or "").strip()
        row = int(item.get("row", 0))
        if not sheet or not 1 <= row <= 1000:
            raise _validation_error("header_rows", "表头行配置不正确")
        if sheet in seen_sheets:
            raise _validation_error("header_rows", f"工作表“{sheet}”的表头行不能重复指定")
        seen_sheets.add(sheet)
        clean_headers.append({"sheet": sheet, "row": row})

    seen_cols: set[tuple[str | None, str]] = set()
    clean_types: list[dict[str, Any]] = []
    for item in column_types:
        sheet = item.get("sheet")
        if file_format == "csv":
            if sheet is not None and str(sheet).strip() != "":
                raise _validation_error("column_types", "CSV 的列类型配置不能填写工作表名")
            sheet = None
        else:
            sheet = (sheet or "").strip()
            if not sheet:
                raise _validation_error("column_types", "Excel 的列类型配置必须填写工作表名")
        col = (item.get("column") or "").strip()
        ctype = item.get("type")
        if not col or ctype not in _VALID_COL_TYPES:
            raise _validation_error("column_types", "列类型配置不正确")
        key = (sheet, col)
        if key in seen_cols:
            raise _validation_error("column_types", f"列“{col}”的类型不能重复指定")
        seen_cols.add(key)
        clean_types.append({"sheet": sheet, "column": col, "type": ctype})

    return {
        "encoding": encoding,
        "delimiter": delimiter,
        "date_order": date_order,
        "header_rows": clean_headers,
        "column_types": clean_types,
    }


def set_parse_config(
    actor_id: UUID,
    fv_id: UUID,
    *,
    scope: Literal["platform", "personal"],
    config: dict[str, Any],
    enqueue_parse: Callable[[UUID, UUID], UUID],
) -> UUID:
    """整份替换文件版本的解析配置并重新入队后台解析。"""
    fv_meta = SourceFileVersion.objects.select_related("source").filter(id=fv_id).first()
    if fv_meta is None:
        raise Problem("NOT_FOUND")
    _check_source_scope(fv_meta.source, scope=scope, actor_id=actor_id)
    cleaned = validate_parse_config(fv_meta.format, config)

    with atomic():
        _assert_active_user(actor_id, require_admin=(scope == "platform"))
        source = _check_source_scope(
            lock(DataSource, fv_meta.source_id), scope=scope, actor_id=actor_id
        )
        fv = lock(SourceFileVersion, fv_id)
        if fv.status in ("ready", "parsing", "deleted") or source.current_file_version_id == fv.id:
            raise Problem("STATE_CONFLICT", "当前状态的文件版本不能修改解析配置")
        if not SourceFileContent.objects.filter(file_version_id=fv.id).exists():
            raise Problem("STATE_CONFLICT", "文件内容已删除，不能重新解析")

        fv_ref = encode_id("file_version", fv.id)
        active_task = rows(
            """
            SELECT 1 FROM task
            WHERE source_id = %s AND kind = 'file_parse'
              AND status IN ('queued', 'running')
              AND input ->> 'file_version_id' = %s
            LIMIT 1
            """,
            [source.id, fv_ref],
        )
        if active_task:
            raise Problem("STATE_CONFLICT", "该文件版本已有解析任务正在进行中")

        SourceFileVersion.objects.filter(id=fv.id).update(
            parse_config=cleaned,
            status="uploaded",
            failure_code=None,
            parse_report=None,
            data_check=None,
        )
        task_id = enqueue_parse(source.id, fv.id)
        audit.record(
            "file.parse_config",
            target_kind="file_version",
            target_id=fv.id,
            actor_id=actor_id,
            source_id=source.id,
            detail={"name": fv.original_name, "file_version_no": fv.version_no},
        )
        return task_id


def build_totals_and_coverage(
    *,
    before_report: dict[str, Any] | None,
    now_totals: dict[str, dict[str, str]],
    now_coverage: dict[str, dict[str, dict[str, str]]],
    table_labels: dict[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """对比当前版本与新版本的金额列合计及时间覆盖范围，生成 ``FileChanges`` 所需清单。"""
    before_totals: dict[str, dict[str, str]] = (
        dict(before_report.get("totals") or {}) if isinstance(before_report, dict) else {}
    )
    before_cov: dict[str, dict[str, dict[str, str]]] = (
        dict(before_report.get("coverage") or {}) if isinstance(before_report, dict) else {}
    )

    totals_out: list[dict[str, Any]] = []
    all_total_tables = list(dict.fromkeys([*before_totals.keys(), *now_totals.keys()]))
    for tname in all_total_tables:
        label = table_labels.get(tname, tname)
        b_cols = before_totals.get(tname, {})
        n_cols = now_totals.get(tname, {})
        for fname in dict.fromkeys([*b_cols.keys(), *n_cols.keys()]):
            totals_out.append(
                {
                    "table": label,
                    "field": fname,
                    "before": b_cols.get(fname),
                    "now": n_cols.get(fname),
                }
            )

    cov_out: list[dict[str, Any]] = []
    all_cov_tables = list(dict.fromkeys([*before_cov.keys(), *now_coverage.keys()]))
    for tname in all_cov_tables:
        label = table_labels.get(tname, tname)
        b_cols = before_cov.get(tname, {})
        n_cols = now_coverage.get(tname, {})
        for fname in dict.fromkeys([*b_cols.keys(), *n_cols.keys()]):
            cov_out.append(
                {
                    "table": label,
                    "field": fname,
                    "before": b_cols.get(fname),
                    "now": n_cols.get(fname),
                }
            )

    return totals_out, cov_out


def get_file_changes(
    viewer_id: UUID,
    fv_id: UUID,
    *,
    scope: Literal["platform", "personal"],
) -> dict[str, Any]:
    """读取文件版本与当前版本的差异、检查结果、影响数量及（按权限）现场前 5 行预览。"""
    fv = SourceFileVersion.objects.select_related("source").filter(id=fv_id).first()
    if fv is None:
        raise Problem("NOT_FOUND")
    source = _check_source_scope(fv.source, scope=scope, actor_id=viewer_id)

    report = fv.parse_report if isinstance(fv.parse_report, dict) else {}
    data_check = fv.data_check if isinstance(fv.data_check, dict) else {}

    changes: list[dict[str, Any]] = []
    if fv.structure_id is not None and fv.structure_id != source.current_structure_id:
        rev = StructureRevision.objects.filter(id=fv.structure_id, source_id=source.id).first()
        if rev is not None and rev.status == "pending":
            changes = list(rev.diff or [])

    affected_row = rows(
        """
        SELECT
          (SELECT count(*) FROM (
             SELECT id FROM board WHERE source_id = %(sid)s
             UNION
             SELECT board_id AS id FROM board_version WHERE source_id = %(sid)s
           ) b) AS boards,
          (SELECT count(*)
           FROM share_state ss
           JOIN board_version bv ON bv.id = ss.version_id
           WHERE bv.source_id = %(sid)s
             AND ss.state IN ('ok', 'paused', 'detached')) AS shares
        """,
        {"sid": source.id},
    )[0]

    # 预览必须现场从磁盘读取，绝不入库；平台文件仅在 needs_action 时给出，个人文件始终给出
    preview: list[dict[str, Any]] = []
    allow_preview = (scope == "personal") or (fv.status == "needs_action")
    if allow_preview and fv.status != "deleted":
        content = SourceFileContent.objects.filter(file_version_id=fv.id).first()
        if content is not None:
            raw_path = resolve_raw_path(content.storage_key)
            if raw_path is not None:
                preview = runner.read_preview(
                    raw_path=raw_path,
                    file_format=fv.format,
                    parse_config=fv.parse_config if isinstance(fv.parse_config, dict) else {},
                )

    csv_info = report.get("csv") if fv.format == "csv" else None
    return {
        "file_version_no": fv.version_no,
        "status": fv.status,
        "changes": changes,
        "keys": list(data_check.get("keys") or []),
        "relations": list(data_check.get("relations") or []),
        "totals": list(data_check.get("totals") or []),
        "affected": {
            "boards": int(affected_row["boards"]),
            "shares": int(affected_row["shares"]),
        },
        "coverage": list(data_check.get("coverage") or []),
        "failure_code": fv.failure_code,
        "problems": list(report.get("problems") or []),
        "notices": list(report.get("notices") or []),
        "csv": csv_info,
        "preview": preview,
    }


# ---------------------------------------------------------------- 引用、代为解除与安全删除
def load_file_version_for_access(
    fv_id: UUID,
    *,
    scope: Literal["admin", "personal"],
    actor_id: UUID,
) -> tuple[DataSource, SourceFileVersion]:
    """按访问范围加载文件版本与来源（``admin`` 允许查平台与个人文件，``personal`` 仅本人）。"""
    fv = SourceFileVersion.objects.select_related("source").filter(id=fv_id).first()
    if fv is None:
        raise Problem("NOT_FOUND")
    source = _check_source_scope(fv.source, scope=scope, actor_id=actor_id)
    return source, fv


def list_references_snapshot(fv_id: UUID) -> dict[str, Any]:
    """列出此刻仍在读取该文件版本的全部看板、草稿与正式版本（含已归档看板）。"""
    meta = rows(
        """
        SELECT fv.version_no, (s.current_file_version_id = fv.id) AS is_current
        FROM source_file_version fv
        JOIN data_source s ON s.id = fv.source_id
        WHERE fv.id = %s
        """,
        [fv_id],
    )
    if not meta:
        raise Problem("NOT_FOUND")

    ref_rows = rows(
        """
        WITH draft_refs AS (
          SELECT board_id FROM board_draft WHERE file_version_id = %(fv_id)s
        ),
        ver_refs AS (
          SELECT bv.board_id, array_agg(bv.version_no ORDER BY bv.version_no) AS version_nos
          FROM version_data_binding vdb
          JOIN board_version bv ON bv.id = vdb.version_id
          WHERE vdb.file_version_id = %(fv_id)s
          GROUP BY bv.board_id
        ),
        all_boards AS (
          SELECT board_id FROM draft_refs
          UNION
          SELECT board_id FROM ver_refs
        )
        SELECT b.id AS board_id, b.title, b.archived_at,
               u.display_name AS owner, u.is_active AS owner_active,
               (dr.board_id IS NOT NULL) AS has_draft,
               coalesce(vr.version_nos, ARRAY[]::integer[]) AS version_nos
        FROM all_boards ab
        JOIN board b ON b.id = ab.board_id
        JOIN user_account u ON u.id = b.owner_id
        LEFT JOIN draft_refs dr ON dr.board_id = b.id
        LEFT JOIN ver_refs vr ON vr.board_id = b.id
        ORDER BY b.created_at ASC, b.id ASC
        """,
        {"fv_id": fv_id},
    )

    refs = [
        {
            "board_id": encode_id("board", r["board_id"]),
            "title": r["title"],
            "owner": r["owner"],
            "owner_active": bool(r["owner_active"]),
            "archived": r["archived_at"] is not None,
            "draft": bool(r["has_draft"]),
            "version_nos": [int(v) for v in (r["version_nos"] or ())],
        }
        for r in ref_rows
    ]
    return {
        "file_version_no": int(meta[0]["version_no"]),
        "is_current": bool(meta[0]["is_current"]),
        "references": refs,
    }


def _list_source_references_snapshot(source_id: UUID) -> list[dict[str, Any]]:
    """汇总某来源下全部文件版本的所有看板引用，供删除整个个人来源时返回 ``FILE_IN_USE``。"""
    ref_rows = rows(
        """
        WITH draft_refs AS (
          SELECT DISTINCT bd.board_id
          FROM board_draft bd
          JOIN source_file_version fv ON fv.id = bd.file_version_id
          WHERE fv.source_id = %(sid)s
        ),
        ver_refs AS (
          SELECT bv.board_id,
                 array_agg(DISTINCT bv.version_no ORDER BY bv.version_no) AS version_nos
          FROM version_data_binding vdb
          JOIN board_version bv ON bv.id = vdb.version_id
          JOIN source_file_version fv ON fv.id = vdb.file_version_id
          WHERE fv.source_id = %(sid)s
          GROUP BY bv.board_id
        ),
        all_boards AS (
          SELECT board_id FROM draft_refs
          UNION
          SELECT board_id FROM ver_refs
        )
        SELECT b.id AS board_id, b.title, b.archived_at,
               u.display_name AS owner, u.is_active AS owner_active,
               (dr.board_id IS NOT NULL) AS has_draft,
               coalesce(vr.version_nos, ARRAY[]::integer[]) AS version_nos
        FROM all_boards ab
        JOIN board b ON b.id = ab.board_id
        JOIN user_account u ON u.id = b.owner_id
        LEFT JOIN draft_refs dr ON dr.board_id = b.id
        LEFT JOIN ver_refs vr ON vr.board_id = b.id
        ORDER BY b.created_at ASC, b.id ASC
        """,
        {"sid": source_id},
    )
    return [
        {
            "board_id": encode_id("board", r["board_id"]),
            "title": r["title"],
            "owner": r["owner"],
            "owner_active": bool(r["owner_active"]),
            "archived": r["archived_at"] is not None,
            "draft": bool(r["has_draft"]),
            "version_nos": [int(v) for v in (r["version_nos"] or ())],
        }
        for r in ref_rows
    ]


def release_file_references(
    actor_id: UUID,
    fv_id: UUID,
    *,
    board_ids: list[UUID],
    reason: str,
) -> dict[str, Any]:
    """管理员代已停用账号解除其指定看板对该文件的引用（写入审计，不删除文件）。

    任意所选看板的所有者仍处于启用状态时返回 409 ``STATE_CONFLICT``，一个都不解除。
    """
    unique_bids = list(dict.fromkeys(board_ids))
    if not unique_bids:
        raise _validation_error("board_ids", "请至少选择一个看板")
    clean_reason = (reason or "").strip()
    if not clean_reason or len(clean_reason) > 200 or _CONTROL_RE.search(clean_reason):
        raise _validation_error("reason", "原因须为 1 至 200 个可见字符")

    with atomic():
        # 先查看板所有者，按 UUID 排序一次性共享锁住全部涉及账号（含管理员本人），严守加锁顺序
        board_meta = rows(
            "SELECT id, owner_id, title FROM board WHERE id = ANY(%s)",
            [unique_bids],
        )
        if len(board_meta) != len(unique_bids):
            raise Problem("NOT_FOUND", "包含不存在的看板")

        all_user_ids = sorted({actor_id, *(r["owner_id"] for r in board_meta)})
        user_rows = rows(
            "SELECT id, is_active, role FROM user_account WHERE id = ANY(%s) ORDER BY id FOR SHARE",
            [all_user_ids],
        )
        user_map = {r["id"]: r for r in user_rows}
        actor_row = user_map.get(actor_id)
        if actor_row is None or not actor_row["is_active"]:
            raise Problem("ACCOUNT_DISABLED", "账号已停用，不能继续操作")
        if actor_row["role"] != "admin":
            raise Problem("FORBIDDEN")

        fv_obj = SourceFileVersion.objects.select_related("source").filter(id=fv_id).first()
        if fv_obj is None or fv_obj.source.deleted_at is not None:
            raise Problem("NOT_FOUND")

        lock(DataSource, fv_obj.source_id, share=True)
        fv = lock(SourceFileVersion, fv_id, share=True)

        # 按 UUID 排序独占锁住目标看板并复核所有者已停用
        sorted_bids = sorted(unique_bids)
        locked_boards = rows(
            "SELECT id, owner_id, title FROM board WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
            [sorted_bids],
        )
        if len(locked_boards) != len(sorted_bids):
            raise Problem("NOT_FOUND")

        for b in locked_boards:
            owner_row = user_map.get(b["owner_id"])
            if owner_row is None or owner_row["is_active"]:
                raise Problem(
                    "STATE_CONFLICT",
                    "看板所有者账号仍处于启用状态，不能代为解除引用",
                )

        # 解除草稿引用
        released_drafts = execute(
            """
            UPDATE board_draft
            SET file_version_id = NULL,
                structure_id = NULL,
                data_issues = '[]'::jsonb,
                updated_at = now()
            WHERE board_id = ANY(%s) AND file_version_id = %s
            """,
            [sorted_bids, fv.id],
        )

        # 解除正式版本的数据绑定（不可变版本本身不改动）
        released_versions = execute(
            """
            UPDATE version_data_binding vdb
            SET file_version_id = NULL,
                structure_id = NULL,
                state = 'detached',
                issues = '[]'::jsonb,
                binding_no = vdb.binding_no + 1,
                updated_at = now()
            FROM board_version bv
            WHERE vdb.version_id = bv.id
              AND bv.board_id = ANY(%s)
              AND vdb.file_version_id = %s
            """,
            [sorted_bids, fv.id],
        )

        audit.record(
            "file.release_references",
            target_kind="file_version",
            target_id=fv.id,
            actor_id=actor_id,
            source_id=fv.source_id,
            detail={
                "name": fv.original_name,
                "reason": clean_reason,
                "file_version_no": fv.version_no,
                "board_ids": [encode_id("board", b["id"]) for b in locked_boards],
                "board_titles": [b["title"] for b in locked_boards],
                "released_drafts": released_drafts,
                "released_versions": released_versions,
            },
        )
        return list_references_snapshot(fv.id)


def delete_file_version(
    actor_id: UUID,
    fv_id: UUID,
    *,
    scope: Literal["admin", "personal"],
) -> None:
    """删除文件内容并保留版本记录。仍有引用或为当前版本返回 409 ``FILE_IN_USE``。"""
    fv_probe = SourceFileVersion.objects.select_related("source").filter(id=fv_id).first()
    if fv_probe is None:
        raise Problem("NOT_FOUND")
    _check_source_scope(fv_probe.source, scope=scope, actor_id=actor_id)

    with atomic():
        _assert_active_user(actor_id, require_admin=(scope == "admin"))
        source = _check_source_scope(
            lock(DataSource, fv_probe.source_id), scope=scope, actor_id=actor_id
        )
        fv = lock(SourceFileVersion, fv_id)
        if fv.status == "parsing":
            raise Problem("STATE_CONFLICT", "文件正在解析中，请稍后再删除")
        if fv.status == "deleted":
            return

        ref_snap = list_references_snapshot(fv.id)
        if ref_snap["is_current"] or ref_snap["references"]:
            raise Problem(
                "FILE_IN_USE",
                "文件仍是来源的当前版本或仍有看板在引用，不能删除",
                details={
                    "is_current": ref_snap["is_current"],
                    "references": ref_snap["references"],
                },
            )

        content = SourceFileContent.objects.filter(file_version_id=fv.id).first()
        storage_key = content.storage_key if content else None
        parsed_key = content.parsed_key if content else None

        if content is not None:
            try:
                with atomic():
                    SourceFileContent.objects.filter(file_version_id=fv.id).delete()
            except IntegrityError:
                fresh = list_references_snapshot(fv.id)
                raise Problem(
                    "FILE_IN_USE",
                    "文件仍被看板引用，不能删除",
                    details={
                        "is_current": fresh["is_current"],
                        "references": fresh["references"],
                    },
                ) from None

        SourceFileVersion.objects.filter(id=fv.id).update(
            status="deleted",
            deleted_id=actor_id,
            deleted_at=Now(),
        )
        audit.record(
            "file.delete",
            target_kind="file_version",
            target_id=fv.id,
            actor_id=actor_id,
            source_id=source.id,
            detail={"name": fv.original_name, "file_version_no": fv.version_no},
        )
        transaction.on_commit(lambda: remove_disk_files(storage_key, parsed_key))


def delete_personal_source(actor_id: UUID, source_id: UUID) -> None:
    """删除整个个人文件来源及全部文件内容，任一版本仍有引用时返回 409 ``FILE_IN_USE``。"""
    with atomic():
        _assert_active_user(actor_id)
        source = _check_source_scope(
            lock(DataSource, source_id), scope="personal", actor_id=actor_id
        )
        if SourceFileVersion.objects.filter(source_id=source.id, status="parsing").exists():
            raise Problem("STATE_CONFLICT", "文件正在解析中，请稍后再删除")

        refs = _list_source_references_snapshot(source.id)
        if refs:
            raise Problem(
                "FILE_IN_USE",
                "仍有看板引用该文件的版本，请先解除引用后再删除",
                details={"references": refs},
            )

        contents = list(
            SourceFileContent.objects.filter(file_version__source_id=source.id).values_list(
                "storage_key", "parsed_key"
            )
        )
        # 先清空当前文件版本引用以解除 data_source_fk12，再删除全部文件内容（仍受外键保护）
        DataSource.objects.filter(id=source.id).update(
            current_file_version_id=None,
            updated_at=Now(),
        )
        try:
            with atomic():
                SourceFileContent.objects.filter(file_version__source_id=source.id).delete()
        except IntegrityError:
            fresh_refs = _list_source_references_snapshot(source.id)
            raise Problem(
                "FILE_IN_USE",
                "仍有看板引用该文件的版本，请先解除引用后再删除",
                details={"references": fresh_refs},
            ) from None

        SourceFileVersion.objects.filter(source_id=source.id).exclude(status="deleted").update(
            status="deleted",
            deleted_id=actor_id,
            deleted_at=Now(),
        )
        DataSource.objects.filter(id=source.id).update(
            deleted_at=Now(),
            grant_epoch=F("grant_epoch") + 1,
            ai_scope_epoch=F("ai_scope_epoch") + 1,
            row_version=F("row_version") + 1,
            updated_at=Now(),
        )
        audit.record(
            "my_source.delete",
            target_kind="source",
            target_id=source.id,
            actor_id=actor_id,
            source_id=source.id,
            detail={"name": source.name, "kind": source.kind},
        )
        transaction.on_commit(lambda: [remove_disk_files(sk, pk) for sk, pk in contents])


# ---------------------------------------------------------------- 兼容页面自动切换
def switch_compatible_pages(
    source_id: UUID,
    *,
    only_from_file_version_id: UUID | None = None,
    has_grant: Callable[[UUID, UUID], bool],
    evaluate_page: Callable[
        [DataSource, SourceFileVersion, dict[str, Any], dict[str, Any], UUID, UUID | None],
        list[dict[str, Any]],
    ],
) -> int:
    """将来源下兼容且试算通过的正式版本和草稿自动切换到来源当前文件版本。

    Web 与 Worker 共用本段逻辑：
    - 试算在事务外执行；若来源处于维护、当前文件版本缺失或发生临时源不可用则静默跳过。
    - 切换事务内加锁复核 ``current_file_version_id`` 与 ``grant_epoch`` 未变化且目标尚未切换，
      保证多人并发打开同一页面时只切换一次、``binding_no`` 只递增一次。
    - 已归档看板不自动切换，保留原有引用。
    """
    source = DataSource.objects.filter(id=source_id, deleted_at__isnull=True).first()
    if (
        source is None
        or source.kind not in ("excel", "csv")
        or source.status != "active"
        or source.current_file_version_id is None
        or source.current_structure_id is None
    ):
        return 0

    target_fv = SourceFileVersion.objects.filter(
        id=source.current_file_version_id,
        source_id=source.id,
        status="ready",
        deleted_at__isnull=True,
    ).first()
    if target_fv is None or target_fv.structure_id is None:
        return 0
    if not SourceFileContent.objects.filter(file_version_id=target_fv.id).exists():
        return 0

    checked_epoch = source.grant_epoch
    switched = 0

    # 1. 若有版本/草稿之前因新版不兼容处于 held，而来源已退回它们正在读的文件，直接恢复 current
    execute(
        """
        UPDATE version_data_binding
        SET state = 'current',
            checked_file_version_id = %s,
            issues = '[]'::jsonb,
            updated_at = now()
        WHERE source_id = %s
          AND file_version_id = %s
          AND state = 'held'
        """,
        [target_fv.id, source.id, target_fv.id],
    )
    execute(
        """
        UPDATE board_draft bd
        SET checked_file_version_id = %s,
            data_issues = '[]'::jsonb,
            updated_at = now()
        FROM board b
        WHERE bd.board_id = b.id
          AND b.source_id = %s
          AND bd.file_version_id = %s
          AND bd.data_issues <> '[]'::jsonb
        """,
        [target_fv.id, source.id, target_fv.id],
    )

    # 2. 扫描需要检查的正式版本数据绑定（跳过已归档和已解除绑定）
    binding_candidates = rows(
        """
        SELECT vdb.version_id, vdb.file_version_id, vdb.state, vdb.checked_file_version_id,
               bv.board_id, bv.version_no, bv.analysis, bv.page,
               b.owner_id, b.title
        FROM version_data_binding vdb
        JOIN board_version bv ON bv.id = vdb.version_id
        JOIN board b ON b.id = bv.board_id
        WHERE vdb.source_id = %(sid)s
          AND vdb.state IN ('current', 'held')
          AND vdb.file_version_id IS NOT NULL
          AND vdb.file_version_id <> %(target_fv)s
          AND b.archived_at IS NULL
          AND (%(from_fv)s::uuid IS NULL OR vdb.file_version_id = %(from_fv)s)
        ORDER BY bv.created_at ASC, vdb.version_id ASC
        """,
        {
            "sid": source.id,
            "target_fv": target_fv.id,
            "from_fv": only_from_file_version_id,
        },
    )

    for cand in binding_candidates:
        if not has_grant(source.id, cand["owner_id"]):
            continue
        analysis_json = _parse_json(cand["analysis"], {})
        page_json = _parse_json(cand["page"], {})
        try:
            issues = evaluate_page(
                source, target_fv, analysis_json, page_json, cand["board_id"], cand["version_id"]
            )
        except Problem as exc:
            if exc.code in ("SOURCE_PAUSED", "SOURCE_UNAVAILABLE", "SOURCE_BUSY", "BOARD_ARCHIVED"):
                continue
            raise

        with atomic():
            locked_src = lock(DataSource, source.id, share=True)
            if (
                locked_src.current_file_version_id != target_fv.id
                or locked_src.grant_epoch != checked_epoch
                or locked_src.status != "active"
            ):
                return switched
            locked_b = rows(
                "SELECT id, archived_at, title FROM board WHERE id = %s FOR SHARE",
                [cand["board_id"]],
            )
            if not locked_b or locked_b[0]["archived_at"] is not None:
                continue
            cur_vdb = rows(
                "SELECT version_id, file_version_id, state, binding_no "
                "FROM version_data_binding WHERE version_id = %s FOR UPDATE",
                [cand["version_id"]],
            )
            if not cur_vdb:
                continue
            vrow = cur_vdb[0]
            if vrow["state"] == "detached" or vrow["file_version_id"] == target_fv.id:
                continue

            if not issues:
                new_no = int(vrow["binding_no"]) + 1
                execute(
                    """
                    UPDATE version_data_binding
                    SET file_version_id = %s,
                        structure_id = %s,
                        state = 'current',
                        checked_file_version_id = %s,
                        issues = '[]'::jsonb,
                        binding_no = %s,
                        switched_at = now(),
                        updated_at = now()
                    WHERE version_id = %s
                    """,
                    [
                        target_fv.id,
                        target_fv.structure_id,
                        target_fv.id,
                        new_no,
                        cand["version_id"],
                    ],
                )
                audit.record(
                    "board.switch_data",
                    target_kind="version",
                    target_id=cand["version_id"],
                    actor_kind="system",
                    actor_id=None,
                    source_id=source.id,
                    detail={
                        "name": locked_b[0]["title"],
                        "version_no": cand["version_no"],
                        "file_version_no": target_fv.version_no,
                        "binding_no": new_no,
                    },
                )
                switched += 1
            else:
                execute(
                    """
                    UPDATE version_data_binding
                    SET state = 'held',
                        checked_file_version_id = %s,
                        issues = %s::jsonb,
                        updated_at = now()
                    WHERE version_id = %s
                    """,
                    [target_fv.id, json.dumps(issues, ensure_ascii=False), cand["version_id"]],
                )

    # 3. 扫描需要检查的草稿（跳过已归档和已解除绑定）
    draft_candidates = rows(
        """
        SELECT bd.board_id, bd.revision, bd.file_version_id, bd.analysis, bd.page,
               b.owner_id, b.title
        FROM board_draft bd
        JOIN board b ON b.id = bd.board_id
        WHERE b.source_id = %(sid)s
          AND bd.file_version_id IS NOT NULL
          AND bd.file_version_id <> %(target_fv)s
          AND b.archived_at IS NULL
          AND (%(from_fv)s::uuid IS NULL OR bd.file_version_id = %(from_fv)s)
        ORDER BY b.created_at ASC, bd.board_id ASC
        """,
        {
            "sid": source.id,
            "target_fv": target_fv.id,
            "from_fv": only_from_file_version_id,
        },
    )

    for cand in draft_candidates:
        if not has_grant(source.id, cand["owner_id"]):
            continue
        analysis_json = _parse_json(cand["analysis"], {})
        page_json = _parse_json(cand["page"], {})
        try:
            issues = evaluate_page(
                source, target_fv, analysis_json, page_json, cand["board_id"], None
            )
        except Problem as exc:
            if exc.code in ("SOURCE_PAUSED", "SOURCE_UNAVAILABLE", "SOURCE_BUSY", "BOARD_ARCHIVED"):
                continue
            raise

        with atomic():
            locked_src = lock(DataSource, source.id, share=True)
            if (
                locked_src.current_file_version_id != target_fv.id
                or locked_src.grant_epoch != checked_epoch
                or locked_src.status != "active"
            ):
                return switched
            locked_b = rows(
                "SELECT id, archived_at FROM board WHERE id = %s FOR SHARE",
                [cand["board_id"]],
            )
            if not locked_b or locked_b[0]["archived_at"] is not None:
                continue
            cur_d = rows(
                "SELECT board_id, revision, file_version_id FROM board_draft "
                "WHERE board_id = %s FOR UPDATE",
                [cand["board_id"]],
            )
            if not cur_d:
                continue
            drow = cur_d[0]
            if (
                drow["file_version_id"] is None
                or drow["file_version_id"] == target_fv.id
                or drow["revision"] != cand["revision"]
            ):
                continue

            if not issues:
                execute(
                    """
                    UPDATE board_draft
                    SET file_version_id = %s,
                        structure_id = %s,
                        checked_file_version_id = %s,
                        data_issues = '[]'::jsonb,
                        updated_at = now()
                    WHERE board_id = %s
                    """,
                    [target_fv.id, target_fv.structure_id, target_fv.id, cand["board_id"]],
                )
                switched += 1
            else:
                execute(
                    """
                    UPDATE board_draft
                    SET checked_file_version_id = %s,
                        data_issues = %s::jsonb,
                        updated_at = now()
                    WHERE board_id = %s
                    """,
                    [target_fv.id, json.dumps(issues, ensure_ascii=False), cand["board_id"]],
                )

    return switched
