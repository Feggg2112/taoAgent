"""把真实模型请求与工具调用映射为公开进展，不复制模型原文、参数、编号或异常。"""

import os
import re
import time
from collections.abc import Callable
from typing import Any

# 标题和摘要均为平台常量。未知工具名可能来自模型输入，绝不直接展示。
_TOOLS = {
    "search_catalog": ("搜索目录", "已在可用范围内搜索表和字段。"),
    "describe_tables": ("查看表结构", "已读取可用字段和确认过的关系。"),
    "resolve_value": ("核对筛选值", "已检查筛选条件是否匹配。"),
    "update_questions": ("整理问题", "已记录待处理的问题和条件。"),
    "ask_user": ("请求确认", "已生成确认卡，请在对话中选择或补充。"),
    "request_relation": ("登记待办", "已提交需要负责人处理的事项。"),
    "submit_plan": ("执行分析", "取数及独立核对通过，画布状态以草稿写入结果为准。"),
    "edit_page": ("更新画布", "已校验并写入画布草稿。"),
    "inspect_structure": ("查看数据结构", "已检查授权范围内的表和关系。"),
    "explain_field": ("查看字段说明", "已查看可用字段的说明。"),
    "propose_relations": ("提出关联建议", "已登记候选关系，仍需人工确认。"),
    "probe_relation": ("核对关联", "已执行关联检查，详情请在管理界面查看。"),
    "draft_correction": ("整理修正建议", "已准备修正建议，尚未修改设置。"),
}


def _details(action: str | None, args: dict[str, Any]) -> list[str]:
    lines = []
    if action in _TOOLS:
        lines.append(f"工具 {action}")
    for key in ("auto_layout", "free_text", "expected_revision", "limit"):
        value = args.get(key)
        if (key in ("auto_layout", "free_text") and isinstance(value, bool)) or (
            key in ("expected_revision", "limit") and type(value) is int and 0 <= value <= 1000000
        ):
            lines.append(f"{key}={value}")
    for key in ("table_ids", "options", "questions"):
        if isinstance(args.get(key), list):
            lines.append(f"{key} 数量 {len(args[key])}")
    return lines


def _result_details(payload: dict[str, Any]) -> list[str]:
    lines = []
    for key in (
        "tables",
        "fields",
        "relations",
        "outputs",
        "questions",
        "candidate_ids",
        "widget_ids",
        "matches",
    ):
        if isinstance(payload.get(key), (list, tuple)):
            lines.append(f"返回 {key} 数量 {len(payload[key])}")
    code = payload.get("error_code")
    if code in (
        "PLAN_INVALID",
        "PLAN_RETRY_LIMIT",
        "CALIBER_UNCONFIRMED",
        "VALIDATION_FAILED",
        "NOT_FOUND",
        "REVISION_CONFLICT",
        "MODEL_INPUT_BLOCKED",
    ):
        lines.append(f"错误 {code}")
        for item in (payload.get("diagnostics") or [payload])[:3]:
            path = item.get("path")
            if isinstance(path, str) and re.fullmatch(
                r"(?:analysis|plan_id|page|expected_revision|options)(?:[.](?:[0-9]{1,5}|plans|outputs|id|label|type|fields|widgets|bindings|caliber_id|expr|measures|dimensions|filters|source|table_id|field_id|group_by|calibers))*",
                path,
            ):
                lines.append(f"位置 {path}")
    return lines


_PRIVATE = re.compile(
    r"<[/]?(?:think(?:ing)?|reasoning|analysis|system|developer)\b|"
    r"\b(?:authorization|reasoning_content|thinking_signature|internal_prompt|developer_message)\b|"
    r"AUTHORIZED_(?:CATALOG|CONTEXT)|system prompt|系统提示|开发者提示|"
    r"(?i:bearer\s|sk-[a-z\d_-]{8,}|api[_ -]?key|password|access_token|签名|密钥|密码|"
    r"\b(?:tb|fd|cl|sr)_[a-z\d]{20,}|[a-z\d+/=_-]{40,})",
    re.I,
)


class ProcessTrace:
    """编号仅在这条消息中递增，同一次请求的结束事件覆盖开始事件。"""

    def __init__(self, emit: Callable[[dict[str, Any]], None]) -> None:
        self.emit = emit
        self.debug = os.environ.get("DJANGO_SETTINGS_MODULE") == "tao.settings.test" or (
            os.environ.get("TAO_DB_HOST") == "127.0.0.1" and bool(os.environ.get("TAO_LOCAL_GRANT"))
        )
        self.index = 0
        self.text_index = 0
        self.stage = "understanding"
        self.allow_note: Callable[[str], bool] = lambda _: True

    def publish(self, text: str | None, parts: list[dict[str, Any]]) -> None:
        """仅接收公开正文，每段独立编号，过程摘要始终与正文分离。"""
        if not text:
            return
        if _PRIVATE.search(text):
            text = "这段回复包含受保护的内容，已隐藏。"
        self.text_index += 1
        key = f"t{self.text_index}"
        self.emit({"type": "text-start", "id": key})
        self.emit({"type": "text-delta", "id": key, "delta": text})
        self.emit({"type": "text-end", "id": key})
        parts.append({"type": "text", "text": text})

    def run[T](self, action: str | None, fn: Callable[..., T], **kwargs: Any) -> T:
        """记录实际调用的起止。只从结果读取状态，不把事件注入模型上下文。"""
        self.index += 1
        key = f"pr_{self.index}"
        model = action is None
        title, summary = (
            ("处理对话", "模型请求已返回。")
            if model
            else _TOOLS.get(action, ("工具请求", "已处理工具请求。"))
        )

        details = _details(action, kwargs["tc"].args if "tc" in kwargs else {})
        if model:
            details.append("函数 " + fn.__qualname__)
        stages = [self.stage] if model else []
        if "set_stage" in kwargs:
            original = kwargs["set_stage"]

            def record(stage: str) -> None:
                original(stage)
                stages.append(stage)
                self.stage = stage

            kwargs["set_stage"] = record
        notes: list[str] = []

        def update(state: str, note: str) -> None:
            data: dict[str, Any] = {
                "kind": "progress" if model else "tool",
                "title": title,
                "state": state,
                "summary": note,
            }
            if notes:
                data["notes"] = notes
            if self.debug:
                debug = details.copy()
                if stages:
                    debug.append("阶段 " + " → ".join(stages))
                if state != "running":
                    debug.append(f"耗时 {round((time.monotonic() - start) * 1000)} ms")
                data["debug"] = debug
            self.emit({"type": "data-process", "id": key, "data": data})

        update("running", "已发送对话请求，正在等待模型响应。" if model else "正在等待工具返回。")
        start = time.monotonic()
        try:
            result = fn(**kwargs)
        except Exception:
            update("failed", "本次请求未能完成。")
            raise
        if model:
            combined = "".join(result.public_notes)
            if combined and self.allow_note(combined) and not _PRIVATE.search(combined):
                notes = list(result.public_notes)
            details.append(f"请求工具数量 {len(result.tool_calls)}")
            update(
                "succeeded",
                "模型已请求调用工具。"
                if result.tool_calls
                else "已收到模型回复，正在检查回复内容。",
            )
            return result
        payload = result[0] if isinstance(result, tuple) else result
        details.extend(_result_details(payload))
        failed = (
            bool(payload.get("error_code"))
            or payload.get("ok") is False
            or payload.get("verified") is False
        )
        if failed:
            summary = {
                "PLAN_INVALID": "计划未通过校验，需要修正定义或绑定。",
                "CALIBER_UNCONFIRMED": "计算口径尚需确认。",
                "PLAN_RETRY_LIMIT": "已停止重复提交。",
                "VALIDATION_FAILED": "提交的内容未通过校验。",
            }.get(payload.get("error_code"), "本次操作未能完成。")
        elif payload.get("status") in ("not_found", "no_match") or payload.get("message"):
            summary = "没有找到可用的匹配项。"
        elif payload.get("status") == "ambiguous_ask_user":
            summary = "存在多个匹配项，请在确认卡中选择。"
        update("failed" if failed else "succeeded", summary)
        return result
