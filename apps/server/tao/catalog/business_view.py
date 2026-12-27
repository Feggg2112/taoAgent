"""业务视图：已开放的表和字段，已确认且键列都开放的关系。不提示隐藏了多少。

管理员调用业务视图时同样按本人授权检查，不因管理员角色放宽。
"""

from typing import Any
from uuid import UUID

from tao.accounts.service import CurrentUser
from tao.catalog.resolve import has_grant, load, snapshot_of
from tao.catalog.snapshot import declared_marks
from tao.common import limits
from tao.common.db import rows
from tao.common.errors import Problem
from tao.common.ids import encode_id
from tao.common.pagination import decode_cursor, encode_cursor
from tao.sources.models import DataSource, SourceFileVersion

_SCHEMA_KINDS = frozenset({"postgresql", "sqlserver"})

# 平台来源只看本人有效授权且状态为 active / maintenance；个人来源只看本人且已就绪的来源
_LIST_SOURCES_SQL = """
SELECT d.id, d.name, d.kind, d.scope, d.status,
  EXISTS (
    SELECT 1
    FROM catalog_table t
    JOIN catalog_field f ON f.table_id = t.id
    WHERE t.source_id = d.id
      AND t.is_open = true AND t.ai_visible = true AND NOT t.is_missing
      AND f.is_open = true AND f.ai_visible = true AND NOT f.is_missing
  ) AS ai_enabled
FROM data_source d
WHERE d.deleted_at IS NULL
  AND d.status IN ('active', 'maintenance')
  AND d.current_structure_id IS NOT NULL
  AND (
    (d.scope = 'personal' AND d.owner_id = %(user_id)s)
    OR (d.scope = 'platform' AND EXISTS (
      SELECT 1 FROM source_grant g
      WHERE g.source_id = d.id AND g.user_id = %(user_id)s AND g.revoked_at IS NULL
    ))
  )
  AND (%(before)s::uuid IS NULL OR d.id < %(before)s)
ORDER BY d.id DESC
LIMIT %(limit)s
"""


def list_sources(
    user: CurrentUser,
    *,
    cursor: str | None = None,
    limit: int = limits.PAGE_DEFAULT,
) -> tuple[list[dict[str, Any]], str | None]:
    """返回该用户已授权的平台来源（仅 ``active``/``maintenance``）与本人已就绪的个人文件。

    管理员同样只按本人授权列出，不含未授权的平台来源和配置中的来源。
    """
    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "catalog_sources", "user": user.id}
    before = UUID(decode_cursor(cursor, bind=bind)) if cursor else None
    found = rows(
        _LIST_SOURCES_SQL,
        {"user_id": user.id, "before": before, "limit": limit + 1},
    )
    items = [
        {
            "id": encode_id("source", r["id"]),
            "name": r["name"],
            "kind": r["kind"],
            "scope": r["scope"],
            "status": r["status"],
            "ai_enabled": bool(r["ai_enabled"]),
        }
        for r in found[:limit]
    ]
    more = len(found) > limit
    next_cursor = encode_cursor(str(found[limit - 1]["id"]), bind=bind) if more else None
    return items, next_cursor


def _matches(needle: str, *texts: str | None) -> bool:
    """不区分大小写子串匹配。"""
    return any(t is not None and needle in t.lower() for t in texts)


def get_catalog(
    user: CurrentUser,
    source_id: UUID,
    *,
    q: str | None = None,
) -> dict[str, Any]:
    """读取权限内的表、字段与已确认关系，不含任何未开放项与业务数据。

    未授权、不存在、或尚在配置中（``draft``）的来源统一返回 404，不透露区别。
    """
    source = DataSource.objects.filter(id=source_id, deleted_at__isnull=True).first()
    if (
        source is None
        or source.status not in ("active", "maintenance")
        or source.current_structure_id is None
        or not has_grant(source_id, user.id)
    ):
        raise Problem("NOT_FOUND")

    catalog = load(source_id, source.current_structure_id)
    snap = snapshot_of(catalog.structure_id)
    marks = {} if catalog.is_file else declared_marks(snap)

    file_version_no: int | None = None
    if catalog.is_file and source.current_file_version_id is not None:
        file_version_no = (
            SourceFileVersion.objects.filter(id=source.current_file_version_id)
            .values_list("version_no", flat=True)
            .first()
        )

    # 先按开放开关做全量白名单过滤，再进行搜索，绝不匹配未开放项
    open_tables = [t for t in catalog.tables.values() if t.is_open]
    open_table_ids = {t.id for t in open_tables}
    needle = (q or "").replace("\0", "").strip().lower() or None

    visible_tables: list[dict[str, Any]] = []
    visible_table_ids: set[str] = set()
    visible_field_ids: set[str] = set()

    for table in sorted(open_tables, key=lambda x: (x.physical_schema, x.physical_name, x.id)):
        open_fields = sorted(
            (f for f in table.fields.values() if f.is_open),
            key=lambda x: (x.position, x.id),
        )
        phys_name = None if catalog.kind == "csv" else table.physical_name
        if needle is not None:
            table_hit = _matches(
                needle, table.display_name, phys_name, table.comment, table.row_meaning
            )
            if table_hit:
                matched_fields = open_fields
            else:
                matched_fields = [
                    f
                    for f in open_fields
                    if _matches(needle, f.display_name, f.physical_name, f.comment)
                ]
                if not matched_fields:
                    continue
        else:
            matched_fields = open_fields

        field_views: list[dict[str, Any]] = []
        for f in matched_fields:
            key_mark: str | None = None
            if not catalog.is_file:
                mark = marks.get(f.id)
                if mark is not None:
                    kind_mark, target_table_id = mark
                    if kind_mark == "primary":
                        key_mark = "primary"
                    elif kind_mark == "foreign" and target_table_id in open_table_ids:
                        key_mark = "foreign"
            field_views.append(
                {
                    "id": f.id,
                    "name": f.display_name,
                    "physical_name": f.physical_name,
                    "type": f.data_type,
                    "key": key_mark,
                    "comment": f.comment,
                    "ai_visible": bool(table.ai_visible and f.ai_visible),
                }
            )
            visible_field_ids.add(f.id)

        visible_table_ids.add(table.id)
        visible_tables.append(
            {
                "id": table.id,
                "name": table.display_name,
                "physical_schema": (table.physical_schema or None)
                if catalog.kind in _SCHEMA_KINDS
                else None,
                "physical_name": phys_name,
                "row_meaning": table.row_meaning,
                "allow_detail": table.allow_detail,
                "ai_visible": table.ai_visible,
                "ready": catalog.identity(table.id) is not None,
                "fields": field_views,
            }
        )

    visible_relations: list[dict[str, Any]] = []
    for rel in catalog.relations.values():
        if rel.decision != "confirmed":
            continue
        if rel.from_table not in visible_table_ids or rel.to_table not in visible_table_ids:
            continue
        if any(ff not in visible_field_ids or tf not in visible_field_ids for ff, tf in rel.pairs):
            continue
        visible_relations.append(
            {
                "id": rel.id,
                "from_table": rel.from_table,
                "to_table": rel.to_table,
                "cardinality": rel.cardinality,
                "origin": rel.origin,
                "keys": [{"from_field": ff, "to_field": tf} for ff, tf in rel.pairs],
            }
        )

    return {
        "source": {
            "id": catalog.source_ref,
            "name": catalog.name,
            "kind": catalog.kind,
            "structure_no": catalog.structure_no,
            "file_version_no": file_version_no,
        },
        "tables": visible_tables,
        "relations": visible_relations,
    }
