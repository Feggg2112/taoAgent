"""AI 视图：允许 AI 使用的表和字段，以及它们之间的关系。只有它能被 agent 导入。

为满足导入隔离规则（Contract 2 与 Contract 6），本模块绝不导入 ``tao.catalog.models``、
``tao.catalog.resolve``、其余目录视图或 ``tao.sources``，而是直接通过 ``tao.common.db.rows``
执行带严格白名单过滤（``is_open = true AND ai_visible = true``）的只读 SQL。
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from tao.common.db import rows
from tao.common.errors import Problem
from tao.common.ids import encode_id

#: 注释提及未授权名称时给管理员预览的统一说明，绝不带出未授权词本身
HELD_BACK_COMMENT_REASON = "注释里提到了未授权的内容，注释不会发送"
_ASCII_IDENT_RE = re.compile(r"^[a-z0-9_]+$")
_SCHEMA_KINDS = frozenset({"postgresql", "sqlserver"})


@dataclass(frozen=True, slots=True)
class AiField:
    """允许 AI 使用的一列，仅含名称、类型、单位/时间语义与经过脱敏检查的注释。"""

    id: str
    name: str
    physical_name: str
    data_type: str
    comment: str | None
    time_basis: str | None
    unit_code: str | None
    unit_exponent: int | None


@dataclass(frozen=True, slots=True)
class AiTable:
    """允许 AI 使用的一张表。CSV 没有物理表名，``physical_name`` 为空。"""

    id: str
    name: str
    physical_schema: str | None
    physical_name: str | None
    row_meaning: str | None
    comment: str | None
    fields: tuple[AiField, ...]
    grain: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AiRelationPair:
    """AI 视图里的一对关联键。键列名称仅在该列也允许 AI 使用时附上。"""

    from_field: str
    to_field: str
    from_name: str | None
    to_name: str | None


@dataclass(frozen=True, slots=True)
class AiRelation:
    """两端表均允许 AI 使用的关系。业务助手只看已确认，数据源助手可看候选。"""

    id: str
    from_table: str
    to_table: str
    cardinality: str
    origin: str
    status: str
    pairs: tuple[AiRelationPair, ...]


@dataclass(frozen=True, slots=True)
class HeldBackItem:
    """经过外发检查后被扣下的注释项，不泄露未授权词。"""

    table: str
    field: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class AiCatalog:
    """模型可见的白名单目录快照，不含来源名、主机、文件名或未开放项数量。"""

    source_id: UUID
    source_ref: str
    kind: str
    structure_id: UUID
    ai_scope_epoch: int
    grant_epoch: int
    model_data_level: str
    tables: tuple[AiTable, ...]
    relations: tuple[AiRelation, ...]
    held_back: tuple[HeldBackItem, ...]


def _normalize_terms(terms: Iterable[str | None]) -> frozenset[str]:
    """清理词表，去掉空白与单字噪声，统一转小写用于大小写无关匹配。"""
    cleaned: set[str] = set()
    for raw in terms:
        if not raw:
            continue
        term = raw.strip().lower()
        if len(term) >= 2:
            cleaned.add(term)
    return frozenset(cleaned)


def check_comment_disclosure(
    comment: str | None,
    unauthorized_terms: Iterable[str],
    authorized_terms: Iterable[str] = (),
) -> bool:
    """检查一条注释是否可以发给模型。

    未授权词表会先剔除已授权词表中的同名项（例如多个表共用的 ``id``），再检查注释是否提及：
    纯 ASCII 标识按标识符边界匹配，含非 ASCII（如中文列名）按子串匹配。

    Returns:
        ``True`` 表示安全可发送；``False`` 表示命中未授权名称，整条注释必须扣下。
    """
    if not comment or not comment.strip():
        return True
    blocked = _normalize_terms(unauthorized_terms) - _normalize_terms(authorized_terms)
    if not blocked:
        return True
    haystack = comment.lower()
    for term in blocked:
        if _ASCII_IDENT_RE.fullmatch(term):
            if re.search(rf"(?<![a-z0-9_]){re.escape(term)}(?![a-z0-9_])", haystack):
                return False
        elif term in haystack:
            return False
    return True


def _load_source_vocabulary(
    source_id: UUID,
    *,
    kind: str,
    ai_table_ids: set[UUID],
    ai_field_ids: set[UUID],
) -> tuple[frozenset[str], frozenset[str]]:
    """把来源内非缺失的表名、字段名拆分为（未授权词表，已授权词表）。

    此函数仅在服务端内部用于拦截泄密注释，返回结果绝不直接输出给模型。
    """
    table_rows = rows(
        "SELECT id, physical_name, display_name FROM catalog_table"
        " WHERE source_id = %s AND NOT is_missing",
        [source_id],
    )
    field_rows = rows(
        "SELECT f.id, f.table_id, f.physical_name, f.display_name"
        " FROM catalog_field f"
        " JOIN catalog_table t ON t.id = f.table_id"
        " WHERE t.source_id = %s AND NOT t.is_missing AND NOT f.is_missing",
        [source_id],
    )
    authorized: set[str] = set()
    unauthorized: set[str] = set()
    for t in table_rows:
        bucket = authorized if t["id"] in ai_table_ids else unauthorized
        if kind != "csv":
            bucket.add(t["physical_name"])
        bucket.add(t["display_name"])
    for f in field_rows:
        is_allowed = f["table_id"] in ai_table_ids and f["id"] in ai_field_ids
        bucket = authorized if is_allowed else unauthorized
        bucket.add(f["physical_name"])
        bucket.add(f["display_name"])
    return _normalize_terms(unauthorized) - _normalize_terms(authorized), _normalize_terms(
        authorized
    )


def unauthorized_terms_for(
    source_id: UUID,
    *,
    ai_table_ids: set[UUID] | None = None,
    ai_field_ids: set[UUID] | None = None,
) -> frozenset[str]:
    """返回来源的未授权表名与字段名集合，供模型出口第二道防线核查使用。

    若未传入 ``ai_table_ids`` / ``ai_field_ids``，则按平台库当前 ``is_open AND ai_visible`` 计算。
    """
    src = rows(
        "SELECT kind FROM data_source WHERE id = %s AND deleted_at IS NULL",
        [source_id],
    )
    if not src:
        raise Problem("NOT_FOUND")
    if ai_table_ids is None:
        ai_table_ids = {
            r["id"]
            for r in rows(
                "SELECT id FROM catalog_table"
                " WHERE source_id = %s AND is_open = true AND ai_visible = true AND NOT is_missing",
                [source_id],
            )
        }
    if ai_field_ids is None:
        ai_field_ids = {
            r["id"]
            for r in rows(
                "SELECT f.id FROM catalog_field f"
                " JOIN catalog_table t ON t.id = f.table_id"
                " WHERE t.source_id = %s AND t.is_open = true AND t.ai_visible = true"
                "   AND NOT t.is_missing AND f.is_open = true AND f.ai_visible = true"
                "   AND NOT f.is_missing",
                [source_id],
            )
        }
    blocked, _ = _load_source_vocabulary(
        source_id, kind=src[0]["kind"], ai_table_ids=ai_table_ids, ai_field_ids=ai_field_ids
    )
    return blocked


def preview_disclosure(
    source_id: UUID,
    *,
    ai_table_ids: set[UUID],
    ai_field_ids: set[UUID],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """预览一组拟生效的 AI 开关将会发送给模型的内容及被扣下的注释。

    与 ``load_ai_catalog`` 使用同一套注释检查逻辑，确保预览结果与实际外发完全一致。
    """
    src = rows(
        "SELECT kind FROM data_source WHERE id = %s AND deleted_at IS NULL",
        [source_id],
    )
    if not src:
        raise Problem("NOT_FOUND")
    kind = src[0]["kind"]
    if not ai_table_ids:
        return [], []
    blocked, authorized = _load_source_vocabulary(
        source_id, kind=kind, ai_table_ids=ai_table_ids, ai_field_ids=ai_field_ids
    )
    table_rows = rows(
        "SELECT id, physical_name, display_name, comment, row_meaning"
        " FROM catalog_table"
        " WHERE source_id = %s AND id = ANY(%s) AND NOT is_missing"
        " ORDER BY physical_schema, physical_name, id",
        [source_id, list(ai_table_ids)],
    )
    field_rows = (
        rows(
            "SELECT id, table_id, physical_name, display_name, data_type, comment"
            " FROM catalog_field"
            " WHERE table_id = ANY(%s) AND id = ANY(%s) AND NOT is_missing"
            " ORDER BY position, id",
            [list(ai_table_ids), list(ai_field_ids)],
        )
        if ai_field_ids
        else []
    )
    by_table: dict[UUID, list[dict[str, Any]]] = {}
    for f in field_rows:
        by_table.setdefault(f["table_id"], []).append(f)

    will_send: list[dict[str, Any]] = []
    held_back: list[dict[str, Any]] = []
    for t in table_rows:
        t_name = t["display_name"]
        table_leaked = not check_comment_disclosure(
            t["comment"], blocked, authorized
        ) or not check_comment_disclosure(t["row_meaning"], blocked, authorized)
        if table_leaked:
            held_back.append({"table": t_name, "field": None, "reason": HELD_BACK_COMMENT_REASON})
        disclosed_fields: list[dict[str, Any]] = []
        for f in by_table.get(t["id"], ()):
            comment = f["comment"]
            if not check_comment_disclosure(comment, blocked, authorized):
                comment = None
                held_back.append(
                    {
                        "table": t_name,
                        "field": f["display_name"],
                        "reason": HELD_BACK_COMMENT_REASON,
                    }
                )
            disclosed_fields.append(
                {
                    "name": f["display_name"],
                    "physical_name": f["physical_name"],
                    "type": f["data_type"],
                    "comment": comment,
                }
            )
        will_send.append(
            {
                "table": t_name,
                "physical_name": None if kind == "csv" else t["physical_name"],
                "fields": disclosed_fields,
            }
        )
    return will_send, held_back


def load_ai_catalog(
    source_id: UUID,
    *,
    user_id: UUID | None = None,
    include_pending_relations: bool = False,
) -> AiCatalog:
    """按白名单读取允许发给模型的目录视图。

    Args:
        source_id: 目标数据源。
        user_id: 若传入则同时核对当前用户的来源授权（个人文件核对所有者，平台来源核对有效授权），
            无权与不存在同样返回 404。
        include_pending_relations: ``False`` 为业务助手视图（仅已确认且键列已开放的关系）；
            ``True`` 为数据源助手视图（包含待确认与暂不确认的候选关系）。

    Raises:
        Problem: 来源不存在、无权访问或尚无可用结构时抛出 ``NOT_FOUND`` / ``STRUCTURE_CHANGED``。
    """
    src_rows = rows(
        "SELECT id, kind, scope, owner_id, current_structure_id,"
        "       ai_scope_epoch, grant_epoch, model_data_level"
        " FROM data_source"
        " WHERE id = %s AND deleted_at IS NULL",
        [source_id],
    )
    if not src_rows:
        raise Problem("NOT_FOUND")
    src = src_rows[0]
    if user_id is not None:
        if src["scope"] == "personal":
            if src["owner_id"] != user_id:
                raise Problem("NOT_FOUND")
        else:
            granted = rows(
                "SELECT 1 AS ok FROM source_grant"
                " WHERE source_id = %s AND user_id = %s AND revoked_at IS NULL",
                [source_id, user_id],
            )
            if not granted:
                raise Problem("NOT_FOUND")

    structure_id = src["current_structure_id"]
    if structure_id is None:
        raise Problem("STRUCTURE_CHANGED", "数据源还没有可用结构")

    kind = src["kind"]
    # 严格白名单查询：只读 is_open = true AND ai_visible = true AND NOT is_missing
    table_rows = rows(
        "SELECT id, physical_schema, physical_name, display_name, row_meaning, comment"
        " FROM catalog_table"
        " WHERE source_id = %s AND is_open = true AND ai_visible = true AND NOT is_missing"
        " ORDER BY physical_schema, physical_name, id",
        [source_id],
    )
    ai_table_ids = {t["id"] for t in table_rows}
    field_rows = (
        rows(
            "SELECT f.id, f.table_id, f.physical_name, f.display_name, f.data_type,"
            "       f.comment, f.time_basis, f.unit_code, f.unit_exponent"
            " FROM catalog_field f"
            " JOIN catalog_table t ON t.id = f.table_id"
            " WHERE t.source_id = %s"
            "   AND t.is_open = true AND t.ai_visible = true AND NOT t.is_missing"
            "   AND f.is_open = true AND f.ai_visible = true AND NOT f.is_missing"
            " ORDER BY f.position, f.id",
            [source_id],
        )
        if ai_table_ids
        else []
    )
    ai_field_ids = {f["id"] for f in field_rows}

    blocked, authorized = (
        _load_source_vocabulary(
            source_id, kind=kind, ai_table_ids=ai_table_ids, ai_field_ids=ai_field_ids
        )
        if ai_table_ids
        else (frozenset(), frozenset())
    )

    fields_by_table: dict[UUID, list[AiField]] = {}
    ai_field_names: dict[UUID, str] = {}
    held_back: list[HeldBackItem] = []

    table_display_map = {t["id"]: t["display_name"] for t in table_rows}
    for f in field_rows:
        t_name = table_display_map[f["table_id"]]
        comment = f["comment"]
        if not check_comment_disclosure(comment, blocked, authorized):
            comment = None
            held_back.append(HeldBackItem(t_name, f["display_name"], HELD_BACK_COMMENT_REASON))
        ai_field_names[f["id"]] = f["physical_name"]
        fields_by_table.setdefault(f["table_id"], []).append(
            AiField(
                id=encode_id("field", f["id"]),
                name=f["display_name"],
                physical_name=f["physical_name"],
                data_type=f["data_type"],
                comment=comment,
                time_basis=f["time_basis"],
                unit_code=f["unit_code"],
                unit_exponent=f["unit_exponent"],
            )
        )

    # 只取当前结构已确认的整组标识，复合键中有任何不可见列就不返回粒度。
    grains = {}
    if ai_table_ids:
        for key in rows(
            "SELECT k.table_id, array_agg(f.field_id ORDER BY f.position) AS ids"
            " FROM business_key k JOIN business_key_field f ON f.business_key_id = k.id"
            " JOIN business_key_confirmation c ON c.business_key_id = k.id"
            " WHERE k.table_id = ANY(%s) AND k.kind = 'identity'"
            " AND c.structure_id = %s AND c.status = 'confirmed'"
            " GROUP BY k.id, k.table_id ORDER BY k.created_at, k.id",
            [list(ai_table_ids), structure_id],
        ):
            grains.setdefault(key["table_id"], tuple(encode_id("field", x) for x in key["ids"]))

    tables: list[AiTable] = []
    for t in table_rows:
        t_name = t["display_name"]
        comment = t["comment"]
        row_meaning = t["row_meaning"]
        leaked = False
        if not check_comment_disclosure(comment, blocked, authorized):
            comment = None
            leaked = True
        if not check_comment_disclosure(row_meaning, blocked, authorized):
            row_meaning = None
            leaked = True
        if leaked:
            held_back.append(HeldBackItem(t_name, None, HELD_BACK_COMMENT_REASON))
        visible = tuple(fields_by_table.get(t["id"], ()))
        grain = grains.get(t["id"], ())
        tables.append(
            AiTable(
                id=encode_id("table", t["id"]),
                name=t_name,
                physical_schema=(t["physical_schema"] or None) if kind in _SCHEMA_KINDS else None,
                physical_name=None if kind == "csv" else t["physical_name"],
                row_meaning=row_meaning,
                comment=comment,
                fields=visible,
                grain=grain if set(grain) <= {f.id for f in visible} else (),
            )
        )

    relations = _load_ai_relations(
        source_id=source_id,
        structure_id=structure_id,
        ai_table_ids=ai_table_ids,
        ai_field_names=ai_field_names,
        include_pending=include_pending_relations,
    )
    return AiCatalog(
        source_id=src["id"],
        source_ref=encode_id("source", src["id"]),
        kind=kind,
        structure_id=structure_id,
        ai_scope_epoch=src["ai_scope_epoch"],
        grant_epoch=src["grant_epoch"],
        model_data_level=src["model_data_level"],
        tables=tuple(tables),
        relations=relations,
        held_back=tuple(held_back),
    )


def _load_ai_relations(
    *,
    source_id: UUID,
    structure_id: UUID,
    ai_table_ids: set[UUID],
    ai_field_names: dict[UUID, str],
    include_pending: bool,
) -> tuple[AiRelation, ...]:
    """读取两端表均允许 AI 使用的关系，未授权键列只给编号不泄露列名。"""
    if not ai_table_ids:
        return ()
    status_filter = (
        "coalesce(c.status, 'pending') <> 'rejected'"
        if include_pending
        else "c.status = 'confirmed'"
    )
    rel_rows = rows(
        f"SELECT r.id, r.from_table_id, r.to_table_id, r.cardinality, r.origin,"
        f"       coalesce(c.status, 'pending') AS status"
        f" FROM relation r"
        f" LEFT JOIN relation_confirmation c"
        f"   ON c.relation_id = r.id AND c.structure_id = %s"
        f" WHERE r.source_id = %s"
        f"   AND r.from_table_id = ANY(%s)"
        f"   AND r.to_table_id = ANY(%s)"
        f"   AND {status_filter}"
        f" ORDER BY r.created_at, r.id",
        [structure_id, source_id, list(ai_table_ids), list(ai_table_ids)],
    )
    if not rel_rows:
        return ()
    rel_ids = [r["id"] for r in rel_rows]
    pair_rows = rows(
        "SELECT p.relation_id, p.from_field_id, p.to_field_id,"
        "       ff.is_open AS from_open, ff.is_missing AS from_missing,"
        "       tf.is_open AS to_open, tf.is_missing AS to_missing"
        " FROM relation_key_pair p"
        " JOIN catalog_field ff ON ff.id = p.from_field_id"
        " JOIN catalog_field tf ON tf.id = p.to_field_id"
        " WHERE p.relation_id = ANY(%s)"
        " ORDER BY p.relation_id, p.position",
        [rel_ids],
    )
    pairs_by_rel: dict[UUID, list[dict[str, Any]]] = {}
    for p in pair_rows:
        pairs_by_rel.setdefault(p["relation_id"], []).append(p)

    out: list[AiRelation] = []
    for r in rel_rows:
        raw_pairs = pairs_by_rel.get(r["id"], [])
        if not raw_pairs:
            continue
        if any(p["from_missing"] or p["to_missing"] for p in raw_pairs):
            continue
        # 业务助手只能用两端键列全部对业务开放的关系
        if not include_pending and any(not (p["from_open"] and p["to_open"]) for p in raw_pairs):
            continue
        ai_pairs = tuple(
            AiRelationPair(
                from_field=encode_id("field", p["from_field_id"]),
                to_field=encode_id("field", p["to_field_id"]),
                from_name=ai_field_names.get(p["from_field_id"]),
                to_name=ai_field_names.get(p["to_field_id"]),
            )
            for p in raw_pairs
        )
        out.append(
            AiRelation(
                id=encode_id("relation", r["id"]),
                from_table=encode_id("table", r["from_table_id"]),
                to_table=encode_id("table", r["to_table_id"]),
                cardinality=r["cardinality"],
                origin=r["origin"],
                status=r["status"],
                pairs=ai_pairs,
            )
        )
    return tuple(out)
