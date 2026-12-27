"""登记识别结果：声明并核实无误的业务标识自动成立，其余列为疑点。

``catalog`` 不能直接导入 ``query``，统计计数由 Worker 或调用方先取回再传入这里。
本模块负责纯规则候选生成、疑点判定（``BusinessKeyDoubt`` 与 ``RelationDoubt``）以及落库。
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from tao.audit import service as audit
from tao.catalog.evidence import (
    KeyStat,
    MatchStat,
    key_doubts,
    key_evidence,
    match_doubts,
    reference_evidence,
    relation_evidence,
)
from tao.catalog.models import (
    BusinessKey,
    BusinessKeyConfirmation,
    BusinessKeyField,
    CatalogTable,
    Relation,
    RelationConfirmation,
    RelationKeyPair,
)
from tao.catalog.resolve import snapshot_of
from tao.catalog.snapshot import SnapField, Snapshot, SnapTable
from tao.common.db import atomic, lock
from tao.common.errors import Problem
from tao.common.ids import decode_id, encode_id
from tao.sources.models import DataSource

_ID_NAME_SUFFIXES = ("_id", "id", "_no", "_code", "编号", "单号", "编码", "代码", "号")


@dataclass(frozen=True, slots=True)
class KeyCandidate:
    """一条候选业务标识或引用键。"""

    table_id: UUID
    kind: Literal["identity", "reference"]
    field_ids: tuple[UUID, ...]
    origin: Literal["declared", "inferred"]
    target_table_id: UUID | None = None
    target_field_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class RelationCandidate:
    """一条候选表关系（多的一侧指向一的一侧）。"""

    from_table_id: UUID
    to_table_id: UUID
    pairs: tuple[tuple[UUID, UUID], ...]
    origin: Literal["declared", "inferred"]
    enforced: bool = True
    name_differs: bool = False
    types_match: bool = True


@dataclass(frozen=True, slots=True)
class IdentificationResult:
    """一次识别落库后的摘要。"""

    confirmed_key_ids: list[UUID]
    pending_key_ids: list[UUID]
    relation_ids: list[UUID]


def _table_stem(name: str) -> str:
    """提取表名词干（英文做简单去复数，中文原样保留），用于候选外键名匹配。"""
    low = name.strip().lower()
    if low.endswith("ies") and len(low) > 4:
        return low[:-3] + "y"
    if low.endswith("ses") and len(low) > 4:
        return low[:-2]
    if low.endswith("s") and not low.endswith("ss") and len(low) > 2:
        return low[:-1]
    return low


def _is_key_like_field(f: SnapField, *, is_file: bool) -> bool:
    """判断一列的类型与名称是否适合作为推测业务标识候选。"""
    if f.data_type in ("integer", "text"):
        type_ok = True
    elif is_file and f.data_type == "decimal" and (f.scale is None or f.scale == 0):
        type_ok = True
    else:
        type_ok = False
    if not type_ok:
        return False
    low = f.name.strip().lower()
    return low == "id" or any(low.endswith(s) for s in _ID_NAME_SUFFIXES)


def _names_consistent(
    from_field: str,
    to_field: str,
    to_table_name: str,
    to_display_name: str | None = None,
) -> bool:
    """判断关联两端列名是否按名称规则一致（如 ``orders.id`` ↔ ``order_id`` 或同名列）。"""
    ff = from_field.strip().lower()
    tf = to_field.strip().lower()
    if ff == tf:
        return True
    stems = {_table_stem(to_table_name), to_table_name.strip().lower()}
    if to_display_name:
        stems.add(to_display_name.strip().lower())
    for stem in stems:
        if not stem:
            continue
        if ff in (f"{stem}_{tf}", f"{stem}{tf}"):
            return True
    return False


def _propose_table_keys(table: SnapTable, *, is_file: bool) -> list[KeyCandidate]:
    """为单张表产出声明的与推测的业务标识候选。"""
    if not table.id:
        return []
    table_uuid = decode_id("table", table.id)
    seen: set[tuple[UUID, ...]] = set()
    out: list[KeyCandidate] = []

    if not is_file:
        for cols in ([table.primary_key] if table.primary_key else []) + list(table.unique_keys):
            refs = table.refs(cols)
            if not refs:
                continue
            uuids = tuple(decode_id("field", r) for r in refs)
            if uuids not in seen:
                seen.add(uuids)
                out.append(
                    KeyCandidate(
                        table_id=table_uuid,
                        kind="identity",
                        field_ids=uuids,
                        origin="declared",
                    )
                )

    if out:
        return out

    # 没有声明主键/唯一键时，按列名和类型启发式挑选单列候选
    for f in table.fields:
        if not f.id or not _is_key_like_field(f, is_file=is_file):
            continue
        uuids = (decode_id("field", f.id),)
        if uuids not in seen:
            seen.add(uuids)
            out.append(
                KeyCandidate(
                    table_id=table_uuid,
                    kind="identity",
                    field_ids=uuids,
                    origin="inferred",
                )
            )
    return out


def propose_candidates(
    source_id: UUID,
    table_ids: Sequence[UUID],
) -> tuple[list[KeyCandidate], list[RelationCandidate]]:
    """按当前结构快照为选中的表生成业务标识与表关系候选（纯本地规则，不调用模型）。"""
    source = DataSource.objects.filter(id=source_id, deleted_at__isnull=True).first()
    if source is None:
        raise Problem("NOT_FOUND")
    if source.current_structure_id is None:
        raise Problem("STATE_CONFLICT", "数据源还没有读取结构")

    snap: Snapshot = snapshot_of(source.current_structure_id)
    is_file = source.kind in ("excel", "csv")
    selected_refs = {encode_id("table", tid) for tid in table_ids}
    selected_tables = [t for t in snap.tables if t.id in selected_refs]
    by_key = snap.by_key()
    display_by_ref = {
        encode_id("table", t.id): t.display_name
        for t in CatalogTable.objects.filter(source_id=source_id, id__in=table_ids)
    }

    key_candidates: list[KeyCandidate] = []
    for t in selected_tables:
        key_candidates.extend(_propose_table_keys(t, is_file=is_file))

    rel_candidates: list[RelationCandidate] = []
    seen_pairs: set[tuple[UUID, UUID, tuple[tuple[UUID, UUID], ...]]] = set()

    # 1. 数据库声明的外键
    if not is_file:
        for t in selected_tables:
            if not t.id:
                continue
            from_uuid = decode_id("table", t.id)
            from_map = t.by_name()
            for fk in t.foreign_keys:
                target = by_key.get((fk.target_schema, fk.target_table))
                if target is None or target.id not in selected_refs or not target.id:
                    continue
                to_uuid = decode_id("table", target.id)
                to_map = target.by_name()
                from_refs = t.refs(fk.columns)
                to_refs = target.refs(fk.target_columns)
                if not from_refs or not to_refs or len(from_refs) != len(to_refs):
                    continue
                pairs = tuple(
                    (decode_id("field", fr), decode_id("field", tr))
                    for fr, tr in zip(from_refs, to_refs, strict=True)
                )
                types_match = all(
                    from_map[fc].data_type == to_map[tc].data_type
                    for fc, tc in zip(fk.columns, fk.target_columns, strict=True)
                )
                sig = (from_uuid, to_uuid, pairs)
                if sig in seen_pairs:
                    continue
                seen_pairs.add(sig)
                rel_candidates.append(
                    RelationCandidate(
                        from_table_id=from_uuid,
                        to_table_id=to_uuid,
                        pairs=pairs,
                        origin="declared",
                        enforced=True,
                        name_differs=False,
                        types_match=types_match,
                    )
                )
                key_candidates.append(
                    KeyCandidate(
                        table_id=from_uuid,
                        kind="reference",
                        field_ids=tuple(p[0] for p in pairs),
                        origin="declared",
                        target_table_id=to_uuid,
                        target_field_ids=tuple(p[1] for p in pairs),
                    )
                )

    # 2. 本地名称与类型规则推测的候选（覆盖全部字段，不经过模型）
    target_key_fields: dict[str, list[SnapField]] = {}
    for t in selected_tables:
        if not t.id:
            continue
        t_map = t.by_name()
        chosen: list[SnapField] = []
        seen_names: set[str] = set()
        # 优先使用单列主键/唯一键，再补充标识类列
        if not is_file:
            for cols in ([t.primary_key] if t.primary_key else []) + list(t.unique_keys):
                if len(cols) == 1 and cols[0] in t_map and cols[0] not in seen_names:
                    seen_names.add(cols[0])
                    chosen.append(t_map[cols[0]])
        for f in t.fields:
            if f.name not in seen_names and _is_key_like_field(f, is_file=is_file):
                seen_names.add(f.name)
                chosen.append(f)
        target_key_fields[t.id] = chosen

    for from_t in selected_tables:
        if not from_t.id:
            continue
        from_uuid = decode_id("table", from_t.id)
        for to_t in selected_tables:
            if not to_t.id or to_t.id == from_t.id:
                continue
            to_uuid = decode_id("table", to_t.id)
            to_disp = display_by_ref.get(to_t.id)
            for tf in target_key_fields.get(to_t.id, ()):
                if not tf.id or tf.data_type == "other":
                    continue
                tf_uuid = decode_id("field", tf.id)
                for ff in from_t.fields:
                    if not ff.id or ff.data_type != tf.data_type:
                        continue
                    # 避免把两张表各自独立的通用主键 id 与 id 误判为外键
                    if ff.name.strip().lower() == "id" and tf.name.strip().lower() == "id":
                        continue
                    if not _names_consistent(ff.name, tf.name, to_t.name, to_disp):
                        continue
                    ff_uuid = decode_id("field", ff.id)
                    pairs = ((ff_uuid, tf_uuid),)
                    sig = (from_uuid, to_uuid, pairs)
                    rev_sig = (to_uuid, from_uuid, ((tf_uuid, ff_uuid),))
                    if sig in seen_pairs or rev_sig in seen_pairs:
                        continue
                    seen_pairs.add(sig)
                    rel_candidates.append(
                        RelationCandidate(
                            from_table_id=from_uuid,
                            to_table_id=to_uuid,
                            pairs=pairs,
                            origin="inferred",
                            enforced=False,
                            name_differs=False,
                            types_match=True,
                        )
                    )

    return key_candidates, rel_candidates


def compute_key_doubts(
    *,
    kind: Literal["identity", "reference"],
    origin: str,
    stat: KeyStat | MatchStat | None,
    sampled: bool = True,
    multiple_candidates: bool = False,
    column_changed: bool = False,
) -> list[str]:
    """计算业务标识或引用键的疑点列表（按固定顺序去重）。"""
    doubts: list[str] = []
    if origin == "inferred":
        doubts.append("INFERRED")
    if multiple_candidates:
        doubts.append("MULTIPLE_CANDIDATES")
    if column_changed:
        doubts.append("COLUMN_CHANGED")
    if kind == "identity":
        doubts.extend(key_doubts(stat))  # type: ignore[arg-type]
    elif sampled:
        doubts.extend(match_doubts(stat, reference=True))  # type: ignore[arg-type]
    elif origin != "declared":
        # 未允许采样时，推测引用键缺少匹配率依据，不能自动成立
        doubts.append("LOW_MATCH")
    return list(dict.fromkeys(doubts))


def compute_relation_doubts(
    *,
    origin: str,
    types_match: bool,
    stat: MatchStat | None,
    sampled: bool,
    enforced: bool = True,
    name_differs: bool = False,
    multiple_candidates: bool = False,
    column_changed: bool = False,
    target_unique_override: bool | None = None,
) -> list[str]:
    """计算一条关系的疑点列表。

    无任何疑点仅限两种情形：
    1. 数据库声明且强制执行的外键，类型一致且（若已采样）目标唯一、匹配率达标；
    2. 推测或人工关系已采样，名称与类型一致，目标唯一，匹配率达标且无多候选冲突。
    """
    doubts: list[str] = []
    if origin == "declared" and not enforced:
        doubts.append("NOT_ENFORCED")
    if origin != "declared" and name_differs:
        doubts.append("NAME_DIFFERS")
    if not types_match:
        doubts.append("TYPE_DIFFERS")
    if column_changed:
        doubts.append("COLUMN_CHANGED")
    if multiple_candidates:
        doubts.append("MULTIPLE_CANDIDATES")

    if sampled:
        doubts.extend(match_doubts(stat, reference=False))
    else:
        # 没有开放采样时，推测关系缺少匹配率依据，一律记 NOT_SAMPLED 交负责人逐条判断
        if origin == "inferred":
            doubts.append("NOT_SAMPLED")
        if target_unique_override is False:
            doubts.append("TARGET_NOT_UNIQUE")

    return list(dict.fromkeys(doubts))


def _existing_key_signature(
    table_id: UUID,
    kind: str,
    target_table_id: UUID | None,
) -> dict[tuple[tuple[UUID, UUID | None], ...], BusinessKey]:
    """读取单张表已登记的业务键签名映射，用于去重与避免重复提出被拒绝的候选。"""
    keys = list(
        BusinessKey.objects.filter(table_id=table_id, kind=kind, target_table_id=target_table_id)
    )
    if not keys:
        return {}
    fields_by_key: dict[UUID, list[tuple[UUID, UUID | None]]] = {}
    for bkf in BusinessKeyField.objects.filter(business_key_id__in=[k.id for k in keys]).order_by(
        "position"
    ):
        fields_by_key.setdefault(bkf.business_key_id, []).append(
            (bkf.field_id, bkf.target_field_id)
        )
    return {tuple(fields_by_key.get(k.id, ())): k for k in keys}


def _existing_relation_signatures(
    source_id: UUID,
) -> dict[tuple[UUID, UUID, tuple[tuple[UUID, UUID], ...]], Relation]:
    """读取来源已登记的关系签名映射。"""
    rels = list(Relation.objects.filter(source_id=source_id))
    if not rels:
        return {}
    pairs_by_rel: dict[UUID, list[tuple[UUID, UUID]]] = {}
    for pair in RelationKeyPair.objects.filter(relation_id__in=[r.id for r in rels]).order_by(
        "position"
    ):
        pairs_by_rel.setdefault(pair.relation_id, []).append((pair.from_field_id, pair.to_field_id))
    return {(r.from_table_id, r.to_table_id, tuple(pairs_by_rel.get(r.id, ()))): r for r in rels}


def apply_identification(
    source_id: UUID,
    table_ids: Sequence[UUID],
    *,
    key_candidates: Sequence[KeyCandidate],
    relation_candidates: Sequence[RelationCandidate],
    key_stats: Mapping[tuple[UUID, tuple[UUID, ...]], KeyStat | None],
    match_stats: Mapping[tuple[tuple[UUID, UUID], ...], MatchStat | None],
    sampled_pairs: set[tuple[tuple[UUID, UUID], ...]] | None = None,
    actor_id: UUID | None = None,
) -> IdentificationResult:
    """把外部统计后的候选业务标识与关系写入平台库。

    规则：
    - 声明主键/唯一键且统计核实唯一非空时，自动写入 ``confirmed``（``basis='declared'``）；
    - 推测业务标识与全部关系（含声明外键）均从 ``pending`` 开始；
    - 同一候选在当前结构上已被拒绝的，不再重新提出；
    - 关系两侧均不唯一的不予登记；
    - 待确认业务标识的统计与疑点记入 ``catalog.identify`` 审计的 ``detail.keys`` 供界面展示。
    """
    sampled = sampled_pairs if sampled_pairs is not None else set(match_stats.keys())
    with atomic():
        source = lock(DataSource, source_id)
        if source.deleted_at is not None:
            raise Problem("NOT_FOUND")
        if source.current_structure_id is None:
            raise Problem("STATE_CONFLICT", "数据源还没有读取结构")
        structure_id = source.current_structure_id

        confirmed_key_ids: list[UUID] = []
        pending_key_ids: list[UUID] = []
        relation_ids: list[UUID] = []
        pending_key_notes: dict[str, dict[str, Any]] = {}

        # 按表统计通过唯一性检查的推测候选数，用于标记 MULTIPLE_CANDIDATES
        inferred_clean_per_table: dict[UUID, int] = {}
        for kc in key_candidates:
            if kc.kind == "identity" and kc.origin == "inferred":
                st = key_stats.get((kc.table_id, kc.field_ids))
                if st is not None and not key_doubts(st):
                    inferred_clean_per_table[kc.table_id] = (
                        inferred_clean_per_table.get(kc.table_id, 0) + 1
                    )

        existing_bk_confs = {
            c.business_key_id: c
            for c in BusinessKeyConfirmation.objects.filter(
                structure_id=structure_id, business_key__table__source_id=source_id
            )
        }
        confirmed_identity_tables = {
            c.table_id
            for c in existing_bk_confs.values()
            if c.kind == "identity" and c.status == "confirmed"
        }

        for kc in key_candidates:
            sig = tuple(
                (
                    fid,
                    kc.target_field_ids[i] if kc.kind == "reference" else None,
                )
                for i, fid in enumerate(kc.field_ids)
            )
            existing_map = _existing_key_signature(kc.table_id, kc.kind, kc.target_table_id)
            existing_bk = existing_map.get(sig)
            if existing_bk is not None:
                prev_conf = existing_bk_confs.get(existing_bk.id)
                # 已拒绝的同一候选不再自动提出；已确认的保持不变
                if prev_conf is not None and prev_conf.status == "rejected":
                    continue
                if prev_conf is not None and prev_conf.status == "confirmed":
                    confirmed_key_ids.append(existing_bk.id)
                    continue
                bk = existing_bk
            else:
                bk = BusinessKey.objects.create(
                    table_id=kc.table_id,
                    kind=kc.kind,
                    target_table_id=kc.target_table_id,
                    origin=kc.origin,
                )
                for pos, (fid, tfid) in enumerate(sig, 1):
                    BusinessKeyField.objects.create(
                        business_key_id=bk.id,
                        position=pos,
                        field_id=fid,
                        target_field_id=tfid,
                    )

            ref_pairs = (
                tuple(zip(kc.field_ids, kc.target_field_ids, strict=True))
                if kc.kind == "reference"
                else ()
            )
            ref_sampled = kc.kind == "reference" and ref_pairs in sampled
            stat = (
                key_stats.get((kc.table_id, kc.field_ids))
                if kc.kind == "identity"
                else match_stats.get(ref_pairs)
            )
            multi = (
                kc.kind == "identity"
                and kc.origin == "inferred"
                and inferred_clean_per_table.get(kc.table_id, 0) > 1
            )
            doubts = compute_key_doubts(
                kind=kc.kind,
                origin=kc.origin,
                stat=stat,
                sampled=True if kc.kind == "identity" else ref_sampled,
                multiple_candidates=multi,
            )
            ev = (
                key_evidence(stat)  # type: ignore[arg-type]
                if kc.kind == "identity"
                else reference_evidence(stat)  # type: ignore[arg-type]
            )

            can_auto_confirm = (
                kc.origin == "declared"
                and not doubts
                and (
                    (kc.kind == "identity" and kc.table_id not in confirmed_identity_tables)
                    or kc.kind == "reference"
                )
            )
            if can_auto_confirm:
                BusinessKeyConfirmation.objects.create(
                    business_key_id=bk.id,
                    structure_id=structure_id,
                    table_id=bk.table_id,
                    kind=kc.kind,
                    target_table_id=bk.target_table_id,
                    status="confirmed",
                    basis="declared",
                    evidence=ev,
                    decided_id=None,
                )
                if kc.kind == "identity":
                    confirmed_identity_tables.add(kc.table_id)
                confirmed_key_ids.append(bk.id)
            else:
                pending_key_ids.append(bk.id)
                pending_key_notes[encode_id("business_key", bk.id)] = {
                    "evidence": ev,
                    "doubts": doubts,
                }

        # 2. 表关系候选
        existing_rels = _existing_relation_signatures(source_id)
        existing_rel_confs = {
            c.relation_id: c
            for c in RelationConfirmation.objects.filter(
                structure_id=structure_id, relation__source_id=source_id
            )
        }

        # 统计同一对表之间的非拒绝推测候选数，用于标记 MULTIPLE_CANDIDATES
        inferred_pair_counts: dict[frozenset[UUID], int] = {}
        for rc in relation_candidates:
            if rc.origin == "inferred":
                sig = (rc.from_table_id, rc.to_table_id, rc.pairs)
                ex = existing_rels.get(sig)
                if (
                    ex is not None
                    and (c := existing_rel_confs.get(ex.id))
                    and c.status == "rejected"
                ):
                    continue
                pair_key = frozenset((rc.from_table_id, rc.to_table_id))
                inferred_pair_counts[pair_key] = inferred_pair_counts.get(pair_key, 0) + 1

        for rc in relation_candidates:
            from_cols = tuple(p[0] for p in rc.pairs)
            to_cols = tuple(p[1] for p in rc.pairs)
            from_stat = key_stats.get((rc.from_table_id, from_cols))
            to_stat = key_stats.get((rc.to_table_id, to_cols))
            from_unique = None if from_stat is None else (not key_doubts(from_stat))
            to_unique = None if to_stat is None else (not key_doubts(to_stat))

            was_sampled = rc.pairs in sampled
            m_stat = match_stats.get(rc.pairs) if was_sampled else None
            if m_stat is not None and to_unique is None:
                to_unique = m_stat.target_unique

            # 两侧均确认不唯一的多对多关系不能登记
            if from_unique is False and to_unique is False:
                continue

            from_t, to_t, pairs = rc.from_table_id, rc.to_table_id, rc.pairs
            if from_unique is True and to_unique is True:
                cardinality = "one_to_one"
            elif from_unique is True and to_unique is False:
                # 翻转方向，使“一的一侧”在目标端
                from_t, to_t = to_t, from_t
                pairs = tuple((tf, ff) for ff, tf in pairs)
                to_unique = True
                was_sampled = pairs in sampled
                m_stat = match_stats.get(pairs) if was_sampled else None
                cardinality = "many_to_one"
            else:
                cardinality = "many_to_one"

            sig = (from_t, to_t, pairs)
            existing_rel = existing_rels.get(sig)
            if existing_rel is not None:
                prev_conf = existing_rel_confs.get(existing_rel.id)
                if prev_conf is not None and prev_conf.status == "rejected":
                    continue
                if prev_conf is not None and prev_conf.status == "confirmed":
                    relation_ids.append(existing_rel.id)
                    continue

            multi_rel = (
                rc.origin == "inferred"
                and inferred_pair_counts.get(frozenset((from_t, to_t)), 0) > 1
            )
            doubts = compute_relation_doubts(
                origin=rc.origin,
                types_match=rc.types_match,
                stat=m_stat,
                sampled=was_sampled,
                enforced=rc.enforced,
                name_differs=rc.name_differs,
                multiple_candidates=multi_rel,
                target_unique_override=to_unique,
            )
            ev = {
                **relation_evidence(m_stat, types_match=rc.types_match, target_unique=to_unique),
                "doubts": doubts,
            }

            if existing_rel is not None:
                Relation.objects.filter(id=existing_rel.id).update(evidence=ev)
                relation_ids.append(existing_rel.id)
            else:
                rel = Relation.objects.create(
                    source_id=source_id,
                    from_table_id=from_t,
                    to_table_id=to_t,
                    cardinality=cardinality,
                    origin=rc.origin,
                    evidence=ev,
                )
                for pos, (ff, tf) in enumerate(pairs, 1):
                    RelationKeyPair.objects.create(
                        relation_id=rel.id,
                        position=pos,
                        from_field_id=ff,
                        to_field_id=tf,
                    )
                existing_rels[sig] = rel
                relation_ids.append(rel.id)

        audit.record(
            "catalog.identify",
            target_kind="source",
            target_id=source_id,
            actor_kind="user" if actor_id else "system",
            actor_id=actor_id,
            source_id=source_id,
            detail={
                "name": source.name,
                "table_ids": [encode_id("table", tid) for tid in table_ids],
                "keys": pending_key_notes,
            },
        )
        return IdentificationResult(
            confirmed_key_ids=confirmed_key_ids,
            pending_key_ids=pending_key_ids,
            relation_ids=relation_ids,
        )


def identify_tables(
    source_id: UUID,
    table_ids: Sequence[UUID],
    *,
    key_stats_fn: Callable[
        [UUID, Sequence[tuple[UUID, ...]]], Mapping[tuple[UUID, ...], KeyStat | None]
    ],
    match_stats_fn: Callable[[tuple[tuple[UUID, UUID], ...]], MatchStat | None],
    actor_id: UUID | None = None,
) -> IdentificationResult:
    """编排一次完整识别：先提出候选、事务外收集统计，再事务内落库。

    仅当关联两端表都允许采样（``allow_sampling=True``）时才调用 ``match_stats_fn``；
    业务标识的唯一性计数始终只返回计数，不受采样开关限制。
    """
    key_candidates, rel_candidates = propose_candidates(source_id, table_ids)

    # 收集唯一性统计（涵盖所有候选键以及候选关系的源/目标键列）
    groups_by_table: dict[UUID, list[tuple[UUID, ...]]] = {}
    for kc in key_candidates:
        if kc.kind == "identity":
            groups_by_table.setdefault(kc.table_id, []).append(kc.field_ids)
    for rc in rel_candidates:
        groups_by_table.setdefault(rc.from_table_id, []).append(tuple(p[0] for p in rc.pairs))
        groups_by_table.setdefault(rc.to_table_id, []).append(tuple(p[1] for p in rc.pairs))

    k_stats: dict[tuple[UUID, tuple[UUID, ...]], KeyStat | None] = {}
    for tid, groups in groups_by_table.items():
        unique_groups = list(dict.fromkeys(groups))
        found = key_stats_fn(tid, unique_groups)
        for g in unique_groups:
            k_stats[(tid, g)] = found.get(g)

    sampling_allowed = set(
        CatalogTable.objects.filter(
            source_id=source_id, id__in=table_ids, allow_sampling=True
        ).values_list("id", flat=True)
    )
    m_stats: dict[tuple[tuple[UUID, UUID], ...], MatchStat | None] = {}
    sampled_pairs: set[tuple[tuple[UUID, UUID], ...]] = set()
    for rc in rel_candidates:
        if rc.from_table_id in sampling_allowed and rc.to_table_id in sampling_allowed:
            if rc.pairs not in sampled_pairs:
                sampled_pairs.add(rc.pairs)
                m_stats[rc.pairs] = match_stats_fn(rc.pairs)

    return apply_identification(
        source_id,
        table_ids,
        key_candidates=key_candidates,
        relation_candidates=rel_candidates,
        key_stats=k_stats,
        match_stats=m_stats,
        sampled_pairs=sampled_pairs,
        actor_id=actor_id,
    )
