"""页面定义 ``tao.page``：有哪些组件、怎么摆、绑定哪个输出。

样式只接受约定的取值，不接受 CSS。组件与布局规则见《查询与页面协议 · 页面定义》。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from tao.definitions.analysis import CaliberId, OutputId, PlanId
from tao.definitions.base import Label, LongText, Strict, ref

PAGE_SCHEMA = "tao.page/1.0"

WidgetId, PageId, PanelId, VariableId = ref("wg"), ref("pg"), ref("pn"), ref("va")
Accent = Literal["c1", "c2", "c3", "c4"]
Affix = Annotated[str, Field(max_length=10)]
Span = Annotated[int, Field(ge=3, le=12)]


class HeadingProps(Strict):
    """标题。可以引用口径，页面上能展开口径说明。"""

    text: Label
    caliber_id: CaliberId | None = None


class TextProps(Strict):
    """说明文字，只作纯文本显示。"""

    text: Annotated[str, Field(max_length=2000)]


class KpiProps(Strict):
    """指标卡。"""

    title: Label
    prefix: Affix | None = None
    suffix: Affix | None = None
    accent: Accent | None = None
    tone: Literal["default", "soft"] | None = None


class ChartProps(Strict):
    """柱状图、横条图和折线图。"""

    title: Label
    variant: Literal["column", "bar", "line"]
    accent: Accent | None = None
    show_values: bool | None = None
    highlight_variable_id: VariableId | None = None


class DonutProps(Strict):
    """环形图。"""

    title: Label
    show_values: bool | None = None
    highlight_variable_id: VariableId | None = None


class TableProps(Strict):
    """表格。设了 ``row_action_label`` 才显示行内按钮。"""

    title: Label
    page_size: int | None = Field(default=None, ge=1, le=200)
    density: Literal["cozy", "compact"] | None = None
    amount_bold: bool | None = None
    row_action_label: Annotated[str, Field(min_length=1, max_length=12)] | None = None
    highlight_variable_id: VariableId | None = None


class FilterControl(Strict):
    """筛选条里的一个控件。"""

    kind: Literal["select", "segment", "search", "month"]
    variable_id: VariableId


class FilterBarProps(Strict):
    """筛选条。"""

    title: Label | None = None
    controls: list[FilterControl] = Field(min_length=1, max_length=8)


class VariableProps(Strict):
    """绑定单个变量的控件。"""

    label: Label | None = None
    placeholder: LongText | None = None
    variable_id: VariableId


class ActionProps(Strict):
    """按钮，只有“刷新”和“下一页”两类，点击后做什么由交互定义决定。"""

    label: Annotated[str, Field(min_length=1, max_length=12)]
    kind: Literal["refresh", "next_page"] = "refresh"


class KpiBinding(Strict):
    """指标卡绑定总计行的一个数值输出。"""

    plan_id: PlanId
    rows: Literal["total"]
    value: OutputId


class ChartBinding(Strict):
    """图表绑定一个分类和 1 至 4 个数值。"""

    plan_id: PlanId
    rows: Literal["groups"]
    category: OutputId
    values: list[OutputId] = Field(min_length=1, max_length=4)


class DonutBinding(Strict):
    """环形图绑定一个分类和一个数值。"""

    plan_id: PlanId
    rows: Literal["groups"]
    category: OutputId
    values: list[OutputId] = Field(min_length=1, max_length=1)


class TableBinding(Strict):
    """表格绑定一组输出作为列。"""

    plan_id: PlanId
    rows: Literal["groups"]
    columns: list[OutputId] = Field(min_length=1, max_length=40)


class _Widget(Strict):
    id: WidgetId
    v: Literal[1] = 1
    span: Span


class HeadingWidget(_Widget):
    """标题组件。"""

    type: Literal["heading"]
    props: HeadingProps


class TextWidget(_Widget):
    """文字组件。"""

    type: Literal["text"]
    props: TextProps


class KpiWidget(_Widget):
    """指标卡组件。``binding`` 为空表示还没有选数据，草稿允许，保存时拒绝。"""

    type: Literal["kpi"]
    props: KpiProps
    binding: KpiBinding | None = None


class ChartWidget(_Widget):
    """图表组件。"""

    type: Literal["chart"]
    props: ChartProps
    binding: ChartBinding | None = None


class DonutWidget(_Widget):
    """环形图组件。"""

    type: Literal["donut"]
    props: DonutProps
    binding: DonutBinding | None = None


class TableWidget(_Widget):
    """表格组件。"""

    type: Literal["table"]
    props: TableProps
    binding: TableBinding | None = None


class FilterBarWidget(_Widget):
    """筛选条组件。"""

    type: Literal["filter_bar"]
    props: FilterBarProps


class SelectFilterWidget(_Widget):
    """下拉筛选组件。"""

    type: Literal["select_filter"]
    props: VariableProps


class SegmentFilterWidget(_Widget):
    """分段筛选组件。"""

    type: Literal["segment_filter"]
    props: VariableProps


class SearchBoxWidget(_Widget):
    """检索框组件。"""

    type: Literal["search_box"]
    props: VariableProps


class ActionWidget(_Widget):
    """按钮组件。"""

    type: Literal["action"]
    props: ActionProps


Widget = Annotated[
    HeadingWidget
    | TextWidget
    | KpiWidget
    | ChartWidget
    | DonutWidget
    | TableWidget
    | FilterBarWidget
    | SelectFilterWidget
    | SegmentFilterWidget
    | SearchBoxWidget
    | ActionWidget,
    Field(discriminator="type"),
]


class PageDef(Strict):
    """一个页签。组件按数组顺序排列，换行由前端处理。"""

    id: PageId
    title: Label
    widgets: list[Widget] = Field(default_factory=list, max_length=200)


class PanelDef(Strict):
    """下钻时打开的面板。"""

    id: PanelId
    title: Label
    widgets: list[Widget] = Field(default_factory=list, max_length=20)


class PageDoc(Strict):
    """页面定义整体。"""

    schema_: Literal["tao.page/1.0"] = Field(alias="schema")
    pages: list[PageDef] = Field(default_factory=list, max_length=20)
    panels: list[PanelDef] = Field(default_factory=list, max_length=20)
