"""模型供应商、模型和能力检测的接口，见《04 模型与助手 · 接口》。

Web 不含模型 SDK，也访问不到模型地址，获取列表和检测都只新增后台任务，由 Worker 执行。
"""

from typing import Annotated

from django.http import HttpRequest, HttpResponse
from ninja import Header, Router

from tao.accounts import service as accounts_service
from tao.aiconfig import service as aiconfig_service
from tao.api import deps
from tao.api.deps import admin_auth, set_etag, user_auth
from tao.api.schemas.common import Page, Problem, TaskRef
from tao.api.schemas.models import (
    ModelOption,
    ModelProviderCreate,
    ModelProviderDetail,
    ModelProviderUpdate,
    ProviderModel,
    ProviderModelCreate,
    ProviderModelUpdate,
)
from tao.common.db import atomic
from tao.common.ids import decode_id, encode_id
from tao.tasks import service as tasks_service

router = Router(tags=["models"])

#: 声明成可以省略，缺少时才能由 ``deps.if_match`` 返回 428，而不是笼统的 422
IfMatch = Annotated[
    str | None,
    Header(alias="If-Match", description="必填，供应商的 revision。缺少返回 428，不符返回 412"),
]


@router.get(
    "/models",
    auth=user_auth,
    operation_id="list_models",
    summary="可以选用的模型",
    response={200: Page[ModelOption], 401: Problem},
)
def list_models(request: HttpRequest):
    """只列出管理员启用、且供应商也启用的模型。一次返回全部，``next_cursor`` 总是空。"""
    return aiconfig_service.list_models()


@router.get(
    "/admin/model-providers",
    auth=admin_auth,
    operation_id="list_model_providers",
    summary="全部供应商和它们的模型",
    response={200: Page[ModelProviderDetail], frozenset({401, 403}): Problem},
)
def list_model_providers(request: HttpRequest):
    """密钥只返回是否已设置。一次返回全部，``next_cursor`` 总是空。"""
    return aiconfig_service.list_providers()


@router.post(
    "/admin/model-providers",
    auth=admin_auth,
    operation_id="create_model_provider",
    summary="添加供应商",
    response={201: ModelProviderDetail, frozenset({401, 403, 409, 422}): Problem},
)
def create_model_provider(request: HttpRequest, response: HttpResponse, body: ModelProviderCreate):
    """名称重复返回 409。协议不对，或私网地址不在部署方的白名单内，返回 422。"""
    detail = aiconfig_service.create_provider(
        request.auth.id,
        name=body.name,
        protocol=body.protocol,
        base_url=body.base_url,
        api_key=body.api_key.get_secret_value() if body.api_key is not None else None,
        is_enabled=body.is_enabled,
        default_effort=body.default_effort,
    )
    set_etag(response, detail["revision"])
    return 201, detail


@router.patch(
    "/admin/model-providers/{id}",
    auth=admin_auth,
    operation_id="update_model_provider",
    summary="修改供应商，重新填写密钥，启停",
    response={200: ModelProviderDetail, frozenset({401, 403, 404, 409, 412, 422, 428}): Problem},
)
def update_model_provider(
    request: HttpRequest,
    response: HttpResponse,
    id: str,
    body: ModelProviderUpdate,
    if_match: IfMatch = None,
):
    """默认模型所在的供应商不能直接停用，返回 409，要先改选其他默认模型。"""
    _ = if_match
    expected = deps.if_match(request)
    detail = aiconfig_service.update_provider(
        request.auth.id,
        decode_id("provider", id),
        expected_revision=expected,
        name=body.name,
        protocol=body.protocol,
        base_url=body.base_url,
        api_key=body.api_key.get_secret_value() if body.api_key is not None else None,
        is_enabled=body.is_enabled,
        default_effort=body.default_effort,
    )
    set_etag(response, detail["revision"])
    return detail


@router.post(
    "/admin/model-providers/{id}/fetch-models",
    auth=admin_auth,
    operation_id="fetch_provider_models",
    summary="从供应商获取模型列表",
    response={202: TaskRef, frozenset({401, 403, 404, 409}): Problem},
)
def fetch_provider_models(request: HttpRequest, id: str):
    """后台任务，进度用 ``GET /tasks/{id}`` 查询。新获取的模型都没有启用，已有的设置不变。"""
    provider_id = decode_id("provider", id)
    with atomic():
        accounts_service.assert_active(request.auth.id)
        provider = aiconfig_service.get_provider(provider_id)
        task = tasks_service.enqueue(
            "model_probe",
            created_by=request.auth.id,
            input={
                "action": "fetch_models",
                "provider_id": encode_id("provider", provider.id),
            },
        )
    return 202, {"task_id": encode_id("task", task.id)}


@router.post(
    "/admin/model-providers/{id}/models",
    auth=admin_auth,
    operation_id="create_provider_model",
    summary="手动添加模型",
    response={201: ProviderModel, frozenset({401, 403, 404, 409, 422}): Problem},
)
def create_provider_model(request: HttpRequest, id: str, body: ProviderModelCreate):
    """同一供应商下已有同名模型时返回 409。"""
    created = aiconfig_service.create_model(
        request.auth.id,
        decode_id("provider", id),
        model_name=body.model_name,
        display_name=body.display_name,
        context_window=body.context_window,
        reasoning_levels=body.reasoning_levels,
    )
    return 201, created


@router.patch(
    "/admin/models/{id}",
    auth=admin_auth,
    operation_id="update_provider_model",
    summary="启停模型，调整推理强度，设为默认",
    response={200: ProviderModel, frozenset({401, 403, 404, 409, 422}): Problem},
)
def update_provider_model(request: HttpRequest, id: str, body: ProviderModelUpdate):
    """检测没有通过就启用或设为默认，以及直接停用默认模型，都返回 409。"""
    return aiconfig_service.update_model(
        request.auth.id,
        decode_id("model", id),
        fields_set=set(body.model_fields_set),
        display_name=body.display_name,
        is_enabled=body.is_enabled,
        is_default=body.is_default,
        default_effort=body.default_effort,
        context_window=body.context_window,
        reasoning_levels=body.reasoning_levels,
    )


@router.post(
    "/admin/models/{id}/checks",
    auth=admin_auth,
    operation_id="check_provider_model",
    summary="检测对话、工具调用和结构化输出",
    response={202: TaskRef, frozenset({401, 403, 404, 409}): Problem},
)
def check_provider_model(request: HttpRequest, id: str):
    """后台任务，结束后从供应商列表读取三项结果。没有启用的模型也可以检测。"""
    model_id = decode_id("model", id)
    with atomic():
        accounts_service.assert_active(request.auth.id)
        entry = aiconfig_service.get_model(model_id)
        task = tasks_service.enqueue(
            "model_probe",
            created_by=request.auth.id,
            input={
                "action": "check",
                "model_id": encode_id("model", entry.id),
            },
        )
    return 202, {"task_id": encode_id("task", task.id)}
