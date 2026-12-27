"""查询执行、三次权限复验、独立核对与数据库复核闭环。

所有真实取数（包括候选值、统计与计划查询）都经过这里：
1. 执行前检查身份、页面、来源授权、维护状态、计划业务规则与明细权限；
2. 经 ``queue`` 领取来源与用户并发名额；
3. 拿到名额后二次复验，``grant_epoch`` 变化时重载目录复检；
4. 按来源一致性能力打开只读会话并依次/合并执行主查询、基准和覆盖查询；
5. 经 ``compiled.judge`` 判定：
   - ``passed``：返回前三次复验，通过后落库并返回数据；期间授权收紧则记 ``rejected`` 且绝不返回数据行；
   - ``insufficient``：落库并抛 ``VERIFICATION_INSUFFICIENT``，绝不返回数据行；
   - ``mismatch``：文件来源直接落库 ``failed`` 并抛 ``VERIFICATION_FAILED``；
     数据库来源在同一并发名额内复验授权并重开新会话执行第 2 轮复核，最多 2 轮，仍不一致则落库 ``inconclusive`` 并抛 ``VERIFICATION_INCONCLUSIVE``。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as dt_time
from decimal import Decimal, localcontext
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from asgiref.sync import sync_to_async
from django.conf import settings
from django.db import connection

from tao.catalog import resolve as catalog_resolve
from tao.catalog.resolve import Catalog, FieldInfo
from tao.common import access, limits
from tao.common.access import AccessContext, Granted
from tao.common.crypto import sha256_hex
from tao.common.db import rows as db_rows
from tao.common.errors import Problem
from tao.common.ids import encode_id
from tao.common.pagination import decode_cursor, encode_cursor
from tao.definitions.analysis import Analysis, FieldFilter, Plan
from tao.query import queue
from tao.query.compiled import (
    CompiledPlan,
    ResolvedParams,
    Results,
    RowLimit,
    Verdict,
    compile_key_stats,
    compile_match_stats,
    compile_members,
    compile_plan,
    resolve_params,
)
from tao.query.plan_check import check_analysis
from tao.query.queue import ExecutionSpec, Slot
from tao.query.reconcile import exact_int
from tao.query.tree import EXACT, UNAVAILABLE, to_local
from tao.query.types import KeyStats, MatchStats, QueryResult, RunRequest, Target
from tao.sources import engines

log = logging.getLogger("tao.query")

#: 一致性级别映射到接口的 ``read_mode``
_CONSISTENCY_TO_READ_MODE: dict[str, Literal["snapshot", "live", "file"]] = {
    "transaction": "snapshot",
    "statement": "snapshot",
    "live": "live",
    "file": "file",
}


def plan_hash(analysis: Analysis, plan: Plan) -> str:
    """计算计划及其引用口径的规范化 SHA-256 摘要，用于执行证据与保存门禁复用判断。"""
    caliber_ids = {link.caliber_id for link in plan.calibers}
    calibers = sorted(
        (c.to_json() for c in analysis.calibers if c.id in caliber_ids),
        key=lambda item: item["id"],
    )
    payload = {"timezone": analysis.timezone, "plan": plan.to_json(), "calibers": calibers}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return sha256_hex(raw)


def _statements_hash(statements: Sequence[Any], kind: str) -> str | None:
    """对参数化语句文本做摘要，不含用户参数值。"""
    if not statements:
        return None
    dialect = engines.compile_dialect(kind)
    texts = [str(stmt.select.compile(dialect=dialect)) for stmt in statements]
    raw = json.dumps(texts, ensure_ascii=False, separators=(",", ":")).encode()
    return sha256_hex(raw)


def _result_digest(
    columns: Sequence[Any], rows_data: Sequence[Sequence[Any]], totals: Sequence[Any] | None
) -> str:
    """对规范化结果集做摘要，平台库只存摘要不保存原始结果行。"""
    payload = {
        "columns": [c.id for c in columns],
        "rows": rows_data,
        "totals": totals,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    return sha256_hex(raw)


def _effective_timeout_ms(request_timeout: int | None, purpose: str, catalog_timeout: int) -> int:
    """决定单条语句超时（毫秒）：显式指定优先，否则按读页/创作与来源配置综合确定。"""
    if request_timeout is not None:
        return max(1, int(request_timeout))
    default_ms = (
        limits.READ_TIMEOUT_MS
        if purpose in ("render", "drill", "members")
        else limits.AUTHORING_TIMEOUT_MS
    )
    if purpose in ("render", "drill", "members"):
        return max(1, int(catalog_timeout))
    if catalog_timeout < limits.READ_TIMEOUT_MS:
        return max(1, int(catalog_timeout))
    return max(int(catalog_timeout), default_ms)


def _running_lease_ms(timeout_ms: int) -> int:
    """运行期租约时长，留足多语句串行执行裕量并按语句间隙续期。"""
    return max(timeout_ms * 3, timeout_ms + 10_000, 15_000)


def _resolve_row_limits(ctx: AccessContext, catalog: Catalog) -> tuple[RowLimit, ...]:
    """把分享范围 ``RowScope``（UUID）转成编译层使用的 ``RowLimit``（字段对外编号）。"""
    if ctx.share is None or not ctx.share.row_scope:
        return ()
    by_uuid = {f.uuid: f.id for t in catalog.tables.values() for f in t.fields.values()}
    out: list[RowLimit] = []
    for rs in ctx.share.row_scope:
        fid = by_uuid.get(rs.field_id) or encode_id("field", rs.field_id)
        out.append(RowLimit(field_id=fid, values=rs.values))
    return tuple(out)


def _load_source_state(source_id: UUID) -> dict[str, Any]:
    """轻量读取来源当前的启用状态与授权版本，用于复验与返回前检查。"""
    found = db_rows(
        """
        SELECT status, grant_epoch
        FROM data_source
        WHERE id = %s AND deleted_at IS NULL
        """,
        [source_id],
    )
    if not found:
        raise Problem("NOT_FOUND")
    return found[0]


def _check_source_usable(
    source_id: UUID,
    status: str,
    granted: Granted,
    ctx: AccessContext,
) -> None:
    """检查来源授权与维护/启用状态（《权限与安全》第 3 步）。"""
    if not catalog_resolve.has_grant(source_id, granted.owner_id):
        raise Problem("ACCESS_REVOKED")
    if status == "maintenance":
        raise Problem("SHARE_PAUSED" if ctx.actor == "share" else "SOURCE_PAUSED")
    if status != "active":
        raise Problem("SOURCE_UNAVAILABLE", "数据源尚未启用")


def _check_plan_permissions(
    analysis: Analysis,
    plan: Plan,
    catalog: Catalog,
    granted: Granted,
    *,
    allow_key_unverified: bool = True,
) -> None:
    """执行第 4～6 步计划业务校验并按契约映射错误代码。

    ``KEY_UNVERIFIED`` 在常规取数时放行至编译/核对层以输出 ``VERIFICATION_INSUFFICIENT``
    并完整落库；在返回前三次复验中若有业务标识被撤销也会拦截。
    """
    if plan.mode == "detail" and not granted.allow_detail:
        raise Problem("ACCESS_REVOKED", "当前分享不允许查看逐行明细", details={"plan_id": plan.id})

    issues = check_analysis(analysis, catalog, plan_ids=[plan.id])
    if not issues:
        return

    # 1. 跨源
    for issue in issues:
        if issue.rule == "CROSS_SOURCE":
            raise Problem("CROSS_SOURCE", issue.message, details={"plan_id": plan.id})

    # 2. 明细未授权 / 字段不可用（不存在与未开放保持相同代码和文字，不透露区别）
    for issue in issues:
        if issue.rule == "ACCESS_REVOKED":
            raise Problem("ACCESS_REVOKED", issue.message, details={"plan_id": plan.id})
    for issue in issues:
        if issue.rule == "FIELD_UNAVAILABLE":
            raise Problem(
                "ACCESS_REVOKED",
                issue.message,
                details={"plan_id": plan.id, "rule": "FIELD_UNAVAILABLE"},
            )

    # 3. 关系状态：区分已拒绝、键列未开放与待确认
    for issue in issues:
        if issue.rule == "RELATION_UNCONFIRMED":
            rel_id = issue.details.get("relation_id")
            rel = catalog.relations.get(rel_id) if rel_id else None
            if rel is not None and rel.decision == "rejected":
                raise Problem(
                    "RELATION_REJECTED",
                    "计划用到的关系已被拒绝",
                    details={"plan_id": plan.id, "relation_id": rel_id},
                )
            if rel is not None and rel.decision == "confirmed":
                raise Problem(
                    "ACCESS_REVOKED",
                    UNAVAILABLE,
                    details={"plan_id": plan.id, "rule": "FIELD_UNAVAILABLE"},
                )
            raise Problem(
                "RELATION_UNCONFIRMED",
                issue.message,
                details={"plan_id": plan.id, **issue.details},
            )

    # 4. 口径缺失数据与口径未确认
    for issue in issues:
        if issue.rule == "CALIBER_INPUT_MISSING":
            raise Problem(
                "CALIBER_INPUT_MISSING",
                issue.message,
                details={"plan_id": plan.id, "caliber_id": issue.caliber_id, **issue.details},
            )
    unconfirmed = [i for i in issues if i.rule == "CALIBER_UNCONFIRMED"]
    if unconfirmed:
        caliber_ids = list(dict.fromkeys(i.caliber_id for i in unconfirmed if i.caliber_id))
        raise Problem(
            "CALIBER_UNCONFIRMED",
            unconfirmed[0].message,
            details={"plan_id": plan.id, "caliber_ids": caliber_ids},
        )

    # 5. 其余业务规则违例（排除放行给核对层判 insufficient 的 KEY_UNVERIFIED）
    if not allow_key_unverified:
        key_issues = [i for i in issues if i.rule == "KEY_UNVERIFIED"]
        if key_issues:
            raise Problem(
                "VERIFICATION_INSUFFICIENT",
                details={"plan_id": plan.id, "unverified": [i.message for i in key_issues]},
            )
    other = [i for i in issues if i.rule != "KEY_UNVERIFIED"]
    if other:
        raise Problem(
            "PLAN_INVALID",
            other[0].message,
            details={
                "plan_id": plan.id,
                "errors": [{"rule": i.rule, "message": i.message, "path": i.path} for i in other],
            },
        )


def _cursor_bind(
    ctx: AccessContext,
    request: RunRequest,
    resolved: ResolvedParams,
    p_hash: str,
    page_size: int,
) -> dict[str, Any]:
    """构造明细分页游标的附加校验数据，与身份、计划和筛选条件绑定。"""
    return {
        "kind": "detail_page",
        "actor": ctx.actor,
        "user_id": str(ctx.user_id) if ctx.user_id else None,
        "share_id": str(ctx.share.share_id) if ctx.share else None,
        "board_id": str(ctx.board_id) if ctx.board_id else None,
        "version_id": str(ctx.version_id) if ctx.version_id else None,
        "plan_id": request.plan_id,
        "plan_hash": p_hash,
        "source_id": str(request.target.source_id),
        "file_version_id": (
            str(request.target.file_version_id) if request.target.file_version_id else None
        ),
        "params": resolved.values,
        "window": resolved.window,
        "page_size": page_size,
    }


def _find_period_field(compiled: CompiledPlan, plan: Plan, catalog: Catalog) -> FieldInfo | None:
    """查找计划的归期字段元信息，用于数据覆盖时间换算。"""
    tree = getattr(compiled, "tree", None)
    if tree is not None and getattr(tree, "period", None) is not None:
        return tree.period.field
    period_filters = {c.period for c in plan.calibers if c.period}
    for flt in plan.filters:
        if isinstance(flt, FieldFilter) and flt.id in period_filters:
            return catalog.field(flt.field)
    for flt in plan.filters:
        if isinstance(flt, FieldFilter) and flt.op == "in_window":
            return catalog.field(flt.field)
    return None


def _compute_coverage(
    compiled: CompiledPlan,
    plan: Plan,
    catalog: Catalog,
    results: Results,
    resolved: ResolvedParams,
) -> dict[str, Any] | None:
    """按归期字段最新记录时间与本次时间窗计算 ``full`` / ``partial`` / ``none``。"""
    if compiled.coverage is None:
        return None
    cov_rows = results.get(compiled.coverage.name, ())
    raw_latest = cov_rows[0][0] if cov_rows else None
    if raw_latest is None:
        return {"state": "none", "latest": None}

    period_field = _find_period_field(compiled, plan, catalog)
    is_date_only = False
    if isinstance(raw_latest, datetime):
        if raw_latest.tzinfo is not None:
            latest_dt = raw_latest.astimezone(ZoneInfo(catalog.timezone)).replace(tzinfo=None)
        elif period_field is not None and period_field.time_basis in ("utc", "offset"):
            latest_dt = to_local(raw_latest, catalog.timezone)
        else:
            latest_dt = raw_latest
        is_date_only = period_field is not None and period_field.data_type == "date"
    elif isinstance(raw_latest, date):
        latest_dt = datetime.combine(raw_latest, dt_time.min)
        is_date_only = True
    else:
        parsed = datetime.fromisoformat(str(raw_latest).replace(" ", "T"))
        if parsed.tzinfo is not None:
            latest_dt = parsed.astimezone(ZoneInfo(catalog.timezone)).replace(tzinfo=None)
        elif period_field is not None and period_field.time_basis in ("utc", "offset"):
            latest_dt = to_local(parsed, catalog.timezone)
        else:
            latest_dt = parsed
        is_date_only = period_field is not None and period_field.data_type == "date"

    if resolved.window is None:
        state: Literal["full", "partial", "none"] = "full"
    else:
        win_from = datetime.fromisoformat(resolved.window["from"])
        win_to = datetime.fromisoformat(resolved.window["to"])
        if latest_dt < win_from:
            state = "none"
        else:
            effective_end = latest_dt + timedelta(days=1) if is_date_only else latest_dt
            state = "full" if effective_end >= win_to else "partial"
    return {"state": state, "latest": latest_dt.isoformat()}


@dataclass(slots=True)
class _PreparedRun:
    """排队前已完成校验与编译的执行上下文。"""

    plan: Plan
    catalog: Catalog
    granted: Granted
    resolved: ResolvedParams
    compiled: CompiledPlan
    p_hash: str
    stmt_hash: str | None
    base_hash: str | None
    consistency_mode: Literal["transaction", "statement", "live", "file"]
    timeout_ms: int
    running_lease_ms: int
    page_size: int | None
    position: list[Any] | None
    cursor_bind: dict[str, Any] | None
    spec: ExecutionSpec


def _prepare_run(request: RunRequest, ctx: AccessContext) -> _PreparedRun:
    """执行排队前的全部前置步骤（第 1～7 步）：鉴权、目录、计划校验、参数、游标与编译。"""
    plan = request.analysis.plan(request.plan_id)
    if plan is None:
        raise Problem("NOT_FOUND", "没有找到指定的查询计划")

    granted = access.verify(ctx)
    catalog = catalog_resolve.load(request.target.source_id, request.target.structure_id)
    _check_source_usable(request.target.source_id, catalog.status, granted, ctx)
    _check_plan_permissions(request.analysis, plan, catalog, granted)

    resolved = resolve_params(plan, request.params, timezone=catalog.timezone)
    p_hash = plan_hash(request.analysis, plan)

    page_size: int | None = None
    position: list[Any] | None = None
    bind: dict[str, Any] | None = None
    if plan.mode == "detail":
        page_size = (
            min(plan.limit, limits.DETAIL_PAGE_DEFAULT)
            if request.page_size is None
            else request.page_size
        )
        bind = _cursor_bind(ctx, request, resolved, p_hash, page_size)
        if request.cursor is not None:
            raw_pos = decode_cursor(request.cursor, bind=bind)
            if not isinstance(raw_pos, list):
                raise Problem("VALIDATION_FAILED", "翻页位置已失效，请从第一页重新加载")
            position = raw_pos

    row_limits = _resolve_row_limits(ctx, catalog)
    compiled = compile_plan(
        request.analysis,
        plan,
        catalog,
        resolved,
        row_limits=row_limits,
        page_size=page_size,
        position=position,
    )

    consistency_mode = engines.consistency(request.target.source_id)
    timeout_ms = _effective_timeout_ms(request.timeout_ms, request.purpose, catalog.timeout_ms)
    running_lease_ms = _running_lease_ms(timeout_ms)
    stmt_hash = _statements_hash(compiled.main, catalog.kind)
    base_hash = _statements_hash(compiled.baseline, catalog.kind)

    spec = ExecutionSpec(
        purpose=request.purpose,
        actor_kind=ctx.actor,
        user_id=ctx.user_id if ctx.actor != "share" else None,
        share_id=ctx.share.share_id if ctx.actor == "share" and ctx.share is not None else None,
        task_id=ctx.task_id,
        board_id=ctx.board_id,
        version_id=ctx.version_id,
        plan_id=plan.id,
        plan_hash=p_hash,
        source_id=request.target.source_id,
        structure_id=catalog.structure_id,
        file_version_id=request.target.file_version_id,
        grant_epoch=catalog.grant_epoch,
        params=resolved.values,
        resolved_window=resolved.window,
        statement_hash=stmt_hash,
        consistency=consistency_mode,
        process=ctx.process,
        request_id=ctx.request_id,
    )
    return _PreparedRun(
        plan=plan,
        catalog=catalog,
        granted=granted,
        resolved=resolved,
        compiled=compiled,
        p_hash=p_hash,
        stmt_hash=stmt_hash,
        base_hash=base_hash,
        consistency_mode=consistency_mode,
        timeout_ms=timeout_ms,
        running_lease_ms=running_lease_ms,
        page_size=page_size,
        position=position,
        cursor_bind=bind,
        spec=spec,
    )


def _reverify_and_refresh(
    prep: _PreparedRun,
    request: RunRequest,
    ctx: AccessContext,
    *,
    recompile: bool,
) -> tuple[Catalog, CompiledPlan, str | None, str | None]:
    """二次/复核前/返回前复验：身份、页面、来源授权、维护状态；``grant_epoch`` 变化时重载目录复检。"""
    granted = access.verify(ctx)
    if prep.plan.mode == "detail" and not granted.allow_detail:
        raise Problem(
            "ACCESS_REVOKED", "当前分享不允许查看逐行明细", details={"plan_id": prep.plan.id}
        )
    state = _load_source_state(request.target.source_id)
    _check_source_usable(request.target.source_id, state["status"], granted, ctx)

    if state["grant_epoch"] == prep.catalog.grant_epoch:
        return prep.catalog, prep.compiled, prep.stmt_hash, prep.base_hash

    fresh_catalog = catalog_resolve.load(request.target.source_id, request.target.structure_id)
    _check_source_usable(request.target.source_id, fresh_catalog.status, granted, ctx)
    _check_plan_permissions(
        request.analysis,
        prep.plan,
        fresh_catalog,
        granted,
        allow_key_unverified=recompile,
    )
    if not recompile:
        return fresh_catalog, prep.compiled, prep.stmt_hash, prep.base_hash

    row_limits = _resolve_row_limits(ctx, fresh_catalog)
    fresh_compiled = compile_plan(
        request.analysis,
        prep.plan,
        fresh_catalog,
        prep.resolved,
        row_limits=row_limits,
        page_size=prep.page_size,
        position=prep.position,
    )
    fresh_stmt_hash = _statements_hash(fresh_compiled.main, fresh_catalog.kind)
    fresh_base_hash = _statements_hash(fresh_compiled.baseline, fresh_catalog.kind)
    return fresh_catalog, fresh_compiled, fresh_stmt_hash, fresh_base_hash


def _execute_statements(
    *,
    source_id: UUID,
    compiled: CompiledPlan,
    consistency_mode: Literal["transaction", "statement", "live", "file"],
    timeout_ms: int,
    file_version_id: UUID | None,
    execution_id: UUID,
    running_lease_ms: int,
    session_box: list[engines.Session] | None = None,
) -> tuple[Results, str, Literal["snapshot", "live", "file"]]:
    """按来源一致性策略在只读会话中执行主查询、基准和覆盖查询。"""
    if consistency_mode == "transaction":
        open_mode: engines.ReadMode = "snapshot"
    elif consistency_mode == "file":
        open_mode = "file"
    else:
        open_mode = "live"

    with engines.open_session(
        source_id,
        mode=open_mode,
        timeout_ms=timeout_ms,
        file_version_id=file_version_id if consistency_mode == "file" else None,
    ) as session:
        if session_box is not None:
            session_box.append(session)
        try:
            if consistency_mode == "statement":
                comb = compiled.combined()
                raw_rows = session.fetch(comb.select, max_rows=comb.max_rows)
                results: dict[str, Sequence[tuple[Any, ...]]] = dict(compiled.split(raw_rows))
                if compiled.coverage is not None and compiled.coverage.name not in results:
                    queue.renew_running_lease(execution_id, running_lease_ms=running_lease_ms)
                    results[compiled.coverage.name] = session.fetch(
                        compiled.coverage.select, max_rows=compiled.coverage.max_rows
                    )
                return results, "statement", "snapshot"

            stmts = [*compiled.main, *compiled.baseline]
            if compiled.coverage is not None:
                stmts.append(compiled.coverage)
            results = {}
            for idx, stmt in enumerate(stmts):
                if idx > 0:
                    queue.renew_running_lease(execution_id, running_lease_ms=running_lease_ms)
                results[stmt.name] = session.fetch(stmt.select, max_rows=stmt.max_rows)

            if consistency_mode == "transaction":
                if session.mode == "snapshot":
                    return results, "transaction", "snapshot"
                # 源库运行时拒绝快照隔离并退回已提交读，记实反映到执行记录与响应
                return results, "live", "live"
            if consistency_mode == "file":
                return results, "file", "file"
            return results, "live", "live"
        finally:
            if session_box is not None:
                session_box.clear()


def _execute_after_slot(
    prep: _PreparedRun,
    slot: Slot,
    request: RunRequest,
    ctx: AccessContext,
    session_box: list[engines.Session] | None = None,
) -> QueryResult:
    """领取并发名额后的完整同步执行流程：二次复验 → 执行与核对 →（必要时复核第 2 轮）→ 返回前三次复验。"""
    source_id = request.target.source_id
    user_id = prep.spec.user_id
    current_slot = slot
    finalized = False
    t_start = time.monotonic()

    try:
        # 1. 拿到名额后二次复验
        try:
            catalog, compiled, stmt_hash, base_hash = _reverify_and_refresh(
                prep, request, ctx, recompile=True
            )
        except Problem as exc:
            queue.finish_execution(
                current_slot.execution_id,
                source_id,
                user_id,
                status="rejected",
                error_code=exc.code,
            )
            finalized = True
            raise

        if catalog.grant_epoch != prep.catalog.grant_epoch:
            prep.catalog = catalog
            prep.compiled = compiled
            prep.stmt_hash = stmt_hash
            prep.base_hash = base_hash
            queue.update_running_meta(
                current_slot.execution_id,
                grant_epoch=catalog.grant_epoch,
                statement_hash=stmt_hash,
            )
            if not compiled.baseline:
                verdict = compiled.judge({})
                queue.finish_execution(
                    current_slot.execution_id,
                    source_id,
                    user_id,
                    status="failed",
                    error_code="VERIFICATION_INSUFFICIENT",
                    grant_epoch=catalog.grant_epoch,
                    verification={
                        "status": "insufficient",
                        "checks": {"items": verdict.checks, "unverified": verdict.unverified},
                        "baseline_hash": base_hash,
                    },
                )
                finalized = True
                raise Problem(
                    "VERIFICATION_INSUFFICIENT",
                    details={
                        "execution_id": encode_id("execution", current_slot.execution_id),
                        "unverified": verdict.unverified,
                    },
                )

        round1_diff: list[dict[str, Any]] | None = None

        while True:
            # 2. 执行主查询、基准和覆盖查询
            results, actual_consistency, read_mode = _execute_statements(
                source_id=source_id,
                compiled=prep.compiled,
                consistency_mode=prep.consistency_mode,
                timeout_ms=prep.timeout_ms,
                file_version_id=request.target.file_version_id,
                execution_id=current_slot.execution_id,
                running_lease_ms=prep.running_lease_ms,
                session_box=session_box,
            )

            # 3. 逐键逐组比较
            verdict: Verdict = prep.compiled.judge(results)

            if verdict.status == "passed":
                # 4. 返回前三次复验：期间若授权收紧、停用或维护，记 rejected 且绝不返回数据行
                try:
                    fresh_catalog, _, _, _ = _reverify_and_refresh(
                        prep, request, ctx, recompile=False
                    )
                except Problem as exc:
                    queue.finish_execution(
                        current_slot.execution_id,
                        source_id,
                        user_id,
                        status="rejected",
                        error_code=exc.code,
                        consistency=actual_consistency,
                    )
                    finalized = True
                    raise

                assembled = prep.compiled.assemble(results)
                next_cursor: str | None = None
                if assembled.position is not None and prep.cursor_bind is not None:
                    next_cursor = encode_cursor(assembled.position, bind=prep.cursor_bind)
                coverage = _compute_coverage(
                    prep.compiled, prep.plan, fresh_catalog, results, prep.resolved
                )
                r_digest = _result_digest(prep.compiled.columns, assembled.rows, assembled.totals)

                queue.finish_execution(
                    current_slot.execution_id,
                    source_id,
                    user_id,
                    status="succeeded",
                    consistency=actual_consistency,
                    grant_epoch=fresh_catalog.grant_epoch,
                    row_count=len(assembled.rows),
                    result_digest=r_digest,
                    verification={
                        "status": "passed",
                        "reason_code": None,
                        "checks": verdict.checks,
                        "diff_sample": None,
                        "baseline_hash": prep.base_hash,
                    },
                )
                finalized = True

                log.info(
                    "query_succeeded",
                    extra={
                        "execution_id": encode_id("execution", current_slot.execution_id),
                        "source_id": encode_id("source", source_id),
                        "plan_id": prep.plan.id,
                        "rounds": current_slot.round,
                        "read_mode": read_mode,
                        "row_count": len(assembled.rows),
                        "elapsed_ms": int((time.monotonic() - t_start) * 1000),
                    },
                )

                read_at_str = current_slot.started_at.astimezone(
                    ZoneInfo(fresh_catalog.timezone)
                ).isoformat()
                notices = assembled.notices if request.purpose == "preview" else ()
                return QueryResult(
                    execution_id=current_slot.execution_id,
                    plan_id=prep.plan.id,
                    read_at=read_at_str,
                    read_mode=read_mode,
                    rounds=current_slot.round,
                    window=prep.resolved.window,
                    coverage=coverage,
                    columns=prep.compiled.columns,
                    rows=assembled.rows,
                    totals=assembled.totals,
                    truncated=assembled.truncated,
                    next_cursor=next_cursor,
                    notices=notices,
                )

            if verdict.status == "insufficient":
                queue.finish_execution(
                    current_slot.execution_id,
                    source_id,
                    user_id,
                    status="failed",
                    error_code="VERIFICATION_INSUFFICIENT",
                    consistency=actual_consistency,
                    verification={
                        "status": "insufficient",
                        "reason_code": None,
                        "checks": {"items": verdict.checks, "unverified": verdict.unverified},
                        "diff_sample": None,
                        "baseline_hash": prep.base_hash,
                    },
                )
                finalized = True
                raise Problem(
                    "VERIFICATION_INSUFFICIENT",
                    details={
                        "execution_id": encode_id("execution", current_slot.execution_id),
                        "unverified": verdict.unverified,
                    },
                )

            # verdict.status == "mismatch"
            if prep.catalog.is_file or prep.consistency_mode == "file":
                # 文件版本不可变，不一致即确认算错，不复核
                queue.finish_execution(
                    current_slot.execution_id,
                    source_id,
                    user_id,
                    status="failed",
                    error_code="VERIFICATION_FAILED",
                    consistency="file",
                    verification={
                        "status": "failed",
                        "reason_code": None,
                        "checks": verdict.checks,
                        "diff_sample": verdict.diff[:20] or None,
                        "baseline_hash": prep.base_hash,
                    },
                )
                finalized = True
                details: dict[str, Any] = {
                    "execution_id": encode_id("execution", current_slot.execution_id),
                }
                if ctx.actor != "share" and verdict.diff:
                    details["diff"] = verdict.diff[:20]
                raise Problem("VERIFICATION_FAILED", details=details)

            if current_slot.round == 1:
                # 数据库第 1 轮不一致：先复验权限，再在同一事务内交接给第 2 轮（不释放并发名额）
                round1_diff = verdict.diff[:20]
                try:
                    fresh_catalog, fresh_compiled, fresh_stmt_hash, fresh_base_hash = (
                        _reverify_and_refresh(prep, request, ctx, recompile=True)
                    )
                except Problem as exc:
                    queue.reject_before_recheck(
                        current_slot.execution_id,
                        prep.spec,
                        round1_consistency=actual_consistency,
                        round1_checks=verdict.checks,
                        round1_diff=round1_diff,
                        baseline_hash=prep.base_hash,
                        reject_error_code=exc.code,
                    )
                    finalized = True
                    raise

                prep.catalog = fresh_catalog
                prep.compiled = fresh_compiled
                prep.stmt_hash = fresh_stmt_hash
                prep.base_hash = fresh_base_hash
                round2_spec = ExecutionSpec(
                    purpose=prep.spec.purpose,
                    actor_kind=prep.spec.actor_kind,
                    user_id=prep.spec.user_id,
                    share_id=prep.spec.share_id,
                    task_id=prep.spec.task_id,
                    board_id=prep.spec.board_id,
                    version_id=prep.spec.version_id,
                    plan_id=prep.spec.plan_id,
                    plan_hash=prep.spec.plan_hash,
                    source_id=prep.spec.source_id,
                    structure_id=fresh_catalog.structure_id,
                    file_version_id=prep.spec.file_version_id,
                    grant_epoch=fresh_catalog.grant_epoch,
                    params=prep.spec.params,
                    resolved_window=prep.spec.resolved_window,
                    statement_hash=fresh_stmt_hash,
                    consistency=prep.consistency_mode,
                    process=prep.spec.process,
                    request_id=prep.spec.request_id,
                )
                prep.spec = round2_spec

                current_slot = queue.start_recheck_round(
                    current_slot.execution_id,
                    round2_spec,
                    running_lease_ms=prep.running_lease_ms,
                    round1_consistency=actual_consistency,
                    round1_checks=verdict.checks,
                    round1_diff=round1_diff,
                    baseline_hash=prep.base_hash,
                )

                if not prep.compiled.baseline:
                    v_ins = prep.compiled.judge({})
                    queue.finish_execution(
                        current_slot.execution_id,
                        source_id,
                        user_id,
                        status="failed",
                        error_code="VERIFICATION_INSUFFICIENT",
                        grant_epoch=fresh_catalog.grant_epoch,
                        verification={
                            "status": "insufficient",
                            "reason_code": None,
                            "checks": {"items": v_ins.checks, "unverified": v_ins.unverified},
                            "diff_sample": None,
                            "baseline_hash": prep.base_hash,
                        },
                    )
                    finalized = True
                    raise Problem(
                        "VERIFICATION_INSUFFICIENT",
                        details={
                            "execution_id": encode_id("execution", current_slot.execution_id),
                            "unverified": v_ins.unverified,
                        },
                    )
                continue

            # 第 2 轮仍不一致：绝无第 3 轮，落库 inconclusive 且绝不返回数据行
            round2_diff = verdict.diff[:20]
            same_diff = bool(round2_diff) and round2_diff == round1_diff
            queue.finish_execution(
                current_slot.execution_id,
                source_id,
                user_id,
                status="failed",
                error_code="VERIFICATION_INCONCLUSIVE",
                consistency=actual_consistency,
                verification={
                    "status": "inconclusive",
                    "reason_code": "MISMATCH_AGAIN",
                    "checks": verdict.checks,
                    "diff_sample": round2_diff or None,
                    "baseline_hash": prep.base_hash,
                },
            )
            finalized = True
            details = {
                "execution_id": encode_id("execution", current_slot.execution_id),
                "same_diff": same_diff,
            }
            if ctx.actor != "share" and round2_diff:
                details["diff"] = round2_diff
            detail_msg = (
                "复核后仍不一致，且两次差异完全相同，请先检查关系和口径"
                if (same_diff and ctx.actor != "share")
                else "复核一次后结果仍不一致，暂时无法确认，请稍后重新核对"
            )
            raise Problem("VERIFICATION_INCONCLUSIVE", detail_msg, details=details)
    except Problem as exc:
        if not finalized:
            queue.finish_execution(
                current_slot.execution_id,
                source_id,
                user_id,
                status="failed",
                error_code=exc.code,
            )
            finalized = True
        raise
    except BaseException:
        if not finalized:
            queue.finish_execution(
                current_slot.execution_id,
                source_id,
                user_id,
                status="cancelled",
                error_code=None,
            )
            finalized = True
        raise


def _handle_compile_time_insufficient(prep: _PreparedRun) -> None:
    """编译阶段已确定缺少业务标识或引用键时直接落库 ``insufficient`` 并抛错。"""
    verdict = prep.compiled.judge({})
    exec_id = queue.record_insufficient_without_slot(
        prep.spec,
        unverified=verdict.unverified,
        checks=verdict.checks,
        baseline_hash=prep.base_hash,
    )
    raise Problem(
        "VERIFICATION_INSUFFICIENT",
        details={
            "execution_id": encode_id("execution", exec_id),
            "unverified": verdict.unverified,
        },
    )


def _call_in_worker(fn, *args, **kwargs):
    """在线程池中执行同步任务并归还数据库连接，避免测试与异步环境泄漏连接。"""
    try:
        return fn(*args, **kwargs)
    finally:
        if not connection.in_atomic_block:
            connection.close()


def run_plan_sync(request: RunRequest, ctx: AccessContext) -> QueryResult:
    """同步真实取数并核对，供 Worker、保存门禁与后台试算使用。"""
    prep = _prepare_run(request, ctx)
    if not prep.compiled.baseline:
        _handle_compile_time_insufficient(prep)
    slot = queue.acquire_sync(prep.spec, running_lease_ms=prep.running_lease_ms)
    return _execute_after_slot(prep, slot, request, ctx)


async def run_plan(request: RunRequest, ctx: AccessContext) -> QueryResult:
    """异步真实取数并核对，排队等待期间不占用工作线程。"""
    prep = await sync_to_async(_call_in_worker, thread_sensitive=False)(_prepare_run, request, ctx)
    if not prep.compiled.baseline:
        await sync_to_async(_call_in_worker, thread_sensitive=False)(
            _handle_compile_time_insufficient, prep
        )
    slot = await queue.acquire_async(prep.spec, running_lease_ms=prep.running_lease_ms)
    session_box: list[engines.Session] = []
    try:
        return await sync_to_async(_call_in_worker, thread_sensitive=False)(
            _execute_after_slot, prep, slot, request, ctx, session_box
        )
    except asyncio.CancelledError:
        for sess in list(session_box):
            sess.cancel()
        raise


# ---------------------------------------------------------------- 候选值
@dataclass(slots=True)
class _PreparedMembers:
    plan: Plan
    catalog: Catalog
    stmt: Any
    timeout_ms: int
    running_lease_ms: int
    spec: ExecutionSpec


def _prepare_members(
    request: RunRequest, param_id: str, keyword: str | None, ctx: AccessContext
) -> _PreparedMembers:
    plan = request.analysis.plan(request.plan_id)
    if plan is None:
        raise Problem("NOT_FOUND", "没有找到指定的查询计划")

    granted = access.verify(ctx)
    catalog = catalog_resolve.load(request.target.source_id, request.target.structure_id)
    _check_source_usable(request.target.source_id, catalog.status, granted, ctx)
    _check_plan_permissions(request.analysis, plan, catalog, granted)

    row_limits = _resolve_row_limits(ctx, catalog)
    stmt = compile_members(
        request.analysis, plan, catalog, param_id, keyword, row_limits=row_limits
    )
    timeout_ms = _effective_timeout_ms(request.timeout_ms, "members", catalog.timeout_ms)
    running_lease_ms = _running_lease_ms(timeout_ms)

    recorded_params: dict[str, Any] = {"param_id": param_id}
    if keyword:
        digest = hashlib.sha256(keyword.encode("utf-8")).hexdigest()[:16]
        recorded_params["keyword"] = f"sha256:{digest}"

    spec = ExecutionSpec(
        purpose="members",
        actor_kind=ctx.actor,
        user_id=ctx.user_id if ctx.actor != "share" else None,
        share_id=ctx.share.share_id if ctx.actor == "share" and ctx.share is not None else None,
        task_id=ctx.task_id,
        board_id=ctx.board_id,
        version_id=ctx.version_id,
        plan_id=plan.id,
        plan_hash=plan_hash(request.analysis, plan),
        source_id=request.target.source_id,
        structure_id=catalog.structure_id,
        file_version_id=request.target.file_version_id,
        grant_epoch=catalog.grant_epoch,
        params=recorded_params,
        resolved_window=None,
        statement_hash=_statements_hash([stmt], catalog.kind),
        consistency="file" if catalog.is_file else "live",
        process=ctx.process,
        request_id=ctx.request_id,
    )
    return _PreparedMembers(
        plan=plan,
        catalog=catalog,
        stmt=stmt,
        timeout_ms=timeout_ms,
        running_lease_ms=running_lease_ms,
        spec=spec,
    )


def _execute_members_after_slot(
    prep: _PreparedMembers,
    slot: Slot,
    request: RunRequest,
    param_id: str,
    keyword: str | None,
    ctx: AccessContext,
) -> tuple[list[str], bool]:
    source_id = request.target.source_id
    user_id = prep.spec.user_id
    finalized = False
    try:
        # 排队后二次复验
        try:
            granted = access.verify(ctx)
            state = _load_source_state(source_id)
            _check_source_usable(source_id, state["status"], granted, ctx)
            if state["grant_epoch"] != prep.catalog.grant_epoch:
                fresh_cat = catalog_resolve.load(source_id, request.target.structure_id)
                _check_source_usable(source_id, fresh_cat.status, granted, ctx)
                _check_plan_permissions(request.analysis, prep.plan, fresh_cat, granted)
                prep.catalog = fresh_cat
                prep.stmt = compile_members(
                    request.analysis,
                    prep.plan,
                    fresh_cat,
                    param_id,
                    keyword,
                    row_limits=_resolve_row_limits(ctx, fresh_cat),
                )
                queue.update_running_meta(slot.execution_id, grant_epoch=fresh_cat.grant_epoch)
        except Problem as exc:
            queue.finish_execution(
                slot.execution_id, source_id, user_id, status="rejected", error_code=exc.code
            )
            finalized = True
            raise

        mode: engines.ReadMode = "file" if prep.catalog.is_file else "live"
        with engines.open_session(
            source_id,
            mode=mode,
            timeout_ms=prep.timeout_ms,
            file_version_id=request.target.file_version_id if prep.catalog.is_file else None,
        ) as session:
            fetched = session.fetch(prep.stmt.select, max_rows=prep.stmt.max_rows)

        # 返回前三次复验
        try:
            granted_after = access.verify(ctx)
            state_after = _load_source_state(source_id)
            _check_source_usable(source_id, state_after["status"], granted_after, ctx)
            if state_after["grant_epoch"] != prep.catalog.grant_epoch:
                fresh_cat = catalog_resolve.load(source_id, request.target.structure_id)
                _check_source_usable(source_id, fresh_cat.status, granted_after, ctx)
                _check_plan_permissions(request.analysis, prep.plan, fresh_cat, granted_after)
                prep.catalog = fresh_cat
        except Problem as exc:
            queue.finish_execution(
                slot.execution_id, source_id, user_id, status="rejected", error_code=exc.code
            )
            finalized = True
            raise

        all_items = [str(r[0]) for r in fetched if r[0] is not None]
        truncated = len(all_items) > limits.MEMBERS_MAX
        items = all_items[: limits.MEMBERS_MAX]

        queue.finish_execution(
            slot.execution_id,
            source_id,
            user_id,
            status="succeeded",
            grant_epoch=prep.catalog.grant_epoch,
            row_count=len(items),
        )
        finalized = True
        return items, truncated
    except Problem as exc:
        if not finalized:
            queue.finish_execution(
                slot.execution_id, source_id, user_id, status="failed", error_code=exc.code
            )
            finalized = True
        raise
    except BaseException:
        if not finalized:
            queue.finish_execution(slot.execution_id, source_id, user_id, status="cancelled")
            finalized = True
        raise


def members_page(
    request: RunRequest, param_id: str, keyword: str | None, ctx: AccessContext
) -> tuple[list[str], bool]:
    """同步筛选候选值，返回 ``(items, truncated)``，最多 200 项。"""
    prep = _prepare_members(request, param_id, keyword, ctx)
    slot = queue.acquire_sync(prep.spec, running_lease_ms=prep.running_lease_ms)
    return _execute_members_after_slot(prep, slot, request, param_id, keyword, ctx)


async def members_page_async(
    request: RunRequest, param_id: str, keyword: str | None, ctx: AccessContext
) -> tuple[list[str], bool]:
    """异步筛选候选值，排队时不占用工作线程，返回 ``(items, truncated)``。"""
    prep = await sync_to_async(_call_in_worker, thread_sensitive=False)(
        _prepare_members, request, param_id, keyword, ctx
    )
    slot = await queue.acquire_async(prep.spec, running_lease_ms=prep.running_lease_ms)
    return await sync_to_async(_call_in_worker, thread_sensitive=False)(
        _execute_members_after_slot, prep, slot, request, param_id, keyword, ctx
    )


def members(
    request: RunRequest, param_id: str, keyword: str | None, ctx: AccessContext
) -> list[str]:
    """筛选候选值，最多 200 个，按文本排序。受授权和分享范围限制。"""
    items, _ = members_page(request, param_id, keyword, ctx)
    return items


# ---------------------------------------------------------------- 统计与探针（目录/文件更新使用）
def _system_spec(
    *,
    purpose: Literal["sample", "relation_probe", "switch_check"],
    target: Target,
    catalog: Catalog,
    stmt_hash: str | None = None,
) -> ExecutionSpec:
    process: Literal["web", "worker"] = (
        "worker" if getattr(settings, "TAO_PROCESS", "web") == "worker" else "web"
    )
    return ExecutionSpec(
        purpose=purpose,
        actor_kind="system",
        user_id=None,
        share_id=None,
        task_id=None,
        board_id=None,
        version_id=None,
        plan_id=None,
        plan_hash=None,
        source_id=target.source_id,
        structure_id=catalog.structure_id,
        file_version_id=target.file_version_id,
        grant_epoch=catalog.grant_epoch,
        params={},
        resolved_window=None,
        statement_hash=stmt_hash,
        consistency="file" if catalog.is_file else "live",
        process=process,
        request_id=None,
    )


def key_stats(
    target: Target, table_id: str, field_groups: Sequence[Sequence[str]]
) -> list[KeyStats]:
    """统计若干组列是否唯一、是否为空，只取回计数。按来源的并发和超时执行。"""
    if not field_groups:
        return []
    catalog = catalog_resolve.load(target.source_id, target.structure_id)
    if catalog.status == "maintenance":
        raise Problem("SOURCE_PAUSED")

    stmts = compile_key_stats(catalog, table_id, field_groups)
    timeout_ms = _effective_timeout_ms(None, "relation_probe", catalog.timeout_ms)
    lease_ms = _running_lease_ms(timeout_ms)
    spec = _system_spec(
        purpose="relation_probe",
        target=target,
        catalog=catalog,
        stmt_hash=_statements_hash(stmts, catalog.kind),
    )
    slot = queue.acquire_sync(spec, running_lease_ms=lease_ms)
    finalized = False
    try:
        mode: engines.ReadMode = "file" if catalog.is_file else "live"
        out: list[KeyStats] = []
        with engines.open_session(
            target.source_id,
            mode=mode,
            timeout_ms=timeout_ms,
            file_version_id=target.file_version_id if catalog.is_file else None,
        ) as session:
            for idx, stmt in enumerate(stmts):
                if idx > 0:
                    queue.renew_running_lease(slot.execution_id, running_lease_ms=lease_ms)
                fetched = session.fetch(stmt.select, max_rows=stmt.max_rows)
                if not fetched:
                    out.append(KeyStats(rows=0, distinct=0, null_rows=0))
                else:
                    r0, r1, r2 = fetched[0][0], fetched[0][1], fetched[0][2]
                    out.append(
                        KeyStats(
                            rows=exact_int(r0) if r0 is not None else 0,
                            distinct=exact_int(r1) if r1 is not None else 0,
                            null_rows=exact_int(r2) if r2 is not None else 0,
                        )
                    )
        queue.finish_execution(
            slot.execution_id, target.source_id, None, status="succeeded", row_count=len(out)
        )
        finalized = True
        return out
    except Problem as exc:
        if not finalized:
            queue.finish_execution(
                slot.execution_id,
                target.source_id,
                None,
                status="failed",
                error_code=exc.code,
            )
            finalized = True
        raise
    except BaseException:
        if not finalized:
            queue.finish_execution(slot.execution_id, target.source_id, None, status="cancelled")
            finalized = True
        raise


def match_stats(
    target: Target, pairs: Sequence[tuple[str, str]], *, samples: int = 0
) -> MatchStats:
    """统计一组键对的匹配情况。``samples`` 大于 0 时最多返回 5 个示例键，仅限允许采样的表。"""
    catalog = catalog_resolve.load(target.source_id, target.structure_id)
    if catalog.status == "maintenance":
        raise Problem("SOURCE_PAUSED")

    effective_samples = min(max(0, int(samples)), 5)
    if not pairs:
        raise Problem("PARAM_INVALID", "至少需要一对键列")

    if effective_samples > 0:
        for a, b in pairs:
            fa, fb = catalog.field(a), catalog.field(b)
            if fa is None or fb is None:
                raise Problem("PLAN_INVALID", UNAVAILABLE, details={"rule": "FIELD_UNAVAILABLE"})
            ta = catalog.tables.get(fa.table_id)
            tb = catalog.tables.get(fb.table_id)
            if ta is None or tb is None or not ta.allow_sampling or not tb.allow_sampling:
                raise Problem("SAMPLING_NOT_ALLOWED", "关联的两张表必须都允许采样")

    stmts = compile_match_stats(catalog, pairs, effective_samples)
    purpose: Literal["sample", "relation_probe"] = (
        "sample" if effective_samples > 0 else "relation_probe"
    )
    timeout_ms = _effective_timeout_ms(None, purpose, catalog.timeout_ms)
    lease_ms = _running_lease_ms(timeout_ms)
    spec = _system_spec(
        purpose=purpose,
        target=target,
        catalog=catalog,
        stmt_hash=_statements_hash(stmts, catalog.kind),
    )
    slot = queue.acquire_sync(spec, running_lease_ms=lease_ms)
    finalized = False
    try:
        mode: engines.ReadMode = "file" if catalog.is_file else "live"
        fetched_by_name: dict[str, list[tuple[Any, ...]]] = {}
        with engines.open_session(
            target.source_id,
            mode=mode,
            timeout_ms=timeout_ms,
            file_version_id=target.file_version_id if catalog.is_file else None,
        ) as session:
            for idx, stmt in enumerate(stmts):
                if idx > 0:
                    queue.renew_running_lease(slot.execution_id, running_lease_ms=lease_ms)
                fetched_by_name[stmt.name] = session.fetch(stmt.select, max_rows=stmt.max_rows)

        sum_rows = fetched_by_name.get("match_summary", [])
        uniq_rows = fetched_by_name.get("target_unique", [])
        sample_rows = fetched_by_name.get("match_samples", [])

        if sum_rows:
            s0, s1, s2 = sum_rows[0][0], sum_rows[0][1], sum_rows[0][2]
            from_rows = exact_int(s0) if s0 is not None else 0
            matched_rows = exact_int(s1) if s1 is not None else 0
            null_keys = exact_int(s2) if s2 is not None else 0
        else:
            from_rows, matched_rows, null_keys = 0, 0, 0

        if uniq_rows:
            u0, u1, u2 = uniq_rows[0][0], uniq_rows[0][1], uniq_rows[0][2]
            t_rows = exact_int(u0) if u0 is not None else 0
            t_distinct = exact_int(u1) if u1 is not None else 0
            t_nulls = exact_int(u2) if u2 is not None else 0
            target_unique = t_rows == t_distinct and t_nulls == 0
        else:
            target_unique = True

        sample_pairs = tuple((str(r[0]), str(r[1])) for r in sample_rows[:5])
        result = MatchStats(
            from_rows=from_rows,
            matched_rows=matched_rows,
            null_keys=null_keys,
            target_unique=target_unique,
            samples=sample_pairs,
        )
        queue.finish_execution(
            slot.execution_id,
            target.source_id,
            None,
            status="succeeded",
            row_count=len(sample_pairs),
        )
        finalized = True
        return result
    except Problem as exc:
        if not finalized:
            queue.finish_execution(
                slot.execution_id,
                target.source_id,
                None,
                status="failed",
                error_code=exc.code,
            )
            finalized = True
        raise
    except BaseException:
        if not finalized:
            queue.finish_execution(slot.execution_id, target.source_id, None, status="cancelled")
            finalized = True
        raise


def _format_total_decimal(value: Decimal, exponent: int) -> str:
    """将合计数值按存储指数换算成主单位并精确格式化。"""
    with localcontext(EXACT):
        shifted = value.scaleb(exponent)
        norm = shifted.normalize()
    if norm == 0:
        norm = Decimal(0)
    digits = -exponent if exponent < 0 else None
    exp = norm.as_tuple().exponent
    assert isinstance(exp, int)
    if digits is not None and -exp < digits:
        with localcontext(EXACT):
            norm = norm.quantize(Decimal(1).scaleb(-digits))
    elif exp > 0:
        with localcontext(EXACT):
            norm = norm.quantize(Decimal(1))
    return format(norm, "f")


def column_totals(target: Target, field_ids: Sequence[str]) -> dict[str, str]:
    """若干数值列的合计，用于换文件前后对比。"""
    if not field_ids:
        return {}
    catalog = catalog_resolve.load(target.source_id, target.structure_id)
    if catalog.status == "maintenance":
        raise Problem("SOURCE_PAUSED")

    by_table: dict[str, list[FieldInfo]] = {}
    for fid in dict.fromkeys(field_ids):
        info = catalog.field(fid)
        if info is None:
            raise Problem("PLAN_INVALID", UNAVAILABLE, details={"rule": "FIELD_UNAVAILABLE"})
        if info.data_type not in ("integer", "decimal"):
            raise Problem("PARAM_INVALID", f"“{info.display_name}”不是数字列，不能计算合计")
        by_table.setdefault(info.table_id, []).append(info)

    # 按表构造纯 SUM 语句，同时兼容四库与 DuckDB 文件来源
    table_stmts: list[tuple[list[FieldInfo], sa.Select]] = []
    for table_id, fields in by_table.items():
        table = catalog.tables[table_id]
        cols = [sa.column(f.physical_name) for f in fields]
        tbl = sa.table(table.physical_name, *cols, schema=table.physical_schema or None)
        aggs = [
            sa.func.sum(
                sa.cast(
                    tbl.c[f.physical_name],
                    sa.Numeric(38, 0 if f.data_type == "integer" else (f.scale or 6)),
                )
            ).label(f"s_{idx}")
            for idx, f in enumerate(fields)
        ]
        table_stmts.append((fields, sa.select(*aggs).select_from(tbl)))

    timeout_ms = _effective_timeout_ms(None, "switch_check", catalog.timeout_ms)
    lease_ms = _running_lease_ms(timeout_ms)
    spec = _system_spec(purpose="switch_check", target=target, catalog=catalog)
    slot = queue.acquire_sync(spec, running_lease_ms=lease_ms)
    finalized = False
    try:
        mode: engines.ReadMode = "file" if catalog.is_file else "live"
        totals: dict[str, str] = {}
        with engines.open_session(
            target.source_id,
            mode=mode,
            timeout_ms=timeout_ms,
            file_version_id=target.file_version_id if catalog.is_file else None,
        ) as session:
            for idx, (fields, stmt) in enumerate(table_stmts):
                if idx > 0:
                    queue.renew_running_lease(slot.execution_id, running_lease_ms=lease_ms)
                fetched = session.fetch(stmt, max_rows=1)
                row = fetched[0] if fetched else tuple(None for _ in fields)
                for f, raw in zip(fields, row, strict=True):
                    val = Decimal(0) if raw is None else Decimal(str(raw))
                    totals[f.id] = _format_total_decimal(val, f.unit_exponent or 0)
        queue.finish_execution(
            slot.execution_id,
            target.source_id,
            None,
            status="succeeded",
            row_count=len(totals),
        )
        finalized = True
        return totals
    except Problem as exc:
        if not finalized:
            queue.finish_execution(
                slot.execution_id,
                target.source_id,
                None,
                status="failed",
                error_code=exc.code,
            )
            finalized = True
        raise
    except BaseException:
        if not finalized:
            queue.finish_execution(slot.execution_id, target.source_id, None, status="cancelled")
            finalized = True
        raise


def diff_for(execution_id: UUID) -> list[dict[str, Any]]:
    """核对失败或未核实时保存的差异（30 天内有效，最多 20 组）。调用方先确认只给看板所有者。"""
    found = db_rows(
        """
        SELECT diff_sample
        FROM verification_result
        WHERE execution_id = %s
          AND diff_sample IS NOT NULL
          AND (diff_expires_at IS NULL OR diff_expires_at > now())
        """,
        [execution_id],
    )
    if not found or not found[0]["diff_sample"]:
        return []
    raw = found[0]["diff_sample"]
    parsed = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(parsed, list):
        return []
    return list(parsed)[:20]


def preflight_access(target: Target, ctx: AccessContext) -> None:
    """重新核对整份草稿前的整体鉴权检查：身份、看板、来源授权与维护状态。"""
    granted = access.verify(ctx)
    catalog = catalog_resolve.load(target.source_id, target.structure_id)
    _check_source_usable(target.source_id, catalog.status, granted, ctx)


def source_summary(target: Target) -> dict[str, Any]:
    """查询响应头部的来源展示信息（编号、名称与文件版本号）。"""
    found = db_rows(
        """
        SELECT s.id, s.name, fv.version_no AS file_version_no
        FROM data_source s
        LEFT JOIN source_file_version fv ON fv.id = %s AND fv.source_id = s.id
        WHERE s.id = %s
        """,
        [target.file_version_id, target.source_id],
    )
    if not found:
        raise Problem("NOT_FOUND")
    row = found[0]
    return {
        "id": encode_id("source", row["id"]),
        "name": row["name"],
        "file_version_no": row["file_version_no"],
    }


def read_mode_for(consistency: str | None) -> Literal["snapshot", "live", "file"] | None:
    """把库中一致性级别映射为对外 ``read_mode``。"""
    if consistency is None:
        return None
    return _CONSISTENCY_TO_READ_MODE.get(consistency)
