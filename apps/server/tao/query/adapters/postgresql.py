"""PostgreSQL 方言适配器（psycopg 3 / PostgreSQL 16）。"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.compiler import compiles

from tao.catalog.resolve import FieldInfo
from tao.query.adapters.base import Adapter, escape_like
from tao.query.tree import QUOTIENT_DIGITS, RuleViolation


class _PGKeyHash(sa.ColumnElement):
    """PostgreSQL MD5 前 14 位十六进制转整数表达式。"""

    type = sa.Numeric(38, 0)
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement) -> None:
        self.expr = expr


@compiles(_PGKeyHash, "postgresql")
def _compile_pg_key_hash(element: _PGKeyHash, compiler: Any, **kw: Any) -> str:
    inner = compiler.process(element.expr, **kw)
    return f"(('x'||substr(md5(({inner})::text),1,14))::bit(56)::bigint)::numeric"


class _PGAtTimeZone(sa.ColumnElement):
    """PostgreSQL ``AT TIME ZONE`` 转换，避免拼 SQL 字符串并保持参数化。"""

    type = sa.DateTime()
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement, tz: str) -> None:
        self.expr = expr
        self.tz_param = sa.bindparam(None, tz, type_=sa.String(), unique=False)


@compiles(_PGAtTimeZone, "postgresql")
def _compile_pg_at_tz(element: _PGAtTimeZone, compiler: Any, **kw: Any) -> str:
    inner = compiler.process(element.expr, **kw)
    tz_param = compiler.process(element.tz_param, **kw)
    return f"({inner} AT TIME ZONE {tz_param})"


_PG_BUCKET_FORMATS = {
    "day": "YYYY-MM-DD",
    "week": 'IYYY-"W"IW',
    "month": "YYYY-MM",
    "quarter": 'YYYY-"Q"Q',
    "year": "YYYY",
}


class PostgreSQLAdapter(Adapter):
    """PostgreSQL 适配器：原生文本比较已区分大小写与尾部空格。"""

    kind = "postgresql"

    def dialect(self) -> sa.engine.Dialect:
        return postgresql.dialect()

    def key_hash(self, expr: sa.ColumnElement, data_type: str) -> sa.ColumnElement:
        return _PGKeyHash(expr)

    def cast_text(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        return sa.cast(expr, sa.Text())

    def cast_decimal(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        return sa.cast(expr, sa.Numeric())

    def any_value_agg(self, expr: sa.ColumnElement, data_type: str) -> sa.ColumnElement:
        # PostgreSQL 不支持 MIN(boolean)，转整数聚合再转回布尔
        if data_type == "boolean":
            return sa.cast(sa.func.min(sa.cast(expr, sa.Integer())), sa.Boolean())
        return sa.func.min(expr)

    def row_div(self, a: sa.ColumnElement, b: sa.ColumnElement) -> sa.ColumnElement:
        return sa.func.trunc(
            self.cast_decimal(a) / sa.func.nullif(self.cast_decimal(b), 0),
            QUOTIENT_DIGITS,
        )

    def time_bucket(
        self, expr: sa.ColumnElement, bucket: str, field: FieldInfo, timezone: str
    ) -> sa.ColumnElement:
        fmt = _PG_BUCKET_FORMATS.get(bucket)
        if fmt is None:
            raise RuleViolation("ENGINE_UNSUPPORTED", f"不支持的时间归并单位：{bucket}")
        ts = expr
        if field.data_type == "datetime":
            if field.time_basis == "utc":
                ts = _PGAtTimeZone(_PGAtTimeZone(expr, "UTC"), timezone)
            elif field.time_basis == "offset":
                ts = _PGAtTimeZone(expr, timezone)
        return sa.func.to_char(ts, sa.literal_column(f"'{fmt}'"))

    def text_search(
        self, expr: sa.ColumnElement, data_type: str, text: str, *, contains: bool
    ) -> sa.ColumnElement:
        as_text = self.cast_text(expr)
        if contains:
            pattern = f"%{escape_like(text)}%"
            return as_text.like(sa.bindparam(None, pattern, type_=sa.UnicodeText()), escape="\\")
        return as_text == sa.bindparam(None, text, type_=sa.UnicodeText())
