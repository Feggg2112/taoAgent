"""模型列表拉取与能力检测的助手侧编排。

不直接导入任何 HTTP 或模型 SDK，全部远端通信均委托给 ``tao.agent.outbound``，
结果写回委托给 ``tao.aiconfig.service``。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from tao.agent import outbound
from tao.aiconfig import service as aiconfig_service


def run_fetch_models(
    provider_id: UUID,
    *,
    actor_id: UUID | None = None,
    check_cancel: Callable[[], None] | None = None,
    set_stage: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """拉取指定供应商的模型列表并合入平台库（新模型默认未启用，已有配置不变）。"""
    if check_cancel is not None:
        check_cancel()
    if set_stage is not None:
        set_stage("fetching_models")
    config = aiconfig_service.get_provider_for_outbound(provider_id)
    remote_models = outbound.fetch_models_remote(config)

    if check_cancel is not None:
        check_cancel()
    if set_stage is not None:
        set_stage("saving_models")
    return aiconfig_service.apply_fetched_models(
        provider_id,
        remote_models,
        actor_id=actor_id,
    )


def run_check_model(
    model_id: UUID,
    *,
    task_id: UUID,
    actor_id: UUID | None = None,
    check_cancel: Callable[[], None] | None = None,
    set_stage: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """对指定模型依次执行对话、工具调用与结构化输出三项检测并写回结果。"""
    if check_cancel is not None:
        check_cancel()
    if set_stage is not None:
        set_stage("checking_capabilities")
    entry = aiconfig_service.get_model(model_id)
    config = aiconfig_service.get_provider_for_outbound(entry.provider_id)
    result = outbound.run_capability_checks(
        config,
        entry,
        task_id=task_id,
        on_step=check_cancel,
    )

    if check_cancel is not None:
        check_cancel()
    if set_stage is not None:
        set_stage("saving_checks")
    return aiconfig_service.record_model_checks(
        model_id,
        chat=result.chat,
        tools=result.tools,
        structured=result.structured,
        latency_ms=result.latency_ms,
        error_code=result.error_code,
        actor_id=actor_id,
    )
