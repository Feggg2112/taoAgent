"""取数、候选值、执行依据、执行审计和重新核对的结构，对应《06 查询与核对》。

草稿、已保存版本和分享三种上下文共用 ``PlanDataRequest``、``PlanDataResponse`` 和
``MembersResponse``，只是鉴权依据不同。没有核对通过时一律返回错误，不会出现带数据的“未通过”响应。
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, NaiveDatetime, create_model

from tao.api.schemas.common import ApiModel
from tao.common.access import Actor
from tao.common.limits import DETAIL_PAGE_DEFAULT, DETAIL_PAGE_MAX
from tao.definitions.analysis import AbsoluteWindow, OutputType, RelativeWindow
from tao.query.types import Purpose

#: 参数的取值：时间范围、一组成员或检索词。``null`` 表示该条件不生效
ParamValue = RelativeWindow | AbsoluteWindow | list[str] | str | None

#: 结果的一格。小数和超过 2⁵³ 的整数是字符串，``null`` 是没有值，不等于 0
Cell = str | int | bool | None

#: 四种核对结论，含义见《06 查询与核对 · 四种结论》
VerificationStatus = Literal["passed", "failed", "inconclusive", "insufficient"]

#: 两侧怎么读：同一时点的快照、依次读取最新数据、固定的文件版本
ReadMode = Literal["snapshot", "live", "file"]


# ---------------------------------------------------------------- 取数
class PlanDataPage(ApiModel):
    """明细的分页。分组统计不分页，忽略这里的取值。"""

    size: int = Field(default=DETAIL_PAGE_DEFAULT, ge=1, le=DETAIL_PAGE_MAX)
    cursor: str | None = None


class PlanDataRequest(ApiModel):
    """一次取数。

    ``params`` 只能是计划声明过的参数，省略的用默认值。草稿里的取数不看 ``purpose``，一律记为预览。
    文件来源的页面要带上打开页面时得到的 ``binding_no``，数据库来源为 ``null``。
    """

    params: dict[str, ParamValue] = Field(default_factory=dict, max_length=20)
    page: PlanDataPage = Field(default_factory=PlanDataPage)
    purpose: Literal["render", "drill"] = "render"
    binding_no: int | None = None


class PlanDataSource(ApiModel):
    """数据来自哪里。数据库来源没有文件版本。"""

    id: str
    name: str
    file_version_no: int | None


# from 是 Python 关键字，不能直接写成类属性。这里用原名声明而不用别名：
# 分享的取数接口也返回这个结构，那边的路由没有打开 by_alias 时，字段名同样不会变成 from_
PlanDataWindow = create_model(
    "PlanDataWindow",
    __base__=ApiModel,
    __module__=__name__,
    __doc__="本次实际查询的时间范围，半开区间 ``[from, to)``，按来源的业务时区表示，不带偏移。",
    **{"from": (NaiveDatetime, ...), "to": (NaiveDatetime, ...)},
)


class PlanDataCoverage(ApiModel):
    """数据覆盖到哪里，用来区分“没有数据覆盖”和“真的是 0”。

    ``latest`` 是这份计划归期字段的最后一条数据，不是整个来源的。``none`` 表示所查时段晚于它，
    界面显示“该时段暂无数据”，不能显示 0。
    """

    state: Literal["full", "partial", "none"]
    latest: NaiveDatetime | None


class PlanDataColumn(ApiModel):
    """结果的一列，``id`` 是计划的输出编号。金额已换算成 ``unit`` 的主单位，``digits`` 是显示的小数位。"""

    id: str
    type: OutputType
    label: str
    unit: str | None = None
    digits: int | None = None


class PlanDataNotice(ApiModel):
    """不阻断的提示，只在草稿预览里列出，访客得到的总是空列表。

    ``orphan_rows`` 找不到归属的记录，附金额；``empty_input`` 必要数据为空、没有计入合计的行。
    """

    kind: Literal["orphan_rows", "empty_input"]
    message: str
    rows: int
    amount: str | None = None


class PlanDataResponse(ApiModel):
    """已核对通过的结果。``rows`` 和 ``totals`` 与 ``columns`` 按位置对应。

    ``rounds`` 为 2 表示首次不一致、按最新数据重算后通过。``read_mode`` 为 ``live`` 时两侧依次读取，
    不保证同一时点。``truncated`` 表示只取了前 N 组，总计仍按全部数据计算。
    """

    execution_id: str
    plan_id: str
    verification: Literal["passed"]
    source: PlanDataSource
    read_at: datetime
    read_mode: ReadMode
    rounds: Annotated[int, Field(ge=1, le=2)]
    window: PlanDataWindow | None
    coverage: PlanDataCoverage | None
    columns: list[PlanDataColumn]
    rows: list[list[Cell]]
    totals: list[Cell] | None
    truncated: bool
    next_cursor: str | None
    notices: list[PlanDataNotice] = []


class MembersResponse(ApiModel):
    """筛选候选值，按文本排序，最多 200 个。

    ``truncated`` 表示达到上限、可能还有没列出的，界面提示输入关键词缩小范围。
    """

    items: list[str]
    truncated: bool = False


# ---------------------------------------------------------------- 计算说明
class CaliberLine(ApiModel):
    """计算说明的一项，由服务端按将要执行的计划生成，不由模型撰写。

    ``changed_from`` 是上次确认时的内容，只有这一项变了才有，界面据此展示差异。
    """

    item: str
    text: str
    changed_from: str | None = None


class CaliberExplanation(ApiModel):
    """一条口径的计算说明。

    确认时把 ``basis_digest`` 原样带回，阅读期间说明变了就对不上，需要重新查看。
    """

    caliber_id: str
    confirmed: bool
    basis_digest: str
    plan_ids: list[str]
    lines: list[CaliberLine]


# ---------------------------------------------------------------- 执行依据与审计
class ExecutionActor(ApiModel):
    """谁发起的取数。分享访客和后台试算没有姓名。"""

    kind: Actor
    name: str | None


class ExecutionSummary(ApiModel):
    """一次真实取数，包括排队中、失败和被拒绝的。

    数据库来源复核过的有两行，第 2 轮用 ``retry_of`` 指向第 1 轮。平台不保存查询结果，所以只有行数。
    ``params`` 里的检索词只存了摘要，这里不返回。计划已经不在定义里时 ``plan_title`` 为空，
    草稿取数的 ``version_no`` 为空。``read_at`` 是开始执行的时间，与 ``queued_at`` 之差就是排队时长。
    """

    id: str
    plan_id: str | None
    plan_title: str | None
    purpose: Purpose
    actor: ExecutionActor
    process: Literal["web", "worker"]
    version_no: int | None
    source: PlanDataSource
    params: dict[str, ParamValue]
    window: PlanDataWindow | None
    status: Literal["queued", "running", "succeeded", "failed", "cancelled", "rejected"]
    error_code: str | None
    verification: VerificationStatus | None
    round: Annotated[int, Field(ge=1, le=2)]
    retry_of: str | None
    read_mode: ReadMode | None
    row_count: int | None
    queued_at: datetime
    read_at: datetime | None
    finished_at: datetime | None


class ExecutionCaliber(ApiModel):
    """本次计算用到的口径，以及它在这个来源里怎么算。"""

    caliber_id: str
    term: str
    statement: str
    lines: list[CaliberLine]


class ExecutionField(ApiModel):
    """参与计算的字段。CSV 没有表名，``table_physical_name`` 为空。"""

    table_name: str
    table_physical_name: str | None
    name: str
    physical_name: str


class VerificationCheck(ApiModel):
    """一项核对，``baseline`` 和 ``actual`` 是基准与主查询两侧的数值摘要。

    ``notice`` 只提示、不阻断，说明写在 ``note``。每组都对不上而 ``totals`` 一致时，
    界面据此标出“总额巧合相等”。
    """

    code: Literal[
        "key_unique",
        "kept_rows",
        "group_values",
        "totals",
        "distinct_count",
        "key_checksum",
        "key_values",
        "orphan_rows",
        "empty_input",
    ]
    label: str
    result: Literal["passed", "failed", "notice"]
    baseline: str | None
    actual: str | None
    note: str | None


class VerificationDiffValue(ApiModel):
    """一个数值的两侧对比，``delta`` 是主查询减基准。某一侧没有这一组时为空。"""

    label: str
    baseline: str | None
    actual: str | None
    delta: str | None


class VerificationDiff(ApiModel):
    """一组不一致。``group`` 是各分组字段的取值，明细里是业务标识，总计行为空列表。

    取数返回 409 时 ``details.diff`` 用同样的结构。只给看板所有者，访客看不到。
    """

    group: list[Cell]
    values: list[VerificationDiffValue]


class ExecutionDetail(ExecutionSummary):
    """展开一个结果的依据。

    只列出现在仍对本人开放的字段。``unverified`` 是缺少依据、没有验证的项，直接显示。
    ``diff`` 最多 20 组，保留 30 天，过期后为空列表。
    """

    board_id: str
    version_id: str | None
    calibers: list[ExecutionCaliber]
    fields: list[ExecutionField]
    reason_code: str | None
    checks: list[VerificationCheck]
    unverified: list[str]
    diff: list[VerificationDiff]


# ---------------------------------------------------------------- 重新核对
class RecheckPlan(ApiModel):
    """一份计划重新核对的结论。

    ``verification`` 为空表示没能执行到核对，原因见 ``error_code`` 和 ``message``。
    差异用 ``execution_id`` 到执行依据里查看。
    """

    plan_id: str
    execution_id: str | None
    verification: VerificationStatus | None
    error_code: str | None
    message: str | None


class RecheckResponse(ApiModel):
    """草稿全部计划重新核对的结论，对应修订号 ``revision``。全部通过后还要再次确认预览才能保存。"""

    revision: int
    plans: list[RecheckPlan]
