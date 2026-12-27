"""业务标识和关系的结论：补录、验证、确认、暂不确认、拒绝，按结构版本各存一份。

平台来源只允许管理员操作；个人文件只允许当前所有者操作（且不提供暂不确认）。
每次确认、暂不确认或拒绝都会在同一事务内写审计、递增 ``grant_epoch`` 并触发 ``CatalogDecided``。
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from django.db import IntegrityError
from django.db.models import F
from django.db.models.functions import Now

from tao.accounts.service import CurrentUser, assert_active
from tao.audit import service as audit
from tao.catalog import admin_view
from tao.catalog.evidence import (
    KeyStat,
    MatchStat,
    key_doubts,
    key_evidence,
    match_doubts,
    pending_notes,
    reference_evidence,
    relation_evidence,
)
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
from tao.common.db import atomic, lock
from tao.common.errors import Problem
from tao.common.events import CatalogDecided, emit
from tao.common.ids import encode_id
from tao.sources.models import DataSource

Scope = Literal["platform", "personal"]


@dataclass(frozen=True, slots=True)
class BusinessKeyTarget:
    """补录业务标识前校验好的取数目标，供路由层在事务外调用 ``query`` 统计。"""

    source_id: UUID
    structure_id: UUID
    file_version_id: UUID | None
    table_ref: str
    field_refs: tuple[str, ...]
    pairs: tuple[tuple[str, str], ...] | None


@dataclass(frozen=True, slots=True)
class RelationTarget:
    """补录关系前校验好的取数目标，供路由层在事务外统计两侧唯一性与匹配率。"""

    source_id: UUID
    structure_id: UUID
    file_version_id: UUID | None
    from_table_ref: str
    to_table_ref: str
    from_field_refs: tuple[str, ...]
    to_field_refs: tuple[str, ...]
    pairs: tuple[tuple[str, str], ...]
    both_allow_sampling: bool


@dataclass(frozen=True, slots=True)
class ProbeTarget:
    """受限验证一条关系前校验好的取数目标。"""

    relation_id: UUID
    source_id: UUID
    structure_id: UUID
    file_version_id: UUID | None
    pairs: tuple[tuple[str, str], ...]
    types_match: bool


def _check_source(
    source: DataSource | None,
    *,
    scope: Scope,
    actor: CurrentUser,
) -> DataSource:
    """核对来源存在、未删除且符合当前作用域与归属。"""
    if source is None or source.deleted_at is not None:
        raise Problem("NOT_FOUND")
    if scope == "platform":
        if source.scope != "platform":
            raise Problem("NOT_FOUND")
    else:
        if source.scope != "personal" or source.owner_id != actor.id:
            raise Problem("NOT_FOUND")
    return source


def _require_structure(source: DataSource) -> UUID:
    """确认来源已有当前结构。"""
    if source.current_structure_id is None:
        raise Problem("STATE_CONFLICT", "数据源还没有可用结构")
    return source.current_structure_id


def _clean_evidence(raw: dict[str, Any] | None) -> dict[str, Any]:
    """移除内部 ``doubts`` 键，仅保留入库依据字段。"""
    return {k: v for k, v in (raw or {}).items() if k != "doubts"}


# ---------------------------------------------------------------- 业务标识
def prepare_business_key_target(
    actor: CurrentUser,
    table_id: UUID,
    *,
    scope: Scope,
    kind: Literal["identity", "reference"],
    target_table_id: UUID | None,
    columns: Sequence[tuple[UUID, UUID | None]],
) -> BusinessKeyTarget:
    """校验补录业务标识的参数与归属，返回事务外统计所需的目标描述。"""
    if not columns:
        raise Problem("VALIDATION_FAILED", "至少需要选择一列")
    if kind == "identity":
        if target_table_id is not None or any(tf is not None for _, tf in columns):
            raise Problem("VALIDATION_FAILED", "主业务标识不能指定目标表或目标列")
    else:
        if target_table_id is None or any(tf is None for _, tf in columns):
            raise Problem("VALIDATION_FAILED", "引用键必须指定目标表和每列对应的目标列")

    field_ids = [f for f, _ in columns]
    if len(set(field_ids)) != len(field_ids):
        raise Problem("VALIDATION_FAILED", "业务标识包含重复列")
    if kind == "reference":
        target_field_ids = [tf for _, tf in columns if tf is not None]
        if len(set(target_field_ids)) != len(target_field_ids):
            raise Problem("VALIDATION_FAILED", "引用键包含重复的目标列")

    table = CatalogTable.objects.filter(id=table_id).select_related("source").first()
    if table is None or table.is_missing:
        raise Problem("NOT_FOUND")
    source = _check_source(table.source, scope=scope, actor=actor)
    structure_id = _require_structure(source)

    found_fields = {
        f.id: f
        for f in CatalogField.objects.filter(table_id=table_id, id__in=field_ids, is_missing=False)
    }
    if len(found_fields) != len(field_ids):
        raise Problem("VALIDATION_FAILED", "包含不属于该表或已缺失的字段")

    pairs: tuple[tuple[str, str], ...] | None = None
    if kind == "reference" and target_table_id is not None:
        target_table = CatalogTable.objects.filter(
            id=target_table_id, source_id=source.id, is_missing=False
        ).first()
        if target_table is None:
            raise Problem("VALIDATION_FAILED", "目标表不存在或不属于同一来源")
        tf_ids = [tf for _, tf in columns if tf is not None]
        found_targets = {
            f.id: f
            for f in CatalogField.objects.filter(
                table_id=target_table_id, id__in=tf_ids, is_missing=False
            )
        }
        if len(found_targets) != len(tf_ids):
            raise Problem("VALIDATION_FAILED", "包含不属于目标表或已缺失的字段")
        pairs = tuple(
            (encode_id("field", f), encode_id("field", tf)) for f, tf in columns if tf is not None
        )

    return BusinessKeyTarget(
        source_id=source.id,
        structure_id=structure_id,
        file_version_id=source.current_file_version_id,
        table_ref=encode_id("table", table_id),
        field_refs=tuple(encode_id("field", f) for f in field_ids),
        pairs=pairs,
    )


def create_business_key(
    actor: CurrentUser,
    table_id: UUID,
    *,
    scope: Scope,
    kind: Literal["identity", "reference"],
    target_table_id: UUID | None,
    columns: Sequence[tuple[UUID, UUID | None]],
    stat: KeyStat | MatchStat | None = None,
) -> dict[str, Any]:
    """手动纠正或补录一条业务标识（登记后为待确认，附统计依据）。

    相同的列组合已经登记过时返回 409 ``STATE_CONFLICT``。
    """
    prepare_business_key_target(
        actor,
        table_id,
        scope=scope,
        kind=kind,
        target_table_id=target_table_id,
        columns=columns,
    )
    with atomic():
        assert_active(actor.id)
        table = CatalogTable.objects.filter(id=table_id).first()
        if table is None or table.is_missing:
            raise Problem("NOT_FOUND")
        source = _check_source(lock(DataSource, table.source_id), scope=scope, actor=actor)
        structure_id = _require_structure(source)

        # 查重：同一张表、同类、同目标表下相同的列集合不能重复登记
        wanted_set = set(columns)
        existing_keys = list(
            BusinessKey.objects.filter(
                table_id=table_id, kind=kind, target_table_id=target_table_id
            )
        )
        if existing_keys:
            by_key: dict[UUID, set[tuple[UUID, UUID | None]]] = {}
            for bkf in BusinessKeyField.objects.filter(
                business_key_id__in=[k.id for k in existing_keys]
            ):
                by_key.setdefault(bkf.business_key_id, set()).add(
                    (bkf.field_id, bkf.target_field_id)
                )
            if any(cols == wanted_set for cols in by_key.values()):
                raise Problem("STATE_CONFLICT", "相同的列组合已经登记过")

        bk = BusinessKey.objects.create(
            table_id=table_id,
            kind=kind,
            target_table_id=target_table_id,
            origin="manual",
        )
        for pos, (fid, tfid) in enumerate(columns, 1):
            BusinessKeyField.objects.create(
                business_key_id=bk.id,
                position=pos,
                field_id=fid,
                target_field_id=tfid,
            )

        if kind == "identity":
            ev = key_evidence(stat)  # type: ignore[arg-type]
            doubts = key_doubts(stat)  # type: ignore[arg-type]
        else:
            ev = reference_evidence(stat)  # type: ignore[arg-type]
            doubts = match_doubts(stat, reference=True)  # type: ignore[arg-type]

        bk_ref = encode_id("business_key", bk.id)
        audit.record(
            "business_key.create",
            target_kind="business_key",
            target_id=bk.id,
            actor_id=actor.id,
            source_id=source.id,
            detail={
                "name": table.display_name,
                "keys": {bk_ref: {"evidence": ev, "doubts": doubts}},
            },
        )
        return admin_view.get_business_key_detail(
            bk.id, source_id=source.id, structure_id=structure_id
        )


def decide_business_key(
    actor: CurrentUser,
    key_id: UUID,
    *,
    scope: Scope,
    decision: Literal["confirmed", "rejected"],
) -> dict[str, Any]:
    """确认或拒绝一条业务标识。已确认或已拒绝的再次提交返回 409。"""
    with atomic():
        assert_active(actor.id)
        bk = BusinessKey.objects.filter(id=key_id).select_related("table").first()
        if bk is None:
            raise Problem("NOT_FOUND")
        source = _check_source(lock(DataSource, bk.table.source_id), scope=scope, actor=actor)
        structure_id = _require_structure(source)

        if BusinessKeyConfirmation.objects.filter(
            business_key_id=bk.id, structure_id=structure_id
        ).exists():
            raise Problem("STATE_CONFLICT", "该业务标识已有结论")

        bk_ref = encode_id("business_key", bk.id)
        note = pending_notes(source.id, [bk.id]).get(bk_ref) or {}
        ev = note.get("evidence") or {
            "rows": None,
            "unique": None,
            "empty_rows": None,
            "matched_rows": None,
        }

        try:
            with atomic():
                BusinessKeyConfirmation.objects.create(
                    business_key_id=bk.id,
                    structure_id=structure_id,
                    table_id=bk.table_id,
                    kind=bk.kind,
                    target_table_id=bk.target_table_id,
                    status=decision,
                    basis="manual",
                    evidence=ev,
                    decided_id=actor.id,
                )
        except IntegrityError as exc:
            diag = getattr(exc.__cause__, "diag", None)
            if diag is not None and diag.constraint_name in (
                "business_key_confirmation_ix9",
                "business_key_confirmation_ix10",
                "business_key_confirmation_uq1",
            ):
                raise Problem(
                    "STATE_CONFLICT", "该表在当前结构上已有已确认的同类业务标识"
                ) from None
            raise

        DataSource.objects.filter(id=source.id).update(
            grant_epoch=F("grant_epoch") + 1, updated_at=Now()
        )
        audit.record(
            "business_key.confirm" if decision == "confirmed" else "business_key.reject",
            target_kind="business_key",
            target_id=bk.id,
            actor_id=actor.id,
            source_id=source.id,
            detail={"name": bk.table.display_name, "decision": decision},
        )
        emit(
            CatalogDecided(
                source_id=source.id,
                object_kind="business_key",
                object_id=bk.id,
                decision=decision,
                table_ids=(bk.table_id,),
                decided_by=actor.id,
            )
        )
        return admin_view.get_business_key_detail(
            bk.id, source_id=source.id, structure_id=structure_id
        )


# ---------------------------------------------------------------- 表关系
def prepare_relation_target(
    actor: CurrentUser,
    source_id: UUID,
    *,
    scope: Scope,
    from_table_id: UUID,
    to_table_id: UUID,
    pairs: Sequence[tuple[UUID, UUID]],
    replaces_id: UUID | None = None,
) -> RelationTarget:
    """校验补录关系的参数与归属，返回事务外统计所需的目标描述。"""
    if not pairs:
        raise Problem("VALIDATION_FAILED", "至少需要一对关联字段")
    from_fids = [ff for ff, _ in pairs]
    to_fids = [tf for _, tf in pairs]
    if len(set(from_fids)) != len(from_fids) or len(set(to_fids)) != len(to_fids):
        raise Problem("VALIDATION_FAILED", "关联键对包含重复字段")
    if from_table_id == to_table_id and all(ff == tf for ff, tf in pairs):
        raise Problem("VALIDATION_FAILED", "同一张表的同一列不能关联自身")

    source = _check_source(
        DataSource.objects.filter(id=source_id).first(), scope=scope, actor=actor
    )
    structure_id = _require_structure(source)

    from_t = CatalogTable.objects.filter(
        id=from_table_id, source_id=source_id, is_missing=False
    ).first()
    to_t = CatalogTable.objects.filter(
        id=to_table_id, source_id=source_id, is_missing=False
    ).first()
    if from_t is None or to_t is None:
        raise Problem("VALIDATION_FAILED", "关联的表不存在或不属于该来源")

    found_from = {
        f.id: f
        for f in CatalogField.objects.filter(
            table_id=from_table_id, id__in=from_fids, is_missing=False
        )
    }
    found_to = {
        f.id: f
        for f in CatalogField.objects.filter(table_id=to_table_id, id__in=to_fids, is_missing=False)
    }
    if len(found_from) != len(from_fids) or len(found_to) != len(to_fids):
        raise Problem("VALIDATION_FAILED", "关联字段不存在或不属于指定的表")

    if (
        replaces_id is not None
        and not Relation.objects.filter(id=replaces_id, source_id=source_id).exists()
    ):
        raise Problem("NOT_FOUND")

    return RelationTarget(
        source_id=source.id,
        structure_id=structure_id,
        file_version_id=source.current_file_version_id,
        from_table_ref=encode_id("table", from_table_id),
        to_table_ref=encode_id("table", to_table_id),
        from_field_refs=tuple(encode_id("field", f) for f in from_fids),
        to_field_refs=tuple(encode_id("field", f) for f in to_fids),
        pairs=tuple((encode_id("field", ff), encode_id("field", tf)) for ff, tf in pairs),
        both_allow_sampling=bool(from_t.allow_sampling and to_t.allow_sampling),
    )


def create_relation(
    actor: CurrentUser,
    source_id: UUID,
    *,
    scope: Scope,
    from_table_id: UUID,
    to_table_id: UUID,
    pairs: Sequence[tuple[UUID, UUID]],
    replaces_id: UUID | None = None,
    from_unique: bool | None = None,
    to_unique: bool | None = None,
    match_stat: MatchStat | None = None,
    sampled: bool = False,
) -> dict[str, Any]:
    """手动新建或纠正一条关系（登记后为待确认）。

    两侧均不唯一时返回 422；仅源侧唯一时自动翻转方向使唯一侧在 ``to_table``；
    相同键对已登记过返回 409。
    """
    prepare_relation_target(
        actor,
        source_id,
        scope=scope,
        from_table_id=from_table_id,
        to_table_id=to_table_id,
        pairs=pairs,
        replaces_id=replaces_id,
    )
    if from_unique is False and to_unique is False:
        raise Problem("VALIDATION_FAILED", "两侧键列均不唯一，多对多关系不能登记")

    norm_from, norm_to = from_table_id, to_table_id
    norm_pairs = list(pairs)
    target_unique = to_unique
    if from_unique is True and to_unique is True:
        cardinality = "one_to_one"
    elif from_unique is True and to_unique is False:
        norm_from, norm_to = to_table_id, from_table_id
        norm_pairs = [(tf, ff) for ff, tf in pairs]
        target_unique = True
        cardinality = "many_to_one"
    else:
        cardinality = "many_to_one"

    with atomic():
        assert_active(actor.id)
        source = _check_source(lock(DataSource, source_id), scope=scope, actor=actor)
        structure_id = _require_structure(source)

        from_t = CatalogTable.objects.get(id=norm_from)
        to_t = CatalogTable.objects.get(id=norm_to)
        from_fields = {
            f.id: f
            for f in CatalogField.objects.filter(
                table_id=norm_from, id__in=[ff for ff, _ in norm_pairs]
            )
        }
        to_fields = {
            f.id: f
            for f in CatalogField.objects.filter(
                table_id=norm_to, id__in=[tf for _, tf in norm_pairs]
            )
        }

        # 查重：相同方向且键对集合相同的关系不能重复登记
        wanted = set(norm_pairs)
        existing_rels = list(
            Relation.objects.filter(
                source_id=source_id, from_table_id=norm_from, to_table_id=norm_to
            )
        )
        if existing_rels:
            by_rel: dict[UUID, set[tuple[UUID, UUID]]] = {}
            for p in RelationKeyPair.objects.filter(relation_id__in=[r.id for r in existing_rels]):
                by_rel.setdefault(p.relation_id, set()).add((p.from_field_id, p.to_field_id))
            if any(existing_set == wanted for existing_set in by_rel.values()):
                raise Problem("STATE_CONFLICT", "相同的键关系已经登记过")

        types_match = all(
            from_fields[ff].data_type == to_fields[tf].data_type for ff, tf in norm_pairs
        )
        ev_base = relation_evidence(
            match_stat if sampled else None,
            types_match=types_match,
            target_unique=target_unique,
        )
        doubts = compute_relation_doubts(
            origin="manual",
            types_match=types_match,
            stat=match_stat if sampled else None,
            sampled=sampled,
            enforced=False,
            target_unique_override=target_unique,
        )
        if not sampled and from_unique is None and to_unique is None and "TIMEOUT" not in doubts:
            doubts.append("TIMEOUT")

        rel = Relation.objects.create(
            source_id=source_id,
            from_table_id=norm_from,
            to_table_id=norm_to,
            cardinality=cardinality,
            origin="manual",
            evidence={**ev_base, "doubts": doubts},
            replaces_id=replaces_id,
        )
        for pos, (ff, tf) in enumerate(norm_pairs, 1):
            RelationKeyPair.objects.create(
                relation_id=rel.id, position=pos, from_field_id=ff, to_field_id=tf
            )

        audit.record(
            "relation.create",
            target_kind="relation",
            target_id=rel.id,
            actor_id=actor.id,
            source_id=source_id,
            detail={
                "name": f"{from_t.display_name} → {to_t.display_name}",
                "replaces_id": encode_id("relation", replaces_id) if replaces_id else None,
            },
        )
        return admin_view.get_relation_detail(
            rel.id, source_id=source_id, structure_id=structure_id
        )


def prepare_relation_probe(actor: CurrentUser, relation_id: UUID) -> ProbeTarget:
    """检查受限验证前提：仅平台来源，且两端表必须均允许采样（否则 403 ``SAMPLING_NOT_ALLOWED``）。"""
    rel = (
        Relation.objects.filter(id=relation_id)
        .select_related("source", "from_table", "to_table")
        .first()
    )
    if rel is None:
        raise Problem("NOT_FOUND")
    source = _check_source(rel.source, scope="platform", actor=actor)
    structure_id = _require_structure(source)

    if not (rel.from_table.allow_sampling and rel.to_table.allow_sampling):
        raise Problem("SAMPLING_NOT_ALLOWED", "关联两端的表都必须允许采样才能验证")

    pairs = list(
        RelationKeyPair.objects.filter(relation_id=rel.id)
        .select_related("from_field", "to_field")
        .order_by("position")
    )
    if not pairs or any(p.from_field.is_missing or p.to_field.is_missing for p in pairs):
        raise Problem("STRUCTURE_CHANGED", "关系的键列在当前结构中已缺失")

    types_match = all(p.from_field.data_type == p.to_field.data_type for p in pairs)
    return ProbeTarget(
        relation_id=rel.id,
        source_id=source.id,
        structure_id=structure_id,
        file_version_id=source.current_file_version_id,
        pairs=tuple(
            (encode_id("field", p.from_field_id), encode_id("field", p.to_field_id)) for p in pairs
        ),
        types_match=types_match,
    )


def record_relation_probe(
    actor: CurrentUser,
    relation_id: UUID,
    *,
    stat: MatchStat,
    types_match: bool,
    samples: Sequence[tuple[str, str]] = (),
) -> dict[str, Any]:
    """把受限验证得到的计数写入关系依据（绝不持久化示例键），返回当次验证结果。"""
    with atomic():
        assert_active(actor.id)
        rel = (
            Relation.objects.filter(id=relation_id).select_related("from_table", "to_table").first()
        )
        if rel is None:
            raise Problem("NOT_FOUND")
        source = _check_source(lock(DataSource, rel.source_id), scope="platform", actor=actor)
        _require_structure(source)

        prev_doubts = list((rel.evidence or {}).get("doubts") or [])
        doubts = compute_relation_doubts(
            origin=rel.origin,
            types_match=types_match,
            stat=stat,
            sampled=True,
            enforced=(rel.origin == "declared" and "NOT_ENFORCED" not in prev_doubts),
            name_differs=("NAME_DIFFERS" in prev_doubts),
            multiple_candidates=("MULTIPLE_CANDIDATES" in prev_doubts),
        )
        ev = relation_evidence(stat, types_match=types_match)
        # 关系清单的 evidence 只保存计数与疑点，绝不保存示例键
        Relation.objects.filter(id=rel.id).update(evidence={**ev, "doubts": doubts})
        audit.record(
            "relation.probe",
            target_kind="relation",
            target_id=rel.id,
            actor_id=actor.id,
            source_id=source.id,
            detail={
                "name": f"{rel.from_table.display_name} → {rel.to_table.display_name}",
                "from_rows": stat.from_rows,
                "matched_rows": stat.matched_rows,
                "null_keys": stat.null_keys,
                "target_unique": stat.target_unique,
            },
        )

    return {
        "types_match": types_match,
        "target_unique": stat.target_unique,
        "from_rows": stat.from_rows,
        "matched_rows": stat.matched_rows,
        "null_keys": stat.null_keys,
        "samples": [{"from": str(a), "to": str(b)} for a, b in list(samples)[:5]],
    }


def decide_relation(
    actor: CurrentUser,
    relation_id: UUID,
    *,
    scope: Scope,
    decision: Literal["confirmed", "deferred", "rejected"],
    note: str | None = None,
) -> dict[str, Any]:
    """确认、暂不确认或拒绝一条关系。已确认或已拒绝返回 409，暂不确认的可再处理。"""
    if scope == "personal" and decision == "deferred":
        raise Problem("FORBIDDEN", "个人文件不提供暂不确认操作")

    with atomic():
        assert_active(actor.id)
        rel = (
            Relation.objects.filter(id=relation_id).select_related("from_table", "to_table").first()
        )
        if rel is None:
            raise Problem("NOT_FOUND")
        source = _check_source(lock(DataSource, rel.source_id), scope=scope, actor=actor)
        structure_id = _require_structure(source)

        existing = RelationConfirmation.objects.filter(
            relation_id=rel.id, structure_id=structure_id
        ).first()
        if existing is not None and existing.status in ("confirmed", "rejected"):
            raise Problem("STATE_CONFLICT", "该关系已有最终结论")

        ev = _clean_evidence(rel.evidence)
        if existing is not None:
            RelationConfirmation.objects.filter(id=existing.id).update(
                status=decision,
                basis="manual",
                evidence=ev,
                note=note,
                decided_id=actor.id,
                decided_at=Now(),
            )
        else:
            RelationConfirmation.objects.create(
                relation_id=rel.id,
                structure_id=structure_id,
                status=decision,
                basis="manual",
                evidence=ev,
                note=note,
                decided_id=actor.id,
            )

        DataSource.objects.filter(id=source.id).update(
            grant_epoch=F("grant_epoch") + 1, updated_at=Now()
        )
        action = {
            "confirmed": "relation.confirm",
            "deferred": "relation.defer",
            "rejected": "relation.reject",
        }[decision]
        audit.record(
            action,
            target_kind="relation",
            target_id=rel.id,
            actor_id=actor.id,
            source_id=source.id,
            detail={
                "name": f"{rel.from_table.display_name} → {rel.to_table.display_name}",
                "decision": decision,
                **({"reason": note} if note else {}),
            },
        )
        emit(
            CatalogDecided(
                source_id=source.id,
                object_kind="relation",
                object_id=rel.id,
                decision=decision,
                table_ids=(rel.from_table_id, rel.to_table_id),
                decided_by=actor.id,
            )
        )
        return admin_view.get_relation_detail(
            rel.id, source_id=source.id, structure_id=structure_id
        )


def confirm_verified_relations(actor: CurrentUser, source_id: UUID) -> dict[str, Any]:
    """一次确认平台来源全部待确认且没有疑点的关系，暂不确认的不动。"""
    with atomic():
        assert_active(actor.id)
        source = _check_source(lock(DataSource, source_id), scope="platform", actor=actor)
        if source.current_structure_id is None:
            return {"confirmed_ids": [], "remaining": 0}
        structure_id = source.current_structure_id

        rels = list(
            Relation.objects.filter(source_id=source_id)
            .select_related("from_table", "to_table")
            .order_by("created_at", "id")
        )
        details = admin_view.list_relations(source_id, scope="platform")
        rel_by_ref = {encode_id("relation", r.id): r for r in rels}

        confirmed_ids: list[str] = []
        remaining = 0
        for item in details:
            # 只处理 pending 且无疑点的关系；deferred 保持原状不动
            if item["status"] != "pending":
                continue
            if item["doubts"]:
                remaining += 1
                continue
            rel = rel_by_ref[item["id"]]
            RelationConfirmation.objects.create(
                relation_id=rel.id,
                structure_id=structure_id,
                status="confirmed",
                basis="manual",
                evidence=_clean_evidence(rel.evidence),
                note=None,
                decided_id=actor.id,
            )
            audit.record(
                "relation.confirm",
                target_kind="relation",
                target_id=rel.id,
                actor_id=actor.id,
                source_id=source_id,
                detail={
                    "name": f"{rel.from_table.display_name} → {rel.to_table.display_name}",
                    "batch": True,
                },
            )
            emit(
                CatalogDecided(
                    source_id=source_id,
                    object_kind="relation",
                    object_id=rel.id,
                    decision="confirmed",
                    table_ids=(rel.from_table_id, rel.to_table_id),
                    decided_by=actor.id,
                )
            )
            confirmed_ids.append(item["id"])

        if confirmed_ids:
            DataSource.objects.filter(id=source_id).update(
                grant_epoch=F("grant_epoch") + 1, updated_at=Now()
            )
        return {"confirmed_ids": confirmed_ids, "remaining": remaining}
