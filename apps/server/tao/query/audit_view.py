"""执行依据与执行审计查询视图（T-19）。

只返回元数据、口径说明、当前仍开放的参与字段、核对项、未验证项与 30 天内差异，
绝不返回查询结果行与检索词原文。通过原生 SQL 读取关联展示名称，不反向导入 ``boards`` 或 ``accounts``。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from tao.catalog import resolve as catalog_resolve
from tao.catalog.resolve import Catalog
from tao.common import limits
from tao.common.db import rows as db_rows
from tao.common.errors import Problem
from tao.common.ids import encode_id
from tao.common.pagination import decode_cursor, encode_cursor
from tao.definitions.analysis import (
    Analysis,
    FieldBinding,
    FieldColumn,
    FieldFilter,
    Plan,
    SearchFilter,
)
from tao.query.calibers import explain
from tao.query.execute import read_mode_for


def _parse_json(raw: Any) -> Any:
    """psycopg 原生游标返回的 ``jsonb`` 可能为文本，统一解析为 Python 对象。"""
    if isinstance(raw, str):
        return json.loads(raw)
    return raw


def _sanitize_params(raw: Any) -> dict[str, Any]:
    """剔除检索词哈希摘要，避免在执行审计列表和依据详情中回显 ``sha256:…``。"""
    raw = _parse_json(raw)
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if isinstance(v, str) and v.startswith("sha256:"):
            continue
        out[k] = v
    return out


def _plan_title_from_raw(analysis_json: Any, plan_id: str | None) -> str | None:
    """从分析定义 JSON 中按编号查找计划标题，找不到时返回 ``None``。"""
    analysis_json = _parse_json(analysis_json)
    if not plan_id or not isinstance(analysis_json, Mapping):
        return None
    for item in analysis_json.get("plans") or ():
        if isinstance(item, Mapping) and item.get("id") == plan_id:
            title = item.get("title")
            return str(title) if isinstance(title, str) else None
    return None


def _collect_plan_field_ids(plan: Plan, catalog: Catalog) -> list[str]:
    """按确定顺序收集计划引用的全部字段编号（含关系键列），去重后返回。"""
    found: list[str] = []

    def add(fid: str | None) -> None:
        if fid and fid not in found:
            found.append(fid)

    def add_path(path: list[str]) -> None:
        for rel_id in path:
            rel = catalog.relations.get(rel_id)
            if rel is not None:
                for a, b in rel.pairs:
                    add(a)
                    add(b)

    for g in plan.base.grain:
        add(g)
    for lk in plan.lookups:
        add_path(lk.path)
    for ru in plan.rollups:
        add_path(ru.path)
        for rf in ru.filters:
            add(rf.field)
        for ms in ru.measures:
            add(ms.field)
    for flt in plan.filters:
        if isinstance(flt, SearchFilter):
            for tgt in flt.targets:
                add(tgt.field)
        elif isinstance(flt, FieldFilter):
            add(flt.field)
    for dim in plan.dimensions:
        add(dim.field)
    for link in plan.calibers:
        for binding in link.inputs.values():
            if isinstance(binding, FieldBinding):
                add(binding.field)
    for col in plan.columns:
        if isinstance(col, FieldColumn):
            add(col.field)
    return found


def _build_calibers_and_fields(
    *,
    analysis_json: Any,
    plan_id: str | None,
    source_id: UUID,
    structure_id: UUID | None,
    owner_id: UUID,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """展开本次计算用到的口径说明，以及当前仍对看板所有者开放的参与字段。"""
    analysis_json = _parse_json(analysis_json)
    if not plan_id or not isinstance(analysis_json, Mapping):
        return [], []
    try:
        analysis = Analysis.model_validate(analysis_json)
    except ValidationError:
        return [], []
    plan = analysis.plan(plan_id)
    if plan is None:
        return [], []

    try:
        catalog = catalog_resolve.load(source_id, structure_id)
    except Problem:
        return [], []

    # 1. 展开计划引用的口径说明（calibers.explain 自动屏蔽未开放表与字段名称）
    explanations = explain(analysis, catalog)
    calibers_out: list[dict[str, Any]] = []
    for link in plan.calibers:
        caliber = analysis.caliber(link.caliber_id)
        if caliber is None:
            continue
        matched = next(
            (e for e in explanations if e.caliber_id == caliber.id and plan.id in e.plan_ids),
            None,
        )
        calibers_out.append(
            {
                "caliber_id": caliber.id,
                "term": caliber.term,
                "statement": caliber.statement,
                "lines": [
                    {"item": ln.item, "text": ln.text, "changed_from": None}
                    for ln in (matched.lines if matched is not None else ())
                ],
            }
        )

    # 2. 只列出现在仍对看板所有者开放的字段；已收回来源授权时返回空列表
    fields_out: list[dict[str, Any]] = []
    if catalog_resolve.has_grant(source_id, owner_id):
        for fid in _collect_plan_field_ids(plan, catalog):
            f_info = catalog.field(fid)
            if f_info is None or not f_info.is_open:
                continue
            t_info = catalog.tables.get(f_info.table_id)
            if t_info is None or not t_info.is_open:
                continue
            fields_out.append(
                {
                    "table_name": t_info.display_name,
                    "table_physical_name": None if catalog.kind == "csv" else t_info.physical_name,
                    "name": f_info.display_name,
                    "physical_name": f_info.physical_name,
                }
            )
    return calibers_out, fields_out


def _unpack_checks(raw_checks: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """兼容数组格式与含 ``unverified`` 的字典格式，统一拆出核对项列表和未验证项列表。"""
    raw_checks = _parse_json(raw_checks)
    if isinstance(raw_checks, Mapping):
        items = list(raw_checks.get("items") or ())
        unverified = [str(x) for x in (raw_checks.get("unverified") or ())]
        return items, unverified
    if isinstance(raw_checks, list):
        return list(raw_checks), []
    return [], []


def _format_summary(row: Mapping[str, Any]) -> dict[str, Any]:
    """把联表查询出的单行执行记录整理为 ``ExecutionSummary`` 结构。"""
    analysis_json = row["version_analysis"] if row["version_id"] else row["draft_analysis"]
    actor_kind = row["actor_kind"]
    actor_name = (
        row["actor_name"]
        if actor_kind in ("user", "agent") and row["user_id"] is not None
        else None
    )
    return {
        "id": encode_id("execution", row["id"]),
        "plan_id": row["plan_id"],
        "plan_title": _plan_title_from_raw(analysis_json, row["plan_id"]),
        "purpose": row["purpose"],
        "actor": {"kind": actor_kind, "name": actor_name},
        "process": row["process"],
        "version_no": row["version_no"],
        "source": {
            "id": encode_id("source", row["source_id"]),
            "name": row["source_name"],
            "file_version_no": row["file_version_no"],
        },
        "params": _sanitize_params(row["params"]),
        "window": _parse_json(row["resolved_window"]),
        "status": row["status"],
        "error_code": row["error_code"],
        "verification": row["verification_status"],
        "round": row["round"],
        "retry_of": encode_id("execution", row["retry_of"]) if row["retry_of"] else None,
        "read_mode": read_mode_for(row["consistency"]),
        "row_count": row["row_count"],
        "queued_at": row["queued_at"],
        "read_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


_GET_EXECUTION_SQL = """
SELECT qe.id, qe.purpose, qe.actor_kind, qe.user_id, qe.board_id, qe.version_id,
       qe.plan_id, qe.source_id, qe.structure_id, qe.file_version_id,
       qe.params, qe.resolved_window, qe.consistency, qe.round, qe.retry_of,
       qe.status, qe.error_code, qe.row_count, qe.process,
       qe.queued_at, qe.started_at, qe.finished_at,
       u.display_name AS actor_name,
       s.name AS source_name,
       fv.version_no AS file_version_no,
       bv.version_no AS version_no,
       bv.analysis AS version_analysis,
       bd.analysis AS draft_analysis,
       b.owner_id AS board_owner_id,
       vr.status AS verification_status,
       vr.reason_code AS verification_reason_code,
       vr.checks AS verification_checks,
       CASE
           WHEN vr.diff_sample IS NOT NULL
                AND (vr.diff_expires_at IS NULL OR vr.diff_expires_at > now())
           THEN vr.diff_sample
           ELSE NULL
       END AS valid_diff
FROM query_execution qe
JOIN board b ON b.id = qe.board_id
JOIN data_source s ON s.id = qe.source_id
LEFT JOIN user_account u ON u.id = qe.user_id AND qe.actor_kind IN ('user', 'agent')
LEFT JOIN source_file_version fv ON fv.id = qe.file_version_id
LEFT JOIN board_version bv ON bv.id = qe.version_id
LEFT JOIN board_draft bd ON bd.board_id = qe.board_id
LEFT JOIN verification_result vr ON vr.execution_id = qe.id
WHERE qe.id = %s
"""


def get_execution(execution_id: UUID, *, owner_id: UUID) -> dict[str, Any]:
    """展开单条执行记录的依据详情（口径、当前开放字段、来源、核对项、未验证项与 30 天内差异）。

    只有看板当前所有者能查看；非所有者、不属于看板或记录不存在一律返回 404，绝不返回结果行。
    """
    found = db_rows(_GET_EXECUTION_SQL, [execution_id])
    if not found or found[0]["board_owner_id"] != owner_id:
        raise Problem("NOT_FOUND")
    row = found[0]
    summary = _format_summary(row)
    analysis_json = row["version_analysis"] if row["version_id"] else row["draft_analysis"]
    calibers, fields = _build_calibers_and_fields(
        analysis_json=analysis_json,
        plan_id=row["plan_id"],
        source_id=row["source_id"],
        structure_id=row["structure_id"],
        owner_id=owner_id,
    )
    checks, unverified = _unpack_checks(row["verification_checks"])
    parsed_diff = _parse_json(row["valid_diff"])
    diff = list(parsed_diff)[:20] if isinstance(parsed_diff, list) else []
    return {
        **summary,
        "board_id": encode_id("board", row["board_id"]),
        "version_id": encode_id("version", row["version_id"]) if row["version_id"] else None,
        "calibers": calibers,
        "fields": fields,
        "reason_code": row["verification_reason_code"],
        "checks": checks,
        "unverified": unverified,
        "diff": diff,
    }


_LIST_EXECUTIONS_SQL = """
WITH page AS (
    SELECT qe.*
    FROM query_execution qe
    WHERE qe.board_id = %(board_id)s
      AND (
          %(before_at)s::timestamptz IS NULL
          OR (qe.queued_at, qe.id) < (%(before_at)s::timestamptz, %(before_id)s::uuid)
      )
    ORDER BY qe.queued_at DESC, qe.id DESC
    LIMIT %(limit)s
)
SELECT p.id, p.purpose, p.actor_kind, p.user_id, p.board_id, p.version_id,
       p.plan_id, p.source_id, p.structure_id, p.file_version_id,
       p.params, p.resolved_window, p.consistency, p.round, p.retry_of,
       p.status, p.error_code, p.row_count, p.process,
       p.queued_at, p.started_at, p.finished_at,
       u.display_name AS actor_name,
       s.name AS source_name,
       fv.version_no AS file_version_no,
       bv.version_no AS version_no,
       bv.analysis AS version_analysis,
       bd.analysis AS draft_analysis,
       vr.status AS verification_status
FROM page p
JOIN data_source s ON s.id = p.source_id
LEFT JOIN user_account u ON u.id = p.user_id AND p.actor_kind IN ('user', 'agent')
LEFT JOIN source_file_version fv ON fv.id = p.file_version_id
LEFT JOIN board_version bv ON bv.id = p.version_id
LEFT JOIN board_draft bd ON bd.board_id = p.board_id
LEFT JOIN verification_result vr ON vr.execution_id = p.id
ORDER BY p.queued_at DESC, p.id DESC
"""


def list_executions(
    board_id: UUID,
    *,
    viewer_id: UUID,
    cursor: str | None = None,
    limit: int = limits.PAGE_DEFAULT,
) -> tuple[list[dict[str, Any]], str | None]:
    """按从新到旧分页列出看板的全部执行审计记录（含助手、访客、试算及失败/拒绝记录）。

    Raises:
        Problem: 看板不存在或 ``viewer_id`` 不是当前所有者时抛 404 ``NOT_FOUND``；
            游标损坏或与用户/看板不匹配时抛 422 ``VALIDATION_FAILED``。
    """
    board_rows = db_rows("SELECT owner_id FROM board WHERE id = %s", [board_id])
    if not board_rows or board_rows[0]["owner_id"] != viewer_id:
        raise Problem("NOT_FOUND")

    effective_limit = max(1, min(int(limit), limits.PAGE_MAX))
    bind = {"list": "board_executions", "board": str(board_id), "user": str(viewer_id)}
    before_at: datetime | None = None
    before_id: UUID | None = None
    if cursor:
        raw_pos = decode_cursor(cursor, bind=bind)
        if not isinstance(raw_pos, list) or len(raw_pos) != 2:
            raise Problem("VALIDATION_FAILED", "翻页位置已失效，请从第一页重新加载")
        try:
            before_at = datetime.fromisoformat(str(raw_pos[0]))
            before_id = UUID(str(raw_pos[1]))
        except ValueError:
            raise Problem("VALIDATION_FAILED", "翻页位置已失效，请从第一页重新加载") from None

    found = db_rows(
        _LIST_EXECUTIONS_SQL,
        {
            "board_id": board_id,
            "before_at": before_at,
            "before_id": before_id,
            "limit": effective_limit + 1,
        },
    )
    page_rows = found[:effective_limit]
    has_more = len(found) > effective_limit
    items = [_format_summary(r) for r in page_rows]
    next_cursor = (
        encode_cursor([page_rows[-1]["queued_at"].isoformat(), str(page_rows[-1]["id"])], bind=bind)
        if has_more and page_rows
        else None
    )
    return items, next_cursor
