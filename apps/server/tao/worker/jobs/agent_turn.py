"""业务对话（``business_turn``）与数据源助手（``admin_turn``）Worker 任务处理。

职责与模块边界：
- 本模块位于顶层 ``tao.worker``，负责执行恢复前七项复验，并组装 ``boards``、``query``、
  ``catalog``、``conversations`` 的具体回调注入给 ``tao.agent.business`` / ``tao.agent.source_helper``；
- ``tao.agent`` 由此完全与 ``tao.sources``、``tao.query``、``tao.boards``、``sqlalchemy`` 和
  ``tao.catalog.{models,resolve,decisions}`` 物理隔离；
- 本模块绝不直接导入任何模型 SDK 或 HTTP 客户端（遵守 Contract 5）。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any, Literal
from uuid import UUID

from django.db.models import F
from django.db.models.functions import Now
from pydantic import ValidationError

from tao.accounts.models import UserAccount
from tao.accounts.service import CurrentUser
from tao.agent import business as business_agent
from tao.agent import source_helper as helper_agent
from tao.agent.business import EditPageResult, PlanSubmissionResult, plan_path
from tao.agent.context import UserMessageRecord
from tao.aiconfig import service as aiconfig_service
from tao.boards import service as boards_service
from tao.boards.models import Board, BoardDraft, CaliberConfirmation
from tao.catalog import decisions as catalog_decisions
from tao.catalog import resolve as catalog_resolve
from tao.catalog.ai_view import AiCatalog
from tao.catalog.models import BusinessKey, BusinessKeyField
from tao.common.access import AccessContext
from tao.common.db import atomic, execute, lock
from tao.common.errors import Problem
from tao.common.ids import decode_id, encode_id, try_decode_id
from tao.conversations import service as conv_service
from tao.conversations.models import (
    AdminRequest,
    Clarification,
    Conversation,
    Message,
    QuestionItem,
)
from tao.definitions import check as def_check
from tao.definitions import upgrade
from tao.definitions.analysis import (
    ANALYSIS_SCHEMA,
    Analysis,
    CaliberConfirmed,
    CountMetric,
    FieldFilter,
    MemberParam,
    Output,
    Plan,
    PlanBase,
    PlanSource,
)
from tao.definitions.interaction import Interaction
from tao.definitions.page import PageDoc
from tao.query import service as query_service
from tao.query.types import RunRequest, Target
from tao.sources.models import DataSource
from tao.tasks.lease import TaskLease, TaskStopped
from tao.tasks.registry import TaskRun

_FIELD_REF_RE = re.compile(r"\bfd_[0-9A-Z]{26}\b")
_VALID_QUESTION_STATUSES = frozenset(
    {"pending", "active", "waiting_user", "waiting_admin", "answered", "excluded", "terminated"}
)


def _as_lease(run: TaskRun) -> TaskLease:
    if isinstance(run, TaskLease):
        return run
    raise RuntimeError("对话任务处理函数需要 TaskLease 运行时句柄")


def _cancel_task_now(lease: TaskLease) -> None:
    """把不符合恢复前提的管理任务或已归档看板任务直接置为取消。"""
    execute(
        "UPDATE task SET cancel_requested_at = coalesce(cancel_requested_at, now())"
        " WHERE id = %s AND status = 'running'",
        [lease.task_id],
    )
    lease.finalize_cancelled()
    raise TaskStopped("任务因前提不再满足被取消")


def _append_system_message(conv_id: UUID, task_id: UUID, text: str) -> None:
    with atomic():
        conv = lock(Conversation, conv_id)
        seq = conv.next_seq
        Conversation.objects.filter(id=conv.id).update(next_seq=F("next_seq") + 1, updated_at=Now())
        Message.objects.create(
            conversation_id=conv.id,
            seq=seq,
            role="system",
            client_message_id=None,
            task_id=task_id,
            status="complete",
            parts=[{"type": "text", "text": text}],
        )


def _user_messages(conv_id: UUID) -> list[UserMessageRecord]:
    msgs = Message.objects.filter(conversation_id=conv_id, role="user").order_by("seq")
    out: list[UserMessageRecord] = []
    for m in msgs:
        text = ""
        for part in m.parts or ():
            if isinstance(part, dict) and part.get("type") == "text":
                text += str(part.get("text") or "")
        out.append(UserMessageRecord(seq=int(m.seq), text=text))
    return out


def _widget_signatures(raw_page: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    sigs: dict[str, dict[str, Any]] = {}
    if not isinstance(raw_page, dict):
        return sigs
    for holder in list(raw_page.get("pages") or []) + list(raw_page.get("panels") or []):
        if not isinstance(holder, dict):
            continue
        for w in holder.get("widgets") or ():
            if isinstance(w, dict) and w.get("id"):
                sigs[str(w["id"])] = w
    return sigs


def _extract_plan_field_refs(analysis: Analysis, plan: Plan) -> tuple[str, ...]:
    refs: set[str] = set()
    plan_json = plan.to_json()
    refs.update(_FIELD_REF_RE.findall(str(plan_json)))
    cal_ids = {pc.caliber_id for pc in plan.calibers}
    for cal in analysis.calibers:
        if cal.id in cal_ids:
            refs.update(_FIELD_REF_RE.findall(str(cal.to_json())))
    return tuple(sorted(refs))


def _is_grouped_by_business_key(plan: Plan, catalog: catalog_resolve.Catalog) -> bool:
    """判断分组维度是否包含任一张表的业务标识列（按业务标识分组视为明细，禁止外发给模型）。"""
    if not plan.dimensions:
        return False
    # 建立别名 at -> table_ref 映射
    at_table: dict[str, str] = {"base": plan.base.table}
    for lk in plan.lookups:
        at_table[lk.id] = lk.table

    dims_by_table: dict[str, set[str]] = {}
    for dim in plan.dimensions:
        t_ref = at_table.get(dim.at)
        if t_ref:
            dims_by_table.setdefault(t_ref, set()).add(dim.field)

    for t_ref, dim_fields in dims_by_table.items():
        if any(
            k.table == t_ref and k.kind == "identity" and k.fields and set(k.fields) <= dim_fields
            for k in catalog.keys
        ):
            return True
        # 同时兜底检查表中登记过的任意 identity 业务键（含尚未确认的候选）
        t_uuid = try_decode_id("table", t_ref)
        if t_uuid is None:
            continue
        bk_ids = list(
            BusinessKey.objects.filter(table_id=t_uuid, kind="identity").values_list(
                "id", flat=True
            )
        )
        if not bk_ids:
            continue
        cols_by_bk: dict[UUID, set[str]] = {}
        for row in BusinessKeyField.objects.filter(business_key_id__in=bk_ids):
            cols_by_bk.setdefault(row.business_key_id, set()).add(encode_id("field", row.field_id))
        if any(cols and cols <= dim_fields for cols in cols_by_bk.values()):
            return True
    return False


def _resolve_group_counts(
    *,
    analysis: Analysis,
    plan: Plan,
    target: Target,
    params: dict[str, Any],
    ctx: AccessContext,
    result: Any,
) -> tuple[tuple[int, ...] | None, int | None]:
    """核实每个分组及总计包含的原始行数，确保少于 3 行的组绝不被汇总外发给模型。"""
    # 1. 若原计划本身带有 count_rows 指标，直接取对应输出列的行数
    count_metric_ids = {m.id for m in plan.metrics if isinstance(m, CountMetric)}
    if count_metric_ids:
        count_output_ids = {o.id for o in plan.outputs if o.from_ in count_metric_ids}
        col_idx = next(
            (idx for idx, col in enumerate(result.columns) if col.id in count_output_ids),
            None,
        )
        if col_idx is not None:
            counts: list[int] = []
            for r in result.rows:
                try:
                    counts.append(int(r[col_idx]))
                except (TypeError, ValueError):
                    return None, None
            total_cnt: int | None = None
            if result.totals is not None and col_idx < len(result.totals):
                try:
                    total_cnt = int(result.totals[col_idx])
                except (TypeError, ValueError):
                    total_cnt = sum(counts)
            else:
                total_cnt = sum(counts)
            return tuple(counts), total_cnt

    # 2. 原计划未含 count_rows 时，构造一份仅计数的同条件计划核实各组行数
    dim_outputs = [
        Output.model_validate(
            {
                "id": f"ou_d{i}",
                "from": dim.id,
                "role": "dimension",
                "type": "text",
                "label": f"d{i}",
            }
        )
        for i, dim in enumerate(plan.dimensions)
    ]
    cnt_metric = CountMetric(id="mt_rowcnt", agg="count_rows")
    cnt_output = Output.model_validate(
        {
            "id": "ou_rowcnt",
            "from": "mt_rowcnt",
            "role": "metric",
            "type": "integer",
            "label": "rows",
        }
    )
    count_plan = Plan(
        id="pl_rowcnt",
        title="group_row_count",
        mode="aggregate",
        question_ids=[],
        calibers=[],
        source=plan.source,
        base=plan.base,
        lookups=list(plan.lookups),
        rollups=[],
        filters=list(plan.filters),
        dimensions=list(plan.dimensions),
        metrics=[cnt_metric],
        columns=[],
        params=list(plan.params),
        outputs=[*dim_outputs, cnt_output],
        totals=True,
        sort=[],
        limit=plan.limit,
    )
    count_analysis = Analysis.model_validate(
        {
            "schema": ANALYSIS_SCHEMA,
            "timezone": analysis.timezone,
            "calibers": [],
            "plans": [count_plan.to_json()],
        }
    )
    try:
        cnt_res = query_service.run_plan_sync(
            RunRequest(
                analysis=count_analysis,
                plan_id="pl_rowcnt",
                target=target,
                purpose="explore",
                params=params,
            ),
            ctx,
        )
    except Problem:
        return None, None

    dim_count = len(plan.dimensions)
    if dim_count == 0:
        if cnt_res.rows:
            try:
                total_val = int(cnt_res.rows[0][0])
                return (total_val,), total_val
            except (TypeError, ValueError):
                return None, None
        return (), 0

    dim_key_to_cnt: dict[tuple[Any, ...], int] = {}
    for row in cnt_res.rows:
        key = tuple(row[:dim_count])
        try:
            dim_key_to_cnt[key] = int(row[dim_count])
        except (TypeError, ValueError):
            continue

    # 找到主结果中与 plan.dimensions 对应的列位置
    dim_col_indices: list[int] = []
    for dim in plan.dimensions:
        matching_out = next((o.id for o in plan.outputs if o.from_ == dim.id), None)
        idx = (
            next((i for i, c in enumerate(result.columns) if c.id == matching_out), None)
            if matching_out is not None
            else None
        )
        if idx is None:
            return None, None
        dim_col_indices.append(idx)

    resolved: list[int] = []
    for row in result.rows:
        key = tuple(row[i] for i in dim_col_indices)
        resolved.append(dim_key_to_cnt.get(key, 0))
    total_cnt = (
        int(cnt_res.totals[dim_count])
        if cnt_res.totals is not None
        and len(cnt_res.totals) > dim_count
        and cnt_res.totals[dim_count] is not None
        else sum(resolved)
    )
    return tuple(resolved), total_cnt


def _hydrate_confirmed_calibers(board_id: UUID, analysis: Analysis) -> Analysis:
    """把看板中已由用户确认的口径确认记录回填到待执行的分析定义，免去模型记忆确认编号。"""
    if not analysis.calibers:
        return analysis
    latest_by_cal: dict[str, CaliberConfirmation] = {}
    for conf in CaliberConfirmation.objects.filter(board_id=board_id).order_by(
        "caliber_id", "-confirmed_at", "-id"
    ):
        latest_by_cal.setdefault(conf.caliber_id, conf)

    updated_any = False
    raw = analysis.to_json()
    for cal_dict in raw.get("calibers") or ():
        cid = cal_dict.get("id")
        # 业务助手提交的确认凭据不可信，只接受本看板的服务端记录。
        if cal_dict.pop("confirmed", None) is not None:
            updated_any = True
        if cid in latest_by_cal:
            conf = latest_by_cal[cid]
            cal_dict["confirmed"] = CaliberConfirmed(
                confirmation_id=encode_id("confirmation", conf.id),
                clarification_ids=(
                    [encode_id("clarification", conf.clarification_id)]
                    if conf.clarification_id
                    else []
                ),
                basis=dict(conf.basis or {}),
            ).to_json()
            updated_any = True
    return Analysis.model_validate(raw) if updated_any else analysis


def _layout_path(document: str, parts: Sequence[Any]) -> str:
    """过滤动态键和联合分支，禁止把模型输入或底层消息作为纠错内容。"""
    keys = {
        "pages",
        "panels",
        "widgets",
        "id",
        "type",
        "props",
        "title",
        "variant",
        "binding",
        "rows",
        "category",
        "values",
        "columns",
        "value",
        "plan_id",
        "span",
        "schema",
        "plans",
        "calibers",
        "variables",
        "actions",
        "v",
    }
    return ".".join(
        [
            document,
            *(
                str(x)
                for x in parts
                if x in keys or isinstance(x, int) or (str(x).isdigit() and len(str(x)) < 4)
            ),
        ]
    )


def _verified_layout(analysis: Analysis, initial_page: dict[str, Any]) -> PageDoc:
    """从已核对计划的真实输出生成首屏，表格合计沿用查询返回，不在客户端重算。"""
    widgets = []
    for index, plan in enumerate(analysis.plans):
        binding = {"plan_id": plan.id, "rows": "groups"}
        dimensions = [o.id for o in plan.outputs if o.role == "dimension"]
        metrics = [
            o.id for o in plan.outputs if o.role == "metric" and o.type in ("integer", "decimal")
        ]
        if plan.mode == "aggregate" and len(plan.dimensions) == len(dimensions) == 1:
            for start in range(0, len(metrics), 4):
                widgets.append(
                    {
                        "id": f"wg_chart_{index}_{start}",
                        "v": 1,
                        "span": 12,
                        "type": "chart",
                        "props": {"title": plan.title, "variant": "column"},
                        "binding": {
                            **binding,
                            "category": dimensions[0],
                            "values": metrics[start : start + 4],
                        },
                    }
                )
        widgets.append(
            {
                "id": f"wg_table_{index}",
                "v": 1,
                "span": 12,
                "type": "table",
                "props": {"title": plan.title, "page_size": 20},
                "binding": {**binding, "columns": [o.id for o in plan.outputs]},
            }
        )
    page = (initial_page.get("pages") or [{"id": "pg_main", "title": analysis.plans[0].title}])[0]
    return PageDoc.model_validate({**initial_page, "pages": [{**page, "widgets": widgets}]})


# ---------------------------------------------------------------- 业务助手运行时实现
class _WorkerBusinessRuntime:
    """为 ``tao.agent.business`` 提供真实平台库、查询核对与草稿写入能力。"""

    def __init__(
        self,
        *,
        lease: TaskLease,
        conv: Conversation,
        board: Board,
        source: DataSource,
        owner: UserAccount,
    ) -> None:
        self._lease = lease
        self.task_id = lease.task_id
        self.lease_no = lease.lease_no
        self.conversation_id = conv.id
        self.board_id = board.id
        self.source_id = source.id
        self.source_scope: Literal["platform", "personal"] = (
            "personal" if source.scope == "personal" else "platform"
        )
        self.owner_id = owner.id
        self._owner = owner
        self.timezone = source.timezone
        self._verified: dict[str, Analysis] = {}

    def clear_verified(self) -> None:
        """授权范围变化后不能用上一次核验生成布局。"""
        self._verified.clear()

    def check_cancel(self) -> None:
        self._lease.check()

    def record_progress(self) -> None:
        self._lease.record_progress()

    def set_stage(self, stage: str) -> None:
        self._lease.stage(stage)

    def park(
        self, status: Literal["waiting_user", "waiting_admin"], *, stage: str | None = None
    ) -> None:
        self._lease.park(status, stage=stage)

    def create_assistant_message(self) -> tuple[UUID, str]:
        with atomic():
            conv = lock(Conversation, self.conversation_id)
            self._lease.assert_lease_in_tx()
            seq = conv.next_seq
            Conversation.objects.filter(id=conv.id).update(
                next_seq=F("next_seq") + 1, updated_at=Now()
            )
            msg = Message.objects.create(
                conversation_id=conv.id,
                seq=seq,
                role="assistant",
                client_message_id=None,
                task_id=self.task_id,
                status="streaming",
                parts=[],
            )
            return msg.id, encode_id("message", msg.id)

    def finalize_assistant_message(
        self, message_id: UUID, *, status: str, parts: list[dict[str, Any]]
    ) -> None:
        with atomic():
            self._lease.assert_lease_in_tx()
            Message.objects.filter(id=message_id).update(status=status, parts=parts)

    def emit_event(self, message_id: UUID, chunk: dict[str, Any]) -> None:
        self._lease.append_event(message_id, chunk)

    def load_user_messages(self) -> list[UserMessageRecord]:
        return _user_messages(self.conversation_id)

    def load_questions(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for q in QuestionItem.objects.filter(conversation_id=self.conversation_id).order_by(
            "position", "id"
        ):
            cond = q.conditions if isinstance(q.conditions, dict) else {}
            out.append(
                {
                    "id": encode_id("question", q.id),
                    "text": q.original_text,
                    "window": str(cond["window"]) if cond.get("window") is not None else None,
                    "conditions": cond,
                    "status": q.status,
                    "reason": q.status_reason,
                    "plan_ids": list(q.plan_ids or []),
                }
            )
        return out

    def save_questions(self, items: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        with atomic():
            lock(Conversation, self.conversation_id)
            self._lease.assert_lease_in_tx()
            existing = list(
                QuestionItem.objects.filter(conversation_id=self.conversation_id).order_by(
                    "position", "id"
                )
            )
            existing_by_id = {encode_id("question", q.id): q for q in existing}
            max_pos = max((q.position for q in existing), default=0)
            latest_user_msg = (
                Message.objects.filter(conversation_id=self.conversation_id, role="user")
                .order_by("-seq")
                .first()
            )
            if latest_user_msg is None:
                raise Problem("STATE_CONFLICT", "会话缺少用户消息")

            for item in items:
                if not isinstance(item, dict):
                    continue
                q_ref = item.get("id")
                cond = dict(item.get("conditions") or {})
                if item.get("window") is not None:
                    cond["window"] = str(item["window"])
                raw_status = str(item.get("status") or "active")
                status = raw_status if raw_status in _VALID_QUESTION_STATUSES else "active"
                # 完成状态只由已绑定的核验结果推进。
                if status == "answered":
                    status = "active"
                reason = str(item["reason"]) if item.get("reason") is not None else None

                if q_ref and str(q_ref) in existing_by_id:
                    target = existing_by_id[str(q_ref)]
                    # 保留已由用户标记为 excluded 或已 terminated 的问题不被模型篡改
                    if (
                        target.status in ("excluded", "terminated", "answered")
                        or target.status_reason == "AWAITING_LAYOUT"
                    ):
                        continue
                    merged_cond = {**(target.conditions or {}), **cond}
                    QuestionItem.objects.filter(id=target.id).update(
                        conditions=merged_cond,
                        status=status,
                        status_reason=reason,
                        updated_at=Now(),
                    )
                else:
                    text = str(item.get("text") or "").strip()
                    if not text:
                        continue
                    max_pos += 1
                    QuestionItem.objects.create(
                        conversation_id=self.conversation_id,
                        message_id=latest_user_msg.id,
                        position=max_pos,
                        original_text=text,
                        conditions=cond,
                        status=status,
                        status_reason=reason,
                    )
        return self.load_questions()

    def mark_questions_status(
        self,
        question_ids: Sequence[str],
        *,
        status: str,
        reason: str | None = None,
        plan_id: str | None = None,
    ) -> list[dict[str, Any]]:
        uuids = [uid for ref in question_ids if (uid := try_decode_id("question", ref)) is not None]
        if not uuids:
            return self.load_questions()
        with atomic():
            lock(Conversation, self.conversation_id)
            self._lease.assert_lease_in_tx()
            for q in QuestionItem.objects.filter(
                conversation_id=self.conversation_id, id__in=uuids
            ):
                if q.status in ("excluded", "terminated"):
                    continue
                plan_ids = list(q.plan_ids or [])
                if plan_id and plan_id not in plan_ids:
                    plan_ids.append(plan_id)
                QuestionItem.objects.filter(id=q.id).update(
                    status=status,
                    status_reason=reason,
                    plan_ids=plan_ids,
                    updated_at=Now(),
                )
        return self.load_questions()

    def load_open_clarifications(self) -> list[dict[str, Any]]:
        return [
            conv_service.serialize_clarification(c)
            for c in Clarification.objects.filter(
                conversation_id=self.conversation_id, status="open"
            ).order_by("created_at", "id")
        ]

    def load_open_admin_requests(self) -> list[dict[str, Any]]:
        return [
            {
                "id": encode_id("admin_request", r.id),
                "kind": r.kind,
                "ticket_no": int(r.ticket_no),
                "status": r.status,
            }
            for r in AdminRequest.objects.filter(
                task_id=self.task_id, status__in=("open", "deferred")
            ).order_by("created_at", "id")
        ]

    def _build_option_with_server_explanation(
        self, opt: dict[str, Any], full_catalog: catalog_resolve.Catalog | None
    ) -> dict[str, Any]:
        """口径选项若带 ``caliber_spec``，由服务端 ``query.service.explain`` 生成权威计算说明与指纹。"""
        opt_id = str(opt.get("id") or "op_1")
        label = str(opt.get("label") or opt_id)
        caliber_spec = opt.get("caliber_spec")
        if (
            isinstance(caliber_spec, dict)
            and full_catalog is not None
            and isinstance(caliber_spec.get("analysis"), dict)
            and caliber_spec.get("caliber_id")
        ):
            try:
                analysis_obj = Analysis.model_validate(caliber_spec["analysis"])
                exps = query_service.explain(analysis_obj, full_catalog)
                matched = next(
                    (e for e in exps if e.caliber_id == str(caliber_spec["caliber_id"])), None
                )
                if matched is not None:
                    return {
                        "id": opt_id,
                        "label": label,
                        "caliber_id": matched.caliber_id,
                        "plan_ids": list(matched.plan_ids),
                        "basis": dict(matched.basis),
                        "lines": [
                            {"key": line.key, "item": line.item, "text": line.text}
                            for line in matched.lines
                        ],
                    }
            except (ValidationError, Problem):
                pass

        raw_lines = opt.get("lines") or []
        clean_lines = [
            {"item": str(line["item"]), "text": str(line["text"])}
            for line in raw_lines
            if isinstance(line, dict) and line.get("item") and line.get("text")
        ]
        result: dict[str, Any] = {"id": opt_id, "label": label, "lines": clean_lines}
        return result

    def open_clarification(
        self,
        *,
        tool_call_id: str,
        kind: str,
        prompt: str,
        question_ids: Sequence[str],
        options: Sequence[dict[str, Any]],
        free_text: bool,
    ) -> dict[str, Any]:
        source = DataSource.objects.get(id=self.source_id)
        full_catalog = (
            catalog_resolve.load(source.id, source.current_structure_id)
            if source.current_structure_id is not None
            else None
        )
        built_options = [
            self._build_option_with_server_explanation(opt, full_catalog)
            for opt in options
            if isinstance(opt, dict)
        ]
        # 只合并同一份分析、不同指标、均有服务端说明的并列确认。互斥方案仍需单选。
        specs = [opt.get("caliber_spec") for opt in options if isinstance(opt, dict)]
        if (
            kind == "choice"
            and len(built_options) > 1
            and all(opt.get("basis") for opt in built_options)
            and len({opt["caliber_id"] for opt in built_options}) == len(built_options)
            and all(spec["analysis"] == specs[0]["analysis"] for spec in specs)
            and set.intersection(*(set(opt["plan_ids"]) for opt in built_options))
            and not any(opt["id"] == "op_confirm_all" for opt in built_options)
        ):
            built_options.insert(
                0,
                {
                    "id": "op_confirm_all",
                    "label": "确认全部口径（"
                    + "、".join(opt["label"] for opt in built_options)
                    + "）",
                    "lines": [],
                    "confirmations": list(built_options),
                },
            )
        prompt = prompt.replace(r"\n", "\n")
        q_uuids = [
            uid for ref in question_ids if (uid := try_decode_id("question", ref)) is not None
        ]
        with atomic():
            lock(Conversation, self.conversation_id)
            self._lease.assert_lease_in_tx()
            existing = Clarification.objects.filter(
                task_id=self.task_id, tool_call_id=tool_call_id
            ).first()
            if existing is not None:
                clar = existing
            else:
                clar = Clarification.objects.create(
                    conversation_id=self.conversation_id,
                    task_id=self.task_id,
                    tool_call_id=tool_call_id,
                    question_ids=q_uuids,
                    kind=kind,
                    prompt=prompt,
                    options={"options": built_options, "free_text": bool(free_text)},
                    status="open",
                )
            if q_uuids:
                reason = "CALIBER_INPUT_MISSING" if kind == "missing_input" else None
                QuestionItem.objects.filter(
                    conversation_id=self.conversation_id,
                    id__in=q_uuids,
                    status__in=("pending", "active"),
                ).update(status="waiting_user", status_reason=reason, updated_at=Now())
        return conv_service.serialize_clarification(clar)

    def create_admin_request(
        self,
        *,
        kind: str,
        question_ids: Sequence[str],
        reason: str,
        from_table_id: str | None = None,
        to_table_id: str | None = None,
        table_id: str | None = None,
    ) -> dict[str, Any]:
        q_uuids = [
            uid for ref in question_ids if (uid := try_decode_id("question", ref)) is not None
        ]
        t_uuid = decode_id("table", table_id) if table_id else None
        ft_uuid = decode_id("table", from_table_id) if from_table_id else None
        tt_uuid = decode_id("table", to_table_id) if to_table_id else None

        with atomic():
            lock(Conversation, self.conversation_id)
            self._lease.assert_lease_in_tx()
            existing = AdminRequest.objects.filter(
                task_id=self.task_id,
                kind=kind,
                table_id=t_uuid,
                from_table_id=ft_uuid,
                to_table_id=tt_uuid,
            ).first()
            if existing is not None:
                req = existing
            else:
                req = AdminRequest.objects.create(
                    kind=kind,
                    source_id=self.source_id,
                    task_id=self.task_id,
                    question_ids=q_uuids,
                    table_id=t_uuid,
                    from_table_id=ft_uuid,
                    to_table_id=tt_uuid,
                    reason=reason,
                    requested_id=self.owner_id,
                    status="open",
                )
            req = AdminRequest.objects.get(id=req.id)
            if q_uuids:
                q_reason = {
                    "relation": "RELATION_UNCONFIRMED",
                    "business_key": "VERIFICATION_INSUFFICIENT",
                    "structure": "STRUCTURE_CHANGED",
                }.get(kind, "RELATION_UNCONFIRMED")
                QuestionItem.objects.filter(
                    conversation_id=self.conversation_id,
                    id__in=q_uuids,
                    status__in=("pending", "active"),
                ).update(status="waiting_admin", status_reason=q_reason, updated_at=Now())

        return {
            "id": encode_id("admin_request", req.id),
            "kind": req.kind,
            "ticket_no": int(req.ticket_no),
            "message": req.reason,
            "status": req.status,
            "question_ids": [encode_id("question", uid) for uid in (req.question_ids or ())],
        }

    def resolve_value(
        self, *, table_id: str, field_id: str, keyword: str
    ) -> tuple[Literal["none", "exact", "multiple"], list[str]]:
        defs = boards_service.draft_definitions(self.board_id)
        full_catalog = catalog_resolve.load(self.source_id, defs.target.structure_id)
        t_info = full_catalog.tables.get(table_id)
        identity_key = next(
            (
                k
                for k in full_catalog.keys
                if k.table == table_id and k.kind == "identity" and k.decision == "confirmed"
            ),
            None,
        )
        if t_info is None or not t_info.is_open or identity_key is None or not identity_key.fields:
            return "none", []
        probe_plan = Plan(
            id="pl_resolve",
            title="resolve_value",
            mode="aggregate",
            source=PlanSource(
                source_id=encode_id("source", self.source_id),
                structure_id=encode_id("structure", defs.target.structure_id),
            ),
            base=PlanBase(table=table_id, grain=list(identity_key.fields)),
            filters=[FieldFilter(id="ft_val", at="base", field=field_id, op="in", param="pa_val")],
            metrics=[CountMetric(id="mt_cnt", agg="count_rows")],
            params=[MemberParam(id="pa_val", type="member")],
            outputs=[
                Output.model_validate(
                    {
                        "id": "ou_cnt",
                        "from": "mt_cnt",
                        "role": "metric",
                        "type": "integer",
                        "label": "cnt",
                    }
                )
            ],
            limit=10,
        )
        probe_analysis = Analysis.model_validate(
            {
                "schema": ANALYSIS_SCHEMA,
                "timezone": self.timezone,
                "calibers": [],
                "plans": [probe_plan.to_json()],
            }
        )
        ctx = AccessContext(
            actor="agent",
            process="worker",
            user_id=self.owner_id,
            session_epoch=self._owner.session_epoch,
            board_id=self.board_id,
            task_id=self.task_id,
        )
        try:
            vals = query_service.members(
                RunRequest(
                    analysis=probe_analysis,
                    plan_id="pl_resolve",
                    target=defs.target,
                    purpose="members",
                ),
                "pa_val",
                keyword,
                ctx,
            )
        except Problem:
            return "none", []
        if not vals:
            return "none", []
        if len(vals) == 1:
            return "exact", vals
        return "multiple", vals

    def submit_plan(
        self,
        *,
        analysis_raw: dict[str, Any],
        plan_id: str,
        question_ids: Sequence[str],
        params: dict[str, Any] | None,
        catalog: AiCatalog,
    ) -> PlanSubmissionResult:
        _ = question_ids
        try:
            analysis = Analysis.model_validate(analysis_raw)
        except ValidationError as exc:
            # Pydantic 的输入、上下文和消息都可能带原值，联合类型还会生成多条分支错误。
            diagnostics = []
            for err in exc.errors(include_input=False, include_context=False, include_url=False):
                item = {"stage": "schema", "path": plan_path(err["loc"]), "rule": err["type"]}
                if item not in diagnostics:
                    diagnostics.append(item)
                if len(diagnostics) == 6:
                    break
            return PlanSubmissionResult(
                False, plan_id, error_code="PLAN_INVALID", diagnostics=tuple(diagnostics)
            )

        plan = analysis.plan(plan_id)
        if plan is None:
            return PlanSubmissionResult(
                False,
                plan_id,
                error_code="PLAN_INVALID",
                diagnostics=(
                    {"stage": "lookup", "path": "plan_id", "rule": "MUST_MATCH_PLANS_ID"},
                ),
            )
        analysis = _hydrate_confirmed_calibers(self.board_id, analysis)

        defs = boards_service.draft_definitions(self.board_id)
        full_catalog = catalog_resolve.load(self.source_id, defs.target.structure_id)
        issues = query_service.check_analysis(analysis, full_catalog, plan_ids=[plan_id])
        if issues:
            return PlanSubmissionResult(
                ok=False,
                plan_id=plan_id,
                plan_mode=plan.mode,
                error_code=issues[0].rule,
                diagnostics=tuple(
                    {
                        "stage": "check",
                        "path": plan_path(
                            [
                                int(p) if p.isascii() and p.isdigit() and len(p) < 4 else p
                                for p in (issue.path or "").split(".")
                            ]
                        ),
                        "rule": issue.rule,
                    }
                    for issue in issues[:6]
                ),
            )

        ctx = AccessContext(
            actor="agent",
            process="worker",
            user_id=self.owner_id,
            session_epoch=self._owner.session_epoch,
            board_id=self.board_id,
            task_id=self.task_id,
        )
        try:
            q_res = query_service.run_plan_sync(
                RunRequest(
                    analysis=analysis,
                    plan_id=plan_id,
                    target=defs.target,
                    purpose="explore",
                    params=params or {},
                ),
                ctx,
            )
        except Problem as exc:
            raw_exec_id = exc.details.get("execution_id") if isinstance(exc.details, dict) else None
            if not isinstance(raw_exec_id, str) or try_decode_id("execution", raw_exec_id) is None:
                raw_exec_id = None
            ver_status = {
                "VERIFICATION_FAILED": "failed",
                "VERIFICATION_INCONCLUSIVE": "inconclusive",
                "VERIFICATION_INSUFFICIENT": "insufficient",
            }.get(exc.code)
            diagnostics = []
            if exc.code == "PLAN_INVALID":
                details = exc.details if isinstance(exc.details, dict) else {}
                # 只允许已知的编译规则，不能直接转发底层 details 或 message。
                rule = details.get("rule")
                if rule not in ("ENGINE_UNSUPPORTED", "SCOPE_UNSUPPORTED", "FIELD_UNAVAILABLE"):
                    rule = "PLAN_INVALID"
                diagnostics.append(
                    {
                        "stage": "execution",
                        "path": f"analysis.plans.{analysis.plans.index(plan)}",
                        "rule": rule,
                    }
                )
            return PlanSubmissionResult(
                ok=False,
                plan_id=plan_id,
                plan_mode=plan.mode,
                error_code=exc.code,
                diagnostics=tuple(diagnostics),
                execution_id=str(raw_exec_id) if raw_exec_id else None,
                verification_status=ver_status,
            )
        except Exception:  # noqa: BLE001
            # 源库底层异常（可能携带未开放列名或堆栈）绝不外发给模型，统一折算为错误代码
            return PlanSubmissionResult(
                ok=False,
                plan_id=plan_id,
                plan_mode=plan.mode,
                error_code="SOURCE_UNAVAILABLE",
            )

        self._verified[plan_id] = analysis
        exec_ref = encode_id("execution", q_res.execution_id)
        referenced_fields = _extract_plan_field_refs(analysis, plan)
        grouped_by_bk = _is_grouped_by_business_key(plan, full_catalog)

        group_row_counts: tuple[int, ...] | None = None
        total_row_count: int | None = None
        if (
            catalog.model_data_level == "aggregates"
            and plan.mode == "aggregate"
            and not grouped_by_bk
        ):
            group_row_counts, total_row_count = _resolve_group_counts(
                analysis=analysis,
                plan=plan,
                target=defs.target,
                params=params or {},
                ctx=ctx,
                result=q_res,
            )

        cols_meta = tuple({"id": c.id, "label": c.label, "type": c.type} for c in q_res.columns)
        metric_outputs = [o for o in plan.outputs if o.role == "metric"]
        primary_outputs = tuple(
            {
                "output_id": o.id,
                "rows": "total" if (plan.totals and not plan.dimensions) else "groups",
            }
            for o in (metric_outputs or list(plan.outputs[:1]))
        )
        return PlanSubmissionResult(
            ok=True,
            plan_id=plan_id,
            plan_mode=plan.mode,
            execution_id=exec_ref,
            verification_status="passed",
            columns=cols_meta,
            rows=list(q_res.rows),
            totals=list(q_res.totals) if q_res.totals is not None else None,
            referenced_field_ids=referenced_fields,
            grouped_by_business_key=grouped_by_bk,
            group_row_counts=group_row_counts,
            total_row_count=total_row_count,
            primary_outputs=primary_outputs,
        )

    def edit_page(
        self,
        *,
        expected_revision: int | None,
        analysis_raw: dict[str, Any] | None,
        page_raw: dict[str, Any] | None,
        interaction_raw: dict[str, Any] | None,
    ) -> EditPageResult:
        document = "page"
        draft = BoardDraft.objects.get(board_id=self.board_id)
        rev = expected_revision if expected_revision is not None else int(draft.revision)
        old_sigs = _widget_signatures(draft.page)
        try:
            if analysis_raw is None and page_raw is None and interaction_raw is None:
                # 默认布局仅用于空白初稿，已有编辑、交互或计划不能被隐式覆盖。
                if (
                    not self._verified
                    or old_sigs
                    or draft.analysis.get("plans")
                    or draft.analysis.get("calibers")
                    or len(draft.page.get("pages", [])) > 1
                    or draft.page.get("panels")
                ):
                    return EditPageResult(
                        False,
                        error_code="VALIDATION_FAILED",
                        rule="EXPLICIT_PAGE_REQUIRED",
                        path="page",
                    )
                if len({a.timezone for a in self._verified.values()}) != 1:
                    return EditPageResult(
                        False,
                        error_code="VALIDATION_FAILED",
                        rule="TIMEZONE_CONFLICT",
                        path="analysis.timezone",
                    )
                plans = []
                calibers = {}
                for pid, verified in self._verified.items():
                    target = verified.plan(pid)
                    assert target is not None
                    plans.append(target.to_json())
                    for binding in target.calibers:
                        cal = verified.caliber(binding.caliber_id)
                        if cal is None or calibers.setdefault(cal.id, cal) != cal:
                            return EditPageResult(
                                False,
                                error_code="VALIDATION_FAILED",
                                rule="CALIBER_CONFLICT",
                                path="analysis.calibers",
                            )
                analysis_raw = {
                    "schema": "tao.analysis/1.0",
                    "timezone": verified.timezone,
                    "plans": plans,
                    "calibers": [c.to_json() for c in calibers.values()],
                }
                page_raw = _verified_layout(
                    Analysis.model_validate(analysis_raw), draft.page
                ).to_json()
            document = "analysis"
            a_obj = Analysis.model_validate(analysis_raw) if analysis_raw is not None else None
            document = "page"
            p_obj = PageDoc.model_validate(page_raw) if page_raw is not None else None
            document = "interaction"
            i_obj = (
                Interaction.model_validate(interaction_raw) if interaction_raw is not None else None
            )
            if a_obj is not None:
                a_obj = _hydrate_confirmed_calibers(self.board_id, a_obj)
            eff_a = a_obj if a_obj is not None else upgrade.load_analysis(draft.analysis)
            eff_p = p_obj if p_obj is not None else upgrade.load_page(draft.page)
            eff_i = i_obj if i_obj is not None else upgrade.load_interaction(draft.interaction)
            checked = def_check.check_definitions(eff_a, eff_p, eff_i)
            if checked.issues:
                issue = checked.issues[0]
                return EditPageResult(
                    False,
                    error_code="VALIDATION_FAILED",
                    rule=issue.rule,
                    path=_layout_path(issue.document, issue.path.split(".")),
                )
            bound = {
                w.binding.plan_id
                for page in eff_p.pages
                for w in page.widgets
                if getattr(w, "binding", None)
            }
            for pid, verified in self._verified.items():
                if (
                    pid not in bound
                    or eff_a.timezone != verified.timezone
                    or eff_a.plan(pid) != verified.plan(pid)
                ):
                    return EditPageResult(
                        False,
                        error_code="VALIDATION_FAILED",
                        rule="BIND_VERIFIED_PLAN",
                        path="page.pages.widgets.binding",
                    )
                if any(
                    eff_a.caliber(b.caliber_id) != verified.caliber(b.caliber_id)
                    for b in verified.plan(pid).calibers
                ):
                    return EditPageResult(
                        False,
                        error_code="VALIDATION_FAILED",
                        rule="CALIBER_CHANGED",
                        path="analysis.calibers",
                    )
            updated = boards_service.write_draft(
                self.board_id,
                expected_revision=rev,
                by="agent",
                analysis=a_obj,
                page=p_obj,
                interaction=i_obj,
            )
        except ValidationError as exc:
            err = exc.errors(include_input=False, include_context=False, include_url=False)[0]
            return EditPageResult(
                False,
                error_code="VALIDATION_FAILED",
                rule=err["type"],
                path=_layout_path(document, err["loc"]),
            )
        except Problem as exc:
            return EditPageResult(ok=False, error_code=exc.code)

        new_sigs = _widget_signatures(updated.page)
        changed = [wid for wid, sig in new_sigs.items() if old_sigs.get(wid) != sig]
        return EditPageResult(
            ok=True,
            revision=int(updated.revision),
            widget_ids=tuple(changed),
            bound_plans=tuple(bound),
        )

    def get_calibers_and_draft_summary(
        self,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None, int | None]:
        draft = BoardDraft.objects.filter(board_id=self.board_id).first()
        if draft is None:
            return [], None, None
        raw_a = draft.analysis if isinstance(draft.analysis, dict) else {}
        raw_p = draft.page if isinstance(draft.page, dict) else {}
        # 仅返回基于编号的轻量摘要，绝不携带未授权名称或数据值
        calibers_summary: list[dict[str, Any]] = []
        for cal in raw_a.get("calibers") or ():
            if not isinstance(cal, dict):
                continue
            calibers_summary.append(
                {
                    "id": cal.get("id"),
                    "confirmed": cal.get("confirmed") is not None,
                    "aggregate": cal.get("aggregate"),
                }
            )
        plans_summary = [
            {
                "id": p.get("id"),
                "mode": p.get("mode"),
                "base_table": (p.get("base") or {}).get("table")
                if isinstance(p.get("base"), dict)
                else None,
                "field_refs": sorted(_FIELD_REF_RE.findall(str(p))),
            }
            for p in (raw_a.get("plans") or ())
            if isinstance(p, dict)
        ]
        widgets_summary = [
            {
                "id": w.get("id"),
                "type": w.get("type"),
                "plan_id": (w.get("binding") or {}).get("plan_id")
                if isinstance(w.get("binding"), dict)
                else None,
            }
            for w in _widget_signatures(raw_p).values()
        ]
        return (
            calibers_summary,
            {
                "revision": int(draft.revision),
                "plans": plans_summary,
                "widgets": widgets_summary,
            },
            int(draft.revision),
        )


# ---------------------------------------------------------------- 数据源助手运行时实现
class _WorkerSourceHelperRuntime:
    """为 ``tao.agent.source_helper`` 提供仅限于候选登记与受限验证的受控回调。"""

    def __init__(
        self,
        *,
        lease: TaskLease,
        conv: Conversation,
        source: DataSource,
        owner: UserAccount,
    ) -> None:
        self._lease = lease
        self.task_id = lease.task_id
        self.lease_no = lease.lease_no
        self.conversation_id = conv.id
        self.source_id = source.id
        self.owner_id = owner.id
        self._actor = CurrentUser(
            id=owner.id,
            login_name=owner.login_name,
            display_name=owner.display_name,
            role=owner.role,
            session_epoch=owner.session_epoch,
        )

    def check_cancel(self) -> None:
        self._lease.check()

    def record_progress(self) -> None:
        self._lease.record_progress()

    def set_stage(self, stage: str) -> None:
        self._lease.stage(stage)

    def create_assistant_message(self) -> tuple[UUID, str]:
        with atomic():
            conv = lock(Conversation, self.conversation_id)
            self._lease.assert_lease_in_tx()
            seq = conv.next_seq
            Conversation.objects.filter(id=conv.id).update(
                next_seq=F("next_seq") + 1, updated_at=Now()
            )
            msg = Message.objects.create(
                conversation_id=conv.id,
                seq=seq,
                role="assistant",
                client_message_id=None,
                task_id=self.task_id,
                status="streaming",
                parts=[],
            )
            return msg.id, encode_id("message", msg.id)

    def finalize_assistant_message(
        self, message_id: UUID, *, status: str, parts: list[dict[str, Any]]
    ) -> None:
        with atomic():
            self._lease.assert_lease_in_tx()
            Message.objects.filter(id=message_id).update(status=status, parts=parts)

    def emit_event(self, message_id: UUID, chunk: dict[str, Any]) -> None:
        self._lease.append_event(message_id, chunk)

    def load_user_messages(self) -> list[UserMessageRecord]:
        return _user_messages(self.conversation_id)

    def propose_relations(
        self, candidates: Sequence[dict[str, Any]]
    ) -> tuple[list[str], str | None]:
        """登记候选关系（仅登记为待确认，绝不确认）。"""
        created_ids: list[str] = []
        for cand in candidates:
            try:
                from_tid = decode_id("table", str(cand["from_table_id"]))
                to_tid = decode_id("table", str(cand["to_table_id"]))
                pairs = [
                    (
                        decode_id("field", str(p["from_field_id"])),
                        decode_id("field", str(p["to_field_id"])),
                    )
                    for p in cand["pairs"]
                ]
                detail = catalog_decisions.create_relation(
                    self._actor,
                    self.source_id,
                    scope="platform",
                    from_table_id=from_tid,
                    to_table_id=to_tid,
                    pairs=pairs,
                )
                created_ids.append(str(detail["id"]))
            except Problem as exc:
                return created_ids, exc.code
        return created_ids, None

    def probe_relation(self, relation_id: str) -> str | None:
        """执行受限验证并把统计写入管理界面；对模型只返回 ``None``（成功）或错误代码。"""
        try:
            rel_uuid = decode_id("relation", relation_id)
            target_info = catalog_decisions.prepare_relation_probe(self._actor, rel_uuid)
            stat = query_service.match_stats(
                Target(
                    source_id=target_info.source_id,
                    structure_id=target_info.structure_id,
                    file_version_id=target_info.file_version_id,
                ),
                target_info.pairs,
                samples=5,
            )
            catalog_decisions.record_relation_probe(
                self._actor,
                rel_uuid,
                stat=stat,
                types_match=target_info.types_match,
                samples=stat.samples,
            )
            return None
        except Problem as exc:
            return exc.code


# ---------------------------------------------------------------- 入口与恢复七项复验
def _resume_unblocked_questions(conv_id: UUID, lease: TaskLease) -> None:
    """唤醒任务时把已无未答追问或未处理待办的等待中问题恢复为 ``active``。"""
    with atomic():
        lock(Conversation, conv_id)
        lease.assert_lease_in_tx()
        blocked_by_user: set[UUID] = {
            qid
            for qids in Clarification.objects.filter(
                conversation_id=conv_id, status="open"
            ).values_list("question_ids", flat=True)
            for qid in (qids or ())
        }
        blocked_by_admin: set[UUID] = {
            qid
            for qids in AdminRequest.objects.filter(
                task_id=lease.task_id, status__in=("open", "deferred")
            ).values_list("question_ids", flat=True)
            for qid in (qids or ())
        }
        for q in QuestionItem.objects.filter(
            conversation_id=conv_id, status__in=("waiting_user", "waiting_admin")
        ):
            if q.status == "waiting_user" and q.id not in blocked_by_user:
                QuestionItem.objects.filter(id=q.id).update(
                    status="active", status_reason=None, updated_at=Now()
                )
            elif q.status == "waiting_admin" and q.id not in blocked_by_admin:
                QuestionItem.objects.filter(id=q.id).update(
                    status="active", status_reason=None, updated_at=Now()
                )


def handle_business_turn(run: TaskRun) -> dict[str, Any]:
    """``business_turn`` 任务入口：执行七项恢复复验后运行业务助手内核。"""
    lease = _as_lease(run)
    lease.check()
    if lease.conversation_id is None:
        raise Problem("VALIDATION_FAILED", "对话任务缺少会话编号")

    conv = Conversation.objects.filter(id=lease.conversation_id).first()
    if conv is None or conv.kind != "business" or conv.board_id is None:
        raise Problem("NOT_FOUND")

    owner = UserAccount.objects.filter(id=conv.owner_id).first()
    if owner is None or not owner.is_active:
        # 账号停用：保持等待，资产交接后按接收人身份继续
        lease.park("waiting_user", stage=None)
        return {"status": "waiting_user", "reason": "ACCOUNT_DISABLED"}

    board = Board.objects.filter(id=conv.board_id).first()
    if board is None or board.owner_id != owner.id or board.archived_at is not None:
        _cancel_task_now(lease)

    source = DataSource.objects.filter(id=conv.source_id, deleted_at__isnull=True).first()
    if source is None:
        raise Problem("NOT_FOUND")
    if source.status == "maintenance":
        raise Problem("SOURCE_PAUSED")
    if source.current_structure_id is None:
        raise Problem("STRUCTURE_CHANGED", "数据源还没有可用结构")

    # 复验来源授权：收回则终止全部未完成问题并结束本轮
    if not catalog_resolve.has_grant(source.id, owner.id):
        with atomic():
            lock(Conversation, conv.id)
            lease.assert_lease_in_tx()
            QuestionItem.objects.filter(
                conversation_id=conv.id,
                status__in=("pending", "active", "waiting_user", "waiting_admin"),
            ).update(status="terminated", status_reason="ACCESS_REVOKED", updated_at=Now())
        _append_system_message(conv.id, lease.task_id, "来源访问权限已收回，本轮未完成问题已终止。")
        return {"status": "finished", "reason": "ACCESS_REVOKED"}

    if not conv_service.has_ai_scope(source.id):
        lease.fail("AI_SCOPE_EMPTY")
        return {"status": "failed", "error_code": "AI_SCOPE_EMPTY"}

    model = aiconfig_service.resolve_effective_model(
        conv.model_id, requested_effort=conv.reasoning_effort
    )
    if model is None:
        # 配置层面无可用模型或模型已被停用：直接落 failed 保留断点，用户换模型后可重试
        lease.fail("MODEL_UNAVAILABLE")
        return {"status": "failed", "error_code": "MODEL_UNAVAILABLE"}

    _resume_unblocked_questions(conv.id, lease)
    runtime = _WorkerBusinessRuntime(
        lease=lease,
        conv=conv,
        board=board,
        source=source,
        owner=owner,
    )
    return business_agent.run_business_turn(runtime, model=model)


def handle_admin_turn(run: TaskRun) -> dict[str, Any]:
    """``admin_turn`` 任务入口：复验管理员身份与 AI 范围后运行数据源助手内核。"""
    lease = _as_lease(run)
    lease.check()
    if lease.conversation_id is None:
        raise Problem("VALIDATION_FAILED", "管理对话任务缺少会话编号")

    conv = Conversation.objects.filter(id=lease.conversation_id).first()
    if conv is None or conv.kind != "admin" or conv.closed_at is not None:
        _cancel_task_now(lease)
        raise TaskStopped  # pragma: no cover

    owner = UserAccount.objects.filter(id=conv.owner_id).first()
    if owner is None or not owner.is_active or owner.role != "admin":
        # 管理会话所有者不再是启用的管理员时立即取消任务
        _cancel_task_now(lease)
        raise TaskStopped  # pragma: no cover

    source = DataSource.objects.filter(
        id=conv.source_id, scope="platform", deleted_at__isnull=True
    ).first()
    if source is None:
        raise Problem("NOT_FOUND")
    if source.status == "maintenance":
        raise Problem("SOURCE_PAUSED")
    if source.current_structure_id is None:
        raise Problem("STRUCTURE_CHANGED", "数据源还没有可用结构")

    if not conv_service.has_ai_scope(source.id):
        lease.fail("AI_SCOPE_EMPTY")
        return {"status": "failed", "error_code": "AI_SCOPE_EMPTY"}

    model = aiconfig_service.resolve_effective_model(
        conv.model_id, requested_effort=conv.reasoning_effort
    )
    if model is None:
        lease.fail("MODEL_UNAVAILABLE")
        return {"status": "failed", "error_code": "MODEL_UNAVAILABLE"}

    runtime = _WorkerSourceHelperRuntime(
        lease=lease,
        conv=conv,
        source=source,
        owner=owner,
    )
    return helper_agent.run_source_helper_turn(runtime, model=model)


def handle(run: TaskRun) -> dict[str, Any]:
    """按任务类型分派业务对话或数据源助手任务。"""
    if run.kind == "business_turn":
        return handle_business_turn(run)
    if run.kind == "admin_turn":
        return handle_admin_turn(run)
    raise Problem("VALIDATION_FAILED", f"不支持的对话任务类型：{run.kind}")
