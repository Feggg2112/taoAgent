"""SQL Server 2022 方言适配器（mssql-python）。

方言语义处理要点（见《查询与页面协议 · 适配器负责的方言差异》与《四库实测记录》）：
- SQL Server 默认既不区分大小写，又按 ANSI PAD SPACE 规则忽略尾部空格（即使指定
  ``Latin1_General_100_BIN2`` 或 ``Latin1_General_100_BIN2_UTF8`` 也会把 ``'A001'`` 与 ``'A001 '``
  视为相等并在 ``GROUP BY`` / ``COUNT(DISTINCT)`` 中合并）。本适配器在等值比较中同时校验
  ``COLLATE Latin1_General_100_BIN2`` 与 ``DATALENGTH(CAST(... AS NVARCHAR(max)))``，在分组、
  去重计数、排序与范围比较中结合 ``DATALENGTH`` 或 UTF-8 ``VARBINARY(max)``，保证大小写和尾部空格
  均严格区分。
- 键校验和：先转 ``NVARCHAR(max)``，以 ``COLLATE Latin1_General_100_BIN2_UTF8`` 转为 UTF-8
  字节流再转 ``VARBINARY(max)`` 做 ``HASHBYTES('MD5', ...)``，取前 7 字节（14 hex）转整数，
  避免中文键转默认 ``varchar`` 变成 ``?`` 导致碰撞，确保与 PostgreSQL / MySQL / Doris 逐位一致。
- 每行相除：除数为 0 返回 ``NULL``；规避 SQL Server 对 ``decimal(38,12) / decimal(38,12)`` 自动
  降标到 6 位小数的问题，分档保持至少 13 位商小数位再用 ``ROUND(..., 12, 1)`` 向零截断至 12 位。
- 合并语句 ``combined`` 中使用 ``CONVERT(NVARCHAR(max), col, 126)`` 统一转为 ISO-8601 文本并固定
  排序规则，避免 SQL Server ``datetime`` 默认输出英文月份格式及多分支排序规则冲突。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from sqlalchemy.dialects import mssql
from sqlalchemy.ext.compiler import compiles

from tao.catalog.resolve import Catalog, FieldInfo, TableInfo
from tao.query.adapters.base import (
    Adapter,
    BaselineKeyStep,
    StatementSpec,
    _stmt,
    escape_like,
)
from tao.query.tree import (
    QUOTIENT_DIGITS,
    Cond,
    FieldAt,
    Rollup,
    RuleViolation,
    SearchCond,
    Tree,
)

#: 二进制排序规则：严格区分大小写与字符码位
SQLSERVER_BIN_COLLATION = "Latin1_General_100_BIN2"

#: UTF-8 二进制排序规则：把 NVARCHAR 精确编码为 UTF-8 字节流
SQLSERVER_UTF8_COLLATION = "Latin1_General_100_BIN2_UTF8"

#: 常见 IANA 时区到 SQL Server Windows 时区名映射（未命中时回退至固定分钟偏移）
_IANA_TO_WINDOWS_TZ: dict[str, str] = {
    "UTC": "UTC",
    "Etc/UTC": "UTC",
    "Etc/GMT": "UTC",
    "Asia/Shanghai": "China Standard Time",
    "Asia/Chongqing": "China Standard Time",
    "Asia/Harbin": "China Standard Time",
    "Asia/Urumqi": "China Standard Time",
    "Asia/Hong_Kong": "China Standard Time",
    "Asia/Macau": "China Standard Time",
    "Asia/Taipei": "Taipei Standard Time",
    "Asia/Singapore": "Singapore Standard Time",
    "Asia/Tokyo": "Tokyo Standard Time",
    "Asia/Seoul": "Korea Standard Time",
    "Asia/Bangkok": "SE Asia Standard Time",
    "Asia/Jakarta": "SE Asia Standard Time",
    "Asia/Kolkata": "India Standard Time",
    "Asia/Dubai": "Arabian Standard Time",
    "Europe/London": "GMT Standard Time",
    "Europe/Paris": "Romance Standard Time",
    "Europe/Berlin": "W. Europe Standard Time",
    "Europe/Amsterdam": "W. Europe Standard Time",
    "Europe/Zurich": "W. Europe Standard Time",
    "Europe/Moscow": "Russian Standard Time",
    "America/New_York": "Eastern Standard Time",
    "America/Chicago": "Central Standard Time",
    "America/Denver": "Mountain Standard Time",
    "America/Los_Angeles": "Pacific Standard Time",
    "America/Toronto": "Eastern Standard Time",
    "America/Vancouver": "Pacific Standard Time",
    "America/Sao_Paulo": "E. South America Standard Time",
    "Australia/Sydney": "AUS Eastern Standard Time",
    "Pacific/Auckland": "New Zealand Standard Time",
}


class _MSSQLUtf8Varbinary(sa.ColumnElement):
    """将任意表达式按 UTF-8 编码转为 ``VARBINARY(max)``，保留大小写、尾部空格与码位序。"""

    type = sa.LargeBinary()
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement) -> None:
        self.expr = expr


@compiles(_MSSQLUtf8Varbinary, "mssql")
def _compile_mssql_utf8_varbinary(element: _MSSQLUtf8Varbinary, compiler: Any, **kw: Any) -> str:
    inner = compiler.process(element.expr, **kw)
    # SQL Server 2022 对已带显式非 UTF-8 COLLATE 的派生表列直接 COLLATE UTF8 再 CAST VARCHAR
    # 仍可能按库默认非 UTF-8 编码把中文变成 '?'（0x3f）；前置带显式 UTF-8 排序规则的空 VARCHAR(max)
    # 拼接后，可保证表列、子查询聚合列、参数与字面量一律无损编码为精确 UTF-8 字节流。
    return (
        f"CAST(CAST(CAST('' AS VARCHAR(max)) COLLATE {SQLSERVER_UTF8_COLLATION} + "
        f"(CAST(({inner}) AS NVARCHAR(max)) COLLATE {SQLSERVER_UTF8_COLLATION}) "
        "AS VARCHAR(max)) AS VARBINARY(max))"
    )


class _MSSQLKeyHash(sa.ColumnElement):
    """SQL Server 键校验和：UTF-8 ``VARBINARY`` 做 MD5，取前 7 字节转 56 位整数。"""

    type = sa.Numeric(38, 0)
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement) -> None:
        self.expr = expr


@compiles(_MSSQLKeyHash, "mssql")
def _compile_mssql_key_hash(element: _MSSQLKeyHash, compiler: Any, **kw: Any) -> str:
    utf8_bytes = compiler.process(_MSSQLUtf8Varbinary(element.expr), **kw)
    return (
        f"CAST(CAST(SUBSTRING(HASHBYTES('MD5', {utf8_bytes}), 1, 7) AS BIGINT) AS DECIMAL(38, 0))"
    )


class _MSSQLConvertIso(sa.ColumnElement):
    """``CONVERT(NVARCHAR(max), expr, 126)`` 并统一二进制排序规则，供 ``combined`` 无损往返。"""

    type = sa.NVARCHAR(None)
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement) -> None:
        self.expr = expr


@compiles(_MSSQLConvertIso, "mssql")
def _compile_mssql_convert_iso(element: _MSSQLConvertIso, compiler: Any, **kw: Any) -> str:
    inner = compiler.process(element.expr, **kw)
    return f"CONVERT(NVARCHAR(max), {inner}, 126) COLLATE {SQLSERVER_BIN_COLLATION}"


class _MSSQLConvertDateStyle(sa.ColumnElement):
    """``CONVERT(NVARCHAR(n), expr, style)``，用于把日期时间格式化为标准周期文本。"""

    type = sa.NVARCHAR(32)
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement, length: int, style: int) -> None:
        self.expr = expr
        self.length = length
        self.style = style


@compiles(_MSSQLConvertDateStyle, "mssql")
def _compile_mssql_convert_date_style(
    element: _MSSQLConvertDateStyle, compiler: Any, **kw: Any
) -> str:
    inner = compiler.process(element.expr, **kw)
    return f"CONVERT(NVARCHAR({element.length}), {inner}, {element.style})"


class _MSSQLAtTimeZone(sa.ColumnElement):
    """SQL Server ``AT TIME ZONE`` 时区转换（参数化绑定 Windows 时区名）。"""

    type = sa.DateTime()
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement, win_tz: str) -> None:
        self.expr = expr
        self.tz_param = sa.bindparam(None, win_tz, type_=sa.NVARCHAR(128), unique=False)


@compiles(_MSSQLAtTimeZone, "mssql")
def _compile_mssql_at_tz(element: _MSSQLAtTimeZone, compiler: Any, **kw: Any) -> str:
    inner = compiler.process(element.expr, **kw)
    tz_param = compiler.process(element.tz_param, **kw)
    return f"({inner} AT TIME ZONE {tz_param})"


class _MSSQLDatePart(sa.ColumnElement):
    """SQL Server ``DATEPART(keyword, expr)``，周期关键字不加引号。"""

    type = sa.Integer()
    inherit_cache = True

    def __init__(self, part: str, expr: sa.ColumnElement) -> None:
        self.part = part
        self.expr = expr


@compiles(_MSSQLDatePart, "mssql")
def _compile_mssql_datepart(element: _MSSQLDatePart, compiler: Any, **kw: Any) -> str:
    inner = compiler.process(element.expr, **kw)
    return f"DATEPART({element.part}, {inner})"


class _MSSQLDateAddMinute(sa.ColumnElement):
    """SQL Server ``DATEADD(MINUTE, offset, expr)``，作未映射时区的固定偏移兜底。"""

    type = sa.DateTime()
    inherit_cache = True

    def __init__(self, minutes: int, expr: sa.ColumnElement) -> None:
        self.minutes = sa.bindparam(None, minutes, type_=sa.Integer(), unique=False)
        self.expr = expr


@compiles(_MSSQLDateAddMinute, "mssql")
def _compile_mssql_dateadd_minute(element: _MSSQLDateAddMinute, compiler: Any, **kw: Any) -> str:
    mins = compiler.process(element.minutes, **kw)
    inner = compiler.process(element.expr, **kw)
    return f"DATEADD(MINUTE, {mins}, {inner})"


class _MSSQLRowDiv(sa.ColumnElement):
    """SQL Server 除零安全且向零截断至 ``QUOTIENT_DIGITS`` 位的十进制除法。"""

    type = sa.Numeric(38, QUOTIENT_DIGITS)
    inherit_cache = True

    def __init__(self, a: sa.ColumnElement, b: sa.ColumnElement) -> None:
        self.a = a
        self.b = b


@compiles(_MSSQLRowDiv, "mssql")
def _compile_mssql_row_div(element: _MSSQLRowDiv, compiler: Any, **kw: Any) -> str:
    a = compiler.process(element.a, **kw)
    b = compiler.process(element.b, **kw)
    d = QUOTIENT_DIGITS
    # SQL Server 对 decimal(38,12)/decimal(38,12) 会把商标度压到 6 位。
    # 用 TRY_CAST 分档优先走 decimal(24,12)（商标度 14 位）与 decimal(25,6)（商标度 13 位），
    # 再用 ROUND(..., 12, 1) 向零截断并每支各自转回 DECIMAL(38,12) 防止 CASE 降标。
    return (
        f"CASE WHEN CAST(({b}) AS DECIMAL(38, {d})) = 0 THEN NULL "
        f"WHEN TRY_CAST(({a}) AS DECIMAL(24, {d})) IS NOT NULL "
        f"AND TRY_CAST(({b}) AS DECIMAL(24, {d})) IS NOT NULL "
        f"AND TRY_CAST(({b}) AS DECIMAL(24, {d})) <> 0 "
        f"THEN CAST(ROUND(TRY_CAST(({a}) AS DECIMAL(24, {d})) "
        f"/ NULLIF(TRY_CAST(({b}) AS DECIMAL(24, {d})), 0), {d}, 1) AS DECIMAL(38, {d})) "
        f"WHEN TRY_CAST(({a}) AS DECIMAL(25, 6)) IS NOT NULL "
        f"AND TRY_CAST(({b}) AS DECIMAL(25, 6)) IS NOT NULL "
        f"AND TRY_CAST(({b}) AS DECIMAL(25, 6)) <> 0 "
        f"THEN CAST(ROUND(TRY_CAST(({a}) AS DECIMAL(25, 6)) "
        f"/ NULLIF(TRY_CAST(({b}) AS DECIMAL(25, 6)), 0), {d}, 1) AS DECIMAL(38, {d})) "
        f"ELSE CAST(ROUND(CAST(({a}) AS DECIMAL(38, {d})) "
        f"/ NULLIF(CAST(({b}) AS DECIMAL(38, {d})), 0), {d}, 1) AS DECIMAL(38, {d})) END"
    )


def _tz_offset_minutes(timezone: str) -> int:
    offset = datetime(2026, 1, 1, tzinfo=ZoneInfo(timezone)).utcoffset()
    assert offset is not None
    return int(offset.total_seconds() // 60)


class SQLServerAdapter(Adapter):
    """SQL Server 2022 适配器：完整实现精确文本、UTF-8 MD5 校验和、截断除法与周期归并。"""

    kind = "sqlserver"

    def dialect(self) -> sa.engine.Dialect:
        return mssql.dialect()

    def _text_datalength(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        """统一转 ``NVARCHAR(max)`` 后取字节长度，避免 ``varchar`` 与 ``nvarchar`` 混比失真。"""
        return sa.func.datalength(sa.cast(expr, sa.NVARCHAR(None)))

    def text_expr(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        return sa.collate(expr, SQLSERVER_BIN_COLLATION)

    def cast_text(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        # 显式使用 NVARCHAR(max)，避免 sa.UnicodeText() 在 mssql 下编为已废弃的 NTEXT
        return sa.cast(expr, sa.NVARCHAR(None))

    def combine_cast(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        return _MSSQLConvertIso(expr)

    def cast_decimal(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        return sa.cast(expr, sa.Numeric(38, QUOTIENT_DIGITS))

    def key_hash(self, expr: sa.ColumnElement, data_type: str) -> sa.ColumnElement:
        return _MSSQLKeyHash(expr)

    def row_div(self, a: sa.ColumnElement, b: sa.ColumnElement) -> sa.ColumnElement:
        return _MSSQLRowDiv(a, b)

    def any_value_agg(self, expr: sa.ColumnElement, data_type: str) -> sa.ColumnElement:
        # SQL Server 不支持 MIN(bit)，先转整数聚合再转回布尔
        if data_type == "boolean":
            return sa.cast(sa.func.min(sa.cast(expr, sa.Integer())), sa.Boolean())
        return sa.func.min(self.text_expr_if_text(expr, data_type))

    def concat_text(self, *parts: sa.ColumnElement) -> sa.ColumnElement:
        # SQL Server CONCAT 要求至少 2 个参数
        if not parts:
            return sa.literal("", sa.NVARCHAR(None))
        if len(parts) == 1:
            return self.cast_text(parts[0])
        return sa.func.concat(*parts)

    def char_length(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        # SQL Server 无 CHAR_LENGTH 且 LEN 忽略尾部空格，用 NVARCHAR(max) 字节数除以 2 精确计长
        return self._text_datalength(expr) / 2

    def eq_expr(self, left: sa.ColumnElement, right: Any, data_type: str) -> sa.ColumnElement:
        if data_type == "text":
            rhs = (
                right
                if isinstance(right, sa.ColumnElement)
                else sa.bindparam(None, right, type_=sa.NVARCHAR(None))
            )
            return sa.and_(
                self.text_expr(left) == self.text_expr(rhs),
                self._text_datalength(left) == self._text_datalength(rhs),
            )
        return left == right

    def distinct_key_count(self, cols: Sequence[tuple[sa.ColumnElement, str]]) -> sa.ColumnElement:
        if len(cols) == 1:
            col, dtype = cols[0]
            target = _MSSQLUtf8Varbinary(col) if dtype == "text" else col
            return sa.func.count(sa.distinct(target))
        any_null = sa.or_(*(c.is_(None) for c, _ in cols))
        encoded = sa.case(
            (any_null, sa.null()),
            else_=_MSSQLUtf8Varbinary(self.canonical_key(cols)),
        )
        return sa.func.count(sa.distinct(encoded))

    def cond_expr(
        self,
        cond: Cond | SearchCond,
        resolve_col: Callable[[FieldAt], sa.ColumnElement],
    ) -> sa.ColumnElement:
        if isinstance(cond, SearchCond) or cond.op in ("never", "is_null", "not_null"):
            return super().cond_expr(cond, resolve_col)
        dtype = cond.column.field.data_type
        if dtype != "text":
            return super().cond_expr(cond, resolve_col)

        raw_col = resolve_col(cond.column)
        op = cond.op
        vals = cond.values
        if op == "eq":
            return self.eq_expr(raw_col, vals[0], "text")
        if op == "ne":
            return sa.not_(self.eq_expr(raw_col, vals[0], "text"))
        if op == "in":
            if not vals:
                return sa.false()
            if len(vals) == 1:
                return self.eq_expr(raw_col, vals[0], "text")
            return _MSSQLUtf8Varbinary(raw_col).in_(
                [_MSSQLUtf8Varbinary(sa.bindparam(None, v, type_=sa.NVARCHAR(None))) for v in vals]
            )
        if op == "not_in":
            if not vals:
                return sa.true()
            if len(vals) == 1:
                inner = self.eq_expr(raw_col, vals[0], "text")
            else:
                inner = _MSSQLUtf8Varbinary(raw_col).in_(
                    [
                        _MSSQLUtf8Varbinary(sa.bindparam(None, v, type_=sa.NVARCHAR(None)))
                        for v in vals
                    ]
                )
            return sa.or_(raw_col.is_(None), sa.not_(inner))
        bin_col = _MSSQLUtf8Varbinary(raw_col)
        if op == "between":
            v0 = _MSSQLUtf8Varbinary(sa.bindparam(None, vals[0], type_=sa.NVARCHAR(None)))
            v1 = _MSSQLUtf8Varbinary(sa.bindparam(None, vals[1], type_=sa.NVARCHAR(None)))
            return sa.and_(bin_col >= v0, bin_col <= v1)
        rhs = _MSSQLUtf8Varbinary(sa.bindparam(None, vals[0], type_=sa.NVARCHAR(None)))
        if op == "gt":
            return bin_col > rhs
        if op == "ge":
            return bin_col >= rhs
        if op == "lt":
            return bin_col < rhs
        if op == "le":
            return bin_col <= rhs
        raise RuleViolation("ENGINE_UNSUPPORTED", f"不支持的条件运算：{op}")

    def nulls_last_order(
        self, expr: sa.ColumnElement, data_type: str, *, desc: bool
    ) -> tuple[sa.ColumnElement, sa.ColumnElement]:
        null_flag = sa.case((expr.is_(None), 1), else_=0).asc()
        val_expr = _MSSQLUtf8Varbinary(expr) if data_type == "text" else expr
        return (null_flag, val_expr.desc() if desc else val_expr.asc())

    def keyset_after(
        self,
        sort_cols: Sequence[tuple[sa.ColumnElement, str, bool]],
        cursor: Sequence[Any],
    ) -> sa.ColumnElement:
        branches: list[sa.ColumnElement] = []
        prefix_eq: list[sa.ColumnElement] = []
        for (raw_col, dtype, is_desc), val in zip(sort_cols, cursor, strict=True):
            if val is None:
                prefix_eq.append(raw_col.is_(None))
                continue
            if dtype == "text":
                col = _MSSQLUtf8Varbinary(raw_col)
                rhs = _MSSQLUtf8Varbinary(sa.bindparam(None, val, type_=sa.NVARCHAR(None)))
            else:
                col = raw_col
                rhs = val
            after_here = (
                sa.or_(col < rhs, raw_col.is_(None))
                if is_desc
                else sa.or_(col > rhs, raw_col.is_(None))
            )
            branches.append(sa.and_(*prefix_eq, after_here) if prefix_eq else after_here)
            prefix_eq.append(col == rhs)
        return sa.or_(*branches) if branches else sa.false()

    def text_search(
        self, expr: sa.ColumnElement, data_type: str, text: str, *, contains: bool
    ) -> sa.ColumnElement:
        as_text = self.cast_text(expr)
        if contains:
            pattern = f"%{escape_like(text)}%"
            return self.text_expr(as_text).like(
                self.text_expr(sa.bindparam(None, pattern, type_=sa.NVARCHAR(None))),
                escape="\\",
            )
        return self.eq_expr(as_text, text, "text")

    def time_bucket(
        self, expr: sa.ColumnElement, bucket: str, field: FieldInfo, timezone: str
    ) -> sa.ColumnElement:
        ts = expr
        if field.data_type == "datetime" and field.time_basis in ("utc", "offset"):
            win_tz = _IANA_TO_WINDOWS_TZ.get(timezone)
            if win_tz is not None:
                if field.time_basis == "utc":
                    base_dt = sa.cast(expr, mssql.DATETIME2())
                    ts = sa.cast(
                        _MSSQLAtTimeZone(_MSSQLAtTimeZone(base_dt, "UTC"), win_tz),
                        mssql.DATETIME2(),
                    )
                else:
                    ts = sa.cast(_MSSQLAtTimeZone(expr, win_tz), mssql.DATETIME2())
            else:
                # 未在静态映射表的 IANA 时区回退固定偏移
                base_dt = sa.cast(expr, mssql.DATETIME2())
                ts = _MSSQLDateAddMinute(_tz_offset_minutes(timezone), base_dt)

        if bucket == "day":
            return _MSSQLConvertDateStyle(ts, 10, 23)
        if bucket == "week":
            # 与 @@DATEFIRST 无关的 ISO 8601 周年：仅 1 月 ISO 周 >=52 属上年、12 月 ISO 周 =1 属次年
            iso_week = _MSSQLDatePart("ISO_WEEK", ts)
            cal_year = _MSSQLDatePart("YEAR", ts)
            cal_month = _MSSQLDatePart("MONTH", ts)
            iso_year = sa.case(
                (sa.and_(cal_month == 1, iso_week >= 52), cal_year - 1),
                (sa.and_(cal_month == 12, iso_week == 1), cal_year + 1),
                else_=cal_year,
            )
            year_txt = sa.func.right(
                sa.literal("0000", sa.NVARCHAR(4)) + sa.cast(iso_year, sa.NVARCHAR(4)),
                4,
            )
            week_txt = sa.func.right(
                sa.literal("00", sa.NVARCHAR(2)) + sa.cast(iso_week, sa.NVARCHAR(2)),
                2,
            )
            return sa.func.concat(year_txt, sa.literal("-W", sa.NVARCHAR(2)), week_txt)
        if bucket == "month":
            return _MSSQLConvertDateStyle(ts, 7, 23)
        if bucket == "quarter":
            return sa.func.concat(
                _MSSQLConvertDateStyle(ts, 4, 23),
                sa.literal("-Q", sa.NVARCHAR(2)),
                sa.cast(_MSSQLDatePart("QUARTER", ts), sa.NVARCHAR(1)),
            )
        if bucket == "year":
            return _MSSQLConvertDateStyle(ts, 4, 23)
        raise RuleViolation("ENGINE_UNSUPPORTED", f"不支持的时间归并单位：{bucket}")

    # ------------------------------------------------------------ 分组与去重尾部空格补齐
    def _append_text_datalength_group_by(
        self, spec: StatementSpec, text_positions: Sequence[int]
    ) -> StatementSpec:
        """为指定文本分组位补齐 ``DATALENGTH`` 分组项，防止 ``'A001'`` 与 ``'A001 '`` 被合并。"""
        if not text_positions:
            return spec
        stmt = spec.statement.select
        assert isinstance(stmt, sa.Select)
        existing = list(stmt._group_by_clauses)
        extras = [
            self._text_datalength(existing[pos]) for pos in text_positions if pos < len(existing)
        ]
        if not extras:
            return spec
        updated = stmt.group_by(*extras)
        return StatementSpec(
            _stmt(spec.statement.name, updated, max_rows=spec.statement.max_rows),
            spec.schema,
        )

    def _text_dim_positions(self, tree: Tree) -> list[int]:
        return [
            di
            for di, dim in enumerate(tree.dims)
            if not dim.bucket and dim.column.field.data_type == "text"
        ]

    def _text_grain_positions(self, tree: Tree) -> list[int]:
        return [gi for gi, g in enumerate(tree.grain) if g.data_type == "text"]

    def _keymap_subquery(
        self,
        table: TableInfo,
        key_fields: Sequence[FieldInfo],
        extra_fields: Sequence[FieldInfo],
        alias: str,
    ) -> Any:
        t = self.table_ref(table).alias(f"{alias}_t")
        seen: set[str] = {f.id for f in key_fields}
        pick: list[sa.ColumnElement] = [
            self.text_expr_if_text(t.c[f.physical_name], f.data_type).label(f"k_{i}")
            for i, f in enumerate(key_fields)
        ]
        for ef in extra_fields:
            if ef.id in seen:
                continue
            seen.add(ef.id)
            pick.append(self.any_value_agg(t.c[ef.physical_name], ef.data_type).label(ef.id))
        pick.append(sa.func.count().label("_n"))
        group_cols: list[sa.ColumnElement] = []
        for f in key_fields:
            col = t.c[f.physical_name]
            group_cols.append(self.text_expr_if_text(col, f.data_type))
            if f.data_type == "text":
                group_cols.append(self._text_datalength(col))
        return sa.select(*pick).select_from(t).group_by(*group_cols).subquery(alias)

    def _fix_text_count_distinct(
        self, spec: StatementSpec, text_cd_labels: set[str]
    ) -> StatementSpec:
        """把文本列的 ``COUNT(DISTINCT col)`` 改按 UTF-8 ``VARBINARY(max)`` 去重，区分尾部空格。"""
        if not text_cd_labels:
            return spec
        stmt = spec.statement.select
        assert isinstance(stmt, sa.Select)
        new_cols = []
        changed = False
        for col in stmt._raw_columns:
            if (
                isinstance(col, sa.Label)
                and col.name in text_cd_labels
                and isinstance(col.element, sa.sql.functions.FunctionElement)
                and len(col.element.clauses.clauses) == 1
                and isinstance(col.element.clauses.clauses[0], sa.sql.elements.UnaryExpression)
            ):
                inner_expr = col.element.clauses.clauses[0].element
                new_cols.append(
                    sa.func.count(sa.distinct(_MSSQLUtf8Varbinary(inner_expr))).label(col.name)
                )
                changed = True
            else:
                new_cols.append(col)
        if not changed:
            return spec
        updated = stmt.with_only_columns(*new_cols, maintain_column_froms=True)
        return StatementSpec(
            _stmt(spec.statement.name, updated, max_rows=spec.statement.max_rows),
            spec.schema,
        )

    def build_aggregate_main(
        self,
        tree: Tree,
        used_rollups: Sequence[Rollup],
        *,
        grouped: bool,
        name: str,
        prefix: str,
    ) -> StatementSpec:
        spec = super().build_aggregate_main(
            tree, used_rollups, grouped=grouped, name=name, prefix=prefix
        )
        text_cd = {
            f"m_{mi}"
            for mi, metric in enumerate(tree.metrics)
            if metric.agg == "count_distinct"
            and metric.value is not None
            and metric.value.type == "text"
        }
        spec = self._fix_text_count_distinct(spec, text_cd)
        if not grouped:
            return spec
        return self._append_text_datalength_group_by(spec, self._text_dim_positions(tree))

    def build_aggregate_baseline_base(
        self,
        tree: Tree,
        base_identity: tuple[FieldInfo, ...],
        lookup_key_steps: Any,
        base_metrics: Sequence[tuple[int, str, Any, Any]],
        *,
        grouped: bool,
        name: str,
        prefix: str,
    ) -> StatementSpec:
        spec = super().build_aggregate_baseline_base(
            tree,
            base_identity,
            lookup_key_steps,
            base_metrics,
            grouped=grouped,
            name=name,
            prefix=prefix,
        )
        text_cd = {
            f"bm_{slot_idx}"
            for slot_idx, agg, v_node, _ in base_metrics
            if agg == "count_distinct" and v_node is not None and v_node.type == "text"
        }
        spec = self._fix_text_count_distinct(spec, text_cd)
        if not grouped:
            return spec
        return self._append_text_datalength_group_by(spec, self._text_dim_positions(tree))

    def build_aggregate_baseline_rollup(
        self,
        tree: Tree,
        ru: Rollup,
        ru_key_steps: tuple[BaselineKeyStep, ...],
        base_identity: tuple[FieldInfo, ...],
        lookup_key_steps: Any,
        *,
        name: str,
        prefix: str,
    ) -> tuple[StatementSpec, StatementSpec]:
        group_spec, orphan_spec = super().build_aggregate_baseline_rollup(
            tree,
            ru,
            ru_key_steps,
            base_identity,
            lookup_key_steps,
            name=name,
            prefix=prefix,
        )
        return (
            self._append_text_datalength_group_by(group_spec, self._text_dim_positions(tree)),
            orphan_spec,
        )

    def _build_baseline_rollup_by_key(
        self,
        tree: Tree,
        ru: Rollup,
        ru_key_steps: tuple[BaselineKeyStep, ...],
        lookup_key_steps: Any,
        *,
        name: str,
        prefix: str,
        limit_rows: int,
    ) -> tuple[StatementSpec, StatementSpec]:
        ru_spec, orphan_spec = super()._build_baseline_rollup_by_key(
            tree,
            ru,
            ru_key_steps,
            lookup_key_steps,
            name=name,
            prefix=prefix,
            limit_rows=limit_rows,
        )
        return (
            self._append_text_datalength_group_by(ru_spec, self._text_grain_positions(tree)),
            orphan_spec,
        )

    def _build_detail_baseline_rollup_page(
        self,
        tree: Tree,
        ru: Rollup,
        ru_key_steps: tuple[BaselineKeyStep, ...],
        base_identity: tuple[FieldInfo, ...],
        lookup_key_steps: Any,
        sort_sources: Sequence[tuple[FieldAt, bool]],
        page_size: int,
        position: Sequence[Any] | None,
        *,
        name: str,
        prefix: str,
    ) -> tuple[StatementSpec, StatementSpec]:
        ru_spec, orphan_spec = super()._build_detail_baseline_rollup_page(
            tree,
            ru,
            ru_key_steps,
            base_identity,
            lookup_key_steps,
            sort_sources,
            page_size,
            position,
            name=name,
            prefix=prefix,
        )
        return (
            self._append_text_datalength_group_by(ru_spec, self._text_grain_positions(tree)),
            orphan_spec,
        )

    def build_members(self, tree: Tree, target: FieldAt, keyword: str | None) -> Any:
        """成员筛选候选值：用 ``GROUP BY`` + ``DATALENGTH`` 避免 SQL Server ``DISTINCT`` 吞掉尾部空格。"""
        from tao.common.limits import MEMBERS_MAX

        b = self.table_ref(tree.base).alias("mem_b")
        env: dict[str, Any] = {"base": b}
        src: Any = b
        needed_lookups = set()
        if target.at != "base":
            needed_lookups.add(target.at)
        for cond in tree.filters:
            if isinstance(cond, Cond) and cond.column.at != "base":
                needed_lookups.add(cond.column.at)
            elif isinstance(cond, SearchCond):
                for c in cond.columns:
                    if c.at != "base":
                        needed_lookups.add(c.at)
        for lk_id in sorted(needed_lookups):
            lk = tree.lookups[lk_id]
            cur = b
            for si, step in enumerate(lk.steps):
                nxt = self.table_ref(step.right).alias(f"mem_{lk_id}_{si}")
                src = src.outerjoin(nxt, self.join_on(cur, nxt, step.pairs))
                cur = nxt
            env[lk_id] = cur

        def resolve_col(col: FieldAt) -> sa.ColumnElement:
            return env[col.at].c[col.field.physical_name]

        raw_target = resolve_col(target)
        as_text = self.text_expr(self.cast_text(raw_target))
        dl = self._text_datalength(raw_target)
        where: list[sa.ColumnElement] = [raw_target.is_not(None)]
        for cond in tree.filters:
            where.append(self.cond_expr(cond, resolve_col))
        if keyword:
            where.append(
                self.text_search(raw_target, target.field.data_type, keyword, contains=True)
            )
        stmt = (
            sa.select(as_text.label("item"))
            .select_from(src)
            .where(*where)
            .group_by(as_text, dl)
            .order_by(as_text.asc(), dl.asc())
            .limit(MEMBERS_MAX + 1)
        )
        return _stmt("members", stmt, max_rows=MEMBERS_MAX + 1)

    def build_match_stats(
        self, catalog: Catalog, pairs: Sequence[tuple[str, str]], samples: int
    ) -> list[Any]:
        """关系匹配率统计：把 ``EXISTS`` 放到派生表内，规避 SQL Server 禁止聚合内含子查询的限制。"""
        stmts = super().build_match_stats(catalog, pairs, samples)
        from_fields = [catalog.field(a) for a, _ in pairs]
        to_fields = [catalog.field(b) for _, b in pairs]
        f_list = [f for f in from_fields if f is not None]
        t_list = [f for f in to_fields if f is not None]
        from_table = catalog.tables[f_list[0].table_id]
        to_table = catalog.tables[t_list[0].table_id]

        ft = self.table_ref(from_table).alias("ms_from")
        tt = self.table_ref(to_table).alias("ms_to")
        from_cols = [(ft.c[f.physical_name], f.data_type) for f in f_list]
        from_any_null = sa.or_(*(c.is_(None) for c, _ in from_cols))
        join_pred = self.join_on(ft, tt, list(zip(f_list, t_list, strict=True)))
        matched_exists = sa.exists(sa.select(sa.literal(1)).select_from(tt).where(join_pred))

        flags = (
            sa.select(
                sa.case((sa.and_(sa.not_(from_any_null), matched_exists), 1), else_=0).label(
                    "_matched"
                ),
                sa.case((from_any_null, 1), else_=0).label("_is_null"),
            )
            .select_from(ft)
            .subquery("ms_flags")
        )
        summary = sa.select(
            sa.func.count().label("from_rows"),
            sa.func.coalesce(sa.func.sum(flags.c._matched), 0).label("matched_rows"),
            sa.func.coalesce(sa.func.sum(flags.c._is_null), 0).label("null_keys"),
        ).select_from(flags)
        stmts[0] = _stmt("match_summary", summary, max_rows=1)
        return stmts

    def _build_main_kept_and_rollups(
        self,
        tree: Tree,
        used_rollups: Sequence[Rollup],
        extra_field_ats: Sequence[FieldAt],
        lookup_presence_ids: Sequence[str],
        *,
        prefix: str,
        include_dims: bool,
    ) -> tuple[Any, dict[str, str], dict[str, str], dict[str, str], dict[str, Any]]:
        """当基表粒度含文本列时，预汇总 CTE 同步按 ``DATALENGTH`` 分组并用 UTF-8 二进制过滤，避免尾部空格串组。"""
        if not used_rollups or not any(g.data_type == "text" for g in tree.grain):
            return super()._build_main_kept_and_rollups(
                tree,
                used_rollups,
                extra_field_ats,
                lookup_presence_ids,
                prefix=prefix,
                include_dims=include_dims,
            )

        out_from, field_aliases, presence_aliases, _, meta = super()._build_main_kept_and_rollups(
            tree,
            (),
            extra_field_ats,
            lookup_presence_ids,
            prefix=prefix,
            include_dims=include_dims,
        )
        kept = meta["kept"]
        measure_ctes: dict[str, Any] = {}
        measure_cols: dict[str, str] = {}

        for rui, ru in enumerate(used_rollups):
            f_tbl = self.table_ref(ru.table).alias(f"{prefix}rf_{rui}")
            ru_src: Any = f_tbl
            cur = f_tbl
            for si, step in enumerate(ru.steps[:-1]):
                nxt = self.table_ref(step.right).alias(f"{prefix}rs_{rui}_{si}")
                ru_src = ru_src.join(nxt, self.join_on(cur, nxt, step.pairs))
                cur = nxt
            last_step = ru.steps[-1]
            base_to_left = {fb.id: cur.c[fa.physical_name] for fa, fb in last_step.pairs}
            ru_key_cols = [base_to_left[g.id] for g in tree.grain]

            ru_pick: list[sa.ColumnElement] = [
                self.text_expr_if_text(kc, g.data_type).label(f"k_{gi}")
                for gi, (kc, g) in enumerate(zip(ru_key_cols, tree.grain, strict=True))
            ]
            for mi, ms in enumerate(ru.measures):
                m_alias = f"m_{mi}"
                measure_cols[ms.id] = m_alias
                if ms.agg == "count_rows":
                    agg_expr = sa.func.count()
                else:
                    assert ms.field is not None
                    col_e = f_tbl.c[ms.field.physical_name]
                    agg_expr = {
                        "sum": sa.func.sum(col_e),
                        "min": sa.func.min(col_e),
                        "max": sa.func.max(col_e),
                    }[ms.agg]
                ru_pick.append(agg_expr.label(m_alias))

            ru_where: list[sa.ColumnElement] = [
                self.cond_expr(rf, lambda fa, _f=f_tbl: _f.c[fa.field.physical_name])
                for rf in ru.filters
            ]
            if len(tree.grain) == 1 and tree.grain[0].data_type == "text":
                ru_where.append(
                    _MSSQLUtf8Varbinary(ru_key_cols[0]).in_(
                        sa.select(_MSSQLUtf8Varbinary(kept.c.k_0))
                    )
                )
            else:
                exists_preds = [
                    self.eq_expr(kc, kept.c[f"k_{gi}"], g.data_type)
                    for gi, (kc, g) in enumerate(zip(ru_key_cols, tree.grain, strict=True))
                ]
                ru_where.append(sa.exists(sa.select(sa.literal(1)).where(*exists_preds)))

            group_keys: list[sa.ColumnElement] = []
            for kc, g in zip(ru_key_cols, tree.grain, strict=True):
                group_keys.append(self.text_expr_if_text(kc, g.data_type))
                if g.data_type == "text":
                    group_keys.append(self._text_datalength(kc))

            ru_cte = (
                sa.select(*ru_pick)
                .select_from(ru_src)
                .where(*ru_where)
                .group_by(*group_keys)
                .cte(f"{prefix}ru_{rui}")
            )
            join_preds = [
                self.eq_expr(ru_cte.c[f"k_{gi}"], kept.c[f"k_{gi}"], g.data_type)
                for gi, g in enumerate(tree.grain)
            ]
            out_from = out_from.outerjoin(
                ru_cte, sa.and_(*join_preds) if len(join_preds) > 1 else join_preds[0]
            )
            for ms in ru.measures:
                measure_ctes[ms.id] = ru_cte

        return (
            out_from,
            field_aliases,
            presence_aliases,
            measure_cols,
            {"kept": kept, "measure_ctes": measure_ctes},
        )


#: 兼容驼峰别名
SqlServerAdapter = SQLServerAdapter

__all__ = [
    "SQLSERVER_BIN_COLLATION",
    "SQLSERVER_UTF8_COLLATION",
    "SQLServerAdapter",
    "SqlServerAdapter",
]
