"""结构快照的 JSON 写法、指纹和声明的键。

``structure_revision.snapshot`` 的格式::

    {"format": 1, "tables": [{
        "id": "tb_…", "schema": "", "name": "orders", "display_name": null, "comment": null,
        "primary_key": ["id"], "unique_keys": [["no"]],
        "foreign_keys": [{"columns": ["store_id"], "target_schema": "", "target_table": "stores",
                          "target_columns": ["id"]}],
        "fields": [{"id": "fd_…", "name": "id", "data_type": "integer", "physical_type": "bigint",
                    "precision": null, "scale": null, "nullable": false, "position": 1,
                    "comment": null, "time_basis": null}]}]}

表和字段都带稳定编号，写法与接口相同。声明的键用当时的列名，在同一份快照里就能对应到编号。
等待核对的结构里，还没对应上的新表和新列编号为空；发布后全部有编号，并且不再改变。
"""

import hashlib
import json
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from typing import Any

from tao.sources.structure import RawStructure


@dataclass(frozen=True, slots=True)
class SnapField:
    """快照里的一列。"""

    id: str | None
    name: str
    data_type: str
    physical_type: str
    precision: int | None
    scale: int | None
    nullable: bool
    position: int
    comment: str | None
    time_basis: str | None


@dataclass(frozen=True, slots=True)
class SnapForeignKey:
    """声明的外键，列按顺序一一对应。"""

    columns: tuple[str, ...]
    target_schema: str
    target_table: str
    target_columns: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SnapTable:
    """快照里的一张表。"""

    id: str | None
    schema: str
    name: str
    display_name: str | None
    comment: str | None
    primary_key: tuple[str, ...]
    unique_keys: tuple[tuple[str, ...], ...]
    foreign_keys: tuple[SnapForeignKey, ...]
    fields: tuple[SnapField, ...]

    @property
    def key(self) -> tuple[str, str]:
        """来源内唯一的物理名。"""
        return (self.schema, self.name)

    def by_name(self) -> dict[str, SnapField]:
        """按列名索引。"""
        return {f.name: f for f in self.fields}

    def refs(self, columns: tuple[str, ...]) -> tuple[str, ...] | None:
        """把一组列名换成编号，有任何一列不存在或还没有编号时返回 ``None``。"""
        names = self.by_name()
        found = tuple(names[c].id for c in columns if c in names and names[c].id)
        return found if columns and len(found) == len(columns) else None


@dataclass(frozen=True, slots=True)
class Snapshot:
    """一份完整结构。"""

    tables: tuple[SnapTable, ...]

    def by_key(self) -> dict[tuple[str, str], SnapTable]:
        """按模式和表名索引。"""
        return {t.key: t for t in self.tables}

    def by_id(self) -> dict[str, SnapTable]:
        """按表编号索引，不含还没有编号的新表。"""
        return {t.id: t for t in self.tables if t.id}

    def fields(self) -> Iterator[tuple[SnapTable, SnapField]]:
        """逐列遍历。"""
        for table in self.tables:
            for field in table.fields:
                yield table, field

    def field_map(self) -> dict[str, SnapField]:
        """按字段编号索引。"""
        return {f.id: f for _, f in self.fields() if f.id}

    def to_json(self) -> dict[str, Any]:
        """写库用的格式，见模块说明。"""
        return {"format": 1, "tables": [asdict(t) for t in self.tables]}


def from_raw(raw: RawStructure) -> Snapshot:
    """把读取结果转成快照，编号留空。列的位置按读取顺序从 1 数起。"""
    return Snapshot(
        tuple(
            SnapTable(
                id=None,
                schema=t.schema,
                name=t.name,
                display_name=t.display_name,
                comment=t.comment or None,
                primary_key=tuple(t.primary_key),
                unique_keys=tuple(tuple(k) for k in t.unique_keys),
                foreign_keys=tuple(
                    SnapForeignKey(
                        tuple(k.columns), k.target_schema, k.target_table, tuple(k.target_columns)
                    )
                    for k in t.foreign_keys
                ),
                fields=tuple(
                    SnapField(
                        id=None,
                        name=f.name,
                        data_type=f.data_type,
                        physical_type=f.physical_type,
                        precision=f.precision,
                        scale=f.scale,
                        nullable=f.nullable,
                        position=i,
                        comment=f.comment or None,
                        time_basis=f.time_basis,
                    )
                    for i, f in enumerate(t.fields, 1)
                ),
            )
            for t in raw.tables
        )
    )


def from_json(value: dict[str, Any]) -> Snapshot:
    """读取库里的快照，同时兼容未带 ``format`` 键的紧凑结构快照。"""
    fmt = value.get("format")
    if (fmt is not None and fmt != 1) or "tables" not in value:
        raise ValueError("不认识的结构快照格式")
    return Snapshot(
        tuple(
            SnapTable(
                id=t.get("id"),
                schema=t.get("schema", ""),
                name=t["name"],
                display_name=t.get("display_name"),
                comment=t.get("comment"),
                primary_key=tuple(t.get("primary_key", ())),
                unique_keys=tuple(tuple(k) for k in t.get("unique_keys", ())),
                foreign_keys=tuple(
                    SnapForeignKey(
                        tuple(k["columns"]),
                        k["target_schema"],
                        k["target_table"],
                        tuple(k["target_columns"]),
                    )
                    for k in t.get("foreign_keys", ())
                ),
                fields=tuple(
                    SnapField(
                        id=f.get("id"),
                        name=f["name"],
                        data_type=f["data_type"],
                        physical_type=f["physical_type"],
                        precision=f.get("precision"),
                        scale=f.get("scale"),
                        nullable=f.get("nullable", True),
                        position=f.get("position", i),
                        comment=f.get("comment"),
                        time_basis=f.get("time_basis"),
                    )
                    for i, f in enumerate(t["fields"], 1)
                ),
            )
            for t in value["tables"]
        )
    )


def with_ids(
    snap: Snapshot, tables: dict[tuple[str, str], str], fields: dict[tuple[str, str, str], str]
) -> Snapshot:
    """填上编号。``fields`` 的键是模式、表名、列名，没有给出的留空。"""
    return Snapshot(
        tuple(
            replace(
                t,
                id=tables.get(t.key),
                fields=tuple(replace(f, id=fields.get((*t.key, f.name))) for f in t.fields),
            )
            for t in snap.tables
        )
    )


def fingerprint(snap: Snapshot, *, is_file: bool) -> str:
    """结构指纹，相同结构只存一份。

    包含表名、列名、类型、精度、时间含义和声明的键，不含列的顺序和注释。精度和声明的键也算进来，
    是因为换算和“声明并核实”都依赖它们：变了就要有新的一版，否则旧快照会被继续当作依据。
    文件的可空性由数据推断，每月都可能不同，不算结构变化。
    """
    body = []
    for t in sorted(snap.tables, key=lambda x: x.key):
        columns = sorted(
            [
                f.name,
                f.data_type,
                f.precision if f.data_type == "decimal" else None,
                f.scale if f.data_type == "decimal" else None,
                f.time_basis,
                None if is_file else f.nullable,
            ]
            for f in t.fields
        )
        body.append(
            [
                *t.key,
                columns,
                sorted(t.primary_key),
                sorted(sorted(k) for k in t.unique_keys),
                sorted(
                    [list(k.columns), k.target_schema, k.target_table, list(k.target_columns)]
                    for k in t.foreign_keys
                ),
            ]
        )
    text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def declared_marks(snap: Snapshot) -> dict[str, tuple[str, str | None]]:
    """数据库声明的键：字段编号 → （``primary`` 或 ``foreign``，外键指向的表编号）。

    同时是主键和外键的列标为主键。外键指向的表不在快照里时，目标为空。
    """
    tables = snap.by_key()
    marks: dict[str, tuple[str, str | None]] = {}
    for t in snap.tables:
        names = t.by_name()
        for key in t.foreign_keys:
            target = tables.get((key.target_schema, key.target_table))
            for column in key.columns:
                if column in names and names[column].id:
                    marks.setdefault(names[column].id, ("foreign", target.id if target else None))
        for column in t.primary_key:
            if column in names and names[column].id:
                marks[names[column].id] = ("primary", None)
    return marks
