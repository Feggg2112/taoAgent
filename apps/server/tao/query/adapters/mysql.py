"""MySQL 8.4 方言适配器（PyMySQL）。"""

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

#: MySQL 8.0+ 二进制排序规则，NO PAD 语义同时区分大小写与尾部空格
MYSQL_BIN_COLLATION = "utf8mb4_0900_bin"


class _MySQLKeyHash(sa.ColumnElement):
    """MySQL MD5 前 14 位十六进制转整数表达式。"""

    type = sa.Numeric(38, 0)
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement) -> None:
        self.expr = expr


@compiles(_MySQLKeyHash, "mysql")
def _compile_mysql_key_hash(element: _MySQLKeyHash, compiler: Any, **kw: Any) -> str:
    inner = compiler.process(element.expr, **kw)
    return f"CAST(CONV(SUBSTRING(MD5({inner}),1,14),16,10) AS DECIMAL(38,0))"


def _tz_offset_str(timezone: str) -> str:
    """把 IANA 时区转成固定偏移文本（如 ``+08:00``），避免源库未加载时区表导致 ``CONVERT_TZ`` 返回空。"""
    offset = datetime(2026, 1, 1, tzinfo=ZoneInfo(timezone)).utcoffset()
    assert offset is not None
    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    hours, minutes = divmod(abs(total_minutes), 60)
    return f"{sign}{hours:02d}:{minutes:02d}"


class MySQLAdapter(Adapter):
    """MySQL 适配器：显式指定 ``utf8mb4_0900_bin`` 保证文本比较区分大小写与尾部空格。"""

    kind = "mysql"

    def dialect(self) -> sa.engine.Dialect:
        return mysql.dialect()

    def text_expr(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        return sa.collate(expr, MYSQL_BIN_COLLATION)

    def cast_text(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        return sa.cast(expr, sa.CHAR())

    def combine_cast(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        # 统一合并语句中各分支的文本排序规则，避免 MySQL 报 Illegal mix of collations
        return sa.collate(self.cast_text(expr), MYSQL_BIN_COLLATION)

    def cast_decimal(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        return sa.cast(expr, sa.Numeric(38, 12))

    def key_hash(self, expr: sa.ColumnElement, data_type: str) -> sa.ColumnElement:
        return _MySQLKeyHash(expr)

    def row_div(self, a: sa.ColumnElement, b: sa.ColumnElement) -> sa.ColumnElement:
        # MySQL DECIMAL 除法默认在被除数小数位基础上追加 4 位，先转 DECIMAL(38,12) 再截断至 12 位
        return sa.func.truncate(
            self.cast_decimal(a) / sa.func.nullif(self.cast_decimal(b), 0),
            QUOTIENT_DIGITS,
        )

    def time_bucket(
        self, expr: sa.ColumnElement, bucket: str, field: FieldInfo, timezone: str
    ) -> sa.ColumnElement:
        ts = expr
        if field.data_type == "datetime" and field.time_basis in ("utc", "offset"):
            # 优先按 IANA 时区转换（支持夏令时），若源库未加载时区表则自动回退固定偏移
            ts = sa.func.coalesce(
                sa.func.convert_tz(expr, sa.literal("UTC"), sa.literal(timezone)),
                sa.func.convert_tz(
                    expr, sa.literal("+00:00"), sa.literal(_tz_offset_str(timezone))
                ),
            )
        if bucket == "day":
            return sa.func.date_format(ts, sa.literal("%Y-%m-%d"))
        if bucket == "week":
            # %x 为 ISO 周年，%v 为周一启算的 ISO 周序（01..53），与 PostgreSQL IYYY-"W"IW 一致
            return sa.func.date_format(ts, sa.literal("%x-W%v"))
        if bucket == "month":
            return sa.func.date_format(ts, sa.literal("%Y-%m"))
        if bucket == "quarter":
            return sa.func.concat(
                sa.func.date_format(ts, sa.literal("%Y")),
                sa.literal("-Q"),
                sa.func.quarter(ts),
            )
        if bucket == "year":
            return sa.func.date_format(ts, sa.literal("%Y"))
        raise RuleViolation("ENGINE_UNSUPPORTED", f"不支持的时间归并单位：{bucket}")

    def text_search(
        self, expr: sa.ColumnElement, data_type: str, text: str, *, contains: bool
    ) -> sa.ColumnElement:
        as_text = self.text_expr(self.cast_text(expr))
        if contains:
            pattern = f"%{escape_like(text)}%"
            return as_text.like(
                self.text_expr(sa.bindparam(None, pattern, type_=sa.UnicodeText())),
                escape="\\",
            )
        return as_text == self.text_expr(sa.bindparam(None, text, type_=sa.UnicodeText()))
