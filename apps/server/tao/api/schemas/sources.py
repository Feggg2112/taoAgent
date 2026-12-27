"""数据源与文件的请求和响应结构，对应《02 数据源与文件》。

``/my/sources`` 与 ``/admin/sources`` 下的同名接口共用同一组文件版本结构。
管理员能看到的他人个人文件只有 ``PersonalFileItem``，没有版本号、结构、内容和 AI 开关。
文档已有示例的结构，字段与示例一致；示例之外补充的字段都带缺省值。
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, NaiveDatetime, SecretStr, StringConstraints

from tao.api.schemas.common import ApiModel, TaskRef

SourceKind = Literal["mysql", "postgresql", "sqlserver", "doris", "excel", "csv"]
#: draft 配置中，active 可用，maintenance 维护中：暂停取数，不改授权和分享
SourceStatus = Literal["draft", "active", "maintenance"]
#: 平台统一类型，other 只能查看，不能用于计算
FieldType = Literal["text", "integer", "decimal", "date", "datetime", "boolean", "other"]
#: 数据库声明的键。文件来源没有声明，一律为空
KeyMark = Literal["primary", "foreign"]
#: 是否允许把汇总结果发给模型。原始记录和明细没有开关，一律不发
ModelDataLevel = Literal["none", "aggregates"]
#: transaction 事务快照，statement 语句快照，live 按最新数据依次读取，unknown 还没测试
ReadConsistency = Literal["transaction", "statement", "live", "unknown"]
SourceName = Annotated[str, StringConstraints(min_length=1, max_length=100, strip_whitespace=True)]


# ---------------------------------------------------------------- 页面读取的数据版本
class PageDataIssue(ApiModel):
    """新文件与这个页面不兼容的一处。

    ``field`` 是涉及的列，业务键、关系和试算问题没有对应的列时为空。
    ``handled_by`` 说明由管理员还是看板所有者处理，个人文件一律是看板所有者。
    """

    code: Literal[
        "FIELD_MISSING",
        "FIELD_RENAMED",
        "TYPE_CHANGED",
        "KEY_INVALID",
        "RELATION_CHANGED",
        "CHECK_FAILED",
        "CHECK_TIMEOUT",
    ]
    field: str | None
    plan_ids: list[str]
    widget_ids: list[str]
    handled_by: Literal["admin", "owner"]


class PageDataNewer(ApiModel):
    """已经上传、但这个页面没有切换过去的新文件版本。"""

    file_version_no: int
    issues: list[PageDataIssue]


class PageData(ApiModel):
    """文件来源的页面现在读哪一份文件。看板的版本和草稿都用它，数据库来源没有这一段。

    ``state`` 为 ``held`` 时停在旧版，``newer`` 说明原因；为 ``detached`` 时已解除绑定，
    文件版本和上传时间为空，不能取数。取数时要带回 ``binding_no``，期间换了文件就会不一致；
    草稿没有数据绑定，``binding_no`` 为空。
    """

    file_version_no: int | None
    uploaded_at: datetime | None
    binding_no: int | None
    state: Literal["current", "held", "detached"]
    newer: PageDataNewer | None


# ---------------------------------------------------------------- 文件怎么读
FileFormat = Literal["xlsx", "xls", "csv"]
#: needs_action 等人处理，failed 读不出来，deleted 内容已主动删除、记录保留
FileStatus = Literal["uploaded", "parsing", "needs_action", "ready", "failed", "deleted"]
FailureCode = Literal[
    "FILE_UNREADABLE",
    "ENCODING_UNKNOWN",
    "DELIMITER_UNKNOWN",
    "HEADER_INVALID",
    "ROW_WIDTH",
    "QUOTE_UNCLOSED",
    "DATE_AMBIGUOUS",
    "TYPE_CONFLICT",
]
CsvEncoding = Literal["utf-8", "gb18030", "utf-16"]
CsvDelimiter = Literal[",", "\t", ";", "|"]
#: 日期里年月日的先后，用来区分 01/02/2026 是一月还是二月
DateOrder = Literal["ymd", "dmy", "mdy"]


class CsvFormat(ApiModel):
    """识别出的 CSV 读法，没识别出来的项为空。

    ``encoding_guessed`` 为真表示编码是推断的，还没有人看过预览。首次上传时文件会停在
    ``needs_action``，上传者把同样的编码提交给 ``parse-config`` 就是确认。
    """

    encoding: CsvEncoding | None
    encoding_guessed: bool
    delimiter: CsvDelimiter | None
    date_order: DateOrder | None


class FileProblem(ApiModel):
    """解析没有通过的位置，只有工作表、列名和行号，不含单元格内容。

    CSV 没有工作表，``sheet`` 为空；整行的问题没有列名，``column`` 为空。
    ``rows`` 只列前面一部分行号，``row_count`` 是总行数。
    """

    sheet: str | None
    column: str | None
    rows: list[int]
    row_count: int


class FileNotice(FileProblem):
    """不影响使用、但要让上传者知道的事。

    ``PRECISION_LOST`` 长编号在 Excel 里已经丢了精度，平台无法还原；
    ``NUMBER_AS_TEXT`` 多数是数字、少数不是，整列按文本处理，不能求和。
    """

    code: Literal["PRECISION_LOST", "NUMBER_AS_TEXT"]


class FilePreview(ApiModel):
    """一张表的列名和前 5 行，按文本原样给出。现场从文件读取，不入库，也不发给模型。"""

    sheet: str | None
    columns: list[str]
    rows: list[list[str | None]]


class ParseHeaderRow(ApiModel):
    """Excel 某个工作表的表头在第几行，从 1 数起。CSV 首行必须是列名，不能指定。"""

    sheet: str
    row: int = Field(ge=1, le=1000)


class ParseColumnType(ApiModel):
    """指定一列的类型。数字一律按小数登记，所以没有整数。CSV 的 ``sheet`` 留空。"""

    sheet: str | None = None
    column: str
    type: Literal["text", "decimal", "date", "datetime", "boolean"]


class ParseConfig(ApiModel):
    """怎么读这份文件，整份替换后重新解析，没给的项重新识别。

    ``encoding`` 和 ``delimiter`` 只用于 CSV，``header_rows`` 只用于 Excel，用错返回 422。
    """

    encoding: CsvEncoding | None = None
    delimiter: CsvDelimiter | None = None
    date_order: DateOrder | None = None
    header_rows: list[ParseHeaderRow] = Field(default_factory=list, max_length=100)
    column_types: list[ParseColumnType] = Field(default_factory=list, max_length=500)


# ---------------------------------------------------------------- 文件版本
class FileVersionItem(ApiModel):
    """一次上传，内容不可变。界面上的 F1、F2 就是 ``file_version_no``。

    ``status`` 为 ``ready`` 且不是当前版本的，可以启用，也就是退回。``csv`` 只有 CSV 才有。
    ``row_count`` 是各工作表行数之和，解析完成前为空。
    """

    id: str
    file_version_no: int
    is_current: bool
    original_name: str
    format: FileFormat
    size_bytes: int
    status: FileStatus
    failure_code: FailureCode | None
    row_count: int | None
    csv: CsvFormat | None
    uploaded_by: str
    uploaded_at: datetime
    deleted_at: datetime | None


class FileUploadAccepted(TaskRef):
    """文件已收下，解析在后台进行。

    ``same_as_version_no`` 是本来源里内容完全相同的版本，用来提醒重复上传，没有则为空。
    """

    source_id: str
    file_version_id: str
    file_version_no: int
    same_as_version_no: int | None


# ---------------------------------------------------------------- 结构的差异
class StructureRenamed(ApiModel):
    """原来的列不见了，同时出现类型相同的新列。是不是同一列由负责人确认，不自动选。"""

    kind: Literal["renamed"]
    table: str
    field_id: str
    from_: str = Field(alias="from")
    candidates: list[str]


class StructureRetyped(ApiModel):
    """列还在，但类型不兼容。文件的出错行号见 ``problems``。"""

    kind: Literal["type_changed"]
    table: str
    field_id: str
    name: str
    before: FieldType
    now: FieldType


class StructureMissing(ApiModel):
    """列不见了，也没有像是改名的新列。整张表消失时逐列列出。"""

    kind: Literal["missing"]
    table: str
    field_id: str
    name: str


class StructureAdded(ApiModel):
    """新增的列。平台来源默认不开放，两类来源都默认不给 AI。"""

    kind: Literal["added"]
    table: str
    name: str


StructureChange = Annotated[
    StructureRenamed | StructureRetyped | StructureMissing | StructureAdded,
    Field(discriminator="kind"),
]


class StructureMapping(ApiModel):
    """确认新列就是原来的列，字段编号不变。

    改名后的名称要不要继续给 AI 用须单独确认，省略 ``keep_ai_visible`` 按不允许处理。
    """

    field_id: str
    new_physical_name: str
    keep_ai_visible: bool = False


class StructureDecision(ApiModel):
    """对结构差异的处理。文件启用和数据库结构发布用同一格式，退回旧文件时两项都为空。

    ``accept_missing`` 是确认不再提供的字段编号，用到它们的页面会停在旧版。
    """

    mappings: list[StructureMapping] = Field(default_factory=list)
    accept_missing: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- 新文件的检查结果
class FileKeyCheck(ApiModel):
    """在新文件上重新统计的业务标识。"""

    table: str
    unique: bool
    empty_rows: int


class FileRelationCheck(ApiModel):
    """在新文件上重新统计的关系匹配率，单位是百分比。

    确认时没有统计过，``matched_before`` 为空；键列缺失算不出来，``matched_now`` 为空。
    """

    id: str
    matched_before: str | None
    matched_now: str | None
    ok: bool


class FileTotalCheck(ApiModel):
    """金额列合计的前后对比，帮助发现传错文件。某一侧没有这一列时为空。"""

    table: str
    field: str
    before: str | None
    now: str | None


class FileCoverageRange(ApiModel):
    """时间列最早和最晚的一条，按来源的业务时区，不带偏移。"""

    earliest: NaiveDatetime
    latest: NaiveDatetime


class FileCoverageCheck(ApiModel):
    """时间列覆盖范围的前后对比。新文件整份替换、不拼接历史月份，缺了哪些月份从这里看出。"""

    table: str
    field: str
    before: FileCoverageRange | None
    now: FileCoverageRange | None


class FileAffected(ApiModel):
    """启用后会受影响的看板和分享数量。"""

    boards: int
    shares: int


class FileChanges(ApiModel):
    """某个文件版本与来源当前版本的差异、检查结果和影响数量。首次上传没有可比的版本，差异为空。

    解析没有通过时，``failure_code`` 说明原因，``problems`` 给出位置。
    ``preview`` 供上传者核对读法。平台文件只在等待处理时给出，免得绕过本地采样开关；
    个人文件对本人始终给出。
    """

    file_version_no: int
    status: FileStatus
    changes: list[StructureChange]
    keys: list[FileKeyCheck]
    relations: list[FileRelationCheck]
    totals: list[FileTotalCheck]
    affected: FileAffected
    coverage: list[FileCoverageCheck] = []
    failure_code: FailureCode | None = None
    problems: list[FileProblem] = []
    notices: list[FileNotice] = []
    csv: CsvFormat | None = None
    preview: list[FilePreview] = []


# ---------------------------------------------------------------- 引用与删除
class FileReference(ApiModel):
    """仍在读这份文件的一个看板，已归档的也算。只有名称、所有者和版本号，不能借此打开看板。"""

    board_id: str
    title: str
    owner: str
    owner_active: bool
    archived: bool
    draft: bool
    version_nos: list[int]


class FileReferences(ApiModel):
    """引用清单。清单不为空，或它是来源的当前版本时，不能删除。"""

    file_version_no: int
    is_current: bool
    references: list[FileReference]


class ReleaseReferencesRequest(ApiModel):
    """管理员代已停用的看板所有者解除引用，原因写入审计。"""

    board_ids: list[str] = Field(min_length=1)
    reason: Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]


# ---------------------------------------------------------------- 数据库连接
TlsMode = Literal["disable", "require", "verify_full"]
#: 连接测试没有通过的原因，对应 source_connection.last_check_code
ConnectionCheckCode = Literal[
    "UNREACHABLE",
    "TIMEOUT",
    "TLS_FAILED",
    "AUTH_FAILED",
    "DATABASE_NOT_FOUND",
    "NOT_READ_ONLY",
    "PRIVILEGE_UNKNOWN",
]


class ConnectionParams(ApiModel):
    """数据库连接参数。``schema_names`` 是允许读取的模式，MySQL 和 Doris 没有这一层，留空。"""

    host: str = Field(min_length=1, max_length=255)
    port: int = Field(ge=1, le=65535)
    database_name: str = Field(min_length=1, max_length=128)
    schema_names: list[str] = Field(default_factory=list, max_length=50)
    username: str = Field(min_length=1, max_length=128)
    tls_mode: TlsMode = "verify_full"


class ConnectionCreate(ConnectionParams):
    """新建来源时的连接参数。密码只写不读，任何响应都不返回。"""

    password: SecretStr = Field(max_length=256)


class ConnectionUpdate(ConnectionParams):
    """整份替换连接参数。

    不带密码表示沿用原来的。主机、端口或账号变了就必须重新填写，否则返回 422，
    避免把已保存的密码发到另一台主机。
    """

    password: SecretStr | None = Field(default=None, max_length=256)


class ConnectionView(ConnectionParams):
    """已保存的连接，密码只返回有没有设置。后五项来自最近一次测试，改过参数后清空。"""

    schema_names: list[str]
    tls_mode: TlsMode
    password_set: bool
    server_version: str | None
    read_only: bool | None
    consistency: ReadConsistency
    checked_at: datetime | None
    check_code: ConnectionCheckCode | None


class ConnectionTestResult(ApiModel):
    """连接测试的结论。只查询账号权限，不尝试写入。

    连接失败或账号可以写入时 ``ok`` 为假，不能启用，``code`` 和 ``detail`` 说明原因。
    ``consistency`` 只是说明，为 ``live`` 也能启用，不改变核对规则。
    """

    ok: bool
    server_version: str | None
    read_only: bool | None
    consistency: ReadConsistency
    warnings: list[str]
    code: ConnectionCheckCode | None = None
    detail: str | None = None


# ---------------------------------------------------------------- 平台来源
class DatabaseSourceCreate(ApiModel):
    """接入数据库。保存后是“配置中”，默认什么都不开放。"""

    kind: Literal["mysql", "postgresql", "sqlserver", "doris"]
    name: SourceName
    timezone: str = Field(default="Asia/Shanghai", max_length=64)
    max_concurrency: int = Field(default=4, ge=1, le=100)
    connection: ConnectionCreate


class FileSourceCreate(ApiModel):
    """登记平台共享的 Excel 或 CSV 来源，文件随后用 ``file-versions`` 上传。"""

    kind: Literal["excel", "csv"]
    name: SourceName
    timezone: str = Field(default="Asia/Shanghai", max_length=64)
    max_concurrency: int = Field(default=4, ge=1, le=100)


SourceCreate = Annotated[DatabaseSourceCreate | FileSourceCreate, Field(discriminator="kind")]


class SourceUpdate(ApiModel):
    """改来源的设置，没带或为空的项不变。

    ``timeout_ms`` 上限 30 秒：代理按“排队加两轮执行”设了 100 秒读超时，再长会先被代理断开。
    """

    name: SourceName | None = None
    timezone: str | None = Field(default=None, max_length=64)
    max_concurrency: int | None = Field(default=None, ge=1, le=100)
    timeout_ms: int | None = Field(default=None, ge=1000, le=30_000)
    model_data_level: ModelDataLevel | None = None


class AdminSourceItem(ApiModel):
    """平台来源列表的一行。

    ``pending_relations`` 是待确认的关系数，``open_requests`` 是业务任务转来、还没处理的待办数，
    ``queued`` 是正在排队的取数。``read_consistency`` 只有数据库有，两项文件版本只有文件来源有。
    ``latest_file`` 与 ``current_file`` 不同，说明新文件还在解析或等人处理，来源仍用当前版本。
    """

    id: str
    name: str
    kind: SourceKind
    status: SourceStatus
    open_tables: int
    granted_users: int
    ai_enabled: bool
    max_concurrency: int
    queued: int
    pending_relations: int
    open_requests: int
    read_consistency: ReadConsistency | None
    current_file: FileVersionItem | None
    latest_file: FileVersionItem | None


class StructureRef(ApiModel):
    """一版结构的编号，内容用 ``/admin/structures/{id}`` 读取。"""

    id: str
    structure_no: int
    created_at: datetime


class SourceGrantView(ApiModel):
    """授权名单里的一个账号，已停用的也列出。

    ``active_shares`` 是名下还没有永久失效的链接数。移出名单等于收回授权，这些链接会永久失效。
    """

    user_id: str
    login_name: str
    display_name: str
    is_active: bool
    active_shares: int


class AdminSourceDetail(AdminSourceItem):
    """平台来源的设置、连接、结构和授权名单。各表的开放范围见 ``/admin/sources/{id}/tables``。

    ``pending_structure`` 是重新读取后等管理员核对的结构，没有则为空。
    """

    timezone: str
    timeout_ms: int
    model_data_level: ModelDataLevel
    connection: ConnectionView | None
    current_structure: StructureRef | None
    pending_structure: StructureRef | None
    grants: list[SourceGrantView]


class SourceImpact(ApiModel):
    """进入维护或删除来源会影响多少看板、版本和分享。归档的看板也算。"""

    boards: int
    versions: int
    shares: int


# ---------------------------------------------------------------- 结构快照
class StructureFieldView(ApiModel):
    """结构快照里的一列。还没对应上的新列没有编号。"""

    id: str | None
    physical_name: str
    type: FieldType
    physical_type: str
    nullable: bool
    key: KeyMark | None
    comment: str | None


class StructureTableView(ApiModel):
    """结构快照里的一张表。文件来源没有模式，CSV 也没有表名。"""

    id: str | None
    physical_schema: str | None
    physical_name: str | None
    comment: str | None
    fields: list[StructureFieldView]


class StructureView(ApiModel):
    """一版结构的完整快照，以及与上一版的差异。发布后不可变。"""

    id: str
    source_id: str
    structure_no: int
    status: Literal["pending", "published", "discarded"]
    created_at: datetime
    published_at: datetime | None
    tables: list[StructureTableView]
    changes: list[StructureChange]


# ---------------------------------------------------------------- 个人文件
class PersonalFileOwner(ApiModel):
    """个人文件的当前所有者。账号停用后，管理员才能代为解除引用。"""

    id: str
    login_name: str
    display_name: str
    is_active: bool


class PersonalFileContent(ApiModel):
    """个人文件里仍保留内容的一次上传，编号用于查看引用、代为解除和删除。"""

    file_version_id: str
    name: str
    size_bytes: int
    reference_count: int


class PersonalFileItem(ApiModel):
    """管理员看到的个人文件：名称、所有者、大小和引用数，仅此四项，另有操作要用的编号。

    大小和引用数是 ``files`` 的合计。不返回版本号、结构、内容、AI 开关和汇总外发设置。
    """

    source_id: str
    name: str
    owner: PersonalFileOwner
    size_bytes: int
    reference_count: int
    files: list[PersonalFileContent]


class PersonalFileUpdate(ApiModel):
    """管理员对个人文件唯一能改的设置：是否允许把汇总结果发给模型，默认不允许。"""

    model_data_level: ModelDataLevel


class MySourceItem(ApiModel):
    """我的一份个人文件。

    ``doubts`` 是等本人确认的业务标识和关系数，``ai_enabled`` 表示有没有允许 AI 使用的内容。
    ``latest_file`` 与 ``current_file`` 不同，说明新文件还在解析或等本人处理；首次解析完成前没有
    ``current_file``。
    """

    id: str
    name: str
    kind: Literal["excel", "csv"]
    status: SourceStatus
    ai_enabled: bool
    doubts: int
    reference_count: int
    current_file: FileVersionItem | None
    latest_file: FileVersionItem


class MySourceDetail(MySourceItem):
    """个人文件的详情。``model_data_level`` 由管理员决定，本人只能查看。

    表和字段用 ``/sources/{source_id}/catalog`` 读取，与平台来源相同。
    """

    timezone: str
    model_data_level: ModelDataLevel


# ---------------------------------------------------------------- 页面的数据绑定
class ReleaseDataRequest(ApiModel):
    """解除哪些版本、以及草稿对文件的绑定。之后仍能看定义，但不能取数。"""

    version_ids: list[str] = Field(default_factory=list)
    include_draft: bool = False
