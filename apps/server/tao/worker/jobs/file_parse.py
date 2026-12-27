"""文件解析后台任务（``kind = "file_parse"``）。

由 Worker 顶层编排（``sources`` 不能反向导入 ``catalog`` / ``query`` / ``boards``）：
1. 将暂存原始文件提升到正式目录；
2. 收集当前结构的已确认列类型（换版时按已确认类型严格解析）；
3. 在受限子进程中执行解析并写出 Parquet 与 ``manifest.json``；
4. 失败或首次 GB18030 猜测编码时停在 ``needs_action`` / ``failed``，原文件版本不受影响；
5. 调用 ``catalog.structure.register`` 登记结构快照，并在新文件上统计已确认的业务键、
   关系匹配率、金额合计与时间覆盖范围；
6. 无待处理变化且无解析/校验问题时自动启用新文件版本（个人文件首次就绪同时置来源 ``active``、
   自动识别候选业务键与关系），并主动尝试将兼容页面和草稿切换到新版。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from django.db import transaction
from django.db.models import F
from django.db.models.functions import Now

from tao.audit import service as audit
from tao.boards import binding as boards_binding
from tao.catalog import evidence as catalog_evidence
from tao.catalog import identify as catalog_identify
from tao.catalog import resolve as catalog_resolve
from tao.catalog import snapshot as catalog_snapshot
from tao.catalog import structure as catalog_structure
from tao.catalog.evidence import CheckPlan, Checks, KeyStat, MatchStat
from tao.catalog.models import (
    BusinessKeyConfirmation,
    CatalogTable,
    RelationConfirmation,
)
from tao.common import limits
from tao.common.access import AccessContext
from tao.common.db import atomic, lock
from tao.common.errors import Problem
from tao.common.events import SourceDataChanged, emit
from tao.common.files import FileStore, store
from tao.common.ids import decode_id, encode_id
from tao.definitions import upgrade
from tao.query import service as query_service
from tao.query.tree import RuleViolation
from tao.query.types import RunRequest, Target
from tao.sources.files import runner
from tao.sources.files import service as files_service
from tao.sources.models import (
    DataSource,
    SourceFileContent,
    SourceFileVersion,
    StructureRevision,
)
from tao.tasks.registry import TaskRun

log = logging.getLogger("tao.worker")

#: 可通过 parse-config 修正的解析错误，文件停在 needs_action；其余不可修复错误停在 failed
_CONFIGURABLE_CSV_CODES = frozenset({"ENCODING_UNKNOWN", "DELIMITER_UNKNOWN", "DATE_AMBIGUOUS"})
_CONFIGURABLE_EXCEL_CODES = frozenset({"HEADER_INVALID", "DATE_AMBIGUOUS"})


def _failure_status(file_format: str, failure_code: str) -> str:
    if file_format == "csv":
        return "needs_action" if failure_code in _CONFIGURABLE_CSV_CODES else "failed"
    return "needs_action" if failure_code in _CONFIGURABLE_EXCEL_CODES else "failed"


def _expected_types_from_current(source: DataSource) -> dict[tuple[str | None, str], str]:
    """读取来源当前结构中各列的已确认类型，供文件换版时严格解析。"""
    if source.current_structure_id is None:
        return {}
    rev = StructureRevision.objects.filter(
        id=source.current_structure_id, source_id=source.id
    ).first()
    if rev is None:
        return {}
    snap = catalog_snapshot.from_json(rev.snapshot)
    expected: dict[tuple[str | None, str], str] = {}
    for t in snap.tables:
        sheet_key = None if source.kind == "csv" else t.name
        for f in t.fields:
            expected[(sheet_key, f.name)] = f.data_type
    return expected


def _collect_file_checks(plan: CheckPlan, target: Target, *, run: TaskRun | None = None) -> Checks:
    """在新文件版本上采集业务标识与关系的统计计数，超时记为 ``None``。"""

    def _key_stats(
        table_ref: str, groups: Sequence[tuple[str, ...]]
    ) -> dict[tuple[str, ...], KeyStat | None]:
        if not groups:
            return {}
        if run is not None:
            run.check()
        try:
            stats = query_service.key_stats(target, table_ref, [list(g) for g in groups])
            return {g: stats[i] if i < len(stats) else None for i, g in enumerate(groups)}
        except Problem as exc:
            if exc.code != "QUERY_TIMEOUT":
                raise
        out: dict[tuple[str, ...], KeyStat | None] = {}
        for g in groups:
            if run is not None:
                run.check()
            try:
                one = query_service.key_stats(target, table_ref, [list(g)])
                out[g] = one[0] if one else None
            except Problem as exc:
                if exc.code == "QUERY_TIMEOUT":
                    out[g] = None
                else:
                    raise
        return out

    def _match_stats(pairs: tuple[tuple[str, str], ...]) -> MatchStat | None:
        if run is not None:
            run.check()
        try:
            return query_service.match_stats(target, list(pairs), samples=0)
        except Problem as exc:
            if exc.code == "QUERY_TIMEOUT":
                return None
            raise

    return catalog_evidence.collect(plan, key_stats=_key_stats, match_stats=_match_stats)


def _check_keys_and_relations(
    source: DataSource,
    fv: SourceFileVersion,
    structure_id: UUID,
    *,
    run: TaskRun,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """在更新后的新文件上重新核查当前已确认的全部业务键与关系。

    Returns:
        ``(keys_summary, relations_summary, has_broken)``。
    """
    if source.current_structure_id is None:
        return [], [], False

    plan = catalog_structure.plan_checks(source.id, structure_id)
    target = Target(
        source_id=source.id,
        structure_id=structure_id,
        file_version_id=fv.id,
    )

    checks = Checks()
    if plan:
        try:
            checks = _collect_file_checks(plan, target, run=run)
        except RuleViolation as exc:
            if exc.code != "ENGINE_UNSUPPORTED":
                raise
            log.warning(
                "file_parse_checks_skipped_adapter_inactive",
                extra={"source_id": str(source.id), "kind": source.kind},
            )
            return [], [], False

    keys_out: list[dict[str, Any]] = []
    relations_out: list[dict[str, Any]] = []
    broken = False

    checked_key_refs: set[str] = set()
    for kc in plan.keys:
        checked_key_refs.add(kc.ref)
        stat = checks.keys.get(kc.ref)
        doubts = catalog_evidence.key_doubts(stat)
        if doubts:
            broken = True
        keys_out.append(
            {
                "table": kc.table_name,
                "unique": not doubts,
                "empty_rows": stat.null_rows if stat else 0,
            }
        )

    # 已确认但键列在新结构中缺失/改名/变型的业务标识也记为不通过
    table_names = {t.id: t.display_name for t in CatalogTable.objects.filter(source_id=source.id)}
    for conf in BusinessKeyConfirmation.objects.filter(
        structure_id=source.current_structure_id,
        status="confirmed",
        kind="identity",
        business_key__table__source_id=source.id,
    ):
        ref = encode_id("business_key", conf.business_key_id)
        if ref not in checked_key_refs:
            broken = True
            keys_out.append(
                {
                    "table": table_names.get(conf.table_id, ""),
                    "unique": False,
                    "empty_rows": 0,
                }
            )

    checked_rel_refs: set[str] = set()
    for mc in plan.matches:
        stat = checks.matches.get(mc.ref)
        is_ref_key = mc.ref.startswith("bk_")
        doubts = catalog_evidence.match_doubts(stat, mc.before, reference=is_ref_key)
        if doubts:
            broken = True
        if not is_ref_key:
            checked_rel_refs.add(mc.ref)
            now_rate = (
                catalog_evidence.match_rate(stat.from_rows, stat.matched_rows, stat.null_keys)
                if stat is not None
                else None
            )
            relations_out.append(
                {
                    "id": mc.ref,
                    "matched_before": catalog_evidence.show_rate(mc.before),
                    "matched_now": catalog_evidence.show_rate(now_rate),
                    "ok": not doubts,
                }
            )

    for conf in RelationConfirmation.objects.filter(
        structure_id=source.current_structure_id,
        status="confirmed",
        relation__source_id=source.id,
    ):
        ref = encode_id("relation", conf.relation_id)
        if ref not in checked_rel_refs:
            broken = True
            relations_out.append(
                {
                    "id": ref,
                    "matched_before": catalog_evidence.show_rate(
                        catalog_evidence.rate_of(conf.evidence)
                    ),
                    "matched_now": None,
                    "ok": False,
                }
            )

    return keys_out, relations_out, broken


def _identify_personal_first_upload(
    source: DataSource, fv: SourceFileVersion, structure_id: UUID, *, run: TaskRun
) -> None:
    """个人文件首次解析就绪后自动识别候选业务标识与关系（失败或适配器未启用时不阻断使用）。"""
    table_ids = list(
        CatalogTable.objects.filter(source_id=source.id, is_missing=False)
        .order_by("physical_name", "id")
        .values_list("id", flat=True)
    )
    if not table_ids:
        return
    try:
        key_cands, rel_cands = catalog_identify.propose_candidates(source.id, table_ids)
        if not key_cands and not rel_cands:
            return
        target = Target(source_id=source.id, structure_id=structure_id, file_version_id=fv.id)

        groups_by_table: dict[UUID, list[tuple[UUID, ...]]] = {}
        for kc in key_cands:
            if kc.kind == "identity":
                groups_by_table.setdefault(kc.table_id, []).append(kc.field_ids)
        for rc in rel_cands:
            groups_by_table.setdefault(rc.from_table_id, []).append(tuple(p[0] for p in rc.pairs))
            groups_by_table.setdefault(rc.to_table_id, []).append(tuple(p[1] for p in rc.pairs))

        k_stats: dict[tuple[UUID, tuple[UUID, ...]], KeyStat | None] = {}
        for tid, groups in groups_by_table.items():
            uniq_groups = list(dict.fromkeys(groups))
            run.check()
            enc_groups = [[encode_id("field", fid) for fid in g] for g in uniq_groups]
            try:
                stats = query_service.key_stats(target, encode_id("table", tid), enc_groups)
                for idx, g in enumerate(uniq_groups):
                    k_stats[(tid, g)] = stats[idx] if idx < len(stats) else None
            except Problem as exc:
                if exc.code == "QUERY_TIMEOUT":
                    for g in uniq_groups:
                        k_stats[(tid, g)] = None
                else:
                    raise

        m_stats: dict[tuple[tuple[UUID, UUID], ...], MatchStat | None] = {}
        sampled_pairs: set[tuple[tuple[UUID, UUID], ...]] = set()
        for rc in rel_cands:
            from_cols = tuple(p[0] for p in rc.pairs)
            to_cols = tuple(p[1] for p in rc.pairs)
            from_st = k_stats.get((rc.from_table_id, from_cols))
            to_st = k_stats.get((rc.to_table_id, to_cols))
            from_uniq = (
                None
                if from_st is None
                else (from_st.rows == from_st.distinct and from_st.null_rows == 0)
            )
            to_uniq = (
                None if to_st is None else (to_st.rows == to_st.distinct and to_st.null_rows == 0)
            )
            if from_uniq is False and to_uniq is False:
                continue
            query_pairs = (
                tuple((tf, ff) for ff, tf in rc.pairs)
                if (from_uniq is True and to_uniq is False)
                else rc.pairs
            )
            if query_pairs not in sampled_pairs:
                sampled_pairs.add(query_pairs)
                run.check()
                try:
                    m_stats[query_pairs] = query_service.match_stats(
                        target,
                        [(encode_id("field", a), encode_id("field", b)) for a, b in query_pairs],
                        samples=0,
                    )
                except Problem as exc:
                    if exc.code == "QUERY_TIMEOUT":
                        m_stats[query_pairs] = None
                    else:
                        raise

        catalog_identify.apply_identification(
            source.id,
            table_ids,
            key_candidates=key_cands,
            relation_candidates=rel_cands,
            key_stats=k_stats,
            match_stats=m_stats,
            sampled_pairs=sampled_pairs,
            actor_id=None,
        )
    except RuleViolation as exc:
        if exc.code != "ENGINE_UNSUPPORTED":
            raise
    except Problem as exc:
        log.warning(
            "file_parse_personal_identify_skipped",
            extra={"source_id": str(source.id), "code": exc.code},
        )


def evaluate_page_for_switch(
    source: DataSource,
    target_fv: SourceFileVersion,
    analysis_json: dict[str, Any],
    page_json: dict[str, Any],
    board_id: UUID,
    version_id: UUID | None,
) -> list[dict[str, Any]]:
    """Worker 侧单页兼容性检查与全计划试算（60 秒总预算），返回不兼容问题列表。"""
    assert target_fv.structure_id is not None
    analysis = upgrade.load_analysis(analysis_json)
    page = upgrade.load_page(page_json)
    issues = boards_binding._compatibility_issues(analysis, page, source, target_fv.structure_id)
    if issues or not analysis.plans:
        return issues

    widgets_map = boards_binding._widgets_by_plan(page)
    target = Target(
        source_id=source.id,
        structure_id=target_fv.structure_id,
        file_version_id=target_fv.id,
    )
    ctx = AccessContext(
        actor="system",
        process="worker",
        board_id=board_id,
        version_id=version_id,
    )
    deadline = time.monotonic() + limits.SWITCH_CHECK_TIMEOUT_S
    handled_by = "owner" if source.scope == "personal" else "admin"

    for plan in analysis.plans:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            issues.append(
                {
                    "code": "CHECK_TIMEOUT",
                    "field": None,
                    "plan_ids": [plan.id],
                    "widget_ids": list(widgets_map.get(plan.id, ())),
                    "handled_by": handled_by,
                }
            )
            break
        req = RunRequest(
            analysis=analysis,
            plan_id=plan.id,
            target=target,
            purpose="switch_check",
            params={},
            timeout_ms=min(limits.AUTHORING_TIMEOUT_MS, max(1000, int(remaining * 1000))),
        )
        try:
            query_service.run_plan_sync(req, ctx)
        except RuleViolation as exc:
            if exc.code == "ENGINE_UNSUPPORTED":
                raise Problem("SOURCE_UNAVAILABLE", exc.message) from None
            issues.append(
                {
                    "code": "CHECK_FAILED",
                    "field": None,
                    "plan_ids": [plan.id],
                    "widget_ids": list(widgets_map.get(plan.id, ())),
                    "handled_by": handled_by,
                }
            )
        except Problem as exc:
            if exc.code in ("SOURCE_PAUSED", "SOURCE_UNAVAILABLE", "SOURCE_BUSY", "BOARD_ARCHIVED"):
                raise
            code = "CHECK_TIMEOUT" if exc.code == "QUERY_TIMEOUT" else "CHECK_FAILED"
            issues.append(
                {
                    "code": code,
                    "field": None,
                    "plan_ids": [plan.id],
                    "widget_ids": list(widgets_map.get(plan.id, ())),
                    "handled_by": handled_by,
                }
            )
    return issues


def handle(run: TaskRun) -> dict[str, Any]:
    """``file_parse`` 任务主入口。"""
    fv_ref = (run.input or {}).get("file_version_id")
    if not fv_ref:
        raise Problem("VALIDATION_FAILED", "文件解析任务缺少文件版本编号")
    fv_id = decode_id("file_version", str(fv_ref))

    fv = SourceFileVersion.objects.select_related("source").filter(id=fv_id).first()
    if fv is None or fv.source.deleted_at is not None:
        return {"file_version_id": str(fv_ref), "status": "deleted"}
    if fv.status == "deleted":
        return {"file_version_id": str(fv_ref), "status": "deleted"}

    content = SourceFileContent.objects.filter(file_version_id=fv.id).first()
    if content is None:
        return {"file_version_id": str(fv_ref), "status": "deleted"}

    source = fv.source
    run.check()
    run.stage("promoting")
    fs = store()
    raw_path = fs.promote(content.storage_key)

    SourceFileVersion.objects.filter(id=fv.id).update(status="parsing", failure_code=None)

    is_update = (
        source.current_structure_id is not None
        and source.current_file_version_id is not None
        and source.current_file_version_id != fv.id
    )
    expected_types = _expected_types_from_current(source) if is_update else {}

    run.check()
    run.stage("parsing")
    parsed_key = FileStore.new_key("")
    parsed_dir = fs.prepare_final(parsed_key)
    parse_config = fv.parse_config if isinstance(fv.parse_config, dict) else {}

    parsed = runner.parse_file(
        raw_path=raw_path,
        file_format=fv.format,
        output_dir=parsed_dir,
        parse_config=parse_config,
        expected_types=expected_types,
        original_name=fv.original_name,
        timezone=source.timezone,
    )

    # 1. 解析未通过：保留原当前版本不动，落库错误码与出错行号（不含单元格内容）
    if parsed.failure_code is not None or parsed.structure is None:
        code = parsed.failure_code or "FILE_UNREADABLE"
        status = _failure_status(fv.format, code)
        report = {
            "row_count": None,
            "csv": parsed.csv,
            "problems": parsed.problems,
            "notices": parsed.notices,
            "totals": {},
            "coverage": {},
        }
        SourceFileVersion.objects.filter(id=fv.id).update(
            status=status,
            failure_code=code,
            parse_report=report,
            data_check=None,
            parser_version=parsed.parser_version,
        )
        files_service.remove_disk_files(None, parsed_key)
        return {
            "file_version_id": encode_id("file_version", fv.id),
            "status": status,
            "failure_code": code,
        }

    report = {
        "row_count": parsed.row_count,
        "csv": parsed.csv,
        "problems": [],
        "notices": parsed.notices,
        "totals": parsed.totals,
        "coverage": parsed.coverage,
    }

    # 2. 首次上传 CSV 且编码系 GB18030 自动推断时，停在 needs_action 请上传者看 5 行预览确认
    if not is_update and parsed.csv and parsed.csv.get("encoding_guessed"):
        old_parsed_key = content.parsed_key
        with atomic():
            SourceFileContent.objects.filter(file_version_id=fv.id).update(parsed_key=parsed_key)
            SourceFileVersion.objects.filter(id=fv.id).update(
                status="needs_action",
                failure_code=None,
                parse_report=report,
                data_check=None,
                parser_version=parsed.parser_version,
            )
            if old_parsed_key and old_parsed_key != parsed_key:
                transaction.on_commit(lambda: files_service.remove_disk_files(None, old_parsed_key))
        return {
            "file_version_id": encode_id("file_version", fv.id),
            "status": "needs_action",
            "encoding_guessed": True,
        }

    # 3. 写入 Parquet 路径并登记结构快照
    run.check()
    run.stage("registering")
    old_parsed_key = content.parsed_key
    with atomic():
        SourceFileContent.objects.filter(file_version_id=fv.id).update(parsed_key=parsed_key)
        if old_parsed_key and old_parsed_key != parsed_key:
            transaction.on_commit(lambda: files_service.remove_disk_files(None, old_parsed_key))

    reg = catalog_structure.register(source.id, parsed.structure, file_version_id=fv.id)

    # 4. 汇总新旧版本的金额合计、时间覆盖范围，并在换版时重查业务键与关系
    run.check()
    run.stage("checking")
    before_report: dict[str, Any] | None = None
    if is_update and source.current_file_version_id is not None:
        before_fv = (
            SourceFileVersion.objects.filter(id=source.current_file_version_id)
            .values("parse_report")
            .first()
        )
        if before_fv and isinstance(before_fv["parse_report"], dict):
            before_report = before_fv["parse_report"]

    table_labels = {
        t.physical_name: t.display_name for t in CatalogTable.objects.filter(source_id=source.id)
    }
    for rt in parsed.structure.tables:
        table_labels.setdefault(rt.name, rt.display_name or rt.name)

    totals_diff, coverage_diff = files_service.build_totals_and_coverage(
        before_report=before_report,
        now_totals=parsed.totals,
        now_coverage=parsed.coverage,
        table_labels=table_labels,
    )

    keys_check: list[dict[str, Any]] = []
    relations_check: list[dict[str, Any]] = []
    keys_or_rels_broken = False
    if is_update:
        keys_check, relations_check, keys_or_rels_broken = _check_keys_and_relations(
            source, fv, reg.structure_id, run=run
        )

    data_check = {
        "keys": keys_check,
        "relations": relations_check,
        "totals": totals_diff,
        "coverage": coverage_diff,
    }

    needs_action = reg.needs_action or keys_or_rels_broken

    # 5. 落库最终状态；无待处理变化时自动启用为来源当前版本
    run.check()
    run.stage("finalizing")
    activated = False
    is_first_personal_ready = False
    with atomic():
        locked_src = lock(DataSource, source.id)
        if locked_src.deleted_at is not None:
            return {"file_version_id": encode_id("file_version", fv.id), "status": "deleted"}
        locked_fv = lock(SourceFileVersion, fv.id)
        if locked_fv.status == "deleted":
            return {"file_version_id": encode_id("file_version", fv.id), "status": "deleted"}

        # 若期间已有更高版本号成为当前版本，不覆盖当前版本
        newer_active = False
        if locked_src.current_file_version_id and locked_src.current_file_version_id != fv.id:
            cur_no = (
                SourceFileVersion.objects.filter(id=locked_src.current_file_version_id)
                .values_list("version_no", flat=True)
                .first()
                or 0
            )
            if cur_no > locked_fv.version_no:
                newer_active = True

        if needs_action:
            SourceFileVersion.objects.filter(id=fv.id).update(
                structure_id=reg.structure_id,
                status="needs_action",
                failure_code=None,
                parse_report=report,
                data_check=data_check,
                parser_version=parsed.parser_version,
            )
        else:
            SourceFileVersion.objects.filter(id=fv.id).update(
                structure_id=reg.structure_id,
                status="ready",
                failure_code=None,
                parse_report=report,
                data_check=data_check,
                parser_version=parsed.parser_version,
            )
            if not newer_active:
                was_first = locked_src.current_file_version_id is None
                updates: dict[str, Any] = {
                    "current_file_version_id": fv.id,
                    "current_structure_id": reg.structure_id,
                    "grant_epoch": F("grant_epoch") + 1,
                    "row_version": F("row_version") + 1,
                    "updated_at": Now(),
                }
                if locked_src.scope == "personal" and locked_src.status == "draft":
                    updates["status"] = "active"
                    is_first_personal_ready = was_first
                DataSource.objects.filter(id=locked_src.id).update(**updates)
                audit.record(
                    "file.activate",
                    target_kind="file_version",
                    target_id=fv.id,
                    actor_kind="system",
                    actor_id=None,
                    source_id=locked_src.id,
                    detail={
                        "name": locked_fv.original_name,
                        "file_version_no": locked_fv.version_no,
                        "auto": True,
                    },
                )
                emit(SourceDataChanged(source_id=locked_src.id, reason="file_activated"))
                activated = True

    # 6. 事务外执行后置工作：个人文件首次就绪自动识别候选键与关系；换版自动启用后预切换兼容页
    if is_first_personal_ready:
        _identify_personal_first_upload(source, fv, reg.structure_id, run=run)

    switched_pages = 0
    if activated and is_update:
        run.stage("switching_pages")
        switched_pages = files_service.switch_compatible_pages(
            source.id,
            has_grant=catalog_resolve.has_grant,
            evaluate_page=evaluate_page_for_switch,
        )

    return {
        "file_version_id": encode_id("file_version", fv.id),
        "status": "needs_action" if needs_action else "ready",
        "activated": activated,
        "row_count": parsed.row_count,
        "switched_pages": switched_pages,
    }
