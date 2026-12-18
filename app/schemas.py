from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

Name = Annotated[str, Field(min_length=1, max_length=256)]
Color = Annotated[str, Field(pattern="^#[0-9a-fA-F]{6}$")]
Op = Literal["eq","ne","contains","gt","gte","lt","lte"]
Value = str | float | bool

class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

class Agent(Strict):
    name: Name
    description: str = ""
    systemPrompt: str = ""
    knowledge: list[str] = []
    fieldAliases: dict[Name,Name] = {}
    modelId: str = ""
    defaultPageSize: int = Field(20,ge=1,le=200)

class Model(Strict):
    name: Name
    baseUrl: HttpUrl
    model: Name
    apiKey: str = Field("",repr=False,pattern=r"^[!-~]*$")
    keyEnv: str = Field("",pattern=r"^(OPENAI_API_KEY|AGENT_[A-Z0-9_]+_KEY)?$")
    timeout: int = Field(45,ge=1,le=180)
    isDefault: bool = False

    @field_validator("baseUrl")
    @classmethod
    def endpoint(cls,url):
        if url.username or url.password or url.query or url.fragment:
            raise ValueError("请填写不带认证和参数的 Base URL")
        return url

class Meta(Strict):
    name: Name
    type: Literal["string","number","date","boolean"]
    enumHint: bool = False

class Rule(Strict):
    op: Op
    value: Value
    color: Color
    badge: bool = True

class Column(Strict):
    field: Name
    label: str = ""
    align: Literal["left","center","right"] = "left"
    width: int | None = Field(None,ge=50,le=1000)
    decimals: int | None = Field(None,ge=0,le=10)
    thousands: bool = False
    currency: Literal["","¥","$"] = ""
    dateFormat: Literal["YYYY-MM-DD","YYYY/MM/DD","YYYY年MM月DD日"] = "YYYY-MM-DD"
    rules: list[Rule] = []

class Search(Strict):
    field: Name
    label: str = ""
    component: Literal["auto","input","select","range","dateRange"] = "auto"
    operator: Literal["eq","contains","between"] | None = None
    placeholder: str = ""
    width: int | None = Field(None,ge=80,le=800)

class Filter(Strict):
    field: Name
    op: Op
    value: Value

class Sort(Strict):
    field: Name
    direction: Literal["asc","desc"]

class Style(Strict):
    theme: Literal["business-blue","light","dark"] = "light"
    striped: bool = False
    bordered: bool = False
    sticky: bool = True
    headerColor: Color | None = None
    density: Literal["compact","normal","loose"] = "normal"
    rowHeight: int | None = Field(None,ge=24,le=120)
    perRow: int = Field(3,ge=1,le=6)

class Pagination(Strict):
    pageSize: int = Field(20,ge=1,le=200)

class Metric(Strict):
    op: Literal["count","sum","avg","min","max","distinct"]
    field: Name | None = None
    label: str = ""
    decimals: int = Field(2, ge=0, le=8)

class Report(Strict):
    groupBy: list[Name] = Field(default_factory=list, max_length=5)
    metrics: list[Metric] = Field(min_length=1, max_length=8)
    chart: Literal["bar","line","none"] = "bar"
    chartIndex: int = Field(0,ge=0)
    orderBy: Name | None = None
    direction: Literal["asc","desc"] = "desc"
    period: Literal["day","month","year"] = "day"

class PageSpec(Strict):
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
    agentId: Name
    sheet: Name
    fields: list[Meta] = Field(min_length=1)
    current: PageSpec
    question: str = Field(min_length=1,max_length=5000)
