"""模型供应商、模型和能力检测的结构，对应《04 模型与助手》。

密钥只写不读，响应里只有“是否已设置”。会话的模型设置见 ``conversations``。
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, SecretStr, StringConstraints

from tao.api.schemas.common import ApiModel

ReasoningEffort = Literal["off", "low", "medium", "high"]
ModelProtocol = Literal["openai_compatible", "anthropic_messages", "gemini"]
CheckState = Literal["untested", "passed", "failed"]

ProviderName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
ModelName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
#: 只检查写法。协议、主机和私网白名单在保存时由服务端核对
BaseUrl = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=500, pattern=r"^https?://\S+$")
]
#: 用 SecretStr 接收，打印和记日志时只会出现星号
ApiKey = Annotated[SecretStr, Field(min_length=1, max_length=500)]


# ---------------------------------------------------------------- 业务侧可选的模型
class ModelOption(ApiModel):
    """输入框里可以选的模型，只有管理员启用的。

    ``reasoning_levels`` 为空表示不支持推理档位，界面隐藏该项。``default_effort`` 已经合并了供应商的设置。
    ``context_window`` 未知时为空，界面不显示剩余容量。
    """

    id: str
    display_name: str
    provider_name: str
    is_default: bool
    reasoning_levels: list[ReasoningEffort]
    default_effort: ReasoningEffort
    context_window: int | None


# ---------------------------------------------------------------- 管理侧
class ModelChecks(ApiModel):
    """三项能力检测的结果。

    工具调用和结构化输出有一项没通过就不能启用，三项都通过才能设为默认。
    """

    chat: CheckState
    tools: CheckState
    structured: CheckState
    checked_at: datetime | None
    latency_ms: int | None
    error_code: str | None


class ProviderModel(ApiModel):
    """供应商下的一个模型。``default_effort`` 为空表示沿用供应商的设置。"""

    id: str
    model_name: str
    display_name: str
    is_enabled: bool
    is_default: bool
    context_window: int | None
    reasoning_levels: list[ReasoningEffort]
    default_effort: ReasoningEffort | None
    checks: ModelChecks


class ModelProviderDetail(ApiModel):
    """一个供应商和它名下的模型。

    ``has_key`` 只说明密钥是否已设置。列表里各供应商的修订号不同，更新时把 ``revision`` 放进 ``If-Match``。
    """

    id: str
    name: str
    protocol: ModelProtocol
    base_url: str
    has_key: bool
    is_enabled: bool
    default_effort: ReasoningEffort
    models_fetched_at: datetime | None
    revision: int
    models: list[ProviderModel]


class ModelProviderCreate(ApiModel):
    """添加供应商。预设供应商由前端填好协议和地址，提交的内容与自定义的相同。

    自建服务可以没有密钥，之后再补。
    """

    name: ProviderName
    protocol: ModelProtocol
    base_url: BaseUrl
    api_key: ApiKey | None = None
    is_enabled: bool = False
    default_effort: ReasoningEffort = "off"


class ModelProviderUpdate(ApiModel):
    """修改供应商。省略或为 ``null`` 的项不改，``api_key`` 填写后覆盖原来的密钥。"""

    name: ProviderName | None = None
    protocol: ModelProtocol | None = None
    base_url: BaseUrl | None = None
    api_key: ApiKey | None = None
    is_enabled: bool | None = None
    default_effort: ReasoningEffort | None = None


class ProviderModelCreate(ApiModel):
    """手动添加模型。``display_name`` 省略时与 ``model_name`` 相同。新增的模型要先检测才能启用。"""

    model_name: ModelName
    display_name: ModelName | None = None
    context_window: int | None = Field(default=None, ge=1)
    reasoning_levels: list[ReasoningEffort] = Field(default_factory=list, max_length=4)


class ProviderModelUpdate(ApiModel):
    """启停、推理强度和设为默认。

    省略的项不改。``default_effort`` 为 ``null`` 表示沿用供应商的设置，``context_window`` 为 ``null``
    表示未知，其余项为 ``null`` 与省略相同。``is_default`` 只能设为真，原来的默认模型随之取消；
    停用默认模型前要先改选别的。
    """

    display_name: ModelName | None = None
    is_enabled: bool | None = None
    is_default: Literal[True] | None = None
    default_effort: ReasoningEffort | None = None
    context_window: int | None = Field(default=None, ge=1)
    reasoning_levels: list[ReasoningEffort] | None = Field(default=None, max_length=4)
