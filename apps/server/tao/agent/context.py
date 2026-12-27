"""会话断点（``agent_checkpoint``）存取、授权版本失效重建与上下文压缩。

核心原则：
- 断点里的平台内容仅保存编号（``tb_*`` / ``fd_*`` / ``rl_*``）与结构化片段，不保存表/字段名和查询数值；
- 读取时核对 ``ai_scope_epoch``，若授权已收紧则**整体作废旧助手回复与工具结果**，只用问题清单、
  已授权口径、已授权草稿摘要和用户原话重建；
- 最近一次实际输入用量超过模型上下文上限的 75% 时压缩历史，只保留最近几轮原文并由权威表重建摘要。
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from tao.agent.outbound import (
    AssistantTurnFragment,
    OutboundFragment,
    RefContextFragment,
    ToolCallSpec,
    ToolResultFragment,
    UserUtteranceFragment,
)
from tao.catalog.ai_view import AiCatalog
from tao.common.db import atomic, execute, rows

#: 上下文用量超过该比例（75%）时触发历史压缩
COMPRESS_THRESHOLD_RATIO = 0.75
#: 压缩历史时保留的最近消息条数
RECENT_KEEP_TURNS = 4

_REF_ID_RE = re.compile(r"\b(?:tb|fd|rl)_[0-9A-Z]{26}\b")


@dataclass(frozen=True, slots=True)
class UserMessageRecord:
    """会话里的一条用户原话消息。"""

    seq: int
    text: str


@dataclass(slots=True)
class CheckpointState:
    """内存中的会话断点状态，与 ``agent_checkpoint`` 表一一对应。"""

    conversation_id: UUID
    task_id: UUID
    lease_no: int
    step_no: int
    model_messages: list[dict[str, Any]]
    context_refs: list[str]
    ai_scope_epoch: int
    pending_calls: list[dict[str, Any]]
    consumed_seq: int
    grant_epoch: int
    structure_id: UUID | None
    draft_revision: int | None
    context_tokens: int


@dataclass(frozen=True, slots=True)
class ReconciledContext:
    """核对授权版本与上下文容量后的有效历史状态。"""

    stored_messages: list[dict[str, Any]]
    fragments: tuple[OutboundFragment, ...]
    consumed_seq: int
    invalidated: bool
    compressed: bool
    context_refs: tuple[str, ...] = field(default_factory=tuple)


def _decode_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        return json.loads(value)
    return value


def load_checkpoint(conversation_id: UUID) -> CheckpointState | None:
    """从平台库读取指定会话的断点，不存在返回 ``None``。"""
    found = rows(
        "SELECT conversation_id, task_id, lease_no, step_no, model_messages, context_refs,"
        "       ai_scope_epoch, pending_calls, consumed_seq, grant_epoch, structure_id,"
        "       draft_revision, context_tokens"
        " FROM agent_checkpoint"
        " WHERE conversation_id = %s",
        [conversation_id],
    )
    if not found:
        return None
    row = found[0]
    return CheckpointState(
        conversation_id=row["conversation_id"],
        task_id=row["task_id"],
        lease_no=int(row["lease_no"]),
        step_no=int(row["step_no"]),
        model_messages=list(_decode_json(row["model_messages"], [])),
        context_refs=list(_decode_json(row["context_refs"], [])),
        ai_scope_epoch=int(row["ai_scope_epoch"]),
        pending_calls=list(_decode_json(row["pending_calls"], [])),
        consumed_seq=int(row["consumed_seq"]),
        grant_epoch=int(row["grant_epoch"]),
        structure_id=row["structure_id"],
        draft_revision=int(row["draft_revision"]) if row["draft_revision"] is not None else None,
        context_tokens=int(row["context_tokens"]),
    )


def save_checkpoint(state: CheckpointState) -> None:
    """以 ``UPSERT`` 写入会话断点，保证每个会话仅保留最新一行。"""
    with atomic():
        execute(
            "INSERT INTO agent_checkpoint ("
            "  conversation_id, task_id, lease_no, step_no, model_messages, context_refs,"
            "  ai_scope_epoch, pending_calls, consumed_seq, grant_epoch, structure_id,"
            "  draft_revision, context_tokens, updated_at"
            ") VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s::jsonb, %s, %s, %s, %s, %s, now())"
            " ON CONFLICT (conversation_id) DO UPDATE SET"
            "  task_id = EXCLUDED.task_id,"
            "  lease_no = EXCLUDED.lease_no,"
            "  step_no = EXCLUDED.step_no,"
            "  model_messages = EXCLUDED.model_messages,"
            "  context_refs = EXCLUDED.context_refs,"
            "  ai_scope_epoch = EXCLUDED.ai_scope_epoch,"
            "  pending_calls = EXCLUDED.pending_calls,"
            "  consumed_seq = EXCLUDED.consumed_seq,"
            "  grant_epoch = EXCLUDED.grant_epoch,"
            "  structure_id = EXCLUDED.structure_id,"
            "  draft_revision = EXCLUDED.draft_revision,"
            "  context_tokens = EXCLUDED.context_tokens,"
            "  updated_at = now()",
            [
                state.conversation_id,
                state.task_id,
                state.lease_no,
                state.step_no,
                json.dumps(state.model_messages, ensure_ascii=False),
                json.dumps(sorted(set(state.context_refs)), ensure_ascii=False),
                state.ai_scope_epoch,
                json.dumps(state.pending_calls, ensure_ascii=False),
                state.consumed_seq,
                state.grant_epoch,
                state.structure_id,
                state.draft_revision,
                state.context_tokens,
            ],
        )


def _valid_catalog_ids(catalog: AiCatalog) -> set[str]:
    valid = {t.id for t in catalog.tables}
    valid.update(f.id for t in catalog.tables for f in t.fields)
    valid.update(r.id for r in catalog.relations)
    return valid


def _collect_refs(obj: Any, out: set[str]) -> None:
    if isinstance(obj, str):
        for m in _REF_ID_RE.findall(obj):
            out.add(m)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _collect_refs(k, out)
            _collect_refs(v, out)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _collect_refs(item, out)


def filter_authorized_calibers(
    calibers: Sequence[dict[str, Any]], catalog: AiCatalog
) -> list[dict[str, Any]]:
    """过滤掉引用了未授权表、字段或关系的口径条目。"""
    valid = _valid_catalog_ids(catalog)
    out: list[dict[str, Any]] = []
    for cal in calibers:
        refs: set[str] = set()
        _collect_refs(cal, refs)
        if refs <= valid:
            out.append(cal)
    return out


def filter_authorized_draft_summary(
    draft_summary: dict[str, Any] | None, catalog: AiCatalog
) -> dict[str, Any] | None:
    """只保留草稿摘要中全部引用均在当前 ``AiCatalog`` 白名单内的计划和组件。"""
    if draft_summary is None:
        return None
    valid = _valid_catalog_ids(catalog)
    plans = []
    for plan in draft_summary.get("plans") or ():
        refs: set[str] = set()
        _collect_refs(plan, refs)
        if refs <= valid:
            plans.append(plan)
    valid_plan_ids = {p.get("id") for p in plans if isinstance(p, dict)}
    widgets = [
        w
        for w in (draft_summary.get("widgets") or ())
        if not isinstance(w, dict) or w.get("plan_id") is None or w.get("plan_id") in valid_plan_ids
    ]
    return {
        "revision": draft_summary.get("revision"),
        "plans": plans,
        "widgets": widgets,
    }


def serialize_user_turn(text: str, seq: int) -> dict[str, Any]:
    """序列化一条用户原话记录写入断点。"""
    return {"kind": "user", "seq": seq, "text": text}


def serialize_assistant_turn(
    text: str | None, tool_calls: Sequence[ToolCallSpec] = ()
) -> dict[str, Any]:
    """序列化一条助手回复/工具调用记录写入断点（仅存编号与结构化参数）。"""
    return {
        "kind": "assistant",
        "text": text,
        "tool_calls": [
            {"tool_call_id": tc.tool_call_id, "tool_name": tc.tool_name, "args": tc.args}
            for tc in tool_calls
        ],
    }


def serialize_tool_result(
    tool_name: str, tool_call_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """序列化一条已登记工具的结构化返回写入断点。"""
    return {
        "kind": "tool_result",
        "tool_name": tool_name,
        "tool_call_id": tool_call_id,
        "payload": payload,
    }


def stored_to_fragments(stored: Sequence[dict[str, Any]]) -> list[OutboundFragment]:
    """把断点中保存的历史记录还原为 ``outbound`` 登记片段列表。"""
    out: list[OutboundFragment] = []
    for item in stored:
        kind = item.get("kind")
        if kind == "user":
            out.append(UserUtteranceFragment(text=str(item.get("text") or "")))
        elif kind == "assistant":
            calls = tuple(
                ToolCallSpec(
                    tool_call_id=str(tc["tool_call_id"]),
                    tool_name=str(tc["tool_name"]),
                    args=dict(tc.get("args") or {}),
                )
                for tc in (item.get("tool_calls") or ())
            )
            out.append(AssistantTurnFragment(text=item.get("text"), tool_calls=calls))
        elif kind == "tool_result":
            out.append(
                ToolResultFragment(
                    tool_name=str(item["tool_name"]),
                    tool_call_id=str(item["tool_call_id"]),
                    payload=dict(item.get("payload") or {}),
                )
            )
    return out


def reconcile_checkpoint(
    checkpoint: CheckpointState | None,
    *,
    catalog: AiCatalog,
    user_messages: Sequence[UserMessageRecord],
    questions: Sequence[dict[str, Any]],
    calibers: Sequence[dict[str, Any]],
    draft_summary: dict[str, Any] | None,
    context_window: int | None,
) -> ReconciledContext:
    """结合当前 ``AiCatalog``、用户原话和模型上下文上限，重建或压缩会话上下文。

    - 若断点 ``ai_scope_epoch != catalog.ai_scope_epoch``：整体作废旧助手回复和工具结果，
      用问题清单、已授权口径、已授权草稿摘要和全部用户原话重建；
    - 若上次实际用量超过 ``context_window * 0.75``：压缩历史，仅保留最近几轮并重建摘要；
    - 否则延续断点并追加尚未消费的新用户原话。
    """
    auth_calibers = filter_authorized_calibers(calibers, catalog)
    auth_draft = filter_authorized_draft_summary(draft_summary, catalog)
    ref_fragment = RefContextFragment(
        questions=tuple(questions),
        calibers=tuple(auth_calibers),
        draft_summary=auth_draft,
        table_ids=tuple(t.id for t in catalog.tables),
        field_ids=tuple(f.id for t in catalog.tables for f in t.fields),
        relation_ids=tuple(r.id for r in catalog.relations),
    )

    ordered_users = sorted(user_messages, key=lambda m: m.seq)
    latest_seq = ordered_users[-1].seq if ordered_users else 0

    invalidated = False
    compressed = False
    stored: list[dict[str, Any]] = []

    if checkpoint is None:
        stored = [serialize_user_turn(m.text, m.seq) for m in ordered_users]
    elif checkpoint.ai_scope_epoch != catalog.ai_scope_epoch:
        # 授权收紧：整体作废全部旧助手回复与工具结果，只保留用户原话并由当前权威状态重建
        invalidated = True
        stored = [serialize_user_turn(m.text, m.seq) for m in ordered_users]
    else:
        prior = list(checkpoint.model_messages)
        new_users = [
            serialize_user_turn(m.text, m.seq)
            for m in ordered_users
            if m.seq > checkpoint.consumed_seq
        ]
        combined = prior + new_users
        if (
            context_window is not None
            and context_window > 0
            and checkpoint.context_tokens > int(context_window * COMPRESS_THRESHOLD_RATIO)
            and len(combined) > RECENT_KEEP_TURNS
        ):
            # 超过 75% 上下文上限：保留最近几轮原文，其余历史靠 ref_fragment 从平台库重建
            compressed = True
            tail = combined[-RECENT_KEEP_TURNS:]
            # 确保不会留下孤立的 tool_result 开头（没有对应的 assistant tool_call）
            while tail and tail[0].get("kind") == "tool_result":
                tail = tail[1:]
            stored = (
                tail if tail else [serialize_user_turn(m.text, m.seq) for m in ordered_users[-2:]]
            )
        else:
            stored = combined

    refs: set[str] = set()
    _collect_refs(stored, refs)
    _collect_refs(auth_calibers, refs)
    _collect_refs(auth_draft, refs)
    refs.update(t.id for t in catalog.tables)

    fragments: list[OutboundFragment] = [ref_fragment, *stored_to_fragments(stored)]
    return ReconciledContext(
        stored_messages=stored,
        fragments=tuple(fragments),
        consumed_seq=latest_seq,
        invalidated=invalidated,
        compressed=compressed,
        context_refs=tuple(sorted(refs)),
    )
