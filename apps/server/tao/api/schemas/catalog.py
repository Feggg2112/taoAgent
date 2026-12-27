"""数据目录、业务标识、关系与开放范围的请求和响应结构，对应《03 数据目录与关系》。

``access-policy`` 属于《01 账号与权限》，写的是目录里的开关和来源授权，所以放在这里。

业务目录（``Catalog*``）与管理视图（``Admin*``）分成两组结构，不共用字段，避免把候选关系、
统计依据或未开放的内容带给业务人员。业务目录也不提示隐藏了多少。
``RelationProbeResult`` 的 ``samples`` 有字段名 ``from``，返回它的路由要打开 ``by_alias``。
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from tao.api.schemas.common import ApiModel
from tao.api.schemas.sources import FieldType, KeyMark, SourceKind

#: 多的一侧指向一的一侧。多对多不能登记
Cardinality = Literal["many_to_one", "one_to_one"]
#: declared 数据库声明，inferred 系统或助手推测，manual 人工指定
Origin = Literal["declared", "inferred", "manual"]
#: business 业务时区的本地时间，utc，offset 自带时区
TimeBasis = Literal["business", "utc", "offset"]
DisplayName = Annotated[str, StringConstraints(min_length=1, max_length=100, strip_whitespace=True)]
Note = Annotated[str, StringConstraints(max_length=200, strip_whitespace=True)]


# ---------------------------------------------------------------- 业务目录
class CatalogSourceItem(ApiModel):
    """我能用的一个来源：已授权的平台来源，或自己名下的文件。

    ``status`` 为 ``maintenance`` 时暂停取数，仍能看结构。还在配置的平台来源和首次解析没有完成的
    文件不出现在这里。``ai_enabled`` 为假表示助手用不了，手动分析不受影响。
    """

    id: str
    name: str
    kind: SourceKind
    scope: Literal["platform", "personal"]
    status: Literal["active", "maintenance"]
    ai_enabled: bool


class CatalogSource(ApiModel):
    """目录所属的来源。``file_version_no`` 只有文件来源才有，是当前文件版本。"""

    id: str
    name: str
    kind: SourceKind
    structure_no: int
    file_version_no: int | None


class CatalogFieldView(ApiModel):
    """已开放的一列。

    ``key`` 只反映数据库的声明，外键指向的表没有开放时为空，文件来源一律为空。
    ``ai_visible`` 为假的字段助手用不了，仍可以手动选择。
    """

    id: str
    name: str
    physical_name: str
    type: FieldType
    key: KeyMark | None
    comment: str | None
    ai_visible: bool


class CatalogTableView(ApiModel):
    """已开放的一张表，没有关系的也列出。

    ``physical_schema`` 只有分模式的数据库（PostgreSQL、SQL Server）才有，用于区分同名表。
    ``physical_name`` 是来源里的真实名称，CSV 没有表名所以为空。``ready`` 为假表示业务标识还没
    核实，只能看结构，不能参与计算。
    """

    id: str
    name: str
    physical_schema: str | None = None
    physical_name: str | None
    row_meaning: str | None
    allow_detail: bool
    ai_visible: bool
    ready: bool
    fields: list[CatalogFieldView]


class RelationKeyPair(ApiModel):
    """关系里对应的一对字段。组合键有多对。"""

    from_field: str
    to_field: str


class CatalogRelationView(ApiModel):
    """已确认，并且两端的表和键列都已开放的关系。其余关系不出现。"""

    id: str
    from_table: str
    to_table: str
    cardinality: Cardinality
    origin: Origin
    keys: list[RelationKeyPair]


class CatalogView(ApiModel):
    """权限内的全部表、字段和关系，表结构列表与全局关系图共用。只有结构，没有任何数据。"""

    source: CatalogSource
    tables: list[CatalogTableView]
    relations: list[CatalogRelationView]


# ---------------------------------------------------------------- 管理视图：表和字段
class AdminFieldDetail(ApiModel):
    """平台来源的一列，含未开放的。

    ``unit_exponent`` 是存储单位相对主单位的指数，-2 表示以分存储。
    ``is_missing`` 为真表示当前结构里已经没有这一列。
    """

    id: str
    name: str
    physical_name: str
    type: FieldType
    physical_type: str
    nullable: bool
    key: KeyMark | None
    comment: str | None
    is_open: bool
    ai_visible: bool
    time_basis: TimeBasis | None
    unit_code: str | None
    unit_exponent: int | None
    is_missing: bool


class AdminTableDetail(ApiModel):
    """平台来源的一张表，含未开放的。四个开关用 ``access-policy`` 整份修改。

    ``physical_schema`` 只有分模式的数据库才有。``ready`` 表示业务标识已经核实。
    """

    id: str
    name: str
    physical_schema: str | None
    physical_name: str | None
    comment: str | None
    row_meaning: str | None
    is_open: bool
    allow_detail: bool
    allow_sampling: bool
    ai_visible: bool
    ready: bool
    is_missing: bool
    fields: list[AdminFieldDetail]


class AdminTableUpdate(ApiModel):
    """改表的说明，没带的项不变。``row_meaning`` 传空值表示清空，``name`` 不能清空。"""

    name: DisplayName | None = None
    row_meaning: DisplayName | None = None


class AdminFieldUpdate(ApiModel):
    """改字段的说明，没带的项不变。除 ``name`` 外，传空值表示清空。

    ``time_basis`` 只用于日期时间列，``unit_code`` 与 ``unit_exponent`` 只用于数字列，用错返回 422。
    """

    name: DisplayName | None = None
    time_basis: TimeBasis | None = None
    unit_code: (
        Annotated[str, StringConstraints(min_length=1, max_length=16, strip_whitespace=True)] | None
    ) = None
    unit_exponent: int | None = Field(default=None, ge=-12, le=12)


class IdentifyRequest(ApiModel):
    """识别哪些表的业务标识和关系。只针对准备开放的表，不扫描整个库。"""

    table_ids: list[str] = Field(min_length=1, max_length=500)


# ---------------------------------------------------------------- 业务标识
#: INFERRED 只是推测；MULTIPLE_CANDIDATES 不止一组列符合；TIMEOUT 统计超时；
#: COLUMN_CHANGED 新结构里键列改名、缺失或变型
BusinessKeyDoubt = Literal[
    "INFERRED",
    "MULTIPLE_CANDIDATES",
    "NOT_UNIQUE",
    "HAS_EMPTY",
    "LOW_MATCH",
    "TIMEOUT",
    "COLUMN_CHANGED",
]


class BusinessKeyColumn(ApiModel):
    """业务标识的一列，按组合键的顺序排列。``target_field_id`` 只有引用才有。"""

    field_id: str
    target_field_id: str | None = None


class BusinessKeyEvidence(ApiModel):
    """统计依据，只有计数，没有统计过的项为空。``matched_rows`` 只有引用才有。"""

    rows: int | None
    unique: bool | None
    empty_rows: int | None
    matched_rows: int | None


class BusinessKeyDetail(ApiModel):
    """一条业务标识及它在当前结构上的结论。

    ``identity`` 说明靠哪些列认出一行，``reference`` 说明哪些列记录了另一张表的键。
    ``basis`` 为 ``declared`` 是声明并核实无误、自动成立的，``carried_over`` 是换版后自动沿用的，
    待确认时为空。``doubts`` 为空表示没有疑点。``decided_by`` 是处理人的姓名，自动成立时为空。
    """

    id: str
    table_id: str
    kind: Literal["identity", "reference"]
    target_table_id: str | None
    columns: list[BusinessKeyColumn]
    origin: Origin
    status: Literal["pending", "confirmed", "rejected"]
    basis: Literal["declared", "manual", "carried_over"] | None
    doubts: list[BusinessKeyDoubt]
    evidence: BusinessKeyEvidence
    decided_by: str | None
    decided_at: datetime | None


class BusinessKeyCreate(ApiModel):
    """纠正或补录。登记时重新统计，结果是待确认，再用 ``confirm`` 确认。

    ``reference`` 必须带 ``target_table_id`` 和每列的 ``target_field_id``，``identity`` 不能带，
    不符返回 422。
    """

    kind: Literal["identity", "reference"] = "identity"
    target_table_id: str | None = None
    columns: list[BusinessKeyColumn] = Field(min_length=1, max_length=16)


# ---------------------------------------------------------------- 关系
#: NOT_ENFORCED 声明了外键但数据库不强制；NOT_SAMPLED 没有开放采样，只有名称和类型依据；
#: LOW_MATCH 匹配率不达标；其余与 BusinessKeyDoubt 相同
RelationDoubt = Literal[
    "NOT_ENFORCED",
    "NAME_DIFFERS",
    "TYPE_DIFFERS",
    "TARGET_NOT_UNIQUE",
    "LOW_MATCH",
    "NOT_SAMPLED",
    "MULTIPLE_CANDIDATES",
    "TIMEOUT",
    "COLUMN_CHANGED",
]


class RelationEvidence(ApiModel):
    """已保存的依据，只有计数，没有统计过的项为空。示例键只在验证的当次返回，不保存。"""

    types_match: bool
    target_unique: bool | None
    from_rows: int | None
    matched_rows: int | None
    null_keys: int | None


class RelationDetail(ApiModel):
    """一条关系及它在当前结构上的结论，方向固定为多的一侧指向一的一侧。

    一律从待确认开始，数据库声明的外键也不例外。``doubts`` 为空的可以一次确认。
    创建后不改键，纠正时新建一条，``replaces_id`` 指向旧的。
    """

    id: str
    from_table: str
    to_table: str
    cardinality: Cardinality
    origin: Origin
    keys: list[RelationKeyPair]
    status: Literal["pending", "confirmed", "deferred", "rejected"]
    basis: Literal["manual", "carried_over"] | None
    doubts: list[RelationDoubt]
    evidence: RelationEvidence
    replaces_id: str | None
    note: str | None
    decided_by: str | None
    decided_at: datetime | None


class RelationCreate(ApiModel):
    """手动新建或纠正。基数由服务端按两侧是否唯一判断，两侧都不唯一返回 422。"""

    from_table: str
    to_table: str
    keys: list[RelationKeyPair] = Field(min_length=1, max_length=16)
    replaces_id: str | None = None


class RelationDecision(ApiModel):
    """确认、暂不确认或拒绝时的备注，可以不带。"""

    note: Note | None = None


class RelationSample(ApiModel):
    """两侧对得上的一个示例键，只给负责人看，不进入模型。"""

    from_: str = Field(alias="from")
    to: str


class RelationProbeResult(ApiModel):
    """受限验证的结果，只是依据，不会自动确认。``samples`` 最多 5 个。"""

    types_match: bool
    target_unique: bool
    from_rows: int
    matched_rows: int
    null_keys: int
    samples: list[RelationSample] = Field(max_length=5)


class RelationsConfirmed(ApiModel):
    """一次确认的结果。``remaining`` 是仍待逐条处理的关系数。"""

    confirmed_ids: list[str]
    remaining: int


# ---------------------------------------------------------------- 管理员待办
class AdminRequestSource(ApiModel):
    """待办所属的平台来源。"""

    id: str
    name: str


class AdminRequestTable(ApiModel):
    """待办涉及的一张表。"""

    id: str
    name: str
    physical_name: str | None


class AdminRequestItem(ApiModel):
    """业务任务转来的一件事，只有涉及的表和原因，不含提问人和业务对话。

    ``kind`` 为 ``relation`` 时只有 ``from_table`` 和 ``to_table``，其余两种只有 ``table``。
    ``ticket_no`` 显示为 ``#REQ-0501``。``relation_id`` 是最终采用的关系。
    """

    id: str
    ticket_no: int
    kind: Literal["relation", "business_key", "structure"]
    source: AdminRequestSource
    table: AdminRequestTable | None
    from_table: AdminRequestTable | None
    to_table: AdminRequestTable | None
    reason: str
    status: Literal["open", "deferred", "resolved", "rejected", "withdrawn"]
    relation_id: str | None
    created_at: datetime
    handled_at: datetime | None


# ---------------------------------------------------------------- 授权与开放范围
class AccessPolicyTable(ApiModel):
    """一张表的开放范围。

    ``ai_field_ids`` 必须是 ``open_field_ids`` 的子集，表没有开放时两者都要为空，不符返回 422。
    ``allow_sampling`` 只影响本地验证，不会让样本进入模型。
    """

    table_id: str
    is_open: bool
    allow_detail: bool
    allow_sampling: bool
    ai_visible: bool
    open_field_ids: list[str]
    ai_field_ids: list[str]


class AccessPolicyUpdate(ApiModel):
    """平台来源的授权名单和开放范围，整份替换：没有列出的账号收回授权，没有列出的表关闭。

    ``dry_run`` 为真时只返回预览，不写入。允许 AI 使用的范围比原来大时，正式提交必须带
    ``ai_disclosure_acknowledged``，否则返回 422。
    """

    user_ids: list[str]
    tables: list[AccessPolicyTable]
    dry_run: bool = False
    ai_disclosure_acknowledged: bool = False


class MyAccessPolicyTable(ApiModel):
    """个人文件的一张表里，允许 AI 使用的内容。"""

    table_id: str
    ai_visible: bool
    ai_field_ids: list[str]


class MyAccessPolicyUpdate(ApiModel):
    """个人文件里允许 AI 使用的内容，整份替换，没有列出的表不允许。

    表、字段、明细和本地采样对本人始终开放，也不能授权给别人，所以没有这些项。
    其余规则与平台来源相同。
    """

    tables: list[MyAccessPolicyTable]
    dry_run: bool = False
    ai_disclosure_acknowledged: bool = False


class DisclosedField(ApiModel):
    """将要发给模型的一列，只有名称、类型和注释。注释被扣下时为空。"""

    name: str
    physical_name: str
    type: FieldType
    comment: str | None


class DisclosedTable(ApiModel):
    """将要发给模型的一张表。CSV 没有表名，``physical_name`` 为空。"""

    table: str
    physical_name: str | None
    fields: list[DisclosedField]


class HeldBack(ApiModel):
    """本来可以发送、检查后扣下的内容。表自己的注释被扣下时 ``field`` 为空。"""

    table: str
    field: str | None
    reason: str


class RevokedUser(ApiModel):
    """将被收回授权的账号，以及有几条分享会永久失效。"""

    user_id: str
    shares_ending: int


class AccessPolicyPreview(ApiModel):
    """``dry_run`` 的返回，什么都没有写入。个人文件没有授权名单，``revoked_users`` 恒为空。"""

    will_send: list[DisclosedTable]
    held_back: list[HeldBack]
    revoked_users: list[RevokedUser]


class UnusableTable(ApiModel):
    """已开放，但业务标识还没核实，只能看结构的表。"""

    table_id: str
    name: str


class UnusableRelation(ApiModel):
    """已确认，但有键列没有开放，业务人员看不到也不能用的关系。"""

    relation_id: str
    from_table: str
    to_table: str
    closed_field_ids: list[str]


class AccessPolicyApplied(ApiModel):
    """正式提交后已经生效，列出还不能使用的内容。这些不影响其他表先开放。"""

    unready_tables: list[UnusableTable]
    unusable_relations: list[UnusableRelation]
