"""数据源助手（管理会话）Agent 内核。

核心隔离边界（见《04 模型与助手 · 两个助手的边界》）：
- 仅通过 ``catalog.ai_view.load_ai_catalog(..., include_pending_relations=True)`` 查看允许 AI 使用的
  表、字段以及它们之间的全部关系（含候选）；
- 绝不提供确认关系、确认业务标识、修改开放范围/授权名单、执行 SQL 或读取连接信息的任何工具；
- 调用 ``probe_relation`` 触发受限验证后，统计计数与示例键只展示在管理界面，工具向模型仅返回
  ``{"status": "已完成"}``；
- 对未授权字段或不存在字段返回完全一致的“没有找到可用的数据”，绝不证实字段存在。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol
from uuid import UUID

from tao.agent import context as ctx_mod
from tao.agent.context import CheckpointState, UserMessageRecord
from tao.agent.outbound import (
    AiScopeChanged,
    CatalogFragment,
    ModelGateway,
    ModelUsage,
    OutboundFragment,
    ToolCallSpec,
    ToolSpec,
)
from tao.agent.progress import ProcessTrace
from tao.aiconfig.service import ResolvedModel
from tao.catalog import ai_view
from tao.catalog.ai_view import AiCatalog
from tao.common.errors import Problem
from tao.common.ids import encode_id

MAX_MODEL_CALLS_PER_TURN = 20
MAX_TOOL_CALLS_PER_TURN = 30
MAX_SCOPE_REBUILDS = 3

#: 数据源助手固定系统指令（写在代码里，绝不含任何来源或字段信息）
SOURCE_HELPER_SYSTEM_PROMPT = (
    "你是 Tao Agent 的数据源助手，协助管理员整理已授权给 AI 的数据目录与候选关系，使用简体中文回答。\n"
    "必须遵守以下硬性规则：\n"
    "1. 你只能看到允许 AI 使用的表、字段及它们之间的关系，不能确认关系或修改开放范围，所有结论须由管理员在界面确认。\n"
    "2. 调用 probe_relation 后，统计和示例只展示在管理界面，你只会收到“已完成”，不得编造匹配率或样本值。\n"
    "3. 管理员提到的表或字段若不在已授权目录中，统一回答“没有找到可用的数据”，不证实也不推测其是否存在。"
)

#: 数据源助手允许调用的 5 个工具定义（严禁包含任何确认/改开放范围/SQL 工具）
SOURCE_HELPER_TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="inspect_structure",
        description="查看允许 AI 使用的表、字段和关系（含候选关系）。",
        parameters_json_schema={
            "type": "object",
            "properties": {
                "table_ids": {"type": "array", "items": {"type": "string"}},
            },
        },
    ),
    ToolSpec(
        name="explain_field",
        description="查看单个已授权给 AI 的字段的名称、类型、单位语义与脱敏注释。",
        parameters_json_schema={
            "type": "object",
            "properties": {
                "table_id": {"type": "string"},
                "field_id": {"type": "string"},
            },
            "required": ["table_id", "field_id"],
        },
    ),
    ToolSpec(
        name="propose_relations",
        description="在两端表及键列均允许 AI 使用的前提下登记候选关系（仅登记候选，不可确认）。",
        parameters_json_schema={
            "type": "object",
            "properties": {
                "candidates": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "from_table_id": {"type": "string"},
                            "to_table_id": {"type": "string"},
                            "pairs": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "from_field_id": {"type": "string"},
                                        "to_field_id": {"type": "string"},
                                    },
                                    "required": ["from_field_id", "to_field_id"],
                                },
                            },
                        },
                        "required": ["from_table_id", "to_table_id", "pairs"],
                    },
                }
            },
            "required": ["candidates"],
        },
    ),
    ToolSpec(
        name="probe_relation",
        description="对允许采样的已授权关系触发受限验证；结果仅显示在管理界面，工具只返回“已完成”。",
        parameters_json_schema={
            "type": "object",
            "properties": {"relation_id": {"type": "string"}},
            "required": ["relation_id"],
        },
    ),
    ToolSpec(
        name="draft_correction",
        description="生成供管理员审核的注释、业务含义或关系修正草稿（不直接写入或确认）。",
        parameters_json_schema={
            "type": "object",
            "properties": {
                "target_kind": {"type": "string", "enum": ["table", "field", "relation"]},
                "target_id": {"type": "string"},
                "proposal": {"type": "object"},
            },
            "required": ["target_kind", "target_id", "proposal"],
        },
    ),
)

#: 公开只读集合，便于契约测试校验数据源助手不含任何确认/越权工具
SOURCE_HELPER_TOOL_NAMES = frozenset(t.name for t in SOURCE_HELPER_TOOLS)


class SourceHelperRuntime(Protocol):
    """由 Worker 顶层构造并注入给数据源助手内核的运行时回调协议。"""

    task_id: UUID
    lease_no: int
    conversation_id: UUID
    source_id: UUID
    owner_id: UUID

    def check_cancel(self) -> None: ...
    def record_progress(self) -> None: ...
    def set_stage(self, stage: str) -> None: ...
    def create_assistant_message(self) -> tuple[UUID, str]: ...
    def finalize_assistant_message(
        self, message_id: UUID, *, status: str, parts: list[dict[str, Any]]
    ) -> None: ...
    def emit_event(self, message_id: UUID, chunk: dict[str, Any]) -> None: ...
    def load_user_messages(self) -> list[UserMessageRecord]: ...
    def propose_relations(
        self, candidates: Sequence[dict[str, Any]]
    ) -> tuple[list[str], str | None]: ...
    def probe_relation(self, relation_id: str) -> str | None: ...


def _merge_part(parts: list[dict[str, Any]], chunk: dict[str, Any]) -> None:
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


def _execute_source_helper_tool(
    *,
    runtime: SourceHelperRuntime,
    catalog: AiCatalog,
    tc: ToolCallSpec,
    set_stage: Any,
) -> dict[str, Any]:
    """执行单个数据源助手工具，严格限制在 ``ai_view`` 范围内且绝不泄露采样统计。"""
    name = tc.tool_name
    args = tc.args if isinstance(tc.args, dict) else {}

    if name == "inspect_structure":
        set_stage("searching")
        wanted = {str(x) for x in (args.get("table_ids") or ()) if x}
        tables_out = [
            {
                "id": t.id,
                "name": t.name,
                "physical_name": t.physical_name,
                "row_meaning": t.row_meaning,
                "comment": t.comment,
                "fields": [
                    {
                        "id": f.id,
                        "name": f.name,
                        "physical_name": f.physical_name,
                        "type": f.data_type,
                        "comment": f.comment,
                    }
                    for f in t.fields
                ],
            }
            for t in catalog.tables
            if not wanted or t.id in wanted
        ]
        found_tids = {t["id"] for t in tables_out}
        rels_out = [
            {
                "id": r.id,
                "from_table": r.from_table,
                "to_table": r.to_table,
                "cardinality": r.cardinality,
                "origin": r.origin,
                "status": r.status,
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
            if r.from_table in found_tids and r.to_table in found_tids
        ]
        if not tables_out:
            return {"tables": [], "relations": [], "message": "没有找到可用的数据"}
        return {"tables": tables_out, "relations": rels_out}

    if name == "explain_field":
        set_stage("searching")
        tid = str(args.get("table_id") or "")
        fid = str(args.get("field_id") or "")
        for t in catalog.tables:
            if t.id != tid:
                continue
            for f in t.fields:
                if f.id == fid:
                    return {
                        "table_id": t.id,
                        "table_name": t.name,
                        "field_id": f.id,
                        "name": f.name,
                        "physical_name": f.physical_name,
                        "type": f.data_type,
                        "comment": f.comment,
                        "time_basis": f.time_basis,
                        "unit_code": f.unit_code,
                        "unit_exponent": f.unit_exponent,
                    }
        # 未授权与不存在返回完全一致的提示，不证实字段存在
        return {"message": "没有找到可用的数据"}

    if name == "propose_relations":
        set_stage("planning")
        raw_candidates = args.get("candidates")
        if not isinstance(raw_candidates, list) or not raw_candidates:
            return {"error_code": "VALIDATION_FAILED"}
        ai_table_fields = {t.id: {f.id for f in t.fields} for t in catalog.tables}
        validated: list[dict[str, Any]] = []
        for item in raw_candidates:
            if not isinstance(item, dict):
                return {"error_code": "VALIDATION_FAILED"}
            ft = str(item.get("from_table_id") or "")
            tt = str(item.get("to_table_id") or "")
            pairs = item.get("pairs")
            if (
                ft not in ai_table_fields
                or tt not in ai_table_fields
                or not isinstance(pairs, list)
                or not pairs
            ):
                return {"error_code": "NOT_FOUND"}
            clean_pairs: list[dict[str, str]] = []
            for pair in pairs:
                if not isinstance(pair, dict):
                    return {"error_code": "VALIDATION_FAILED"}
                ff = str(pair.get("from_field_id") or "")
                tf = str(pair.get("to_field_id") or "")
                if ff not in ai_table_fields[ft] or tf not in ai_table_fields[tt]:
                    return {"error_code": "NOT_FOUND"}
                clean_pairs.append({"from_field_id": ff, "to_field_id": tf})
            validated.append({"from_table_id": ft, "to_table_id": tt, "pairs": clean_pairs})
        candidate_ids, err = runtime.propose_relations(validated)
        if err is not None:
            return {"error_code": err}
        return {"candidate_ids": candidate_ids, "status": "pending"}

    if name == "probe_relation":
        set_stage("verifying")
        rid = str(args.get("relation_id") or "")
        allowed_rids = {r.id for r in catalog.relations}
        if rid not in allowed_rids:
            return {"error_code": "NOT_FOUND"}
        err = runtime.probe_relation(rid)
        if err is not None:
            return {"error_code": err}
        # 硬约束：统计与示例键只显示在管理界面，工具只给模型返回“已完成”
        return {"status": "已完成"}

    if name == "draft_correction":
        set_stage("composing")
        target_kind = str(args.get("target_kind") or "")
        target_id = str(args.get("target_id") or "")
        proposal = args.get("proposal")
        valid_ids = (
            {t.id for t in catalog.tables}
            | {f.id for t in catalog.tables for f in t.fields}
            | {r.id for r in catalog.relations}
        )
        if target_kind not in ("table", "field", "relation") or target_id not in valid_ids:
            return {"error_code": "NOT_FOUND"}
        if not isinstance(proposal, dict):
            return {"error_code": "VALIDATION_FAILED"}
        return {
            "status": "draft_ready",
            "target_kind": target_kind,
            "target_id": target_id,
            "requires_admin_confirmation": True,
        }

    return {"error_code": "MODEL_INPUT_BLOCKED"}


def run_source_helper_turn(
    runtime: SourceHelperRuntime,
    *,
    model: ResolvedModel,
    gateway: ModelGateway | None = None,
) -> dict[str, Any]:
    """执行一轮数据源助手对话任务。"""
    gw = gateway or ModelGateway()
    task_ref = encode_id("task", runtime.task_id)
    conv_ref = encode_id("conversation", runtime.conversation_id)

    runtime.check_cancel()
    catalog = ai_view.load_ai_catalog(
        runtime.source_id,
        user_id=None,
        include_pending_relations=True,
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
    reconciled = ctx_mod.reconcile_checkpoint(
        checkpoint,
        catalog=catalog,
        user_messages=user_messages,
        questions=(),
        calibers=(),
        draft_summary=None,
        context_window=model.entry.context_window,
    )
    stored_messages = list(reconciled.stored_messages)
    consumed_seq = reconciled.consumed_seq
    step_no = (checkpoint.step_no + 1) if (checkpoint and not reconciled.invalidated) else 1
    current_epoch = catalog.ai_scope_epoch
    last_usage = ModelUsage()
    latest_refs: set[str] = set(reconciled.context_refs)

    model_calls = 0
    tool_calls_total = 0
    scope_rebuilds = 0
    final_text: str | None = None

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
                pending_calls=[],
                consumed_seq=consumed_seq,
                grant_epoch=catalog.grant_epoch,
                structure_id=catalog.structure_id,
                draft_revision=None,
                context_tokens=last_usage.input_tokens
                or (checkpoint.context_tokens if checkpoint is not None else 0),
            )
        )

    while model_calls < MAX_MODEL_CALLS_PER_TURN:
        runtime.check_cancel()
        latest_users = runtime.load_user_messages()
        for um in latest_users:
            if um.seq > consumed_seq:
                stored_messages.append(ctx_mod.serialize_user_turn(um.text, um.seq))
                consumed_seq = um.seq

        ref_ctx = ctx_mod.reconcile_checkpoint(
            CheckpointState(
                conversation_id=runtime.conversation_id,
                task_id=runtime.task_id,
                lease_no=runtime.lease_no,
                step_no=step_no,
                model_messages=stored_messages,
                context_refs=sorted(latest_refs),
                ai_scope_epoch=current_epoch,
                pending_calls=[],
                consumed_seq=consumed_seq,
                grant_epoch=catalog.grant_epoch,
                structure_id=catalog.structure_id,
                draft_revision=None,
                context_tokens=0,
            ),
            catalog=catalog,
            user_messages=latest_users,
            questions=(),
            calibers=(),
            draft_summary=None,
            context_window=None,
        )
        fragments: list[OutboundFragment] = [
            CatalogFragment(include_pending_relations=True),
            *ref_ctx.fragments,
        ]
        try:
            gw_resp = trace.run(
                None,
                gw.invoke,
                task_id=runtime.task_id,
                model=model,
                source_id=runtime.source_id,
                user_id=None,
                include_pending_relations=True,
                system_prompt=SOURCE_HELPER_SYSTEM_PROMPT,
                fragments=fragments,
                tools=SOURCE_HELPER_TOOLS,
                expected_ai_scope_epoch=current_epoch,
            )
        except AiScopeChanged:
            scope_rebuilds += 1
            if scope_rebuilds > MAX_SCOPE_REBUILDS:
                raise Problem(
                    "MODEL_INPUT_BLOCKED", "数据源 AI 授权范围连续变化，请稍后重试"
                ) from None
            catalog = ai_view.load_ai_catalog(
                runtime.source_id,
                user_id=None,
                include_pending_relations=True,
            )
            if not catalog.tables:
                raise Problem("AI_SCOPE_EMPTY") from None
            current_epoch = catalog.ai_scope_epoch
            rebuilt = ctx_mod.reconcile_checkpoint(
                CheckpointState(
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
                    draft_revision=None,
                    context_tokens=0,
                ),
                catalog=catalog,
                user_messages=runtime.load_user_messages(),
                questions=(),
                calibers=(),
                draft_summary=None,
                context_window=model.entry.context_window,
            )
            stored_messages = list(rebuilt.stored_messages)
            consumed_seq = rebuilt.consumed_seq
            latest_refs.clear()
            latest_refs.update(rebuilt.context_refs)
            step_no += 1
            _persist_checkpoint()
            continue

        model_calls += 1
        last_usage = gw_resp.usage
        latest_refs.update(gw_resp.context_refs)
        step_no += 1

        if gw_resp.tool_calls:
            public_text = (gw_resp.text or "").strip()
            trace.publish(public_text, persisted_parts)
            stored_messages.append(
                ctx_mod.serialize_assistant_turn(gw_resp.text, gw_resp.tool_calls)
            )
            for tc in gw_resp.tool_calls:
                runtime.check_cancel()
                tool_calls_total += 1
                if tool_calls_total > MAX_TOOL_CALLS_PER_TURN:
                    break
                payload = trace.run(
                    tc.tool_name,
                    _execute_source_helper_tool,
                    runtime=runtime,
                    catalog=catalog,
                    tc=tc,
                    set_stage=set_stage,
                )
                if tc.tool_name == "propose_relations" and payload.get("candidate_ids"):
                    # 登记候选关系后立刻刷新 AI 目录视图，便于本轮后续 probe_relation 引用新候选
                    catalog = ai_view.load_ai_catalog(
                        runtime.source_id,
                        user_id=None,
                        include_pending_relations=True,
                    )
                stored_messages.append(
                    ctx_mod.serialize_tool_result(tc.tool_name, tc.tool_call_id, payload)
                )
                runtime.record_progress()
            _persist_checkpoint()
            continue

        final_text = (gw_resp.text or "").strip()
        stored_messages.append(ctx_mod.serialize_assistant_turn(final_text))
        _persist_checkpoint()
        break

    trace.publish(final_text, persisted_parts)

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
    emit({"type": "data-task", "id": task_ref, "data": {"status": "finished"}})
    runtime.finalize_assistant_message(msg_id, status="complete", parts=persisted_parts)
    emit({"type": "finish"})
    return {"status": "finished", "message_id": msg_ref}
