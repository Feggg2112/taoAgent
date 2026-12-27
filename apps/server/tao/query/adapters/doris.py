"""Doris 3.x 方言适配器（PyMySQL / MySQL 协议）。

方言语义处理要点（见《查询与页面协议 · 适配器负责的方言差异》与《四库实测记录》）：
- 协议走 ``mysql+pymysql``，文本比较原生区分大小写与尾部空格，不加 ``utf8mb4_0900_bin``。
- 文本强转使用 Doris 原生 ``STRING`` 类型，避免定长截断与 ``VARCHAR`` 兼容问题。
- 键校验和：``CAST(CONV(SUBSTRING(MD5(CAST(col AS STRING)), 1, 14), 16, 10) AS DECIMAL(38, 0))``，
  整数与中文 UTF-8 键均与 PostgreSQL / MySQL / SQL Server 逐位相等。
- 每行相除：Doris ``DECIMAL(38,12) / DECIMAL(38,12)`` 标度会缩至 10 位，且向量化执行器可能同时
  求值 ``CASE`` 各分支。本适配器在窄 ``CAST`` 内部加阈值门控（``DECIMAL(24,12)`` →
  ``DECIMAL(26,10)`` → ``DECIMAL(27,8)``），保证常规与大数均无溢出且 ``TRUNCATE(..., 12)``
  精确保留 12 位向零截断商。
- 语句级一致性通过基类 ``build_combined`` / ``split_combined`` 将主查询与基准合并为一条
  ``UNION ALL`` 执行。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from sqlalchemy.dialects import mysql
from sqlalchemy.ext.compiler import compiles

from tao.catalog.resolve import FieldInfo
from tao.query.adapters.base import Adapter, escape_like
from tao.query.tree import QUOTIENT_DIGITS, RuleViolation


class _DorisCastString(sa.ColumnElement):
    """Doris 原生 ``CAST(expr AS STRING)``，支持任意类型且无长度截断。"""

    type = sa.UnicodeText()
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement) -> None:
        self.expr = expr


@compiles(_DorisCastString, "mysql")
def _compile_doris_cast_string(element: _DorisCastString, compiler: Any, **kw: Any) -> str:
    inner = compiler.process(element.expr, **kw)
    return f"CAST({inner} AS STRING)"


class _DorisKeyHash(sa.ColumnElement):
    """Doris MD5 前 14 位十六进制转精确大整数表达式。"""

    type = sa.Numeric(38, 0)
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement) -> None:
        self.expr = expr


@compiles(_DorisKeyHash, "mysql")
def _compile_doris_key_hash(element: _DorisKeyHash, compiler: Any, **kw: Any) -> str:
    inner = compiler.process(element.expr, **kw)
    return f"CAST(CONV(SUBSTRING(MD5(CAST(({inner}) AS STRING)),1,14),16,10) AS DECIMAL(38,0))"


class _DorisRowDiv(sa.ColumnElement):
    """Doris 除零安全且向零截断至 ``QUOTIENT_DIGITS`` 位的十进制除法。"""

    type = sa.Numeric(38, QUOTIENT_DIGITS)
    inherit_cache = True

    def __init__(self, a: sa.ColumnElement, b: sa.ColumnElement) -> None:
        self.a = a
        self.b = b


@compiles(_DorisRowDiv, "mysql")
def _compile_doris_row_div(element: _DorisRowDiv, compiler: Any, **kw: Any) -> str:
    a = compiler.process(element.a, **kw)
    b = compiler.process(element.b, **kw)
    d = QUOTIENT_DIGITS
    a_dec = f"CAST(({a}) AS DECIMAL(38, {d}))"
    b_dec = f"CAST(({b}) AS DECIMAL(38, {d}))"
    # 内层 CASE 门控确保 Doris 向量化执行不会在未命中分支上对超大值做窄 CAST 而溢出
    a_24 = (
        f"CAST(CASE WHEN ABS({a_dec}) < 1000000000000 THEN ({a}) ELSE NULL END AS DECIMAL(24, {d}))"
    )
    b_24 = (
        f"CAST(CASE WHEN ABS({b_dec}) < 1000000000000 THEN ({b}) ELSE NULL END AS DECIMAL(24, {d}))"
    )
    a_26 = f"CAST(CASE WHEN ABS({a_dec}) < 10000000000000000 THEN ({a}) ELSE NULL END AS DECIMAL(26, 10))"
    b_26 = f"CAST(CASE WHEN ABS({b_dec}) < 10000000000000000 THEN ({b}) ELSE NULL END AS DECIMAL(26, 10))"
    a_27 = f"CAST(CASE WHEN ABS({a_dec}) < 10000000000000000000 THEN ({a}) ELSE NULL END AS DECIMAL(27, 8))"
    b_27 = f"CAST(CASE WHEN ABS({b_dec}) < 10000000000000000000 THEN ({b}) ELSE NULL END AS DECIMAL(27, 8))"
    return (
        f"CASE WHEN {b_dec} = 0 THEN NULL "
        f"WHEN ABS({a_dec}) < 1000000000000 AND ABS({b_dec}) < 1000000000000 "
        f"THEN CAST(TRUNCATE({a_24} / NULLIF({b_24}, 0), {d}) AS DECIMAL(38, {d})) "
        f"WHEN ABS({a_dec}) < 10000000000000000 AND ABS({b_dec}) < 10000000000000000 "
        f"THEN CAST(TRUNCATE({a_26} / NULLIF({b_26}, 0), {d}) AS DECIMAL(38, {d})) "
        f"WHEN ABS({a_dec}) < 10000000000000000000 AND ABS({b_dec}) < 10000000000000000000 "
        f"THEN CAST(TRUNCATE({a_27} / NULLIF({b_27}, 0), {d}) AS DECIMAL(38, {d})) "
        f"ELSE CAST(TRUNCATE({a_dec} / NULLIF({b_dec}, 0), {d}) AS DECIMAL(38, {d})) END"
    )


def _tz_offset_str(timezone: str) -> str:
    """把 IANA 时区转成固定偏移文本（如 ``+08:00``），作 ``CONVERT_TZ`` 兜底。"""
    offset = datetime(2026, 1, 1, tzinfo=ZoneInfo(timezone)).utcoffset()
    assert offset is not None
    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    hours, minutes = divmod(abs(total_minutes), 60)
    return f"{sign}{hours:02d}:{minutes:02d}"


class DorisAdapter(Adapter):
    """Doris 3.x 适配器：原生文本严格区分大小写与尾部空格，支持单语句合并一致读取。"""

    kind = "doris"

    def dialect(self) -> sa.engine.Dialect:
        return mysql.dialect()

    def cast_text(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        return _DorisCastString(expr)

    def cast_decimal(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        return sa.cast(expr, sa.Numeric(38, QUOTIENT_DIGITS))

    def key_hash(self, expr: sa.ColumnElement, data_type: str) -> sa.ColumnElement:
        return _DorisKeyHash(expr)

    def row_div(self, a: sa.ColumnElement, b: sa.ColumnElement) -> sa.ColumnElement:
        return _DorisRowDiv(a, b)

    def time_bucket(
        self, expr: sa.ColumnElement, bucket: str, field: FieldInfo, timezone: str
    ) -> sa.ColumnElement:
        ts = expr
        if field.data_type == "datetime" and field.time_basis in ("utc", "offset"):
            ts = sa.func.coalesce(
                sa.func.convert_tz(expr, sa.literal("UTC"), sa.literal(timezone)),
                sa.func.convert_tz(
                    expr, sa.literal("+00:00"), sa.literal(_tz_offset_str(timezone))
                ),
            )
        if bucket == "day":
            return sa.func.date_format(ts, sa.literal("%Y-%m-%d"))
        if bucket == "week":
            # Doris %x-%v 实测与 PostgreSQL IYYY-"W"IW 及 ISO 8601 跨年边界完全一致
            return sa.func.date_format(ts, sa.literal("%x-W%v"))
        if bucket == "month":
            return sa.func.date_format(ts, sa.literal("%Y-%m"))
        if bucket == "quarter":
            return sa.func.concat(
                sa.func.date_format(ts, sa.literal("%Y")),
                sa.literal("-Q"),
                self.cast_text(sa.func.quarter(ts)),
            )
        if bucket == "year":
            return sa.func.date_format(ts, sa.literal("%Y"))
        raise RuleViolation("ENGINE_UNSUPPORTED", f"不支持的时间归并单位：{bucket}")

    def text_search(
        self, expr: sa.ColumnElement, data_type: str, text: str, *, contains: bool
    ) -> sa.ColumnElement:
        as_text = self.cast_text(expr)
        if contains:
            pattern = f"%{escape_like(text)}%"
            return as_text.like(
                sa.bindparam(None, pattern, type_=sa.UnicodeText()),
                escape="\\",
            )
        return as_text == sa.bindparam(None, text, type_=sa.UnicodeText())


__all__ = ["DorisAdapter"]
