"""模型供应商、可用模型配置与调用记录的读写服务。

遵循模块导入边界：本模块位于 ``tao.aiconfig`` 层，不导入 ``tao.accounts``、``tao.tasks`` 或模型 SDK；
所有管理员写入在事务内按 ``user_account → model_provider → model_entry`` 加锁并同步写入审计。
密钥以供应商 UUID 为 AAD 经 AES-256-GCM 加密存库，任何对外响应只返回 ``has_key``。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from django.db import IntegrityError
from django.db.models.functions import Now

from tao.aiconfig.models import ModelCall, ModelEntry, ModelProvider
from tao.aiconfig.validation import (
    validate_effort,
    validate_protocol,
    validate_provider_url,
    validate_reasoning_levels,
)
from tao.audit import service as audit
from tao.common import crypto
from tao.common.db import atomic, lock, lock_many, rows
from tao.common.errors import Problem
from tao.common.ids import encode_id, new_uuid

_CHECK_STATES = frozenset({"untested", "passed", "failed"})


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    """仅供 Worker ``agent.outbound`` 使用的供应商连接配置，``repr`` 屏蔽密钥。"""

    provider_id: UUID
    name: str
    protocol: str
    base_url: str
    api_key: str | None
    default_effort: str
    is_enabled: bool

    def __repr__(self) -> str:
        return (
            f"ProviderConfig(provider_id={self.provider_id!r}, name={self.name!r}, "
            f"protocol={self.protocol!r}, base_url={self.base_url!r}, "
            f"api_key={'***' if self.api_key else None!r}, is_enabled={self.is_enabled!r})"
        )


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    """已校验且可用的运行模型及其供应商配置。"""

    entry: ModelEntry
    provider: ModelProvider
    config: ProviderConfig
    effective_effort: str


@dataclass(frozen=True, slots=True)
class RemoteModelSpec:
    """从远端供应商拉取到的单个模型描述。"""

    model_name: str
    display_name: str | None = None
    context_window: int | None = None
    reasoning_levels: tuple[str, ...] = ()


# ---------------------------------------------------------------- 内部辅助
def _assert_actor_active(actor_id: UUID) -> None:
    """在当前事务内对操作人账号加共享锁并核验其处于启用状态。"""
    found = rows("SELECT is_active FROM user_account WHERE id = %s FOR SHARE", [actor_id])
    if not found or not found[0]["is_active"]:
        raise Problem("ACCOUNT_DISABLED")


def _clean_name(value: str, *, field: str, max_len: int) -> str:
    cleaned = (value or "").strip()
    if not cleaned or len(cleaned) > max_len:
        raise Problem("VALIDATION_FAILED", f"{field}不能为空且长度不能超过 {max_len}")
    return cleaned


def _serialize_model(entry: ModelEntry) -> dict[str, Any]:
    """序列化单个供应商模型（``ProviderModel``），不含任何密钥或内部状态。"""
    return {
        "id": encode_id("model", entry.id),
        "model_name": entry.model_name,
        "display_name": entry.display_name,
        "is_enabled": entry.is_enabled,
        "is_default": entry.is_default,
        "context_window": entry.context_window,
        "reasoning_levels": list(entry.reasoning_levels or []),
        "default_effort": entry.default_effort,
        "checks": {
            "chat": entry.chat_check,
            "tools": entry.tools_check,
            "structured": entry.structured_check,
            "checked_at": entry.checked_at,
            "latency_ms": entry.check_latency_ms,
            "error_code": entry.check_error_code,
        },
    }


def _serialize_provider(provider: ModelProvider, models: Sequence[ModelEntry]) -> dict[str, Any]:
    """序列化供应商及名下模型（``ModelProviderDetail``），密钥只返回 ``has_key``。"""
    return {
        "id": encode_id("provider", provider.id),
        "name": provider.name,
        "protocol": provider.protocol,
        "base_url": provider.base_url,
        "has_key": provider.key_ciphertext is not None,
        "is_enabled": provider.is_enabled,
        "default_effort": provider.default_effort,
        "models_fetched_at": provider.models_fetched_at,
        "revision": provider.row_version,
        "models": [_serialize_model(m) for m in models],
    }


def _is_unique_violation(exc: IntegrityError, constraint_name: str) -> bool:
    diag = getattr(exc.__cause__, "diag", None)
    return diag is not None and diag.constraint_name == constraint_name


def _decrypt_provider_key(provider: ModelProvider) -> str | None:
    if provider.key_ciphertext is None or provider.key_nonce is None or not provider.key_version:
        return None
    try:
        raw = crypto.unseal(
            bytes(provider.key_ciphertext),
            bytes(provider.key_nonce),
            provider.key_version,
            aad=provider.id.bytes,
        )
    except ValueError:
        raise Problem("INTERNAL", "无法解密模型供应商密钥，请重新填写并保存") from None
    return raw.decode("utf-8")


# ---------------------------------------------------------------- 业务侧与管理侧查询
def list_models() -> dict[str, Any]:
    """列出业务侧与助手可选用的模型：仅含模型自身和所属供应商均启用的条目，合并默认推理强度。"""
    entries = list(
        ModelEntry.objects.select_related("provider")
        .filter(is_enabled=True, provider__is_enabled=True)
        .order_by("-is_default", "provider__name", "display_name", "id")
    )
    items = [
        {
            "id": encode_id("model", entry.id),
            "display_name": entry.display_name,
            "provider_name": entry.provider.name,
            "is_default": entry.is_default,
            "reasoning_levels": list(entry.reasoning_levels or []),
            "default_effort": (
                entry.default_effort
                if entry.default_effort is not None
                else entry.provider.default_effort
            ),
            "context_window": entry.context_window,
        }
        for entry in entries
    ]
    return {"items": items, "next_cursor": None}


def list_providers() -> dict[str, Any]:
    """列出全部模型供应商及各自名下模型。"""
    providers = list(ModelProvider.objects.all().order_by("created_at", "id"))
    entries = list(
        ModelEntry.objects.all().order_by("-is_default", "display_name", "model_name", "id")
    )
    by_provider: dict[UUID, list[ModelEntry]] = {}
    for entry in entries:
        by_provider.setdefault(entry.provider_id, []).append(entry)
    return {
        "items": [_serialize_provider(p, by_provider.get(p.id, ())) for p in providers],
        "next_cursor": None,
    }


def get_provider(provider_id: UUID) -> ModelProvider:
    """按编号读取供应商，不存在抛 404。"""
    provider = ModelProvider.objects.filter(id=provider_id).first()
    if provider is None:
        raise Problem("NOT_FOUND")
    return provider


def get_model(model_id: UUID) -> ModelEntry:
    """按编号读取模型条目（预取所属供应商），不存在抛 404。"""
    entry = ModelEntry.objects.select_related("provider").filter(id=model_id).first()
    if entry is None:
        raise Problem("NOT_FOUND")
    return entry


# ---------------------------------------------------------------- 供应商与模型管理
def create_provider(
    actor_id: UUID,
    *,
    name: str,
    protocol: str,
    base_url: str,
    api_key: str | None = None,
    is_enabled: bool = False,
    default_effort: str = "off",
) -> dict[str, Any]:
    """新增模型供应商，校验协议与 SSRF 白名单，密钥按供应商 UUID 加密存库。"""
    clean_name = _clean_name(name, field="供应商名称", max_len=60)
    clean_protocol = validate_protocol(protocol)
    clean_url = validate_provider_url(base_url)
    clean_effort = validate_effort(default_effort)

    provider_id = new_uuid()
    ciphertext: bytes | None = None
    nonce: bytes | None = None
    key_version: str | None = None
    if api_key is not None:
        sealed = crypto.seal(api_key.encode("utf-8"), aad=provider_id.bytes)
        ciphertext, nonce, key_version = sealed.ciphertext, sealed.nonce, sealed.key_version

    with atomic():
        _assert_actor_active(actor_id)
        try:
            with atomic():
                provider = ModelProvider.objects.create(
                    id=provider_id,
                    name=clean_name,
                    protocol=clean_protocol,
                    base_url=clean_url,
                    key_ciphertext=ciphertext,
                    key_nonce=nonce,
                    key_version=key_version,
                    is_enabled=bool(is_enabled),
                    default_effort=clean_effort,
                    row_version=1,
                    created_id=actor_id,
                )
        except IntegrityError as exc:
            if _is_unique_violation(exc, "model_provider_uq1"):
                raise Problem("STATE_CONFLICT", "已存在同名的模型供应商") from None
            raise

        audit.record(
            "model_provider.create",
            target_kind="provider",
            target_id=provider.id,
            actor_id=actor_id,
            detail={
                "name": provider.name,
                "protocol": provider.protocol,
                "is_enabled": provider.is_enabled,
                "has_key": ciphertext is not None,
            },
        )
        return _serialize_provider(provider, ())


def update_provider(
    actor_id: UUID,
    provider_id: UUID,
    *,
    expected_revision: int,
    name: str | None = None,
    protocol: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    is_enabled: bool | None = None,
    default_effort: str | None = None,
) -> dict[str, Any]:
    """更新供应商配置（带 ``If-Match`` 修订号校验）。默认模型所在的供应商不能直接停用。"""
    clean_name = _clean_name(name, field="供应商名称", max_len=60) if name is not None else None
    clean_protocol = validate_protocol(protocol) if protocol is not None else None
    clean_url = validate_provider_url(base_url) if base_url is not None else None
    clean_effort = validate_effort(default_effort) if default_effort is not None else None

    with atomic():
        _assert_actor_active(actor_id)
        provider = lock(ModelProvider, provider_id)
        if provider.row_version != expected_revision:
            raise Problem(
                "REVISION_CONFLICT",
                "供应商配置已被修改，请重新加载",
                details={"revision": provider.row_version},
            )

        if is_enabled is False and provider.is_enabled:
            if ModelEntry.objects.filter(provider_id=provider.id, is_default=True).exists():
                raise Problem(
                    "STATE_CONFLICT",
                    "默认模型所在的供应商不能直接停用，请先改选其他默认模型",
                )

        updates: dict[str, Any] = {
            "row_version": provider.row_version + 1,
            "updated_at": Now(),
        }
        changed_fields: list[str] = []
        if clean_name is not None and clean_name != provider.name:
            updates["name"] = clean_name
            changed_fields.append("name")
        if clean_protocol is not None and clean_protocol != provider.protocol:
            updates["protocol"] = clean_protocol
            changed_fields.append("protocol")
        if clean_url is not None and clean_url != provider.base_url:
            updates["base_url"] = clean_url
            changed_fields.append("base_url")
        if api_key is not None:
            sealed = crypto.seal(api_key.encode("utf-8"), aad=provider.id.bytes)
            updates["key_ciphertext"] = sealed.ciphertext
            updates["key_nonce"] = sealed.nonce
            updates["key_version"] = sealed.key_version
            changed_fields.append("api_key")
        if is_enabled is not None and is_enabled != provider.is_enabled:
            updates["is_enabled"] = is_enabled
            changed_fields.append("is_enabled")
        if clean_effort is not None and clean_effort != provider.default_effort:
            updates["default_effort"] = clean_effort
            changed_fields.append("default_effort")

        try:
            with atomic():
                ModelProvider.objects.filter(id=provider.id).update(**updates)
        except IntegrityError as exc:
            if _is_unique_violation(exc, "model_provider_uq1"):
                raise Problem("STATE_CONFLICT", "已存在同名的模型供应商") from None
            raise

        refreshed = ModelProvider.objects.get(id=provider.id)
        audit.record(
            "model_provider.update",
            target_kind="provider",
            target_id=refreshed.id,
            actor_id=actor_id,
            detail={
                "name": refreshed.name,
                "changed_fields": changed_fields,
                "is_enabled": refreshed.is_enabled,
                "has_key": refreshed.key_ciphertext is not None,
            },
        )
        entries = list(
            ModelEntry.objects.filter(provider_id=refreshed.id).order_by(
                "-is_default", "display_name", "model_name", "id"
            )
        )
        return _serialize_provider(refreshed, entries)


def create_model(
    actor_id: UUID,
    provider_id: UUID,
    *,
    model_name: str,
    display_name: str | None = None,
    context_window: int | None = None,
    reasoning_levels: Sequence[str] | None = None,
) -> dict[str, Any]:
    """在指定供应商下手动添加模型。新增模型默认未启用，须通过能力检测后再启用。"""
    clean_model_name = _clean_name(model_name, field="模型名称", max_len=200)
    clean_display_name = (
        _clean_name(display_name, field="显示名称", max_len=200)
        if display_name is not None
        else clean_model_name
    )
    if context_window is not None and context_window < 1:
        raise Problem("VALIDATION_FAILED", "上下文容量必须大于 0")
    clean_levels = validate_reasoning_levels(reasoning_levels)

    with atomic():
        _assert_actor_active(actor_id)
        provider = lock(ModelProvider, provider_id, share=True)
        try:
            with atomic():
                entry = ModelEntry.objects.create(
                    provider_id=provider.id,
                    model_name=clean_model_name,
                    display_name=clean_display_name,
                    is_enabled=False,
                    is_default=False,
                    context_window=context_window,
                    reasoning_levels=clean_levels,
                )
        except IntegrityError as exc:
            if _is_unique_violation(exc, "model_entry_uq1"):
                raise Problem("STATE_CONFLICT", "该供应商下已存在同名模型") from None
            raise

        audit.record(
            "model_entry.create",
            target_kind="model",
            target_id=entry.id,
            actor_id=actor_id,
            detail={"name": entry.display_name, "model_name": entry.model_name},
        )
        return _serialize_model(entry)


def update_model(
    actor_id: UUID,
    model_id: UUID,
    *,
    fields_set: set[str],
    display_name: str | None = None,
    is_enabled: bool | None = None,
    is_default: Literal[True] | None = None,
    default_effort: str | None = None,
    context_window: int | None = None,
    reasoning_levels: Sequence[str] | None = None,
) -> dict[str, Any]:
    """启停模型、调整推理档位或设为默认模型。

    门禁规则：
    - 工具调用与结构化输出任一项未 ``passed``，不允许启用（409）；
    - 对话、工具调用、结构化输出三项未全部 ``passed``，不允许设为默认（409）；
    - 设为默认时自动取消原默认模型；默认模型不能直接停用（409）。
    """
    clean_display = (
        _clean_name(display_name, field="显示名称", max_len=200)
        if display_name is not None
        else None
    )
    clean_levels = (
        validate_reasoning_levels(reasoning_levels) if reasoning_levels is not None else None
    )
    effort_specified = "default_effort" in fields_set
    clean_effort = validate_effort(default_effort) if default_effort is not None else None
    ctx_specified = "context_window" in fields_set
    if context_window is not None and context_window < 1:
        raise Problem("VALIDATION_FAILED", "上下文容量必须大于 0")

    preview = ModelEntry.objects.filter(id=model_id).first()
    if preview is None:
        raise Problem("NOT_FOUND")

    with atomic():
        _assert_actor_active(actor_id)
        lock(ModelProvider, preview.provider_id, share=True)

        # 设为默认时按 ID 顺序锁住原默认模型与目标模型，避免并发切换默认死锁或撞唯一索引
        to_lock: set[UUID] = {model_id}
        if is_default is True:
            prev_default_id = (
                ModelEntry.objects.filter(is_default=True).values_list("id", flat=True).first()
            )
            if prev_default_id is not None:
                to_lock.add(prev_default_id)
        locked = {m.id: m for m in lock_many(ModelEntry, to_lock)}
        entry = locked.get(model_id)
        if entry is None:
            raise Problem("NOT_FOUND")

        if is_enabled is False and (entry.is_default or is_default is True):
            raise Problem("STATE_CONFLICT", "默认模型不能直接停用，请先改选其他默认模型")

        # 设为默认时须三项检测全通过，且自动保证启用状态
        if is_default is True:
            if not (
                entry.chat_check == "passed"
                and entry.tools_check == "passed"
                and entry.structured_check == "passed"
            ):
                raise Problem("STATE_CONFLICT", "三项能力检测全部通过后才能设为默认模型")
            target_enabled = True
            target_default = True
        else:
            target_enabled = is_enabled if is_enabled is not None else entry.is_enabled
            target_default = entry.is_default

        if target_enabled:
            if entry.tools_check != "passed" or entry.structured_check != "passed":
                raise Problem(
                    "STATE_CONFLICT",
                    "工具调用和结构化输出检测均通过后才能启用给助手",
                )

        if target_default and not entry.is_default:
            ModelEntry.objects.filter(is_default=True).exclude(id=entry.id).update(
                is_default=False, updated_at=Now()
            )

        updates: dict[str, Any] = {
            "is_enabled": target_enabled,
            "is_default": target_default,
            "updated_at": Now(),
        }
        if clean_display is not None:
            updates["display_name"] = clean_display
        if clean_levels is not None:
            updates["reasoning_levels"] = clean_levels
        if effort_specified:
            updates["default_effort"] = clean_effort
        if ctx_specified:
            updates["context_window"] = context_window

        ModelEntry.objects.filter(id=entry.id).update(**updates)
        refreshed = ModelEntry.objects.get(id=entry.id)

        audit.record(
            "model_entry.update",
            target_kind="model",
            target_id=refreshed.id,
            actor_id=actor_id,
            detail={
                "name": refreshed.display_name,
                "is_enabled": refreshed.is_enabled,
                "is_default": refreshed.is_default,
            },
        )
        return _serialize_model(refreshed)


# ---------------------------------------------------------------- Worker 与出口辅助
def get_provider_for_outbound(provider_id: UUID) -> ProviderConfig:
    """读取并解密供应商连接配置，仅供 ``tao.agent.outbound`` 与 ``tao.agent.probe`` 调用。"""
    provider = get_provider(provider_id)
    return ProviderConfig(
        provider_id=provider.id,
        name=provider.name,
        protocol=provider.protocol,
        base_url=provider.base_url,
        api_key=_decrypt_provider_key(provider),
        default_effort=provider.default_effort,
        is_enabled=provider.is_enabled,
    )


def resolve_effective_model(
    model_id: UUID | None,
    *,
    requested_effort: str | None = None,
) -> ResolvedModel | None:
    """解析会话当前实际使用的启用模型与有效推理强度；无可用或已被停用返回 ``None``。"""
    if model_id is not None:
        entry = (
            ModelEntry.objects.select_related("provider")
            .filter(id=model_id, is_enabled=True, provider__is_enabled=True)
            .first()
        )
    else:
        entry = (
            ModelEntry.objects.select_related("provider")
            .filter(is_default=True, is_enabled=True, provider__is_enabled=True)
            .first()
        )
    if entry is None:
        return None
    provider = entry.provider
    config = ProviderConfig(
        provider_id=provider.id,
        name=provider.name,
        protocol=provider.protocol,
        base_url=provider.base_url,
        api_key=_decrypt_provider_key(provider),
        default_effort=provider.default_effort,
        is_enabled=provider.is_enabled,
    )
    levels = list(entry.reasoning_levels or [])
    candidate_effort = (
        requested_effort
        if requested_effort is not None
        else (entry.default_effort if entry.default_effort is not None else provider.default_effort)
    )
    if levels and candidate_effort in levels:
        effective_effort = candidate_effort
    elif not levels:
        effective_effort = "off"
    else:
        effective_effort = "off"
    return ResolvedModel(
        entry=entry,
        provider=provider,
        config=config,
        effective_effort=effective_effort,
    )


def apply_fetched_models(
    provider_id: UUID,
    remote_models: Sequence[RemoteModelSpec],
    *,
    actor_id: UUID | None = None,
) -> dict[str, Any]:
    """把远端拉取的模型列表合入平台库：新增模型默认未启用，已有模型配置全部保留。"""
    with atomic():
        provider = lock(ModelProvider, provider_id)
        existing_names = set(
            ModelEntry.objects.filter(provider_id=provider.id).values_list("model_name", flat=True)
        )
        added = 0
        seen: set[str] = set()
        for spec in remote_models:
            raw_name = (spec.model_name or "").strip()
            if not raw_name or len(raw_name) > 200 or raw_name in seen:
                continue
            seen.add(raw_name)
            if raw_name in existing_names:
                continue
            disp = (spec.display_name or raw_name).strip()[:200] or raw_name
            ctx_win = (
                spec.context_window
                if spec.context_window is not None and spec.context_window > 0
                else None
            )
            levels = validate_reasoning_levels(spec.reasoning_levels)
            ModelEntry.objects.create(
                provider_id=provider.id,
                model_name=raw_name,
                display_name=disp,
                is_enabled=False,
                is_default=False,
                context_window=ctx_win,
                reasoning_levels=levels,
            )
            added += 1

        ModelProvider.objects.filter(id=provider.id).update(
            models_fetched_at=Now(), updated_at=Now()
        )
        total = ModelEntry.objects.filter(provider_id=provider.id).count()
        audit.record(
            "model_provider.fetch_models",
            target_kind="provider",
            target_id=provider.id,
            actor_kind="user" if actor_id is not None else "system",
            actor_id=actor_id,
            detail={"name": provider.name, "added": added, "total": total},
        )
        return {
            "provider_id": encode_id("provider", provider.id),
            "added": added,
            "total": total,
        }


def record_model_checks(
    model_id: UUID,
    *,
    chat: str,
    tools: str,
    structured: str,
    latency_ms: int | None,
    error_code: str | None,
    actor_id: UUID | None = None,
) -> dict[str, Any]:
    """写回模型的三项能力检测结果、耗时与错误码。"""
    for value in (chat, tools, structured):
        if value not in _CHECK_STATES:
            raise Problem("VALIDATION_FAILED", f"非法检测状态：{value}")
    with atomic():
        entry = lock(ModelEntry, model_id)
        ModelEntry.objects.filter(id=entry.id).update(
            chat_check=chat,
            tools_check=tools,
            structured_check=structured,
            checked_at=Now(),
            check_latency_ms=latency_ms,
            check_error_code=error_code,
            updated_at=Now(),
        )
        audit.record(
            "model_entry.check",
            target_kind="model",
            target_id=entry.id,
            actor_kind="user" if actor_id is not None else "system",
            actor_id=actor_id,
            detail={
                "name": entry.display_name,
                "chat": chat,
                "tools": tools,
                "structured": structured,
                "latency_ms": latency_ms,
                **({"reason": error_code} if error_code else {}),
            },
        )
        return {
            "model_id": encode_id("model", entry.id),
            "chat": chat,
            "tools": tools,
            "structured": structured,
            "latency_ms": latency_ms,
            "error_code": error_code,
        }


def record_model_call(
    *,
    task_id: UUID,
    model_id: UUID,
    purpose: Literal["turn", "capability_check"],
    status: Literal["succeeded", "failed", "cancelled", "blocked"],
    error_code: str | None = None,
    context_refs: Sequence[str] = (),
    ai_scope_epoch: int | None = None,
    input_tokens: int | None = None,
    cached_tokens: int | None = None,
    output_tokens: int | None = None,
    duration_ms: int | None = None,
) -> UUID:
    """追加一条 ``model_call`` 审计记录。缺失用量存 ``None``，绝不估算伪造。"""
    call = ModelCall.objects.create(
        task_id=task_id,
        model_id=model_id,
        purpose=purpose,
        status=status,
        error_code=error_code,
        context_refs=sorted(set(context_refs)),
        ai_scope_epoch=ai_scope_epoch,
        input_tokens=input_tokens,
        cached_tokens=cached_tokens,
        output_tokens=output_tokens,
        duration_ms=duration_ms,
    )
    return call.id
