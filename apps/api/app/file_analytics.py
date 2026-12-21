"""个人 Excel/CSV 解析、Parquet 转换与 DuckDB 参数化只读查询引擎。"""

import csv
import io
import re
from datetime import date, datetime
from typing import Any

import duckdb
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq
from fastapi import HTTPException

from . import settings
from .storage import StorageBackend, make_storage_key

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SUPPORTED_OPS = frozenset({"eq", "ne", "contains", "gt", "gte", "lt", "lte"})
SUPPORTED_AGGS = frozenset({"count", "sum", "avg", "min", "max", "distinct"})


def _normalize_headers(raw_headers: list[Any]) -> list[str]:
    """校验并规范化首行表头，拒绝空表头与重复表头。"""
    headers = [str(cell).strip() if cell is not None else "" for cell in raw_headers]
    if not headers or any(not h for h in headers):
        raise HTTPException(400, "首行存在空表头，请补充列名后重新上传")
    if len(set(headers)) != len(headers):
        seen: set[str] = set()
        dups: list[str] = []
        for h in headers:
            if h in seen:
                dups.append(h)
            seen.add(h)
        raise HTTPException(400, f"存在重复表头：{'、'.join(dups)}")
    return headers


def _decode_csv(raw: bytes) -> str:
    """按 UTF-8（兼容 BOM）优先解码 CSV，失败时回退至 GBK。"""
    for encoding in ("utf-8-sig", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise HTTPException(400, "无法识别 CSV 文件编码，请使用 UTF-8 或 GBK 保存")


def _parse_cell(value: Any) -> Any:
    """将 Excel/CSV 单元格规范化为可写入 Parquet 的标量类型。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip()
    if text == "":
        return None
    return text


def _infer_column_meta(name: str, values: list[Any]) -> dict[str, Any]:
    """根据非空值样本推断字段类型与 ``enumHint``。"""
    non_null = [v for v in values if v is not None]
    if not non_null:
        return {"name": name, "type": "string", "enumHint": False}

    # 检查布尔、数值与 ISO 日期
    if all(isinstance(v, bool) for v in non_null):
        col_type = "boolean"
    elif all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in non_null):
        col_type = "number"
    elif all(isinstance(v, str) and DATE_RE.match(v) for v in non_null):
        col_type = "date"
    else:
        col_type = "string"

    unique_count = len({str(v) for v in non_null})
    enum_hint = col_type in ("string", "boolean") and 0 < unique_count <= min(30, len(non_null))
    return {"name": name, "type": col_type, "enumHint": enum_hint}


def _coerce_csv_rows(headers: list[str], rows: list[list[Any]]) -> list[list[Any]]:
    """对 CSV 纯文本行做安全的数值/布尔推断，保留带前导零的编号文本（如 ``001``）。"""
    coerced = [list(r) for r in rows]
    for col_idx in range(len(headers)):
        non_empty = [
            str(r[col_idx]).strip()
            for r in coerced
            if col_idx < len(r) and r[col_idx] is not None and str(r[col_idx]).strip() != ""
        ]
        if not non_empty:
            continue
        if all(v.lower() in ("true", "false") for v in non_empty):
            for r in coerced:
                if col_idx < len(r) and r[col_idx] is not None and str(r[col_idx]).strip() != "":
                    r[col_idx] = str(r[col_idx]).strip().lower() == "true"
            continue
        # 避免把 "001" 这类业务编号误转为数字
        has_leading_zero = any(re.match(r"^0\d+", v) for v in non_empty)
        if not has_leading_zero:
            try:
                parsed = [float(v) if "." in v else int(v) for v in non_empty]
                if parsed:
                    for r in coerced:
                        raw_val = r[col_idx] if col_idx < len(r) else None
                        if raw_val is not None and str(raw_val).strip() != "":
                            s = str(raw_val).strip()
                            r[col_idx] = float(s) if "." in s else int(s)
            except ValueError:
                pass
    return coerced


def _rows_to_parquet_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    """将规范化后的二维数据写入内存 Parquet 字节流。"""
    columns: dict[str, pa.Array] = {}
    for idx, name in enumerate(headers):
        col_values = [r[idx] if idx < len(r) else None for r in rows]
        non_null = [v for v in col_values if v is not None]
        if non_null and all(isinstance(v, bool) for v in non_null):
            columns[name] = pa.array(col_values, type=pa.bool_())
        elif non_null and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in non_null
        ):
            if all(isinstance(v, int) for v in non_null):
                columns[name] = pa.array(col_values, type=pa.int64())
            else:
                columns[name] = pa.array(
                    [float(v) if v is not None else None for v in col_values], type=pa.float64()
                )
        else:
            columns[name] = pa.array(
                [str(v) if v is not None else None for v in col_values], type=pa.string()
            )
    table = pa.table(columns)
    sink = io.BytesIO()
    pq.write_table(table, sink, compression="snappy")
    return sink.getvalue()


def ingest_file(
    raw: bytes,
    ext: str,
    owner_id: str,
    storage: StorageBackend,
) -> tuple[str, dict[str, str], list[dict[str, Any]]]:
    """保存原始上传文件，解析所有工作表并转换为 Parquet 分析副本。

    Returns:
        ``(storage_key, parquet_keys_by_sheet, sheets_meta)`` 三元组。
    """
    clean_ext = ext.lower().lstrip(".")
    if clean_ext not in ("csv", "xlsx"):
        raise HTTPException(400, "仅支持上传 .xlsx 或 .csv 文件")
    if not raw:
        raise HTTPException(400, "上传文件为空")

    storage_key = make_storage_key("uploads", owner_id, clean_ext)
    storage.save_bytes(storage_key, raw)

    parsed_sheets: list[tuple[str, list[str], list[list[Any]]]] = []

    if clean_ext == "csv":
        text = _decode_csv(raw)
        reader = list(csv.reader(io.StringIO(text)))
        if len(reader) < 2:
            storage.delete(storage_key)
            raise HTTPException(400, "CSV 至少需要包含表头和一行数据")
        headers = _normalize_headers(reader[0])
        body = [
            [_parse_cell(c) for c in row] for row in reader[1:] if any(str(x).strip() for x in row)
        ]
        if not body:
            storage.delete(storage_key)
            raise HTTPException(400, "CSV 文件没有有效数据行")
        body = _coerce_csv_rows(headers, body)
        parsed_sheets.append(("Sheet1", headers, body))
    else:
        try:
            wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        except Exception as exc:
            storage.delete(storage_key)
            raise HTTPException(400, "无法读取 Excel 文件，请确认格式为有效的 .xlsx") from exc
        try:
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                all_rows = [list(r) for r in ws.iter_rows(values_only=True)]
                if not all_rows:
                    continue
                if len(all_rows) < 2:
                    continue
                headers = _normalize_headers(all_rows[0])
                body = [
                    [_parse_cell(c) for c in row]
                    for row in all_rows[1:]
                    if any(cell is not None and str(cell).strip() != "" for cell in row)
                ]
                if body:
                    parsed_sheets.append((sheet_name, headers, body))
        finally:
            wb.close()
        if not parsed_sheets:
            storage.delete(storage_key)
            raise HTTPException(400, "Excel 文件没有包含表头与数据的有效工作表")

    parquet_keys: dict[str, str] = {}
    sheets_meta: list[dict[str, Any]] = []
    for sheet_name, headers, body in parsed_sheets:
        pq_bytes = _rows_to_parquet_bytes(headers, body)
        pq_key = make_storage_key("parquet", owner_id, "parquet")
        storage.save_bytes(pq_key, pq_bytes)
        parquet_keys[sheet_name] = pq_key
        schema = [
            _infer_column_meta(name, [r[idx] if idx < len(r) else None for r in body])
            for idx, name in enumerate(headers)
        ]
        sheets_meta.append(
            {
                "name": sheet_name,
                "rowCount": len(body),
                "columns": schema,
            }
        )

    return storage_key, parquet_keys, sheets_meta


def _quote_ident(ident: str) -> str:
    """安全引用 DuckDB 列标识符（调用方须先完成白名单校验）。"""
    return '"' + ident.replace('"', '""') + '"'


def _build_where(filters: list[dict[str, Any]], allowed_columns: set[str]) -> tuple[str, list[Any]]:
    """构造参数化 WHERE 子句与绑定参数列表，严禁拼接任意 SQL。"""
    clauses: list[str] = []
    params: list[Any] = []
    for f in filters:
        field = str(f.get("field", ""))
        op = str(f.get("op", ""))
        value = f.get("value")
        if field not in allowed_columns:
            raise HTTPException(400, f"不允许过滤未开放或不存在的字段：{field}")
        if op not in SUPPORTED_OPS:
            raise HTTPException(400, f"不支持的过滤操作符：{op}")
        col = _quote_ident(field)
        if op == "eq":
            clauses.append(f"{col} = ?")
            params.append(value)
        elif op == "ne":
            clauses.append(f"{col} <> ?")
            params.append(value)
        elif op == "contains":
            clauses.append(f"LOWER(CAST({col} AS VARCHAR)) LIKE LOWER(?)")
            params.append(f"%{value}%")
        elif op == "gt":
            clauses.append(f"{col} > ?")
            params.append(value)
        elif op == "gte":
            clauses.append(f"{col} >= ?")
            params.append(value)
        elif op == "lt":
            clauses.append(f"{col} < ?")
            params.append(value)
        elif op == "lte":
            clauses.append(f"{col} <= ?")
            params.append(value)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def _safe_json_value(value: Any) -> Any:
    """将 DuckDB 返回值转为 JSON 友好标量。"""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def query_parquet(
    parquet_path: str,
    allowed_columns: list[str],
    *,
    columns: list[str] | None = None,
    filters: list[dict[str, Any]] | None = None,
    sort: list[dict[str, Any]] | None = None,
    group_by: list[str] | None = None,
    metrics: list[dict[str, Any]] | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """在本地 Parquet 文件上执行参数化 DuckDB 只读查询（支持筛选、聚合、排序与分页）。"""
    allowed_set = set(allowed_columns)
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), 200))
    offset = (page - 1) * page_size
    max_rows = settings.get_max_query_rows()

    where_sql, where_params = _build_where(filters or [], allowed_set)
    con = duckdb.connect(database=":memory:")
    try:
        escaped_path = parquet_path.replace("'", "''")
        source = f"read_parquet('{escaped_path}')"

        # 报表分组聚合模式
        if metrics:
            dims = group_by or []
            for d in dims:
                if d not in allowed_set:
                    raise HTTPException(400, f"不允许按未开放或不存在的字段分组：{d}")
            agg_exprs: list[str] = []
            metric_labels: list[str] = []
            for m in metrics:
                op = str(m.get("op", ""))
                field = m.get("field")
                label = str(m.get("label") or f"{op}_{field or 'rows'}")
                if op not in SUPPORTED_AGGS:
                    raise HTTPException(400, f"不支持的聚合方式：{op}")
                if op == "count" and not field:
                    expr = "COUNT(*)"
                else:
                    if not field or field not in allowed_set:
                        raise HTTPException(400, f"不允许聚合未开放或不存在的字段：{field}")
                    qfield = _quote_ident(field)
                    fn = {
                        "count": f"COUNT({qfield})",
                        "sum": f"SUM({qfield})",
                        "avg": f"AVG({qfield})",
                        "min": f"MIN({qfield})",
                        "max": f"MAX({qfield})",
                        "distinct": f"COUNT(DISTINCT {qfield})",
                    }
                    expr = fn[op]
                agg_exprs.append(f"{expr} AS {_quote_ident(label)}")
                metric_labels.append(label)

            out_cols = [*dims, *metric_labels]
            out_set = set(out_cols)
            order_sql = _build_order(sort or [], out_set)

            # 全表总计（不受分页影响）
            total_row = con.execute(
                f"SELECT COUNT(*), {', '.join(agg_exprs)} FROM {source}{where_sql}",
                where_params,
            ).fetchone()
            detail_count = int(total_row[0]) if total_row else 0
            totals = [_safe_json_value(v) for v in (total_row[1:] if total_row else [])]

            if dims:
                dim_select = ", ".join(_quote_ident(d) for d in dims)
                group_sql = f" GROUP BY {dim_select}"
                select_sql = f"{dim_select}, {', '.join(agg_exprs)}"
                total_groups = con.execute(
                    f"SELECT COUNT(*) FROM (SELECT 1 FROM {source}{where_sql}{group_sql})",
                    where_params,
                ).fetchone()[0]
                rows = con.execute(
                    f"SELECT {select_sql} FROM {source}{where_sql}{group_sql}{order_sql} LIMIT ? OFFSET ?",
                    [*where_params, min(page_size, max_rows), offset],
                ).fetchall()
            else:
                total_groups = 1
                rows = [tuple(totals)]

            return {
                "columns": out_cols,
                "rows": [[_safe_json_value(c) for c in r] for r in rows],
                "total": int(total_groups),
                "page": page,
                "pageSize": page_size,
                "summary": {"count": detail_count, "totals": totals},
            }

        # 普通明细查询模式
        selected = columns if columns else list(allowed_columns)
        for col in selected:
            if col not in allowed_set:
                raise HTTPException(400, f"不允许查询未开放或不存在的字段：{col}")
        select_sql = ", ".join(_quote_ident(c) for c in selected)
        order_sql = _build_order(sort or [], allowed_set)
        total = con.execute(
            f"SELECT COUNT(*) FROM {source}{where_sql}",
            where_params,
        ).fetchone()[0]
        rows = con.execute(
            f"SELECT {select_sql} FROM {source}{where_sql}{order_sql} LIMIT ? OFFSET ?",
            [*where_params, min(page_size, max_rows), offset],
        ).fetchall()
        return {
            "columns": selected,
            "rows": [[_safe_json_value(c) for c in r] for r in rows],
            "total": int(total),
            "page": page,
            "pageSize": page_size,
            "summary": None,
        }
    finally:
        con.close()


def _build_order(sort: list[dict[str, Any]], allowed: set[str]) -> str:
    """构造白名单校验后的 ORDER BY 子句。"""
    parts: list[str] = []
    for item in sort:
        field = str(item.get("field", ""))
        direction = str(item.get("direction", "asc")).lower()
        if field not in allowed:
            raise HTTPException(400, f"不允许按未开放或不存在的字段排序：{field}")
        if direction not in ("asc", "desc"):
            direction = "asc"
        parts.append(f"{_quote_ident(field)} {direction.upper()}")
    return (" ORDER BY " + ", ".join(parts)) if parts else ""
