"""平台数据源管理：新建、详情、列表、更新、更换连接、启用、维护、影响分析与删除。

只处理平台来源（``scope = 'platform'``），传入个人文件编号一律返回 404。
按模块导入边界，本模块不导入 ``catalog``、``boards``、``sharing``、``accounts``，跨表只读统计
直接走平台库原生 SQL，写入事务遵循 ``user_account → data_source`` 加锁顺序。
"""

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import IntegrityError, transaction
from django.db.models import F
from django.db.models.functions import Now

from tao.audit import service as audit
from tao.common import idempotency, limits
from tao.common.db import CHANNEL_AI_SCOPE, atomic, lock, notify, rows
from tao.common.errors import Problem
from tao.common.ids import encode_id, new_uuid
from tao.common.pagination import decode_cursor, encode_cursor
from tao.sources import drivers, engines
from tao.sources.models import DataSource, SourceConnection

log = logging.getLogger("tao.sources")

SourceKind = Literal["mysql", "postgresql", "sqlserver", "doris", "excel", "csv"]
SourceStatus = Literal["draft", "active", "maintenance"]
ModelDataLevel = Literal["none", "aggregates"]
TlsMode = Literal["disable", "require", "verify_full"]
ReadConsistency = Literal["transaction", "statement", "live", "unknown"]

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


# ---------------------------------------------------------------- 数据传输对象
@dataclass(frozen=True, slots=True)
class ConnectionInput:
    """新建或替换连接时传入的参数，``password`` 不进入 ``repr``。"""

    host: str
    port: int
    database_name: str
    schema_names: list[str]
    username: str
    tls_mode: TlsMode
    password: str | None = None

    def __repr__(self) -> str:
        return (
            f"ConnectionInput(host={self.host!r}, port={self.port!r}, "
            f"database_name={self.database_name!r}, username={self.username!r}, "
            f"tls_mode={self.tls_mode!r}, password='***')"
        )


@dataclass(frozen=True, slots=True)
class ConnectionInfo:
    """对外展示的数据库连接信息，不含密码明文或密文。"""

    host: str
    port: int
    database_name: str
    schema_names: list[str]
    username: str
    tls_mode: TlsMode
    password_set: bool
    server_version: str | None
    read_only: bool | None
    consistency: ReadConsistency
    checked_at: datetime | None
    check_code: str | None


@dataclass(frozen=True, slots=True)
class StructureInfo:
    """一版结构快照的简要引用。"""

    id: UUID
    structure_no: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class GrantInfo:
    """授权名单里的一个账号，含停用状态与未失效分享数。"""

    user_id: UUID
    login_name: str
    display_name: str
    is_active: bool
    active_shares: int


@dataclass(frozen=True, slots=True)
class FileVersionInfo:
    """来源关联的文件版本摘要，供平台文件来源展示 ``current_file`` / ``latest_file``。"""

    id: UUID
    file_version_no: int
    is_current: bool
    original_name: str
    format: str
    size_bytes: int
    status: str
    failure_code: str | None
    row_count: int | None
    csv: dict[str, Any] | None
    uploaded_by: str
    uploaded_at: datetime
    deleted_at: datetime | None


@dataclass(frozen=True, slots=True)
class AdminSourceSummary:
    """平台来源列表的一行。"""

    id: UUID
    name: str
    kind: SourceKind
    status: SourceStatus
    row_version: int
    open_tables: int
    granted_users: int
    ai_enabled: bool
    max_concurrency: int
    queued: int
    pending_relations: int
    open_requests: int
    read_consistency: ReadConsistency | None
    current_file: FileVersionInfo | None
    latest_file: FileVersionInfo | None


@dataclass(frozen=True, slots=True)
class AdminSourceDetailInfo(AdminSourceSummary):
    """平台来源完整详情，含连接、当前/待处理结构与授权名单。"""

    timezone: str
    timeout_ms: int
    model_data_level: ModelDataLevel
    connection: ConnectionInfo | None
    current_structure: StructureInfo | None
    pending_structure: StructureInfo | None
    grants: list[GrantInfo]


@dataclass(frozen=True, slots=True)
class SourceImpactInfo:
    """进入维护或删除平台来源的影响范围（含已归档看板）。"""

    boards: int
    versions: int
    shares: int


# ---------------------------------------------------------------- 参数校验与行锁
def _validation_error(field: str, message: str, rule: str = "invalid_value") -> Problem:
    return Problem(
        "VALIDATION_FAILED",
        message,
        details={"errors": [{"field": field, "message": message, "rule": rule}]},
    )


def _check_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned or len(cleaned) > 100 or _CONTROL_RE.search(cleaned):
        raise _validation_error("name", "数据源名称须为 1 至 100 个可见字符")
    return cleaned


def _check_timezone(timezone: str) -> str:
    cleaned = (timezone or "").strip()
    if not cleaned or len(cleaned) > 64 or _CONTROL_RE.search(cleaned):
        raise _validation_error("timezone", "时区格式不正确")
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        raise _validation_error("timezone", "不支持的时区名称") from None
    return cleaned


def _check_concurrency(value: int) -> int:
    if not isinstance(value, int) or not 1 <= value <= 100:
        raise _validation_error("max_concurrency", "并发上限须在 1 至 100 之间")
    return value


def _check_timeout(value: int) -> int:
    if not isinstance(value, int) or not 1000 <= value <= limits.AUTHORING_TIMEOUT_MS:
        raise _validation_error("timeout_ms", "查询超时须在 1000 至 30000 毫秒之间")
    return value


def _check_connection_input(
    kind: str, conn: ConnectionInput, *, require_password: bool
) -> ConnectionInput:
    host = (conn.host or "").strip()
    if not host or len(host) > 255 or _CONTROL_RE.search(host):
        raise _validation_error("connection.host", "主机地址格式不正确")
    if not isinstance(conn.port, int) or not 1 <= conn.port <= 65535:
        raise _validation_error("connection.port", "端口须在 1 至 65535 之间")
    database_name = (conn.database_name or "").strip()
    if not database_name or len(database_name) > 128 or _CONTROL_RE.search(database_name):
        raise _validation_error("connection.database_name", "数据库名格式不正确")
    username = (conn.username or "").strip()
    if not username or len(username) > 128 or _CONTROL_RE.search(username):
        raise _validation_error("connection.username", "账号名格式不正确")
    if conn.tls_mode not in ("disable", "require", "verify_full"):
        raise _validation_error("connection.tls_mode", "不支持的 TLS 模式")

    schemas: list[str] = []
    seen: set[str] = set()
    for raw_schema in conn.schema_names or ():
        item = (raw_schema or "").strip()
        if not item or len(item) > 128 or _CONTROL_RE.search(item):
            raise _validation_error("connection.schema_names", "模式名称格式不正确")
        if item not in seen:
            seen.add(item)
            schemas.append(item)
    if len(schemas) > 50:
        raise _validation_error("connection.schema_names", "模式数量不能超过 50 个")
    if kind in ("mysql", "doris") and schemas:
        raise _validation_error("connection.schema_names", "MySQL 和 Doris 不支持指定模式名称")

    if require_password and conn.password is None:
        raise _validation_error(
            "connection.password", "必须填写数据库密码", rule="password_required"
        )
    if conn.password is not None and len(conn.password) > 256:
        raise _validation_error("connection.password", "密码长度不能超过 256 个字符")

    return ConnectionInput(
        host=host,
        port=conn.port,
        database_name=database_name,
        schema_names=schemas,
        username=username,
        tls_mode=conn.tls_mode,
        password=conn.password,
    )


def _assert_active_actor(actor_id: UUID) -> None:
    """在事务开始时以共享锁确认操作人仍启用，遵循 ``user_account → data_source`` 加锁顺序。"""
    found = rows(
        "SELECT is_active, role FROM user_account WHERE id = %s FOR SHARE",
        [actor_id],
    )
    if not found or not found[0]["is_active"]:
        raise Problem("ACCOUNT_DISABLED", "账号已停用，不能继续操作")
    if found[0]["role"] != "admin":
        raise Problem("FORBIDDEN")


def _lock_platform_source(source_id: UUID) -> DataSource:
    """独占锁住一条未删除的平台来源，个人来源或已删除来源统一返回 404。"""
    source = lock(DataSource, source_id)
    if source.scope != "platform" or source.deleted_at is not None:
        raise Problem("NOT_FOUND")
    return source


def _check_revision(source: DataSource, expected_version: int) -> None:
    if source.row_version != expected_version:
        raise Problem(
            "REVISION_CONFLICT",
            "数据源已被修改，请重新加载",
            details={"current_revision": source.row_version},
        )


def _is_name_conflict(exc: IntegrityError) -> bool:
    diag = getattr(exc.__cause__, "diag", None)
    return diag is not None and diag.constraint_name == "data_source_ix6"


# ---------------------------------------------------------------- 列表与详情查询
_LIST_SQL = """
WITH page AS (
  SELECT d.id, d.name, d.kind, d.status, d.timezone, d.timeout_ms, d.model_data_level,
         d.max_concurrency, d.row_version, d.current_structure_id, d.current_file_version_id
  FROM data_source d
  WHERE d.scope = 'platform'
    AND d.deleted_at IS NULL
    AND (%(id)s::uuid IS NULL OR d.id = %(id)s)
    AND (%(before)s::uuid IS NULL OR d.id < %(before)s)
  ORDER BY d.id DESC
  LIMIT %(limit)s
)
SELECT p.*,
  sc.read_consistency,
  (SELECT count(*) FROM catalog_table t
   WHERE t.source_id = p.id AND t.is_open AND NOT t.is_missing) AS open_tables,
  (SELECT count(*) FROM source_grant g
   WHERE g.source_id = p.id AND g.revoked_at IS NULL) AS granted_users,
  (EXISTS (SELECT 1 FROM catalog_table t
           WHERE t.source_id = p.id AND t.ai_visible AND NOT t.is_missing)
   OR EXISTS (SELECT 1 FROM catalog_field f
              JOIN catalog_table t ON t.id = f.table_id
              WHERE t.source_id = p.id AND f.ai_visible AND NOT f.is_missing AND NOT t.is_missing)
  ) AS ai_enabled,
  (SELECT count(*) FROM query_execution q
   WHERE q.source_id = p.id AND q.status = 'queued'
     AND (q.lease_expires_at IS NULL OR q.lease_expires_at > now())) AS queued,
  CASE WHEN p.current_structure_id IS NULL THEN 0 ELSE (
    SELECT count(*) FROM relation r
    JOIN catalog_table ft ON ft.id = r.from_table_id
    JOIN catalog_table tt ON tt.id = r.to_table_id
    WHERE r.source_id = p.id
      AND NOT ft.is_missing AND NOT tt.is_missing
      AND NOT EXISTS (SELECT 1 FROM relation r2 WHERE r2.replaces_id = r.id)
      AND NOT EXISTS (
        SELECT 1 FROM relation_confirmation rc
        WHERE rc.relation_id = r.id AND rc.structure_id = p.current_structure_id
      )
  ) END AS pending_relations,
  (SELECT count(*) FROM admin_request ar
   WHERE ar.source_id = p.id AND ar.status = 'open') AS open_requests
FROM page p
LEFT JOIN source_connection sc ON sc.source_id = p.id
ORDER BY p.id DESC
"""

_FILE_VERSIONS_SQL = """
SELECT fv.id, fv.source_id, fv.version_no, fv.original_name, fv.format, fv.size_bytes,
       fv.status, fv.failure_code, fv.parse_report, fv.created_at, fv.deleted_at,
       u.display_name AS uploaded_by
FROM source_file_version fv
JOIN user_account u ON u.id = fv.uploaded_by
WHERE fv.id = ANY(%(ids)s)
"""

_LATEST_FILES_SQL = """
SELECT DISTINCT ON (fv.source_id)
       fv.id, fv.source_id, fv.version_no, fv.original_name, fv.format, fv.size_bytes,
       fv.status, fv.failure_code, fv.parse_report, fv.created_at, fv.deleted_at,
       u.display_name AS uploaded_by
FROM source_file_version fv
JOIN user_account u ON u.id = fv.uploaded_by
WHERE fv.source_id = ANY(%(source_ids)s)
ORDER BY fv.source_id, fv.version_no DESC
"""

_GRANTS_SQL = """
SELECT g.user_id, u.login_name, u.display_name, u.is_active,
  (SELECT count(*)
   FROM share_state ss
   JOIN board_version bv ON bv.id = ss.version_id
   WHERE ss.owner_id = g.user_id
     AND bv.source_id = g.source_id
     AND ss.state IN ('ok', 'paused', 'detached')) AS active_shares
FROM source_grant g
JOIN user_account u ON u.id = g.user_id
WHERE g.source_id = %(source_id)s AND g.revoked_at IS NULL
ORDER BY g.created_at ASC, g.user_id ASC
"""

_STRUCTURES_SQL = """
SELECT id, revision_no, status, created_at
FROM structure_revision
WHERE source_id = %(source_id)s
  AND (id = %(current_id)s OR status = 'pending')
ORDER BY revision_no DESC
"""


def _build_file_version(row: dict[str, Any], current_id: UUID | None) -> FileVersionInfo:
    report = row["parse_report"] if isinstance(row["parse_report"], dict) else None
    row_count = report.get("row_count") if report else None
    csv_info = report.get("csv") if (report and row["format"] == "csv") else None
    return FileVersionInfo(
        id=row["id"],
        file_version_no=row["version_no"],
        is_current=row["id"] == current_id,
        original_name=row["original_name"],
        format=row["format"],
        size_bytes=row["size_bytes"],
        status=row["status"],
        failure_code=row["failure_code"],
        row_count=row_count,
        csv=csv_info,
        uploaded_by=row["uploaded_by"],
        uploaded_at=row["created_at"],
        deleted_at=row["deleted_at"],
    )


def _load_file_refs(
    source_rows: list[dict[str, Any]],
) -> tuple[dict[UUID, FileVersionInfo], dict[UUID, FileVersionInfo]]:
    """批量加载文件来源的 ``current_file`` 与 ``latest_file``，避免 N+1 查询。"""
    file_source_ids = [r["id"] for r in source_rows if r["kind"] in drivers.FILE_KINDS]
    if not file_source_ids:
        return {}, {}
    current_ids_by_source = {
        r["id"]: r["current_file_version_id"]
        for r in source_rows
        if r["kind"] in drivers.FILE_KINDS
    }
    wanted_current = [fid for fid in current_ids_by_source.values() if fid is not None]
    current_map: dict[UUID, FileVersionInfo] = {}
    if wanted_current:
        for r in rows(_FILE_VERSIONS_SQL, {"ids": wanted_current}):
            sid = r["source_id"]
            current_map[sid] = _build_file_version(r, current_ids_by_source.get(sid))
    latest_map: dict[UUID, FileVersionInfo] = {}
    for r in rows(_LATEST_FILES_SQL, {"source_ids": file_source_ids}):
        sid = r["source_id"]
        latest_map[sid] = _build_file_version(r, current_ids_by_source.get(sid))
    return current_map, latest_map


def _to_connection_info(conn: SourceConnection) -> ConnectionInfo:
    return ConnectionInfo(
        host=conn.host,
        port=conn.port,
        database_name=conn.database_name,
        schema_names=list(conn.schema_names or ()),
        username=conn.username,
        tls_mode=conn.tls_mode,
        password_set=bool(conn.secret_ciphertext),
        server_version=conn.server_version,
        read_only=conn.is_read_only,
        consistency=conn.read_consistency,
        checked_at=conn.last_checked_at,
        check_code=conn.last_check_code,
    )


def list_admin_sources(
    viewer_id: UUID, *, cursor: str | None = None, limit: int = limits.PAGE_DEFAULT
) -> tuple[list[AdminSourceSummary], str | None]:
    """按创建倒序分页列出全部未删除的平台来源（不含个人文件）。"""
    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "admin_sources", "user": viewer_id}
    before = UUID(decode_cursor(cursor, bind=bind)) if cursor else None
    found = rows(_LIST_SQL, {"id": None, "before": before, "limit": limit + 1})
    page = found[:limit]
    more = len(found) > limit
    current_files, latest_files = _load_file_refs(page)

    items = [
        AdminSourceSummary(
            id=r["id"],
            name=r["name"],
            kind=r["kind"],
            status=r["status"],
            row_version=r["row_version"],
            open_tables=r["open_tables"],
            granted_users=r["granted_users"],
            ai_enabled=bool(r["ai_enabled"]),
            max_concurrency=r["max_concurrency"],
            queued=r["queued"],
            pending_relations=r["pending_relations"],
            open_requests=r["open_requests"],
            read_consistency=r["read_consistency"] if r["kind"] in drivers.DB_KINDS else None,
            current_file=current_files.get(r["id"]),
            latest_file=latest_files.get(r["id"]),
        )
        for r in page
    ]
    next_cursor = encode_cursor(str(items[-1].id), bind=bind) if more else None
    return items, next_cursor


def get_admin_source(source_id: UUID) -> AdminSourceDetailInfo:
    """读取平台来源详情（含连接、结构引用、授权名单）。个人来源或不存在返回 404。"""
    found = rows(_LIST_SQL, {"id": source_id, "before": None, "limit": 1})
    if not found:
        raise Problem("NOT_FOUND")
    r = found[0]
    current_files, latest_files = _load_file_refs(found)

    conn_info: ConnectionInfo | None = None
    if r["kind"] in drivers.DB_KINDS:
        conn_obj = SourceConnection.objects.filter(source_id=source_id).first()
        if conn_obj is not None:
            conn_info = _to_connection_info(conn_obj)

    current_struct: StructureInfo | None = None
    pending_struct: StructureInfo | None = None
    for sr in rows(
        _STRUCTURES_SQL,
        {"source_id": source_id, "current_id": r["current_structure_id"]},
    ):
        info = StructureInfo(
            id=sr["id"], structure_no=sr["revision_no"], created_at=sr["created_at"]
        )
        if r["current_structure_id"] is not None and sr["id"] == r["current_structure_id"]:
            current_struct = info
        if sr["status"] == "pending" and pending_struct is None:
            pending_struct = info

    grants = [
        GrantInfo(
            user_id=g["user_id"],
            login_name=g["login_name"],
            display_name=g["display_name"],
            is_active=bool(g["is_active"]),
            active_shares=g["active_shares"],
        )
        for g in rows(_GRANTS_SQL, {"source_id": source_id})
    ]

    return AdminSourceDetailInfo(
        id=r["id"],
        name=r["name"],
        kind=r["kind"],
        status=r["status"],
        row_version=r["row_version"],
        open_tables=r["open_tables"],
        granted_users=r["granted_users"],
        ai_enabled=bool(r["ai_enabled"]),
        max_concurrency=r["max_concurrency"],
        queued=r["queued"],
        pending_relations=r["pending_relations"],
        open_requests=r["open_requests"],
        read_consistency=r["read_consistency"] if r["kind"] in drivers.DB_KINDS else None,
        current_file=current_files.get(source_id),
        latest_file=latest_files.get(source_id),
        timezone=r["timezone"],
        timeout_ms=r["timeout_ms"],
        model_data_level=r["model_data_level"],
        connection=conn_info,
        current_structure=current_struct,
        pending_structure=pending_struct,
        grants=grants,
    )


# ---------------------------------------------------------------- 写操作
def create_source(
    actor_id: UUID,
    *,
    kind: SourceKind,
    name: str,
    timezone: str = "Asia/Shanghai",
    max_concurrency: int = 4,
    connection: ConnectionInput | None = None,
    idempotency_key: str,
) -> AdminSourceDetailInfo:
    """新建平台来源（数据库或文件）。

    带幂等登记，密码仅以带主密钥的摘要参与幂等比对，绝不落明文；凭据以来源编号作 AAD 加密保存。
    """
    if kind not in (*drivers.DB_KINDS, *drivers.FILE_KINDS):
        raise _validation_error("kind", "不支持的数据源类型")
    clean_name = _check_name(name)
    clean_tz = _check_timezone(timezone)
    clean_conc = _check_concurrency(max_concurrency)

    clean_conn: ConnectionInput | None = None
    if kind in drivers.DB_KINDS:
        if connection is None:
            raise _validation_error("connection", "数据库来源必须提供连接参数")
        clean_conn = _check_connection_input(kind, connection, require_password=True)
    elif connection is not None:
        raise _validation_error("connection", "文件来源不需要连接参数")

    idem_body: dict[str, Any] = {
        "kind": kind,
        "name": clean_name,
        "timezone": clean_tz,
        "max_concurrency": clean_conc,
    }
    if clean_conn is not None:
        idem_body["connection"] = {
            "host": clean_conn.host,
            "port": clean_conn.port,
            "database_name": clean_conn.database_name,
            "schema_names": clean_conn.schema_names,
            "username": clean_conn.username,
            "tls_mode": clean_conn.tls_mode,
            "password": idempotency.secret_fingerprint("source.password", clean_conn.password),
        }

    with atomic():
        _assert_active_actor(actor_id)
        source_id = new_uuid()
        replay = idempotency.claim(
            actor_id,
            "source.create",
            idempotency_key,
            idem_body,
            status_code=201,
            response={"source_id": str(source_id)},
        )
        if replay is not None:
            return get_admin_source(UUID(replay.response["source_id"]))

        try:
            with atomic():
                DataSource.objects.create(
                    id=source_id,
                    name=clean_name,
                    kind=kind,
                    scope="platform",
                    owner_id=None,
                    status="draft",
                    timezone=clean_tz,
                    model_data_level="none",
                    max_concurrency=clean_conc,
                    timeout_ms=limits.READ_TIMEOUT_MS,
                    created_id=actor_id,
                )
        except IntegrityError as exc:
            if _is_name_conflict(exc):
                raise Problem("STATE_CONFLICT", "已存在同名的数据源，请更换名称") from None
            raise

        if clean_conn is not None:
            assert clean_conn.password is not None
            sealed = drivers.seal_password(source_id, clean_conn.password)
            SourceConnection.objects.create(
                source_id=source_id,
                host=clean_conn.host,
                port=clean_conn.port,
                database_name=clean_conn.database_name,
                schema_names=clean_conn.schema_names,
                username=clean_conn.username,
                secret_ciphertext=sealed.ciphertext,
                secret_nonce=sealed.nonce,
                key_version=sealed.key_version,
                tls_mode=clean_conn.tls_mode,
                read_consistency="unknown",
            )

        audit.record(
            "source.create",
            target_kind="source",
            target_id=source_id,
            actor_id=actor_id,
            source_id=source_id,
            detail={"name": clean_name, "kind": kind},
        )
        return get_admin_source(source_id)


def update_source(
    actor_id: UUID,
    source_id: UUID,
    *,
    expected_version: int,
    name: str | None = None,
    timezone: str | None = None,
    max_concurrency: int | None = None,
    timeout_ms: int | None = None,
    model_data_level: ModelDataLevel | None = None,
) -> AdminSourceDetailInfo:
    """更新平台来源设置（需 ``If-Match`` 乐观锁）。收回汇总外发时递增 ``ai_scope_epoch`` 并通知。"""
    clean_name = _check_name(name) if name is not None else None
    clean_tz = _check_timezone(timezone) if timezone is not None else None
    clean_conc = _check_concurrency(max_concurrency) if max_concurrency is not None else None
    clean_timeout = _check_timeout(timeout_ms) if timeout_ms is not None else None
    if model_data_level is not None and model_data_level not in ("none", "aggregates"):
        raise _validation_error("model_data_level", "不支持的汇总外发级别")

    with atomic():
        _assert_active_actor(actor_id)
        source = _lock_platform_source(source_id)
        _check_revision(source, expected_version)

        updates: dict[str, Any] = {}
        changed: dict[str, Any] = {}
        if clean_name is not None and clean_name != source.name:
            updates["name"] = clean_name
            changed["name"] = {"from": source.name, "to": clean_name}
        if clean_tz is not None and clean_tz != source.timezone:
            updates["timezone"] = clean_tz
            changed["timezone"] = {"from": source.timezone, "to": clean_tz}
        if clean_conc is not None and clean_conc != source.max_concurrency:
            updates["max_concurrency"] = clean_conc
            changed["max_concurrency"] = {"from": source.max_concurrency, "to": clean_conc}
        if clean_timeout is not None and clean_timeout != source.timeout_ms:
            updates["timeout_ms"] = clean_timeout
            changed["timeout_ms"] = {"from": source.timeout_ms, "to": clean_timeout}

        revoked_ai_level = False
        if model_data_level is not None and model_data_level != source.model_data_level:
            updates["model_data_level"] = model_data_level
            changed["model_data_level"] = {
                "from": source.model_data_level,
                "to": model_data_level,
            }
            if source.model_data_level == "aggregates" and model_data_level == "none":
                revoked_ai_level = True
                updates["ai_scope_epoch"] = F("ai_scope_epoch") + 1

        if updates:
            updates["row_version"] = F("row_version") + 1
            updates["updated_at"] = Now()
            try:
                with atomic():
                    DataSource.objects.filter(id=source_id).update(**updates)
            except IntegrityError as exc:
                if _is_name_conflict(exc):
                    raise Problem("STATE_CONFLICT", "已存在同名的数据源，请更换名称") from None
                raise

            if revoked_ai_level:
                # 通知 Worker 中断该来源进行中的模型请求
                notify(CHANNEL_AI_SCOPE, str(source_id))

            audit.record(
                "source.update",
                target_kind="source",
                target_id=source_id,
                actor_id=actor_id,
                source_id=source_id,
                detail={"name": clean_name or source.name, "changes": changed},
            )

        return get_admin_source(source_id)


def replace_connection(
    actor_id: UUID,
    source_id: UUID,
    *,
    expected_version: int,
    connection: ConnectionInput,
) -> tuple[ConnectionInfo, int]:
    """整份替换数据库连接参数。

    不带密码时沿用原密文；但主机、端口或账号任一变化必须重新填写密码，避免把旧密码发往另一台主机。
    替换后清空最近一次连接测试结论，并在提交后释放旧连接池。
    """
    with atomic():
        _assert_active_actor(actor_id)
        source = _lock_platform_source(source_id)
        if source.kind not in drivers.DB_KINDS:
            raise Problem("STATE_CONFLICT", "文件来源没有数据库连接参数")
        _check_revision(source, expected_version)

        clean_conn = _check_connection_input(source.kind, connection, require_password=False)
        existing = SourceConnection.objects.filter(source_id=source_id).first()
        if existing is None:
            raise Problem("STATE_CONFLICT", "数据源连接记录缺失")

        endpoint_changed = (
            clean_conn.host != existing.host
            or clean_conn.port != existing.port
            or clean_conn.username != existing.username
        )
        if clean_conn.password is None and endpoint_changed:
            raise _validation_error(
                "password",
                "修改主机、端口或账号时必须重新填写密码",
                rule="password_required",
            )

        conn_updates: dict[str, Any] = {
            "host": clean_conn.host,
            "port": clean_conn.port,
            "database_name": clean_conn.database_name,
            "schema_names": clean_conn.schema_names,
            "username": clean_conn.username,
            "tls_mode": clean_conn.tls_mode,
            "server_version": None,
            "read_consistency": "unknown",
            "is_read_only": None,
            "last_checked_at": None,
            "last_check_code": None,
            "updated_at": Now(),
        }
        if clean_conn.password is not None:
            sealed = drivers.seal_password(source_id, clean_conn.password)
            conn_updates |= {
                "secret_ciphertext": sealed.ciphertext,
                "secret_nonce": sealed.nonce,
                "key_version": sealed.key_version,
            }

        SourceConnection.objects.filter(source_id=source_id).update(**conn_updates)
        DataSource.objects.filter(id=source_id).update(
            row_version=F("row_version") + 1, updated_at=Now()
        )
        audit.record(
            "source.replace_connection",
            target_kind="source",
            target_id=source_id,
            actor_id=actor_id,
            source_id=source_id,
            detail={
                "name": source.name,
                "host": clean_conn.host,
                "port": clean_conn.port,
                "database_name": clean_conn.database_name,
                "tls_mode": clean_conn.tls_mode,
                "password_changed": clean_conn.password is not None,
            },
        )
        transaction.on_commit(lambda: engines.invalidate_engine(source_id))
        refreshed_conn = SourceConnection.objects.get(source_id=source_id)
        refreshed_ver = DataSource.objects.values_list("row_version", flat=True).get(id=source_id)
        return _to_connection_info(refreshed_conn), refreshed_ver


def activate_source(actor_id: UUID, source_id: UUID) -> AdminSourceDetailInfo:
    """启用来源或结束维护（幂等）。

    没有结构、连接未测试通过或账号可写时返回 409。从维护中恢复时 ``grant_epoch`` 加一。
    """
    with atomic():
        _assert_active_actor(actor_id)
        source = _lock_platform_source(source_id)
        if source.status == "active":
            return get_admin_source(source_id)

        if source.current_structure_id is None:
            raise Problem("STATE_CONFLICT", "尚未读取并发布数据结构，不能启用数据源")

        if source.kind in drivers.DB_KINDS:
            conn = SourceConnection.objects.filter(source_id=source_id).first()
            if conn is None or conn.last_checked_at is None:
                raise Problem("STATE_CONFLICT", "数据库连接尚未测试通过，不能启用数据源")
            if conn.is_read_only is False or conn.last_check_code == "NOT_READ_ONLY":
                raise Problem("STATE_CONFLICT", "数据库账号具有写入权限，不能启用数据源")
            if conn.last_check_code is not None or conn.is_read_only is not True:
                raise Problem("STATE_CONFLICT", "数据库连接测试未通过，不能启用数据源")
        elif source.current_file_version_id is None:
            raise Problem("STATE_CONFLICT", "尚未有可用的文件版本，不能启用数据源")

        was_maintenance = source.status == "maintenance"
        updates: dict[str, Any] = {
            "status": "active",
            "row_version": F("row_version") + 1,
            "updated_at": Now(),
        }
        if was_maintenance:
            updates["grant_epoch"] = F("grant_epoch") + 1
        DataSource.objects.filter(id=source_id).update(**updates)

        action = "source.end_maintenance" if was_maintenance else "source.activate"
        audit.record(
            action,
            target_kind="source",
            target_id=source_id,
            actor_id=actor_id,
            source_id=source_id,
            detail={"name": source.name, "from": source.status, "to": "active"},
        )
        return get_admin_source(source_id)


def start_maintenance(actor_id: UUID, source_id: UUID) -> AdminSourceDetailInfo:
    """来源进入维护（幂等）。暂停取数、对话和分享，不改授权和链接，``grant_epoch`` 加一。"""
    with atomic():
        _assert_active_actor(actor_id)
        source = _lock_platform_source(source_id)
        if source.status == "draft":
            raise Problem("STATE_CONFLICT", "配置中的数据源不能进入维护")
        if source.status == "maintenance":
            return get_admin_source(source_id)

        DataSource.objects.filter(id=source_id).update(
            status="maintenance",
            grant_epoch=F("grant_epoch") + 1,
            row_version=F("row_version") + 1,
            updated_at=Now(),
        )
        audit.record(
            "source.maintenance",
            target_kind="source",
            target_id=source_id,
            actor_id=actor_id,
            source_id=source_id,
            detail={"name": source.name},
        )
        return get_admin_source(source_id)


_IMPACT_SQL = """
SELECT
  (SELECT count(*) FROM (
     SELECT id FROM board WHERE source_id = %(sid)s
     UNION
     SELECT board_id AS id FROM board_version WHERE source_id = %(sid)s
   ) b) AS boards,
  (SELECT count(*) FROM board_version WHERE source_id = %(sid)s) AS versions,
  (SELECT count(*)
   FROM share_state ss
   JOIN board_version bv ON bv.id = ss.version_id
   WHERE bv.source_id = %(sid)s
     AND ss.state IN ('ok', 'paused', 'detached')) AS shares
"""


def get_source_impact(source_id: UUID) -> SourceImpactInfo:
    """统计进入维护或删除平台来源会影响的看板、版本和有效分享数（看板含已归档）。"""
    exists = DataSource.objects.filter(
        id=source_id, scope="platform", deleted_at__isnull=True
    ).exists()
    if not exists:
        raise Problem("NOT_FOUND")
    stat = rows(_IMPACT_SQL, {"sid": source_id})[0]
    return SourceImpactInfo(
        boards=stat["boards"],
        versions=stat["versions"],
        shares=stat["shares"],
    )


def delete_source(actor_id: UUID, source_id: UUID) -> None:
    """软删除平台来源。有任意看板或版本引用（含已归档）时返回 409 ``STATE_CONFLICT``。"""
    with atomic():
        _assert_active_actor(actor_id)
        source = _lock_platform_source(source_id)
        referenced = rows(
            """
            SELECT (
              EXISTS (SELECT 1 FROM board WHERE source_id = %(sid)s)
              OR EXISTS (SELECT 1 FROM board_version WHERE source_id = %(sid)s)
            ) AS used
            """,
            {"sid": source_id},
        )[0]["used"]
        if referenced:
            raise Problem("STATE_CONFLICT", "仍有看板引用该数据源（含已归档看板），不能删除")

        # 删除连接凭据记录并软删除来源行，释放同名唯一索引占用
        SourceConnection.objects.filter(source_id=source_id).delete()
        DataSource.objects.filter(id=source_id).update(
            deleted_at=Now(),
            grant_epoch=F("grant_epoch") + 1,
            ai_scope_epoch=F("ai_scope_epoch") + 1,
            row_version=F("row_version") + 1,
            updated_at=Now(),
        )
        audit.record(
            "source.delete",
            target_kind="source",
            target_id=source_id,
            actor_id=actor_id,
            source_id=source_id,
            detail={"name": source.name, "kind": source.kind},
        )
        transaction.on_commit(lambda: engines.invalidate_engine(source_id))


# ---------------------------------------------------------------- 接口字典转换辅助
def file_version_dict(item: FileVersionInfo | None) -> dict[str, Any] | None:
    """将 ``FileVersionInfo`` 转成响应字典。"""
    if item is None:
        return None
    return {
        "id": encode_id("file_version", item.id),
        "file_version_no": item.file_version_no,
        "is_current": item.is_current,
        "original_name": item.original_name,
        "format": item.format,
        "size_bytes": item.size_bytes,
        "status": item.status,
        "failure_code": item.failure_code,
        "row_count": item.row_count,
        "csv": item.csv,
        "uploaded_by": item.uploaded_by,
        "uploaded_at": item.uploaded_at,
        "deleted_at": item.deleted_at,
    }


def connection_dict(conn: ConnectionInfo | None) -> dict[str, Any] | None:
    """将 ``ConnectionInfo`` 转成 ``ConnectionView`` 响应字典。"""
    if conn is None:
        return None
    return {
        "host": conn.host,
        "port": conn.port,
        "database_name": conn.database_name,
        "schema_names": conn.schema_names,
        "username": conn.username,
        "tls_mode": conn.tls_mode,
        "password_set": conn.password_set,
        "server_version": conn.server_version,
        "read_only": conn.read_only,
        "consistency": conn.consistency,
        "checked_at": conn.checked_at,
        "check_code": conn.check_code,
    }


def source_item_dict(item: AdminSourceSummary) -> dict[str, Any]:
    """将 ``AdminSourceSummary`` 转成 ``AdminSourceItem`` 响应字典。"""
    return {
        "id": encode_id("source", item.id),
        "name": item.name,
        "kind": item.kind,
        "status": item.status,
        "open_tables": item.open_tables,
        "granted_users": item.granted_users,
        "ai_enabled": item.ai_enabled,
        "max_concurrency": item.max_concurrency,
        "queued": item.queued,
        "pending_relations": item.pending_relations,
        "open_requests": item.open_requests,
        "read_consistency": item.read_consistency,
        "current_file": file_version_dict(item.current_file),
        "latest_file": file_version_dict(item.latest_file),
    }


def source_detail_dict(detail: AdminSourceDetailInfo) -> dict[str, Any]:
    """将 ``AdminSourceDetailInfo`` 转成 ``AdminSourceDetail`` 响应字典。"""
    return {
        **source_item_dict(detail),
        "timezone": detail.timezone,
        "timeout_ms": detail.timeout_ms,
        "model_data_level": detail.model_data_level,
        "connection": connection_dict(detail.connection),
        "current_structure": detail.current_structure
        and {
            "id": encode_id("structure", detail.current_structure.id),
            "structure_no": detail.current_structure.structure_no,
            "created_at": detail.current_structure.created_at,
        },
        "pending_structure": detail.pending_structure
        and {
            "id": encode_id("structure", detail.pending_structure.id),
            "structure_no": detail.pending_structure.structure_no,
            "created_at": detail.pending_structure.created_at,
        },
        "grants": [
            {
                "user_id": encode_id("user", g.user_id),
                "login_name": g.login_name,
                "display_name": g.display_name,
                "is_active": g.is_active,
                "active_shares": g.active_shares,
            }
            for g in detail.grants
        ],
    }
