"""全系统唯一模型出口。

本模块是全仓唯一允许导入 ``pydantic_ai`` 与 ``httpx2`` 的模块，负责：
1. 强制出口白名单过滤：每次模型调用前实时加载 ``catalog.ai_view`` 与未授权词表，按编号现取
   名称和注释，并对所有平台组装内容（系统提示、目录、引用上下文、历史助手消息、工具返回）
   做第二道词表拦截；仅保留用户原话不遮盖，检出未授权词或无法读取授权状态时立即拦截并抛
   ``Problem("MODEL_INPUT_BLOCKED")``；
2. 授权收紧感知：发送前与返回后均核对 ``ai_scope_epoch``，若在等待期间收紧则丢弃回答并抛
   ``AiScopeChanged`` 触发上下文重建；
3. 汇总外发控制：默认 ``model_data_level == "none"`` 绝不外发数值；仅在 ``aggregates`` 且
   分组非业务标识、全部涉及字段 ``ai_visible``、组行数 ``>= 3`` 时发送分组汇总；明细永不外发；
4. 审计记录：每次模型调用（含拦截与能力检测）均写入 ``model_call``，缺失用量存 ``None`` 不伪造；
5. 模型探测与能力检测：通过同一出口执行远端模型拉取与对话/工具/结构化三项检测，支持注入
   无外网测试后端供单测与评测核查全部输入。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from uuid import UUID

import httpx2
from pydantic import BaseModel
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import ToolDefinition

from tao.aiconfig import service as aiconfig_service
from tao.aiconfig.models import ModelEntry
from tao.aiconfig.service import ProviderConfig, RemoteModelSpec
from tao.aiconfig.validation import validate_provider_url
from tao.audit import service as audit
from tao.catalog import ai_view
from tao.catalog.ai_view import AiCatalog
from tao.common.db import rows
from tao.common.errors import Problem

log = logging.getLogger("tao.agent.outbound")

#: 单次模型请求超时（秒），见《共用任务机制 · 上限》
MODEL_REQUEST_TIMEOUT_S = 60.0
#: 汇总外发允许的最小组行数，少于 3 行的组视为明细不发
MIN_AGGREGATE_GROUP_ROWS = 3

#: 登记过的业务助手工具名
BUSINESS_TOOL_NAMES = frozenset(
    {
        "search_catalog",
        "describe_tables",
        "resolve_value",
        "update_questions",
        "ask_user",
        "request_relation",
        "submit_plan",
        "edit_page",
    }
)
#: 登记过的数据源助手工具名（不含任何确认或改开放范围的工具）
SOURCE_HELPER_TOOL_NAMES = frozenset(
    {
        "inspect_structure",
        "explain_field",
        "propose_relations",
        "probe_relation",
        "draft_correction",
    }
)
#: 全部允许经由唯一出口发给模型的已登记工具名
REGISTERED_TOOL_NAMES = BUSINESS_TOOL_NAMES | SOURCE_HELPER_TOOL_NAMES

#: 固定静态提醒文案（写在代码里，绝不含来源信息）
STATIC_REMINDERS: dict[str, str] = {
    "NO_UNGROUNDED_NUMBERS": (
        "系统检查提醒：你没有看到查询结果数值。请删除回复中的具体金额和数量，"
        "仅作文字说明并引导用户查看页面与结果卡片。"
    ),
    "INVALID_FORMAT": "系统检查提醒：上一次输出的格式不符合工具或结构要求，请严格按约定重新输出。",
    "PLAN_RETRY": "系统检查提醒：查询计划未通过规则校验，请根据返回的规则代码修正计划后重试。",
}

_REF_ID_RE = re.compile(r"\b(?:tb|fd|rl)_[0-9A-Z]{26}\b")


class AiScopeChanged(Exception):
    """模型调用前或等待返回期间数据源 ``ai_scope_epoch`` 发生变化，调用方须作废旧上下文并重建。"""

    def __init__(self, *, old_epoch: int, new_epoch: int) -> None:
        self.old_epoch = old_epoch
        self.new_epoch = new_epoch
        super().__init__(f"AI 授权版本已由 {old_epoch} 变更为 {new_epoch}")


# ---------------------------------------------------------------- 登记过的输入片段与工具定义
@dataclass(frozen=True, slots=True)
class ToolSpec:
    """工具元数据描述，供业务助手与数据源助手声明工具，避免助手模块直接依赖 ``pydantic_ai``。"""

    name: str
    description: str
    parameters_json_schema: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolCallSpec:
    """一次工具调用记录。"""

    tool_call_id: str
    tool_name: str
    args: dict[str, Any]


@dataclass(frozen=True, slots=True)
class UserUtteranceFragment:
    """用户自己输入的原话。发送前不按未授权词表遮盖，也不改写。"""

    text: str


@dataclass(frozen=True, slots=True)
class CatalogFragment:
    """按发送时刻最新 ``AiCatalog`` 现渲染的白名单目录片段。"""

    include_pending_relations: bool = False


@dataclass(frozen=True, slots=True)
class RefContextFragment:
    """仅保存编号的上下文摘要片段，发送时刻按当前授权现取名称，未授权项自动丢弃。"""

    questions: tuple[dict[str, Any], ...] = ()
    calibers: tuple[dict[str, Any], ...] = ()
    draft_summary: dict[str, Any] | None = None
    table_ids: tuple[str, ...] = ()
    field_ids: tuple[str, ...] = ()
    relation_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AssistantTurnFragment:
    """当前授权版本内的历史助手回复或工具调用。"""

    text: str | None = None
    tool_calls: tuple[ToolCallSpec, ...] = ()


@dataclass(frozen=True, slots=True)
class ToolResultFragment:
    """已登记工具的结构化返回结果，禁止传递自由文本。"""

    tool_name: str
    tool_call_id: str
    payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ReminderFragment:
    """代码内置的静态提醒片段，``code`` 必须在 ``STATIC_REMINDERS`` 登记。"""

    code: str


OutboundFragment = (
    UserUtteranceFragment
    | CatalogFragment
    | RefContextFragment
    | AssistantTurnFragment
    | ToolResultFragment
    | ReminderFragment
)


@dataclass(frozen=True, slots=True)
class OutboundMessage:
    """经出口拼装完成、即将送入底层模型通道的一条消息。"""

    role: Literal["system", "user", "assistant", "tool"]
    text: str | None = None
    tool_calls: tuple[ToolCallSpec, ...] = ()
    tool_call_id: str | None = None
    tool_name: str | None = None
    tool_payload: dict[str, Any] | None = None
    is_user_verbatim: bool = False


@dataclass(frozen=True, slots=True)
class OutboundRequest:
    """实际发送给模型后端的完整请求快照，便于测试后端逐字段检查。"""

    provider: ProviderConfig
    model_name: str
    effort: str
    purpose: Literal["turn", "capability_check"]
    system_prompt: str
    messages: tuple[OutboundMessage, ...]
    tools: tuple[ToolSpec, ...] = ()
    structured_schema: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ModelUsage:
    """供应商返回的实际 token 用量；未返回的项保持 ``None``，绝不估算。"""

    input_tokens: int | None = None
    cached_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class OutboundResponse:
    """底层模型后端返回的结构化结果。"""

    text: str | None = None
    tool_calls: tuple[ToolCallSpec, ...] = ()
    usage: ModelUsage = field(default_factory=ModelUsage)
    structured_output: dict[str, Any] | None = None
    public_notes: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class GatewayResponse:
    """唯一模型出口校验通过并返回给助手内核的结果。"""

    text: str | None
    tool_calls: tuple[ToolCallSpec, ...]
    usage: ModelUsage
    ai_scope_epoch: int
    context_refs: tuple[str, ...]
    call_id: UUID
    public_notes: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class CapabilityCheckResult:
    """模型三项能力检测结果。"""

    chat: Literal["passed", "failed"]
    tools: Literal["passed", "failed"]
    structured: Literal["passed", "failed"]
    latency_ms: int
    error_code: str | None


class ModelBackend(Protocol):
    """底层模型传输协议，支持真实 ``pydantic_ai`` 后端与无外网测试后端替换。"""

    def invoke(self, request: OutboundRequest) -> OutboundResponse:
        """同步执行一次模型请求。"""

    def fetch_models(self, provider: ProviderConfig) -> list[RemoteModelSpec]:
        """从远端供应商获取可用模型清单。"""


# ---------------------------------------------------------------- 测试后端注入（线程与上下文隔离）
_ctx_backend: ContextVar[ModelBackend | None] = ContextVar("tao_outbound_backend", default=None)
_global_backend_lock = threading.Lock()
_global_backend: ModelBackend | None = None


def current_backend() -> ModelBackend | None:
    """获取当前上下文或全局登记的测试模型后端；未设置时返回 ``None`` 走真实供应商。"""
    local = _ctx_backend.get()
    if local is not None:
        return local
    with _global_backend_lock:
        return _global_backend


@contextmanager
def use_test_backend(
    backend: ModelBackend, *, global_scope: bool = False
) -> Iterator[ModelBackend]:
    """在当前上下文（或跨线程 Worker 测试时全局）注入无外网测试后端。"""
    global _global_backend
    if global_scope:
        with _global_backend_lock:
            prev = _global_backend
            _global_backend = backend
        try:
            yield backend
        finally:
            with _global_backend_lock:
                _global_backend = prev
    else:
        token = _ctx_backend.set(backend)
        try:
            yield backend
        finally:
            _ctx_backend.reset(token)


class ScriptedTestBackend:
    """无外网固定应答测试后端，记录每次通过唯一出口发出的完整请求。

    可同时驱动 ``turn`` 对话、``capability_check`` 三项检测与 ``fetch_models`` 拉取。
    """

    def __init__(
        self,
        *,
        turn_responses: Sequence[
            OutboundResponse | Callable[[OutboundRequest], OutboundResponse]
        ] = (),
        remote_models: Sequence[RemoteModelSpec] = (),
        check_behavior: dict[
            str, Literal["passed", "failed"] | Callable[[OutboundRequest], OutboundResponse]
        ]
        | None = None,
    ) -> None:
        self._turn_queue: list[OutboundResponse | Callable[[OutboundRequest], OutboundResponse]] = (
            list(turn_responses)
        )
        self._remote_models: list[RemoteModelSpec] = list(remote_models)
        self._check_behavior = dict(check_behavior or {})
        self.recorded_requests: list[OutboundRequest] = []
        self._lock = threading.Lock()

    def push_turn_response(
        self, item: OutboundResponse | Callable[[OutboundRequest], OutboundResponse]
    ) -> None:
        """追加一条待消耗的对话模型响应。"""
        with self._lock:
            self._turn_queue.append(item)

    def fetch_models(self, provider: ProviderConfig) -> list[RemoteModelSpec]:
        return list(self._remote_models)

    def invoke(self, request: OutboundRequest) -> OutboundResponse:
        with self._lock:
            self.recorded_requests.append(request)
            if request.purpose == "capability_check":
                return self._handle_capability_check(request)
            if not self._turn_queue:
                return OutboundResponse(
                    text="没有找到可用的数据",
                    usage=ModelUsage(input_tokens=120, cached_tokens=20, output_tokens=18),
                )
            nxt = self._turn_queue.pop(0)
        if callable(nxt):
            return nxt(request)
        return nxt

    def _handle_capability_check(self, request: OutboundRequest) -> OutboundResponse:
        if request.structured_schema is not None:
            mode = self._check_behavior.get("structured", "passed")
            if callable(mode):
                return mode(request)
            if mode == "passed":
                return OutboundResponse(
                    text='{"ok": true, "code": "ping"}',
                    structured_output={"ok": True, "code": "ping"},
                    usage=ModelUsage(input_tokens=24, cached_tokens=None, output_tokens=10),
                )
            return OutboundResponse(
                text="not valid json",
                usage=ModelUsage(input_tokens=24, cached_tokens=None, output_tokens=6),
            )
        if request.tools:
            mode = self._check_behavior.get("tools", "passed")
            if callable(mode):
                return mode(request)
            if mode == "passed":
                return OutboundResponse(
                    text=None,
                    tool_calls=(
                        ToolCallSpec(
                            tool_call_id="tc_probe_1",
                            tool_name=request.tools[0].name,
                            args={"value": "ping"},
                        ),
                    ),
                    usage=ModelUsage(input_tokens=30, cached_tokens=None, output_tokens=12),
                )
            return OutboundResponse(
                text="cannot call tools",
                usage=ModelUsage(input_tokens=30, cached_tokens=None, output_tokens=5),
            )
        mode = self._check_behavior.get("chat", "passed")
        if callable(mode):
            return mode(request)
        if mode == "passed":
            return OutboundResponse(
                text="pong",
                usage=ModelUsage(input_tokens=12, cached_tokens=None, output_tokens=4),
            )
        raise Problem("MODEL_UNAVAILABLE", "模型对话检测失败")


# ---------------------------------------------------------------- 汇总外发过滤
def sanitize_query_result_for_model(
    catalog: AiCatalog,
    *,
    execution_id: str,
    plan_id: str,
    plan_mode: str,
    columns: Sequence[dict[str, Any]],
    rows_data: Sequence[Sequence[Any]],
    totals: Sequence[Any] | None,
    referenced_field_ids: Sequence[str],
    grouped_by_business_key: bool = False,
    group_row_counts: Sequence[int] | None = None,
    total_row_count: int | None = None,
) -> dict[str, Any]:
    """按来源 ``model_data_level`` 与白名单规则构造允许返回给模型的查询工具结果。

    规则（见《04 模型与助手 · 模型能看到什么》）：
    - 默认 ``model_data_level == "none"``：只返回通过与否与是否为空，绝不发送任何数值；
    - ``model_data_level == "aggregates"``：仅当计划为 ``aggregate``、所有涉及字段均在
      ``ai_visible`` 白名单内、且未按业务标识分组时发送汇总，并自动丢弃少于 3 行的分组；
    - 原始记录与明细在任何情况下都绝不外发。
    """
    ai_field_ids = {f.id for t in catalog.tables for f in t.fields}
    safe_outputs = [
        {
            "id": str(c["id"]),
            "label": str(c.get("label") or c["id"]),
            "type": str(c.get("type") or "text"),
        }
        for c in columns
    ]
    base: dict[str, Any] = {
        "verified": True,
        "empty": len(rows_data) == 0,
        "execution_id": execution_id,
        "plan_id": plan_id,
        "outputs": safe_outputs,
    }

    if catalog.model_data_level != "aggregates":
        return {
            **base,
            "data_disclosed": False,
            "notice": "已核验，尚未写入画布，你没有看到数值。回复中请勿写出具体金额或数量，仅引用结果编号。",
        }

    if plan_mode != "aggregate":
        return {
            **base,
            "data_disclosed": False,
            "notice": "原始记录与明细不向模型外发，取数通过后仍须写入画布。",
        }

    if grouped_by_business_key:
        return {
            **base,
            "data_disclosed": False,
            "notice": "按业务标识分组的结果视为明细，不向模型外发，取数通过后仍须写入画布。",
        }

    if any(fid not in ai_field_ids for fid in referenced_field_ids):
        return {
            **base,
            "data_disclosed": False,
            "notice": "计划涉及未授权给 AI 的字段，数值不向模型外发，取数通过后仍须写入画布。",
        }

    disclosed_groups: list[list[Any]] = []
    suppressed = False
    if group_row_counts is not None:
        for row_vals, cnt in zip(rows_data, group_row_counts, strict=False):
            if cnt >= MIN_AGGREGATE_GROUP_ROWS:
                disclosed_groups.append(list(row_vals))
            else:
                suppressed = True
    elif rows_data:
        # 无法核实各组行数时保守按明细扣下，防止少于 3 行的组被外发
        suppressed = True

    effective_total_rows = (
        total_row_count
        if total_row_count is not None
        else (sum(group_row_counts) if group_row_counts is not None else None)
    )
    disclosed_totals: list[Any] | None = None
    if (
        totals is not None
        and effective_total_rows is not None
        and effective_total_rows >= MIN_AGGREGATE_GROUP_ROWS
    ):
        disclosed_totals = list(totals)

    result: dict[str, Any] = {
        **base,
        "data_disclosed": True,
        "groups": disclosed_groups,
        "totals": disclosed_totals,
    }
    if suppressed:
        result["small_groups_omitted"] = True
    return result


# ---------------------------------------------------------------- 片段渲染与第二道白名单核查
def _authorized_vocabulary(catalog: AiCatalog) -> set[str]:
    terms: set[str] = set()
    for t in catalog.tables:
        if t.name:
            terms.add(t.name)
        if t.physical_name:
            terms.add(t.physical_name)
        for f in t.fields:
            if f.name:
                terms.add(f.name)
            if f.physical_name:
                terms.add(f.physical_name)
    return terms


def _render_catalog_payload(catalog: AiCatalog) -> tuple[str, set[str]]:
    """按发送时刻的最新 ``AiCatalog`` 渲染白名单目录 JSON（不含来源名、主机、文件名或隐藏数量）。"""
    refs: set[str] = set()
    tables_payload: list[dict[str, Any]] = []
    for t in catalog.tables:
        refs.add(t.id)
        fields_payload: list[dict[str, Any]] = []
        for f in t.fields:
            refs.add(f.id)
            f_item: dict[str, Any] = {
                "id": f.id,
                "name": f.name,
                "physical_name": f.physical_name,
                "type": f.data_type,
            }
            if f.comment:
                f_item["comment"] = f.comment
            if f.time_basis:
                f_item["time_basis"] = f.time_basis
            if f.unit_code:
                f_item["unit_code"] = f.unit_code
            if f.unit_exponent is not None:
                f_item["unit_exponent"] = f.unit_exponent
            fields_payload.append(f_item)
        t_item: dict[str, Any] = {
            "id": t.id,
            "name": t.name,
            "fields": fields_payload,
        }
        if t.physical_name:
            t_item["physical_name"] = t.physical_name
        if t.row_meaning:
            t_item["row_meaning"] = t.row_meaning
        if t.comment:
            t_item["comment"] = t.comment
        tables_payload.append(t_item)

    rels_payload: list[dict[str, Any]] = []
    for r in catalog.relations:
        refs.add(r.id)
        pairs_payload: list[dict[str, Any]] = []
        for p in r.pairs:
            refs.add(p.from_field)
            refs.add(p.to_field)
            pair_dict: dict[str, Any] = {
                "from_field": p.from_field,
                "to_field": p.to_field,
            }
            if p.from_name:
                pair_dict["from_name"] = p.from_name
            if p.to_name:
                pair_dict["to_name"] = p.to_name
            pairs_payload.append(pair_dict)
        rels_payload.append(
            {
                "id": r.id,
                "from_table": r.from_table,
                "to_table": r.to_table,
                "cardinality": r.cardinality,
                "status": r.status,
                "pairs": pairs_payload,
            }
        )

    doc = {
        "kind": catalog.kind,
        "model_data_level": catalog.model_data_level,
        "tables": tables_payload,
        "relations": rels_payload,
    }
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")), refs


def _extract_refs_from_obj(obj: Any, out: set[str]) -> None:
    if isinstance(obj, str):
        for match in _REF_ID_RE.findall(obj):
            out.add(match)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _extract_refs_from_obj(k, out)
            _extract_refs_from_obj(v, out)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _extract_refs_from_obj(item, out)


def _render_ref_context(
    fragment: RefContextFragment,
    catalog: AiCatalog,
    *,
    user_utterances: Sequence[str] = (),
) -> tuple[str, list[str], set[str]]:
    """按当前授权快照把仅存编号的上下文解析为名称，已收回授权的编号直接丢弃。

    Returns:
        ``(完整渲染 JSON, 须接受第二道白名单扫描的平台文本列表, 引用的目录编号集合)``。
        问题清单中与用户原话一致的 ``text`` 片段视同用户原话，不作词表误伤拦截；
        其余平台字段（表、字段、关系、口径、草稿、问题条件与状态）全部进入第二道扫描。
    """
    table_map = {t.id: t for t in catalog.tables}
    field_map = {f.id: (t.id, f) for t in catalog.tables for f in t.fields}
    rel_map = {r.id: r for r in catalog.relations}
    valid_ids = set(table_map) | set(field_map) | set(rel_map)

    refs: set[str] = set()
    resolved_tables = []
    for tid in fragment.table_ids:
        t = table_map.get(tid)
        if t is not None:
            refs.add(tid)
            resolved_tables.append({"id": t.id, "name": t.name})

    resolved_fields = []
    for fid in fragment.field_ids:
        hit = field_map.get(fid)
        if hit is not None:
            tid, f = hit
            refs.add(tid)
            refs.add(fid)
            resolved_fields.append({"id": f.id, "table_id": tid, "name": f.name})

    resolved_relations = []
    for rid in fragment.relation_ids:
        r = rel_map.get(rid)
        if r is not None:
            refs.add(rid)
            resolved_relations.append(
                {"id": r.id, "from_table": r.from_table, "to_table": r.to_table, "status": r.status}
            )

    authorized_calibers = []
    for cal in fragment.calibers:
        cal_refs: set[str] = set()
        _extract_refs_from_obj(cal, cal_refs)
        if cal_refs <= valid_ids:
            refs.update(cal_refs)
            authorized_calibers.append(cal)

    authorized_draft: dict[str, Any] | None = None
    if fragment.draft_summary is not None:
        draft_refs: set[str] = set()
        _extract_refs_from_obj(fragment.draft_summary, draft_refs)
        if draft_refs <= valid_ids:
            refs.update(draft_refs)
            authorized_draft = fragment.draft_summary
        else:
            # 过滤草稿中未引用已收回对象的计划与组件
            plans = []
            for p in fragment.draft_summary.get("plans") or ():
                p_refs: set[str] = set()
                _extract_refs_from_obj(p, p_refs)
                if p_refs <= valid_ids:
                    refs.update(p_refs)
                    plans.append(p)
            valid_plan_ids = {p.get("id") for p in plans if isinstance(p, dict)}
            widgets = [
                w
                for w in (fragment.draft_summary.get("widgets") or ())
                if not isinstance(w, dict)
                or w.get("plan_id") is None
                or w.get("plan_id") in valid_plan_ids
            ]
            authorized_draft = {
                "revision": fragment.draft_summary.get("revision"),
                "plans": plans,
                "widgets": widgets,
            }

    scan_pieces: list[str] = [
        json.dumps(
            {
                "calibers": authorized_calibers,
                "draft": authorized_draft,
                "tables": resolved_tables,
                "fields": resolved_fields,
                "relations": resolved_relations,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    ]
    for q in fragment.questions:
        if not isinstance(q, dict):
            continue
        q_meta = {k: v for k, v in q.items() if k != "text"}
        scan_pieces.append(json.dumps(q_meta, ensure_ascii=False, separators=(",", ":")))
        q_text = str(q.get("text") or "")
        # 仅当问题文本是用户原话的原文子串时视同用户原话；否则作为平台内容严格扫描
        if q_text and not any(q_text in u for u in user_utterances):
            scan_pieces.append(q_text)

    payload = {
        "questions": list(fragment.questions),
        "calibers": authorized_calibers,
        "draft": authorized_draft,
        "tables": resolved_tables,
        "fields": resolved_fields,
        "relations": resolved_relations,
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")), scan_pieces, refs


def _block_input(
    *,
    task_id: UUID,
    model_id: UUID,
    source_id: UUID,
    ai_scope_epoch: int | None,
    context_refs: Sequence[str],
    reason: str,
) -> None:
    """拦截未通过白名单检查的请求：写 ``model_call`` 与审计，绝不外发且绝不泄露未授权词。"""
    try:
        aiconfig_service.record_model_call(
            task_id=task_id,
            model_id=model_id,
            purpose="turn",
            status="blocked",
            error_code="MODEL_INPUT_BLOCKED",
            context_refs=context_refs,
            ai_scope_epoch=ai_scope_epoch,
        )
    except Exception:  # noqa: BLE001
        log.warning("record_blocked_model_call_failed", extra={"task_id": str(task_id)})
    try:
        audit.record(
            "model.input_blocked",
            target_kind="model",
            target_id=model_id,
            actor_kind="system",
            source_id=source_id,
            detail={"reason": reason},
        )
    except Exception:  # noqa: BLE001
        log.warning("record_blocked_audit_failed", extra={"task_id": str(task_id)})
    raise Problem("MODEL_INPUT_BLOCKED")


# ---------------------------------------------------------------- 真实供应商调用（pydantic_ai + httpx2）
def _build_pydantic_model(
    provider: ProviderConfig,
    model_name: str,
    *,
    http_client: httpx2.AsyncClient,
) -> Model:
    api_key = provider.api_key or "no-key"
    if provider.protocol == "openai_compatible":
        return OpenAIChatModel(
            model_name,
            provider=OpenAIProvider(
                base_url=provider.base_url,
                api_key=api_key,
                http_client=http_client,
            ),
        )
    if provider.protocol == "anthropic_messages":
        return AnthropicModel(
            model_name,
            provider=AnthropicProvider(
                base_url=provider.base_url,
                api_key=api_key,
                http_client=http_client,
            ),
        )
    if provider.protocol == "gemini":
        return GoogleModel(
            model_name,
            provider=GoogleProvider(
                api_key=api_key,
                base_url=provider.base_url,
                http_client=http_client,
            ),
        )
    raise Problem("VALIDATION_FAILED", "不支持的模型供应商协议")


def _to_pydantic_messages(request: OutboundRequest) -> list[ModelMessage]:
    out: list[ModelMessage] = []
    if request.system_prompt:
        out.append(ModelRequest(parts=[SystemPromptPart(content=request.system_prompt)]))
    for msg in request.messages:
        if msg.role == "system":
            out.append(ModelRequest(parts=[SystemPromptPart(content=msg.text or "")]))
        elif msg.role == "user":
            out.append(ModelRequest(parts=[UserPromptPart(content=msg.text or "")]))
        elif msg.role == "assistant":
            parts: list[Any] = []
            if msg.text:
                parts.append(TextPart(content=msg.text))
            for tc in msg.tool_calls:
                parts.append(
                    ToolCallPart(
                        tool_name=tc.tool_name,
                        args=tc.args,
                        tool_call_id=tc.tool_call_id,
                    )
                )
            if parts:
                out.append(ModelResponse(parts=parts))
        elif msg.role == "tool":
            out.append(
                ModelRequest(
                    parts=[
                        ToolReturnPart(
                            tool_name=msg.tool_name or "",
                            content=msg.tool_payload if msg.tool_payload is not None else {},
                            tool_call_id=msg.tool_call_id or "",
                        )
                    ]
                )
            )
    return out


def _extract_usage(raw_usage: Any) -> ModelUsage:
    if raw_usage is None:
        return ModelUsage()
    # 缺失或未测量时必须存 None，不能把 0 伪造成实际用量
    has_values = getattr(raw_usage, "has_values", None)
    if callable(has_values) and not has_values():
        return ModelUsage()
    inp = getattr(raw_usage, "input_tokens", None)
    out_tok = getattr(raw_usage, "output_tokens", None)
    cached = getattr(raw_usage, "cache_read_tokens", None)
    return ModelUsage(
        input_tokens=int(inp) if inp is not None else None,
        cached_tokens=int(cached) if cached is not None and int(cached) > 0 else None,
        output_tokens=int(out_tok) if out_tok is not None else None,
    )


def _public_notes(protocol: str, body: dict[str, Any]) -> tuple[str, ...]:
    """仅投影正式的可见说明字段。兼容协议的通用 reasoning 不承诺可展示。"""

    def objects(items: Any) -> list[dict[str, Any]]:
        if not isinstance(items, list):
            return []
        return [
            item
            for item in items
            if isinstance(item, dict)
            and not item.get("hidden")
            and not item.get("redacted")
            and item.get("display") not in ("omitted", "hidden")
        ]

    values = []
    if protocol == "gemini":
        for candidate in objects(body.get("candidates"))[:1]:
            content = candidate.get("content")
            if isinstance(content, dict):
                values.extend(
                    p.get("text") for p in objects(content.get("parts")) if p.get("thought") is True
                )
    elif protocol == "anthropic_messages":
        values.extend(
            p.get("thinking") for p in objects(body.get("content")) if p.get("type") == "thinking"
        )
    elif protocol == "openai_compatible":
        for choice in objects(body.get("choices"))[:1]:
            msg = choice.get("message")
            if not isinstance(msg, dict):
                continue
            summary = msg.get("reasoning_summary")
            if isinstance(summary, str):
                values.append(summary)
            else:
                values.extend(
                    p.get("text") for p in objects(summary) if p.get("type") == "summary_text"
                )
            if not values:
                values.extend(
                    p.get("summary")
                    for p in objects(msg.get("reasoning_details"))
                    if p.get("type") == "reasoning.summary"
                )
    return tuple(value for value in values if isinstance(value, str) and value.strip())


async def _invoke_pydantic_ai_async(request: OutboundRequest) -> OutboundResponse:
    validate_provider_url(request.provider.base_url, resolve_dns=True)
    public_notes: tuple[str, ...] = ()

    async def capture(response: httpx2.Response) -> None:
        nonlocal public_notes
        if response.is_success and "application/json" in response.headers.get("content-type", ""):
            await response.aread()
            try:
                body = response.json()
            except ValueError:
                return
            if isinstance(body, dict):
                public_notes = _public_notes(request.provider.protocol, body)

    async with httpx2.AsyncClient(
        event_hooks={"response": [capture]},
        timeout=MODEL_REQUEST_TIMEOUT_S,
        follow_redirects=False,
    ) as client:
        model = _build_pydantic_model(request.provider, request.model_name, http_client=client)
        messages = _to_pydantic_messages(request)
        tool_defs = [
            ToolDefinition(
                name=t.name,
                description=t.description,
                parameters_json_schema=t.parameters_json_schema,
            )
            for t in request.tools
        ]
        params = ModelRequestParameters(
            function_tools=tool_defs,
            allow_text_output=True,
        )
        settings_dict: dict[str, Any] = {"timeout": MODEL_REQUEST_TIMEOUT_S}
        if request.provider.protocol == "openai_compatible":
            # 显式关闭供应商一侧对话持久化，不保存任何历史
            settings_dict["extra_body"] = {"store": False}
        if request.effort and request.effort != "off":
            settings_dict["thinking"] = request.effort

        model_settings = ModelSettings(**settings_dict)
        response = await model.request(messages, model_settings, params)

    text_chunks: list[str] = []
    calls: list[ToolCallSpec] = []
    for part in response.parts:
        if isinstance(part, TextPart) and part.content:
            text_chunks.append(part.content)
        elif isinstance(part, ToolCallPart):
            raw_args = part.args_as_dict() if hasattr(part, "args_as_dict") else part.args
            args = dict(raw_args) if isinstance(raw_args, dict) else {}
            calls.append(
                ToolCallSpec(
                    tool_call_id=part.tool_call_id or "",
                    tool_name=part.tool_name,
                    args=args,
                )
            )
    full_text = "".join(text_chunks) if text_chunks else None
    structured: dict[str, Any] | None = None
    if request.structured_schema is not None and full_text:
        try:
            parsed = json.loads(full_text)
            if isinstance(parsed, dict):
                structured = parsed
        except json.JSONDecodeError:
            structured = None
    return OutboundResponse(
        text=full_text,
        public_notes=public_notes,
        tool_calls=tuple(calls),
        usage=_extract_usage(getattr(response, "usage", None)),
        structured_output=structured,
    )


def _run_sync[T](coro: Any) -> T:
    """在同步 Worker 线程里安全执行协程。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    result_box: list[T] = []
    err_box: list[BaseException] = []

    def _runner() -> None:
        try:
            result_box.append(asyncio.run(coro))
        except BaseException as exc:  # noqa: BLE001
            err_box.append(exc)

    thread = threading.Thread(target=_runner, daemon=True)
    thread.start()
    thread.join()
    if err_box:
        raise err_box[0]
    return result_box[0]


def _invoke_real(request: OutboundRequest) -> OutboundResponse:
    try:
        return _run_sync(_invoke_pydantic_ai_async(request))
    except Problem:
        raise
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "outbound_model_call_failed",
            extra={
                "provider_id": str(request.provider.provider_id),
                "model_name": request.model_name,
                "error_type": type(exc).__name__,
            },
        )
        raise Problem("MODEL_UNAVAILABLE", "模型服务暂时不可用，请稍后重试") from None


# ---------------------------------------------------------------- 唯一出口网关
class ModelGateway:
    """所有对话模型请求的唯一出口。

    外部代码只能提交登记过的片段类型，并在发送前强制执行双层白名单过滤与授权版本核对。
    """

    def __init__(self, *, backend: ModelBackend | None = None) -> None:
        self._backend = backend

    def _select_backend(self) -> ModelBackend | None:
        return self._backend if self._backend is not None else current_backend()

    def invoke(
        self,
        *,
        task_id: UUID,
        model: aiconfig_service.ResolvedModel,
        source_id: UUID,
        user_id: UUID | None,
        include_pending_relations: bool,
        system_prompt: str,
        fragments: Sequence[OutboundFragment],
        tools: Sequence[ToolSpec] = (),
        expected_ai_scope_epoch: int | None = None,
    ) -> GatewayResponse:
        """经双层白名单过滤后发出一次模型请求并写入 ``model_call``。

        Raises:
            AiScopeChanged: 发送前或等待期间数据源 ``ai_scope_epoch`` 变化。
            Problem: 未登记片段/工具、无法读取授权状态或平台内容检出未授权词时抛
                ``MODEL_INPUT_BLOCKED``；模型服务异常时抛 ``MODEL_UNAVAILABLE``。
        """
        # 1. 校验工具列表均为登记工具
        for tool in tools:
            if tool.name not in REGISTERED_TOOL_NAMES:
                _block_input(
                    task_id=task_id,
                    model_id=model.entry.id,
                    source_id=source_id,
                    ai_scope_epoch=expected_ai_scope_epoch,
                    context_refs=(),
                    reason="UNREGISTERED_TOOL",
                )

        # 2. 实时一次读全当前授权视图与未授权词表；任一步读不到立刻拦截不发送
        try:
            catalog = ai_view.load_ai_catalog(
                source_id,
                user_id=user_id,
                include_pending_relations=include_pending_relations,
            )
            blocked_terms = ai_view.unauthorized_terms_for(source_id)
        except Exception:  # noqa: BLE001
            _block_input(
                task_id=task_id,
                model_id=model.entry.id,
                source_id=source_id,
                ai_scope_epoch=expected_ai_scope_epoch,
                context_refs=(),
                reason="AUTH_STATE_UNAVAILABLE",
            )
            raise  # pragma: no cover

        if (
            expected_ai_scope_epoch is not None
            and catalog.ai_scope_epoch != expected_ai_scope_epoch
        ):
            raise AiScopeChanged(
                old_epoch=expected_ai_scope_epoch,
                new_epoch=catalog.ai_scope_epoch,
            )

        # 3. 逐片段装配：只接受登记过的片段类型，按编号现取名称
        user_utterances = [
            frag.text for frag in fragments if isinstance(frag, UserUtteranceFragment)
        ]
        assembled: list[OutboundMessage] = []
        platform_texts_to_scan: list[str] = [system_prompt]
        assistant_texts_to_scan: list[str] = []
        context_refs: set[str] = set()

        for tool in tools:
            platform_texts_to_scan.append(tool.name)
            platform_texts_to_scan.append(tool.description)
            platform_texts_to_scan.append(
                json.dumps(tool.parameters_json_schema, ensure_ascii=False, separators=(",", ":"))
            )

        for frag in fragments:
            if isinstance(frag, UserUtteranceFragment):
                # 用户原话不参与未授权词表比对，也不遮盖
                assembled.append(
                    OutboundMessage(role="user", text=frag.text, is_user_verbatim=True)
                )
            elif isinstance(frag, CatalogFragment):
                cat_text, cat_refs = _render_catalog_payload(catalog)
                context_refs.update(cat_refs)
                platform_texts_to_scan.append(cat_text)
                assembled.append(
                    OutboundMessage(role="system", text=f"[AUTHORIZED_CATALOG]\n{cat_text}")
                )
            elif isinstance(frag, RefContextFragment):
                ctx_text, ctx_scan, ctx_refs = _render_ref_context(
                    frag, catalog, user_utterances=user_utterances
                )
                context_refs.update(ctx_refs)
                platform_texts_to_scan.extend(ctx_scan)
                assembled.append(
                    OutboundMessage(role="system", text=f"[AUTHORIZED_CONTEXT]\n{ctx_text}")
                )
            elif isinstance(frag, AssistantTurnFragment):
                if frag.text:
                    assistant_texts_to_scan.append(frag.text)
                    _extract_refs_from_obj(frag.text, context_refs)
                for tc in frag.tool_calls:
                    if tc.tool_name not in REGISTERED_TOOL_NAMES:
                        _block_input(
                            task_id=task_id,
                            model_id=model.entry.id,
                            source_id=source_id,
                            ai_scope_epoch=catalog.ai_scope_epoch,
                            context_refs=sorted(context_refs),
                            reason="UNREGISTERED_TOOL_CALL",
                        )
                    args_json = json.dumps(tc.args, ensure_ascii=False, separators=(",", ":"))
                    assistant_texts_to_scan.append(args_json)
                    _extract_refs_from_obj(tc.args, context_refs)
                assembled.append(
                    OutboundMessage(
                        role="assistant",
                        text=frag.text,
                        tool_calls=frag.tool_calls,
                    )
                )
            elif isinstance(frag, ToolResultFragment):
                if frag.tool_name not in REGISTERED_TOOL_NAMES or not isinstance(
                    frag.payload, dict
                ):
                    _block_input(
                        task_id=task_id,
                        model_id=model.entry.id,
                        source_id=source_id,
                        ai_scope_epoch=catalog.ai_scope_epoch,
                        context_refs=sorted(context_refs),
                        reason="INVALID_TOOL_RESULT",
                    )
                payload_json = json.dumps(frag.payload, ensure_ascii=False, separators=(",", ":"))
                platform_texts_to_scan.append(payload_json)
                _extract_refs_from_obj(frag.payload, context_refs)
                assembled.append(
                    OutboundMessage(
                        role="tool",
                        tool_name=frag.tool_name,
                        tool_call_id=frag.tool_call_id,
                        tool_payload=frag.payload,
                    )
                )
            elif isinstance(frag, ReminderFragment):
                reminder_text = STATIC_REMINDERS.get(frag.code)
                if reminder_text is None:
                    _block_input(
                        task_id=task_id,
                        model_id=model.entry.id,
                        source_id=source_id,
                        ai_scope_epoch=catalog.ai_scope_epoch,
                        context_refs=sorted(context_refs),
                        reason="UNREGISTERED_REMINDER",
                    )
                platform_texts_to_scan.append(reminder_text)
                assembled.append(OutboundMessage(role="system", text=reminder_text))
            else:
                _block_input(
                    task_id=task_id,
                    model_id=model.entry.id,
                    source_id=source_id,
                    ai_scope_epoch=catalog.ai_scope_epoch,
                    context_refs=sorted(context_refs),
                    reason="UNREGISTERED_FRAGMENT",
                )

        # 4. 第二道防线：扫描全部平台组装内容（严格全量未授权词表，绝不豁免用户提到的词）
        authorized_terms = _authorized_vocabulary(catalog)
        for piece in platform_texts_to_scan:
            if not ai_view.check_comment_disclosure(piece, blocked_terms, authorized_terms):
                _block_input(
                    task_id=task_id,
                    model_id=model.entry.id,
                    source_id=source_id,
                    ai_scope_epoch=catalog.ai_scope_epoch,
                    context_refs=sorted(context_refs),
                    reason="UNAUTHORIZED_TERM_DETECTED",
                )
        # 历史助手片段仅放行用户自己在原话中明确打过的词（例如模型按用户原话发起 search_catalog），
        # 任何用户未说过的未授权字段名仍立即拦截
        user_joined = "\n".join(user_utterances).lower()
        assistant_blocked = frozenset(term for term in blocked_terms if term not in user_joined)
        for piece in assistant_texts_to_scan:
            if not ai_view.check_comment_disclosure(piece, assistant_blocked, authorized_terms):
                _block_input(
                    task_id=task_id,
                    model_id=model.entry.id,
                    source_id=source_id,
                    ai_scope_epoch=catalog.ai_scope_epoch,
                    context_refs=sorted(context_refs),
                    reason="UNAUTHORIZED_TERM_DETECTED",
                )

        # 5. 发送给模型后端并计时
        request = OutboundRequest(
            provider=model.config,
            model_name=model.entry.model_name,
            effort=model.effective_effort,
            purpose="turn",
            system_prompt=system_prompt,
            messages=tuple(assembled),
            tools=tuple(tools),
        )
        started = time.monotonic()
        backend = self._select_backend()
        try:
            response = backend.invoke(request) if backend is not None else _invoke_real(request)
        except Problem as exc:
            duration_ms = round((time.monotonic() - started) * 1000)
            aiconfig_service.record_model_call(
                task_id=task_id,
                model_id=model.entry.id,
                purpose="turn",
                status="failed",
                error_code=exc.code,
                context_refs=sorted(context_refs),
                ai_scope_epoch=catalog.ai_scope_epoch,
                duration_ms=duration_ms,
            )
            raise
        duration_ms = round((time.monotonic() - started) * 1000)

        # 6. 返回后立即复核 ai_scope_epoch，若等待期间收紧则丢弃回答并要求重建
        epoch_rows = rows(
            "SELECT ai_scope_epoch FROM data_source WHERE id = %s AND deleted_at IS NULL",
            [source_id],
        )
        if not epoch_rows:
            aiconfig_service.record_model_call(
                task_id=task_id,
                model_id=model.entry.id,
                purpose="turn",
                status="cancelled",
                error_code="NOT_FOUND",
                context_refs=sorted(context_refs),
                ai_scope_epoch=catalog.ai_scope_epoch,
                input_tokens=response.usage.input_tokens,
                cached_tokens=response.usage.cached_tokens,
                output_tokens=response.usage.output_tokens,
                duration_ms=duration_ms,
            )
            raise Problem("NOT_FOUND")
        latest_epoch = int(epoch_rows[0]["ai_scope_epoch"])
        if latest_epoch != catalog.ai_scope_epoch:
            aiconfig_service.record_model_call(
                task_id=task_id,
                model_id=model.entry.id,
                purpose="turn",
                status="cancelled",
                error_code="AI_SCOPE_CHANGED",
                context_refs=sorted(context_refs),
                ai_scope_epoch=catalog.ai_scope_epoch,
                input_tokens=response.usage.input_tokens,
                cached_tokens=response.usage.cached_tokens,
                output_tokens=response.usage.output_tokens,
                duration_ms=duration_ms,
            )
            raise AiScopeChanged(old_epoch=catalog.ai_scope_epoch, new_epoch=latest_epoch)

        call_id = aiconfig_service.record_model_call(
            task_id=task_id,
            model_id=model.entry.id,
            purpose="turn",
            status="succeeded",
            context_refs=sorted(context_refs),
            ai_scope_epoch=catalog.ai_scope_epoch,
            input_tokens=response.usage.input_tokens,
            cached_tokens=response.usage.cached_tokens,
            output_tokens=response.usage.output_tokens,
            duration_ms=duration_ms,
        )
        return GatewayResponse(
            text=response.text,
            public_notes=response.public_notes,
            tool_calls=response.tool_calls,
            usage=response.usage,
            ai_scope_epoch=catalog.ai_scope_epoch,
            context_refs=tuple(sorted(context_refs)),
            call_id=call_id,
        )


# ---------------------------------------------------------------- 模型拉取与三项能力检测
class _StructuredProbeSchema(BaseModel):
    ok: bool
    code: str


def fetch_models_remote(
    provider: ProviderConfig,
    *,
    backend: ModelBackend | None = None,
    transport: httpx2.BaseTransport | None = None,
) -> list[RemoteModelSpec]:
    """经唯一出口从远端供应商拉取模型清单（不返回密钥、不跟随重定向）。"""
    chosen = backend if backend is not None else current_backend()
    if chosen is not None and transport is None:
        return chosen.fetch_models(provider)

    base_url = validate_provider_url(provider.base_url, resolve_dns=(transport is None))
    headers: dict[str, str] = {}
    if provider.protocol == "openai_compatible":
        url = f"{base_url}/models"
        if provider.api_key:
            headers["Authorization"] = f"Bearer {provider.api_key}"
    elif provider.protocol == "anthropic_messages":
        url = f"{base_url}/models" if base_url.endswith("/v1") else f"{base_url}/v1/models"
        if provider.api_key:
            headers["x-api-key"] = provider.api_key
        headers["anthropic-version"] = "2023-06-01"
    elif provider.protocol == "gemini":
        url = f"{base_url}/models" if "/v1" in base_url else f"{base_url}/v1beta/models"
        if provider.api_key:
            headers["x-goog-api-key"] = provider.api_key
    else:
        raise Problem("VALIDATION_FAILED", "不支持的模型供应商协议")

    try:
        with httpx2.Client(
            timeout=30.0,
            follow_redirects=False,
            transport=transport,
        ) as client:
            resp = client.get(url, headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except Problem:
        raise
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "fetch_models_failed",
            extra={
                "provider_id": str(provider.provider_id),
                "error_type": type(exc).__name__,
            },
        )
        raise Problem("MODEL_UNAVAILABLE", "无法从供应商获取模型列表") from None

    specs: list[RemoteModelSpec] = []
    if provider.protocol in ("openai_compatible", "anthropic_messages"):
        raw_items = data.get("data") if isinstance(data, dict) else None
        for item in raw_items or ():
            if not isinstance(item, dict) or not item.get("id"):
                continue
            model_id = str(item["id"]).strip()
            disp = str(item.get("display_name") or model_id).strip()
            ctx = item.get("context_window") or item.get("max_context_length")
            specs.append(
                RemoteModelSpec(
                    model_name=model_id,
                    display_name=disp,
                    context_window=int(ctx) if isinstance(ctx, int) and ctx > 0 else None,
                )
            )
    elif provider.protocol == "gemini":
        raw_items = data.get("models") if isinstance(data, dict) else None
        for item in raw_items or ():
            if not isinstance(item, dict) or not item.get("name"):
                continue
            raw_name = str(item["name"]).strip()
            model_id = raw_name.removeprefix("models/")
            disp = str(item.get("displayName") or model_id).strip()
            ctx = item.get("inputTokenLimit")
            specs.append(
                RemoteModelSpec(
                    model_name=model_id,
                    display_name=disp,
                    context_window=int(ctx) if isinstance(ctx, int) and ctx > 0 else None,
                )
            )
    return specs


def run_capability_checks(
    provider: ProviderConfig,
    entry: ModelEntry,
    *,
    task_id: UUID,
    backend: ModelBackend | None = None,
    on_step: Callable[[], None] | None = None,
) -> CapabilityCheckResult:
    """依次检测模型的对话、工具调用、结构化输出三项能力，并写入 ``model_call``。"""
    chosen = backend if backend is not None else current_backend()

    def _call_probe(req: OutboundRequest) -> tuple[OutboundResponse | None, str | None, int]:
        started = time.monotonic()
        try:
            resp = chosen.invoke(req) if chosen is not None else _invoke_real(req)
        except Problem as exc:
            ms = round((time.monotonic() - started) * 1000)
            aiconfig_service.record_model_call(
                task_id=task_id,
                model_id=entry.id,
                purpose="capability_check",
                status="failed",
                error_code=exc.code,
                duration_ms=ms,
            )
            return None, exc.code, ms
        ms = round((time.monotonic() - started) * 1000)
        aiconfig_service.record_model_call(
            task_id=task_id,
            model_id=entry.id,
            purpose="capability_check",
            status="succeeded",
            input_tokens=resp.usage.input_tokens,
            cached_tokens=resp.usage.cached_tokens,
            output_tokens=resp.usage.output_tokens,
            duration_ms=ms,
        )
        return resp, None, ms

    latencies: list[int] = []
    first_error: str | None = None

    # 1. 对话检测
    if on_step is not None:
        on_step()
    chat_req = OutboundRequest(
        provider=provider,
        model_name=entry.model_name,
        effort="off",
        purpose="capability_check",
        system_prompt="Reply with a short greeting.",
        messages=(OutboundMessage(role="user", text="ping"),),
    )
    chat_resp, chat_err, chat_ms = _call_probe(chat_req)
    latencies.append(chat_ms)
    if chat_resp is not None and bool((chat_resp.text or "").strip()):
        chat_state: Literal["passed", "failed"] = "passed"
    else:
        chat_state = "failed"
        first_error = first_error or chat_err or "MODEL_UNAVAILABLE"

    # 2. 工具调用检测
    if on_step is not None:
        on_step()
    probe_tool = ToolSpec(
        name="echo_ping",
        description="Echo back the provided ping value.",
        parameters_json_schema={
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
        },
    )
    tools_req = OutboundRequest(
        provider=provider,
        model_name=entry.model_name,
        effort="off",
        purpose="capability_check",
        system_prompt="Call the echo_ping tool with value='ping'.",
        messages=(OutboundMessage(role="user", text="Please call echo_ping now."),),
        tools=(probe_tool,),
    )
    tools_resp, tools_err, tools_ms = _call_probe(tools_req)
    latencies.append(tools_ms)
    tools_ok = bool(
        tools_resp is not None
        and any(
            tc.tool_name == "echo_ping" and isinstance(tc.args, dict) and "value" in tc.args
            for tc in tools_resp.tool_calls
        )
    )
    tools_state: Literal["passed", "failed"] = "passed" if tools_ok else "failed"
    if not tools_ok:
        first_error = first_error or tools_err or "TOOL_CALL_FAILED"

    # 3. 结构化输出检测
    if on_step is not None:
        on_step()
    struct_req = OutboundRequest(
        provider=provider,
        model_name=entry.model_name,
        effort="off",
        purpose="capability_check",
        system_prompt='Return JSON object strictly matching {"ok": true, "code": "ping"}.',
        messages=(OutboundMessage(role="user", text="Respond with JSON only."),),
        structured_schema=_StructuredProbeSchema.model_json_schema(),
    )
    struct_resp, struct_err, struct_ms = _call_probe(struct_req)
    latencies.append(struct_ms)
    struct_ok = False
    if struct_resp is not None:
        candidate = struct_resp.structured_output
        if candidate is None and struct_resp.text:
            try:
                parsed = json.loads(struct_resp.text)
                if isinstance(parsed, dict):
                    candidate = parsed
            except json.JSONDecodeError:
                candidate = None
        if candidate is not None:
            try:
                _StructuredProbeSchema.model_validate(candidate)
                struct_ok = True
            except Exception:  # noqa: BLE001
                struct_ok = False
    struct_state: Literal["passed", "failed"] = "passed" if struct_ok else "failed"
    if not struct_ok:
        first_error = first_error or struct_err or "STRUCTURED_OUTPUT_FAILED"

    avg_ms = round(sum(latencies) / len(latencies)) if latencies else 0
    return CapabilityCheckResult(
        chat=chat_state,
        tools=tools_state,
        structured=struct_state,
        latency_ms=avg_ms,
        error_code=first_error,
    )
