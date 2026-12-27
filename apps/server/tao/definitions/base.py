"""三类定义共用的基础类型。"""

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, StringConstraints


class Strict(BaseModel):
    """未知字段一律拒绝，序列化时用别名，保证写回的 JSON 与读入的一致。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    def to_json(self) -> dict[str, Any]:
        """转成可存库的 JSON。缺省的可选字段不写出，避免升级后出现无意义的差异。"""
        return self.model_dump(mode="json", by_alias=True, exclude_unset=True)


#: 小数一律用字符串，避免浮点误差。只收普通写法，不收指数、全角数字和正号，前后端用同一条规则判断
DecimalText = Annotated[
    str, StringConstraints(max_length=40, pattern=r"^-?[0-9]{1,30}(\.[0-9]{1,10})?$")
]


def ref(prefix: str) -> Any:
    """带前缀的编号类型，例如 ``ref("pl")`` 只接受 ``pl_…``。"""
    return Annotated[str, StringConstraints(pattern=rf"^{prefix}_[A-Za-z0-9_]{{1,60}}$")]


Label = Annotated[str, StringConstraints(min_length=1, max_length=60, strip_whitespace=True)]
LongText = Annotated[str, StringConstraints(max_length=500)]
