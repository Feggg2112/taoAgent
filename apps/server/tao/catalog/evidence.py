"""统计依据：要检查什么、怎样判断是否通过，以及待确认业务标识的依据从哪里读。

``catalog`` 不连接源库，统计由调用方通过 ``query`` 取得再传进来。这里只接受计数，不接受任何一行数据。
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol
from uuid import UUID

from tao.audit.models import AuditLog
from tao.common.ids import encode_id
from tao.common.limits import RELATION_MATCH_DROP_POINTS

#: 没有以前的匹配率可比时，低于这个百分比算不达标，与“下降超过 5 个百分点”用同一把尺
MATCH_FLOOR = Decimal(100 - RELATION_MATCH_DROP_POINTS)


class KeyStat(Protocol):
    """一组列的计数，与 ``query.types.KeyStats`` 同形。"""

    rows: int
    distinct: int
    null_rows: int


class MatchStat(Protocol):
    """一组键对的匹配计数，与 ``query.types.MatchStats`` 同形。示例键不在这里使用。"""

    from_rows: int
    matched_rows: int
    null_keys: int
    target_unique: bool


Group = tuple[str, ...]
Pairs = tuple[tuple[str, str], ...]
#: 统计一张表的若干组列。超时的一组返回 ``None``
KeyStatsFn = Callable[[str, Sequence[Group]], Mapping[Group, KeyStat | None]]
#: 统计一组键对的匹配情况，超时返回 ``None``
MatchStatsFn = Callable[[Pairs], MatchStat | None]


@dataclass(frozen=True, slots=True)
class KeyCheck:
    """要重新统计的业务标识。``table_name`` 只用于显示。"""

    ref: str
    table: str
    table_name: str
    fields: Group


@dataclass(frozen=True, slots=True)
class MatchCheck:
    """要重新统计匹配率的关系或引用键。``before`` 是确认时的匹配率，当时没有统计过为空。"""

    ref: str
    pairs: Pairs
    before: Decimal | None


@dataclass(frozen=True, slots=True)
class CheckPlan:
    """一版结构要做的全部检查。文件来源要在新文件上做，所以由调用方决定读哪个文件。"""

    source_id: UUID
    structure_id: UUID
    keys: tuple[KeyCheck, ...] = ()
    matches: tuple[MatchCheck, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.keys or self.matches)


@dataclass(frozen=True, slots=True)
class Checks:
    """检查得到的计数，按编号索引。值为 ``None`` 表示超时，没有这一项表示没有检查，两者都不算通过。"""

    keys: Mapping[str, KeyStat | None] = field(default_factory=dict)
    matches: Mapping[str, MatchStat | None] = field(default_factory=dict)


def collect(plan: CheckPlan, key_stats: KeyStatsFn, match_stats: MatchStatsFn) -> Checks:
    """按计划取统计。同一张表的几组列一次取完，关系与引用键的键对相同时只查一次。"""
    keys: dict[str, KeyStat | None] = {}
    for table in dict.fromkeys(k.table for k in plan.keys):
        mine = [k for k in plan.keys if k.table == table]
        found = key_stats(table, list(dict.fromkeys(k.fields for k in mine)))
        keys.update({k.ref: found.get(k.fields) for k in mine})
    seen: dict[frozenset[tuple[str, str]], MatchStat | None] = {}
    matches: dict[str, MatchStat | None] = {}
    for m in plan.matches:
        same = frozenset(m.pairs)
        if same not in seen:
            seen[same] = match_stats(m.pairs)
        matches[m.ref] = seen[same]
    return Checks(keys, matches)


def match_rate(rows: int | None, matched: int | None, empty: int | None) -> Decimal | None:
    """匹配率，百分比。空键不参与，没有可比的行时算 100。"""
    if rows is None or matched is None:
        return None
    base = rows - (empty or 0)
    if base <= 0:
        return Decimal(100)
    return Decimal(matched) * 100 / Decimal(base)


def show_rate(rate: Decimal | None) -> str | None:
    """匹配率的显示写法，保留一位小数。"""
    return None if rate is None else str(rate.quantize(Decimal("0.1"), ROUND_HALF_UP))


def rate_of(evidence: Mapping[str, Any]) -> Decimal | None:
    """从已保存的依据里还原匹配率。关系和引用键的字段名不同。"""
    return match_rate(
        evidence.get("from_rows", evidence.get("rows")),
        evidence.get("matched_rows"),
        evidence.get("null_keys", evidence.get("empty_rows")),
    )


def key_doubts(stat: KeyStat | None) -> list[str]:
    """业务标识在数据上有什么问题，空列表表示不重复且不为空。"""
    if stat is None:
        return ["TIMEOUT"]
    out = []
    if stat.rows - stat.null_rows > stat.distinct:
        out.append("NOT_UNIQUE")
    if stat.null_rows:
        out.append("HAS_EMPTY")
    return out


def match_doubts(
    stat: MatchStat | None, before: Decimal | None = None, *, reference: bool = False
) -> list[str]:
    """关系或引用键在数据上有什么问题。

    Args:
        before: 确认时的匹配率。有的话下降超过 5 个百分点算不达标，没有则看是否低于 95%。
        reference: 引用键的代码与业务标识共用一组，目标不唯一写作 ``NOT_UNIQUE``。
    """
    if stat is None:
        return ["TIMEOUT"]
    out = []
    if not stat.target_unique:
        out.append("NOT_UNIQUE" if reference else "TARGET_NOT_UNIQUE")
    now = match_rate(stat.from_rows, stat.matched_rows, stat.null_keys)
    floor = MATCH_FLOOR if before is None else before - RELATION_MATCH_DROP_POINTS
    if now is not None and now < floor:
        out.append("LOW_MATCH")
    return out


def key_evidence(stat: KeyStat | None) -> dict[str, Any]:
    """业务标识的依据，写进结论或待确认记录。"""
    return {
        "rows": stat.rows if stat else None,
        "unique": not key_doubts(stat) if stat else None,
        "empty_rows": stat.null_rows if stat else None,
        "matched_rows": None,
    }


def reference_evidence(stat: MatchStat | None, target_unique: bool | None = None) -> dict[str, Any]:
    """引用键的依据。没有取匹配率时，只有目标是否唯一。"""
    return {
        "rows": stat.from_rows if stat else None,
        "unique": stat.target_unique if stat else target_unique,
        "empty_rows": stat.null_keys if stat else None,
        "matched_rows": stat.matched_rows if stat else None,
    }


def relation_evidence(
    stat: MatchStat | None, *, types_match: bool, target_unique: bool | None = None
) -> dict[str, Any]:
    """关系的依据。只有计数，示例键不保存。"""
    return {
        "types_match": types_match,
        "target_unique": stat.target_unique if stat else target_unique,
        "from_rows": stat.from_rows if stat else None,
        "matched_rows": stat.matched_rows if stat else None,
        "null_keys": stat.null_keys if stat else None,
    }


def pending_notes(source_id: UUID, key_ids: Iterable[UUID]) -> dict[str, dict[str, Any]]:
    """待确认业务标识最近一次的依据和疑点，按编号返回。

    结论表只有确认和拒绝，待确认的业务标识没有地方存依据，所以从登记它的那条审计里读：
    识别和发布结构记在来源上，手工补录记在业务标识自己上。审计满一年会清理，之后依据显示为空。
    """
    wanted = {encode_id("business_key", k): k for k in key_ids}
    if not wanted:
        return {}
    notes: dict[str, tuple[int, dict[str, Any]]] = {}
    runs = AuditLog.objects.filter(
        target_kind="source",
        target_id=source_id,
        action__in=("catalog.identify", "structure.publish"),
    ).order_by("-occurred_at", "-id")[:50]
    own = AuditLog.objects.filter(
        target_kind="business_key",
        target_id__in=list(wanted.values()),
        action="business_key.create",
    )
    for log in [*runs, *own]:
        for ref, note in (log.detail.get("keys") or {}).items():
            if ref in wanted and (ref not in notes or notes[ref][0] < log.id):
                notes[ref] = (log.id, note)
    return {ref: note for ref, (_, note) in notes.items()}
