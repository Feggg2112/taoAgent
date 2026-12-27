"""模型列表获取与三项能力检测任务（``kind = "model_probe"``）。

本模块位于 Worker 顶层，不直接导入任何 HTTP 或模型 SDK，通过 ``tao.agent.probe`` 委托唯一出口执行：
- ``input.action == "fetch_models"``：拉取供应商模型清单，新模型默认未启用，已有配置不变；
- ``input.action == "check"``：依次检测对话、工具调用、结构化输出并写回检测状态与耗时。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from tao.agent import probe as agent_probe
from tao.common.errors import Problem
from tao.common.ids import decode_id
from tao.tasks.registry import TaskRun


def _decode_ref(kind: str, value: Any) -> UUID:
    if isinstance(value, UUID):
        return value
    if not value:
        raise Problem("VALIDATION_FAILED", f"任务缺少 {kind} 编号")
    return decode_id(kind, str(value))


def handle(run: TaskRun) -> dict[str, Any]:
    """``model_probe`` 任务总入口：按 ``input.action`` 分派 ``fetch_models`` 或 ``check``。"""
    payload = run.input or {}
    action = payload.get("action")
    actor_id = getattr(run, "created_by", None)

    if action == "fetch_models":
        provider_id = _decode_ref("provider", payload.get("provider_id"))
        return agent_probe.run_fetch_models(
            provider_id,
            actor_id=actor_id,
            check_cancel=run.check,
            set_stage=run.stage,
        )

    if action == "check":
        model_id = _decode_ref("model", payload.get("model_id"))
        return agent_probe.run_check_model(
            model_id,
            task_id=run.task_id,
            actor_id=actor_id,
            check_cancel=run.check,
            set_stage=run.stage,
        )

    raise Problem("VALIDATION_FAILED", f"不支持的 model_probe 动作：{action}")
