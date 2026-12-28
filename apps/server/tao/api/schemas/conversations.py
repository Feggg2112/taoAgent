"""会话、消息、问题、追问、任务和对话事件流的结构，对应《05 对话分析》。

``Stream`` 开头的是事件流里各种 ``data-*`` 片段的内容。历史消息的 ``parts`` 用同一组片段，
前端由此得到它们的类型。对话里的数字只引用执行编号，不写数值。
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field, model_validator

from tao.api.schemas.common import ApiModel, Page
from tao.api.schemas.models import ReasoningEffort
from tao.api.schemas.query import CaliberLine, VerificationStatus
from tao.common.limits import MESSAGE_MAX_CHARS
from tao.tasks.registry import Kind as TaskKind

#: 用户的原话。全是空白时拒绝，但不去掉首尾空白，保存和比对的都是原文
MessageText = Annotated[str, Field(min_length=1, max_length=MESSAGE_MAX_CHARS, pattern=r"\S")]

TaskStatus = Literal[
    "queued", "running", "waiting_user", "waiting_admin", "finished", "failed", "cancelled"
]

#: 对话任务的步骤，依次为理解问题、查目录、澄清、生成计划、校验、执行、核对、生成页面。只用于显示进度
TaskStage = Literal[
    "understanding",
    "searching",
    "clarifying",
    "planning",
    "validating",
    "executing",
    "verifying",
    "composing",
]

#: 含义见《05 对话分析 · 问题状态》
QuestionStatus = Literal[
    "pending", "active", "waiting_user", "waiting_admin", "answered", "excluded", "terminated"
]


# ---------------------------------------------------------------- 事件流片段的内容
class StreamTask(ApiModel):
    """``data-task``：任务状态和步骤。没有在执行时不带 ``stage``。"""

    status: TaskStatus
    stage: TaskStage | None = None


class StreamQuestionItem(ApiModel):
    """一个问题。``window`` 是它自己的时间范围，如 ``2026-12``，没有时间条件时为空。

    ``reason`` 是等待或终止的原因代码。
    """

    id: str
    text: str
    window: str | None
    status: QuestionStatus
    reason: str | None = None


class StreamQuestions(ApiModel):
    """``data-questions``：问题清单。每次都是完整的一份，包括本轮不处理和已终止的。"""

    items: list[StreamQuestionItem]


class ClarificationOption(ApiModel):
    """追问的一个选项。口径类选项附带服务端生成的计算说明，选中就是确认它。"""

    id: str
    label: str
    lines: list[CaliberLine] = []


class StreamClarification(ApiModel):
    """``data-clarification``：一个追问。

    ``choice`` 选择口径，``binding`` 确认字段对应，``missing_input`` 来源里缺少口径需要的数据。
    ``free_text`` 为真时可以自由填写。``question_ids`` 是受影响的问题，“本轮不处理”据此提交。
    """

    kind: Literal["choice", "binding", "missing_input"]
    prompt: str
    options: list[ClarificationOption]
    free_text: bool
    status: Literal["open", "answered", "cancelled"]
    question_ids: list[str] = []


class StreamAdminRequest(ApiModel):
    """``data-admin-request``：正在等负责人处理的事。

    只说明在等什么，不含候选键、匹配率和配置步骤。``ticket_no`` 显示为 ``#REQ-0501``。
    ``handled_by`` 为 ``owner`` 时是个人文件，提示本人到文件管理中确认。
    """

    kind: Literal["relation", "business_key", "structure"]
    ticket_no: int
    message: str
    handled_by: Literal["admin", "owner"]
    status: Literal["open", "deferred", "resolved", "rejected", "withdrawn"]
    question_ids: list[str] = []


class StreamVerification(ApiModel):
    """``data-verification``：一次执行的核对结论，不含数值。片段编号就是执行编号。"""

    plan_id: str
    status: VerificationStatus


class StreamResult(ApiModel):
    """``data-result``：引用一次执行的某个输出。

    平台不保存查询结果。前端按 ``execution_id`` 取得计划和参数，再以当前身份重新取数，
    授权收回后历史消息里的数字同样看不到。
    """

    execution_id: str
    output_id: str
    # 已核验的输出标题。历史消息在授权范围内尽量恢复。
    label: str | None = None
    rows: Literal["total", "groups"]


class StreamDraft(ApiModel):
    """``data-draft``：草稿的新修订号和变动的组件。"""

    revision: int
    widget_ids: list[str]


class StreamProcess(ApiModel):
    """一次实际请求的公开进展。标题和说明由平台生成，不含模型思维链和原始工具输入输出。"""

    kind: Literal["progress", "tool"]
    state: Literal["running", "succeeded", "failed", "stopped"]
    title: str
    summary: str
    debug: list[str] | None = None
    notes: list[str] | None = None


class StreamUsage(ApiModel):
    """``data-usage``：最近一次模型请求的上下文用量。

    ``used_tokens`` 是输入量，``total_tokens`` 是模型的上下文上限，``cached_tokens`` 是其中命中缓存的部分。
    供应商没有返回的为空，前端不显示也不估算。剩余量和命中率由前端相减、相除得到。
    """

    used_tokens: int | None
    total_tokens: int | None
    cached_tokens: int | None


# ---------------------------------------------------------------- 消息片段
class TextPart(ApiModel):
    """一段文字。事件流里由 ``text-start``、``text-delta``、``text-end`` 逐步送达。"""

    type: Literal["text"]
    text: str


class TaskPart(ApiModel):
    """任务进度，编号是任务编号。"""

    type: Literal["data-task"]
    id: str
    data: StreamTask


class QuestionsPart(ApiModel):
    """问题清单，编号是会话编号。"""

    type: Literal["data-questions"]
    id: str
    data: StreamQuestions


class ClarificationPart(ApiModel):
    """追问，编号是追问编号。"""

    type: Literal["data-clarification"]
    id: str
    data: StreamClarification


class AdminRequestPart(ApiModel):
    """等待负责人处理，编号是待办编号。"""

    type: Literal["data-admin-request"]
    id: str
    data: StreamAdminRequest


class VerificationPart(ApiModel):
    """核对结论，编号是执行编号。"""

    type: Literal["data-verification"]
    id: str
    data: StreamVerification


class ResultPart(ApiModel):
    """结果引用，编号只在本条消息内有效。"""

    type: Literal["data-result"]
    id: str
    data: StreamResult


class DraftPart(ApiModel):
    """草稿变动，编号是看板编号。"""

    type: Literal["data-draft"]
    id: str
    data: StreamDraft


class ProcessPart(ApiModel):
    """消息内按首次出现的位置展示，同编号的后续事件仅更新状态。"""

    type: Literal["data-process"]
    id: str
    data: StreamProcess


class UsagePart(ApiModel):
    """上下文用量，编号是会话编号。"""

    type: Literal["data-usage"]
    id: str
    data: StreamUsage


#: 事件流里的 ``data-*`` 片段。同一个编号再次出现时覆盖前一次
DATA_PARTS = (
    TaskPart,
    QuestionsPart,
    ClarificationPart,
    AdminRequestPart,
    VerificationPart,
    ResultPart,
    DraftPart,
    UsagePart,
    ProcessPart,
)

MessagePart = Annotated[
    TextPart
    | TaskPart
    | QuestionsPart
    | ClarificationPart
    | AdminRequestPart
    | VerificationPart
    | ResultPart
    | DraftPart
    | UsagePart
    | ProcessPart,
    Field(discriminator="type"),
]


# ---------------------------------------------------------------- 会话
class AssistantStatus(ApiModel):
    """助手能不能用。来源没有授权给 AI 的内容时为假，界面说明原因、不显示输入框，手动配置照常可用。"""

    available: bool
    reason: Literal["AI_SCOPE_EMPTY"] | None


class ConversationDetail(ApiModel):
    """会话和它的模型设置。

    ``business`` 属于一个看板，``admin`` 属于管理员和一个来源。``model_id`` 为空用平台默认模型，
    ``reasoning_effort`` 为空用该模型的默认档位。
    """

    id: str
    kind: Literal["business", "admin"]
    board_id: str | None
    source_id: str
    model_id: str | None
    reasoning_effort: ReasoningEffort | None
    assistant: AssistantStatus


class ConversationUpdate(ApiModel):
    """修改本会话的模型设置。省略的项不改，``null`` 恢复为默认。"""

    model_id: str | None = None
    reasoning_effort: ReasoningEffort | None = None


# ---------------------------------------------------------------- 任务
class TaskDetail(ApiModel):
    """后台任务。对话、文件解析、结构读取和模型检测共用。

    ``finished`` 只表示这一轮跑完，不代表每个问题都有答案。对话任务的 ``stage`` 见 ``TaskStage``，
    其他任务自行约定，都只用于显示。``result`` 是非对话任务的结果摘要，只有数量和编号。
    取消执行中的任务要等 Worker 停下，这期间 ``cancel_requested_at`` 有值而状态还没变。
    """

    id: str
    kind: TaskKind
    status: TaskStatus
    stage: str | None
    conversation_id: str | None
    source_id: str | None
    error_code: str | None
    result: dict[str, Any] | None
    cancel_requested_at: datetime | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


# ---------------------------------------------------------------- 消息
class ChatMessage(ApiModel):
    """一条消息。``streaming`` 是还没说完的回复，由事件流从头重放补全。"""

    id: str
    role: Literal["user", "assistant", "system"]
    status: Literal["streaming", "complete", "aborted", "failed"]
    parts: list[MessagePart]
    task_id: str | None
    created_at: datetime


class OpenClarification(StreamClarification):
    """还没有回答的追问。"""

    id: str


class MessageHistory(Page[ChatMessage]):
    """历史消息，按时间正序。更早的一页把 ``next_cursor`` 作为 ``before`` 再取。

    问题清单和未回答的追问是当前状态，不随翻页变化。``task`` 是最近一个任务，刷新页面后据此显示
    等待、失败和重试。
    """

    conversation: ConversationDetail
    questions: list[StreamQuestionItem]
    clarifications: list[OpenClarification]
    task: TaskDetail | None


class BoardCreate(ApiModel):
    """首发。

    ``client_message_id`` 由浏览器在按下发送时生成，超时、断网和点重试都沿用原来的，
    所以重复提交得到同一个看板。``model_id`` 和 ``reasoning_effort`` 为空时用平台默认。
    """

    source_id: str
    client_message_id: UUID
    text: MessageText
    model_id: str | None = None
    reasoning_effort: ReasoningEffort | None = None


class BoardCreated(ApiModel):
    """首发创建的对象。首次返回 201，重复提交返回 200，内容相同。"""

    board_id: str
    conversation_id: str
    message_id: str
    task_id: str


class MessageSend(ApiModel):
    """后续消息。重发时沿用同一个 ``client_message_id``，返回原来的消息。"""

    client_message_id: UUID
    text: MessageText


class MessageAccepted(ApiModel):
    """消息已收下。没有活动任务时新建，执行中的交给当前任务，等待中的被唤醒。"""

    message_id: str
    task_id: str


# ---------------------------------------------------------------- 追问、问题与口径
class ClarificationAnswer(ApiModel):
    """回答追问，``option_id`` 和 ``text`` 二选一。选中口径类选项就是确认它附带的计算说明。"""

    client_message_id: UUID
    option_id: str | None = None
    text: MessageText | None = None

    @model_validator(mode="after")
    def _one(self) -> "ClarificationAnswer":
        if (self.option_id is None) == (self.text is None):
            raise ValueError("option_id 和 text 必须且只能有一个")
        return self


class ClarificationAnswered(ApiModel):
    """回答后对话里新增的用户消息，以及重新排队的任务。前端加入列表后再打开事件流。"""

    message: ChatMessage
    task_id: str


class QuestionUpdate(ApiModel):
    """``excluded`` 为真标记“本轮不处理”，为假恢复处理。"""

    excluded: bool


class QuestionUpdated(ApiModel):
    """修改后的问题。恢复处理时 ``task_id`` 是接手的任务，前端据此打开事件流，否则为空。"""

    question: StreamQuestionItem
    task_id: str | None


class CaliberConfirmRequest(ApiModel):
    """确认计算说明，``basis_digest`` 取自草稿的 ``explanations``。"""

    basis_digest: Annotated[str, Field(min_length=1, max_length=128)]


class CaliberConfirmResult(ApiModel):
    """确认记录。确认信息写进了草稿，``revision`` 是新的修订号。"""

    confirmation_id: str
    revision: int
