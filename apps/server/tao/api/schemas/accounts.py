"""注册、登录会话、用户管理和治理审计的结构，对应《01 账号与权限》。

密码用 ``SecretStr`` 接收，不会随日志或错误信息输出。强度由 ``common.passwords`` 检查，这里只限长度。
"""

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, SecretStr, StringConstraints, model_validator
from pydantic_core import PydanticCustomError

from tao.api.schemas.common import ApiModel

UserRole = Literal["admin", "member"]
_LOGIN_NAME = r"^[A-Za-z][A-Za-z0-9_]{2,19}$"


def _login_name(text: str) -> str:
    # 不用 pattern 约束：它的报错是英文正则，用户看不懂要改哪里
    if not re.fullmatch(_LOGIN_NAME, text):
        raise PydanticCustomError(
            "login_name", "账号名以字母开头，3 至 20 位，只能有字母、数字和下划线"
        )
    return text


#: 不区分大小写，入库前转成小写
LoginName = Annotated[
    str,
    AfterValidator(_login_name),
    Field(
        description="账号名，以字母开头，3 至 20 位字母、数字或下划线，不区分大小写，全平台唯一",
        json_schema_extra={"pattern": _LOGIN_NAME},
    ),
]
DisplayName = Annotated[
    str,
    StringConstraints(min_length=1, max_length=20, strip_whitespace=True),
    Field(description="姓名，最多 20 个字"),
]
NewPassword = Annotated[
    SecretStr,
    Field(max_length=256, description="至少 8 位，同时含字母和数字，常见弱密码会被拒绝"),
]


# ---------------------------------------------------------------- 注册与登录
class AccountRegister(ApiModel):
    """自行注册。注册的都是普通业务人员，角色不能由注册者指定。"""

    login_name: LoginName
    password: NewPassword
    display_name: DisplayName


class SessionLogin(ApiModel):
    """登录。

    这里不检查账号名的格式：格式不对与账号不存在一样返回 ``LOGIN_FAILED``，不额外透露信息。
    """

    login_name: str = Field(max_length=100)
    password: SecretStr = Field(max_length=256)


class SessionUser(ApiModel):
    """当前登录的用户。界面按 ``role`` 显示入口，能不能调用仍以接口返回为准。"""

    id: str
    login_name: str
    display_name: str
    role: UserRole


class SessionCreated(ApiModel):
    """登录或注册成功。登录后令牌会更换，之后的写请求用这里返回的 ``csrf_token``。"""

    user: SessionUser
    csrf_token: str


class SessionCurrent(ApiModel):
    """当前会话，未登录时 ``user`` 为空。

    令牌所在的 Cookie 脚本读不到，所以未登录也返回 ``csrf_token``：登录、注册和访客提交密钥
    都是写请求，同样要带上它。
    """

    user: SessionUser | None
    csrf_token: str


# ---------------------------------------------------------------- 用户管理
class AdminUserItem(ApiModel):
    """一个账号，以及名下资产的数量。

    ``board_count`` 含已归档的看板，``active_share_count`` 是没有永久失效的链接，含维护中和已解除
    数据绑定的。``handover_available`` 为假表示名下没有可转交的内容，会话和已归档看板也算在内。
    """

    id: str
    login_name: str
    display_name: str
    role: UserRole
    is_active: bool
    registered_via: Literal["self", "admin"]
    created_at: datetime
    board_count: int
    file_count: int
    source_grant_count: int
    active_share_count: int
    handover_available: bool


class AdminUserCreate(ApiModel):
    """管理员添加账号，对方可以直接登录。新账号没有任何平台数据源授权。"""

    login_name: LoginName
    password: NewPassword
    display_name: DisplayName
    role: UserRole = "member"


class AdminUserUpdate(ApiModel):
    """改角色、停用或启用、重置密码。只改提交的项，省略或为空表示不变，至少要有一项。"""

    role: UserRole | None = None
    is_active: bool | None = None
    password: NewPassword | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> "AdminUserUpdate":
        if self.role is None and self.is_active is None and self.password is None:
            raise ValueError("没有要修改的内容")
        return self


# ---------------------------------------------------------------- 治理审计
class AuditActor(ApiModel):
    """操作人。访客和系统没有编号和姓名，账号已不存在时姓名为空。"""

    kind: Literal["user", "share", "system"]
    id: str | None
    name: str | None


class AuditTarget(ApiModel):
    """被操作的对象。``name`` 是现在的名称，对象已删除或没有名称时为空。"""

    kind: str
    id: str | None
    name: str | None


class AuditLogItem(ApiModel):
    """一条治理审计。不含密码、链接、查询结果和消息内容。

    ``action`` 是动作代码，如 ``share.revoke``，``action_label`` 是它的中文说明。
    ``reason`` 是可以直接显示的原因，没有时为空。
    """

    id: str
    occurred_at: datetime
    actor: AuditActor
    action: str
    action_label: str
    target: AuditTarget
    result: Literal["succeeded", "failed"]
    reason: str | None
