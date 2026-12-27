"""资产交接的预览、执行结果和记录，对应《09 资产交接》。

``from`` 是 Python 关键字，类里写成 ``from_``，返回这些结构的路由要打开 ``by_alias``。
"""

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from tao.api.schemas.common import ApiModel


class HandoverRequest(ApiModel):
    """预览或执行交接。

    先带 ``dry_run`` 预览，再带 ``confirmed`` 执行。两者都没有或同时为真时返回 422。
    ``with_admin`` 表示同时转交平台管理员身份，只有原账号是管理员时可以为真。
    """

    to_user_id: str
    with_admin: bool = False
    dry_run: bool = False
    confirmed: bool = False

    @model_validator(mode="after")
    def _mode(self) -> "HandoverRequest":
        if self.dry_run == self.confirmed:
            raise ValueError("dry_run 和 confirmed 必须且只能有一个为真")
        return self


class HandoverParty(ApiModel):
    """原账号或接收人。``name`` 是姓名。"""

    id: str
    name: str
    is_active: bool


class HandoverMoves(ApiModel):
    """转交的数量。``archived_boards`` 含在 ``boards`` 里，``admin_conversations`` 含在 ``conversations`` 里。"""

    boards: int
    archived_boards: int
    conversations: int
    admin_conversations: int
    personal_files: int
    source_grants: int


class HandoverRename(ApiModel):
    """与接收人的文件重名，转过去后改用的名称。"""

    from_: str = Field(alias="from")
    to: str


class HandoverShares(ApiModel):
    """各状态的链接数，含义与《08 只读分享》相同。交接不改变任何一条的状态。"""

    ok: int
    paused: int
    detached: int
    ended: int


class HandoverPreview(ApiModel):
    """将要转交什么，没有任何改动。

    ``grants_added`` 是接收人将新得到授权的来源名称，已经有的不列。``admin_role_available`` 表示可以
    勾选平台管理员身份，``admin_role_required`` 表示原账号是唯一启用的管理员，不勾选就不能交接。
    ``admin_conversations_readable`` 为假表示管理会话会归到接收人名下，但读不到内容。
    """

    from_: HandoverParty = Field(alias="from")
    to: HandoverParty
    moves: HandoverMoves
    grants_added: list[str]
    files_renamed: list[HandoverRename]
    shares: HandoverShares
    admin_role_available: bool
    admin_role_required: bool = False
    admin_conversations_readable: bool


class HandoverResult(ApiModel):
    """已完成的交接和实际转交的数量，与预览一致。"""

    handover_id: str
    moves: HandoverMoves


class HandoverUser(ApiModel):
    """操作交接的管理员。"""

    id: str
    name: str


class HandoverObject(ApiModel):
    """转交的一个对象。``name`` 是现在的名称，已删除的为空。"""

    id: str
    name: str | None


class HandoverItems(ApiModel):
    """转交清单，选错接收人时据此人工处理。会话随看板走，只给数量。"""

    boards: list[HandoverObject]
    personal_files: list[HandoverObject]
    sources: list[HandoverObject]
    conversations: int


class HandoverRecord(ApiModel):
    """一次成功的交接。``direction`` 相对所查的账号：``out`` 转出，``in`` 转入。"""

    handover_id: str
    direction: Literal["out", "in"]
    from_: HandoverParty = Field(alias="from")
    to: HandoverParty
    requested_by: HandoverUser
    with_admin: bool
    items: HandoverItems
    created_at: datetime
