"""结构快照 ``structure_revision.snapshot`` 与 ``diff`` 的格式。

``catalog`` 登记时写入，``sources`` 打开文件和展示结构时读取，两边都经过这里，格式只有一份。

``snapshot``::

    {"tables": [{
      "id": "tb_…" 或 null,          # 还没有对应上的新表没有编号
      "schema": "public", "name": "orders", "comment": null,
      "primary_key": ["id"], "unique_keys": [["code"]],
      "foreign_keys": [{"columns": ["store_id"], "target_schema": "public",
                        "target_table": "stores", "target_columns": ["id"]}],
      "fields": [{"id": "fd_…" 或 null, "name": "id", "data_type": "integer",
                  "physical_type": "bigint", "precision": null, "scale": null,
                  "nullable": false, "comment": null, "time_basis": null}]}]}

列的先后就是 ``fields`` 的顺序。``diff`` 是差异的列表，每项与接口 ``StructureChange`` 的写法相同，
没有差异时为空列表。
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from tao.common.ids import encode_id, try_decode_id
from tao.sources.structure import RawField, RawForeignKey, RawStructure, RawTable


@dataclass(frozen=True, slots=True)
class SnapshotField:
    """快照里的一列。"""

    id: UUID | None
    raw: RawField


@dataclass(frozen=True, slots=True)
class SnapshotTable:
    """快照里的一张表。``raw.fields`` 与 ``fields`` 顺序相同。"""

    id: UUID | None
    raw: RawTable
    fields: tuple[SnapshotField, ...]


def dump(
    structure: RawStructure,
    *,
    table_id: Callable[[RawTable], UUID | None],
    field_id: Callable[[RawTable, RawField], UUID | None],
) -> dict[str, Any]:
    """写成快照。编号由调用方按表和列给出，没有对应上的返回 ``None``。"""

    def encode(kind: str, value: UUID | None) -> str | None:
        return encode_id(kind, value) if value else None

    return {
        "format": 1,
        "tables": [
            {
                "id": encode("table", table_id(t)),
                "schema": t.schema,
                "name": t.name,
                "display_name": t.display_name,
                "comment": t.comment,
                "primary_key": list(t.primary_key),
                "unique_keys": [list(k) for k in t.unique_keys],
                "foreign_keys": [
                    {
                        "columns": list(k.columns),
                        "target_schema": k.target_schema,
                        "target_table": k.target_table,
                        "target_columns": list(k.target_columns),
                    }
                    for k in t.foreign_keys
                ],
                "fields": [
                    {
                        "id": encode("field", field_id(t, f)),
                        "name": f.name,
                        "data_type": f.data_type,
                        "physical_type": f.physical_type,
                        "precision": f.precision,
                        "scale": f.scale,
                        "nullable": f.nullable,
                        "position": i,
                        "comment": f.comment,
                        "time_basis": f.time_basis,
                    }
                    for i, f in enumerate(t.fields, 1)
                ],
            }
            for t in structure.tables
        ],
    }


def load(snapshot: dict[str, Any]) -> tuple[SnapshotTable, ...]:
    """读出快照里的全部表。"""
    tables = []
    for t in snapshot.get("tables", ()):
        fields = tuple(
            SnapshotField(
                try_decode_id("field", f.get("id") or ""),
                RawField(
                    name=f["name"],
                    data_type=f["data_type"],
                    physical_type=f["physical_type"],
                    precision=f.get("precision"),
                    scale=f.get("scale"),
                    nullable=f.get("nullable", True),
                    comment=f.get("comment"),
                    time_basis=f.get("time_basis"),
                ),
            )
            for f in t["fields"]
        )
        raw = RawTable(
            schema=t.get("schema", ""),
            name=t["name"],
            fields=tuple(f.raw for f in fields),
            comment=t.get("comment"),
            display_name=t.get("display_name"),
            primary_key=tuple(t.get("primary_key", ())),
            unique_keys=tuple(tuple(k) for k in t.get("unique_keys", ())),
            foreign_keys=tuple(
                RawForeignKey(
                    tuple(k["columns"]),
                    k["target_schema"],
                    k["target_table"],
                    tuple(k["target_columns"]),
                )
                for k in t.get("foreign_keys", ())
            ),
        )
        tables.append(SnapshotTable(try_decode_id("table", t.get("id") or ""), raw, fields))
    return tuple(tables)
