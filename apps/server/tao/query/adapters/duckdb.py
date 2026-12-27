"""DuckDB 文件方言适配器（Excel / CSV 解析后的 Parquet 只读视图）。

核心语义约束：
- 工作表与 CSV 均注册为 DuckDB 只读视图，视图名即目录 ``physical_name``，无模式名。
- 文本比较原生区分大小写与尾部空格，``LIKE`` 使用反斜杠转义通配符。
- 键校验和按 ``MD5`` 前 14 位十六进制转整数求和，与 PostgreSQL / MySQL 逐位一致。
- 数值运算与每行相除全程保持精确十进制（DuckDB 默认 ``DECIMAL / DECIMAL`` 会退化为 ``DOUBLE``，
  因此相除以 128 位整数 ``HUGEINT`` 精确截断至 ``QUOTIENT_DIGITS`` 位小数再转回 ``DECIMAL``）。
- 5 周期时间归并采用 ``strftime`` / ``quarter``，UTC 与带偏移时间先按 ``AT TIME ZONE`` 换算到业务时区。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.compiler import compiles

from tao.catalog.resolve import FieldInfo
from tao.query.adapters.base import Adapter, escape_like
from tao.query.tree import QUOTIENT_DIGITS, Leaf, Node, Op, RuleViolation

#: 10**QUOTIENT_DIGITS（10^12），用于 HUGEINT 精确十进制截断除法
_QUOTIENT_SCALE = 10**QUOTIENT_DIGITS
_QUOTIENT_UNIT = f"0.{'0' * (QUOTIENT_DIGITS - 1)}1"


class _DuckDBKeyHash(sa.ColumnElement):
    """DuckDB MD5 前 14 位十六进制转 38 位十进制整数表达式，与四库逐位一致。"""

    type = sa.Numeric(38, 0)
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement) -> None:
        self.expr = expr


@compiles(_DuckDBKeyHash, "postgresql")
def _compile_duckdb_key_hash(element: _DuckDBKeyHash, compiler: Any, **kw: Any) -> str:
    inner = compiler.process(element.expr, **kw)
    return (
        f"CAST(('0x' || substr(md5(CAST(({inner}) AS VARCHAR)), 1, 14))::BIGINT AS DECIMAL(38, 0))"
    )


class _DuckDBRowDiv(sa.ColumnElement):
    """DuckDB 精确十进制每行相除：除数为 0 返回 NULL，商向零截断至 ``QUOTIENT_DIGITS`` 位小数。"""

    type = sa.Numeric(38, QUOTIENT_DIGITS)
    inherit_cache = True

    def __init__(self, numerator: sa.ColumnElement, denominator: sa.ColumnElement) -> None:
        self.numerator = numerator
        self.denominator = denominator


@compiles(_DuckDBRowDiv, "postgresql")
def _compile_duckdb_row_div(element: _DuckDBRowDiv, compiler: Any, **kw: Any) -> str:
    num_sql = compiler.process(element.numerator, **kw)
    den_sql = compiler.process(element.denominator, **kw)
    # 拆成整数商与余数段，避免大分子直接乘 10^24 溢出 128 位整数，同时规避 DuckDB 除法退化为 DOUBLE
    a_int = (
        f"CAST(CAST(({num_sql}) AS DECIMAL(38, {QUOTIENT_DIGITS})) * {_QUOTIENT_SCALE} AS HUGEINT)"
    )
    b_int = (
        f"NULLIF(CAST(CAST(({den_sql}) AS DECIMAL(38, {QUOTIENT_DIGITS})) * {_QUOTIENT_SCALE} "
        f"AS HUGEINT), 0)"
    )
    scaled_quotient = (
        f"(({a_int} // {b_int}) * {_QUOTIENT_SCALE} "
        f"+ (({a_int} % {b_int}) * {_QUOTIENT_SCALE}) // {b_int})"
    )
    return (
        f"(CASE WHEN NULLIF(CAST(({den_sql}) AS DECIMAL(38, {QUOTIENT_DIGITS})), 0) IS NULL "
        f"THEN NULL "
        f"ELSE CAST({scaled_quotient} AS DECIMAL(38, 0)) "
        f"* CAST('{_QUOTIENT_UNIT}' AS DECIMAL({QUOTIENT_DIGITS + 1}, {QUOTIENT_DIGITS})) "
        f"END)"
    )


class _DuckDBAtTimeZone(sa.ColumnElement):
    """DuckDB ``AT TIME ZONE`` 参数化时区转换。"""

    type = sa.DateTime()
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement, tz: str) -> None:
        self.expr = expr
        self.tz_param = sa.bindparam(None, tz, type_=sa.String())


@compiles(_DuckDBAtTimeZone, "postgresql")
def _compile_duckdb_at_tz(element: _DuckDBAtTimeZone, compiler: Any, **kw: Any) -> str:
    inner = compiler.process(element.expr, **kw)
    tz_param = compiler.process(element.tz_param, **kw)
    return f"({inner} AT TIME ZONE {tz_param})"


class _DuckDBQuarterBucket(sa.ColumnElement):
    """DuckDB 季度归并文本 ``YYYY-Q1``～``YYYY-Q4``。"""

    type = sa.UnicodeText()
    inherit_cache = True

    def __init__(self, expr: sa.ColumnElement) -> None:
        self.expr = expr


@compiles(_DuckDBQuarterBucket, "postgresql")
def _compile_duckdb_quarter(element: _DuckDBQuarterBucket, compiler: Any, **kw: Any) -> str:
    inner = compiler.process(element.expr, **kw)
    return f"(strftime(({inner}), '%Y') || '-Q' || CAST(quarter(({inner})) AS VARCHAR))"


_DUCKDB_BUCKET_FORMATS = {
    "day": "%Y-%m-%d",
    "week": "%G-W%V",
    "month": "%Y-%m",
    "year": "%Y",
}


class DuckDBAdapter(Adapter):
    """DuckDB（Excel / CSV Parquet）方言适配器。"""

    kind = "duckdb"

    def dialect(self) -> sa.engine.Dialect:
        return postgresql.dialect(paramstyle="numeric_dollar")

    def key_hash(self, expr: sa.ColumnElement, data_type: str) -> sa.ColumnElement:
        return _DuckDBKeyHash(expr)

    def cast_text(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        return sa.cast(expr, sa.UnicodeText())

    def cast_decimal(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        # DuckDB 裸 NUMERIC 默认为 DECIMAL(18,3)，必须显式指定精度与小数位
        return sa.cast(expr, sa.Numeric(38, QUOTIENT_DIGITS))

    def node_expr(
        self, node: Node, resolve_leaf: Callable[[Leaf], sa.ColumnElement]
    ) -> sa.ColumnElement:
        # DuckDB 乘法会累加两侧小数位，3 项及以上连乘时每步归整到 12 位小数避免 DECIMAL(38,36) 溢出
        if isinstance(node, Op) and node.op == "mul" and len(node.args) > 2:
            acc = self.cast_decimal(self.node_expr(node.args[0], resolve_leaf))
            for item in node.args[1:]:
                acc = self.cast_decimal(acc * self.cast_decimal(self.node_expr(item, resolve_leaf)))
            return acc
        return super().node_expr(node, resolve_leaf)

    def row_div(self, a: sa.ColumnElement, b: sa.ColumnElement) -> sa.ColumnElement:
        return _DuckDBRowDiv(a, b)

    def time_bucket(
        self, expr: sa.ColumnElement, bucket: str, field: FieldInfo, timezone: str
    ) -> sa.ColumnElement:
        ts = expr
        if field.data_type == "datetime" and field.time_basis in ("utc", "offset"):
            # 文件解析将 UTC / 带偏移时间统一以无时区 UTC 存入 Parquet，先标记 UTC 再转业务时区
            ts = _DuckDBAtTimeZone(_DuckDBAtTimeZone(expr, "UTC"), timezone)
        if bucket == "quarter":
            return _DuckDBQuarterBucket(ts)
        fmt = _DUCKDB_BUCKET_FORMATS.get(bucket)
        if fmt is None:
            raise RuleViolation("ENGINE_UNSUPPORTED", f"不支持的时间归并单位：{bucket}")
        return sa.func.strftime(ts, sa.literal_column(f"'{fmt}'"))

    def text_search(
        self, expr: sa.ColumnElement, data_type: str, text: str, *, contains: bool
    ) -> sa.ColumnElement:
        as_text = self.cast_text(expr)
        if contains:
            pattern = f"%{escape_like(text)}%"
            return as_text.like(sa.bindparam(None, pattern, type_=sa.UnicodeText()), escape="\\")
        return as_text == sa.bindparam(None, text, type_=sa.UnicodeText())


#: 便于按驼峰或大小写习惯导入的别名
DuckDbAdapter = DuckDBAdapter
