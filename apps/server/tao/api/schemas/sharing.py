"""分享的所有者、访客和管理员三类接口的结构，对应《08 只读分享》。

只有 ``ShareLinkResult`` 带链接本身，其余结构都不含链接、密钥和密码。
含 ``in`` 和三类定义的结构按别名输出，返回它们的路由要打开 ``by_alias``。
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, SecretStr, model_validator

from tao.api.schemas.boards import BoardSource, BoardVersionRef
from tao.api.schemas.common import ApiModel
from tao.definitions.analysis import FieldId
from tao.definitions.interaction import Interaction
from tao.definitions.page import PageDoc

#: 链接现在能不能用。ok 可以访问，paused 来源维护中，detached 绑定的版本已解除数据绑定，ended 永久失效。
#: 视图 share_state 里的 no_access 按永久失效处理，对外也是 ended
ShareState = Literal["ok", "paused", "detached", "ended"]
#: expired 到期，revoked 所有者取消，admin_revoked 管理员撤销，archived 看板归档，access_lost 所有者失去来源授权
ShareEndReason = Literal["expired", "revoked", "admin_revoked", "archived", "access_lost"]
ScopeValues = Annotated[list[str], Field(min_length=1, max_length=200)]


class ShareTheme(ApiModel):
    """发布时锁定的主题。访客看到的深浅固定，不跟随系统。"""

    accent: Literal["violet", "blue", "emerald", "amber"]
    mode: Literal["light", "dark"]


class ShareRowScope(ApiModel):
    """固定的数据范围：这个字段只能取列出的值。"""

    field: FieldId
    in_: ScopeValues = Field(alias="in")


class ShareRowScopeView(ApiModel):
    """已设置的数据范围，附字段的中文名称。字段已不再开放时 ``name`` 为空。"""

    field: str
    name: str | None
    in_: list[str] = Field(alias="in")


# ---------------------------------------------------------------- 所有者
class ShareCreate(ApiModel):
    """创建分享的设置。

    ``password`` 和 ``expires_in_days`` 必须出现，传 ``null`` 表示不设，避免漏传时悄悄变成
    不设密码或不过期。两者只在创建时设置，之后不能查看，也不能修改。
    """

    version_id: str
    row_scope: list[ShareRowScope] = Field(default_factory=list, max_length=10)
    allow_detail: bool = False
    expires_in_days: Annotated[int, Field(ge=1, le=3650)] | None
    password: Annotated[SecretStr, Field(max_length=256)] | None
    theme: ShareTheme
    risk_acknowledged: Literal[True]


class ShareLinkResult(ApiModel):
    """分享链接。

    ``created`` 为假表示返回的是原来的链接，这次提交的密码和有效期没有生效，界面要说明。
    ``expires_at`` 为空表示不过期。
    """

    created: bool
    share_id: str
    url: str
    expires_at: datetime | None
    has_password: bool


class ShareBoard(ApiModel):
    """分享的看板。已归档的要先恢复，才能重新分享。"""

    id: str
    title: str
    archived: bool


class ShareItem(ApiModel):
    """一条链接的状态和设置，不含链接本身。

    ``revision`` 是更新绑定时 ``If-Match`` 要带的修订号。``end_reason`` 和 ``ended_at`` 只在
    ``state`` 为 ``ended`` 时有值。
    """

    share_id: str
    board: ShareBoard
    version: BoardVersionRef
    source: BoardSource
    row_scope: list[ShareRowScopeView]
    allow_detail: bool
    has_password: bool
    state: ShareState
    end_reason: ShareEndReason | None
    created_at: datetime
    expires_at: datetime | None
    ended_at: datetime | None
    revision: int


class ShareEnded(ApiModel):
    """已永久失效的链接。重复取消时返回首次失效的时间和原因。"""

    share_id: str
    end_reason: ShareEndReason
    ended_at: datetime


class BoardShare(ApiModel):
    """看板的分享情况。

    ``current`` 是没有失效的那条，没有时为空。``previous`` 是最近一条已失效的，用来告诉所有者
    上一条为什么打不开，从未失效过时为空。
    """

    current: ShareItem | None
    previous: ShareEnded | None


class ShareBindingUpdate(ApiModel):
    """更新绑定的版本和范围，整份替换。

    先带 ``dry_run`` 提交查看影响，再带 ``confirmed`` 提交。两者都没有或同时为真时返回 422。
    密码、有效期和主题不能在这里改。
    """

    version_id: str
    row_scope: list[ShareRowScope] = Field(max_length=10)
    allow_detail: bool
    dry_run: bool = False
    confirmed: bool = False

    @model_validator(mode="after")
    def _mode(self) -> "ShareBindingUpdate":
        if self.dry_run == self.confirmed:
            raise ValueError("dry_run 和 confirmed 必须且只能有一个为真")
        return self


class ShareExposedField(ApiModel):
    """访客将新看到的字段。"""

    field_id: str
    name: str
    table_name: str


class ShareExposedWidget(ApiModel):
    """访客将新看到的组件。没有标题的组件 ``title`` 为空，``page_title`` 是所在页签或面板。"""

    widget_id: str
    title: str | None
    page_title: str


class ShareExposedTable(ApiModel):
    """访客将新获准查看明细的表。"""

    table_id: str
    name: str


class ShareExposure(ApiModel):
    """与原来的绑定相比新增暴露的内容，三项都为空表示没有扩大。"""

    fields: list[ShareExposedField]
    widgets: list[ShareExposedWidget]
    detail_tables: list[ShareExposedTable]


class ShareBindingResult(ApiModel):
    """预览或更新的结果。``applied`` 为假表示只是预览，没有改动，``revision`` 仍是原来的。"""

    applied: bool
    share_id: str
    revision: int
    added: ShareExposure


# ---------------------------------------------------------------- 访客
class ShareSessionCreate(ApiModel):
    """访客提交链接里的密钥，设了密码的再带上密码。"""

    secret: SecretStr = Field(max_length=256)
    password: SecretStr | None = Field(default=None, max_length=256)


class SharePageData(ApiModel):
    """页面正在用的文件版本。取数时要带回 ``binding_no``。是否停在旧版以及原因不告诉访客。"""

    file_version_no: int
    uploaded_at: datetime
    binding_no: int


class ShareCaliber(ApiModel):
    """给访客看的口径说明，只有名称和一句话说明，不含公式、确认人和确认过程。"""

    term: str
    statement: str
    plan_ids: list[str]


class SharePage(ApiModel):
    """分享的只读页面，不含数据和计划全文。数据库来源没有文件版本，``data`` 为空。"""

    title: str
    version_no: int
    theme: ShareTheme
    row_scope: list[ShareRowScopeView]
    allow_detail: bool
    page: PageDoc
    interaction: Interaction
    calibers: list[ShareCaliber]
    data: SharePageData | None


# ---------------------------------------------------------------- 管理员撤销
class AdminShareItem(ApiModel):
    """某个账号名下没有失效的一条链接。管理员看不到链接本身、页面内容和分享范围。"""

    share_id: str
    board_title: str
    created_at: datetime
    expires_at: datetime | None
    state: Literal["ok", "paused", "detached"]
