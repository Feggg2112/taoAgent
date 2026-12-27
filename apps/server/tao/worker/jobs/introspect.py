"""数据库结构读取与业务标识/关系识别任务（``kind = "introspect"``）。

``catalog`` 不能导入 ``query``，因此由本模块在 Worker 顶层编排：
- ``input.action == "structure"``：调用 ``sources.structure.read_structure`` 读取源库系统目录，
  再交 ``catalog.structure.register`` 登记稳定编号或记录待核对差异；
- ``input.action == "identify"``：调用 ``catalog.identify.propose_candidates`` 产出候选，
  在事务外经 ``query.service.key_stats`` / ``match_stats`` 收集计数（受表级 ``allow_sampling`` 约束），
  再交 ``catalog.identify.apply_identification`` 落库。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from tao.catalog import identify as catalog_identify
from tao.catalog import structure as catalog_structure
from tao.catalog.evidence import KeyStat, MatchStat
from tao.catalog.models import CatalogTable
from tao.common.errors import Problem
from tao.common.ids import decode_id, encode_id
from tao.query import service as query_service
from tao.query.types import Target
from tao.sources.models import DataSource
from tao.sources.structure import read_structure
from tao.tasks.registry import TaskRun


def _decode_table_ids(source_id: UUID, raw_ids: Sequence[Any] | None) -> list[UUID]:
    """解析待识别的表编号；未指定时默认覆盖该来源全部未缺失的表。"""
    if raw_ids:
        seen: set[UUID] = set()
        out: list[UUID] = []
        for item in raw_ids:
            tid = item if isinstance(item, UUID) else decode_id("table", str(item))
            if tid not in seen:
                seen.add(tid)
                out.append(tid)
        return out
    return list(
        CatalogTable.objects.filter(source_id=source_id, is_missing=False)
        .order_by("physical_schema", "physical_name", "id")
        .values_list("id", flat=True)
    )


def _run_structure(run: TaskRun) -> dict[str, Any]:
    """读取数据库来源的系统目录并登记到目录快照。"""
    if run.source_id is None:
        raise Problem("VALIDATION_FAILED", "结构读取任务缺少数据源编号")

    run.check()
    run.stage("reading_structure")
    raw = read_structure(run.source_id)

    run.check()
    run.stage("registering")
    registered = catalog_structure.register(run.source_id, raw)
    return {
        "action": "structure",
        "structure_id": encode_id("structure", registered.structure_id),
        "is_new": registered.is_new,
        "needs_action": registered.needs_action,
        "table_count": len(raw.tables),
        "change_count": len(registered.changes),
    }


def _collect_key_stats(
    run: TaskRun,
    target: Target,
    table_id: UUID,
    groups: Sequence[tuple[UUID, ...]],
) -> dict[tuple[UUID, ...], KeyStat | None]:
    """统计一张表的若干组列是否唯一非空；单次超时时按组重试，仍超时记为 ``None``。"""
    if not groups:
        return {}
    table_ref = encode_id("table", table_id)
    encoded_groups = [[encode_id("field", fid) for fid in g] for g in groups]

    run.check()
    try:
        stats = query_service.key_stats(target, table_ref, encoded_groups)
        return {g: stats[i] if i < len(stats) else None for i, g in enumerate(groups)}
    except Problem as exc:
        if exc.code != "QUERY_TIMEOUT":
            raise

    # 批量统计超时时退化为逐组统计，单个大组超时不拖累其余组
    out: dict[tuple[UUID, ...], KeyStat | None] = {}
    for g, enc in zip(groups, encoded_groups, strict=True):
        run.check()
        try:
            one = query_service.key_stats(target, table_ref, [enc])
            out[g] = one[0] if one else None
        except Problem as exc:
            if exc.code == "QUERY_TIMEOUT":
                out[g] = None
            else:
                raise
    return out


def _collect_match_stat(
    run: TaskRun,
    target: Target,
    pairs: tuple[tuple[UUID, UUID], ...],
) -> MatchStat | None:
    """统计一组键对的匹配率（不取示例键 ``samples=0``）；超时返回 ``None``。"""
    run.check()
    encoded_pairs = [(encode_id("field", ff), encode_id("field", tf)) for ff, tf in pairs]
    try:
        return query_service.match_stats(target, encoded_pairs, samples=0)
    except Problem as exc:
        if exc.code == "QUERY_TIMEOUT":
            return None
        raise


def _run_identify(run: TaskRun) -> dict[str, Any]:
    """为选中的表生成候选业务标识与关系、收集统计计数并落库。"""
    if run.source_id is None:
        raise Problem("VALIDATION_FAILED", "识别任务缺少数据源编号")

    source = DataSource.objects.filter(id=run.source_id, deleted_at__isnull=True).first()
    if source is None:
        raise Problem("NOT_FOUND")
    if source.current_structure_id is None:
        raise Problem("STATE_CONFLICT", "数据源还没有读取结构")

    table_uuids = _decode_table_ids(source.id, run.input.get("table_ids"))
    if not table_uuids:
        return {
            "action": "identify",
            "table_count": 0,
            "confirmed_keys": 0,
            "pending_keys": 0,
            "relations": 0,
        }

    run.check()
    run.stage("proposing")
    key_candidates, rel_candidates = catalog_identify.propose_candidates(source.id, table_uuids)

    target = Target(
        source_id=source.id,
        structure_id=source.current_structure_id,
        file_version_id=source.current_file_version_id,
    )

    # 1. 收集唯一性计数（只返计数，不受表级 allow_sampling 开关限制）
    run.stage("checking_keys")
    groups_by_table: dict[UUID, list[tuple[UUID, ...]]] = {}
    for kc in key_candidates:
        if kc.kind == "identity":
            groups_by_table.setdefault(kc.table_id, []).append(kc.field_ids)
    for rc in rel_candidates:
        groups_by_table.setdefault(rc.from_table_id, []).append(tuple(p[0] for p in rc.pairs))
        groups_by_table.setdefault(rc.to_table_id, []).append(tuple(p[1] for p in rc.pairs))

    k_stats: dict[tuple[UUID, tuple[UUID, ...]], KeyStat | None] = {}
    for tid, groups in groups_by_table.items():
        unique_groups = list(dict.fromkeys(groups))
        found = _collect_key_stats(run, target, tid, unique_groups)
        for g in unique_groups:
            k_stats[(tid, g)] = found.get(g)

    # 2. 仅当关联两端表都允许采样时才统计关系匹配率
    run.stage("checking_relations")
    sampling_allowed = set(
        CatalogTable.objects.filter(
            source_id=source.id, id__in=table_uuids, allow_sampling=True
        ).values_list("id", flat=True)
    )
    m_stats: dict[tuple[tuple[UUID, UUID], ...], MatchStat | None] = {}
    sampled_pairs: set[tuple[tuple[UUID, UUID], ...]] = set()

    for kc in key_candidates:
        if kc.kind == "reference" and kc.target_table_id is not None:
            if kc.table_id in sampling_allowed and kc.target_table_id in sampling_allowed:
                pairs = tuple(zip(kc.field_ids, kc.target_field_ids, strict=True))
                if pairs not in sampled_pairs:
                    sampled_pairs.add(pairs)
                    m_stats[pairs] = _collect_match_stat(run, target, pairs)

    for rc in rel_candidates:
        if rc.from_table_id not in sampling_allowed or rc.to_table_id not in sampling_allowed:
            continue
        from_cols = tuple(p[0] for p in rc.pairs)
        to_cols = tuple(p[1] for p in rc.pairs)
        from_st = k_stats.get((rc.from_table_id, from_cols))
        to_st = k_stats.get((rc.to_table_id, to_cols))
        from_unique = (
            None
            if from_st is None
            else (from_st.rows == from_st.distinct and from_st.null_rows == 0)
        )
        to_unique = (
            None if to_st is None else (to_st.rows == to_st.distinct and to_st.null_rows == 0)
        )
        # 两侧均不唯一的多对多不会登记，无需再查匹配率
        if from_unique is False and to_unique is False:
            continue
        # 若仅源侧唯一，apply_identification 会翻转方向，因此按翻转后的方向统计匹配率
        query_pairs = (
            tuple((tf, ff) for ff, tf in rc.pairs)
            if (from_unique is True and to_unique is False)
            else rc.pairs
        )
        if query_pairs not in sampled_pairs:
            sampled_pairs.add(query_pairs)
            m_stats[query_pairs] = _collect_match_stat(run, target, query_pairs)

    run.check()
    run.stage("applying")
    actor_id = getattr(run, "created_by", None)
    res = catalog_identify.apply_identification(
        source.id,
        table_uuids,
        key_candidates=key_candidates,
        relation_candidates=rel_candidates,
        key_stats=k_stats,
        match_stats=m_stats,
        sampled_pairs=sampled_pairs,
        actor_id=actor_id,
    )
    return {
        "action": "identify",
        "table_count": len(table_uuids),
        "confirmed_keys": len(res.confirmed_key_ids),
        "pending_keys": len(res.pending_key_ids),
        "relations": len(res.relation_ids),
    }


def handle(run: TaskRun) -> dict[str, Any]:
    """``introspect`` 任务总入口：按 ``input.action`` 分派 ``structure`` 或 ``identify``。"""
    action = (run.input or {}).get("action")
    if action == "structure":
        return _run_structure(run)
    if action == "identify":
        return _run_identify(run)
    raise Problem("VALIDATION_FAILED", f"不支持的 introspect 动作：{action}")
