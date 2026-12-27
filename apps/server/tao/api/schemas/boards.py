"""看板、草稿、校验、换绑和版本的结构，对应《07 看板编辑与复用》。

三类定义直接用 ``tao.definitions`` 的结构。返回它们的路由要打开 ``by_alias`` 和 ``exclude_unset``，
读到的 JSON 才与存的一致，不会多出一批缺省字段。
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, model_validator

from tao.api.schemas.common import ApiModel
from tao.api.schemas.query import CaliberExplanation
from tao.api.schemas.sources import PageData
from tao.definitions.analysis import (
    Analysis,
    CaliberId,
    FieldId,
    Plan,
    RelationId,
    TableId,
    TimeUnit,
    TimeWindow,
)
from tao.definitions.base import Label
from tao.definitions.interaction import Interaction
from tao.definitions.page import PageDoc


# ---------------------------------------------------------------- 看板
class BoardSource(ApiModel):
    """看板或某个版本用的来源。"""

    id: str
    name: str
    kind: Literal["mysql", "postgresql", "sqlserver", "doris", "excel", "csv"]


class BoardVersionRef(ApiModel):
    """界面上的 V1、V2。"""

    id: str
    version_no: int


class BoardSummary(ApiModel):
    """“我的看板”里的一项，按最近更新排序。

    ``latest_version`` 为空表示从未保存。``data_held`` 为真表示页面数据停在旧文件版本，等人处理。
    """

    id: str
    title: str
    source: BoardSource
    latest_version: BoardVersionRef | None
    data_held: bool
    updated_at: datetime
    archived_at: datetime | None


class BoardDetail(ApiModel):
    """名称、来源、最新版本和会话。"""

    id: str
    title: str
    source: BoardSource
    latest_version: BoardVersionRef | None
    conversation_id: str
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


class BoardRename(ApiModel):
    """改名。"""

    title: Label


class BoardArchive(ApiModel):
    """归档。先不带 ``confirmed`` 提交，只返回将要失效的分享数量；用户确认后再带上它执行。"""

    confirmed: bool = False


class BoardArchived(ApiModel):
    """``archived`` 为假表示还没有执行，``shares_ending`` 是将要或已经永久失效的分享数量。"""

    archived: bool
    shares_ending: int


# ---------------------------------------------------------------- 草稿
class DraftBlocker(ApiModel):
    """不能保存正式版本的一条原因。保存返回 409 时 ``details.blockers`` 用同样的结构。

    编号指出要到哪里修正，只带与这条原因有关的。``rule`` 是 ``SCHEMA_INVALID`` 的规则代码，
    ``ticket_no`` 是等待关系确认时的请求编号，显示为 ``#REQ-0501``。
    """

    code: Literal[
        "CALIBER_UNCONFIRMED",
        "CALIBER_INPUT_MISSING",
        "RELATION_PENDING",
        "RELATION_REJECTED",
        "SCHEMA_INVALID",
        "EMPTY_PAGE",
        "EXECUTION_FAILED",
        "VERIFICATION_FAILED",
        "VERIFICATION_INCONCLUSIVE",
        "VERIFICATION_INSUFFICIENT",
        "ACCESS_REVOKED",
        "PREVIEW_NOT_CONFIRMED",
        "TASK_CANCELLED",
    ]
    message: str
    question_id: str | None = None
    caliber_id: str | None = None
    plan_id: str | None = None
    page_id: str | None = None
    widget_id: str | None = None
    execution_id: str | None = None
    rule: str | None = None
    ticket_no: int | None = None


class DraftDetail(ApiModel):
    """草稿。顶栏徽标和保存按钮只看 ``blockers``，前端不自行推断。

    ``saved_version_no`` 是内容与草稿一致的最新版本，有改动后为空。``data`` 只有文件看板才有。
    """

    revision: int
    updated_by: Literal["user", "agent"]
    analysis: Analysis
    page: PageDoc
    interaction: Interaction
    explanations: list[CaliberExplanation]
    blockers: list[DraftBlocker]
    saved_version_no: int | None
    data: PageData | None = None


class DraftSave(ApiModel):
    """保存页面定义和交互定义。分析定义只由服务端修改，不在这里提交。"""

    page: PageDoc
    interaction: Interaction


class DraftSaved(ApiModel):
    """保存后的修订号和阻断项，含义与 ``DraftDetail`` 相同。"""

    revision: int
    blockers: list[DraftBlocker]
    saved_version_no: int | None


class DraftRevision(ApiModel):
    """草稿被整体改写后的修订号。前端随后重新读取草稿。"""

    board_id: str
    revision: int


# ---------------------------------------------------------------- 由属性面板生成计划
class PlanDimensionChoice(ApiModel):
    """分组字段，时间字段可以按周期归并。"""

    field: FieldId
    bucket: TimeUnit | None = None


class CaliberMetricChoice(ApiModel):
    """沿用已确认的口径。"""

    kind: Literal["caliber"]
    caliber_id: CaliberId


class FieldMetricChoice(ApiModel):
    """直接汇总一个字段。服务端据此生成只有一个输入的口径，用户的选择就是确认。"""

    kind: Literal["field"]
    field: FieldId
    agg: Literal["sum", "avg", "count", "count_distinct"]


class PlanTimeChoice(ApiModel):
    """归期字段和时间范围。"""

    field: FieldId
    window: TimeWindow


class PlanFilterChoice(ApiModel):
    """页面筛选器要控制的字段，服务端为它声明一个参数。"""

    field: FieldId
    type: Literal["member", "search"]


class PlanPathChoice(ApiModel):
    """一个字段走哪条关联路径，例如“门店所在区”还是“客户所在区”。

    有多条可行路径时返回 409，``details.paths`` 用同样的结构列出，选中后原样带回。
    ``label`` 只供选择时显示。
    """

    field: FieldId
    relation_ids: list[RelationId] = Field(min_length=1, max_length=8)
    label: str | None = None


class DraftPlanRequest(ApiModel):
    """属性面板里的选择，计划由服务端生成，浏览器不提交表名和公式。

    指标卡和图表选 ``metric``，``dimension`` 为空时只有总计。明细表选 ``columns``，每列一个字段，
    同时给出口径时另附每一行按口径算出的值。``chart_only`` 为真时只给图表用，不另算总计行，
    指标卡要用总计，不能打开。
    """

    base_table: TableId
    dimension: PlanDimensionChoice | None = None
    metric: Annotated[
        CaliberMetricChoice | FieldMetricChoice | None, Field(discriminator="kind")
    ] = None
    columns: list[FieldId] = Field(default_factory=list, max_length=40)
    time: PlanTimeChoice | None = None
    filters: list[PlanFilterChoice] = Field(default_factory=list, max_length=20)
    paths: list[PlanPathChoice] = Field(default_factory=list, max_length=20)
    chart_only: bool = False

    @model_validator(mode="after")
    def _mode(self) -> "DraftPlanRequest":
        if self.metric is None and not self.columns:
            raise ValueError("分组统计要选指标，明细要选列")
        if self.columns and self.dimension is not None:
            raise ValueError("明细不能分组")
        return self


class DraftPlanCreated(ApiModel):
    """生成的计划，或可以沿用的已有计划，后者不产生新的修订号。

    ``category`` 和 ``values`` 是这次选择对应的输出，可以直接填进组件绑定。明细的各列依次在 ``values`` 里。
    """

    revision: int
    plan: Plan
    category: str | None
    values: list[str]


# ---------------------------------------------------------------- 校验与换绑
class DraftValidate(ApiModel):
    """要校验的定义。省略的用草稿里已保存的，不写入草稿。"""

    page: PageDoc | None = None
    interaction: Interaction | None = None


class DefinitionIssue(ApiModel):
    """一处错误。

    ``rule`` 是《查询与页面协议 · 校验与拒绝位置》里的规则代码，``path`` 是在那份定义里的位置，
    如 ``pages.0.widgets.2.binding.value``。
    """

    rule: str
    message: str
    document: Literal["analysis", "page", "interaction"]
    path: str | None
    plan_id: str | None = None
    caliber_id: str | None = None
    widget_id: str | None = None


class DraftValidated(ApiModel):
    """校验结果，没有错误时为空列表。"""

    errors: list[DefinitionIssue]


class RemapPair(ApiModel):
    """把草稿里对一张表或一个字段的引用换成另一个。"""

    from_: str = Field(alias="from")
    to: str


class DraftRemap(ApiModel):
    """换绑字段，或更换数据源。只替换引用，布局、组件、公式和交互都不变。

    只换绑字段时 ``to_source_id`` 仍是当前来源。目标是数据库时没有文件版本。
    """

    to_source_id: str
    to_file_version_id: str | None = None
    tables: list[RemapPair] = Field(default_factory=list, max_length=200)
    fields: list[RemapPair] = Field(default_factory=list, max_length=2000)


# ---------------------------------------------------------------- 正式版本
class VersionCreate(ApiModel):
    """保存正式版本。``draft_revision`` 是预览时的修订号，期间草稿变了就要重新预览。"""

    draft_revision: int
    preview_confirmed: bool


class VersionCreated(ApiModel):
    """新版本。"""

    version_id: str
    version_no: int


class VersionSummary(ApiModel):
    """版本列表里的一项。

    ``data`` 是文件版本当前的绑定，用来决定显示“解除数据绑定”还是“重新绑定”。列表只读取现状，
    不触发检查和切换。
    """

    id: str
    version_no: int
    source: BoardSource
    created_by: str
    created_at: datetime
    data: PageData | None = None


class VersionDetail(ApiModel):
    """某个版本的三类定义，不含数据。``data`` 只有文件看板才有。"""

    id: str
    board_id: str
    version_no: int
    source: BoardSource
    created_at: datetime
    analysis: Analysis
    page: PageDoc
    interaction: Interaction
    data: PageData | None = None
