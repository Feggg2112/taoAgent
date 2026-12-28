"""业务助手 Agent 内核。

通过依赖注入协议 ``BusinessRuntime`` 与平台库、查询核对和看板草稿协作，本模块本身绝不导入
``tao.sources``、``tao.query``、``tao.boards``、``tao.catalog.models`` 或任何模型 SDK。
所有模型请求均强制经由 ``tao.agent.outbound.ModelGateway`` 发出。
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from uuid import UUID

from tao.agent import context as ctx_mod
from tao.agent.context import CheckpointState, UserMessageRecord
from tao.agent.outbound import (
    AiScopeChanged,
    CatalogFragment,
    ModelGateway,
    ModelUsage,
    OutboundFragment,
    ReminderFragment,
    ToolCallSpec,
    ToolSpec,
    sanitize_query_result_for_model,
)
from tao.agent.progress import ProcessTrace
from tao.aiconfig.service import ResolvedModel
from tao.catalog import ai_view
from tao.catalog.ai_view import AiCatalog
from tao.common.errors import Problem
from tao.common.ids import encode_id
from tao.definitions.analysis import Analysis

#: 一轮对话任务的模型请求与工具调用上限（见《共用任务机制 · 上限》）
MAX_MODEL_CALLS_PER_TURN = 30
MAX_TOOL_CALLS_PER_TURN = 40
MAX_PLAN_RETRIES = 3
MAX_UNGROUNDED_NUMBER_RETRIES = 2
MAX_SCOPE_REBUILDS = 3

#: 无汇总授权且两次重写仍含无出处数字时使用的固定安全文案（不含任何数字）
FIXED_NO_DATA_FALLBACK_TEXT = "当前无法提供有依据的数值，请以核对状态和画布实际显示为准。"

#: 业务助手固定系统指令（写在代码里，绝不含任何来源名称或结构信息）
BUSINESS_SYSTEM_PROMPT = (
    "你是 Tao Agent 的业务分析助手，使用简体中文回答。\n"
    "必须遵守以下硬性规则：\n"
    "1. 收到多问题消息时，先调用 update_questions 拆解全部问题，保留各自时间范围并将共用条件复制到每个问题，不得擅自删除问题。\n"
    "2. 发现口径、归期或地区维度存在歧义时，先调用 ask_user 追问用户确认，再决定需要哪些表和关系。\n"
    "3. 缺少已确认的表关系、表业务标识未核实或结构变化时，调用 request_relation 登记待办；仅暂停受影响的问题，可独立回答的问题继续推进。\n"
    "4. 查询目录查不到或未开放的字段一律统一回答“没有找到可用的数据”，绝不推测、不证实未开放字段是否存在。\n"
    "5. 当 model_data_level 为 none 时，你看不到任何数据数值，严禁在回复中编造或写出具体金额和数量，只做文字说明并引导用户查看页面和结果卡片。\n"
    "6. 不得要求执行 SQL，不得透露未授权内容。\n"
    "7. 提交前用 describe_tables 取 source、表 id 和 grain。保持已确认口径、范围和原字段绑定，"
    "不得伪造 confirmed。金额直取用口径 value.input 绑定原字段，metrics 引用 caliber_id，行数用 count_rows。\n"
    "口径校验返回 CALIBER_UNCONFIRMED 时，先核对已确认的编号和绑定，确需确认再用 ask_user 的"
    " options[].caliber_spec 提供 analysis 和 caliber_id，由服务端生成说明。\n"
    "同一分析中并列且无歧义的口径放在一次 ask_user，用 shared_analysis 传一次完整分析，各选项只写 id、label 和 caliber_id，"
    "说明可一次确认全部，互斥选择不要合并。已确认的口径不得重复询问。\n"
    "取数核验不等于展示。需合计时提交 totals=true。首次空白画布核验后调用 edit_page(auto_layout=true)，"
    "由服务端按已核验输出绑定图表和明细表，不重写计划。只在写入成功后报告已生成，禁止声称有未提供的切换按钮。\n"
    "8. 只按返回的阶段、路径和规则修正计划，禁止原样重试或换编号绕过限制。"
    "PLAN_INVALID 不证明数据、业务键、注释或单位有问题。KEY_UNVERIFIED 先核对 base.grain，"
    "不得猜测原因、次数或要求用户补无关资料。retryable=false 时停止该计划，说明未取得核验结果。"
)

_ANALYSIS_SCHEMA = Analysis.model_json_schema(by_alias=True)
_PLAN_ID_PATTERN = _ANALYSIS_SCHEMA["$defs"]["Plan"]["properties"]["id"]["pattern"]
_PATH_KEYS = frozenset(
    key
    for spec in [_ANALYSIS_SCHEMA, *_ANALYSIS_SCHEMA["$defs"].values()]
    for key in spec.get("properties", {})
)


def plan_path(parts: Sequence[Any]) -> str:
    """仅返回契约字段和数组索引，不回显额外键、动态字典键或联合类型内部名称。"""
    safe = ["analysis"]
    for part in parts:
        if isinstance(part, int) or part in _PATH_KEYS:
            safe.append(str(part))
    return ".".join(safe)


def _submission_schema() -> dict[str, Any]:
    """沿用校验模型的别名与递归引用，引用根必须位于工具参数顶层。"""
    analysis = Analysis.model_json_schema(by_alias=True)
    definitions = analysis.pop("$defs")
    # 确认凭据由服务端按看板回填，模型不生成。
    definitions["Caliber"]["properties"].pop("confirmed")
    definitions.pop("CaliberConfirmed")
    analysis["required"].append("plans")
    analysis["properties"]["plans"]["minItems"] = 1
    return {
        "type": "object",
        "$defs": definitions,
        "properties": {
            "analysis": analysis,
            "plan_id": {
                **definitions["Plan"]["properties"]["id"],
                "description": "须等于目标 plans[].id",
            },
            "question_ids": {"type": "array", "items": {"type": "string"}},
            "params": {"type": "object"},
        },
        "required": ["analysis", "plan_id"],
    }


#: 业务助手允许调用的 8 个工具定义（与《04 模型与助手 · 工具》一一对应）
BUSINESS_TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="search_catalog",
        description="按关键词搜索当前已授权且允许 AI 使用的表和字段。",
        parameters_json_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
        },
    ),
    ToolSpec(
        name="describe_tables",
        description="按表编号查看已授权表的字段定义与已确认关系。",
        parameters_json_schema={
            "type": "object",
            "properties": {
                "table_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["table_ids"],
        },
    ),
    ToolSpec(
        name="resolve_value",
        description="校验筛选值在已授权字段中是否命中；命中多个时直接由用户选择。",
        parameters_json_schema={
            "type": "object",
            "properties": {
                "table_id": {"type": "string"},
                "field_id": {"type": "string"},
                "keyword": {"type": "string"},
            },
            "required": ["table_id", "field_id", "keyword"],
        },
    ),
    ToolSpec(
        name="update_questions",
        description="登记或更新用户的问题清单与各自的时间范围、共用条件和状态（不能删除已有问题）。",
        parameters_json_schema={
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "text": {"type": "string"},
                            "window": {"type": ["string", "null"]},
                            "conditions": {"type": "object"},
                            "status": {"type": "string"},
                            "reason": {"type": ["string", "null"]},
                        },
                        "required": ["text"],
                    },
                }
            },
            "required": ["items"],
        },
    ),
    ToolSpec(
        name="ask_user",
        description="就口径歧义、字段对应或缺少必要数据向用户提出追问并附选项。",
        parameters_json_schema={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["choice", "binding", "missing_input"]},
                "prompt": {"type": "string"},
                "question_ids": {"type": "array", "items": {"type": "string"}},
                "shared_analysis": {
                    "type": "object",
                    "description": "并列口径共用的完整 submit_plan.analysis，互斥方案不传",
                },
                "options": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "label": {"type": "string"},
                            "caliber_id": {
                                "type": "string",
                                "description": "shared_analysis 中对应的口径编号",
                            },
                            "caliber_spec": {
                                "type": "object",
                                "description": "单选方案独立的 analysis 和 caliber_id",
                            },
                        },
                        "required": ["id", "label"],
                    },
                },
                "free_text": {"type": "boolean"},
            },
            "required": ["kind", "prompt", "question_ids", "options"],
        },
    ),
    ToolSpec(
        name="request_relation",
        description="在缺少已确认表关系、业务标识未核实或结构变化时创建待办，仅阻塞受影响问题。",
        parameters_json_schema={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["relation", "business_key", "structure"]},
                "question_ids": {"type": "array", "items": {"type": "string"}},
                "reason": {"type": "string"},
                "from_table_id": {"type": ["string", "null"]},
                "to_table_id": {"type": ["string", "null"]},
                "table_id": {"type": ["string", "null"]},
            },
            "required": ["kind", "question_ids", "reason"],
        },
    ),
    ToolSpec(
        name="submit_plan",
        description="提交分析定义与查询计划由服务端执行校验、真实取数与独立核对。",
        parameters_json_schema=_submission_schema(),
    ),
    ToolSpec(
        name="edit_page",
        description="把已通过核对的分析、页面和交互定义写入看板草稿。",
        parameters_json_schema={
            "type": "object",
            "properties": {
                "auto_layout": {
                    "type": "boolean",
                    "description": "仅空白草稿，使用本轮已核验计划，省略其他定义",
                },
                "expected_revision": {"type": ["integer", "null"]},
                "analysis": {"type": ["object", "null"]},
                "page": {"type": ["object", "null"]},
                "interaction": {"type": ["object", "null"]},
            },
        },
    ),
)


# ---------------------------------------------------------------- 注入回调数据结构与协议
@dataclass(frozen=True, slots=True)
class PlanSubmissionResult:
    """``submit_plan`` 回调返回给业务助手内核的核对与取数元数据。"""

    ok: bool
    plan_id: str
    plan_mode: str = "aggregate"
    error_code: str | None = None
    execution_id: str | None = None
    verification_status: str | None = None
    columns: tuple[dict[str, Any], ...] = ()
    rows: list[list[Any]] = field(default_factory=list)
    totals: list[Any] | None = None
    referenced_field_ids: tuple[str, ...] = ()
    grouped_by_business_key: bool = False
    group_row_counts: tuple[int, ...] | None = None
    total_row_count: int | None = None
    primary_outputs: tuple[dict[str, str], ...] = ()
    diagnostics: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class EditPageResult:
    """``edit_page`` 回调返回的新草稿修订号与变动组件清单。"""

    ok: bool
    revision: int | None = None
    widget_ids: tuple[str, ...] = ()
    bound_plans: tuple[str, ...] = ()
    rule: str | None = None
    path: str | None = None
    error_code: str | None = None


class BusinessRuntime(Protocol):
    """由 Worker 顶层构造并注入给业务助手内核的运行时回调协议。"""

    task_id: UUID
    lease_no: int
    conversation_id: UUID
    board_id: UUID
    source_id: UUID
    source_scope: Literal["platform", "personal"]
    owner_id: UUID
    timezone: str

    def clear_verified(self) -> None: ...
    def check_cancel(self) -> None: ...
    def record_progress(self) -> None: ...
    def set_stage(self, stage: str) -> None: ...
    def park(
        self, status: Literal["waiting_user", "waiting_admin"], *, stage: str | None = None
    ) -> None: ...
    def create_assistant_message(self) -> tuple[UUID, str]: ...
    def finalize_assistant_message(
        self, message_id: UUID, *, status: str, parts: list[dict[str, Any]]
    ) -> None: ...
    def emit_event(self, message_id: UUID, chunk: dict[str, Any]) -> None: ...
    def load_user_messages(self) -> list[UserMessageRecord]: ...
    def load_questions(self) -> list[dict[str, Any]]: ...
    def save_questions(self, items: Sequence[dict[str, Any]]) -> list[dict[str, Any]]: ...
    def mark_questions_status(
        self,
        question_ids: Sequence[str],
        *,
        status: str,
        reason: str | None = None,
        plan_id: str | None = None,
    ) -> list[dict[str, Any]]: ...
    def load_open_clarifications(self) -> list[dict[str, Any]]: ...
    def load_open_admin_requests(self) -> list[dict[str, Any]]: ...
    def open_clarification(
        self,
        *,
        tool_call_id: str,
        kind: str,
        prompt: str,
        question_ids: Sequence[str],
        options: Sequence[dict[str, Any]],
        free_text: bool,
    ) -> dict[str, Any]: ...
    def create_admin_request(
        self,
        *,
        kind: str,
        question_ids: Sequence[str],
        reason: str,
        from_table_id: str | None = None,
        to_table_id: str | None = None,
        table_id: str | None = None,
    ) -> dict[str, Any]: ...
    def resolve_value(
        self, *, table_id: str, field_id: str, keyword: str
    ) -> tuple[Literal["none", "exact", "multiple"], list[str]]: ...
    def submit_plan(
        self,
        *,
        analysis_raw: dict[str, Any],
        plan_id: str,
        question_ids: Sequence[str],
        params: dict[str, Any] | None,
        catalog: AiCatalog,
    ) -> PlanSubmissionResult: ...
    def edit_page(
        self,
        *,
        expected_revision: int | None,
        analysis_raw: dict[str, Any] | None,
        page_raw: dict[str, Any] | None,
        interaction_raw: dict[str, Any] | None,
    ) -> EditPageResult: ...
    def get_calibers_and_draft_summary(
        self,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None, int | None]: ...


# ---------------------------------------------------------------- 无出处数字拦截器
# 排除日期、年份、编号与小结构计数（如“2个问题”“第1问”“V1”“#REQ-0501”）
_SAFE_SPAN_PATTERNS = (
    re.compile(r"#REQ-\d+", re.IGNORECASE),
    re.compile(r"\b(?:tb|fd|rl|pl|ou|ex|qs|cl|rq|bd|cv|mg|tk|rs|wg|pg|pn)_[A-Za-z0-9_]+\b"),
    re.compile(r"\bV\d+\b"),
    re.compile(r"\b\d{4}[-/年]\d{1,2}(?:[-/月]\d{1,2}日?)?"),
    re.compile(r"\d{1,2}月\d{1,2}日"),
    re.compile(r"\b\d{4}年\b"),
    re.compile(r"\b\d{1,2}月\b"),
    re.compile(r"(?:第\s*\d+\s*(?:问|步|项|轮|页))"),
    re.compile(r"\b\d+\s*(?:个问题|个选项|项说明|张表|份计划|个组件|次追问)"),
    re.compile(r"修订\s*\d+"),
)
_UNGROUNDED_DATA_NUMBER_RE = re.compile(
    r"(?:[¥￥$]\s*\d[\d,]*(?:\.\d+)?)"
    r"|(?:\d[\d,]*(?:\.\d+)?\s*(?:%|％|元|万元|亿元|千元|美元|单|笔|件|条|人|家|次|个|台|套|kg|吨))"
    r"|(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?)"
    r"|(?:\d+\.\d+)"
    r"|(?<![A-Za-z0-9_])\d{2,}(?![A-Za-z0-9_])"
)


def find_ungrounded_numbers(text: str, *, allowed_tokens: set[str] | None = None) -> list[str]:
    """检测无汇总授权时助手回复里出现的无出处金额或数据数字。

    允许日期（如 ``2026-12``、``12月20日``）、工单/对象编号（如 ``#REQ-0501``）和问题序号/个数，
    其余金额、百分比、小数、千分位数字和两位以上数据数字均判定为无出处数字。
    """
    if not text:
        return []
    scrubbed = text
    for pat in _SAFE_SPAN_PATTERNS:
        scrubbed = pat.sub(" ", scrubbed)
    for token in sorted(allowed_tokens or (), key=len, reverse=True):
        if token:
            scrubbed = scrubbed.replace(token, " ")
    return [m.group(0).strip() for m in _UNGROUNDED_DATA_NUMBER_RE.finditer(scrubbed)]


# ---------------------------------------------------------------- 工具执行分派
def _handle_search_catalog(catalog: AiCatalog, args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query") or "").strip().lower()
    matched_tables: list[dict[str, Any]] = []
    matched_fields: list[dict[str, Any]] = []
    for t in catalog.tables:
        t_hit = (
            not query
            or query in t.name.lower()
            or (t.physical_name and query in t.physical_name.lower())
        )
        if t_hit:
            matched_tables.append({"id": t.id, "name": t.name, "comment": t.comment})
        for f in t.fields:
            f_hit = (
                not query
                or query in f.name.lower()
                or query in f.physical_name.lower()
                or (f.comment and query in f.comment.lower())
            )
            if f_hit:
                matched_fields.append(
                    {
                        "id": f.id,
                        "table_id": t.id,
                        "name": f.name,
                        "type": f.data_type,
                        "comment": f.comment,
                    }
                )
    if not matched_tables and not matched_fields:
        return {"tables": [], "fields": [], "message": "没有找到可用的数据"}
    return {"tables": matched_tables, "fields": matched_fields}


def _handle_describe_tables(catalog: AiCatalog, args: dict[str, Any]) -> dict[str, Any]:
    wanted = {str(x) for x in (args.get("table_ids") or ()) if x}
    tables_out: list[dict[str, Any]] = []
    found_ids: set[str] = set()
    for t in catalog.tables:
        if wanted and t.id not in wanted:
            continue
        found_ids.add(t.id)
        tables_out.append(
            {
                "id": t.id,
                "name": t.name,
                "row_meaning": t.row_meaning,
                **({"grain": list(t.grain)} if t.grain else {}),
                "comment": t.comment,
                "fields": [
                    {
                        "id": f.id,
                        "name": f.name,
                        "type": f.data_type,
                        "comment": f.comment,
                        "time_basis": f.time_basis,
                        "unit_code": f.unit_code,
                    }
                    for f in t.fields
                ],
            }
        )
    rels_out = [
        {
            "id": r.id,
            "from_table": r.from_table,
            "to_table": r.to_table,
            "cardinality": r.cardinality,
            "pairs": [
                {
                    "from_field": p.from_field,
                    "to_field": p.to_field,
                    "from_name": p.from_name,
                    "to_name": p.to_name,
                }
                for p in r.pairs
            ],
        }
        for r in catalog.relations
        if r.from_table in found_ids and r.to_table in found_ids
    ]
    if not tables_out:
        return {"tables": [], "relations": [], "message": "没有找到可用的数据"}
    return {
        "tables": tables_out,
        "relations": rels_out,
        "source": {
            "source_id": catalog.source_ref,
            "structure_id": encode_id("structure", catalog.structure_id),
        },
    }


def _stream_questions_chunk(conv_ref: str, questions: Sequence[dict[str, Any]]) -> dict[str, Any]:
    return {
        "type": "data-questions",
        "id": conv_ref,
        "data": {
            "items": [
                {
                    "id": q["id"],
                    "text": q["text"],
                    "window": q.get("window"),
                    "status": q["status"],
                    **({"reason": q["reason"]} if q.get("reason") is not None else {}),
                }
                for q in questions
            ]
        },
    }


def _merge_part(parts: list[dict[str, Any]], chunk: dict[str, Any]) -> None:
    """按片段类型与 ``id`` 合并持久化到 ``message.parts``（同 ``id`` 的 ``data-*`` 原地覆盖）。"""
    ctype = chunk.get("type")
    if ctype == "text":
        parts.append(chunk)
        return
    if isinstance(ctype, str) and ctype.startswith("data-"):
        cid = chunk.get("id")
        for idx, existing in enumerate(parts):
            if existing.get("type") == ctype and existing.get("id") == cid:
                parts[idx] = chunk
                return
        parts.append(chunk)


# ---------------------------------------------------------------- 业务助手主循环
def run_business_turn(
    runtime: BusinessRuntime,
    *,
    model: ResolvedModel,
    gateway: ModelGateway | None = None,
) -> dict[str, Any]:
    """执行一轮业务助手对话任务，返回摘要供任务终态保存。

    全程遵循：
    - 每次续写新建助手消息 ID；
    - 仅通过 ``ModelGateway`` 调用模型，遇 ``AiScopeChanged`` 立刻作废旧上下文重建；
    - 独立问题可继续回答，受阻问题进入 ``waiting_user`` 或 ``waiting_admin``；
    - 无汇总授权时自动拦截无出处数字并退回重写，两次不过改用固定说明。
    """
    gw = gateway or ModelGateway()
    task_ref = encode_id("task", runtime.task_id)
    conv_ref = encode_id("conversation", runtime.conversation_id)
    board_ref = encode_id("board", runtime.board_id)

    runtime.check_cancel()
    catalog = ai_view.load_ai_catalog(
        runtime.source_id,
        user_id=runtime.owner_id,
        include_pending_relations=False,
    )
    if not catalog.tables:
        raise Problem("AI_SCOPE_EMPTY")

    msg_id, msg_ref = runtime.create_assistant_message()
    persisted_parts: list[dict[str, Any]] = []

    def emit(chunk: dict[str, Any]) -> None:
        runtime.emit_event(msg_id, chunk)
        _merge_part(persisted_parts, chunk)

    def set_stage(stage: str) -> None:
        runtime.set_stage(stage)
        emit({"type": "data-task", "id": task_ref, "data": {"status": "running", "stage": stage}})

    trace = ProcessTrace(emit)
    emit({"type": "start", "messageId": msg_ref})
    set_stage("understanding")

    checkpoint = ctx_mod.load_checkpoint(runtime.conversation_id)
    user_messages = runtime.load_user_messages()
    questions = runtime.load_questions()
    calibers, draft_summary, draft_revision = runtime.get_calibers_and_draft_summary()

    reconciled = ctx_mod.reconcile_checkpoint(
        checkpoint,
        catalog=catalog,
        user_messages=user_messages,
        questions=questions,
        calibers=calibers,
        draft_summary=draft_summary,
        context_window=model.entry.context_window,
    )
    stored_messages = list(reconciled.stored_messages)
    consumed_seq = reconciled.consumed_seq
    step_no = (checkpoint.step_no + 1) if (checkpoint and not reconciled.invalidated) else 1
    current_epoch = catalog.ai_scope_epoch
    last_usage = ModelUsage()
    latest_refs: set[str] = set(reconciled.context_refs)
    pending_calls: list[dict[str, Any]] = []

    # 汇总用户原话中自带的日期/数字，允许在复述问题范围时出现
    allowed_user_tokens: set[str] = set()
    for um in user_messages:
        for m in re.findall(r"\d{4}-\d{2}(?:-\d{2})?", um.text):
            allowed_user_tokens.add(m)

    model_calls = 0
    trace.allow_note = lambda note: (
        not find_ungrounded_numbers(note, allowed_tokens=allowed_user_tokens)
    )
    tool_calls_total = 0
    plan_retries: dict[str, int] = {}
    invalid_plans: dict[str, dict[str, Any]] = {}
    ungrounded_retries = 0
    scope_rebuilds = 0
    result_counter = 0
    needs_layout = False
    layout_failed = False
    allow_default = True
    final_text: str | None = None
    extra_reminders: list[OutboundFragment] = []

    def _persist_checkpoint() -> None:
        ctx_mod.save_checkpoint(
            CheckpointState(
                conversation_id=runtime.conversation_id,
                task_id=runtime.task_id,
                lease_no=runtime.lease_no,
                step_no=step_no,
                model_messages=stored_messages,
                context_refs=sorted(latest_refs),
                ai_scope_epoch=current_epoch,
                pending_calls=pending_calls,
                consumed_seq=consumed_seq,
                grant_epoch=catalog.grant_epoch,
                structure_id=catalog.structure_id,
                draft_revision=draft_revision,
                context_tokens=last_usage.input_tokens
                or (checkpoint.context_tokens if checkpoint is not None else 0),
            )
        )

    def _rebuild_on_scope_change() -> None:
        nonlocal catalog, stored_messages, consumed_seq, current_epoch, step_no
        nonlocal questions, calibers, draft_summary, draft_revision, pending_calls, extra_reminders
        nonlocal needs_layout, layout_failed
        needs_layout = layout_failed = False
        runtime.clear_verified()
        invalid_plans.clear()
        plan_retries.clear()
        catalog = ai_view.load_ai_catalog(
            runtime.source_id,
            user_id=runtime.owner_id,
            include_pending_relations=False,
        )
        if not catalog.tables:
            raise Problem("AI_SCOPE_EMPTY")
        current_epoch = catalog.ai_scope_epoch
        questions = runtime.load_questions()
        calibers, draft_summary, draft_revision = runtime.get_calibers_and_draft_summary()
        fresh_users = runtime.load_user_messages()
        stale_marker = CheckpointState(
            conversation_id=runtime.conversation_id,
            task_id=runtime.task_id,
            lease_no=runtime.lease_no,
            step_no=step_no,
            model_messages=stored_messages,
            context_refs=sorted(latest_refs),
            ai_scope_epoch=current_epoch - 1,
            pending_calls=[],
            consumed_seq=consumed_seq,
            grant_epoch=catalog.grant_epoch,
            structure_id=catalog.structure_id,
            draft_revision=draft_revision,
            context_tokens=0,
        )
        rebuilt = ctx_mod.reconcile_checkpoint(
            stale_marker,
            catalog=catalog,
            user_messages=fresh_users,
            questions=questions,
            calibers=calibers,
            draft_summary=draft_summary,
            context_window=model.entry.context_window,
        )
        stored_messages = list(rebuilt.stored_messages)
        consumed_seq = rebuilt.consumed_seq
        pending_calls = []
        extra_reminders = []
        latest_refs.clear()
        latest_refs.update(rebuilt.context_refs)
        step_no += 1
        _persist_checkpoint()

    # 若恢复后存在待办已被处理完毕或已有问题，先刷一次最新问题清单
    if questions:
        emit(_stream_questions_chunk(conv_ref, questions))

    while model_calls < MAX_MODEL_CALLS_PER_TURN:
        runtime.check_cancel()

        # 读取任务执行期间新到达的用户后续消息
        latest_users = runtime.load_user_messages()
        for um in latest_users:
            if um.seq > consumed_seq:
                stored_messages.append(ctx_mod.serialize_user_turn(um.text, um.seq))
                consumed_seq = um.seq

        calibers, draft_summary, draft_revision = runtime.get_calibers_and_draft_summary()
        questions = runtime.load_questions()
        ref_ctx = ctx_mod.reconcile_checkpoint(
            CheckpointState(
                conversation_id=runtime.conversation_id,
                task_id=runtime.task_id,
                lease_no=runtime.lease_no,
                step_no=step_no,
                model_messages=stored_messages,
                context_refs=sorted(latest_refs),
                ai_scope_epoch=current_epoch,
                pending_calls=pending_calls,
                consumed_seq=consumed_seq,
                grant_epoch=catalog.grant_epoch,
                structure_id=catalog.structure_id,
                draft_revision=draft_revision,
                context_tokens=0,
            ),
            catalog=catalog,
            user_messages=latest_users,
            questions=questions,
            calibers=calibers,
            draft_summary=draft_summary,
            context_window=None,
        )
        fragments: list[OutboundFragment] = [
            CatalogFragment(include_pending_relations=False),
            *ref_ctx.fragments,
            *extra_reminders,
        ]
        extra_reminders = []

        try:
            gw_resp = trace.run(
                None,
                gw.invoke,
                task_id=runtime.task_id,
                model=model,
                source_id=runtime.source_id,
                user_id=runtime.owner_id,
                include_pending_relations=False,
                system_prompt=BUSINESS_SYSTEM_PROMPT,
                fragments=fragments,
                tools=BUSINESS_TOOLS,
                expected_ai_scope_epoch=current_epoch,
            )
        except AiScopeChanged:
            scope_rebuilds += 1
            if scope_rebuilds > MAX_SCOPE_REBUILDS:
                raise Problem(
                    "MODEL_INPUT_BLOCKED", "数据源 AI 授权范围连续变化，请稍后重试"
                ) from None
            _rebuild_on_scope_change()
            continue

        model_calls += 1
        last_usage = gw_resp.usage
        latest_refs.update(gw_resp.context_refs)
        step_no += 1

        # 分支 A：模型请求调用工具
        if gw_resp.tool_calls:
            public_text = (gw_resp.text or "").strip()
            if not trace.allow_note(public_text):
                public_text = ""
            trace.publish(public_text, persisted_parts)
            stored_messages.append(
                ctx_mod.serialize_assistant_turn(gw_resp.text, gw_resp.tool_calls)
            )
            should_pause_now = False
            for tc in gw_resp.tool_calls:
                runtime.check_cancel()
                tool_calls_total += 1
                if tool_calls_total > MAX_TOOL_CALLS_PER_TURN:
                    break
                # 模型省略修订号时，使用本次请求发出前的版本，检测等待期间的用户编辑。
                if tc.tool_name == "edit_page" and tc.args.get("expected_revision") is None:
                    tc = ToolCallSpec(
                        tc.tool_call_id,
                        tc.tool_name,
                        {**tc.args, "expected_revision": draft_revision},
                    )
                payload, pause_hint = trace.run(
                    tc.tool_name,
                    _execute_business_tool,
                    runtime=runtime,
                    catalog=catalog,
                    tc=tc,
                    conv_ref=conv_ref,
                    board_ref=board_ref,
                    emit=emit,
                    set_stage=set_stage,
                    plan_retries=plan_retries,
                    invalid_plans=invalid_plans,
                    result_counter_box=[result_counter],
                )
                if tc.tool_name == "submit_plan" and payload.get("verified"):
                    result_counter += len(payload.get("outputs") or ())
                    needs_layout = True
                if tc.tool_name == "edit_page":
                    layout_failed = not payload.get("ok")
                    allow_default = payload.get("error_code") == "VALIDATION_FAILED"
                    if not layout_failed:
                        needs_layout = False
                if pause_hint:
                    should_pause_now = True
                    pending_calls.append(
                        {"tool_call_id": tc.tool_call_id, "tool_name": tc.tool_name}
                    )
                stored_messages.append(
                    ctx_mod.serialize_tool_result(tc.tool_name, tc.tool_call_id, payload)
                )
                runtime.record_progress()

            _persist_checkpoint()
            if should_pause_now and gw_resp.text:
                # 若本步既输出了追问/待办又附带了对用户的说明文字且无可继续问题，可直接进入等待
                active_qs = [
                    q for q in runtime.load_questions() if q["status"] in ("pending", "active")
                ]
                if not active_qs:
                    if not public_text:
                        final_text = FIXED_NO_DATA_FALLBACK_TEXT
                    break
            continue

        # 分支 B：模型产出最终文字回复
        candidate_text = (gw_resp.text or "").strip()
        if catalog.model_data_level == "none":
            bad_nums = find_ungrounded_numbers(candidate_text, allowed_tokens=allowed_user_tokens)
            if bad_nums:
                ungrounded_retries += 1
                if ungrounded_retries <= MAX_UNGROUNDED_NUMBER_RETRIES:
                    extra_reminders.append(ReminderFragment("NO_UNGROUNDED_NUMBERS"))
                    continue
                candidate_text = FIXED_NO_DATA_FALLBACK_TEXT

        stored_messages.append(ctx_mod.serialize_assistant_turn(candidate_text))
        final_text = candidate_text
        _persist_checkpoint()
        break

    # 首次展示允许服务端从核验结果构造默认布局，不能覆盖已有编辑或绕过修订冲突。
    if (
        needs_layout
        and allow_default
        and not runtime.load_open_clarifications()
        and not runtime.load_open_admin_requests()
    ):
        runtime.check_cancel()
        result, _ = trace.run(
            "edit_page",
            _execute_business_tool,
            runtime=runtime,
            catalog=catalog,
            tc=ToolCallSpec(
                "default_layout",
                "edit_page",
                {"auto_layout": True, "expected_revision": draft_revision},
            ),
            conv_ref=conv_ref,
            board_ref=board_ref,
            emit=emit,
            set_stage=set_stage,
            plan_retries=plan_retries,
            invalid_plans=invalid_plans,
            result_counter_box=[result_counter],
        )
        layout_failed = not result["ok"]
        if not layout_failed:
            final_text = (
                "取数核对通过，已将结果写入画布。请在表格中查看明细及已核验的合计（如有）。"
            )
    if layout_failed:
        final_text = (
            "取数核对通过，" if needs_layout else ""
        ) + "**画布未能更新**。请保留当前草稿，检查布局和数据绑定后重试。"
    elif runtime.load_open_clarifications() and final_text == FIXED_NO_DATA_FALLBACK_TEXT:
        final_text = "请在上方确认口径后继续。"

    if (
        stored_messages
        and stored_messages[-1].get("kind") == "assistant"
        and not stored_messages[-1].get("tool_calls")
        and final_text
    ):
        stored_messages[-1] = ctx_mod.serialize_assistant_turn(final_text)
    # 输出助手文字流
    trace.publish(final_text, persisted_parts)

    # 输出实际上下文用量（缺失项为 None，不估算）
    emit(
        {
            "type": "data-usage",
            "id": conv_ref,
            "data": {
                "used_tokens": last_usage.input_tokens,
                "total_tokens": model.entry.context_window,
                "cached_tokens": last_usage.cached_tokens,
            },
        }
    )

    # 按《共用任务机制》决定终态：同时等用户和管理员时优先 waiting_user
    open_clars = runtime.load_open_clarifications()
    open_reqs = runtime.load_open_admin_requests()
    latest_qs = runtime.load_questions()
    has_waiting_user = bool(open_clars) or any(q["status"] == "waiting_user" for q in latest_qs)
    has_waiting_admin = bool(open_reqs) or any(q["status"] == "waiting_admin" for q in latest_qs)

    _persist_checkpoint()

    if has_waiting_user:
        emit(
            {
                "type": "data-task",
                "id": task_ref,
                "data": {"status": "waiting_user", "stage": "clarifying"},
            }
        )
        runtime.finalize_assistant_message(msg_id, status="complete", parts=persisted_parts)
        emit({"type": "finish"})
        runtime.park("waiting_user", stage="clarifying")
        return {"status": "waiting_user", "message_id": msg_ref}

    if has_waiting_admin:
        emit({"type": "data-task", "id": task_ref, "data": {"status": "waiting_admin"}})
        runtime.finalize_assistant_message(msg_id, status="complete", parts=persisted_parts)
        emit({"type": "finish"})
        runtime.park("waiting_admin", stage=None)
        return {"status": "waiting_admin", "message_id": msg_ref}

    emit({"type": "data-task", "id": task_ref, "data": {"status": "finished"}})
    runtime.finalize_assistant_message(msg_id, status="complete", parts=persisted_parts)
    emit({"type": "finish"})
    return {"status": "finished", "message_id": msg_ref}


def _execute_business_tool(
    *,
    runtime: BusinessRuntime,
    catalog: AiCatalog,
    tc: ToolCallSpec,
    conv_ref: str,
    board_ref: str,
    emit: Any,
    set_stage: Any,
    plan_retries: dict[str, int],
    invalid_plans: dict[str, dict[str, Any]],
    result_counter_box: list[int],
) -> tuple[dict[str, Any], bool]:
    """执行单个已登记的业务助手工具，返回 ``(结构化工具返回, 是否产生等待项)``。"""
    name = tc.tool_name
    args = tc.args if isinstance(tc.args, dict) else {}

    if name == "search_catalog":
        set_stage("searching")
        return _handle_search_catalog(catalog, args), False

    if name == "describe_tables":
        set_stage("searching")
        return _handle_describe_tables(catalog, args), False

    if name == "resolve_value":
        set_stage("searching")
        tid = str(args.get("table_id") or "")
        fid = str(args.get("field_id") or "")
        kw = str(args.get("keyword") or "")
        ai_table_ids = {t.id for t in catalog.tables}
        ai_field_ids = {f.id for t in catalog.tables for f in t.fields}
        if tid not in ai_table_ids or fid not in ai_field_ids:
            return {"status": "not_found"}, False
        match_kind, vals = runtime.resolve_value(table_id=tid, field_id=fid, keyword=kw)
        if match_kind == "none":
            return {"status": "no_match"}, False
        if match_kind == "exact":
            return {"status": "matched", "exact": True}, False
        # 命中多个值：直接生成追问交用户点选，候选值不经过模型
        clar = runtime.open_clarification(
            tool_call_id=tc.tool_call_id,
            kind="binding",
            prompt="找到多个相近的取值，请选择你要查询的一项：",
            question_ids=[str(x) for x in (args.get("question_ids") or ())],
            options=[
                {"id": f"op_val_{idx + 1}", "label": v, "lines": []}
                for idx, v in enumerate(vals[:20])
            ],
            free_text=True,
        )
        emit(
            {
                "type": "data-clarification",
                "id": clar["id"],
                "data": {
                    "kind": clar["kind"],
                    "prompt": clar["prompt"],
                    "options": clar["options"],
                    "free_text": clar["free_text"],
                    "status": clar["status"],
                    "question_ids": clar["question_ids"],
                },
            }
        )
        return {"status": "ambiguous_ask_user", "clarification_id": clar["id"]}, True

    if name == "update_questions":
        set_stage("understanding")
        raw_items = args.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            return {"error_code": "VALIDATION_FAILED"}, False
        saved = runtime.save_questions(raw_items)
        emit(_stream_questions_chunk(conv_ref, saved))
        return {"questions": saved}, False

    if name == "ask_user":
        set_stage("clarifying")
        kind = str(args.get("kind") or "choice")
        if kind not in ("choice", "binding", "missing_input"):
            return {"error_code": "VALIDATION_FAILED"}, False
        prompt = str(args.get("prompt") or "").strip()
        qids = [str(x) for x in (args.get("question_ids") or ()) if x]
        raw_options = list(args.get("options") or ())
        shared = args.get("shared_analysis")
        if shared is not None:
            if not isinstance(shared, dict) or not all(
                isinstance(opt, dict) and opt.get("caliber_id") for opt in raw_options
            ):
                return {"error_code": "VALIDATION_FAILED", "path": "options.caliber_id"}, False
            raw_options = [
                {**opt, "caliber_spec": {"analysis": shared, "caliber_id": opt["caliber_id"]}}
                for opt in raw_options
            ]
        free_text = bool(args.get("free_text", True))
        if not prompt:
            return {"error_code": "VALIDATION_FAILED"}, False
        clar = runtime.open_clarification(
            tool_call_id=tc.tool_call_id,
            kind=kind,
            prompt=prompt,
            question_ids=qids,
            options=raw_options,
            free_text=free_text,
        )
        updated_qs = runtime.load_questions()
        emit(_stream_questions_chunk(conv_ref, updated_qs))
        emit(
            {
                "type": "data-clarification",
                "id": clar["id"],
                "data": {
                    "kind": clar["kind"],
                    "prompt": clar["prompt"],
                    "options": clar["options"],
                    "free_text": clar["free_text"],
                    "status": clar["status"],
                    "question_ids": clar["question_ids"],
                },
            }
        )
        continuable = [q["id"] for q in updated_qs if q["status"] in ("pending", "active")]
        return {
            "clarification_id": clar["id"],
            "status": "waiting_user",
            "affected_question_ids": clar["question_ids"],
            "continuable_question_ids": continuable,
        }, True

    if name == "request_relation":
        set_stage("clarifying")
        kind = str(args.get("kind") or "relation")
        qids = [str(x) for x in (args.get("question_ids") or ()) if x]
        reason = str(args.get("reason") or "").strip() or "缺少已确认的数据关系"
        ai_table_ids = {t.id for t in catalog.tables}
        from_tid = args.get("from_table_id")
        to_tid = args.get("to_table_id")
        tid = args.get("table_id")
        if kind == "relation":
            if from_tid not in ai_table_ids or to_tid not in ai_table_ids:
                return {"error_code": "NOT_FOUND"}, False
        elif kind in ("business_key", "structure"):
            if tid not in ai_table_ids:
                return {"error_code": "NOT_FOUND"}, False
        else:
            return {"error_code": "VALIDATION_FAILED"}, False

        req = runtime.create_admin_request(
            kind=kind,
            question_ids=qids,
            reason=reason,
            from_table_id=str(from_tid) if from_tid else None,
            to_table_id=str(to_tid) if to_tid else None,
            table_id=str(tid) if tid else None,
        )
        updated_qs = runtime.load_questions()
        emit(_stream_questions_chunk(conv_ref, updated_qs))
        emit(
            {
                "type": "data-admin-request",
                "id": req["id"],
                "data": {
                    "kind": req["kind"],
                    "ticket_no": req["ticket_no"],
                    "message": req["message"],
                    "handled_by": "owner" if runtime.source_scope == "personal" else "admin",
                    "status": req["status"],
                    "question_ids": req["question_ids"],
                },
            }
        )
        continuable = [q["id"] for q in updated_qs if q["status"] in ("pending", "active")]
        return {
            "request_id": req["id"],
            "ticket_no": req["ticket_no"],
            "status": "waiting_admin",
            "continuable_question_ids": continuable,
        }, True

    if name == "submit_plan":
        set_stage("validating")
        analysis_raw = args.get("analysis")
        plan_id = args.get("plan_id")
        if not isinstance(plan_id, str) or not re.fullmatch(_PLAN_ID_PATTERN, plan_id):
            plan_id = ""
        questions = args.get("question_ids", [])
        qids = (
            [x for x in questions if isinstance(x, str) and x]
            if isinstance(questions, list)
            else []
        )
        params = args.get("params", {})
        # 同一轮只缓存无效定义，不缓存查询结果或临时故障。
        signature = json.dumps(args, sort_keys=True, ensure_ascii=False)
        if plan_retries.get(plan_id, 0) >= MAX_PLAN_RETRIES:
            return {"verified": False, "error_code": "PLAN_RETRY_LIMIT", "retryable": False}, False
        if signature in invalid_plans:
            return {
                **invalid_plans[signature],
                "duplicate": True,
                "action": "CORRECT_BEFORE_RETRY",
            }, False
        bad_arg = next(
            (
                key
                for key, valid in (
                    ("plan_id", bool(plan_id)),
                    ("analysis", isinstance(analysis_raw, dict)),
                    ("params", isinstance(params, dict)),
                    ("question_ids", questions == qids),
                )
                if not valid
            ),
            None,
        )
        if bad_arg:
            res = PlanSubmissionResult(
                False,
                plan_id,
                error_code="PLAN_INVALID",
                diagnostics=({"stage": "arguments", "path": bad_arg, "rule": "INVALID_ARGUMENT"},),
            )
        else:
            set_stage("executing")
            res = runtime.submit_plan(
                analysis_raw=analysis_raw,
                plan_id=plan_id,
                question_ids=qids,
                params=params,
                catalog=catalog,
            )
        if not res.ok:
            if res.execution_id and res.verification_status:
                emit(
                    {
                        "type": "data-verification",
                        "id": res.execution_id,
                        "data": {"plan_id": plan_id, "status": res.verification_status},
                    }
                )
            retries = plan_retries.get(plan_id, 0) + 1
            plan_retries[plan_id] = retries
            if retries >= MAX_PLAN_RETRIES and qids:
                updated_qs = runtime.mark_questions_status(
                    qids, status="terminated", reason=res.error_code or "PLAN_INVALID"
                )
                emit(_stream_questions_chunk(conv_ref, updated_qs))
            # 绝不向模型暴露原始数据库报错或未开放字段名，只给规则/错误代码
            failure: dict[str, Any] = {
                "verified": False,
                "plan_id": plan_id,
                "error_code": res.error_code or "PLAN_INVALID",
                **({"execution_id": res.execution_id} if res.execution_id else {}),
            }
            if res.diagnostics:
                failure.update(
                    diagnostics=list(res.diagnostics), retryable=retries < MAX_PLAN_RETRIES
                )
            if failure["error_code"] == "PLAN_INVALID":
                invalid_plans[signature] = failure
            return failure, False

        set_stage("verifying")
        assert res.execution_id is not None
        emit(
            {
                "type": "data-verification",
                "id": res.execution_id,
                "data": {"plan_id": plan_id, "status": "passed"},
            }
        )
        output_labels = {c["id"]: c.get("label") for c in res.columns}
        for out_item in res.primary_outputs:
            result_counter_box[0] += 1
            emit(
                {
                    "type": "data-result",
                    "id": f"rs_{result_counter_box[0]}",
                    "data": {
                        "execution_id": res.execution_id,
                        "output_id": out_item["output_id"],
                        "label": output_labels.get(out_item["output_id"]),
                        "rows": out_item["rows"],
                    },
                }
            )
        if not qids:
            # 兼容只在分析定义里列出问题编号的调用。
            target = next((p for p in analysis_raw["plans"] if p.get("id") == plan_id), {})
            qids = target.get("question_ids", [])
        if qids:
            updated_qs = runtime.mark_questions_status(
                qids, status="active", reason="AWAITING_LAYOUT", plan_id=plan_id
            )
            emit(_stream_questions_chunk(conv_ref, updated_qs))

        sanitized = sanitize_query_result_for_model(
            catalog,
            execution_id=res.execution_id,
            plan_id=plan_id,
            plan_mode=res.plan_mode,
            columns=res.columns,
            rows_data=res.rows,
            totals=res.totals,
            referenced_field_ids=res.referenced_field_ids,
            grouped_by_business_key=res.grouped_by_business_key,
            group_row_counts=res.group_row_counts,
            total_row_count=res.total_row_count,
        )
        return {**sanitized, "displayed": False, "next": "edit_page"}, False

    if name == "edit_page":
        set_stage("composing")
        exp_rev = args.get("expected_revision")
        if exp_rev is not None and (type(exp_rev) is not int or exp_rev < 1):
            return {
                "ok": False,
                "error_code": "VALIDATION_FAILED",
                "rule": "INVALID_REVISION",
                "path": "expected_revision",
            }, False
        auto = args.get("auto_layout") is True
        if auto and any(args.get(k) is not None for k in ("page", "interaction", "analysis")):
            return {
                "ok": False,
                "error_code": "VALIDATION_FAILED",
                "rule": "OMIT_DEFINITIONS_FOR_AUTO_LAYOUT",
            }, False
        if not auto and not any(
            isinstance(args.get(k), dict) for k in ("page", "interaction", "analysis")
        ):
            return {
                "ok": False,
                "error_code": "VALIDATION_FAILED",
                "rule": "PROVIDE_PAGE_OR_AUTO_LAYOUT",
            }, False
        edit_res = runtime.edit_page(
            expected_revision=int(exp_rev) if isinstance(exp_rev, int) else None,
            analysis_raw=args.get("analysis") if isinstance(args.get("analysis"), dict) else None,
            page_raw=args.get("page") if isinstance(args.get("page"), dict) else None,
            interaction_raw=(
                args.get("interaction") if isinstance(args.get("interaction"), dict) else None
            ),
        )
        if not edit_res.ok:
            return {
                "ok": False,
                "error_code": edit_res.error_code or "VALIDATION_FAILED",
                "rule": edit_res.rule,
                "path": edit_res.path,
                "hint": "空白草稿使用 auto_layout=true；已有草稿检查版本与组件绑定，禁止重复取数。",
            }, False
        ready = [
            q["id"]
            for q in runtime.load_questions()
            if q.get("reason") == "AWAITING_LAYOUT"
            and q.get("plan_ids")
            and set(q["plan_ids"]) <= set(edit_res.bound_plans)
        ]
        if ready:
            emit(
                _stream_questions_chunk(
                    conv_ref, runtime.mark_questions_status(ready, status="answered")
                )
            )
        emit(
            {
                "type": "data-draft",
                "id": board_ref,
                "data": {
                    "revision": edit_res.revision,
                    "widget_ids": list(edit_res.widget_ids),
                },
            }
        )
        return {
            "ok": True,
            "revision": edit_res.revision,
            "widget_ids": list(edit_res.widget_ids),
        }, False

    return {"error_code": "MODEL_INPUT_BLOCKED"}, False
