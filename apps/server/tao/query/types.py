"""查询模块对外的数据结构。调用方只传计划、参数和访问上下文，拿回已核对的结果。"""

from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from tao.definitions.analysis import Analysis

Purpose = Literal[
    "explore", "members", "sample", "relation_probe", "preview", "save_check",
    "switch_check", "render", "drill",
]  # fmt: skip


@dataclass(frozen=True, slots=True)
class Target:
    """从哪里读。数据库来源不填文件版本，``structure_id`` 为来源当前结构。"""

    source_id: UUID
    structure_id: UUID
    file_version_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class RunRequest:
    """一次取数。``params`` 只能是计划声明过的参数，省略时用默认值。"""

    analysis: Analysis
    plan_id: str
    target: Target
    purpose: Purpose
    params: dict[str, Any] = field(default_factory=dict)
    page_size: int | None = None
    cursor: str | None = None
    #: 单次执行上限，毫秒。缺省按用途取：创作 30 秒，读页 15 秒
    timeout_ms: int | None = None


@dataclass(frozen=True, slots=True)
class ColumnInfo:
    """结果的一列。金额已换算成主单位。"""

    id: str
    type: str
    label: str
    unit: str | None = None
    digits: int | None = None


@dataclass(frozen=True, slots=True)
class QueryResult:
    """已核对通过的结果。没有通过时不会产生这个对象，而是抛 ``Problem``。

    ``rows`` 与 ``columns`` 按位置对应，小数和超过 2⁵³ 的整数为字符串，空值为 ``None``。
    """

    execution_id: UUID
    plan_id: str
    read_at: str
    read_mode: Literal["snapshot", "live", "file"]
    rounds: int
    window: dict[str, str] | None
    coverage: dict[str, Any] | None
    columns: tuple[ColumnInfo, ...]
    rows: list[list[Any]]
    totals: list[Any] | None
    truncated: bool
    next_cursor: str | None
    #: 预览时单独列出的提示，例如空值行数、找不到归属的记录
    notices: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class PlanIssue:
    """计划或口径没有通过业务校验的一项。``rule`` 是《校验与拒绝位置》里的规则代码。"""

    rule: str
    message: str
    plan_id: str | None = None
    caliber_id: str | None = None
    path: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ExplanationLine:
    """计算说明的一项。``key`` 与口径 ``confirmed.basis`` 的键一致。"""

    key: str
    item: str
    text: str
    changed_from: str | None = None


@dataclass(frozen=True, slots=True)
class Explanation:
    """一条口径按将要执行的计划生成的计算说明，不由模型撰写。

    ``basis`` 是各项依据的指纹，``digest`` 是整份说明的摘要，确认时用来发现说明已变。
    """

    caliber_id: str
    confirmed: bool
    digest: str
    basis: dict[str, str]
    plan_ids: tuple[str, ...]
    lines: tuple[ExplanationLine, ...]


@dataclass(frozen=True, slots=True)
class KeyStats:
    """一组列在整张表上的统计，只有计数。"""

    rows: int
    distinct: int
    null_rows: int

    @property
    def unique(self) -> bool:
        """不重复且不为空，才能认出一行。"""
        return self.rows == self.distinct and self.null_rows == 0


@dataclass(frozen=True, slots=True)
class MatchStats:
    """多的一侧有多少行能在一的一侧找到。"""

    from_rows: int
    matched_rows: int
    null_keys: int
    target_unique: bool
    samples: tuple[tuple[str, str], ...] = ()
