"""数据目录、业务标识、关系与开放范围的接口，对应《03 数据目录与关系》。

``/admin`` 下只处理平台来源，传入个人文件的编号返回 404。``/my`` 下只认当前所有者。
业务目录不返回候选关系和未开放的内容，也不提示隐藏了多少。
登记业务标识和关系时要在来源里统计是否唯一，与受限验证一样声明为 ``async``。
"""

from typing import Annotated, Literal
from uuid import UUID

from asgiref.sync import sync_to_async
from django.http import HttpRequest, HttpResponse
from ninja import Header, Query, Router

from tao.accounts.service import CurrentUser, assert_active
from tao.api import deps
from tao.api.deps import admin_auth, set_etag, user_auth
from tao.api.schemas.catalog import (
    AccessPolicyApplied,
    AccessPolicyPreview,
    AccessPolicyUpdate,
    AdminFieldDetail,
    AdminFieldUpdate,
    AdminRequestItem,
    AdminTableDetail,
    AdminTableUpdate,
    BusinessKeyCreate,
    BusinessKeyDetail,
    CatalogSourceItem,
    CatalogView,
    IdentifyRequest,
    MyAccessPolicyUpdate,
    RelationCreate,
    RelationDecision,
    RelationDetail,
    RelationProbeResult,
    RelationsConfirmed,
)
from tao.api.schemas.common import Page, Problem, TaskRef
from tao.catalog import admin_view, business_view, decisions, policy
from tao.catalog.models import CatalogTable
from tao.common.db import atomic, lock
from tao.common.errors import Problem as DomainProblem
from tao.common.ids import decode_id, encode_id
from tao.common.limits import PAGE_DEFAULT, PAGE_MAX
from tao.query import service as query_service
from tao.query.types import Target
from tao.sources.models import DataSource
from tao.tasks import service as tasks_service
from tao.tasks.models import Task

router = Router(tags=["catalog"])

Limit = Annotated[int, Query(PAGE_DEFAULT, ge=1, le=PAGE_MAX)]
Cursor = Annotated[str | None, Query(None)]
Search = Annotated[str | None, Query(None, max_length=100, description="按表名、字段名和注释搜索")]
# 声明成可空，缺少时由 deps 返回 428，而不是笼统的格式错误
IfMatch = Annotated[
    str | None,
    Header(None, alias="If-Match", description="必填，读取时 ETag 里的修订号。缺少返回 428"),
]

_ACTIVE_TASK_STATUSES = ("queued", "running", "waiting_user", "waiting_admin")


def _problems(*statuses: int) -> dict[int, type[Problem]]:
    """声明错误状态码，结构统一为 ``Problem``。"""
    return dict.fromkeys(statuses, Problem)


async def _create_business_key_common(
    actor: CurrentUser,
    table_id: UUID,
    payload: BusinessKeyCreate,
    *,
    scope: Literal["platform", "personal"],
) -> tuple[int, dict]:
    """平台来源与个人文件共用的业务标识补录流程：先校验，事务外统计，再入库。"""
    target_table_id = (
        decode_id("table", payload.target_table_id) if payload.target_table_id else None
    )
    columns = [
        (
            decode_id("field", c.field_id),
            decode_id("field", c.target_field_id) if c.target_field_id else None,
        )
        for c in payload.columns
    ]
    prep = await sync_to_async(decisions.prepare_business_key_target)(
        actor,
        table_id,
        scope=scope,
        kind=payload.kind,
        target_table_id=target_table_id,
        columns=columns,
    )
    target = Target(
        source_id=prep.source_id,
        structure_id=prep.structure_id,
        file_version_id=prep.file_version_id,
    )
    if payload.kind == "identity":
        stats = await sync_to_async(query_service.key_stats)(
            target, prep.table_ref, [list(prep.field_refs)]
        )
        stat = stats[0] if stats else None
    else:
        stat = await sync_to_async(query_service.match_stats)(
            target, list(prep.pairs or ()), samples=0
        )
    detail = await sync_to_async(decisions.create_business_key)(
        actor,
        table_id,
        scope=scope,
        kind=payload.kind,
        target_table_id=target_table_id,
        columns=columns,
        stat=stat,
    )
    return 201, detail


async def _create_relation_common(
    actor: CurrentUser,
    source_id: UUID,
    payload: RelationCreate,
    *,
    scope: Literal["platform", "personal"],
) -> tuple[int, dict]:
    """平台来源与个人文件共用的关系补录流程：事务外判断两侧唯一性与匹配率，再入库。"""
    from_table_id = decode_id("table", payload.from_table)
    to_table_id = decode_id("table", payload.to_table)
    pairs = [
        (decode_id("field", k.from_field), decode_id("field", k.to_field)) for k in payload.keys
    ]
    replaces_id = decode_id("relation", payload.replaces_id) if payload.replaces_id else None

    prep = await sync_to_async(decisions.prepare_relation_target)(
        actor,
        source_id,
        scope=scope,
        from_table_id=from_table_id,
        to_table_id=to_table_id,
        pairs=pairs,
        replaces_id=replaces_id,
    )
    target = Target(
        source_id=prep.source_id,
        structure_id=prep.structure_id,
        file_version_id=prep.file_version_id,
    )
    from_stats = await sync_to_async(query_service.key_stats)(
        target, prep.from_table_ref, [list(prep.from_field_refs)]
    )
    to_stats = await sync_to_async(query_service.key_stats)(
        target, prep.to_table_ref, [list(prep.to_field_refs)]
    )
    from_unique = from_stats[0].unique if from_stats else None
    to_unique = to_stats[0].unique if to_stats else None
    if from_unique is False and to_unique is False:
        raise DomainProblem("VALIDATION_FAILED", "两侧键列均不唯一，多对多关系不能登记")

    match_pairs = (
        [(tf, ff) for ff, tf in prep.pairs]
        if (from_unique is True and to_unique is False)
        else list(prep.pairs)
    )
    sampled = False
    match_stat = None
    if prep.both_allow_sampling:
        match_stat = await sync_to_async(query_service.match_stats)(target, match_pairs, samples=0)
        sampled = True

    detail = await sync_to_async(decisions.create_relation)(
        actor,
        source_id,
        scope=scope,
        from_table_id=from_table_id,
        to_table_id=to_table_id,
        pairs=pairs,
        replaces_id=replaces_id,
        from_unique=from_unique,
        to_unique=to_unique,
        match_stat=match_stat,
        sampled=sampled,
    )
    return 201, detail


# ---------------------------------------------------------------- 业务目录
@router.get(
    "/sources",
    auth=user_auth,
    operation_id="list_sources",
    summary="我能用的来源",
    response={200: Page[CatalogSourceItem], **_problems(401, 422)},
)
def list_sources(request: HttpRequest, limit: Limit, cursor: Cursor):
    """已授权的平台来源和自己名下的文件。管理员也按本人的授权。"""
    items, next_cursor = business_view.list_sources(request.auth, cursor=cursor, limit=limit)
    return {"items": items, "next_cursor": next_cursor}


@router.get(
    "/sources/{source_id}/catalog",
    auth=user_auth,
    operation_id="get_source_catalog",
    summary="权限内的表、字段和关系",
    response={200: CatalogView, **_problems(401, 404, 422)},
)
def get_source_catalog(request: HttpRequest, source_id: str, q: Search):
    """一次返回全部，不分页。没有授权与来源不存在同样返回 404。维护中仍可以看。"""
    return business_view.get_catalog(request.auth, decode_id("source", source_id), q=q)


# ---------------------------------------------------------------- 表和字段
@router.get(
    "/admin/sources/{id}/tables",
    auth=admin_auth,
    operation_id="list_source_tables",
    summary="平台来源的全部表和字段",
    response={200: Page[AdminTableDetail], **_problems(401, 403, 404, 422)},
)
def list_source_tables(request: HttpRequest, response: HttpResponse, id: str, q: Search):
    """对象树和全局关系图要用全部的表，所以一次返回，``next_cursor`` 恒为空。

    响应头 ``ETag`` 是来源的修订号，保存开放范围时带回。
    """
    items, revision = admin_view.list_tables(decode_id("source", id), q=q)
    set_etag(response, revision)
    return {"items": items, "next_cursor": None}


@router.patch(
    "/admin/tables/{id}",
    auth=admin_auth,
    operation_id="update_table",
    summary="改表的显示名和每行含义",
    response={200: AdminTableDetail, **_problems(401, 403, 404, 422)},
)
def update_table(request: HttpRequest, id: str, payload: AdminTableUpdate):
    """立即生效，不影响开放范围。"""
    return admin_view.update_table(
        request.auth,
        decode_id("table", id),
        fields_set=set(payload.model_fields_set),
        name=payload.name,
        row_meaning=payload.row_meaning,
    )


@router.patch(
    "/admin/fields/{id}",
    auth=admin_auth,
    operation_id="update_field",
    summary="改字段的显示名、时间含义和金额单位",
    response={200: AdminFieldDetail, **_problems(401, 403, 404, 422)},
)
def update_field(request: HttpRequest, id: str, payload: AdminFieldUpdate):
    """立即生效，不影响开放范围。"""
    return admin_view.update_field(
        request.auth,
        decode_id("field", id),
        fields_set=set(payload.model_fields_set),
        name=payload.name,
        time_basis=payload.time_basis,
        unit_code=payload.unit_code,
        unit_exponent=payload.unit_exponent,
    )


@router.post(
    "/admin/sources/{id}/identify",
    auth=admin_auth,
    operation_id="identify_source",
    summary="识别业务标识和关系",
    response={202: TaskRef, **_problems(401, 403, 404, 409, 422)},
)
def identify_source(request: HttpRequest, id: str, payload: IdentifyRequest):
    """只识别选中的表。还没读取结构，或已有识别任务在进行，返回 409。"""
    source_id = decode_id("source", id)
    table_uuids = list(dict.fromkeys(decode_id("table", tid) for tid in payload.table_ids))
    with atomic():
        assert_active(request.auth.id)
        source = lock(DataSource, source_id)
        if source.deleted_at is not None or source.scope != "platform":
            raise DomainProblem("NOT_FOUND")
        if source.current_structure_id is None:
            raise DomainProblem("STATE_CONFLICT", "数据源还没有读取结构")
        valid_count = CatalogTable.objects.filter(
            source_id=source_id, id__in=table_uuids, is_missing=False
        ).count()
        if valid_count != len(table_uuids):
            raise DomainProblem("VALIDATION_FAILED", "包含不属于该来源或已缺失的表")
        if Task.objects.filter(
            source_id=source_id,
            kind="introspect",
            status__in=_ACTIVE_TASK_STATUSES,
            input__action="identify",
        ).exists():
            raise DomainProblem("STATE_CONFLICT", "该来源已有识别任务在进行")
        task = tasks_service.enqueue(
            "introspect",
            created_by=request.auth.id,
            source_id=source_id,
            input={
                "action": "identify",
                "table_ids": [encode_id("table", tid) for tid in table_uuids],
            },
        )
    return 202, {"task_id": encode_id("task", task.id)}


# ---------------------------------------------------------------- 业务标识
@router.get(
    "/admin/tables/{id}/business-keys",
    auth=admin_auth,
    operation_id="list_business_keys",
    summary="一张表的业务标识识别结果",
    response={200: Page[BusinessKeyDetail], **_problems(401, 403, 404)},
)
def list_business_keys(request: HttpRequest, id: str):
    """一次返回，``next_cursor`` 恒为空。"""
    items = admin_view.list_business_keys(decode_id("table", id), scope="platform")
    return {"items": items, "next_cursor": None}


@router.post(
    "/admin/tables/{id}/business-keys",
    auth=admin_auth,
    operation_id="create_business_key",
    summary="纠正或补录业务标识",
    response={201: BusinessKeyDetail, **_problems(401, 403, 404, 409, 422, 429, 503, 504)},
)
async def create_business_key(request: HttpRequest, id: str, payload: BusinessKeyCreate):
    """登记后是待确认，附统计结果。相同的列已经登记过，返回 409。"""
    return await _create_business_key_common(
        request.auth, decode_id("table", id), payload, scope="platform"
    )


@router.post(
    "/admin/business-keys/{id}/confirm",
    auth=admin_auth,
    operation_id="confirm_business_key",
    summary="确认业务标识",
    response={200: BusinessKeyDetail, **_problems(401, 403, 404, 409)},
)
def confirm_business_key(request: HttpRequest, id: str):
    """等它的任务自动排队。这一条已确认或已拒绝，返回 409。"""
    return decisions.decide_business_key(
        request.auth, decode_id("business_key", id), scope="platform", decision="confirmed"
    )


@router.post(
    "/admin/business-keys/{id}/reject",
    auth=admin_auth,
    operation_id="reject_business_key",
    summary="拒绝业务标识",
    response={200: BusinessKeyDetail, **_problems(401, 403, 404, 409)},
)
def reject_business_key(request: HttpRequest, id: str):
    """同一候选不再自动提出。这一条已确认或已拒绝，返回 409。"""
    return decisions.decide_business_key(
        request.auth, decode_id("business_key", id), scope="platform", decision="rejected"
    )


# ---------------------------------------------------------------- 关系
@router.get(
    "/admin/sources/{id}/relations",
    auth=admin_auth,
    operation_id="list_relations",
    summary="平台来源的全部关系",
    response={200: Page[RelationDetail], **_problems(401, 403, 404)},
)
def list_relations(request: HttpRequest, id: str):
    """含候选和被拒绝的。全局关系图要用全部关系，所以一次返回，``next_cursor`` 恒为空。"""
    items = admin_view.list_relations(decode_id("source", id), scope="platform")
    return {"items": items, "next_cursor": None}


@router.post(
    "/admin/sources/{id}/relations",
    auth=admin_auth,
    operation_id="create_relation",
    summary="手动新建或纠正关系",
    response={201: RelationDetail, **_problems(401, 403, 404, 409, 422, 429, 503, 504)},
)
async def create_relation(request: HttpRequest, id: str, payload: RelationCreate):
    """登记后是待确认。纠正时带 ``replaces_id``，旧的一条保留依据。相同的键已登记返回 409。"""
    return await _create_relation_common(
        request.auth, decode_id("source", id), payload, scope="platform"
    )


@router.post(
    "/admin/sources/{id}/relations/confirm-verified",
    auth=admin_auth,
    operation_id="confirm_verified_relations",
    summary="一次确认全部没有疑点的关系",
    response={200: RelationsConfirmed, **_problems(401, 403, 404)},
)
def confirm_verified_relations(request: HttpRequest, id: str):
    """只处理待确认且没有疑点的，暂不确认的不动。一条都没有时返回空列表。"""
    return decisions.confirm_verified_relations(request.auth, decode_id("source", id))


@router.post(
    "/admin/relations/{id}/probe",
    auth=admin_auth,
    operation_id="probe_relation",
    summary="在来源里受限验证一条关系",
    by_alias=True,
    response={200: RelationProbeResult, **_problems(401, 403, 404, 409, 429, 503, 504)},
)
async def probe_relation(request: HttpRequest, id: str):
    """任一张表没有允许采样，返回 403 ``SAMPLING_NOT_ALLOWED``。结果只是依据，不会自动确认。"""
    prep = await sync_to_async(decisions.prepare_relation_probe)(
        request.auth, decode_id("relation", id)
    )
    target = Target(
        source_id=prep.source_id,
        structure_id=prep.structure_id,
        file_version_id=prep.file_version_id,
    )
    stat = await sync_to_async(query_service.match_stats)(target, list(prep.pairs), samples=5)
    return await sync_to_async(decisions.record_relation_probe)(
        request.auth,
        prep.relation_id,
        stat=stat,
        types_match=prep.types_match,
        samples=getattr(stat, "samples", ()),
    )


@router.post(
    "/admin/relations/{id}/confirm",
    auth=admin_auth,
    operation_id="confirm_relation",
    summary="确认关系",
    response={200: RelationDetail, **_problems(401, 403, 404, 409, 422)},
)
def confirm_relation(request: HttpRequest, id: str, payload: RelationDecision | None = None):
    """等它的任务自动排队。已确认或已拒绝返回 409，暂不确认的可以再处理。"""
    return decisions.decide_relation(
        request.auth,
        decode_id("relation", id),
        scope="platform",
        decision="confirmed",
        note=payload.note if payload else None,
    )


@router.post(
    "/admin/relations/{id}/defer",
    auth=admin_auth,
    operation_id="defer_relation",
    summary="暂不确认关系",
    response={200: RelationDetail, **_problems(401, 403, 404, 409, 422)},
)
def defer_relation(request: HttpRequest, id: str, payload: RelationDecision | None = None):
    """保持不可用，等它的任务继续等待。已确认或已拒绝返回 409。"""
    return decisions.decide_relation(
        request.auth,
        decode_id("relation", id),
        scope="platform",
        decision="deferred",
        note=payload.note if payload else None,
    )


@router.post(
    "/admin/relations/{id}/reject",
    auth=admin_auth,
    operation_id="reject_relation",
    summary="拒绝关系",
    response={200: RelationDetail, **_problems(401, 403, 404, 409, 422)},
)
def reject_relation(request: HttpRequest, id: str, payload: RelationDecision | None = None):
    """依赖它的问题终止，同一候选不再自动提出。已确认或已拒绝返回 409。"""
    return decisions.decide_relation(
        request.auth,
        decode_id("relation", id),
        scope="platform",
        decision="rejected",
        note=payload.note if payload else None,
    )


@router.get(
    "/admin/requests",
    auth=admin_auth,
    operation_id="list_admin_requests",
    summary="业务任务转来的待办",
    response={200: Page[AdminRequestItem], **_problems(401, 403, 422)},
)
def list_admin_requests(
    request: HttpRequest,
    limit: Limit,
    cursor: Cursor,
    status: Literal["open", "deferred", "resolved", "rejected", "withdrawn"] = "open",
):
    """只含平台来源的，个人文件的由所有者处理。早的在前。"""
    items, next_cursor = admin_view.list_admin_requests(
        request.auth.id, status=status, cursor=cursor, limit=limit
    )
    return {"items": items, "next_cursor": next_cursor}


# ---------------------------------------------------------------- 个人文件
@router.get(
    "/my/tables/{id}/business-keys",
    auth=user_auth,
    operation_id="list_my_business_keys",
    summary="我的文件里一张表的业务标识",
    response={200: Page[BusinessKeyDetail], **_problems(401, 404)},
)
def list_my_business_keys(request: HttpRequest, id: str):
    """一次返回，``next_cursor`` 恒为空。"""
    items = admin_view.list_business_keys(
        decode_id("table", id), scope="personal", owner_id=request.auth.id
    )
    return {"items": items, "next_cursor": None}


@router.post(
    "/my/tables/{id}/business-keys",
    auth=user_auth,
    operation_id="create_my_business_key",
    summary="纠正或补录我的文件的业务标识",
    response={201: BusinessKeyDetail, **_problems(401, 403, 404, 409, 422, 429, 503, 504)},
)
async def create_my_business_key(request: HttpRequest, id: str, payload: BusinessKeyCreate):
    """规则与平台来源相同。"""
    return await _create_business_key_common(
        request.auth, decode_id("table", id), payload, scope="personal"
    )


@router.post(
    "/my/business-keys/{id}/confirm",
    auth=user_auth,
    operation_id="confirm_my_business_key",
    summary="确认我的文件的业务标识",
    response={200: BusinessKeyDetail, **_problems(401, 403, 404, 409)},
)
def confirm_my_business_key(request: HttpRequest, id: str):
    """这一条已确认或已拒绝，返回 409。"""
    return decisions.decide_business_key(
        request.auth, decode_id("business_key", id), scope="personal", decision="confirmed"
    )


@router.post(
    "/my/business-keys/{id}/reject",
    auth=user_auth,
    operation_id="reject_my_business_key",
    summary="拒绝我的文件的业务标识",
    response={200: BusinessKeyDetail, **_problems(401, 403, 404, 409)},
)
def reject_my_business_key(request: HttpRequest, id: str):
    """这一条已确认或已拒绝，返回 409。"""
    return decisions.decide_business_key(
        request.auth, decode_id("business_key", id), scope="personal", decision="rejected"
    )


@router.get(
    "/my/sources/{id}/relations",
    auth=user_auth,
    operation_id="list_my_relations",
    summary="我的文件里各表之间的关系",
    response={200: Page[RelationDetail], **_problems(401, 404)},
)
def list_my_relations(request: HttpRequest, id: str):
    """含候选和被拒绝的，一次返回，``next_cursor`` 恒为空。"""
    items = admin_view.list_relations(
        decode_id("source", id), scope="personal", owner_id=request.auth.id
    )
    return {"items": items, "next_cursor": None}


@router.post(
    "/my/sources/{id}/relations",
    auth=user_auth,
    operation_id="create_my_relation",
    summary="补录或纠正我的文件里的关系",
    response={201: RelationDetail, **_problems(401, 403, 404, 409, 422, 429, 503, 504)},
)
async def create_my_relation(request: HttpRequest, id: str, payload: RelationCreate):
    """规则与平台来源相同。"""
    return await _create_relation_common(
        request.auth, decode_id("source", id), payload, scope="personal"
    )


@router.post(
    "/my/relations/{id}/confirm",
    auth=user_auth,
    operation_id="confirm_my_relation",
    summary="确认我的文件里的关系",
    response={200: RelationDetail, **_problems(401, 403, 404, 409, 422)},
)
def confirm_my_relation(request: HttpRequest, id: str, payload: RelationDecision | None = None):
    """已确认或已拒绝返回 409。还拿不准的不用提交，保持待确认即可。"""
    return decisions.decide_relation(
        request.auth,
        decode_id("relation", id),
        scope="personal",
        decision="confirmed",
        note=payload.note if payload else None,
    )


@router.post(
    "/my/relations/{id}/reject",
    auth=user_auth,
    operation_id="reject_my_relation",
    summary="拒绝我的文件里的关系",
    response={200: RelationDetail, **_problems(401, 403, 404, 409, 422)},
)
def reject_my_relation(request: HttpRequest, id: str, payload: RelationDecision | None = None):
    """已确认或已拒绝返回 409。"""
    return decisions.decide_relation(
        request.auth,
        decode_id("relation", id),
        scope="personal",
        decision="rejected",
        note=payload.note if payload else None,
    )


# ---------------------------------------------------------------- 授权与开放范围
@router.put(
    "/admin/sources/{id}/access-policy",
    auth=admin_auth,
    operation_id="replace_access_policy",
    summary="保存并生效：授权名单和开放范围",
    response={
        200: AccessPolicyPreview | AccessPolicyApplied,
        **_problems(401, 403, 404, 409, 412, 422, 428),
    },
)
def replace_access_policy(
    request: HttpRequest,
    response: HttpResponse,
    id: str,
    payload: AccessPolicyUpdate,
    if_match: IfMatch,
):
    """整份替换，要么全部生效，要么都不生效。

    ``dry_run`` 返回 ``AccessPolicyPreview``，不写入，修订号不变；正式提交返回
    ``AccessPolicyApplied`` 和新的 ``ETag``。新授权的账号已停用时返回 409。
    """
    expected = deps.if_match(request)
    source_id = decode_id("source", id)
    user_ids = [decode_id("user", u) for u in payload.user_ids]
    tables = [
        {
            "table_id": decode_id("table", t.table_id),
            "is_open": t.is_open,
            "allow_detail": t.allow_detail,
            "allow_sampling": t.allow_sampling,
            "ai_visible": t.ai_visible,
            "open_field_ids": [decode_id("field", f) for f in t.open_field_ids],
            "ai_field_ids": [decode_id("field", f) for f in t.ai_field_ids],
        }
        for t in payload.tables
    ]
    result, new_rev = policy.replace_access_policy(
        request.auth,
        source_id,
        user_ids=user_ids,
        tables=tables,
        expected_version=expected,
        dry_run=payload.dry_run,
        ai_disclosure_acknowledged=payload.ai_disclosure_acknowledged,
    )
    if not payload.dry_run:
        set_etag(response, new_rev)
    return result


@router.put(
    "/my/sources/{id}/access-policy",
    auth=user_auth,
    operation_id="replace_my_access_policy",
    summary="选择我的文件里允许 AI 使用的内容",
    response={
        200: AccessPolicyPreview | AccessPolicyApplied,
        **_problems(401, 403, 404, 409, 412, 422, 428),
    },
)
def replace_my_access_policy(
    request: HttpRequest,
    response: HttpResponse,
    id: str,
    payload: MyAccessPolicyUpdate,
    if_match: IfMatch,
):
    """预览、确认和返回与平台来源相同。还没有可用的结构时返回 409。"""
    expected = deps.if_match(request)
    source_id = decode_id("source", id)
    tables = [
        {
            "table_id": decode_id("table", t.table_id),
            "ai_visible": t.ai_visible,
            "ai_field_ids": [decode_id("field", f) for f in t.ai_field_ids],
        }
        for t in payload.tables
    ]
    result, new_rev = policy.replace_my_access_policy(
        request.auth,
        source_id,
        tables=tables,
        expected_version=expected,
        dry_run=payload.dry_run,
        ai_disclosure_acknowledged=payload.ai_disclosure_acknowledged,
    )
    if not payload.dry_run:
        set_etag(response, new_rev)
    return result
