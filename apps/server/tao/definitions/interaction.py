"""交互定义 ``tao.interaction``：点击和筛选会改变什么。

变量是页面上的一个筛选值，规则说明某个事件发生后做什么。见《查询与页面协议 · 交互定义》。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from tao.definitions.analysis import OutputId, ParamId, PlanId, TimeWindow
from tao.definitions.base import Label, Strict, ref
from tao.definitions.page import PageId, PanelId, VariableId, WidgetId

INTERACTION_SCHEMA = "tao.interaction/1.0"
RuleId = ref("ir")


class BoardScope(Strict):
    """变量对所有页生效。"""

    kind: Literal["board"]


class PageScope(Strict):
    """变量只对一页生效，不能控制其他页的组件。"""

    kind: Literal["page"]
    page_id: PageId


Scope = Annotated[BoardScope | PageScope, Field(discriminator="kind")]


class Target(Strict):
    """变量控制哪个组件的哪个参数。没列出的组件不受影响。"""

    widget_id: WidgetId
    param_id: ParamId


class MembersFrom(Strict):
    """候选值取自哪份计划的哪个参数。"""

    plan_id: PlanId
    param_id: ParamId


class _Variable(Strict):
    id: VariableId
    label: Label
    scope: Scope
    targets: list[Target] = Field(default_factory=list, max_length=200)


class MemberVariable(_Variable):
    """成员变量。"""

    type: Literal["member"]
    default: list[str] | None = None
    members_from: MembersFrom


class SearchVariable(_Variable):
    """检索变量。"""

    type: Literal["search"]
    default: Annotated[str, Field(max_length=100)] | None = None


class TimeVariable(_Variable):
    """时间变量。"""

    type: Literal["time_window"]
    default: TimeWindow | None = None


Variable = Annotated[MemberVariable | SearchVariable | TimeVariable, Field(discriminator="type")]


class Trigger(Strict):
    """由哪个组件的什么事件触发。"""

    widget_id: WidgetId
    event: Literal["select", "row_action", "reset", "click"]


class SetVariable(Strict):
    """用被点中的那一行的输出给变量赋值。``toggle`` 为真时，再点一次取消。"""

    action: Literal["set_variable"]
    variable_id: VariableId
    from_output: OutputId
    toggle: bool = False


class ResetVariables(Strict):
    """恢复默认值。"""

    action: Literal["reset_variables"]
    variable_ids: list[VariableId] = Field(min_length=1, max_length=20)


class PanelMap(Strict):
    """把行内的输出或来源组件当前的参数，传给面板里的组件。两者必须且只能有一个。"""

    widget_id: WidgetId
    param_id: ParamId
    from_output: OutputId | None = None
    from_param: ParamId | None = None

    @model_validator(mode="after")
    def _one(self) -> PanelMap:
        if (self.from_output is None) == (self.from_param is None):
            raise ValueError("from_output 和 from_param 必须且只能有一个")
        return self


class PanelBack(Strict):
    """关闭面板后焦点回到哪个组件。"""

    focus_widget_id: WidgetId


class OpenPanel(Strict):
    """打开下钻面板。"""

    action: Literal["open_panel"]
    panel_id: PanelId
    title_output: OutputId | None = None
    map: list[PanelMap] = Field(default_factory=list, max_length=20)
    back: PanelBack | None = None


class Refresh(Strict):
    """用当前变量重新取数。"""

    action: Literal["refresh"]


class GoToPage(Strict):
    """切换页签。"""

    action: Literal["go_to_page"]
    page_id: PageId


Action = Annotated[
    SetVariable | ResetVariables | OpenPanel | Refresh | GoToPage, Field(discriminator="action")
]


class Rule(Strict):
    """一条交互规则。"""

    id: RuleId
    on: Trigger
    do: Action


class Interaction(Strict):
    """交互定义整体。"""

    schema_: Literal["tao.interaction/1.0"] = Field(alias="schema")
    variables: list[Variable] = Field(default_factory=list, max_length=50)
    rules: list[Rule] = Field(default_factory=list, max_length=100)
