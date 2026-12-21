"""外部业务数据源适配器（首批支持 PostgreSQL 与 MySQL），严禁拼接任意 SQL 或泄露未开放列。"""

import os
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import URL, String, cast, column, create_engine, func, inspect, select, table, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from .models import DataSource
from .security import decrypt_secret

SUPPORTED_DB_TYPES = frozenset({"postgresql", "mysql"})
SUPPORTED_OPS = frozenset({"eq", "ne", "contains", "gt", "gte", "lt", "lte"})
SUPPORTED_AGGS = frozenset({"count", "sum", "avg", "min", "max", "distinct"})


def _resolve_password(source: DataSource) -> str:
    """从环境变量或加密字段解析连接密码（严禁对外返回）。"""
    if source.secret_env:
        return os.getenv(source.secret_env, "")
    if source.secret_encrypted:
        return decrypt_secret(source.secret_encrypted)
    return ""


def build_external_engine(source: DataSource) -> Engine:
    """根据外部数据源配置创建带连接超时的 SQLAlchemy Engine。"""
    if source.db_type not in SUPPORTED_DB_TYPES:
        raise HTTPException(400, f"暂不支持的数据库类型：{source.db_type}")

    driver = "postgresql+psycopg" if source.db_type == "postgresql" else "mysql+pymysql"
    password = _resolve_password(source)
    url = URL.create(
        drivername=driver,
        username=source.username,
        password=password or None,
        host=source.host,
        port=source.port,
        database=source.database_name,
    )
    connect_args: dict[str, Any] = {}
    if source.db_type == "postgresql":
        connect_args["connect_timeout"] = 8
    elif source.db_type == "mysql":
        connect_args["connect_timeout"] = 8
    return create_engine(url, pool_pre_ping=True, connect_args=connect_args, future=True)


def test_source_connection(source: DataSource) -> None:
    """探测外部数据源连通性（执行最小只读 ``SELECT 1``）。"""
    engine = build_external_engine(source)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(502, f"外部数据库连接失败：{type(exc).__name__}") from exc
    finally:
        engine.dispose()


def list_tables(source: DataSource) -> list[dict[str, str]]:
    """发现外部库中可见的表与视图列表（仅管理员调用，默认不自动开放任何表）。"""
    engine = build_external_engine(source)
    try:
        insp = inspect(engine)
        items = [{"name": t, "kind": "table"} for t in insp.get_table_names()]
        items.extend({"name": v, "kind": "view"} for v in insp.get_view_names())
        return items
    except Exception as exc:
        raise HTTPException(502, f"读取外部库表结构失败：{type(exc).__name__}") from exc
    finally:
        engine.dispose()


def _map_sa_type(sa_type: Any) -> str:
    """将 SQLAlchemy 列类型简化映射为前端字段类型。"""
    t = str(sa_type).lower()
    if any(k in t for k in ("bool",)):
        return "boolean"
    if any(k in t for k in ("int", "num", "dec", "float", "double", "real")):
        return "number"
    if any(k in t for k in ("date", "time")):
        return "date"
    return "string"


def list_columns(source: DataSource, table_name: str) -> list[dict[str, Any]]:
    """获取指定表/视图的字段元数据（仅管理员用于配置开放字段白名单）。"""
    engine = build_external_engine(source)
    try:
        insp = inspect(engine)
        raw_cols = insp.get_columns(table_name)
        if not raw_cols:
            raise HTTPException(404, f"找不到表或视图：{table_name}")
        return [
            {
                "name": str(c["name"]),
                "type": _map_sa_type(c.get("type", "")),
                "rawType": str(c.get("type", "")),
            }
            for c in raw_cols
        ]
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"读取外部列信息失败：{type(exc).__name__}") from exc
    finally:
        engine.dispose()


def _safe_value(value: Any) -> Any:
    """将数据库标量值转换为 JSON 安全格式。"""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _build_filter_clause(col_expr, op: str, value: Any):
    """构造单条参数化 SQLAlchemy 过滤条件。"""
    if op == "eq":
        return col_expr == value
    if op == "ne":
        return col_expr != value
    if op == "contains":
        # 显式转为字符串后再 lower，兼容 PostgreSQL 数值/日期列与 MySQL CHAR 转换
        return func.lower(cast(col_expr, String)).like(f"%{str(value).lower()}%")
    if op == "gt":
        return col_expr > value
    if op == "gte":
        return col_expr >= value
    if op == "lt":
        return col_expr < value
    if op == "lte":
        return col_expr <= value
    raise HTTPException(400, f"不支持的过滤操作符：{op}")


def query_external_table(
    engine: Engine,
    table_name: str,
    allowed_columns: list[str],
    *,
    columns: list[str] | None = None,
    row_filters: list[dict[str, Any]] | None = None,
    filters: list[dict[str, Any]] | None = None,
    sort: list[dict[str, Any]] | None = None,
    group_by: list[str] | None = None,
    metrics: list[dict[str, Any]] | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """基于 SQLAlchemy Core 参数化构造只读查询，严格限制在 ``allowed_columns`` 范围内。"""
    if not allowed_columns:
        raise HTTPException(403, "该外部数据集未开放任何字段")
    allowed_set = set(allowed_columns)
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), 200))
    offset = (page - 1) * page_size

    col_map = {name: column(name) for name in allowed_columns}
    tbl = table(table_name, *col_map.values())

    combined_filters = [*(row_filters or []), *(filters or [])]
    where_clauses = []
    for f in combined_filters:
        field = str(f.get("field", ""))
        op = str(f.get("op", ""))
        if field not in allowed_set:
            raise HTTPException(400, f"不允许过滤未开放的字段：{field}")
        if op not in SUPPORTED_OPS:
            raise HTTPException(400, f"不支持的过滤操作符：{op}")
        where_clauses.append(_build_filter_clause(col_map[field], op, f.get("value")))

    try:
        with engine.connect() as conn:
            if metrics:
                dims = group_by or []
                for d in dims:
                    if d not in allowed_set:
                        raise HTTPException(400, f"不允许按未开放的字段分组：{d}")
                metric_exprs = []
                metric_labels = []
                for m in metrics:
                    op = str(m.get("op", ""))
                    field = m.get("field")
                    label = str(m.get("label") or f"{op}_{field or 'rows'}")
                    if op not in SUPPORTED_AGGS:
                        raise HTTPException(400, f"不支持的聚合方式：{op}")
                    if op == "count" and not field:
                        expr = func.count()
                    else:
                        if not field or field not in allowed_set:
                            raise HTTPException(400, f"不允许聚合未开放的字段：{field}")
                        c = col_map[field]
                        expr = {
                            "count": func.count(c),
                            "sum": func.sum(c),
                            "avg": func.avg(c),
                            "min": func.min(c),
                            "max": func.max(c),
                            "distinct": func.count(func.distinct(c)),
                        }[op]
                    metric_exprs.append(expr.label(label))
                    metric_labels.append(label)

                total_stmt = select(func.count(), *metric_exprs).select_from(tbl)
                if where_clauses:
                    total_stmt = total_stmt.where(*where_clauses)
                total_row = conn.execute(total_stmt).fetchone()
                detail_count = int(total_row[0]) if total_row else 0
                totals = [_safe_value(v) for v in (total_row[1:] if total_row else [])]

                out_cols = [*dims, *metric_labels]
                if dims:
                    dim_exprs = [col_map[d] for d in dims]
                    stmt = select(*dim_exprs, *metric_exprs).select_from(tbl)
                    if where_clauses:
                        stmt = stmt.where(*where_clauses)
                    stmt = stmt.group_by(*dim_exprs)
                    total_groups = conn.execute(
                        select(func.count()).select_from(stmt.subquery())
                    ).scalar_one()
                    for s in sort or []:
                        sfield = str(s.get("field", ""))
                        if sfield not in set(out_cols):
                            raise HTTPException(400, f"不允许按未开放的字段排序：{sfield}")
                        target_expr = col_map[sfield] if sfield in col_map else column(sfield)
                        stmt = stmt.order_by(
                            target_expr.desc()
                            if str(s.get("direction", "")).lower() == "desc"
                            else target_expr.asc()
                        )
                    rows = conn.execute(stmt.limit(page_size).offset(offset)).fetchall()
                else:
                    total_groups = 1
                    rows = [tuple(totals)]

                return {
                    "columns": out_cols,
                    "rows": [[_safe_value(c) for c in r] for r in rows],
                    "total": int(total_groups),
                    "page": page,
                    "pageSize": page_size,
                    "summary": {"count": detail_count, "totals": totals},
                }

            selected = columns if columns else list(allowed_columns)
            for col_name in selected:
                if col_name not in allowed_set:
                    raise HTTPException(400, f"不允许查询未开放的字段：{col_name}")

            count_stmt = select(func.count()).select_from(tbl)
            data_stmt = select(*[col_map[c] for c in selected]).select_from(tbl)
            if where_clauses:
                count_stmt = count_stmt.where(*where_clauses)
                data_stmt = data_stmt.where(*where_clauses)
            for s in sort or []:
                sfield = str(s.get("field", ""))
                if sfield not in allowed_set:
                    raise HTTPException(400, f"不允许按未开放的字段排序：{sfield}")
                data_stmt = data_stmt.order_by(
                    col_map[sfield].desc()
                    if str(s.get("direction", "")).lower() == "desc"
                    else col_map[sfield].asc()
                )
            total = conn.execute(count_stmt).scalar_one()
            rows = conn.execute(data_stmt.limit(page_size).offset(offset)).fetchall()
            return {
                "columns": selected,
                "rows": [[_safe_value(c) for c in r] for r in rows],
                "total": int(total),
                "page": page,
                "pageSize": page_size,
                "summary": None,
            }
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        # 统一拦截外部库执行异常并脱敏，避免泄露 SQL、表结构或凭据
        raise HTTPException(502, f"外部数据库查询失败：{type(exc).__name__}") from exc
