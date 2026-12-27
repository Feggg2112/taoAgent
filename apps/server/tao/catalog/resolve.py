"""目录快照：某个来源在某版结构下，有哪些表、字段、关系和业务标识，各自什么状态。

计划校验和编译只看这份快照，不再查库，也不使用当前结构的列名。
旧文件版本配旧结构，因此新旧结构可以同时查询。
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from tao.catalog.models import (
    BusinessKey,
    BusinessKeyConfirmation,
    BusinessKeyField,
    CatalogField,
    CatalogTable,
    Relation,
    RelationConfirmation,
    RelationKeyPair,
    SourceGrant,
)
from tao.catalog.snapshot import Snapshot, from_json
from tao.common.errors import Problem
from tao.common.ids import encode_id
from tao.sources.models import DataSource, StructureRevision

Decision = Literal["pending", "confirmed", "deferred", "rejected"]


@dataclass(frozen=True, slots=True)
class FieldInfo:
    """一个字段。``physical_name`` 取自这版结构，不一定等于当前列名。"""

    id: str
    uuid: UUID
    table_id: str
    physical_name: str
    display_name: str
    comment: str | None
    data_type: str
    physical_type: str
    precision: int | None
    scale: int | None
    nullable: bool
    position: int
    is_open: bool
    ai_visible: bool
    time_basis: str | None
    unit_code: str | None
    unit_exponent: int | None


@dataclass(frozen=True, slots=True)
class TableInfo:
    """一张表。``fields`` 按编号索引，只含这版结构里存在的列。"""

    id: str
    uuid: UUID
    physical_schema: str
    physical_name: str
    display_name: str
    row_meaning: str | None
    comment: str | None
    is_open: bool
    allow_detail: bool
    allow_sampling: bool
    ai_visible: bool
    fields: Mapping[str, FieldInfo]


@dataclass(frozen=True, slots=True)
class RelationInfo:
    """一条关系，方向固定为多的一侧到一的一侧。``pairs`` 是（多侧列，一侧列）。"""

    id: str
    uuid: UUID
    from_table: str
    to_table: str
    cardinality: str
    origin: str
    decision: Decision
    pairs: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class KeyInfo:
    """一个业务标识或引用键。

    ``identity`` 时 ``fields`` 是认出一行的列，``targets`` 为空；
    ``reference`` 时 ``fields`` 与 ``targets`` 一一对应，后者是目标表的列。
    """

    id: str
    uuid: UUID
    table: str
    kind: Literal["identity", "reference"]
    target_table: str | None
    origin: str
    decision: Decision
    fields: tuple[str, ...]
    targets: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Catalog:
    """目录快照。编号都是对外写法，如 ``tb_…``。"""

    source_id: UUID
    source_ref: str
    name: str
    kind: str
    scope: Literal["platform", "personal"]
    owner_id: UUID | None
    status: str
    timezone: str
    structure_id: UUID
    structure_ref: str
    structure_no: int
    grant_epoch: int
    ai_scope_epoch: int
    model_data_level: str
    max_concurrency: int
    timeout_ms: int
    tables: Mapping[str, TableInfo] = field(default_factory=dict)
    relations: Mapping[str, RelationInfo] = field(default_factory=dict)
    keys: tuple[KeyInfo, ...] = ()

    @property
    def is_file(self) -> bool:
        """是否为文件来源。"""
        return self.kind in ("excel", "csv")

    def field(self, field_id: str) -> FieldInfo | None:
        """按字段编号查找，不存在返回 ``None``。"""
        for table in self.tables.values():
            if field_id in table.fields:
                return table.fields[field_id]
        return None

    def identity(self, table_id: str) -> KeyInfo | None:
        """某张表已确认的业务标识，没有返回 ``None``。"""
        return next(
            (
                k
                for k in self.keys
                if k.table == table_id and k.kind == "identity" and k.decision == "confirmed"
            ),
            None,
        )

    def reference(self, table_id: str, target_id: str) -> KeyInfo | None:
        """某张表指向另一张表的已确认引用键，没有返回 ``None``。"""
        return next(
            (
                k
                for k in self.keys
                if k.table == table_id
                and k.target_table == target_id
                and k.kind == "reference"
                and k.decision == "confirmed"
            ),
            None,
        )


def snapshot_of(structure_id: UUID) -> Snapshot:
    """读取一版结构的快照。"""
    return from_json(
        StructureRevision.objects.values_list("snapshot", flat=True).get(id=structure_id)
    )


def load(source_id: UUID, structure_id: UUID | None = None) -> Catalog:
    """读取目录快照。

    列名、类型、精度和位置取自这版结构；开放状态、注释、显示名、时间含义和单位取自目录表，
    也就是当前的设置；关系和业务标识的结论取这版结构自己的。还没有对应上编号的新列不出现。

    Args:
        source_id: 来源。
        structure_id: 结构版本，缺省为来源当前结构。

    Raises:
        Problem: 来源不存在 ``NOT_FOUND``；还没有结构 ``STRUCTURE_CHANGED``。
    """
    source = DataSource.objects.filter(id=source_id, deleted_at__isnull=True).first()
    if source is None:
        raise Problem("NOT_FOUND")
    structure_id = structure_id or source.current_structure_id
    if structure_id is None:
        raise Problem("STRUCTURE_CHANGED", "数据源还没有读取结构")
    revision = StructureRevision.objects.filter(id=structure_id, source_id=source_id).first()
    if revision is None:
        raise Problem("NOT_FOUND")
    tables = _tables(source_id, from_json(revision.snapshot))
    fields = {ref for table in tables.values() for ref in table.fields}
    return Catalog(
        source_id=source.id,
        source_ref=encode_id("source", source.id),
        name=source.name,
        kind=source.kind,
        scope=source.scope,
        owner_id=source.owner_id,
        status=source.status,
        timezone=source.timezone,
        structure_id=revision.id,
        structure_ref=encode_id("structure", revision.id),
        structure_no=revision.revision_no,
        grant_epoch=source.grant_epoch,
        ai_scope_epoch=source.ai_scope_epoch,
        model_data_level=source.model_data_level,
        max_concurrency=source.max_concurrency,
        timeout_ms=source.timeout_ms,
        tables=tables,
        relations=_relations(source_id, revision.id, fields),
        keys=_keys(source_id, revision.id, fields),
    )


def _tables(source_id: UUID, snap: Snapshot) -> dict[str, TableInfo]:
    """快照里的结构，配上目录表里的当前设置。"""
    table_rows = {
        encode_id("table", t.id): t for t in CatalogTable.objects.filter(source_id=source_id)
    }
    field_rows = {
        encode_id("field", f.id): f for f in CatalogField.objects.filter(table__source_id=source_id)
    }
    out: dict[str, TableInfo] = {}
    for table in snap.tables:
        row = table_rows.get(table.id) if table.id else None
        if row is None:
            continue
        fields: dict[str, FieldInfo] = {}
        for f in table.fields:
            now = field_rows.get(f.id) if f.id else None
            if now is None:
                continue
            fields[f.id] = FieldInfo(
                id=f.id,
                uuid=now.id,
                table_id=table.id,
                physical_name=f.name,
                display_name=now.display_name,
                comment=now.comment,
                data_type=f.data_type,
                physical_type=f.physical_type,
                precision=f.precision,
                scale=f.scale,
                nullable=f.nullable,
                position=f.position,
                is_open=now.is_open,
                ai_visible=now.ai_visible,
                time_basis=now.time_basis,
                unit_code=now.unit_code,
                unit_exponent=now.unit_exponent,
            )
        out[table.id] = TableInfo(
            id=table.id,
            uuid=row.id,
            physical_schema=table.schema,
            physical_name=table.name,
            display_name=row.display_name,
            row_meaning=row.row_meaning,
            comment=row.comment,
            is_open=row.is_open,
            allow_detail=row.allow_detail,
            allow_sampling=row.allow_sampling,
            ai_visible=row.ai_visible,
            fields=fields,
        )
    return out


def _relations(source_id: UUID, structure_id: UUID, fields: set[str]) -> dict[str, RelationInfo]:
    """两端键列都还在这版结构里的关系。缺了键列的关系在这版结构上不存在。"""
    status = dict(
        RelationConfirmation.objects.filter(
            structure_id=structure_id, relation__source_id=source_id
        ).values_list("relation_id", "status")
    )
    pairs: dict[UUID, list[tuple[str, str]]] = {}
    for p in RelationKeyPair.objects.filter(relation__source_id=source_id).order_by("position"):
        pairs.setdefault(p.relation_id, []).append(
            (encode_id("field", p.from_field_id), encode_id("field", p.to_field_id))
        )
    out: dict[str, RelationInfo] = {}
    for r in Relation.objects.filter(source_id=source_id).order_by("created_at", "id"):
        mine = tuple(pairs.get(r.id, ()))
        if not mine or any(ref not in fields for pair in mine for ref in pair):
            continue
        ref = encode_id("relation", r.id)
        out[ref] = RelationInfo(
            id=ref,
            uuid=r.id,
            from_table=encode_id("table", r.from_table_id),
            to_table=encode_id("table", r.to_table_id),
            cardinality=r.cardinality,
            origin=r.origin,
            decision=status.get(r.id, "pending"),
            pairs=mine,
        )
    return out


def _keys(source_id: UUID, structure_id: UUID, fields: set[str]) -> tuple[KeyInfo, ...]:
    """列都还在这版结构里的业务标识和引用键。"""
    status = dict(
        BusinessKeyConfirmation.objects.filter(
            structure_id=structure_id, business_key__table__source_id=source_id
        ).values_list("business_key_id", "status")
    )
    columns: dict[UUID, list[BusinessKeyField]] = {}
    for c in BusinessKeyField.objects.filter(business_key__table__source_id=source_id).order_by(
        "position"
    ):
        columns.setdefault(c.business_key_id, []).append(c)
    out = []
    for k in BusinessKey.objects.filter(table__source_id=source_id).order_by("created_at", "id"):
        mine = columns.get(k.id, [])
        refs = tuple(encode_id("field", c.field_id) for c in mine)
        targets = tuple(encode_id("field", c.target_field_id) for c in mine if c.target_field_id)
        if not refs or any(ref not in fields for ref in refs + targets):
            continue
        out.append(
            KeyInfo(
                id=encode_id("business_key", k.id),
                uuid=k.id,
                table=encode_id("table", k.table_id),
                kind=k.kind,
                target_table=encode_id("table", k.target_table_id) if k.target_table_id else None,
                origin=k.origin,
                decision=status.get(k.id, "pending"),
                fields=refs,
                targets=targets,
            )
        )
    return tuple(out)


def has_grant(source_id: UUID, user_id: UUID) -> bool:
    """用户现在能不能用这个来源：平台来源看有效授权，个人来源看当前所有者。

    只回答授权，不看来源是否在维护，也不看账号是否启用。管理员身份不影响结果。
    """
    source = (
        DataSource.objects.filter(id=source_id, deleted_at__isnull=True)
        .values("scope", "owner_id")
        .first()
    )
    if source is None:
        return False
    if source["scope"] == "personal":
        return source["owner_id"] == user_id
    return SourceGrant.objects.filter(
        source_id=source_id, user_id=user_id, revoked_at__isnull=True
    ).exists()
