"""来源结构的读取结果。数据库与文件都先整理成同一种形状，再由 ``catalog`` 登记稳定编号。"""

import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

import sqlalchemy as sa

from tao.common.errors import Problem
from tao.sources import drivers
from tao.sources.drivers import Target
from tao.sources.models import DataSource, SourceConnection

log = logging.getLogger("tao.sources")

DataType = Literal["text", "integer", "decimal", "date", "datetime", "boolean", "other"]
TimeBasis = Literal["business", "utc", "offset"]

#: 读取结构走后台任务，大库表较多时允许比单次读页更长的超时
_INTROSPECT_READ_TIMEOUT_S = 60
_DECIMAL_TYPE_RE = re.compile(r"\(\s*(\d+)\s*(?:,\s*(\d+)\s*)?\)")


@dataclass(frozen=True, slots=True)
class RawField:
    """一列。``data_type`` 是平台统一类型，``other`` 不能用于计算。"""

    name: str
    data_type: DataType
    physical_type: str
    precision: int | None = None
    scale: int | None = None
    nullable: bool = True
    comment: str | None = None
    #: 时间字段的含义：business 业务时区本地时间，utc，offset 自带时区。拿不准为空，由负责人指定
    time_basis: TimeBasis | None = None


@dataclass(frozen=True, slots=True)
class RawForeignKey:
    """数据库声明并强制执行的外键。"""

    columns: tuple[str, ...]
    target_schema: str
    target_table: str
    target_columns: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RawTable:
    """一张表或一个工作表。文件来源的 ``schema`` 为空字符串，CSV 的 ``name`` 固定为 ``data``。"""

    schema: str
    name: str
    fields: tuple[RawField, ...]
    comment: str | None = None
    #: 首次登记时的显示名，CSV 用首次上传的文件名
    display_name: str | None = None
    primary_key: tuple[str, ...] = ()
    unique_keys: tuple[tuple[str, ...], ...] = ()
    foreign_keys: tuple[RawForeignKey, ...] = ()


@dataclass(frozen=True, slots=True)
class RawStructure:
    """一份完整结构。"""

    tables: tuple[RawTable, ...]


def _clean_comment(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_decimal_args(physical_type: str) -> tuple[int | None, int | None]:
    matched = _DECIMAL_TYPE_RE.search(physical_type)
    if not matched:
        return None, None
    return int(matched.group(1)), int(matched.group(2) or 0)


# ---------------------------------------------------------------- 类型映射
def _map_pg_type(
    base_type: str, atttypmod: int, physical_type: str
) -> tuple[DataType, int | None, int | None, TimeBasis | None]:
    t = base_type.lower()
    if t in ("int2", "int4", "int8", "smallint", "integer", "bigint"):
        return "integer", None, None, None
    if t in ("numeric", "decimal"):
        if atttypmod is not None and atttypmod >= 4:
            prec = ((atttypmod - 4) >> 16) & 0xFFFF
            scale = (atttypmod - 4) & 0xFFFF
            return "decimal", prec, scale, None
        return "decimal", None, None, None
    if t in ("float4", "float8", "real", "double precision"):
        return "decimal", None, None, None
    if t == "money":
        return "decimal", None, 2, None
    if t in ("bool", "boolean"):
        return "boolean", None, None, None
    if t == "date":
        return "date", None, None, None
    if t == "timestamptz" or physical_type.lower().startswith("timestamp with time zone"):
        return "datetime", None, None, "offset"
    if t == "timestamp" or physical_type.lower().startswith("timestamp"):
        return "datetime", None, None, None
    if t in (
        "varchar",
        "bpchar",
        "text",
        "citext",
        "name",
        "char",
        "character",
        "character varying",
    ):
        return "text", None, None, None
    return "other", None, None, None


def _map_mysql_type(
    data_type: str,
    column_type: str,
    precision: int | None,
    scale: int | None,
) -> tuple[DataType, int | None, int | None, TimeBasis | None]:
    dt = data_type.lower()
    ct = column_type.lower()
    if dt in ("bool", "boolean") or ct.startswith("tinyint(1)") or ct == "bit(1)":
        return "boolean", None, None, None
    if dt in ("tinyint", "smallint", "mediumint", "int", "integer", "bigint", "year"):
        return "integer", None, None, None
    if dt in ("decimal", "numeric"):
        p = int(precision) if precision is not None else None
        s = int(scale) if scale is not None else None
        if p is None:
            p, s = _parse_decimal_args(ct)
        return "decimal", p, s, None
    if dt in ("float", "double", "real"):
        return "decimal", None, None, None
    if dt == "date":
        return "date", None, None, None
    if dt == "timestamp":
        # MySQL TIMESTAMP 按会话时区换算存储，会话固定为 UTC
        return "datetime", None, None, "utc"
    if dt == "datetime":
        return "datetime", None, None, None
    if dt in ("char", "varchar", "tinytext", "text", "mediumtext", "longtext", "enum", "set"):
        return "text", None, None, None
    return "other", None, None, None


def _map_mssql_type(
    type_name: str, precision: int | None, scale: int | None
) -> tuple[DataType, int | None, int | None, TimeBasis | None]:
    t = type_name.lower()
    if t in ("tinyint", "smallint", "int", "bigint"):
        return "integer", None, None, None
    if t in ("decimal", "numeric"):
        return (
            "decimal",
            int(precision) if precision is not None else None,
            int(scale) if scale is not None else None,
            None,
        )
    if t == "money":
        return "decimal", 19, 4, None
    if t == "smallmoney":
        return "decimal", 10, 4, None
    if t in ("float", "real"):
        return "decimal", None, None, None
    if t == "bit":
        return "boolean", None, None, None
    if t == "date":
        return "date", None, None, None
    if t == "datetimeoffset":
        return "datetime", None, None, "offset"
    if t in ("datetime", "datetime2", "smalldatetime"):
        return "datetime", None, None, None
    if t in ("char", "varchar", "text", "nchar", "nvarchar", "ntext", "sysname"):
        return "text", None, None, None
    return "other", None, None, None


def _map_doris_type(
    data_type: str,
    column_type: str,
    precision: int | None,
    scale: int | None,
) -> tuple[DataType, int | None, int | None, TimeBasis | None]:
    dt = data_type.lower()
    ct = column_type.lower()
    if dt in ("boolean", "bool"):
        return "boolean", None, None, None
    if dt in ("tinyint", "smallint", "int", "integer", "bigint", "largeint"):
        return "integer", None, None, None
    if dt in (
        "decimal",
        "decimalv3",
        "decimal32",
        "decimal64",
        "decimal128",
        "decimal256",
        "numeric",
    ):
        p = int(precision) if precision is not None else None
        s = int(scale) if scale is not None else None
        if p is None:
            p, s = _parse_decimal_args(ct)
        return "decimal", p, s, None
    if dt in ("float", "double"):
        return "decimal", None, None, None
    if dt in ("date", "datev2"):
        return "date", None, None, None
    if dt in ("datetime", "datetimev2"):
        return "datetime", None, None, None
    if dt in ("char", "varchar", "string", "text"):
        return "text", None, None, None
    return "other", None, None, None


# ---------------------------------------------------------------- 四库系统目录读取
def _read_pg(conn: sa.Connection, schemas: tuple[str, ...]) -> RawStructure:
    if schemas:
        schema_clause = "n.nspname = ANY(:schemas)"
        params: dict[str, object] = {"schemas": list(schemas)}
    else:
        schema_clause = (
            "n.nspname NOT IN ('pg_catalog', 'information_schema') "
            "AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp%'"
        )
        params = {}

    table_rows = conn.execute(
        sa.text(
            f"""
            SELECT c.oid, n.nspname AS schema_name, c.relname AS table_name,
                   obj_description(c.oid, 'pg_class') AS comment
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE {schema_clause}
              AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
              AND NOT c.relispartition
              AND has_schema_privilege(n.oid, 'USAGE')
              AND has_table_privilege(c.oid, 'SELECT')
            ORDER BY n.nspname, c.relname
            """
        ),
        params,
    ).fetchall()
    if not table_rows:
        return RawStructure(tables=())

    table_oids = [r[0] for r in table_rows]
    col_rows = conn.execute(
        sa.text(
            """
            SELECT a.attrelid, a.attname,
                   CASE WHEN t.typtype = 'd' THEN bt.typname ELSE t.typname END AS base_type,
                   CASE WHEN t.typtype = 'd' THEN t.typtypmod ELSE a.atttypmod END AS typmod,
                   format_type(a.atttypid, a.atttypmod) AS physical_type,
                   NOT a.attnotnull AS nullable,
                   col_description(a.attrelid, a.attnum) AS comment
            FROM pg_attribute a
            JOIN pg_type t ON t.oid = a.atttypid
            LEFT JOIN pg_type bt ON bt.oid = t.typbasetype AND t.typtype = 'd'
            WHERE a.attrelid = ANY(:oids)
              AND a.attnum > 0
              AND NOT a.attisdropped
            ORDER BY a.attrelid, a.attnum
            """
        ),
        {"oids": table_oids},
    ).fetchall()

    fields_by_oid: dict[int, list[RawField]] = defaultdict(list)
    for oid, name, base_type, typmod, phys_type, nullable, comment in col_rows:
        dtype, prec, scale, basis = _map_pg_type(base_type, typmod, phys_type)
        fields_by_oid[oid].append(
            RawField(
                name=name,
                data_type=dtype,
                physical_type=phys_type,
                precision=prec,
                scale=scale,
                nullable=bool(nullable),
                comment=_clean_comment(comment),
                time_basis=basis,
            )
        )

    con_rows = conn.execute(
        sa.text(
            """
            SELECT con.conrelid, con.contype, con.conname,
                   tns.nspname AS ref_schema, tcl.relname AS ref_table,
                   ARRAY(
                       SELECT a.attname
                       FROM unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord)
                       JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum
                       ORDER BY k.ord
                   ) AS cols,
                   ARRAY(
                       SELECT a.attname
                       FROM unnest(con.confkey) WITH ORDINALITY AS k(attnum, ord)
                       JOIN pg_attribute a ON a.attrelid = con.confrelid AND a.attnum = k.attnum
                       ORDER BY k.ord
                   ) AS ref_cols
            FROM pg_constraint con
            LEFT JOIN pg_class tcl ON tcl.oid = con.confrelid
            LEFT JOIN pg_namespace tns ON tns.oid = tcl.relnamespace
            WHERE con.conrelid = ANY(:oids)
              AND con.contype IN ('p', 'u', 'f')
              AND con.convalidated
            ORDER BY con.conrelid, con.contype, con.conname
            """
        ),
        {"oids": table_oids},
    ).fetchall()

    pks: dict[int, tuple[str, ...]] = {}
    uks: dict[int, list[tuple[str, ...]]] = defaultdict(list)
    fks: dict[int, list[RawForeignKey]] = defaultdict(list)
    for oid, contype, _conname, ref_schema, ref_table, cols, ref_cols in con_rows:
        col_tuple = tuple(cols or ())
        if not col_tuple:
            continue
        if contype == "p":
            pks[oid] = col_tuple
        elif contype == "u":
            if col_tuple not in uks[oid]:
                uks[oid].append(col_tuple)
        elif contype == "f" and ref_table and ref_cols:
            fks[oid].append(
                RawForeignKey(
                    columns=col_tuple,
                    target_schema=ref_schema or "",
                    target_table=ref_table,
                    target_columns=tuple(ref_cols),
                )
            )

    # 同时读取独立的非条件、非表达式唯一索引，避免漏掉未建 UNIQUE 约束的唯一键
    idx_rows = conn.execute(
        sa.text(
            """
            SELECT i.indrelid,
                   ARRAY(
                       SELECT a.attname
                       FROM unnest(i.indkey::int2[]) WITH ORDINALITY AS k(attnum, ord)
                       JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
                       WHERE k.ord <= i.indnkeyatts
                       ORDER BY k.ord
                   ) AS cols
            FROM pg_index i
            WHERE i.indrelid = ANY(:oids)
              AND i.indisunique
              AND NOT i.indisprimary
              AND i.indisvalid
              AND i.indpred IS NULL
              AND i.indexprs IS NULL
            ORDER BY i.indrelid, i.indexrelid
            """
        ),
        {"oids": table_oids},
    ).fetchall()
    for oid, cols in idx_rows:
        col_tuple = tuple(cols or ())
        if col_tuple and col_tuple != pks.get(oid) and col_tuple not in uks[oid]:
            uks[oid].append(col_tuple)

    tables = [
        RawTable(
            schema=schema_name,
            name=table_name,
            fields=tuple(fields_by_oid.get(oid, ())),
            comment=_clean_comment(comment),
            primary_key=pks.get(oid, ()),
            unique_keys=tuple(uks.get(oid, ())),
            foreign_keys=tuple(fks.get(oid, ())),
        )
        for oid, schema_name, table_name, comment in table_rows
    ]
    return RawStructure(tables=tuple(tables))


def _read_mysql(conn: sa.Connection) -> RawStructure:
    table_rows = conn.exec_driver_sql(
        """
        SELECT TABLE_NAME, TABLE_COMMENT
        FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_TYPE IN ('BASE TABLE', 'VIEW')
        ORDER BY TABLE_NAME
        """
    ).fetchall()
    if not table_rows:
        return RawStructure(tables=())

    col_rows = conn.exec_driver_sql(
        """
        SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, COLUMN_TYPE,
               NUMERIC_PRECISION, NUMERIC_SCALE, IS_NULLABLE, COLUMN_COMMENT
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
        ORDER BY TABLE_NAME, ORDINAL_POSITION
        """
    ).fetchall()
    fields_by_table: dict[str, list[RawField]] = defaultdict(list)
    for tname, cname, dtype_raw, col_type, prec, scale, is_null, comment in col_rows:
        dtype, p, s, basis = _map_mysql_type(dtype_raw, col_type, prec, scale)
        fields_by_table[tname].append(
            RawField(
                name=cname,
                data_type=dtype,
                physical_type=col_type,
                precision=p,
                scale=s,
                nullable=str(is_null).upper() == "YES",
                comment=_clean_comment(comment),
                time_basis=basis,
            )
        )

    idx_rows = conn.exec_driver_sql(
        """
        SELECT TABLE_NAME, INDEX_NAME, COLUMN_NAME
        FROM information_schema.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE()
          AND NON_UNIQUE = 0
        ORDER BY TABLE_NAME, INDEX_NAME, SEQ_IN_INDEX
        """
    ).fetchall()
    idx_cols: dict[tuple[str, str], list[str | None]] = defaultdict(list)
    for tname, iname, cname in idx_rows:
        idx_cols[(tname, iname)].append(cname)

    pks: dict[str, tuple[str, ...]] = {}
    uks: dict[str, list[tuple[str, ...]]] = defaultdict(list)
    for (tname, iname), cols in idx_cols.items():
        # 跳过含表达式列（COLUMN_NAME 为空）的函数索引
        if not cols or any(c is None for c in cols):
            continue
        col_tuple = tuple(str(c) for c in cols)
        if iname == "PRIMARY":
            pks[tname] = col_tuple
        elif col_tuple not in uks[tname]:
            uks[tname].append(col_tuple)

    fk_rows = conn.exec_driver_sql(
        """
        SELECT kcu.TABLE_NAME, kcu.CONSTRAINT_NAME, kcu.COLUMN_NAME,
               kcu.REFERENCED_TABLE_NAME, kcu.REFERENCED_COLUMN_NAME
        FROM information_schema.KEY_COLUMN_USAGE kcu
        JOIN information_schema.TABLE_CONSTRAINTS tc
          ON tc.CONSTRAINT_SCHEMA = kcu.CONSTRAINT_SCHEMA
         AND tc.TABLE_NAME = kcu.TABLE_NAME
         AND tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME
        WHERE kcu.TABLE_SCHEMA = DATABASE()
          AND tc.CONSTRAINT_TYPE = 'FOREIGN KEY'
          AND kcu.REFERENCED_TABLE_SCHEMA = DATABASE()
          AND kcu.REFERENCED_TABLE_NAME IS NOT NULL
        ORDER BY kcu.TABLE_NAME, kcu.CONSTRAINT_NAME, kcu.ORDINAL_POSITION
        """
    ).fetchall()
    fk_groups: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)
    for tname, con_name, cname, ref_table, ref_col in fk_rows:
        fk_groups[(tname, con_name)].append((cname, ref_table, ref_col))

    fks: dict[str, list[RawForeignKey]] = defaultdict(list)
    for (tname, _con_name), pairs in fk_groups.items():
        fks[tname].append(
            RawForeignKey(
                columns=tuple(p[0] for p in pairs),
                target_schema="",
                target_table=pairs[0][1],
                target_columns=tuple(p[2] for p in pairs),
            )
        )

    tables = [
        RawTable(
            schema="",
            name=tname,
            fields=tuple(fields_by_table.get(tname, ())),
            comment=_clean_comment(comment),
            primary_key=pks.get(tname, ()),
            unique_keys=tuple(uks.get(tname, ())),
            foreign_keys=tuple(fks.get(tname, ())),
        )
        for tname, comment in table_rows
    ]
    return RawStructure(tables=tuple(tables))


def _format_mssql_physical(type_name: str, max_len: int, prec: int, scale: int) -> str:
    t = type_name.lower()
    if t in ("decimal", "numeric"):
        return f"{t}({prec},{scale})"
    if t in ("nvarchar", "nchar"):
        return f"{t}(max)" if max_len == -1 else f"{t}({max_len // 2})"
    if t in ("varchar", "char", "varbinary", "binary"):
        return f"{t}(max)" if max_len == -1 else f"{t}({max_len})"
    if t in ("datetime2", "datetimeoffset", "time"):
        return f"{t}({scale})"
    return t


def _read_mssql(conn: sa.Connection, schemas: tuple[str, ...]) -> RawStructure:
    if schemas:
        schema_filter = "s.name IN :schemas"
        params: dict[str, object] = {"schemas": list(schemas)}
    else:
        schema_filter = (
            "s.name NOT IN ('sys', 'INFORMATION_SCHEMA', 'guest') AND s.name NOT LIKE 'db[_]%'"
        )
        params = {}

    def _run(sql: str):
        stmt = sa.text(sql)
        if schemas:
            stmt = stmt.bindparams(sa.bindparam("schemas", expanding=True))
        return conn.execute(stmt, params).fetchall()

    table_rows = _run(
        f"""
        SELECT o.object_id, s.name AS schema_name, o.name AS table_name,
               CAST(ep.value AS NVARCHAR(4000)) AS comment
        FROM sys.objects o
        JOIN sys.schemas s ON s.schema_id = o.schema_id
        LEFT JOIN sys.extended_properties ep
          ON ep.major_id = o.object_id AND ep.minor_id = 0 AND ep.class = 1 AND ep.name = 'MS_Description'
        WHERE o.type IN ('U', 'V')
          AND o.is_ms_shipped = 0
          AND {schema_filter}
          AND HAS_PERMS_BY_NAME(QUOTENAME(s.name) + N'.' + QUOTENAME(o.name), 'OBJECT', 'SELECT') = 1
        ORDER BY s.name, o.name
        """
    )
    if not table_rows:
        return RawStructure(tables=())

    allowed_ids = {r[0] for r in table_rows}
    col_rows = _run(
        f"""
        SELECT o.object_id, c.name, COALESCE(base_ty.name, ty.name) AS type_name,
               c.max_length, c.precision, c.scale, c.is_nullable,
               CAST(ep.value AS NVARCHAR(4000)) AS comment
        FROM sys.objects o
        JOIN sys.schemas s ON s.schema_id = o.schema_id
        JOIN sys.columns c ON c.object_id = o.object_id
        JOIN sys.types ty ON ty.user_type_id = c.user_type_id
        LEFT JOIN sys.types base_ty ON base_ty.user_type_id = ty.system_type_id
        LEFT JOIN sys.extended_properties ep
          ON ep.major_id = o.object_id AND ep.minor_id = c.column_id AND ep.class = 1 AND ep.name = 'MS_Description'
        WHERE o.type IN ('U', 'V')
          AND o.is_ms_shipped = 0
          AND {schema_filter}
        ORDER BY o.object_id, c.column_id
        """
    )
    fields_by_oid: dict[int, list[RawField]] = defaultdict(list)
    for oid, cname, type_name, max_len, prec, scale, is_null, comment in col_rows:
        if oid not in allowed_ids:
            continue
        dtype, p, s, basis = _map_mssql_type(type_name, prec, scale)
        fields_by_oid[oid].append(
            RawField(
                name=cname,
                data_type=dtype,
                physical_type=_format_mssql_physical(
                    type_name, int(max_len), int(prec), int(scale)
                ),
                precision=p,
                scale=s,
                nullable=bool(is_null),
                comment=_clean_comment(comment),
                time_basis=basis,
            )
        )

    idx_rows = _run(
        f"""
        SELECT o.object_id, i.name, i.is_primary_key, c.name
        FROM sys.indexes i
        JOIN sys.objects o ON o.object_id = i.object_id
        JOIN sys.schemas s ON s.schema_id = o.schema_id
        JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
        JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
        WHERE o.type IN ('U', 'V')
          AND {schema_filter}
          AND (i.is_primary_key = 1 OR i.is_unique = 1)
          AND i.is_disabled = 0
          AND i.has_filter = 0
          AND ic.is_included_column = 0
        ORDER BY o.object_id, i.is_primary_key DESC, i.name, ic.key_ordinal
        """
    )
    idx_groups: dict[tuple[int, str, bool], list[str]] = defaultdict(list)
    for oid, iname, is_pk, cname in idx_rows:
        if oid in allowed_ids:
            idx_groups[(oid, iname, bool(is_pk))].append(cname)

    pks: dict[int, tuple[str, ...]] = {}
    uks: dict[int, list[tuple[str, ...]]] = defaultdict(list)
    for (oid, _iname, is_pk), cols in idx_groups.items():
        col_tuple = tuple(cols)
        if is_pk:
            pks[oid] = col_tuple
        elif col_tuple not in uks[oid]:
            uks[oid].append(col_tuple)

    fk_rows = _run(
        f"""
        SELECT fk.parent_object_id, fk.name, rs.name, rt.name, c.name, rc.name
        FROM sys.foreign_keys fk
        JOIN sys.tables t ON t.object_id = fk.parent_object_id
        JOIN sys.schemas s ON s.schema_id = t.schema_id
        JOIN sys.tables rt ON rt.object_id = fk.referenced_object_id
        JOIN sys.schemas rs ON rs.schema_id = rt.schema_id
        JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id = fk.object_id
        JOIN sys.columns c ON c.object_id = fkc.parent_object_id AND c.column_id = fkc.parent_column_id
        JOIN sys.columns rc ON rc.object_id = fkc.referenced_object_id AND rc.column_id = fkc.referenced_column_id
        WHERE {schema_filter}
          AND fk.is_disabled = 0
          AND fk.is_not_trusted = 0
        ORDER BY fk.parent_object_id, fk.name, fkc.constraint_column_id
        """
    )
    fk_groups: dict[tuple[int, str], list[tuple[str, str, str, str]]] = defaultdict(list)
    for oid, fk_name, ref_schema, ref_table, cname, ref_col in fk_rows:
        if oid in allowed_ids:
            fk_groups[(oid, fk_name)].append((cname, ref_schema, ref_table, ref_col))

    fks: dict[int, list[RawForeignKey]] = defaultdict(list)
    for (oid, _fk_name), pairs in fk_groups.items():
        fks[oid].append(
            RawForeignKey(
                columns=tuple(p[0] for p in pairs),
                target_schema=pairs[0][1],
                target_table=pairs[0][2],
                target_columns=tuple(p[3] for p in pairs),
            )
        )

    tables = [
        RawTable(
            schema=schema_name,
            name=table_name,
            fields=tuple(fields_by_oid.get(oid, ())),
            comment=_clean_comment(comment),
            primary_key=pks.get(oid, ()),
            unique_keys=tuple(uks.get(oid, ())),
            foreign_keys=tuple(fks.get(oid, ())),
        )
        for oid, schema_name, table_name, comment in table_rows
    ]
    return RawStructure(tables=tuple(tables))


def _read_doris(conn: sa.Connection) -> RawStructure:
    table_rows = conn.exec_driver_sql(
        """
        SELECT TABLE_NAME, TABLE_COMMENT
        FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_TYPE IN ('BASE TABLE', 'VIEW')
        ORDER BY TABLE_NAME
        """
    ).fetchall()
    if not table_rows:
        return RawStructure(tables=())

    col_rows = conn.exec_driver_sql(
        """
        SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, COLUMN_TYPE,
               NUMERIC_PRECISION, NUMERIC_SCALE, IS_NULLABLE, COLUMN_COMMENT, COLUMN_KEY
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
        ORDER BY TABLE_NAME, ORDINAL_POSITION
        """
    ).fetchall()
    fields_by_table: dict[str, list[RawField]] = defaultdict(list)
    pks: dict[str, list[str]] = defaultdict(list)
    for tname, cname, dtype_raw, col_type, prec, scale, is_null, comment, col_key in col_rows:
        dtype, p, s, basis = _map_doris_type(dtype_raw, col_type, prec, scale)
        fields_by_table[tname].append(
            RawField(
                name=cname,
                data_type=dtype,
                physical_type=col_type,
                precision=p,
                scale=s,
                nullable=str(is_null).upper() == "YES",
                comment=_clean_comment(comment),
                time_basis=basis,
            )
        )
        # Doris 的 DUP（Duplicate 模型）键不保证唯一，不能当作声明主键；仅 Unique 模型（UNI/PRI）算主键
        key_mark = (col_key or "").strip().upper()
        if key_mark in ("UNI", "PRI"):
            pks[tname].append(cname)

    tables = [
        RawTable(
            schema="",
            name=tname,
            fields=tuple(fields_by_table.get(tname, ())),
            comment=_clean_comment(comment),
            primary_key=tuple(pks.get(tname, ())),
            unique_keys=(),
            foreign_keys=(),
        )
        for tname, comment in table_rows
    ]
    return RawStructure(tables=tuple(tables))


def read_target_structure(target: Target) -> RawStructure:
    """按给定连接参数读取系统目录结构。"""
    engine = drivers.make_engine(target, pooled=False, read_timeout_s=_INTROSPECT_READ_TIMEOUT_S)
    try:
        with engine.connect() as conn:
            if target.kind == "postgresql":
                conn.exec_driver_sql(f"SET statement_timeout = {_INTROSPECT_READ_TIMEOUT_S * 1000}")
                return _read_pg(conn, target.schemas)
            if target.kind == "mysql":
                conn.exec_driver_sql(
                    f"SET SESSION max_execution_time = {_INTROSPECT_READ_TIMEOUT_S * 1000}"
                )
                return _read_mysql(conn)
            if target.kind == "sqlserver":
                conn.connection.driver_connection.timeout = _INTROSPECT_READ_TIMEOUT_S
                return _read_mssql(conn, target.schemas)
            if target.kind == "doris":
                conn.exec_driver_sql(f"SET query_timeout = {_INTROSPECT_READ_TIMEOUT_S}")
                return _read_doris(conn)
            raise ValueError(f"不支持的数据库类型：{target.kind}")
    except Problem:
        raise
    except Exception as exc:  # noqa: BLE001
        category = drivers.query_failure(target.kind, exc)
        conn_code = drivers.connect_failure(target.kind, exc)
        log.warning(
            "source_read_structure_failed",
            extra={
                "kind": target.kind,
                "category": category,
                "check_code": conn_code,
                "driver_code": drivers.error_code(exc),
                "error_type": type(drivers.original(exc)).__name__,
            },
        )
        if category == "timeout" or conn_code == "TIMEOUT":
            raise Problem("QUERY_TIMEOUT") from None
        raise Problem("SOURCE_UNAVAILABLE") from None
    finally:
        engine.dispose()


def read_structure(source_id: UUID) -> RawStructure:
    """读取数据库来源的表、字段、类型、注释和主外键。Worker 调用，只读系统目录，不读业务数据。

    Doris 的 ``DUP`` 键不保证唯一，不算声明的主键。
    """
    source = (
        DataSource.objects.filter(id=source_id, deleted_at__isnull=True)
        .values("id", "kind")
        .first()
    )
    if source is None:
        raise Problem("NOT_FOUND")
    if source["kind"] not in drivers.DB_KINDS:
        raise Problem("STATE_CONFLICT", "文件来源不支持读取数据库系统目录")
    conn = SourceConnection.objects.filter(source_id=source_id).first()
    if conn is None:
        raise Problem("STATE_CONFLICT", "数据源尚未配置连接参数")
    return read_target_structure(drivers.target_from_connection(source["kind"], conn))
