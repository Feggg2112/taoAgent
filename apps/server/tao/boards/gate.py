"""保存门禁：13 类阻断检测、10 分钟核对结果复用、内容摘要与版本依赖提取。

不导入 ``conversations``、``tasks``、``sharing``，读取任务取消时间与管理员待办单号走只读 SQL。
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from tao.boards.binding import is_file_kind
from tao.boards.models import Board, BoardDraft, BoardVersion
from tao.catalog import resolve as catalog_resolve
from tao.catalog.resolve import Catalog
from tao.common import limits
from tao.common.access import AccessContext
from tao.common.context import request_id
from tao.common.db import rows
from tao.common.errors import Problem
from tao.common.ids import encode_id
from tao.definitions import check as def_check
from tao.definitions import upgrade
from tao.definitions.analysis import (
    Analysis,
    FieldBinding,
    FieldColumn,
    FieldFilter,
    Plan,
    SearchFilter,
)
from tao.definitions.interaction import Interaction
from tao.definitions.page import PageDoc
from tao.query import plan_check
from tao.query import service as query_service
from tao.query.execute import plan_hash
from tao.query.types import RunRequest, Target
from tao.sources.models import DataSource

#: 预览或保存校验结果的复用窗口（分钟）
EXECUTION_REUSE_MINUTES = 10


# ---------------------------------------------------------------- 摘要与依赖提取
def content_hash(analysis: Analysis, page: PageDoc, interaction: Interaction) -> str:
    """三类定义规范化后的 SHA-256 摘要，用于版本留痕与 ``saved_version_no`` 比对。"""
    payload = {
        "analysis": analysis.to_json(),
        "page": page.to_json(),
        "interaction": interaction.to_json(),
    }
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def extract_dependencies(analysis: Analysis, catalog: Catalog) -> set[tuple[str, UUID]]:
    """提取分析定义引用的表、字段、关系和已确认业务键，写入 ``version_dependency``。"""
    deps: set[tuple[str, UUID]] = set()
    used_tables: set[str] = set()
    used_fields: set[str] = set()
    used_relations: set[str] = set()

    for plan in analysis.plans:
        used_tables.add(plan.base.table)
        used_fields.update(plan.base.grain)
        for lk in plan.lookups:
            used_tables.add(lk.table)
            used_relations.update(lk.path)
        for ru in plan.rollups:
            used_tables.add(ru.table)
            used_relations.update(ru.path)
            for rf in ru.filters:
                used_fields.add(rf.field)
            for ms in ru.measures:
                if ms.field:
                    used_fields.add(ms.field)
        for flt in plan.filters:
            if isinstance(flt, SearchFilter):
                for target in flt.targets:
                    used_fields.add(target.field)
            elif isinstance(flt, FieldFilter):
                used_fields.add(flt.field)
        for dim in plan.dimensions:
            used_fields.add(dim.field)
        for col in plan.columns:
            if isinstance(col, FieldColumn):
                used_fields.add(col.field)
        for link in plan.calibers:
            for bind in link.inputs.values():
                if isinstance(bind, FieldBinding):
                    used_fields.add(bind.field)

    for rel_id in used_relations:
        rel = catalog.relations.get(rel_id)
        if rel is None:
            continue
        deps.add(("relation", rel.uuid))
        used_tables.add(rel.from_table)
        used_tables.add(rel.to_table)
        for a, b in rel.pairs:
            used_fields.add(a)
            used_fields.add(b)
        ref_key = catalog.reference(rel.from_table, rel.to_table)
        if ref_key is not None:
            deps.add(("business_key", ref_key.uuid))

    for tid in used_tables:
        table = catalog.tables.get(tid)
        if table is not None:
            deps.add(("table", table.uuid))
            ident = catalog.identity(tid)
            if ident is not None:
                deps.add(("business_key", ident.uuid))

    for fid in used_fields:
        field = catalog.field(fid)
        if field is not None:
            deps.add(("field", field.uuid))

    return deps


# ---------------------------------------------------------------- 只读 SQL 辅助
def cancel_cutoff(board_id: UUID, draft: BoardDraft) -> datetime | None:
    """计算影响当前草稿的任务取消截止时间。

    结合 ``board_draft.recheck_since`` 与最近一次已取消任务的时间；早于最近一次正式保存时间的取消记录
    视为已被上次保存消化，不再阻断后续新草稿。
    """
    latest_saved_at = (
        BoardVersion.objects.filter(board_id=board_id)
        .order_by("-version_no")
        .values_list("created_at", flat=True)
        .first()
    )
    task_rows = rows(
        """
        SELECT max(coalesce(t.finished_at, t.cancel_requested_at, t.created_at)) AS cancelled_at
        FROM task t
        JOIN conversation c ON c.id = t.conversation_id
        WHERE c.board_id = %s AND t.status = 'cancelled'
        """,
        [board_id],
    )
    task_cancelled = task_rows[0]["cancelled_at"] if task_rows else None
    if (
        task_cancelled is not None
        and latest_saved_at is not None
        and task_cancelled <= latest_saved_at
    ):
        task_cancelled = None

    candidates = [t for t in (draft.recheck_since, task_cancelled) if t is not None]
    return max(candidates) if candidates else None


def _open_relation_tickets(board_id: UUID, source_id: UUID) -> list[dict[str, Any]]:
    """查询该看板会话下处于待处理或暂缓的关系管理员待办。"""
    return rows(
        """
        SELECT ar.ticket_no, ar.relation_id, ar.from_table_id, ar.to_table_id,
               ar.reason, t.status AS task_status
        FROM admin_request ar
        JOIN task t ON t.id = ar.task_id
        JOIN conversation c ON c.id = t.conversation_id
        WHERE c.board_id = %s
          AND ar.source_id = %s
          AND ar.kind = 'relation'
          AND ar.status IN ('open', 'deferred')
        ORDER BY ar.created_at ASC
        """,
        [board_id, source_id],
    )


def _latest_execution(
    *,
    board_id: UUID,
    plan_id: str,
    p_hash: str,
    source_id: UUID,
    structure_id: UUID,
    file_version_id: UUID | None,
    grant_epoch: int,
) -> dict[str, Any] | None:
    """读取匹配当前计划摘要、结构、文件版本与授权版本的最近一次已结束执行记录。"""
    found = rows(
        """
        SELECT q.id, q.status, q.error_code, q.started_at, q.finished_at,
               v.status AS verification_status, v.reason_code
        FROM query_execution q
        LEFT JOIN verification_result v ON v.execution_id = q.id
        WHERE q.board_id = %(board_id)s
          AND q.plan_id = %(plan_id)s
          AND q.plan_hash = %(plan_hash)s
          AND q.source_id = %(source_id)s
          AND q.structure_id = %(structure_id)s
          AND q.file_version_id IS NOT DISTINCT FROM %(file_version_id)s
          AND q.grant_epoch = %(grant_epoch)s
          AND q.purpose IN ('preview', 'save_check')
          AND q.status NOT IN ('queued', 'running', 'cancelled')
        ORDER BY coalesce(q.started_at, q.queued_at) DESC, q.round DESC, q.id DESC
        LIMIT 1
        """,
        {
            "board_id": board_id,
            "plan_id": plan_id,
            "plan_hash": p_hash,
            "source_id": source_id,
            "structure_id": structure_id,
            "file_version_id": file_version_id,
            "grant_epoch": grant_epoch,
        },
    )
    return found[0] if found else None


def find_reusable_execution(
    *,
    board_id: UUID,
    plan_id: str,
    p_hash: str,
    source_id: UUID,
    structure_id: UUID,
    file_version_id: UUID | None,
    grant_epoch: int,
    after: datetime | None = None,
) -> UUID | None:
    """查找 10 分钟内可直接复用的核对通过记录（且晚于任务取消时间）。"""
    found = rows(
        """
        SELECT q.id
        FROM query_execution q
        JOIN verification_result v ON v.execution_id = q.id
        WHERE q.board_id = %(board_id)s
          AND q.plan_id = %(plan_id)s
          AND q.plan_hash = %(plan_hash)s
          AND q.source_id = %(source_id)s
          AND q.structure_id = %(structure_id)s
          AND q.file_version_id IS NOT DISTINCT FROM %(file_version_id)s
          AND q.grant_epoch = %(grant_epoch)s
          AND q.purpose IN ('preview', 'save_check')
          AND q.status = 'succeeded'
          AND v.status = 'passed'
          AND q.started_at >= now() - (%(minutes)s * interval '1 minute')
          AND (%(after)s::timestamptz IS NULL OR q.started_at > %(after)s)
        ORDER BY q.started_at DESC, q.id DESC
        LIMIT 1
        """,
        {
            "board_id": board_id,
            "plan_id": plan_id,
            "plan_hash": p_hash,
            "source_id": source_id,
            "structure_id": structure_id,
            "file_version_id": file_version_id,
            "grant_epoch": grant_epoch,
            "minutes": EXECUTION_REUSE_MINUTES,
            "after": after,
        },
    )
    return found[0]["id"] if found else None


def _has_passed_after(
    *,
    board_id: UUID,
    plan_id: str,
    p_hash: str,
    source_id: UUID,
    structure_id: UUID,
    file_version_id: UUID | None,
    grant_epoch: int,
    after: datetime,
) -> bool:
    found = rows(
        """
        SELECT 1
        FROM query_execution q
        JOIN verification_result v ON v.execution_id = q.id
        WHERE q.board_id = %(board_id)s
          AND q.plan_id = %(plan_id)s
          AND q.plan_hash = %(plan_hash)s
          AND q.source_id = %(source_id)s
          AND q.structure_id = %(structure_id)s
          AND q.file_version_id IS NOT DISTINCT FROM %(file_version_id)s
          AND q.grant_epoch = %(grant_epoch)s
          AND q.purpose IN ('preview', 'save_check')
          AND q.status = 'succeeded'
          AND v.status = 'passed'
          AND q.started_at > %(after)s
        LIMIT 1
        """,
        {
            "board_id": board_id,
            "plan_id": plan_id,
            "plan_hash": p_hash,
            "source_id": source_id,
            "structure_id": structure_id,
            "file_version_id": file_version_id,
            "grant_epoch": grant_epoch,
            "after": after,
        },
    )
    return bool(found)


# ---------------------------------------------------------------- 阻断项收集
def _blocker(
    code: str,
    message: str,
    *,
    question_id: str | None = None,
    caliber_id: str | None = None,
    plan_id: str | None = None,
    page_id: str | None = None,
    widget_id: str | None = None,
    execution_id: str | None = None,
    rule: str | None = None,
    ticket_no: int | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {"code": code, "message": message}
    for key, val in (
        ("question_id", question_id),
        ("caliber_id", caliber_id),
        ("plan_id", plan_id),
        ("page_id", page_id),
        ("widget_id", widget_id),
        ("execution_id", execution_id),
        ("rule", rule),
        ("ticket_no", ticket_no),
    ):
        if val is not None:
            out[key] = val
    return out


def blockers_for_draft(
    board: Board,
    draft: BoardDraft,
    user_id: UUID,
    *,
    preview_confirmed: bool | None = None,
    analysis: Analysis | None = None,
    page: PageDoc | None = None,
    interaction: Interaction | None = None,
) -> list[dict[str, Any]]:
    """收集当前草稿全部阻断项（覆盖全部 13 类阻断代码）。"""
    out: list[dict[str, Any]] = []
    source = DataSource.objects.filter(id=board.source_id, deleted_at__isnull=True).first()
    granted = source is not None and catalog_resolve.has_grant(board.source_id, user_id)
    if not granted:
        out.append(_blocker("ACCESS_REVOKED", "已失去该数据源的访问权限"))

    if preview_confirmed is False:
        out.append(_blocker("PREVIEW_NOT_CONFIRMED", "请先预览并确认结果后再保存正式版本"))

    # 1. 结构与引用校验（第 1、2 步）
    try:
        a_doc = analysis if analysis is not None else upgrade.load_analysis(draft.analysis)
        p_doc = page if page is not None else upgrade.load_page(draft.page)
        i_doc = (
            interaction if interaction is not None else upgrade.load_interaction(draft.interaction)
        )
    except Problem as exc:
        out.append(_blocker("SCHEMA_INVALID", exc.detail, rule="SCHEMA_UNSUPPORTED"))
        return out

    plan_questions = {p.id: (p.question_ids[0] if p.question_ids else None) for p in a_doc.plans}

    checked = def_check.check_definitions(a_doc, p_doc, i_doc)
    seen_missing_caliber: set[tuple[str | None, str | None]] = set()
    for issue in checked.issues:
        if issue.rule == "EMPTY_PAGE":
            out.append(_blocker("EMPTY_PAGE", issue.message, page_id=issue.page_id))
        elif issue.rule == "CALIBER_INPUT_MISSING":
            key = (issue.plan_id, issue.caliber_id)
            if key not in seen_missing_caliber:
                seen_missing_caliber.add(key)
                out.append(
                    _blocker(
                        "CALIBER_INPUT_MISSING",
                        issue.message,
                        plan_id=issue.plan_id,
                        caliber_id=issue.caliber_id,
                        question_id=plan_questions.get(issue.plan_id or ""),
                    )
                )
        else:
            out.append(
                _blocker(
                    "SCHEMA_INVALID",
                    issue.message,
                    rule=issue.rule,
                    plan_id=issue.plan_id,
                    caliber_id=issue.caliber_id,
                    page_id=issue.page_id,
                    widget_id=issue.widget_id,
                )
            )

    # 2. 业务校验（第 3 步：口径、关系、权限、业务标识）
    catalog: Catalog | None = None
    target_structure_id: UUID | None = None
    target_file_version_id: UUID | None = None
    if source is not None and granted:
        if is_file_kind(source.kind):
            target_file_version_id = draft.file_version_id
            target_structure_id = draft.structure_id
        else:
            target_structure_id = source.current_structure_id
        if target_structure_id is not None:
            try:
                catalog = catalog_resolve.load(source.id, target_structure_id)
            except Problem:
                catalog = None

    tickets = _open_relation_tickets(board.id, board.source_id) if source is not None else []
    matched_tickets: set[int] = set()

    def _find_ticket_no(relation_id: str | None) -> int | None:
        if not tickets:
            return None
        rel = catalog.relations.get(relation_id) if (catalog and relation_id) else None
        for tk in tickets:
            if rel is not None and (
                tk["relation_id"] == rel.uuid
                or (
                    catalog.tables.get(rel.from_table)
                    and catalog.tables.get(rel.to_table)
                    and tk["from_table_id"] == catalog.tables[rel.from_table].uuid
                    and tk["to_table_id"] == catalog.tables[rel.to_table].uuid
                )
            ):
                matched_tickets.add(tk["ticket_no"])
                return int(tk["ticket_no"])
        return None

    if catalog is not None:
        for pi in plan_check.check_analysis(a_doc, catalog):
            q_id = plan_questions.get(pi.plan_id or "")
            if pi.rule == "CALIBER_INPUT_MISSING":
                key = (pi.plan_id, pi.caliber_id)
                if key not in seen_missing_caliber:
                    seen_missing_caliber.add(key)
                    out.append(
                        _blocker(
                            "CALIBER_INPUT_MISSING",
                            pi.message,
                            plan_id=pi.plan_id,
                            caliber_id=pi.caliber_id,
                            question_id=q_id,
                        )
                    )
            elif pi.rule == "CALIBER_UNCONFIRMED":
                out.append(
                    _blocker(
                        "CALIBER_UNCONFIRMED",
                        pi.message,
                        plan_id=pi.plan_id,
                        caliber_id=pi.caliber_id,
                        question_id=q_id,
                    )
                )
            elif pi.rule == "RELATION_UNCONFIRMED":
                rel_id = pi.details.get("relation_id")
                rel = catalog.relations.get(rel_id) if rel_id else None
                if rel is not None and rel.decision == "rejected":
                    out.append(
                        _blocker(
                            "RELATION_REJECTED",
                            "计划用到的关系已被拒绝",
                            plan_id=pi.plan_id,
                            question_id=q_id,
                        )
                    )
                else:
                    ticket_no = _find_ticket_no(rel_id)
                    out.append(
                        _blocker(
                            "RELATION_PENDING",
                            pi.message,
                            plan_id=pi.plan_id,
                            question_id=q_id,
                            ticket_no=ticket_no,
                        )
                    )
            elif pi.rule == "ACCESS_REVOKED":
                out.append(_blocker("ACCESS_REVOKED", pi.message, plan_id=pi.plan_id))
            elif pi.rule == "KEY_UNVERIFIED":
                out.append(_blocker("VERIFICATION_INSUFFICIENT", pi.message, plan_id=pi.plan_id))
            else:
                out.append(
                    _blocker(
                        "SCHEMA_INVALID",
                        pi.message,
                        rule=pi.rule,
                        plan_id=pi.plan_id,
                        caliber_id=pi.caliber_id,
                    )
                )

    # 仍有处于等待管理员处理的关系待办但尚未落到计划里时也提示出来
    for tk in tickets:
        if tk["ticket_no"] not in matched_tickets and tk["task_status"] == "waiting_admin":
            out.append(
                _blocker(
                    "RELATION_PENDING",
                    tk["reason"] or "存在待确认的表关系",
                    ticket_no=int(tk["ticket_no"]),
                )
            )

    # 3. 任务取消后的重新核对门禁
    cutoff = cancel_cutoff(board.id, draft)
    if cutoff is not None:
        if not a_doc.plans:
            out.append(
                _blocker(
                    "TASK_CANCELLED",
                    "任务已取消，请先重新核对并确认预览后再保存",
                )
            )
        elif catalog is None or target_structure_id is None:
            out.append(
                _blocker(
                    "TASK_CANCELLED",
                    "任务已取消，请先重新核对全部计划并确认预览后再保存",
                )
            )
        else:
            all_rechecked = all(
                _has_passed_after(
                    board_id=board.id,
                    plan_id=plan.id,
                    p_hash=plan_hash(a_doc, plan),
                    source_id=board.source_id,
                    structure_id=target_structure_id,
                    file_version_id=target_file_version_id,
                    grant_epoch=catalog.grant_epoch,
                    after=cutoff,
                )
                for plan in a_doc.plans
            )
            if not all_rechecked:
                out.append(
                    _blocker(
                        "TASK_CANCELLED",
                        "任务已取消，请先重新核对全部计划并确认预览后再保存",
                    )
                )

    # 4. 最近一次取数与核对结论（只检查匹配当前计划与环境快照的最近结果）
    if catalog is not None and target_structure_id is not None:
        for plan in a_doc.plans:
            latest = _latest_execution(
                board_id=board.id,
                plan_id=plan.id,
                p_hash=plan_hash(a_doc, plan),
                source_id=board.source_id,
                structure_id=target_structure_id,
                file_version_id=target_file_version_id,
                grant_epoch=catalog.grant_epoch,
            )
            if latest is None:
                continue
            exec_ref = encode_id("execution", latest["id"])
            v_status = latest["verification_status"]
            if v_status == "passed":
                continue
            if v_status == "failed":
                out.append(
                    _blocker(
                        "VERIFICATION_FAILED",
                        f"计划“{plan.title}”的核对结果不一致",
                        plan_id=plan.id,
                        execution_id=exec_ref,
                    )
                )
            elif v_status == "inconclusive":
                out.append(
                    _blocker(
                        "VERIFICATION_INCONCLUSIVE",
                        f"计划“{plan.title}”尚未核实，请重新核对",
                        plan_id=plan.id,
                        execution_id=exec_ref,
                    )
                )
            elif v_status == "insufficient":
                out.append(
                    _blocker(
                        "VERIFICATION_INSUFFICIENT",
                        f"计划“{plan.title}”缺少核对依据",
                        plan_id=plan.id,
                        execution_id=exec_ref,
                    )
                )
            elif latest["status"] in ("failed", "rejected"):
                if latest["error_code"] == "ACCESS_REVOKED":
                    out.append(
                        _blocker(
                            "ACCESS_REVOKED",
                            f"计划“{plan.title}”没有访问权限",
                            plan_id=plan.id,
                            execution_id=exec_ref,
                        )
                    )
                else:
                    out.append(
                        _blocker(
                            "EXECUTION_FAILED",
                            f"计划“{plan.title}”取数失败，请重新核对",
                            plan_id=plan.id,
                            execution_id=exec_ref,
                        )
                    )

    return out


# ---------------------------------------------------------------- 事务外核对执行
def _problem_to_blocker(plan: Plan, exc: Problem) -> dict[str, Any]:
    exec_id = exc.details.get("execution_id")
    exec_ref = str(exec_id) if exec_id is not None else None
    code_map = {
        "VERIFICATION_FAILED": "VERIFICATION_FAILED",
        "VERIFICATION_INCONCLUSIVE": "VERIFICATION_INCONCLUSIVE",
        "VERIFICATION_INSUFFICIENT": "VERIFICATION_INSUFFICIENT",
        "ACCESS_REVOKED": "ACCESS_REVOKED",
        "CALIBER_UNCONFIRMED": "CALIBER_UNCONFIRMED",
        "CALIBER_INPUT_MISSING": "CALIBER_INPUT_MISSING",
        "RELATION_UNCONFIRMED": "RELATION_PENDING",
        "RELATION_REJECTED": "RELATION_REJECTED",
    }
    blocker_code = code_map.get(exc.code, "EXECUTION_FAILED")
    return _blocker(blocker_code, exc.detail, plan_id=plan.id, execution_id=exec_ref)


def verify_plans_for_save(
    *,
    board: Board,
    draft: BoardDraft,
    analysis: Analysis,
    target: Target,
    grant_epoch: int,
    user_id: UUID,
    session_epoch: int,
) -> dict[str, str]:
    """在事务外核对草稿里的全部计划，返回 ``plan_id -> execution_ref``。

    10 分钟内已有同计划/同结构/同文件/同授权版本的 ``passed`` 记录直接复用；其余现场执行，
    整个保存请求总预算 60 秒，超时抛 504 ``QUERY_TIMEOUT``（已通过记录保留）。
    """
    cutoff = cancel_cutoff(board.id, draft)
    deadline = time.monotonic() + limits.SAVE_TIMEOUT_S
    evidence_executions: dict[str, str] = {}
    exec_blockers: list[dict[str, Any]] = []

    for plan in analysis.plans:
        p_hash = plan_hash(analysis, plan)
        reused = find_reusable_execution(
            board_id=board.id,
            plan_id=plan.id,
            p_hash=p_hash,
            source_id=board.source_id,
            structure_id=target.structure_id,
            file_version_id=target.file_version_id,
            grant_epoch=grant_epoch,
            after=cutoff,
        )
        if reused is not None:
            evidence_executions[plan.id] = encode_id("execution", reused)
            continue

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Problem("QUERY_TIMEOUT", "保存校验超过 60 秒，已通过的核对结果已保留，请重试")

        req = RunRequest(
            analysis=analysis,
            plan_id=plan.id,
            target=target,
            purpose="save_check",
            params={},
            timeout_ms=min(limits.AUTHORING_TIMEOUT_MS, max(1000, int(remaining * 1000))),
        )
        ctx = AccessContext(
            actor="user",
            process="web",
            user_id=user_id,
            session_epoch=session_epoch,
            board_id=board.id,
            version_id=None,
            request_id=request_id.get(),
        )
        try:
            result = query_service.run_plan_sync(req, ctx)
            evidence_executions[plan.id] = encode_id("execution", result.execution_id)
        except Problem as exc:
            if exc.code == "QUERY_TIMEOUT":
                raise Problem(
                    "QUERY_TIMEOUT", "保存校验超时，已通过的核对结果已保留，请重试"
                ) from None
            if exc.code in (
                "SOURCE_PAUSED",
                "SOURCE_UNAVAILABLE",
                "SOURCE_BUSY",
                "ACCOUNT_DISABLED",
                "UNAUTHENTICATED",
                "BOARD_ARCHIVED",
                "DATA_DETACHED",
            ):
                raise
            exec_blockers.append(_problem_to_blocker(plan, exc))

    if exec_blockers:
        raise Problem("SAVE_BLOCKED", details={"blockers": exec_blockers})

    return evidence_executions


def filter_validation_issues(
    analysis: Analysis, page: PageDoc, interaction: Interaction, catalog: Catalog | None
) -> list[dict[str, Any]]:
    """组合 ``definitions.check`` 与 ``query.plan_check`` 返回完整 ``DefinitionIssue`` 列表。"""
    checked = def_check.check_definitions(analysis, page, interaction)
    errors: list[dict[str, Any]] = []
    seen_missing: set[tuple[str | None, str | None]] = set()
    for issue in checked.issues:
        if issue.rule == "CALIBER_INPUT_MISSING":
            seen_missing.add((issue.plan_id, issue.caliber_id))
        errors.append(
            {
                "rule": issue.rule,
                "message": issue.message,
                "document": issue.document,
                "path": issue.path or None,
                "plan_id": issue.plan_id,
                "caliber_id": issue.caliber_id,
                "widget_id": issue.widget_id,
            }
        )

    if checked.analysis is not None and catalog is not None:
        for pi in plan_check.check_analysis(checked.analysis, catalog):
            if pi.rule == "CALIBER_INPUT_MISSING" and (pi.plan_id, pi.caliber_id) in seen_missing:
                continue
            errors.append(
                {
                    "rule": pi.rule,
                    "message": pi.message,
                    "document": "analysis",
                    "path": pi.path,
                    "plan_id": pi.plan_id,
                    "caliber_id": pi.caliber_id,
                    "widget_id": None,
                }
            )
    return errors


def insert_dependencies(version_id: UUID, deps: Sequence[tuple[str, UUID]]) -> None:
    """批量写入 ``version_dependency``，使用原生 SQL 规避复合主键批量写入兼容问题。"""
    if not deps:
        return
    from django.db import connection

    with connection.cursor() as cur:
        cur.executemany(
            "INSERT INTO version_dependency (version_id, kind, ref_id)"
            " VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            [(version_id, kind, ref_id) for kind, ref_id in deps],
        )
