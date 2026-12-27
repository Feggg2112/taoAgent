"""查询模块的公开接口。Web 和 Worker 都直接调用，调用方无法绕过权限复验和独立核对。"""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from tao.common.access import AccessContext
from tao.query import execute as _execute
from tao.query.calibers import explain
from tao.query.plan_check import check_analysis
from tao.query.planner import build_plan, remap
from tao.query.types import (
    KeyStats,
    MatchStats,
    QueryResult,
    RunRequest,
    Target,
)


async def run_plan(request: RunRequest, ctx: AccessContext) -> QueryResult:
    """真实取数并核对。

    顺序：计划校验 → 授权复验 → 排队 → 再次复验 → 主查询和基准 → 逐键逐组比较 → 返回前复验。
    数据库来源首次不一致时完整重算并复核一次。排队时只等待，不占线程。

    Raises:
        Problem: 任何一步不通过。核对失败、未核实和依据不足都不返回数据行，
            ``details`` 带 ``execution_id``，差异另由 ``diff_for`` 按权限读取。
    """
    return await _execute.run_plan(request, ctx)


def run_plan_sync(request: RunRequest, ctx: AccessContext) -> QueryResult:
    """同步版本，供 Worker、保存和试算使用。规则与 ``run_plan`` 完全相同。"""
    return _execute.run_plan_sync(request, ctx)


def members(
    request: RunRequest, param_id: str, keyword: str | None, ctx: AccessContext
) -> list[str]:
    """筛选候选值，最多 200 个，按文本排序。受授权和分享范围限制。"""
    return _execute.members(request, param_id, keyword, ctx)


def members_page(
    request: RunRequest, param_id: str, keyword: str | None, ctx: AccessContext
) -> tuple[list[str], bool]:
    """筛选候选值并返回是否达到 200 项上限（``truncated``），供接口层组装响应。"""
    return _execute.members_page(request, param_id, keyword, ctx)


async def members_page_async(
    request: RunRequest, param_id: str, keyword: str | None, ctx: AccessContext
) -> tuple[list[str], bool]:
    """异步筛选候选值并返回 ``(items, truncated)``，排队时不占线程。"""
    return await _execute.members_page_async(request, param_id, keyword, ctx)


def key_stats(
    target: Target, table_id: str, field_groups: Sequence[Sequence[str]]
) -> list[KeyStats]:
    """统计若干组列是否唯一、是否为空，只取回计数。按来源的并发和超时执行，用于识别业务标识。"""
    return _execute.key_stats(target, table_id, field_groups)


def match_stats(
    target: Target, pairs: Sequence[tuple[str, str]], *, samples: int = 0
) -> MatchStats:
    """统计一组键对的匹配情况。``samples`` 大于 0 时最多返回 5 个示例键，仅限允许采样的表。"""
    return _execute.match_stats(target, pairs, samples=samples)


def column_totals(target: Target, field_ids: Sequence[str]) -> dict[str, str]:
    """若干数值列的合计，用于换文件前后对比。"""
    return _execute.column_totals(target, field_ids)


def diff_for(execution_id: UUID) -> list[dict[str, Any]]:
    """核对失败时保存的差异，最多 20 组。调用方先确认只给看板所有者。"""
    return _execute.diff_for(execution_id)


__all__ = [
    "build_plan",
    "check_analysis",
    "column_totals",
    "diff_for",
    "explain",
    "key_stats",
    "match_stats",
    "members",
    "members_page",
    "members_page_async",
    "remap",
    "run_plan",
    "run_plan_sync",
]
