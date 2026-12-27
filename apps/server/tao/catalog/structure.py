"""把结构快照登记成目录，匹配稳定编号，沿用或重置原有结论。

表和字段的编号在改名、换版后不变。列名、类型和顺序的变化按《02 数据源与文件》的规则判断：
顺序变化不算变化，新增列默认不开放，用到的列改名、缺失或变型要由负责人处理。
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from django.db.models import F, Max
from django.db.models.functions import Now

from tao.audit import service as audit
from tao.catalog.evidence import (
    CheckPlan,
    Checks,
    KeyCheck,
    MatchCheck,
    key_doubts,
    key_evidence,
    match_doubts,
    rate_of,
    reference_evidence,
    relation_evidence,
)
from tao.catalog.models import (
    BusinessKeyConfirmation,
    BusinessKeyField,
    CatalogField,
    CatalogTable,
    Relation,
    RelationConfirmation,
    RelationKeyPair,
)
from tao.catalog.snapshot import (
    SnapField,
    Snapshot,
    fingerprint,
    from_json,
    from_raw,
    with_ids,
)
from tao.common.db import CHANNEL_AI_SCOPE, atomic, lock, notify
from tao.common.errors import Problem
from tao.common.events import SourceDataChanged, emit
from tao.common.ids import decode_id, encode_id
from tao.sources.models import DataSource, SourceFileContent, SourceFileVersion, StructureRevision
from tao.sources.structure import RawStructure

_BREAKING_KINDS = frozenset({"renamed", "type_changed", "missing"})


@dataclass(frozen=True, slots=True)
class Registered:
    """登记结果。``needs_action`` 为真时来源继续使用原来的结构，等负责人处理。"""

    structure_id: UUID
    is_new: bool
    needs_action: bool
    changes: list[dict[str, Any]] = field(default_factory=list)


def _next_revision_no(source_id: UUID) -> int:
    """计算该来源下一个递增的结构修订号。"""
    current = (
        StructureRevision.objects.filter(source_id=source_id).aggregate(m=Max("revision_no"))["m"]
        or 0
    )
    return current + 1


def _decode_field_ref(value: str | UUID) -> UUID:
    """兼容外部编号 ``fd_…`` 与内部 ``UUID``。"""
    return value if isinstance(value, UUID) else decode_id("field", value)


def _diff_snapshots(
    prev_snap: Snapshot,
    new_snap: Snapshot,
    table_labels: Mapping[tuple[str, str], str],
) -> tuple[list[dict[str, Any]], dict[tuple[str, str], str], dict[tuple[str, str, str], str]]:
    """比对新旧快照，生成差异清单与可直接沿用的表/列编号。

    规则：
    - 同表同名列保留稳定字段 ID，类型不同记为 ``type_changed``；
    - 消失列在同表内存在类型相同的新增列时记为 ``renamed`` 候选，不自动选定；
    - 消失列没有同类型新增列（或整张表消失）时逐列记为 ``missing``；
    - 不属于任何改名候选的新增列（或新表全部列）记为 ``added``；
    - 仅列顺序或注释变化不产生差异。
    """
    prev_tables = prev_snap.by_key()
    new_tables = new_snap.by_key()
    changes: list[dict[str, Any]] = []
    matched_tables: dict[tuple[str, str], str] = {}
    matched_fields: dict[tuple[str, str, str], str] = {}

    for key, old_t in prev_tables.items():
        label = table_labels.get(key) or old_t.display_name or old_t.name
        if key not in new_tables:
            for old_f in old_t.fields:
                if old_f.id:
                    changes.append(
                        {
                            "kind": "missing",
                            "table": label,
                            "field_id": old_f.id,
                            "name": old_f.name,
                        }
                    )
            continue

        new_t = new_tables[key]
        if old_t.id:
            matched_tables[key] = old_t.id

        old_by_name = old_t.by_name()
        new_by_name = new_t.by_name()
        removed = [f for f in old_t.fields if f.name not in new_by_name and f.id]
        added = [f for f in new_t.fields if f.name not in old_by_name]

        for old_f in old_t.fields:
            if old_f.name not in new_by_name or not old_f.id:
                continue
            new_f = new_by_name[old_f.name]
            matched_fields[(*key, new_f.name)] = old_f.id
            if old_f.data_type != new_f.data_type:
                changes.append(
                    {
                        "kind": "type_changed",
                        "table": label,
                        "field_id": old_f.id,
                        "name": old_f.name,
                        "before": old_f.data_type,
                        "now": new_f.data_type,
                    }
                )

        candidate_names: set[str] = set()
        for old_f in removed:
            candidates = [nf.name for nf in added if nf.data_type == old_f.data_type]
            if candidates:
                candidate_names.update(candidates)
                changes.append(
                    {
                        "kind": "renamed",
                        "table": label,
                        "field_id": old_f.id,
                        "from": old_f.name,
                        "candidates": candidates,
                    }
                )
            else:
                changes.append(
                    {
                        "kind": "missing",
                        "table": label,
                        "field_id": old_f.id,
                        "name": old_f.name,
                    }
                )

        for nf in added:
            if nf.name not in candidate_names:
                changes.append({"kind": "added", "table": label, "name": nf.name})

    for key, new_t in new_tables.items():
        if key in prev_tables:
            continue
        label = table_labels.get(key) or new_t.display_name or new_t.name
        for nf in new_t.fields:
            changes.append({"kind": "added", "table": label, "name": nf.name})

    return changes, matched_tables, matched_fields


def register(
    source_id: UUID, raw: RawStructure, *, file_version_id: UUID | None = None
) -> Registered:
    """登记一份结构。

    结构内容没变时沿用已有的一份。首次登记直接建立目录；之后有不兼容变化时只存成 ``pending``，
    目录不变。个人来源的表和字段自动对本人开放，允许 AI 使用仍为关闭。
    调用方在事务外先完成统计，这里只写平台库。
    """
    with atomic():
        source = lock(DataSource, source_id)
        if source.deleted_at is not None:
            raise Problem("NOT_FOUND")
        is_file = source.kind in ("excel", "csv")
        snap = from_raw(raw)
        fp = fingerprint(snap, is_file=is_file)

        existing = (
            StructureRevision.objects.filter(source_id=source_id, fingerprint=fp)
            .exclude(status="discarded")
            .first()
        )
        if existing is not None:
            if file_version_id is not None:
                SourceFileVersion.objects.filter(id=file_version_id, source_id=source_id).update(
                    structure_id=existing.id
                )
            pending = existing.status == "pending"
            return Registered(
                structure_id=existing.id,
                is_new=False,
                needs_action=pending,
                changes=list(existing.diff or []) if pending else [],
            )

        if source.current_structure_id is None:
            rev = _register_initial(source, snap, fp, file_version_id=file_version_id)
            return Registered(structure_id=rev.id, is_new=True, needs_action=False, changes=[])

        prev_rev = StructureRevision.objects.get(id=source.current_structure_id)
        prev_snap = from_json(prev_rev.snapshot)
        table_labels = {
            (t.physical_schema, t.physical_name): t.display_name
            for t in CatalogTable.objects.filter(source_id=source_id)
        }
        changes, matched_tables, matched_fields = _diff_snapshots(prev_snap, snap, table_labels)
        snap_partial = with_ids(snap, matched_tables, matched_fields)
        needs_action = any(c["kind"] in _BREAKING_KINDS for c in changes)

        rev = StructureRevision.objects.create(
            source_id=source_id,
            revision_no=_next_revision_no(source_id),
            snapshot=snap_partial.to_json(),
            fingerprint=fp,
            diff=changes,
            status="pending",
        )
        if file_version_id is not None:
            SourceFileVersion.objects.filter(id=file_version_id, source_id=source_id).update(
                structure_id=rev.id
            )

        if needs_action:
            return Registered(structure_id=rev.id, is_new=True, needs_action=True, changes=changes)

        # 仅含新增列/表或精度等兼容变化时自动发布；已有当前文件版本的更新由文件启用步骤统一切换
        switch_current = not (file_version_id is not None and source.current_file_version_id)
        _apply_publish(
            source,
            rev,
            mappings=[],
            accept_missing=[],
            actor_id=None,
            checks=None,
            file_version_id=file_version_id if switch_current else None,
            switch_current=switch_current,
        )
        return Registered(structure_id=rev.id, is_new=True, needs_action=False, changes=changes)


def _register_initial(
    source: DataSource,
    snap: Snapshot,
    fp: str,
    *,
    file_version_id: UUID | None,
) -> StructureRevision:
    """首次登记来源结构：建立全部目录表与字段并直接发布。"""
    personal = source.scope == "personal"
    table_ids: dict[tuple[str, str], str] = {}
    field_ids: dict[tuple[str, str, str], str] = {}

    for t in snap.tables:
        ct = CatalogTable.objects.create(
            source_id=source.id,
            physical_schema=t.schema,
            physical_name=t.name,
            display_name=t.display_name or t.name,
            comment=t.comment,
            is_open=personal,
            allow_detail=personal,
            allow_sampling=personal,
            ai_visible=False,
            is_missing=False,
        )
        table_ids[t.key] = encode_id("table", ct.id)
        for f in t.fields:
            cf = CatalogField.objects.create(
                table_id=ct.id,
                physical_name=f.name,
                display_name=f.name,
                comment=f.comment,
                position=f.position,
                data_type=f.data_type,
                physical_type=f.physical_type,
                numeric_precision=f.precision,
                numeric_scale=f.scale,
                is_nullable=f.nullable,
                is_open=personal,
                ai_visible=False,
                time_basis=f.time_basis,
                is_missing=False,
            )
            field_ids[(*t.key, f.name)] = encode_id("field", cf.id)

    final_snap = with_ids(snap, table_ids, field_ids)
    rev = StructureRevision.objects.create(
        source_id=source.id,
        revision_no=_next_revision_no(source.id),
        snapshot=final_snap.to_json(),
        fingerprint=fp,
        diff=[],
        status="published",
        published_id=None,
        published_at=Now(),
    )
    if file_version_id is not None:
        SourceFileVersion.objects.filter(id=file_version_id, source_id=source.id).update(
            structure_id=rev.id
        )
    # 尚未绑定当前文件版本时可直接更新当前结构（受 data_source_fk13 约束）
    if source.current_file_version_id is None:
        DataSource.objects.filter(id=source.id).update(
            current_structure_id=rev.id, updated_at=Now()
        )
    audit.record(
        "structure.publish",
        target_kind="source",
        target_id=source.id,
        actor_kind="system",
        actor_id=None,
        source_id=source.id,
        detail={"name": source.name, "structure_no": rev.revision_no, "keys": {}},
    )
    emit(SourceDataChanged(source_id=source.id, reason="structure_published"))
    return rev


def _parse_mappings(
    source_id: UUID,
    snap: Snapshot,
    diff: list[dict[str, Any]],
    mappings: Sequence[dict[str, Any]],
    accept_missing: Sequence[str],
) -> tuple[dict[UUID, tuple[str, bool]], set[UUID]]:
    """校验改名映射与确认缺失清单是否覆盖全部差异且目标合法。"""
    source_fields = {
        f.id: f
        for f in CatalogField.objects.filter(table__source_id=source_id).select_related("table")
    }
    snap_by_id = snap.by_id()
    snap_by_key = snap.by_key()

    parsed_mappings: dict[UUID, tuple[str, bool]] = {}
    used_targets: set[tuple[UUID, str]] = set()

    for raw_item in mappings:
        field_uuid = _decode_field_ref(raw_item["field_id"])
        new_name = (raw_item.get("new_physical_name") or "").strip()
        keep_ai = bool(raw_item.get("keep_ai_visible", False))
        if not new_name:
            raise Problem("VALIDATION_FAILED", "映射的新列名不能为空")
        if field_uuid in parsed_mappings:
            raise Problem("VALIDATION_FAILED", "同一字段不能重复映射")
        cf = source_fields.get(field_uuid)
        if cf is None:
            raise Problem("VALIDATION_FAILED", "映射包含不属于该来源的字段")
        table_ref = encode_id("table", cf.table_id)
        snap_t = snap_by_id.get(table_ref) or snap_by_key.get(
            (cf.table.physical_schema, cf.table.physical_name)
        )
        if snap_t is None or new_name not in snap_t.by_name():
            raise Problem("VALIDATION_FAILED", "映射目标列不存在于新结构中")
        target_snap_field = snap_t.by_name()[new_name]
        # 不能映射到已经绑定给其他字段的列
        if target_snap_field.id and target_snap_field.id != encode_id("field", cf.id):
            raise Problem("VALIDATION_FAILED", "映射目标列已对应其他字段")
        if target_snap_field.data_type != cf.data_type:
            raise Problem("VALIDATION_FAILED", "改名映射的两列类型必须一致")
        target_key = (cf.table_id, new_name)
        if target_key in used_targets:
            raise Problem("VALIDATION_FAILED", "不能把多个旧列映射到同一个新列")
        used_targets.add(target_key)
        parsed_mappings[field_uuid] = (new_name, keep_ai)

    accepted: set[UUID] = set()
    for ref in accept_missing:
        field_uuid = _decode_field_ref(ref)
        if field_uuid not in source_fields:
            raise Problem("VALIDATION_FAILED", "确认缺失清单包含不属于该来源的字段")
        if field_uuid in parsed_mappings:
            raise Problem("VALIDATION_FAILED", "同一字段不能同时出现在映射和确认缺失中")
        accepted.add(field_uuid)

    resolved = set(parsed_mappings) | accepted
    for item in diff:
        kind = item.get("kind")
        if kind == "renamed":
            fid = _decode_field_ref(item["field_id"])
            if fid not in resolved:
                raise Problem("VALIDATION_FAILED", "还有未处理的改名字段")
        elif kind == "missing":
            fid = _decode_field_ref(item["field_id"])
            if fid not in accepted:
                raise Problem("VALIDATION_FAILED", "还有未确认的缺失字段")

    return parsed_mappings, accepted


def plan_checks(
    source_id: UUID,
    structure_id: UUID,
    *,
    mappings: Sequence[dict[str, Any]] = (),
) -> CheckPlan:
    """生成发布新结构前要重跑的业务标识与关系统计计划。

    只针对当前结构上已确认、且在新结构中键列名称与类型均未变化的业务标识和关系。
    """
    source = DataSource.objects.filter(id=source_id, deleted_at__isnull=True).first()
    if source is None:
        raise Problem("NOT_FOUND")
    if source.current_structure_id is None:
        return CheckPlan(source_id=source_id, structure_id=structure_id)
    prev_rev = StructureRevision.objects.filter(id=source.current_structure_id).first()
    new_rev = StructureRevision.objects.filter(id=structure_id, source_id=source_id).first()
    if prev_rev is None or new_rev is None:
        raise Problem("NOT_FOUND")

    prev_snap = from_json(prev_rev.snapshot)
    new_snap = from_json(new_rev.snapshot)
    prev_fields = prev_snap.field_map()
    new_fields = new_snap.field_map()
    mapped_ids = {_decode_field_ref(m["field_id"]) for m in mappings}

    def unchanged(field_id: UUID) -> bool:
        if field_id in mapped_ids:
            return False
        ref = encode_id("field", field_id)
        old_f = prev_fields.get(ref)
        new_f = new_fields.get(ref)
        return (
            old_f is not None
            and new_f is not None
            and old_f.name == new_f.name
            and old_f.data_type == new_f.data_type
        )

    table_names = {t.id: t.display_name for t in CatalogTable.objects.filter(source_id=source_id)}

    key_checks: list[KeyCheck] = []
    match_checks: list[MatchCheck] = []

    bk_confs = BusinessKeyConfirmation.objects.filter(
        structure_id=prev_rev.id,
        status="confirmed",
        business_key__table__source_id=source_id,
    ).select_related("business_key")
    bk_fields_by_id: dict[UUID, list[BusinessKeyField]] = {}
    for bkf in BusinessKeyField.objects.filter(
        business_key_id__in=[c.business_key_id for c in bk_confs]
    ).order_by("position"):
        bk_fields_by_id.setdefault(bkf.business_key_id, []).append(bkf)

    for conf in bk_confs:
        cols = bk_fields_by_id.get(conf.business_key_id, [])
        if not cols:
            continue
        ref = encode_id("business_key", conf.business_key_id)
        if conf.kind == "identity":
            if all(unchanged(c.field_id) for c in cols):
                key_checks.append(
                    KeyCheck(
                        ref=ref,
                        table=encode_id("table", conf.table_id),
                        table_name=table_names.get(conf.table_id, ""),
                        fields=tuple(encode_id("field", c.field_id) for c in cols),
                    )
                )
        else:
            if all(
                c.target_field_id and unchanged(c.field_id) and unchanged(c.target_field_id)
                for c in cols
            ):
                match_checks.append(
                    MatchCheck(
                        ref=ref,
                        pairs=tuple(
                            (encode_id("field", c.field_id), encode_id("field", c.target_field_id))
                            for c in cols
                            if c.target_field_id is not None
                        ),
                        before=rate_of(conf.evidence),
                    )
                )

    rel_confs = RelationConfirmation.objects.filter(
        structure_id=prev_rev.id,
        status="confirmed",
        relation__source_id=source_id,
    )
    rel_pairs: dict[UUID, list[RelationKeyPair]] = {}
    for pair in RelationKeyPair.objects.filter(
        relation_id__in=[c.relation_id for c in rel_confs]
    ).order_by("position"):
        rel_pairs.setdefault(pair.relation_id, []).append(pair)

    for conf in rel_confs:
        pairs = rel_pairs.get(conf.relation_id, [])
        if not pairs:
            continue
        if all(unchanged(p.from_field_id) and unchanged(p.to_field_id) for p in pairs):
            match_checks.append(
                MatchCheck(
                    ref=encode_id("relation", conf.relation_id),
                    pairs=tuple(
                        (encode_id("field", p.from_field_id), encode_id("field", p.to_field_id))
                        for p in pairs
                    ),
                    before=rate_of(conf.evidence),
                )
            )

    return CheckPlan(
        source_id=source_id,
        structure_id=structure_id,
        keys=tuple(key_checks),
        matches=tuple(match_checks),
    )


def publish(
    source_id: UUID,
    structure_id: UUID,
    *,
    mappings: list[dict[str, Any]],
    accept_missing: list[str],
    actor_id: UUID | None,
    checks: Checks | None = None,
    file_version_id: UUID | None = None,
) -> None:
    """发布结构：更新目录和当前结构，键列和类型未变且检查通过的结论自动沿用。

    在调用方的事务里执行，已锁住来源行。``mappings`` 与 ``accept_missing`` 的格式见接口说明。
    提交前触发 ``SourceDataChanged``。
    """
    source = lock(DataSource, source_id)
    if source.deleted_at is not None:
        raise Problem("NOT_FOUND")
    rev = StructureRevision.objects.filter(id=structure_id, source_id=source_id).first()
    if rev is None:
        raise Problem("NOT_FOUND")
    if rev.status != "pending":
        raise Problem("STATE_CONFLICT", "该结构版本已处理，不能重复发布")
    if StructureRevision.objects.filter(
        source_id=source_id, status="published", revision_no__gt=rev.revision_no
    ).exists():
        raise Problem("STATE_CONFLICT", "已有更新的结构版本发布，请改用最新结构")

    _apply_publish(
        source,
        rev,
        mappings=mappings,
        accept_missing=accept_missing,
        actor_id=actor_id,
        checks=checks,
        file_version_id=file_version_id,
        switch_current=True,
    )


def _apply_publish(
    source: DataSource,
    rev: StructureRevision,
    *,
    mappings: Sequence[dict[str, Any]],
    accept_missing: Sequence[str],
    actor_id: UUID | None,
    checks: Checks | None,
    file_version_id: UUID | None,
    switch_current: bool,
) -> None:
    """执行结构发布：同步目录表与字段、沿用或重置结论并触发事件。"""
    source_id = source.id
    personal = source.scope == "personal"
    snap = from_json(rev.snapshot)
    prev_structure_id = source.current_structure_id
    prev_snap = (
        from_json(
            StructureRevision.objects.values_list("snapshot", flat=True).get(id=prev_structure_id)
        )
        if prev_structure_id
        else None
    )

    parsed_mappings, _ = _parse_mappings(
        source_id, snap, list(rev.diff or []), mappings, accept_missing
    )

    existing_tables_by_key = {
        (t.physical_schema, t.physical_name): t
        for t in CatalogTable.objects.filter(source_id=source_id)
    }
    existing_fields_by_id = {
        f.id: f for f in CatalogField.objects.filter(table__source_id=source_id)
    }

    ai_shrank = False

    # 第一阶段改名：先腾出物理名避免两列互换或与历史缺失列撞名触发 catalog_field_uq1
    mapped_by_target: dict[tuple[UUID, str], CatalogField] = {}
    if parsed_mappings:
        for fid, (new_name, keep_ai) in parsed_mappings.items():
            cf = existing_fields_by_id[fid]
            # 若存在历史缺失列占用目标名，先挪开其物理名（旧快照仍保留原物理名）
            conflict = (
                CatalogField.objects.filter(
                    table_id=cf.table_id, physical_name=new_name, is_missing=True
                )
                .exclude(id=fid)
                .first()
            )
            if conflict is not None:
                CatalogField.objects.filter(id=conflict.id).update(
                    physical_name=f"{conflict.physical_name}__missing_{conflict.id.hex[:8]}",
                    updated_at=Now(),
                )
            CatalogField.objects.filter(id=fid).update(
                physical_name=f"__tao_rename_{fid.hex}", updated_at=Now()
            )
            if cf.ai_visible and not keep_ai:
                ai_shrank = True
            mapped_by_target[(cf.table_id, new_name)] = cf

        for fid, (new_name, keep_ai) in parsed_mappings.items():
            cf = existing_fields_by_id[fid]
            new_ai = cf.ai_visible if keep_ai else False
            CatalogField.objects.filter(id=fid).update(
                physical_name=new_name,
                ai_visible=new_ai,
                is_missing=False,
                updated_at=Now(),
            )
            cf.physical_name = new_name
            cf.ai_visible = new_ai
            cf.is_missing = False

    table_id_map: dict[tuple[str, str], str] = {}
    field_id_map: dict[tuple[str, str, str], str] = {}
    present_table_ids: set[UUID] = set()
    present_field_ids: set[UUID] = set()

    for st in snap.tables:
        ct = existing_tables_by_key.get(st.key)
        if ct is None:
            ct = CatalogTable.objects.create(
                source_id=source_id,
                physical_schema=st.schema,
                physical_name=st.name,
                display_name=st.display_name or st.name,
                comment=st.comment,
                is_open=personal,
                allow_detail=personal,
                allow_sampling=personal,
                ai_visible=False,
                is_missing=False,
            )
            existing_tables_by_key[st.key] = ct
        else:
            CatalogTable.objects.filter(id=ct.id).update(
                comment=st.comment,
                is_missing=False,
                updated_at=Now(),
            )
            ct.is_missing = False

        present_table_ids.add(ct.id)
        table_id_map[st.key] = encode_id("table", ct.id)

        table_fields_by_name = {
            f.physical_name: f for f in CatalogField.objects.filter(table_id=ct.id)
        }
        for sf in st.fields:
            cf = mapped_by_target.get((ct.id, sf.name)) or table_fields_by_name.get(sf.name)
            if cf is None:
                # 新增列：平台来源默认不开放也不给 AI；个人来源对本人开放，但 AI 仍关闭
                cf = CatalogField.objects.create(
                    table_id=ct.id,
                    physical_name=sf.name,
                    display_name=sf.name,
                    comment=sf.comment,
                    position=sf.position,
                    data_type=sf.data_type,
                    physical_type=sf.physical_type,
                    numeric_precision=sf.precision,
                    numeric_scale=sf.scale,
                    is_nullable=sf.nullable,
                    is_open=personal,
                    ai_visible=False,
                    time_basis=sf.time_basis,
                    is_missing=False,
                )
            else:
                update_kwargs: dict[str, Any] = {
                    "comment": sf.comment,
                    "position": sf.position,
                    "data_type": sf.data_type,
                    "physical_type": sf.physical_type,
                    "numeric_precision": sf.precision,
                    "numeric_scale": sf.scale,
                    "is_nullable": sf.nullable,
                    "is_missing": False,
                    "updated_at": Now(),
                }
                # 历史缺失列重新出现时，平台来源不自动恢复开放，避免未复核即外露
                if cf.is_missing:
                    update_kwargs["is_open"] = personal
                    update_kwargs["ai_visible"] = False
                if sf.data_type != "datetime":
                    update_kwargs["time_basis"] = None
                elif cf.time_basis is None and sf.time_basis is not None:
                    update_kwargs["time_basis"] = sf.time_basis
                if sf.data_type not in ("integer", "decimal"):
                    update_kwargs["unit_code"] = None
                    update_kwargs["unit_exponent"] = None
                CatalogField.objects.filter(id=cf.id).update(**update_kwargs)

            present_field_ids.add(cf.id)
            field_id_map[(*st.key, sf.name)] = encode_id("field", cf.id)

    # 仅标记缺失，不改动 is_open：停在旧文件版本的看板仍需按当前授权核对旧列
    missing_fields_qs = CatalogField.objects.filter(
        table__source_id=source_id, is_missing=False
    ).exclude(id__in=present_field_ids)
    if missing_fields_qs.filter(ai_visible=True).exists():
        ai_shrank = True
    missing_fields_qs.update(is_missing=True, updated_at=Now())

    missing_tables_qs = CatalogTable.objects.filter(source_id=source_id, is_missing=False).exclude(
        id__in=present_table_ids
    )
    if missing_tables_qs.filter(ai_visible=True).exists():
        ai_shrank = True
    missing_tables_qs.update(is_missing=True, updated_at=Now())

    final_snap = with_ids(snap, table_id_map, field_id_map)
    StructureRevision.objects.filter(id=rev.id).update(
        snapshot=final_snap.to_json(),
        status="published",
        published_id=actor_id,
        published_at=Now(),
    )
    # 废止被本版超越的更早待核对结构
    StructureRevision.objects.filter(
        source_id=source_id, status="pending", revision_no__lt=rev.revision_no
    ).update(status="discarded")

    pending_key_notes: dict[str, dict[str, Any]] = {}
    if prev_structure_id is not None and prev_snap is not None:
        pending_key_notes = _carry_over_conclusions(
            source_id=source_id,
            prev_structure_id=prev_structure_id,
            new_structure_id=rev.id,
            prev_snap=prev_snap,
            new_snap=final_snap,
            checks=checks,
        )

    if switch_current:
        updates: dict[str, Any] = {
            "current_structure_id": rev.id,
            "row_version": F("row_version") + 1,
            "grant_epoch": F("grant_epoch") + 1,
            "updated_at": Now(),
        }
        if ai_shrank:
            updates["ai_scope_epoch"] = F("ai_scope_epoch") + 1
        # 文件来源已有当前文件版本时，须同步切换文件版本以满足 data_source_fk13
        if file_version_id is not None:
            updates["current_file_version_id"] = file_version_id
        elif source.current_file_version_id is not None:
            matching_fv = (
                SourceFileVersion.objects.filter(source_id=source_id, structure_id=rev.id)
                .order_by("-version_no")
                .first()
            )
            if (
                matching_fv is not None
                and SourceFileContent.objects.filter(file_version_id=matching_fv.id).exists()
            ):
                updates["current_file_version_id"] = matching_fv.id
        DataSource.objects.filter(id=source_id).update(**updates)
        if ai_shrank:
            notify(CHANNEL_AI_SCOPE, str(source_id))

    audit.record(
        "structure.publish",
        target_kind="source",
        target_id=source_id,
        actor_kind="user" if actor_id else "system",
        actor_id=actor_id,
        source_id=source_id,
        detail={"name": source.name, "structure_no": rev.revision_no, "keys": pending_key_notes},
    )
    if switch_current:
        emit(SourceDataChanged(source_id=source_id, reason="structure_published"))


def _carry_over_conclusions(
    *,
    source_id: UUID,
    prev_structure_id: UUID,
    new_structure_id: UUID,
    prev_snap: Snapshot,
    new_snap: Snapshot,
    checks: Checks | None,
) -> dict[str, dict[str, Any]]:
    """按新旧快照比对与统计检查结果，自动沿用符合条件的业务标识与关系结论。

    返回需要交负责人重新确认的业务标识疑点映射，写入 ``structure.publish`` 审计以供界面展示。
    """
    prev_fields = prev_snap.field_map()
    new_fields = new_snap.field_map()

    def field_unchanged(field_id: UUID) -> bool:
        ref = encode_id("field", field_id)
        old_f: SnapField | None = prev_fields.get(ref)
        new_f: SnapField | None = new_fields.get(ref)
        return (
            old_f is not None
            and new_f is not None
            and old_f.name == new_f.name
            and old_f.data_type == new_f.data_type
        )

    pending_key_notes: dict[str, dict[str, Any]] = {}

    # 1. 业务标识与引用键
    prev_bk_confs = list(
        BusinessKeyConfirmation.objects.filter(
            structure_id=prev_structure_id,
            business_key__table__source_id=source_id,
        )
    )
    bk_fields_map: dict[UUID, list[BusinessKeyField]] = {}
    for bkf in BusinessKeyField.objects.filter(
        business_key_id__in=[c.business_key_id for c in prev_bk_confs]
    ).order_by("position"):
        bk_fields_map.setdefault(bkf.business_key_id, []).append(bkf)

    for conf in prev_bk_confs:
        cols = bk_fields_map.get(conf.business_key_id, [])
        if not cols:
            continue
        bk_ref = encode_id("business_key", conf.business_key_id)
        if conf.kind == "identity":
            cols_ok = all(field_unchanged(c.field_id) for c in cols)
        else:
            cols_ok = all(
                c.target_field_id is not None
                and field_unchanged(c.field_id)
                and field_unchanged(c.target_field_id)
                for c in cols
            )

        if conf.status == "rejected":
            if cols_ok:
                BusinessKeyConfirmation.objects.create(
                    business_key_id=conf.business_key_id,
                    structure_id=new_structure_id,
                    table_id=conf.table_id,
                    kind=conf.kind,
                    target_table_id=conf.target_table_id,
                    status="rejected",
                    basis="carried_over",
                    evidence=conf.evidence,
                    decided_id=None,
                )
            continue

        # 已确认的业务标识：键列/类型变化或检查不通过均不沿用，留待负责人重新确认
        if not cols_ok:
            pending_key_notes[bk_ref] = {
                "evidence": {
                    "rows": None,
                    "unique": None,
                    "empty_rows": None,
                    "matched_rows": None,
                },
                "doubts": ["COLUMN_CHANGED"],
            }
            continue

        if checks is not None:
            if conf.kind == "identity":
                stat = checks.keys.get(bk_ref)
                doubts = ["TIMEOUT"] if bk_ref not in checks.keys else key_doubts(stat)
                ev = key_evidence(stat)
            else:
                stat = checks.matches.get(bk_ref)
                before = rate_of(conf.evidence)
                doubts = (
                    ["TIMEOUT"]
                    if bk_ref not in checks.matches
                    else match_doubts(stat, before, reference=True)
                )
                ev = reference_evidence(stat)
            if doubts:
                pending_key_notes[bk_ref] = {"evidence": ev, "doubts": doubts}
                continue
        else:
            ev = conf.evidence

        BusinessKeyConfirmation.objects.create(
            business_key_id=conf.business_key_id,
            structure_id=new_structure_id,
            table_id=conf.table_id,
            kind=conf.kind,
            target_table_id=conf.target_table_id,
            status="confirmed",
            basis="carried_over",
            evidence=ev,
            decided_id=None,
        )

    # 2. 表关系
    prev_rel_confs = list(
        RelationConfirmation.objects.filter(
            structure_id=prev_structure_id,
            relation__source_id=source_id,
        ).select_related("relation")
    )
    rel_pairs_map: dict[UUID, list[RelationKeyPair]] = {}
    for pair in RelationKeyPair.objects.filter(
        relation_id__in=[c.relation_id for c in prev_rel_confs]
    ).order_by("position"):
        rel_pairs_map.setdefault(pair.relation_id, []).append(pair)

    for conf in prev_rel_confs:
        pairs = rel_pairs_map.get(conf.relation_id, [])
        if not pairs:
            continue
        rel_ref = encode_id("relation", conf.relation_id)
        cols_ok = all(
            field_unchanged(p.from_field_id) and field_unchanged(p.to_field_id) for p in pairs
        )

        if conf.status == "rejected":
            if cols_ok:
                RelationConfirmation.objects.create(
                    relation_id=conf.relation_id,
                    structure_id=new_structure_id,
                    status="rejected",
                    basis="carried_over",
                    evidence=conf.evidence,
                    note=conf.note,
                    decided_id=None,
                )
            continue

        if conf.status != "confirmed":
            # deferred 不自动沿用为已确认，在新结构上恢复待确认
            continue

        if not cols_ok:
            new_types_match = all(
                (ff := new_fields.get(encode_id("field", p.from_field_id))) is not None
                and (tf := new_fields.get(encode_id("field", p.to_field_id))) is not None
                and ff.data_type == tf.data_type
                for p in pairs
            )
            doubts = ["COLUMN_CHANGED"]
            if not new_types_match:
                doubts.append("TYPE_DIFFERS")
            ev = {**relation_evidence(None, types_match=new_types_match), "doubts": doubts}
            Relation.objects.filter(id=conf.relation_id).update(evidence=ev)
            continue

        if checks is not None:
            stat = checks.matches.get(rel_ref)
            before = rate_of(conf.evidence)
            doubts = (
                ["TIMEOUT"]
                if rel_ref not in checks.matches
                else match_doubts(stat, before, reference=False)
            )
            ev = relation_evidence(stat, types_match=True)
            if doubts:
                Relation.objects.filter(id=conf.relation_id).update(
                    evidence={**ev, "doubts": doubts}
                )
                continue
        else:
            ev = {k: v for k, v in conf.evidence.items() if k != "doubts"}

        RelationConfirmation.objects.create(
            relation_id=conf.relation_id,
            structure_id=new_structure_id,
            status="confirmed",
            basis="carried_over",
            evidence=ev,
            note=conf.note,
            decided_id=None,
        )

    return pending_key_notes
