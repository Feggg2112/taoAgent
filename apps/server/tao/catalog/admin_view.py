"""管理视图：平台来源的全部表、字段、候选关系、业务标识与待办，只给管理员。

同时提供个人文件所有者的业务标识与关系查询视图（通过 ``scope="personal"`` 严格核对所有者）。
本模块绝不导入 ``tao.conversations``，管理员待办通过只读 SQL 读取且绝不返回提问人。
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from django.db.models.functions import Now

from tao.accounts.models import UserAccount
from tao.accounts.service import CurrentUser, assert_active
from tao.audit import service as audit
from tao.catalog.evidence import pending_notes
from tao.catalog.identify import compute_relation_doubts
from tao.catalog.models import (
    BusinessKey,
    BusinessKeyConfirmation,
    BusinessKeyField,
    CatalogField,
    CatalogTable,
    Relation,
    RelationConfirmation,
    RelationKeyPair,
)
from tao.catalog.resolve import snapshot_of
from tao.catalog.snapshot import declared_marks
from tao.common import limits
from tao.common.db import atomic, lock, rows
from tao.common.errors import Problem
from tao.common.ids import encode_id
from tao.common.pagination import decode_cursor, encode_cursor
from tao.sources.models import DataSource

_SCHEMA_KINDS = frozenset({"postgresql", "sqlserver"})
_NUMERIC_TYPES = frozenset({"integer", "decimal"})
_VALID_BK_DOUBTS = frozenset(
    {
        "INFERRED",
        "MULTIPLE_CANDIDATES",
        "NOT_UNIQUE",
        "HAS_EMPTY",
        "LOW_MATCH",
        "TIMEOUT",
        "COLUMN_CHANGED",
    }
)
_VALID_REL_DOUBTS = frozenset(
    {
        "NOT_ENFORCED",
        "NAME_DIFFERS",
        "TYPE_DIFFERS",
        "TARGET_NOT_UNIQUE",
        "LOW_MATCH",
        "NOT_SAMPLED",
        "MULTIPLE_CANDIDATES",
        "TIMEOUT",
        "COLUMN_CHANGED",
    }
)

# 只查平台来源的待办，绝不查询或返回 requested_by、task_id、question_ids
_ADMIN_REQUESTS_SQL = """
SELECT r.id, r.ticket_no, r.kind, r.reason, r.status, r.relation_id,
       r.created_at, r.handled_at,
       s.id AS source_id, s.name AS source_name, s.kind AS source_kind,
       t.id AS table_id, t.display_name AS table_name, t.physical_name AS table_physical,
       ft.id AS from_table_id, ft.display_name AS from_table_name,
       ft.physical_name AS from_table_physical,
       tt.id AS to_table_id, tt.display_name AS to_table_name,
       tt.physical_name AS to_table_physical
FROM admin_request r
JOIN data_source s ON s.id = r.source_id
LEFT JOIN catalog_table t ON t.id = r.table_id
LEFT JOIN catalog_table ft ON ft.id = r.from_table_id
LEFT JOIN catalog_table tt ON tt.id = r.to_table_id
WHERE s.scope = 'platform'
  AND s.deleted_at IS NULL
  AND r.status = %(status)s
  AND (
    %(after_ts)s::timestamptz IS NULL
    OR (r.created_at, r.id) > (%(after_ts)s::timestamptz, %(after_id)s::uuid)
  )
ORDER BY r.created_at ASC, r.id ASC
LIMIT %(limit)s
"""


def _check_source_scope(
    source: DataSource | None,
    *,
    scope: Literal["platform", "personal"],
    owner_id: UUID | None = None,
) -> DataSource:
    """核对来源未删除且归属与当前视图范围一致，不符统一返回 404。"""
    if source is None or source.deleted_at is not None:
        raise Problem("NOT_FOUND")
    if scope == "platform":
        if source.scope != "platform":
            raise Problem("NOT_FOUND")
    else:
        if source.scope != "personal" or owner_id is None or source.owner_id != owner_id:
            raise Problem("NOT_FOUND")
    return source


def _declared_key_marks(source: DataSource) -> dict[str, str]:
    """返回来源当前结构上声明的主键/外键标记（文件来源恒为空）。"""
    if source.kind in ("excel", "csv") or source.current_structure_id is None:
        return {}
    marks = declared_marks(snapshot_of(source.current_structure_id))
    return {ref: mark for ref, (mark, _) in marks.items()}


def _field_detail(field: CatalogField, key_marks: dict[str, str]) -> dict[str, Any]:
    """把单个 ``CatalogField`` 组装为 ``AdminFieldDetail`` 结构。"""
    ref = encode_id("field", field.id)
    return {
        "id": ref,
        "name": field.display_name,
        "physical_name": field.physical_name,
        "type": field.data_type,
        "physical_type": field.physical_type,
        "nullable": field.is_nullable,
        "key": None if field.is_missing else key_marks.get(ref),
        "comment": field.comment,
        "is_open": field.is_open,
        "ai_visible": field.ai_visible,
        "time_basis": field.time_basis,
        "unit_code": field.unit_code,
        "unit_exponent": field.unit_exponent,
        "is_missing": field.is_missing,
    }


def _table_detail(
    table: CatalogTable,
    source: DataSource,
    fields: list[CatalogField],
    *,
    key_marks: dict[str, str],
    ready: bool,
) -> dict[str, Any]:
    """把 ``CatalogTable`` 及其字段组装为 ``AdminTableDetail`` 结构。"""
    return {
        "id": encode_id("table", table.id),
        "name": table.display_name,
        "physical_schema": (table.physical_schema or None)
        if source.kind in _SCHEMA_KINDS
        else None,
        "physical_name": None if source.kind == "csv" else table.physical_name,
        "comment": table.comment,
        "row_meaning": table.row_meaning,
        "is_open": table.is_open,
        "allow_detail": table.allow_detail,
        "allow_sampling": table.allow_sampling,
        "ai_visible": table.ai_visible,
        "ready": ready,
        "is_missing": table.is_missing,
        "fields": [_field_detail(f, key_marks) for f in fields],
    }


def _matches(needle: str, *texts: str | None) -> bool:
    """不区分大小写子串匹配。"""
    return any(t is not None and needle in t.lower() for t in texts)


def list_tables(source_id: UUID, *, q: str | None = None) -> tuple[list[dict[str, Any]], int]:
    """列出平台来源的全部表和字段（含未开放与缺失项），并返回来源当前 ``row_version``。"""
    source = _check_source_scope(DataSource.objects.filter(id=source_id).first(), scope="platform")
    key_marks = _declared_key_marks(source)
    tables = list(
        CatalogTable.objects.filter(source_id=source_id).order_by(
            "physical_schema", "physical_name", "id"
        )
    )
    fields = list(
        CatalogField.objects.filter(table__source_id=source_id).order_by("position", "id")
    )
    fields_by_table: dict[UUID, list[CatalogField]] = {}
    for f in fields:
        fields_by_table.setdefault(f.table_id, []).append(f)

    ready_tables: set[UUID] = set()
    if source.current_structure_id is not None:
        ready_tables = set(
            BusinessKeyConfirmation.objects.filter(
                structure_id=source.current_structure_id,
                table_id__in=[t.id for t in tables],
                kind="identity",
                status="confirmed",
            ).values_list("table_id", flat=True)
        )

    needle = (q or "").replace("\0", "").strip().lower() or None
    out: list[dict[str, Any]] = []
    for t in tables:
        t_fields = fields_by_table.get(t.id, [])
        phys_name = None if source.kind == "csv" else t.physical_name
        if needle is not None:
            table_hit = _matches(needle, t.display_name, phys_name, t.comment, t.row_meaning)
            if table_hit:
                matched = t_fields
            else:
                matched = [
                    f
                    for f in t_fields
                    if _matches(needle, f.display_name, f.physical_name, f.comment)
                ]
                if not matched:
                    continue
        else:
            matched = t_fields
        out.append(
            _table_detail(
                t,
                source,
                matched,
                key_marks=key_marks,
                ready=(not t.is_missing and t.id in ready_tables),
            )
        )
    return out, source.row_version


def update_table(
    actor: CurrentUser,
    table_id: UUID,
    *,
    fields_set: set[str],
    name: str | None = None,
    row_meaning: str | None = None,
) -> dict[str, Any]:
    """修改平台来源表的显示名或每行含义，通过 ``fields_set`` 区分省略与清空。"""
    if "name" in fields_set and name is None:
        raise Problem("VALIDATION_FAILED", "表的显示名不能为空")

    with atomic():
        assert_active(actor.id)
        table = CatalogTable.objects.filter(id=table_id).select_related("source").first()
        if table is None:
            raise Problem("NOT_FOUND")
        source = _check_source_scope(lock(DataSource, table.source_id), scope="platform")
        table = CatalogTable.objects.get(id=table_id)

        changes: dict[str, Any] = {}
        if "name" in fields_set and name is not None and name != table.display_name:
            changes["display_name"] = name
        if "row_meaning" in fields_set and row_meaning != table.row_meaning:
            changes["row_meaning"] = row_meaning

        if changes:
            CatalogTable.objects.filter(id=table.id).update(updated_at=Now(), **changes)
            for k, v in changes.items():
                setattr(table, k, v)
            audit.record(
                "catalog.update_table",
                target_kind="table",
                target_id=table.id,
                actor_id=actor.id,
                source_id=source.id,
                detail={"name": table.display_name, "fields": sorted(changes)},
            )

        key_marks = _declared_key_marks(source)
        t_fields = list(CatalogField.objects.filter(table_id=table.id).order_by("position", "id"))
        ready = (
            not table.is_missing
            and source.current_structure_id is not None
            and BusinessKeyConfirmation.objects.filter(
                structure_id=source.current_structure_id,
                table_id=table.id,
                kind="identity",
                status="confirmed",
            ).exists()
        )
        return _table_detail(table, source, t_fields, key_marks=key_marks, ready=ready)


def update_field(
    actor: CurrentUser,
    field_id: UUID,
    *,
    fields_set: set[str],
    name: str | None = None,
    time_basis: str | None = None,
    unit_code: str | None = None,
    unit_exponent: int | None = None,
) -> dict[str, Any]:
    """修改平台来源字段的显示名、时间基准和单位，校验字段类型是否匹配。"""
    if "name" in fields_set and name is None:
        raise Problem("VALIDATION_FAILED", "字段显示名不能为空")

    with atomic():
        assert_active(actor.id)
        fld = CatalogField.objects.filter(id=field_id).select_related("table").first()
        if fld is None:
            raise Problem("NOT_FOUND")
        source = _check_source_scope(lock(DataSource, fld.table.source_id), scope="platform")
        fld = CatalogField.objects.get(id=field_id)

        if "time_basis" in fields_set and time_basis is not None and fld.data_type != "datetime":
            raise Problem("VALIDATION_FAILED", "时间基准只适用于日期时间列")
        if (
            ("unit_code" in fields_set and unit_code is not None)
            or ("unit_exponent" in fields_set and unit_exponent is not None)
        ) and fld.data_type not in _NUMERIC_TYPES:
            raise Problem("VALIDATION_FAILED", "单位和指数只适用于数字列")

        changes: dict[str, Any] = {}
        if "name" in fields_set and name is not None and name != fld.display_name:
            changes["display_name"] = name
        if "time_basis" in fields_set and time_basis != fld.time_basis:
            changes["time_basis"] = time_basis
        if "unit_code" in fields_set and unit_code != fld.unit_code:
            changes["unit_code"] = unit_code
        if "unit_exponent" in fields_set and unit_exponent != fld.unit_exponent:
            changes["unit_exponent"] = unit_exponent

        if changes:
            CatalogField.objects.filter(id=fld.id).update(updated_at=Now(), **changes)
            for k, v in changes.items():
                setattr(fld, k, v)
            audit.record(
                "catalog.update_field",
                target_kind="field",
                target_id=fld.id,
                actor_id=actor.id,
                source_id=source.id,
                detail={"name": fld.display_name, "fields": sorted(changes)},
            )

        return _field_detail(fld, _declared_key_marks(source))


def _format_business_keys(
    source_id: UUID,
    structure_id: UUID | None,
    keys: list[BusinessKey],
) -> list[dict[str, Any]]:
    """批量组装 ``BusinessKeyDetail`` 列表，避免逐条 N+1 查询。"""
    if not keys:
        return []
    key_ids = [k.id for k in keys]
    bk_fields: dict[UUID, list[BusinessKeyField]] = {}
    for bkf in (
        BusinessKeyField.objects.filter(business_key_id__in=key_ids)
        .select_related("field", "target_field")
        .order_by("position")
    ):
        bk_fields.setdefault(bkf.business_key_id, []).append(bkf)

    confs: dict[UUID, BusinessKeyConfirmation] = {}
    if structure_id is not None:
        for c in BusinessKeyConfirmation.objects.filter(
            structure_id=structure_id, business_key_id__in=key_ids
        ):
            confs[c.business_key_id] = c

    decider_ids = {c.decided_id for c in confs.values() if c.decided_id is not None}
    decider_names = (
        dict(UserAccount.objects.filter(id__in=decider_ids).values_list("id", "display_name"))
        if decider_ids
        else {}
    )

    pending_ids = [k.id for k in keys if k.id not in confs]
    notes = pending_notes(source_id, pending_ids) if pending_ids else {}

    out: list[dict[str, Any]] = []
    for k in keys:
        ref = encode_id("business_key", k.id)
        cols = bk_fields.get(k.id, [])
        conf = confs.get(k.id)
        any_missing = any(
            c.field.is_missing or (c.target_field is not None and c.target_field.is_missing)
            for c in cols
        )
        if conf is not None:
            status = conf.status
            basis = conf.basis
            raw_ev = conf.evidence or {}
            doubts: list[str] = []
            decided_by = decider_names.get(conf.decided_id) if conf.decided_id else None
            decided_at = conf.decided_at
        else:
            status = "pending"
            basis = None
            note = notes.get(ref) or {}
            raw_ev = note.get("evidence") or {}
            raw_doubts = list(
                note.get("doubts") or ([] if k.origin != "inferred" else ["INFERRED"])
            )
            if any_missing and "COLUMN_CHANGED" not in raw_doubts:
                raw_doubts.append("COLUMN_CHANGED")
            doubts = [d for d in dict.fromkeys(raw_doubts) if d in _VALID_BK_DOUBTS]
            decided_by = None
            decided_at = None

        out.append(
            {
                "id": ref,
                "table_id": encode_id("table", k.table_id),
                "kind": k.kind,
                "target_table_id": encode_id("table", k.target_table_id)
                if k.target_table_id
                else None,
                "columns": [
                    {
                        "field_id": encode_id("field", c.field_id),
                        "target_field_id": encode_id("field", c.target_field_id)
                        if c.target_field_id
                        else None,
                    }
                    for c in cols
                ],
                "origin": k.origin,
                "status": status,
                "basis": basis,
                "doubts": doubts,
                "evidence": {
                    "rows": raw_ev.get("rows"),
                    "unique": raw_ev.get("unique"),
                    "empty_rows": raw_ev.get("empty_rows"),
                    "matched_rows": raw_ev.get("matched_rows"),
                },
                "decided_by": decided_by,
                "decided_at": decided_at,
            }
        )
    return out


def list_business_keys(
    table_id: UUID,
    *,
    scope: Literal["platform", "personal"],
    owner_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """列出单张表的全部业务标识及当前结构上的结论与疑点。"""
    table = CatalogTable.objects.filter(id=table_id).select_related("source").first()
    if table is None:
        raise Problem("NOT_FOUND")
    source = _check_source_scope(table.source, scope=scope, owner_id=owner_id)
    keys = list(BusinessKey.objects.filter(table_id=table_id).order_by("created_at", "id"))
    return _format_business_keys(source.id, source.current_structure_id, keys)


def get_business_key_detail(
    key_id: UUID,
    *,
    source_id: UUID,
    structure_id: UUID | None,
) -> dict[str, Any]:
    """按编号组装单条 ``BusinessKeyDetail``。"""
    bk = BusinessKey.objects.filter(id=key_id, table__source_id=source_id).first()
    if bk is None:
        raise Problem("NOT_FOUND")
    return _format_business_keys(source_id, structure_id, [bk])[0]


def _clean_relation_evidence(raw: dict[str, Any] | None) -> dict[str, Any]:
    """剥离内部疑点字段，只保留符合 ``RelationEvidence`` 契约的 5 个计数字段。"""
    ev = raw or {}
    return {
        "types_match": bool(ev.get("types_match", True)),
        "target_unique": ev.get("target_unique"),
        "from_rows": ev.get("from_rows"),
        "matched_rows": ev.get("matched_rows"),
        "null_keys": ev.get("null_keys"),
    }


def _relation_doubts(
    rel: Relation,
    pairs: list[RelationKeyPair],
    *,
    status: str,
) -> list[str]:
    """读取或推导一条关系在当前结构上的疑点清单。"""
    if status in ("confirmed", "rejected"):
        return []
    ev = rel.evidence or {}
    any_missing = any(p.from_field.is_missing or p.to_field.is_missing for p in pairs)
    if "doubts" in ev and isinstance(ev["doubts"], list):
        raw = list(ev["doubts"])
        if any_missing and "COLUMN_CHANGED" not in raw:
            raw.append("COLUMN_CHANGED")
        return [d for d in dict.fromkeys(raw) if d in _VALID_REL_DOUBTS]

    types_match = bool(ev.get("types_match", True))
    has_counts = ev.get("from_rows") is not None and ev.get("matched_rows") is not None
    if has_counts:
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class _Stat:
            from_rows: int
            matched_rows: int
            null_keys: int
            target_unique: bool

        stat = _Stat(
            from_rows=int(ev["from_rows"]),
            matched_rows=int(ev["matched_rows"]),
            null_keys=int(ev.get("null_keys") or 0),
            target_unique=bool(ev.get("target_unique", True)),
        )
    else:
        stat = None
    return compute_relation_doubts(
        origin=rel.origin,
        types_match=types_match,
        stat=stat,
        sampled=has_counts,
        enforced=(rel.origin == "declared"),
        column_changed=any_missing,
        target_unique_override=ev.get("target_unique"),
    )


def _format_relations(
    source_id: UUID,
    structure_id: UUID | None,
    relations: list[Relation],
) -> list[dict[str, Any]]:
    """批量组装 ``RelationDetail`` 列表。"""
    if not relations:
        return []
    rel_ids = [r.id for r in relations]
    pairs_by_rel: dict[UUID, list[RelationKeyPair]] = {}
    for p in (
        RelationKeyPair.objects.filter(relation_id__in=rel_ids)
        .select_related("from_field", "to_field")
        .order_by("position")
    ):
        pairs_by_rel.setdefault(p.relation_id, []).append(p)

    confs: dict[UUID, RelationConfirmation] = {}
    if structure_id is not None:
        for c in RelationConfirmation.objects.filter(
            structure_id=structure_id, relation_id__in=rel_ids
        ):
            confs[c.relation_id] = c

    decider_ids = {c.decided_id for c in confs.values() if c.decided_id is not None}
    decider_names = (
        dict(UserAccount.objects.filter(id__in=decider_ids).values_list("id", "display_name"))
        if decider_ids
        else {}
    )

    out: list[dict[str, Any]] = []
    for r in relations:
        pairs = pairs_by_rel.get(r.id, [])
        conf = confs.get(r.id)
        if conf is not None:
            status = conf.status
            basis = conf.basis
            ev = _clean_relation_evidence(conf.evidence or r.evidence)
            note = conf.note
            decided_by = decider_names.get(conf.decided_id) if conf.decided_id else None
            decided_at = conf.decided_at
        else:
            status = "pending"
            basis = None
            ev = _clean_relation_evidence(r.evidence)
            note = None
            decided_by = None
            decided_at = None

        out.append(
            {
                "id": encode_id("relation", r.id),
                "from_table": encode_id("table", r.from_table_id),
                "to_table": encode_id("table", r.to_table_id),
                "cardinality": r.cardinality,
                "origin": r.origin,
                "keys": [
                    {
                        "from_field": encode_id("field", p.from_field_id),
                        "to_field": encode_id("field", p.to_field_id),
                    }
                    for p in pairs
                ],
                "status": status,
                "basis": basis,
                "doubts": _relation_doubts(r, pairs, status=status),
                "evidence": ev,
                "replaces_id": encode_id("relation", r.replaces_id) if r.replaces_id else None,
                "note": note,
                "decided_by": decided_by,
                "decided_at": decided_at,
            }
        )
    return out


def list_relations(
    source_id: UUID,
    *,
    scope: Literal["platform", "personal"],
    owner_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """列出来源的全部关系（含候选、暂不确认与已拒绝）。"""
    source = _check_source_scope(
        DataSource.objects.filter(id=source_id).first(), scope=scope, owner_id=owner_id
    )
    rels = list(Relation.objects.filter(source_id=source_id).order_by("created_at", "id"))
    return _format_relations(source.id, source.current_structure_id, rels)


def get_relation_detail(
    relation_id: UUID,
    *,
    source_id: UUID,
    structure_id: UUID | None,
) -> dict[str, Any]:
    """按编号组装单条 ``RelationDetail``。"""
    rel = Relation.objects.filter(id=relation_id, source_id=source_id).first()
    if rel is None:
        raise Problem("NOT_FOUND")
    return _format_relations(source_id, structure_id, [rel])[0]


def _req_table(
    tid: UUID | None, name: str | None, physical: str | None, *, is_csv: bool
) -> dict[str, Any] | None:
    if tid is None:
        return None
    return {
        "id": encode_id("table", tid),
        "name": name or "",
        "physical_name": None if is_csv else physical,
    }


def list_admin_requests(
    viewer_id: UUID,
    *,
    status: Literal["open", "deferred", "resolved", "rejected", "withdrawn"] = "open",
    cursor: str | None = None,
    limit: int = limits.PAGE_DEFAULT,
) -> tuple[list[dict[str, Any]], str | None]:
    """列出平台来源的管理员待办（早的在前），不含个人文件、提问人与业务对话内容。"""
    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "admin_requests", "user": viewer_id, "status": status}
    after_ts: datetime | None = None
    after_id: UUID | None = None
    if cursor:
        raw_pos = decode_cursor(cursor, bind=bind)
        after_ts = datetime.fromisoformat(raw_pos[0])
        after_id = UUID(raw_pos[1])

    found = rows(
        _ADMIN_REQUESTS_SQL,
        {
            "status": status,
            "after_ts": after_ts,
            "after_id": after_id,
            "limit": limit + 1,
        },
    )
    items: list[dict[str, Any]] = []
    for r in found[:limit]:
        is_csv = r["source_kind"] == "csv"
        items.append(
            {
                "id": encode_id("admin_request", r["id"]),
                "ticket_no": int(r["ticket_no"]),
                "kind": r["kind"],
                "source": {
                    "id": encode_id("source", r["source_id"]),
                    "name": r["source_name"],
                },
                "table": _req_table(
                    r["table_id"], r["table_name"], r["table_physical"], is_csv=is_csv
                ),
                "from_table": _req_table(
                    r["from_table_id"],
                    r["from_table_name"],
                    r["from_table_physical"],
                    is_csv=is_csv,
                ),
                "to_table": _req_table(
                    r["to_table_id"], r["to_table_name"], r["to_table_physical"], is_csv=is_csv
                ),
                "reason": r["reason"],
                "status": r["status"],
                "relation_id": encode_id("relation", r["relation_id"])
                if r["relation_id"]
                else None,
                "created_at": r["created_at"],
                "handled_at": r["handled_at"],
            }
        )
    more = len(found) > limit
    next_cursor = (
        encode_cursor(
            [found[limit - 1]["created_at"].isoformat(), str(found[limit - 1]["id"])],
            bind=bind,
        )
        if more
        else None
    )
    return items, next_cursor
