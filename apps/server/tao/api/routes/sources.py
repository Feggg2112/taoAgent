"""数据源与文件的接口，对应《02 数据源与文件》。

``/admin`` 下除个人文件清单、文件引用、代为解除和删除外，只处理平台来源，传入个人文件的编号
返回 404。``/my`` 下只能操作自己名下的文件，管理员也一样。
会连接源库、查询文件或试算页面的接口声明为 ``async``，等待时不占用工作线程。
"""

import time
from collections.abc import Sequence
from typing import Annotated, Any, Literal
from uuid import UUID

from asgiref.sync import sync_to_async
from django.db import connection
from django.db.models import F
from django.db.models.functions import Now
from django.http import HttpRequest, HttpResponse
from ninja import Body, File, Form, Header, Query, Router, UploadedFile

from tao.accounts import service as accounts_service
from tao.api.deps import admin_auth, if_match, set_etag, user_auth
from tao.api.schemas.common import Page, Problem, TaskRef
from tao.api.schemas.sources import (
    AdminSourceDetail,
    AdminSourceItem,
    ConnectionTestResult,
    ConnectionUpdate,
    ConnectionView,
    DatabaseSourceCreate,
    FileChanges,
    FileReferences,
    FileUploadAccepted,
    FileVersionItem,
    MySourceDetail,
    MySourceItem,
    PageData,
    ParseConfig,
    PersonalFileItem,
    PersonalFileUpdate,
    ReleaseDataRequest,
    ReleaseReferencesRequest,
    SourceCreate,
    SourceImpact,
    SourceName,
    SourceUpdate,
    StructureDecision,
    StructureView,
)
from tao.audit import service as audit
from tao.boards import binding as boards_binding
from tao.boards import service as boards_service
from tao.catalog import evidence as catalog_evidence
from tao.catalog import resolve as catalog_resolve
from tao.catalog import snapshot as catalog_snapshot
from tao.catalog import structure as catalog_structure
from tao.catalog.evidence import CheckPlan, Checks, KeyStat, MatchStat
from tao.catalog.models import BusinessKeyConfirmation, RelationConfirmation
from tao.common import limits
from tao.common.access import AccessContext
from tao.common.context import request_id
from tao.common.db import atomic, lock
from tao.common.errors import Problem as DomainProblem
from tao.common.events import SourceDataChanged, emit
from tao.common.ids import decode_id, encode_id
from tao.common.limits import PAGE_DEFAULT, PAGE_MAX
from tao.definitions import upgrade
from tao.query import service as query_service
from tao.query.tree import RuleViolation
from tao.query.types import RunRequest, Target
from tao.sources import probe
from tao.sources import service as source_service
from tao.sources.drivers import DB_KINDS
from tao.sources.files import service as files_service
from tao.sources.models import (
    DataSource,
    SourceFileContent,
    SourceFileVersion,
    StructureRevision,
)
from tao.tasks import service as tasks_service
from tao.tasks.models import Task

router = Router(tags=["sources"])

Limit = Annotated[int, Query(PAGE_DEFAULT, ge=1, le=PAGE_MAX)]
Cursor = Annotated[str | None, Query(None)]
# If-Match 声明成可空，缺少时由 deps 返回 428，而不是笼统的 422
IfMatch = Annotated[
    str | None,
    Header(None, alias="If-Match", description="必填，读取时 ETag 里的修订号。缺少返回 428"),
]
IdempotencyKey = Annotated[
    str,
    Header(
        ...,
        alias="Idempotency-Key",
        min_length=8,
        max_length=128,
        description="必填，8 至 128 个字符。同一次操作重试时沿用，内容不同返回 422 IDEMPOTENCY_MISMATCH",
    ),
]


def _problems(*statuses: int) -> dict[int, type[Problem]]:
    """声明错误状态码，结构统一为 ``Problem``。"""
    return dict.fromkeys(statuses, Problem)


def _run_connection_test(actor_id: UUID, source_id: UUID) -> dict:
    """在工作线程中执行连接测试，退出前确保归还平台库连接。"""
    try:
        with atomic():
            accounts_service.assert_active(actor_id)
        result = probe.test_connection(source_id)
        return {
            "ok": result.ok,
            "server_version": result.server_version,
            "read_only": result.read_only,
            "consistency": result.consistency,
            "warnings": result.warnings,
            "code": result.code,
            "detail": result.detail,
        }
    finally:
        if not connection.in_atomic_block:
            connection.close()


# ---------------------------------------------------------------- 平台来源
@router.get(
    "/admin/sources",
    auth=admin_auth,
    operation_id="list_admin_sources",
    summary="平台来源列表",
    response={200: Page[AdminSourceItem], **_problems(401, 403, 422)},
)
def list_admin_sources(request: HttpRequest, limit: Limit, cursor: Cursor):
    """不含个人文件，管理员本人上传的也不含。"""
    items, next_cursor = source_service.list_admin_sources(
        request.auth.id, cursor=cursor, limit=limit
    )
    return {
        "items": [source_service.source_item_dict(item) for item in items],
        "next_cursor": next_cursor,
    }


@router.post(
    "/admin/sources",
    auth=admin_auth,
    operation_id="create_source",
    summary="新建平台来源",
    response={201: AdminSourceDetail, **_problems(401, 403, 409, 422)},
)
def create_source(
    request: HttpRequest,
    response: HttpResponse,
    payload: Annotated[SourceCreate, Body(...)],
    idempotency_key: IdempotencyKey,
):
    """保存后是“配置中”，默认什么都不开放。名称已被占用返回 409。"""
    conn_input = None
    if isinstance(payload, DatabaseSourceCreate):
        conn = payload.connection
        conn_input = source_service.ConnectionInput(
            host=conn.host,
            port=conn.port,
            database_name=conn.database_name,
            schema_names=conn.schema_names,
            username=conn.username,
            tls_mode=conn.tls_mode,
            password=conn.password.get_secret_value(),
        )
    with atomic():
        accounts_service.assert_active(request.auth.id)
        detail = source_service.create_source(
            request.auth.id,
            kind=payload.kind,
            name=payload.name,
            timezone=payload.timezone,
            max_concurrency=payload.max_concurrency,
            connection=conn_input,
            idempotency_key=idempotency_key.strip(),
        )
    set_etag(response, detail.row_version)
    return 201, source_service.source_detail_dict(detail)


@router.get(
    "/admin/sources/{id}",
    auth=admin_auth,
    operation_id="get_admin_source",
    summary="平台来源详情",
    response={200: AdminSourceDetail, **_problems(401, 403, 404)},
)
def get_admin_source(request: HttpRequest, response: HttpResponse, id: str):
    """响应头 ``ETag`` 是来源的修订号，改设置、连接和开放范围时带回。"""
    detail = source_service.get_admin_source(decode_id("source", id))
    set_etag(response, detail.row_version)
    return source_service.source_detail_dict(detail)


@router.patch(
    "/admin/sources/{id}",
    auth=admin_auth,
    operation_id="update_source",
    summary="改名称、时区、并发上限、超时和汇总外发",
    response={200: AdminSourceDetail, **_problems(401, 403, 404, 409, 412, 422, 428)},
)
def update_source(
    request: HttpRequest,
    response: HttpResponse,
    id: str,
    payload: SourceUpdate,
    if_match_header: IfMatch,
):
    """收回汇总外发时，进行中的模型请求立即中断。"""
    _ = if_match_header
    expected = if_match(request)
    source_id = decode_id("source", id)
    with atomic():
        accounts_service.assert_active(request.auth.id)
        detail = source_service.update_source(
            request.auth.id,
            source_id,
            expected_version=expected,
            name=payload.name,
            timezone=payload.timezone,
            max_concurrency=payload.max_concurrency,
            timeout_ms=payload.timeout_ms,
            model_data_level=payload.model_data_level,
        )
    set_etag(response, detail.row_version)
    return source_service.source_detail_dict(detail)


@router.delete(
    "/admin/sources/{id}",
    auth=admin_auth,
    operation_id="delete_source",
    summary="删除平台来源",
    response={204: None, **_problems(401, 403, 404, 409)},
)
def delete_source(request: HttpRequest, id: str):
    """仅限没有任何看板引用，归档的也算，否则返回 409 ``STATE_CONFLICT``。"""
    source_id = decode_id("source", id)
    with atomic():
        accounts_service.assert_active(request.auth.id)
        source_service.delete_source(request.auth.id, source_id)
    return 204, None


@router.put(
    "/admin/sources/{id}/connection",
    auth=admin_auth,
    operation_id="replace_source_connection",
    summary="整份替换连接参数",
    response={200: ConnectionView, **_problems(401, 403, 404, 409, 412, 422, 428)},
)
def replace_source_connection(
    request: HttpRequest,
    response: HttpResponse,
    id: str,
    payload: ConnectionUpdate,
    if_match_header: IfMatch,
):
    """密码只写不读。改过参数后，原来的测试结论作废。文件来源返回 409。"""
    _ = if_match_header
    expected = if_match(request)
    source_id = decode_id("source", id)
    conn_input = source_service.ConnectionInput(
        host=payload.host,
        port=payload.port,
        database_name=payload.database_name,
        schema_names=payload.schema_names,
        username=payload.username,
        tls_mode=payload.tls_mode,
        password=payload.password.get_secret_value() if payload.password is not None else None,
    )
    with atomic():
        accounts_service.assert_active(request.auth.id)
        conn_info, row_version = source_service.replace_connection(
            request.auth.id,
            source_id,
            expected_version=expected,
            connection=conn_input,
        )
    set_etag(response, row_version)
    return source_service.connection_dict(conn_info)


@router.post(
    "/admin/sources/{id}/connection-tests",
    auth=admin_auth,
    operation_id="test_source_connection",
    summary="测试连接，上限 10 秒",
    response={200: ConnectionTestResult, **_problems(401, 403, 404, 409)},
)
async def test_source_connection(request: HttpRequest, id: str):
    """用已保存的参数测试。连不上或账号可以写入也返回 200，看 ``ok``。文件来源返回 409。"""
    source_id = decode_id("source", id)
    return await sync_to_async(_run_connection_test, thread_sensitive=False)(
        request.auth.id, source_id
    )


def _structure_view_dict(rev: StructureRevision, source: DataSource) -> dict:
    """把一版结构快照转成 ``StructureView`` 响应结构。"""
    snap = catalog_snapshot.from_json(rev.snapshot)
    prev_changes: list[dict] = []
    if rev.status == "pending" and source.current_structure_id is not None:
        prev = StructureRevision.objects.filter(id=source.current_structure_id).first()
        if prev is not None:
            prev_snap = catalog_snapshot.from_json(prev.snapshot)
            prev_changes, _, _ = catalog_structure._diff_snapshots(prev_snap, snap, {})
    tables = []
    for t in snap.tables:
        pk_set = set(t.primary_key)
        fk_set = {col for fk in t.foreign_keys for col in fk.columns}
        fields = [
            {
                "id": f.id,
                "physical_name": f.name,
                "type": f.data_type,
                "physical_type": f.physical_type,
                "nullable": f.nullable,
                "key": "primary" if f.name in pk_set else ("foreign" if f.name in fk_set else None),
                "comment": f.comment,
            }
            for f in t.fields
        ]
        tables.append(
            {
                "id": t.id,
                "physical_schema": t.schema or None,
                "physical_name": None if source.kind == "csv" else t.name,
                "comment": t.comment,
                "fields": fields,
            }
        )
    return {
        "id": encode_id("structure", rev.id),
        "source_id": encode_id("source", rev.source_id),
        "structure_no": rev.revision_no,
        "status": rev.status,
        "created_at": rev.created_at,
        "published_at": rev.published_at,
        "tables": tables,
        "changes": prev_changes,
    }


def _publish_structure_sync(
    actor_id: UUID,
    structure_id: UUID,
    mappings: list[dict],
    accept_missing: list[str],
) -> dict:
    """在工作线程中先采集统计依据再发布数据库结构。"""
    try:
        rev = (
            StructureRevision.objects.select_related("source")
            .filter(id=structure_id, source__scope="platform", source__deleted_at__isnull=True)
            .first()
        )
        if rev is None:
            raise DomainProblem("NOT_FOUND")
        source = rev.source
        if source.kind not in DB_KINDS:
            raise DomainProblem("STATE_CONFLICT", "文件来源请通过启用文件版本发布结构")
        plan = catalog_structure.plan_checks(source.id, rev.id)
        checks = catalog_evidence.collect(
            plan,
            key_stats=query_service.key_stats,
            match_stats=query_service.match_stats,
        )
        with atomic():
            accounts_service.assert_active(actor_id)
            lock(DataSource, source.id)
            catalog_structure.publish(
                source.id,
                rev.id,
                mappings=mappings,
                accept_missing=accept_missing,
                actor_id=actor_id,
                checks=checks,
            )
            refreshed_rev = StructureRevision.objects.get(id=rev.id)
            refreshed_src = DataSource.objects.get(id=source.id)
            return _structure_view_dict(refreshed_rev, refreshed_src)
    finally:
        connection.close()


def _attach_version_sync(actor_id: UUID, version_id: UUID) -> dict:
    """在工作线程中执行版本重新绑定试算并归还连接。"""
    try:
        return boards_service.attach_version_data(version_id, actor_id)
    finally:
        connection.close()


@router.post(
    "/admin/sources/{id}/introspections",
    auth=admin_auth,
    operation_id="introspect_source",
    summary="重新读取数据库结构",
    response={202: TaskRef, **_problems(401, 403, 404, 409)},
)
def introspect_source(request: HttpRequest, id: str):
    """文件来源，或已有读取任务在进行，返回 409。"""
    source_id = decode_id("source", id)
    with atomic():
        accounts_service.assert_active(request.auth.id)
        source = lock(DataSource, source_id)
        if source.deleted_at is not None or source.scope != "platform":
            raise DomainProblem("NOT_FOUND")
        if source.kind not in DB_KINDS:
            raise DomainProblem("STATE_CONFLICT", "文件来源不能读取数据库结构")
        active = Task.objects.filter(
            source_id=source.id,
            kind="introspect",
            status__in=("queued", "running"),
            input__action="structure",
        ).exists()
        if active:
            raise DomainProblem("STATE_CONFLICT", "该数据源已有结构读取任务在进行中")
        task = tasks_service.enqueue(
            "introspect",
            created_by=request.auth.id,
            source_id=source.id,
            input={"action": "structure"},
        )
    return 202, {"task_id": encode_id("task", task.id)}


@router.post(
    "/admin/sources/{id}/activate",
    auth=admin_auth,
    operation_id="activate_source",
    summary="启用来源，或结束维护",
    response={200: AdminSourceDetail, **_problems(401, 403, 404, 409)},
)
def activate_source(request: HttpRequest, response: HttpResponse, id: str):
    """没有结构、连接没有测试通过或账号可以写入时返回 409。重复调用返回同样结果。"""
    source_id = decode_id("source", id)
    with atomic():
        accounts_service.assert_active(request.auth.id)
        detail = source_service.activate_source(request.auth.id, source_id)
    set_etag(response, detail.row_version)
    return source_service.source_detail_dict(detail)


@router.post(
    "/admin/sources/{id}/maintenance",
    auth=admin_auth,
    operation_id="start_source_maintenance",
    summary="进入维护",
    response={200: AdminSourceDetail, **_problems(401, 403, 404, 409)},
)
def start_source_maintenance(request: HttpRequest, response: HttpResponse, id: str):
    """暂停取数、对话和分享，不改授权和链接。还在“配置中”的来源返回 409。"""
    source_id = decode_id("source", id)
    with atomic():
        accounts_service.assert_active(request.auth.id)
        detail = source_service.start_maintenance(request.auth.id, source_id)
    set_etag(response, detail.row_version)
    return source_service.source_detail_dict(detail)


@router.get(
    "/admin/sources/{id}/impact",
    auth=admin_auth,
    operation_id="get_source_impact",
    summary="受影响的看板、版本和分享数量",
    response={200: SourceImpact, **_problems(401, 403, 404)},
)
def get_source_impact(request: HttpRequest, id: str):
    """进入维护或删除来源之前先看这个。"""
    impact = source_service.get_source_impact(decode_id("source", id))
    return {"boards": impact.boards, "versions": impact.versions, "shares": impact.shares}


# ---------------------------------------------------------------- 文件编排辅助
def _make_parse_enqueuer(actor_id: UUID):
    """构造在当前事务内入队 ``file_parse`` 任务的回调，保持 ``sources`` 导入边界洁净。"""

    def _enqueue(source_id: UUID, fv_id: UUID) -> UUID:
        task = tasks_service.enqueue(
            "file_parse",
            created_by=actor_id,
            source_id=source_id,
            input={"file_version_id": encode_id("file_version", fv_id)},
        )
        return task.id

    return _enqueue


def _collect_file_checks(plan: CheckPlan, target: Target) -> Checks:
    """在指定文件版本上采集业务标识与关系统计，用于启用前校验与结论沿用。"""

    def _key_stats(
        table_ref: str, groups: Sequence[tuple[str, ...]]
    ) -> dict[tuple[str, ...], KeyStat | None]:
        if not groups:
            return {}
        try:
            stats = query_service.key_stats(target, table_ref, [list(g) for g in groups])
            return {g: stats[i] if i < len(stats) else None for i, g in enumerate(groups)}
        except DomainProblem as exc:
            if exc.code != "QUERY_TIMEOUT":
                raise
        out: dict[tuple[str, ...], KeyStat | None] = {}
        for g in groups:
            try:
                one = query_service.key_stats(target, table_ref, [list(g)])
                out[g] = one[0] if one else None
            except DomainProblem as exc:
                if exc.code == "QUERY_TIMEOUT":
                    out[g] = None
                else:
                    raise
        return out

    def _match_stats(pairs: tuple[tuple[str, str], ...]) -> MatchStat | None:
        try:
            return query_service.match_stats(target, list(pairs), samples=0)
        except DomainProblem as exc:
            if exc.code == "QUERY_TIMEOUT":
                return None
            raise

    return catalog_evidence.collect(plan, key_stats=_key_stats, match_stats=_match_stats)


def _evaluate_page_for_switch_web(
    source: DataSource,
    target_fv: SourceFileVersion,
    analysis_json: dict[str, Any],
    page_json: dict[str, Any],
    board_id: UUID,
    version_id: UUID | None,
) -> list[dict[str, Any]]:
    """Web 侧单页兼容性检查与全计划试算（60 秒总预算），与 Worker 共用同一套切换状态机。"""
    assert target_fv.structure_id is not None
    analysis = upgrade.load_analysis(analysis_json)
    page = upgrade.load_page(page_json)
    issues = boards_binding._compatibility_issues(analysis, page, source, target_fv.structure_id)
    if issues or not analysis.plans:
        return issues

    widgets_map = boards_binding._widgets_by_plan(page)
    target = Target(
        source_id=source.id,
        structure_id=target_fv.structure_id,
        file_version_id=target_fv.id,
    )
    ctx = AccessContext(
        actor="system",
        process="web",
        board_id=board_id,
        version_id=version_id,
        request_id=request_id.get(),
    )
    deadline = time.monotonic() + limits.SWITCH_CHECK_TIMEOUT_S
    handled_by = "owner" if source.scope == "personal" else "admin"

    for plan in analysis.plans:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            issues.append(
                {
                    "code": "CHECK_TIMEOUT",
                    "field": None,
                    "plan_ids": [plan.id],
                    "widget_ids": list(widgets_map.get(plan.id, ())),
                    "handled_by": handled_by,
                }
            )
            break
        req = RunRequest(
            analysis=analysis,
            plan_id=plan.id,
            target=target,
            purpose="switch_check",
            params={},
            timeout_ms=min(limits.AUTHORING_TIMEOUT_MS, max(1000, int(remaining * 1000))),
        )
        try:
            query_service.run_plan_sync(req, ctx)
        except RuleViolation as exc:
            if exc.code == "ENGINE_UNSUPPORTED":
                raise DomainProblem("SOURCE_UNAVAILABLE", exc.message) from None
            issues.append(
                {
                    "code": "CHECK_FAILED",
                    "field": None,
                    "plan_ids": [plan.id],
                    "widget_ids": list(widgets_map.get(plan.id, ())),
                    "handled_by": handled_by,
                }
            )
        except DomainProblem as exc:
            if exc.code in ("SOURCE_PAUSED", "SOURCE_UNAVAILABLE", "SOURCE_BUSY", "BOARD_ARCHIVED"):
                raise
            code = "CHECK_TIMEOUT" if exc.code == "QUERY_TIMEOUT" else "CHECK_FAILED"
            issues.append(
                {
                    "code": code,
                    "field": None,
                    "plan_ids": [plan.id],
                    "widget_ids": list(widgets_map.get(plan.id, ())),
                    "handled_by": handled_by,
                }
            )
    return issues


def _drop_broken_conclusions(structure_id: UUID, plan: CheckPlan, checks: Checks | None) -> None:
    """在已发布结构上撤销检查不通过的业务键或关系沿用结论，避免带病通过。"""
    if checks is None or not plan:
        return
    for kc in plan.keys:
        stat = checks.keys.get(kc.ref)
        if catalog_evidence.key_doubts(stat):
            BusinessKeyConfirmation.objects.filter(
                business_key_id=decode_id("business_key", kc.ref),
                structure_id=structure_id,
                status="confirmed",
            ).delete()
    for mc in plan.matches:
        stat = checks.matches.get(mc.ref)
        is_ref_key = mc.ref.startswith("bk_")
        if catalog_evidence.match_doubts(stat, mc.before, reference=is_ref_key):
            if is_ref_key:
                BusinessKeyConfirmation.objects.filter(
                    business_key_id=decode_id("business_key", mc.ref),
                    structure_id=structure_id,
                    status="confirmed",
                ).delete()
            else:
                RelationConfirmation.objects.filter(
                    relation_id=decode_id("relation", mc.ref),
                    structure_id=structure_id,
                    status="confirmed",
                ).delete()


def _activate_file_version_sync(
    actor_id: UUID,
    fv_id: UUID,
    *,
    scope: Literal["platform", "personal"],
    mappings: list[dict[str, Any]],
    accept_missing: list[str],
) -> dict[str, Any]:
    """在工作线程中执行文件版本启用（处理差异后发布）或退回历史版本，并尝试自动切换兼容页。"""
    try:
        fv = SourceFileVersion.objects.select_related("source").filter(id=fv_id).first()
        if fv is None or fv.source.deleted_at is not None:
            raise DomainProblem("NOT_FOUND")
        source = fv.source
        if scope == "platform" and source.scope != "platform":
            raise DomainProblem("NOT_FOUND")
        if scope == "personal" and (source.scope != "personal" or source.owner_id != actor_id):
            raise DomainProblem("NOT_FOUND")

        if (
            fv.status == "deleted"
            or not SourceFileContent.objects.filter(file_version_id=fv.id).exists()
        ):
            raise DomainProblem("STATE_CONFLICT", "文件已被删除，不能启用")
        if fv.status in ("uploaded", "parsing", "failed"):
            raise DomainProblem("STATE_CONFLICT", "文件尚未解析通过，不能启用")
        if fv.status == "needs_action" and (fv.failure_code is not None or fv.structure_id is None):
            raise DomainProblem("STATE_CONFLICT", "请先在读法配置中确认文件解析方式")

        # 分支一：退回之前的 ready 历史版本
        if fv.status == "ready":
            if mappings or accept_missing:
                raise DomainProblem("VALIDATION_FAILED", "退回历史文件版本不需要提交字段映射")
            with atomic():
                accounts_service.assert_active(actor_id)
                locked_src = lock(DataSource, source.id)
                if locked_src.deleted_at is not None:
                    raise DomainProblem("NOT_FOUND")
                locked_fv = lock(SourceFileVersion, fv.id)
                if locked_fv.status != "ready" or locked_fv.structure_id is None:
                    raise DomainProblem("STATE_CONFLICT", "该文件版本当前不可启用")
                if not SourceFileContent.objects.filter(file_version_id=locked_fv.id).exists():
                    raise DomainProblem("STATE_CONFLICT", "文件已被删除，不能启用")
                if locked_src.current_file_version_id == locked_fv.id:
                    return files_service.get_file_version_item(locked_fv.id)
                rev = StructureRevision.objects.filter(
                    id=locked_fv.structure_id, source_id=locked_src.id
                ).first()
                if rev is None or rev.status != "published":
                    raise DomainProblem("STATE_CONFLICT", "该文件版本对应的结构尚未发布")

                prev_no = (
                    SourceFileVersion.objects.filter(id=locked_src.current_file_version_id)
                    .values_list("version_no", flat=True)
                    .first()
                    if locked_src.current_file_version_id
                    else None
                )
                DataSource.objects.filter(id=locked_src.id).update(
                    current_file_version_id=locked_fv.id,
                    current_structure_id=locked_fv.structure_id,
                    grant_epoch=F("grant_epoch") + 1,
                    row_version=F("row_version") + 1,
                    updated_at=Now(),
                )
                audit.record(
                    "file.revert",
                    target_kind="file_version",
                    target_id=locked_fv.id,
                    actor_id=actor_id,
                    source_id=locked_src.id,
                    detail={
                        "name": locked_fv.original_name,
                        "from_version_no": prev_no,
                        "to_version_no": locked_fv.version_no,
                    },
                )
                emit(SourceDataChanged(source_id=locked_src.id, reason="file_reverted"))

            files_service.switch_compatible_pages(
                source.id,
                has_grant=catalog_resolve.has_grant,
                evaluate_page=_evaluate_page_for_switch_web,
            )
            return files_service.get_file_version_item(fv.id)

        # 分支二：处理差异后启用 needs_action 新版本
        if SourceFileVersion.objects.filter(
            source_id=source.id, status="ready", version_no__gt=fv.version_no
        ).exists():
            raise DomainProblem("STATE_CONFLICT", "期间已有更新的文件版本启用，请改用最新版本")

        assert fv.structure_id is not None
        rev = StructureRevision.objects.filter(id=fv.structure_id, source_id=source.id).first()
        if rev is None or rev.status == "discarded":
            raise DomainProblem("STATE_CONFLICT", "该文件版本对应的结构已作废，请重新上传")

        plan = catalog_structure.plan_checks(source.id, rev.id, mappings=mappings)
        checks: Checks | None = None
        if plan:
            target = Target(source_id=source.id, structure_id=rev.id, file_version_id=fv.id)
            try:
                checks = _collect_file_checks(plan, target)
            except RuleViolation as exc:
                if exc.code != "ENGINE_UNSUPPORTED":
                    raise
                checks = None

        with atomic():
            accounts_service.assert_active(actor_id)
            locked_src = lock(DataSource, source.id)
            if locked_src.deleted_at is not None:
                raise DomainProblem("NOT_FOUND")
            locked_fv = lock(SourceFileVersion, fv.id)
            if locked_fv.status != "needs_action" or locked_fv.structure_id is None:
                raise DomainProblem("STATE_CONFLICT", "该文件版本状态已变化，请刷新重试")
            if not SourceFileContent.objects.filter(file_version_id=locked_fv.id).exists():
                raise DomainProblem("STATE_CONFLICT", "文件已被删除，不能启用")
            if SourceFileVersion.objects.filter(
                source_id=locked_src.id, status="ready", version_no__gt=locked_fv.version_no
            ).exists():
                raise DomainProblem("STATE_CONFLICT", "期间已有更新的文件版本启用，请改用最新版本")

            locked_rev = StructureRevision.objects.get(id=locked_fv.structure_id)
            if locked_rev.status == "pending":
                catalog_structure.publish(
                    locked_src.id,
                    locked_rev.id,
                    mappings=mappings,
                    accept_missing=accept_missing,
                    actor_id=actor_id,
                    checks=checks,
                    file_version_id=locked_fv.id,
                )
            elif locked_rev.status == "published":
                if mappings or accept_missing:
                    raise DomainProblem("VALIDATION_FAILED", "该文件版本没有待处理的字段差异")
                _drop_broken_conclusions(locked_rev.id, plan, checks)
                DataSource.objects.filter(id=locked_src.id).update(
                    current_file_version_id=locked_fv.id,
                    current_structure_id=locked_rev.id,
                    grant_epoch=F("grant_epoch") + 1,
                    row_version=F("row_version") + 1,
                    updated_at=Now(),
                )
                emit(SourceDataChanged(source_id=locked_src.id, reason="file_activated"))
            else:
                raise DomainProblem("STATE_CONFLICT", "该文件版本对应的结构已作废，请重新上传")

            if locked_src.scope == "personal" and locked_src.status == "draft":
                DataSource.objects.filter(id=locked_src.id).update(
                    status="active", updated_at=Now()
                )
            SourceFileVersion.objects.filter(id=locked_fv.id).update(
                status="ready", failure_code=None
            )
            audit.record(
                "file.activate",
                target_kind="file_version",
                target_id=locked_fv.id,
                actor_id=actor_id,
                source_id=locked_src.id,
                detail={
                    "name": locked_fv.original_name,
                    "file_version_no": locked_fv.version_no,
                    "auto": False,
                },
            )

        files_service.switch_compatible_pages(
            source.id,
            has_grant=catalog_resolve.has_grant,
            evaluate_page=_evaluate_page_for_switch_web,
        )
        return files_service.get_file_version_item(fv.id)
    finally:
        if not connection.in_atomic_block:
            connection.close()


def _list_file_references_sync(
    actor_id: UUID, fv_id: UUID, *, scope: Literal["admin", "personal"]
) -> dict[str, Any]:
    """列出引用前先将可自动切换的页面切到当前版本，再返回真正仍在引用该文件的清单。"""
    try:
        source, fv = files_service.load_file_version_for_access(
            fv_id, scope=scope, actor_id=actor_id
        )
        if source.current_file_version_id is not None and source.current_file_version_id != fv.id:
            files_service.switch_compatible_pages(
                source.id,
                only_from_file_version_id=fv.id,
                has_grant=catalog_resolve.has_grant,
                evaluate_page=_evaluate_page_for_switch_web,
            )
        return files_service.list_references_snapshot(fv.id)
    finally:
        if not connection.in_atomic_block:
            connection.close()


# ---------------------------------------------------------------- 平台来源的文件
@router.post(
    "/admin/sources/{id}/file-versions",
    auth=admin_auth,
    operation_id="upload_source_file",
    summary="上传新的文件版本",
    response={202: FileUploadAccepted, **_problems(401, 403, 404, 409, 422)},
)
def upload_source_file(
    request: HttpRequest,
    id: str,
    file: Annotated[UploadedFile, File(...)],
    idempotency_key: IdempotencyKey,
):
    """格式不符或超过 50 MiB 返回 422，数据库来源返回 409。没有要处理的变化时自动启用。"""
    source_id = decode_id("source", id)
    src = (
        DataSource.objects.filter(id=source_id, scope="platform", deleted_at__isnull=True)
        .values("kind")
        .first()
    )
    if src is None:
        raise DomainProblem("NOT_FOUND")
    if src["kind"] not in ("excel", "csv"):
        raise DomainProblem("STATE_CONFLICT", "数据库来源不能上传文件")

    staged = files_service.stage_upload(
        file.file,
        file.name,
        reported_size=file.size,
        expected_kind=src["kind"],
    )
    return 202, files_service.upload_file_version(
        request.auth.id,
        source_id,
        scope="platform",
        staged=staged,
        idempotency_key=idempotency_key.strip(),
        enqueue_parse=_make_parse_enqueuer(request.auth.id),
    )


@router.get(
    "/admin/sources/{id}/file-versions",
    auth=admin_auth,
    operation_id="list_source_file_versions",
    summary="文件版本列表",
    response={200: Page[FileVersionItem], **_problems(401, 403, 404, 422)},
)
def list_source_file_versions(request: HttpRequest, id: str, limit: Limit, cursor: Cursor):
    """新的在前，内容已删除的也列出。"""
    items, next_cursor = files_service.list_file_versions(
        request.auth.id,
        decode_id("source", id),
        scope="platform",
        cursor=cursor,
        limit=limit,
    )
    return {"items": items, "next_cursor": next_cursor}


@router.get(
    "/admin/file-versions/{id}/changes",
    auth=admin_auth,
    operation_id="get_file_changes",
    summary="与当前版本的差异、检查结果和影响数量",
    by_alias=True,
    response={200: FileChanges, **_problems(401, 403, 404)},
)
def get_file_changes(request: HttpRequest, id: str):
    """解析没有通过时返回原因和位置，不含单元格内容。"""
    return files_service.get_file_changes(
        request.auth.id, decode_id("file_version", id), scope="platform"
    )


@router.put(
    "/admin/file-versions/{id}/parse-config",
    auth=admin_auth,
    operation_id="set_file_parse_config",
    summary="指定读法并重新解析",
    response={202: TaskRef, **_problems(401, 403, 404, 409, 422)},
)
def set_file_parse_config(request: HttpRequest, id: str, payload: ParseConfig):
    """已经启用过、正在解析或内容已删除的版本返回 409。"""
    task_id = files_service.set_parse_config(
        request.auth.id,
        decode_id("file_version", id),
        scope="platform",
        config=payload.model_dump(mode="json"),
        enqueue_parse=_make_parse_enqueuer(request.auth.id),
    )
    return 202, {"task_id": encode_id("task", task_id)}


@router.post(
    "/admin/file-versions/{id}/activate",
    auth=admin_auth,
    operation_id="activate_file_version",
    summary="处理完差异后启用，或退回之前的版本",
    response={200: FileVersionItem, **_problems(401, 403, 404, 409, 422, 429, 503, 504)},
)
async def activate_file_version(request: HttpRequest, id: str, payload: StructureDecision):
    """差异没有全部处理返回 422；文件已删除，或期间有了更新的版本，返回 409。"""
    mappings = [m.model_dump() for m in payload.mappings]
    return await sync_to_async(_activate_file_version_sync, thread_sensitive=False)(
        request.auth.id,
        decode_id("file_version", id),
        scope="platform",
        mappings=mappings,
        accept_missing=list(payload.accept_missing),
    )


@router.get(
    "/admin/file-versions/{id}/references",
    auth=admin_auth,
    operation_id="list_file_references",
    summary="仍在读这个文件的看板、草稿和版本",
    response={200: FileReferences, **_problems(401, 403, 404)},
)
async def list_file_references(request: HttpRequest, id: str):
    """平台文件和个人文件都可以查。列出之前先切换能自动切换的页面，所以可能较慢。"""
    return await sync_to_async(_list_file_references_sync, thread_sensitive=False)(
        request.auth.id, decode_id("file_version", id), scope="admin"
    )


@router.post(
    "/admin/file-versions/{id}/release-references",
    auth=admin_auth,
    operation_id="release_file_references",
    summary="代已停用的看板所有者解除引用",
    response={200: FileReferences, **_problems(401, 403, 404, 409, 422)},
)
def release_file_references(request: HttpRequest, id: str, payload: ReleaseReferencesRequest):
    """返回剩余的引用。所有者账号仍启用时返回 409，一个都不解除。不删除文件。"""
    return files_service.release_file_references(
        request.auth.id,
        decode_id("file_version", id),
        board_ids=[decode_id("board", bid) for bid in payload.board_ids],
        reason=payload.reason,
    )


@router.delete(
    "/admin/file-versions/{id}",
    auth=admin_auth,
    operation_id="delete_file_version",
    summary="删除文件内容，保留版本记录",
    response={204: None, **_problems(401, 403, 404, 409)},
)
def delete_file_version(request: HttpRequest, id: str):
    """平台文件和个人文件都可以删。还有引用，或是当前版本，返回 409 ``FILE_IN_USE``。"""
    files_service.delete_file_version(request.auth.id, decode_id("file_version", id), scope="admin")
    return 204, None


# ---------------------------------------------------------------- 数据库结构
@router.get(
    "/admin/structures/{id}",
    auth=admin_auth,
    operation_id="get_structure",
    summary="结构快照及与上一版的差异",
    by_alias=True,
    response={200: StructureView, **_problems(401, 403, 404)},
)
def get_structure(request: HttpRequest, id: str):
    """包含未开放的内容，只给管理界面用。"""
    rev = (
        StructureRevision.objects.select_related("source")
        .filter(
            id=decode_id("structure", id),
            source__scope="platform",
            source__deleted_at__isnull=True,
        )
        .first()
    )
    if rev is None:
        raise DomainProblem("NOT_FOUND")
    return _structure_view_dict(rev, rev.source)


@router.post(
    "/admin/structures/{id}/publish",
    auth=admin_auth,
    operation_id="publish_structure",
    summary="确认字段对应并发布数据库结构",
    by_alias=True,
    response={200: StructureView, **_problems(401, 403, 404, 409, 422, 429, 503, 504)},
)
async def publish_structure(request: HttpRequest, id: str, payload: StructureDecision):
    """差异没有全部处理返回 422；已发布、已放弃，或有了更新的结构，返回 409。"""
    mappings = [m.model_dump() for m in payload.mappings]
    return await sync_to_async(_publish_structure_sync, thread_sensitive=False)(
        request.auth.id, decode_id("structure", id), mappings, list(payload.accept_missing)
    )


# ---------------------------------------------------------------- 管理员看个人文件
@router.get(
    "/admin/personal-files",
    auth=admin_auth,
    operation_id="list_personal_files",
    summary="全部个人文件的名称、所有者、大小和引用数",
    response={200: Page[PersonalFileItem], **_problems(401, 403, 422)},
)
def list_personal_files(request: HttpRequest, limit: Limit, cursor: Cursor):
    """不返回 AI 开关、结构和内容。"""
    items, next_cursor = files_service.list_admin_personal_files(
        request.auth.id, cursor=cursor, limit=limit
    )
    return {"items": items, "next_cursor": next_cursor}


@router.patch(
    "/admin/personal-files/{source_id}",
    auth=admin_auth,
    operation_id="update_personal_file",
    summary="是否允许把个人文件的汇总结果发给模型",
    response={200: PersonalFileUpdate, **_problems(401, 403, 404, 422)},
)
def update_personal_file(request: HttpRequest, source_id: str, payload: PersonalFileUpdate):
    """管理员对个人文件唯一能改的设置。返回保存后的值，清单里不显示。"""
    return files_service.update_admin_personal_file(
        request.auth.id,
        decode_id("source", source_id),
        model_data_level=payload.model_data_level,
    )


# ---------------------------------------------------------------- 个人来源
@router.get(
    "/my/sources",
    auth=user_auth,
    operation_id="list_my_sources",
    summary="我的文件列表",
    response={200: Page[MySourceItem], **_problems(401, 422)},
)
def list_my_sources(request: HttpRequest, limit: Limit, cursor: Cursor):
    """只有当前所有者是本人的，交接来的也算。"""
    items, next_cursor = files_service.list_my_sources(request.auth.id, cursor=cursor, limit=limit)
    return {"items": items, "next_cursor": next_cursor}


@router.post(
    "/my/sources",
    auth=user_auth,
    operation_id="create_my_source",
    summary="上传新的个人文件",
    response={202: FileUploadAccepted, **_problems(401, 403, 409, 422)},
)
def create_my_source(
    request: HttpRequest,
    file: Annotated[UploadedFile, File(...)],
    idempotency_key: IdempotencyKey,
    name: Annotated[SourceName | None, Form(None)],
):
    """建立来源并开始解析。``name`` 缺省用文件名，与自己的其他文件重名返回 409。"""
    staged = files_service.stage_upload(
        file.file,
        file.name,
        reported_size=file.size,
    )
    return 202, files_service.create_personal_source(
        request.auth.id,
        name=name,
        staged=staged,
        idempotency_key=idempotency_key.strip(),
        enqueue_parse=_make_parse_enqueuer(request.auth.id),
    )


@router.get(
    "/my/sources/{id}",
    auth=user_auth,
    operation_id="get_my_source",
    summary="我的文件详情",
    response={200: MySourceDetail, **_problems(401, 404)},
)
def get_my_source(request: HttpRequest, response: HttpResponse, id: str):
    """响应头 ``ETag`` 是来源的修订号，改允许 AI 使用的内容时带回。"""
    detail, row_version = files_service.get_my_source(request.auth.id, decode_id("source", id))
    set_etag(response, row_version)
    return detail


@router.delete(
    "/my/sources/{id}",
    auth=user_auth,
    operation_id="delete_my_source",
    summary="删除整个个人来源",
    response={204: None, **_problems(401, 403, 404, 409)},
)
def delete_my_source(request: HttpRequest, id: str):
    """连同全部文件版本的内容。任何一个版本还有引用，返回 409 ``FILE_IN_USE``。"""
    files_service.delete_personal_source(request.auth.id, decode_id("source", id))
    return 204, None


@router.get(
    "/my/sources/{id}/file-versions",
    auth=user_auth,
    operation_id="list_my_file_versions",
    summary="我的文件版本列表",
    response={200: Page[FileVersionItem], **_problems(401, 404, 422)},
)
def list_my_file_versions(request: HttpRequest, id: str, limit: Limit, cursor: Cursor):
    """新的在前，内容已删除的也列出。"""
    items, next_cursor = files_service.list_file_versions(
        request.auth.id,
        decode_id("source", id),
        scope="personal",
        cursor=cursor,
        limit=limit,
    )
    return {"items": items, "next_cursor": next_cursor}


@router.post(
    "/my/sources/{id}/file-versions",
    auth=user_auth,
    operation_id="upload_my_file",
    summary="更新我的文件",
    response={202: FileUploadAccepted, **_problems(401, 403, 404, 422)},
)
def upload_my_file(
    request: HttpRequest,
    id: str,
    file: Annotated[UploadedFile, File(...)],
    idempotency_key: IdempotencyKey,
):
    """整份替换，不拼接历史。CSV 与 Excel 不能互换，格式不符或超过 50 MiB 返回 422。"""
    source_id = decode_id("source", id)
    src = (
        DataSource.objects.filter(
            id=source_id,
            scope="personal",
            owner_id=request.auth.id,
            deleted_at__isnull=True,
        )
        .values("kind")
        .first()
    )
    if src is None:
        raise DomainProblem("NOT_FOUND")
    staged = files_service.stage_upload(
        file.file,
        file.name,
        reported_size=file.size,
        expected_kind=src["kind"],
    )
    return 202, files_service.upload_file_version(
        request.auth.id,
        source_id,
        scope="personal",
        staged=staged,
        idempotency_key=idempotency_key.strip(),
        enqueue_parse=_make_parse_enqueuer(request.auth.id),
    )


@router.get(
    "/my/file-versions/{id}/changes",
    auth=user_auth,
    operation_id="get_my_file_changes",
    summary="新文件的差异、检查结果和预览",
    by_alias=True,
    response={200: FileChanges, **_problems(401, 404)},
)
def get_my_file_changes(request: HttpRequest, id: str):
    """格式与平台文件相同，始终带前 5 行预览。"""
    return files_service.get_file_changes(
        request.auth.id, decode_id("file_version", id), scope="personal"
    )


@router.put(
    "/my/file-versions/{id}/parse-config",
    auth=user_auth,
    operation_id="set_my_file_parse_config",
    summary="指定读法并重新解析我的文件",
    response={202: TaskRef, **_problems(401, 403, 404, 409, 422)},
)
def set_my_file_parse_config(request: HttpRequest, id: str, payload: ParseConfig):
    """已经启用过、正在解析或内容已删除的版本返回 409。"""
    task_id = files_service.set_parse_config(
        request.auth.id,
        decode_id("file_version", id),
        scope="personal",
        config=payload.model_dump(mode="json"),
        enqueue_parse=_make_parse_enqueuer(request.auth.id),
    )
    return 202, {"task_id": encode_id("task", task_id)}


@router.post(
    "/my/file-versions/{id}/activate",
    auth=user_auth,
    operation_id="activate_my_file_version",
    summary="启用我的新文件，或退回之前的版本",
    response={200: FileVersionItem, **_problems(401, 403, 404, 409, 422, 429, 503, 504)},
)
async def activate_my_file_version(request: HttpRequest, id: str, payload: StructureDecision):
    """规则与平台文件相同。"""
    mappings = [m.model_dump() for m in payload.mappings]
    return await sync_to_async(_activate_file_version_sync, thread_sensitive=False)(
        request.auth.id,
        decode_id("file_version", id),
        scope="personal",
        mappings=mappings,
        accept_missing=list(payload.accept_missing),
    )


@router.get(
    "/my/file-versions/{id}/references",
    auth=user_auth,
    operation_id="list_my_file_references",
    summary="我的文件的引用清单",
    response={200: FileReferences, **_problems(401, 404)},
)
async def list_my_file_references(request: HttpRequest, id: str):
    """列出之前先切换能自动切换的页面，所以可能较慢。"""
    return await sync_to_async(_list_file_references_sync, thread_sensitive=False)(
        request.auth.id, decode_id("file_version", id), scope="personal"
    )


@router.delete(
    "/my/file-versions/{id}",
    auth=user_auth,
    operation_id="delete_my_file_version",
    summary="删除我的文件内容，保留版本记录",
    response={204: None, **_problems(401, 403, 404, 409)},
)
def delete_my_file_version(request: HttpRequest, id: str):
    """还有引用，或是当前版本，返回 409 ``FILE_IN_USE``。"""
    files_service.delete_file_version(
        request.auth.id, decode_id("file_version", id), scope="personal"
    )
    return 204, None


# ---------------------------------------------------------------- 页面的数据绑定
@router.post(
    "/boards/{board_id}/release-data",
    auth=user_auth,
    operation_id="release_board_data",
    summary="解除版本或草稿对文件的数据绑定",
    response={204: None, **_problems(401, 403, 404, 409, 422)},
)
def release_board_data(request: HttpRequest, board_id: str, payload: ReleaseDataRequest):
    """归档的看板也可以。两项都没选，或版本不属于这个看板，返回 422。数据库来源返回 409。"""
    boards_service.release_board_data(
        decode_id("board", board_id),
        request.auth.id,
        version_ids=[decode_id("version", vid) for vid in payload.version_ids],
        include_draft=payload.include_draft,
    )
    return 204, None


@router.post(
    "/versions/{version_id}/attach-data",
    auth=user_auth,
    operation_id="attach_version_data",
    summary="把已解除绑定的版本重新绑定到当前文件",
    response={200: PageData, **_problems(401, 403, 404, 409, 422, 429, 503, 504)},
)
async def attach_version_data(request: HttpRequest, version_id: str):
    """先检查和试算，上限 60 秒。

    通过时 ``state`` 为 ``current``。没有通过时仍是 ``detached``，原因在 ``newer.issues``。
    版本没有解除过绑定，或是数据库来源，返回 409 ``STATE_CONFLICT``。
    """
    return await sync_to_async(_attach_version_sync, thread_sensitive=False)(
        request.auth.id, decode_id("version", version_id)
    )
