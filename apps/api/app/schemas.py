"""API 与 PageSpec 契约的数据模型定义，与 ``docs/接口契约.md`` 保持一致。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

# 非空业务标识与名称（字段名、标题、配置名等）
Name = Annotated[str, Field(min_length=1, max_length=256)]
# 六位十六进制颜色值，如 #078260
Color = Annotated[str, Field(pattern="^#[0-9a-fA-F]{6}$")]
# 过滤与条件标签共用的比较运算符
Op = Literal["eq", "ne", "contains", "gt", "gte", "lt", "lte"]
# 过滤条件或规则比较值的标量类型
Value = str | float | bool


class Strict(BaseModel):
    """严格模型基类：禁止未声明字段、自动去除首尾空白并拒绝 NaN/Inf。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Agent(Strict):
    """智能体配置模型，绑定业务知识、字段别名与默认查询页参数。"""

    name: Name
    description: str = ""
    systemPrompt: str = ""
    knowledge: list[str] = []
    # 别名 -> 真实字段名映射，用于自然语言匹配
    fieldAliases: dict[Name, Name] = {}
    # 为空表示跟随默认模型，"offline" 表示强制使用离线规则
    modelId: str = ""
    defaultPageSize: int = Field(20, ge=1, le=200)


class Model(Strict):
    """OpenAI 兼容模型连接配置。"""

    name: Name
    baseUrl: HttpUrl
    model: Name
    # repr=False 防止日志或报错中泄露密钥明文；仅允许可见 ASCII 字符
    apiKey: str = Field("", repr=False, pattern=r"^[!-~]*$")
    # 允许引用服务端环境变量名，限定白名单前缀降低误读风险
    keyEnv: str = Field("", pattern=r"^(OPENAI_API_KEY|AGENT_[A-Z0-9_]+_KEY)?$")
    timeout: int = Field(45, ge=1, le=180)
    isDefault: bool = False

    @field_validator("baseUrl")
    @classmethod
    def endpoint(cls, url):
        """拒绝携带账号密码、查询参数或片段的 Base URL，避免密钥误嵌在 URL 中。"""
        if url.username or url.password or url.query or url.fragment:
            raise ValueError("请填写不带认证和参数的 Base URL")
        return url


class Meta(Strict):
    """工作表单列元数据，由前端解析表格后随规划请求上报。"""

    name: Name
    type: Literal["string", "number", "date", "boolean"]
    # 为 True 时表明该列唯一值较少，适合推荐下拉筛选
    enumHint: bool = False


class Rule(Strict):
    """单元格条件样式/标签规则。"""

    op: Op
    value: Value
    color: Color
    badge: bool = True


class Column(Strict):
    """明细表列展示配置。"""

    field: Name
    label: str = ""
    align: Literal["left", "center", "right"] = "left"
    width: int | None = Field(None, ge=50, le=1000)
    decimals: int | None = Field(None, ge=0, le=10)
    thousands: bool = False
    currency: Literal["", "¥", "$"] = ""
    dateFormat: Literal["YYYY-MM-DD", "YYYY/MM/DD", "YYYY年MM月DD日"] = "YYYY-MM-DD"
    rules: list[Rule] = []


class Search(Strict):
    """查询条件栏单个搜索项配置。"""

    field: Name
    label: str = ""
    # auto 由规划器根据字段类型、枚举提示和命名特征自动推断具体控件
    component: Literal["auto", "input", "select", "range", "dateRange"] = "auto"
    operator: Literal["eq", "contains", "between"] | None = None
    placeholder: str = ""
    width: int | None = Field(None, ge=80, le=800)


class Filter(Strict):
    """固定过滤条件，在明细查询与报表聚合前均生效。"""

    field: Name
    op: Op
    value: Value


class Sort(Strict):
    """明细表排序规则。"""

    field: Name
    direction: Literal["asc", "desc"]


class Style(Strict):
    """查询页整体主题与表格视觉配置。"""

    theme: Literal["business-blue", "light", "dark"] = "light"
    striped: bool = False
    bordered: bool = False
    sticky: bool = True
    headerColor: Color | None = None
    density: Literal["compact", "normal", "loose"] = "normal"
    rowHeight: int | None = Field(None, ge=24, le=120)
    # 搜索栏每行容纳的控件数
    perRow: int = Field(3, ge=1, le=6)


class Pagination(Strict):
    """明细分页配置。"""

    pageSize: int = Field(20, ge=1, le=200)


class Metric(Strict):
    """报表聚合指标定义。"""

    op: Literal["count", "sum", "avg", "min", "max", "distinct"]
    # count 统计行数时无需指定字段，规划器会将其归一化为 None
    field: Name | None = None
    label: str = ""
    decimals: int = Field(2, ge=0, le=8)


class Report(Strict):
    """统计报表配置，为空时表示明细查询视图。"""

    # 为空列表表示全表汇总指标卡模式
    groupBy: list[Name] = Field(default_factory=list, max_length=5)
    metrics: list[Metric] = Field(min_length=1, max_length=8)
    chart: Literal["bar", "line", "none"] = "bar"
    # 图表所展示指标在 metrics 数组中的下标（从 0 开始）
    chartIndex: int = Field(0, ge=0)
    # 按分组字段名或指标 label 排序
    orderBy: Name | None = None
    direction: Literal["asc", "desc"] = "desc"
    # 折线/分组涉及日期字段时的聚合粒度
    period: Literal["day", "month", "year"] = "day"


class PageSpec(Strict):
    """查询页完整声明式规范，由前端按该结构实时渲染明细表或统计报表。"""

    report: Report | None = None
    title: Name
    sheet: Name
    columns: list[Column] = Field(min_length=1)
    searchFields: list[Search] = []
    filters: list[Filter] = []
    sort: list[Sort] = []
    pagination: Pagination = Pagination()
    style: Style = Style()


class RequestPlan(Strict):
    """页面规划接口 ``POST /api/plan`` 的请求载荷。"""

    agentId: Name
    sheet: Name
    fields: list[Meta] = Field(min_length=1)
    current: PageSpec
    question: str = Field(min_length=1, max_length=5000)
