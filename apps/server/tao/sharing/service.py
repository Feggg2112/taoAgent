"""只读分享的所有者管理与管理员撤销。

每个看板同一时间最多一条有效链接，归看板当前所有者管理。本模块严守加锁顺序
``user_account → data_source → board → share_link``，且所有审计、日志和幂等记录均不写入
完整链接、链接密钥和分享密码。
"""

import hashlib
import json
import logging
import secrets
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import connection

from tao.accounts.models import UserAccount
from tao.accounts.service import CurrentUser, assert_active
from tao.audit import service as audit
from tao.boards.models import Board, BoardVersion, VersionDataBinding
from tao.catalog import resolve as catalog_resolve
from tao.catalog.models import CatalogField
from tao.catalog.resolve import Catalog
from tao.common import crypto, idempotency, limits, passwords
from tao.common.db import atomic, execute, lock, lock_many, rows
from tao.common.errors import Problem
from tao.common.ids import decode_id, encode_id, new_uuid, try_decode_id
from tao.common.pagination import decode_cursor, encode_cursor
from tao.definitions.analysis import Analysis, FieldBinding, FieldFilter, Plan, SearchFilter
from tao.definitions.page import PageDoc, Widget
from tao.query.compiled import ResolvedParams, RowLimit
from tao.query.tree import RuleViolation, build_tree
from tao.sharing.models import ShareLink
from tao.sources.models import DataSource

log = logging.getLogger("tao.sharing")

_FILE_SOURCE_KINDS = frozenset({"excel", "csv"})

# 到期先落库腾出唯一索引位置，与《08 只读分享 · 分享》原文一致
_EXPIRE_BOARD_SHARES_SQL = """
UPDATE share_link
SET revoked_at = expires_at, revoke_reason = 'expired',
    scope_revision = scope_revision + 1, updated_at = now()
WHERE board_id = %s AND revoked_at IS NULL AND expires_at <= now()
"""

# 并发下依靠部分唯一索引 (board_id) WHERE revoked_at IS NULL 保证只生成一条
_INSERT_SHARE_SQL = """
INSERT INTO share_link (
  id, board_id, version_id, created_by, secret_hash, secret_ciphertext, secret_nonce,
  key_version, password_hash, row_scope, allow_detail, theme_accent, theme_mode, expires_at
)
VALUES (
  %s, %s, %s, %s, %s, %s, %s,
  %s, %s, %s::jsonb, %s, %s, %s,
  CASE WHEN %s::int IS NULL THEN NULL ELSE now() + make_interval(days => %s::int) END
)
ON CONFLICT (board_id) WHERE revoked_at IS NULL DO NOTHING
RETURNING id, expires_at
"""

# 我的分享列表与单看板当前链接共用查询，no_access 对外归入 ended，惰性到期同步补全原因与时间
_LIST_SHARES_SQL = """
SELECT
  s.id AS share_id,
  s.board_id,
  b.title AS board_title,
  (b.archived_at IS NOT NULL) AS board_archived,
  s.version_id,
  v.version_no,
  d.id AS source_id,
  d.name AS source_name,
  d.kind AS source_kind,
  s.row_scope,
  s.allow_detail,
  (s.password_hash IS NOT NULL) AS has_password,
  CASE WHEN st.state = 'no_access' THEN 'ended' ELSE st.state END AS public_state,
  CASE
    WHEN s.revoked_at IS NOT NULL THEN s.revoke_reason
    WHEN s.expires_at <= now() THEN 'expired'
    WHEN b.archived_at IS NOT NULL THEN 'archived'
    WHEN st.state = 'no_access' THEN 'access_lost'
    ELSE NULL
  END AS end_reason,
  s.created_at,
  s.expires_at,
  CASE
    WHEN s.revoked_at IS NOT NULL THEN s.revoked_at
    WHEN s.expires_at <= now() THEN s.expires_at
    WHEN b.archived_at IS NOT NULL THEN b.archived_at
    WHEN st.state = 'no_access' THEN now()
    ELSE NULL
  END AS ended_at,
  s.scope_revision AS revision,
  (
    (d.scope = 'personal' AND d.owner_id = b.owner_id)
    OR (d.scope = 'platform' AND EXISTS (
      SELECT 1 FROM source_grant g
      WHERE g.source_id = d.id AND g.user_id = b.owner_id AND g.revoked_at IS NULL
    ))
  ) AS has_source_access
FROM share_state st
JOIN share_link s ON s.id = st.share_id
JOIN board b ON b.id = st.board_id
JOIN board_version v ON v.id = st.version_id
JOIN data_source d ON d.id = v.source_id
WHERE st.owner_id = %(owner_id)s
  AND (%(board_id)s::uuid IS NULL OR st.board_id = %(board_id)s)
  AND (
    %(state)s::text IS NULL
    OR (%(state)s = 'active' AND st.state IN ('ok', 'paused', 'detached'))
    OR (%(state)s = 'ended' AND st.state IN ('ended', 'no_access'))
    OR (%(state)s NOT IN ('active', 'ended') AND st.state = %(state)s)
  )
  AND (
    %(before_at)s::timestamptz IS NULL
    OR (s.created_at, s.id) < (%(before_at)s::timestamptz, %(before_id)s::uuid)
  )
ORDER BY s.created_at DESC, s.id DESC
LIMIT %(limit)s
"""

_BOARD_PREVIOUS_SHARE_SQL = """
SELECT
  s.id AS share_id,
  CASE
    WHEN s.revoked_at IS NOT NULL THEN s.revoke_reason
    WHEN s.expires_at <= now() THEN 'expired'
    WHEN b.archived_at IS NOT NULL THEN 'archived'
    ELSE 'access_lost'
  END AS end_reason,
  CASE
    WHEN s.revoked_at IS NOT NULL THEN s.revoked_at
    WHEN s.expires_at <= now() THEN s.expires_at
    WHEN b.archived_at IS NOT NULL THEN b.archived_at
    ELSE now()
  END AS ended_at
FROM share_state st
JOIN share_link s ON s.id = st.share_id
JOIN board b ON b.id = st.board_id
WHERE st.board_id = %s
  AND st.state IN ('ended', 'no_access')
ORDER BY ended_at DESC, s.id DESC
LIMIT 1
"""

_ADMIN_USER_SHARES_SQL = """
SELECT
  s.id AS share_id,
  b.title AS board_title,
  s.created_at,
  s.expires_at,
  st.state
FROM share_state st
JOIN share_link s ON s.id = st.share_id
JOIN board b ON b.id = st.board_id
WHERE st.owner_id = %(owner_id)s
  AND st.state IN ('ok', 'paused', 'detached')
  AND (
    %(before_at)s::timestamptz IS NULL
    OR (s.created_at, s.id) < (%(before_at)s::timestamptz, %(before_id)s::uuid)
  )
ORDER BY s.created_at DESC, s.id DESC
LIMIT %(limit)s
"""


def build_share_url(share_id: UUID, secret: str) -> str:
    """拼装分享链接，密钥放在 ``#`` 之后，浏览器不会随请求发往服务端。"""
    base = settings.TAO_PUBLIC_URL.rstrip("/")
    return f"{base}/s/{encode_id('share', share_id)}#k={secret}"


def _decrypt_secret(share: ShareLink) -> str:
    """解密链接密钥，仅在当前所有者复制或幂等重放时调用。"""
    raw = crypto.unseal(
        bytes(share.secret_ciphertext),
        bytes(share.secret_nonce),
        share.key_version,
        aad=share.id.bytes,
    )
    return raw.decode("ascii")


def _link_result(share: ShareLink, secret: str, *, created: bool) -> dict[str, Any]:
    return {
        "created": created,
        "share_id": encode_id("share", share.id),
        "url": build_share_url(share.id, secret),
        "expires_at": share.expires_at,
        "has_password": share.password_hash is not None,
    }


def resolve_row_scope_views(
    source_id: UUID, raw_scope: Sequence[dict[str, Any]], *, show_names: bool = True
) -> list[dict[str, Any]]:
    """把库里保存的 ``row_scope`` 补上当前仍开放字段的中文名称；未开放或缺失时名称为空。"""
    if not raw_scope:
        return []
    names: dict[str, str] = {}
    if show_names:
        field_uuids = [
            uid for item in raw_scope if (uid := try_decode_id("field", item.get("field", "")))
        ]
        if field_uuids:
            for fid, display_name in CatalogField.objects.filter(
                id__in=field_uuids,
                table__source_id=source_id,
                is_open=True,
                table__is_open=True,
            ).values_list("id", "display_name"):
                names[encode_id("field", fid)] = display_name
    return [
        {
            "field": item["field"],
            "name": names.get(item["field"]),
            "in": list(item.get("in") or []),
        }
        for item in raw_scope
    ]


def _batch_open_field_names(pairs: Sequence[tuple[UUID, str]]) -> dict[tuple[UUID, str], str]:
    """批量读取一批 ``(source_id, field_ref)`` 的开放字段显示名，避免列表页 N+1 查询。"""
    source_ids: set[UUID] = set()
    field_uuids: set[UUID] = set()
    for src_id, ref in pairs:
        if (fid := try_decode_id("field", ref)) is not None:
            source_ids.add(src_id)
            field_uuids.add(fid)
    if not field_uuids:
        return {}
    found: dict[tuple[UUID, str], str] = {}
    for src_id, fid, display_name in CatalogField.objects.filter(
        id__in=field_uuids,
        table__source_id__in=source_ids,
        is_open=True,
        table__is_open=True,
    ).values_list("table__source_id", "id", "display_name"):
        found[(src_id, encode_id("field", fid))] = display_name
    return found


def _parse_row_scope(raw: Any) -> list[dict[str, Any]]:
    """兼容原生查询返回 JSON 字符串与 ORM 返回列表两种形态。"""
    if not raw:
        return []
    if isinstance(raw, str):
        return json.loads(raw)
    return list(raw)


def _format_share_item(
    row: dict[str, Any], field_names: dict[tuple[UUID, str], str]
) -> dict[str, Any]:
    raw_scope = _parse_row_scope(row["row_scope"])
    src_id: UUID = row["source_id"]
    allow_names = bool(row["has_source_access"])
    scope_views = [
        {
            "field": item["field"],
            "name": field_names.get((src_id, item["field"])) if allow_names else None,
            "in": list(item.get("in") or []),
        }
        for item in raw_scope
    ]
    return {
        "share_id": encode_id("share", row["share_id"]),
        "board": {
            "id": encode_id("board", row["board_id"]),
            "title": row["board_title"],
            "archived": bool(row["board_archived"]),
        },
        "version": {
            "id": encode_id("version", row["version_id"]),
            "version_no": row["version_no"],
        },
        "source": {
            "id": encode_id("source", src_id),
            "name": row["source_name"],
            "kind": row["source_kind"],
        },
        "row_scope": scope_views,
        "allow_detail": bool(row["allow_detail"]),
        "has_password": bool(row["has_password"]),
        "state": row["public_state"],
        "end_reason": row["end_reason"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "ended_at": row["ended_at"],
        "revision": row["revision"],
    }


def _load_version_catalog(version: BoardVersion, source: DataSource) -> Catalog:
    """加载版本当前生效结构的目录快照；文件来源若已解除数据绑定则抛 409 ``DATA_DETACHED``。"""
    if source.kind in _FILE_SOURCE_KINDS:
        binding = VersionDataBinding.objects.filter(version_id=version.id).first()
        if binding is not None and (binding.state == "detached" or binding.file_version_id is None):
            raise Problem("DATA_DETACHED", "该版本已解除数据绑定，请先重新绑定数据")
        structure_id = (
            binding.structure_id if binding and binding.structure_id else version.structure_id
        )
    else:
        structure_id = source.current_structure_id or version.structure_id
    return catalog_resolve.load(version.source_id, structure_id)


def _widget_title(widget: Widget) -> str | None:
    """取组件对外展示的标题，纯文字等无标题组件返回 ``None``。"""
    props = widget.props
    if hasattr(props, "title"):
        return props.title
    if widget.type == "heading" and hasattr(props, "text"):
        return props.text
    if hasattr(props, "label"):
        return props.label
    return None


def _widgets_for_plans(page: PageDoc, plan_ids: set[str]) -> list[dict[str, Any]]:
    """找出页签和下钻面板中绑定了指定计划的全部组件。"""
    out: list[dict[str, Any]] = []
    for container in (*page.pages, *page.panels):
        for widget in container.widgets:
            binding = getattr(widget, "binding", None)
            if binding is not None and binding.plan_id in plan_ids:
                out.append(
                    {
                        "widget_id": widget.id,
                        "title": _widget_title(widget),
                        "page_title": container.title,
                        "plan_id": binding.plan_id,
                    }
                )
    return out


def _plan_supports_row_limits(
    analysis: Analysis,
    plan: Plan,
    catalog: Catalog,
    empty_params: ResolvedParams,
    row_limits: Sequence[RowLimit],
) -> bool:
    """检查单份计划能否按全部 ``row_limits`` 过滤，与查询引擎共用同一套计算树规则。"""
    try:
        build_tree(analysis, plan, catalog, empty_params, row_limits=row_limits)
        return True
    except RuleViolation as exc:
        if exc.rule == "SCOPE_UNSUPPORTED":
            return False
        # 计划因其他字段关闭等原因无法建树时，仍须核对所有范围字段均位于基表或关联表中
        table_ids = (plan.base.table, *(lk.table for lk in plan.lookups))
        for limit in row_limits:
            reachable = any(
                (tbl := catalog.tables.get(tid)) is not None
                and tbl.is_open
                and (fld := tbl.fields.get(limit.field_id)) is not None
                and fld.is_open
                for tid in table_ids
            )
            if not reachable:
                return False
        return True


def _validate_row_scope(
    version: BoardVersion, catalog: Catalog, raw_items: Sequence[Any]
) -> list[dict[str, Any]]:
    """校验分享范围的字段合法性与覆盖能力，有计划限制不住时抛 422 并列出相关组件。"""
    if not raw_items:
        return []
    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    row_limits: list[RowLimit] = []
    for idx, item in enumerate(raw_items):
        field_ref = item.field
        if field_ref in seen:
            raise Problem(
                "VALIDATION_FAILED",
                "分享范围包含重复字段",
                details={
                    "errors": [{"field": f"row_scope.{idx}.field", "message": "存在重复字段"}]
                },
            )
        seen.add(field_ref)
        if try_decode_id("field", field_ref) is None:
            raise Problem(
                "VALIDATION_FAILED",
                "分享范围包含无效字段编号",
                details={
                    "errors": [{"field": f"row_scope.{idx}.field", "message": "字段编号不正确"}]
                },
            )
        values = list(dict.fromkeys(item.in_))
        normalized.append({"field": field_ref, "in": values})
        row_limits.append(RowLimit(field_id=field_ref, values=tuple(values)))

    for idx, limit in enumerate(row_limits):
        finfo = catalog.field(limit.field_id)
        tinfo = catalog.tables.get(finfo.table_id) if finfo is not None else None
        if finfo is None or tinfo is None or not tinfo.is_open or not finfo.is_open:
            raise Problem(
                "VALIDATION_FAILED",
                "分享范围包含不存在或未开放的字段",
                details={
                    "errors": [{"field": f"row_scope.{idx}.field", "message": "字段不存在或未开放"}]
                },
            )

    analysis = Analysis.model_validate(version.analysis)
    page = PageDoc.model_validate(version.page)
    empty_params = ResolvedParams(values={}, bound={}, window=None)
    unsupported: list[str] = []
    for plan in analysis.plans:
        if not _plan_supports_row_limits(analysis, plan, catalog, empty_params, row_limits):
            unsupported.append(plan.id)

    if unsupported:
        widgets = _widgets_for_plans(page, set(unsupported))
        raise Problem(
            "VALIDATION_FAILED",
            "部分组件无法按所选范围限制数据，请调整范围或看板",
            details={"rule": "SCOPE_UNSUPPORTED", "widgets": widgets, "plan_ids": unsupported},
        )
    return normalized


def _exposed_fields_in_order(analysis: Analysis, *, allow_detail: bool) -> list[str]:
    """收集访客在指定 ``allow_detail`` 下可触达的字段编号（保持出现顺序并去重）。"""
    seen: set[str] = set()
    ordered: list[str] = []

    def add(fid: str) -> None:
        if fid not in seen:
            seen.add(fid)
            ordered.append(fid)

    for plan in analysis.plans:
        if plan.mode == "detail" and not allow_detail:
            continue
        for dim in plan.dimensions:
            add(dim.field)
        for col in plan.columns:
            if hasattr(col, "field"):
                add(col.field)
        for pc in plan.calibers:
            for binding in pc.inputs.values():
                if isinstance(binding, FieldBinding):
                    add(binding.field)
        for rollup in plan.rollups:
            for measure in rollup.measures:
                if measure.field is not None:
                    add(measure.field)
            for rf in rollup.filters:
                add(rf.field)
        for flt in plan.filters:
            if isinstance(flt, SearchFilter):
                for target in flt.targets:
                    add(target.field)
            elif isinstance(flt, FieldFilter):
                add(flt.field)
    return ordered


def _exposed_widgets(
    page: PageDoc, analysis: Analysis, *, allow_detail: bool
) -> dict[str, dict[str, Any]]:
    """列出访客在指定 ``allow_detail`` 下可见的组件映射（按页面顺序）。"""
    detail_plans = {p.id for p in analysis.plans if p.mode == "detail"}
    out: dict[str, dict[str, Any]] = {}
    for container in (*page.pages, *page.panels):
        for widget in container.widgets:
            binding = getattr(widget, "binding", None)
            if binding is not None and binding.plan_id in detail_plans and not allow_detail:
                continue
            out[widget.id] = {
                "widget_id": widget.id,
                "title": _widget_title(widget),
                "page_title": container.title,
            }
    return out


def _exposed_detail_tables(analysis: Analysis, *, allow_detail: bool) -> list[str]:
    """收集访客可查看明细的表编号（保持出现顺序并去重）。"""
    if not allow_detail:
        return []
    seen: set[str] = set()
    ordered: list[str] = []
    for plan in analysis.plans:
        if plan.mode == "detail" and plan.base.table not in seen:
            seen.add(plan.base.table)
            ordered.append(plan.base.table)
    return ordered


def _compute_exposure_diff(
    old_version: BoardVersion,
    old_allow_detail: bool,
    new_version: BoardVersion,
    new_allow_detail: bool,
    new_catalog: Catalog,
) -> dict[str, list[dict[str, Any]]]:
    """对比旧绑定与新绑定，计算新增暴露的字段、组件和明细表。"""
    old_analysis = Analysis.model_validate(old_version.analysis)
    old_page = PageDoc.model_validate(old_version.page)
    new_analysis = Analysis.model_validate(new_version.analysis)
    new_page = PageDoc.model_validate(new_version.page)

    old_fields = set(_exposed_fields_in_order(old_analysis, allow_detail=old_allow_detail))
    added_fields: list[dict[str, Any]] = []
    for fid in _exposed_fields_in_order(new_analysis, allow_detail=new_allow_detail):
        if fid in old_fields:
            continue
        finfo = new_catalog.field(fid)
        tinfo = new_catalog.tables.get(finfo.table_id) if finfo is not None else None
        if finfo is None or tinfo is None or not finfo.is_open or not tinfo.is_open:
            continue
        added_fields.append(
            {"field_id": fid, "name": finfo.display_name, "table_name": tinfo.display_name}
        )

    old_widgets = _exposed_widgets(old_page, old_analysis, allow_detail=old_allow_detail)
    new_widgets = _exposed_widgets(new_page, new_analysis, allow_detail=new_allow_detail)
    added_widgets = [info for wid, info in new_widgets.items() if wid not in old_widgets]

    old_tables = set(_exposed_detail_tables(old_analysis, allow_detail=old_allow_detail))
    added_tables: list[dict[str, Any]] = []
    for tid in _exposed_detail_tables(new_analysis, allow_detail=new_allow_detail):
        if tid in old_tables:
            continue
        tinfo = new_catalog.tables.get(tid)
        if tinfo is None or not tinfo.is_open:
            continue
        added_tables.append({"table_id": tid, "name": tinfo.display_name})

    return {"fields": added_fields, "widgets": added_widgets, "detail_tables": added_tables}


# ---------------------------------------------------------------- 所有者管理
def list_shares(
    user_id: UUID,
    *,
    state: str | None = None,
    cursor: str | None = None,
    limit: int = limits.PAGE_DEFAULT,
) -> tuple[list[dict[str, Any]], str | None]:
    """列出当前用户作为看板当前所有者的全部分享，新的在前，不含链接本身。"""
    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "shares", "user": user_id, "state": state}
    before_at: datetime | None = None
    before_id: UUID | None = None
    if cursor:
        pos = decode_cursor(cursor, bind=bind)
        before_at = datetime.fromisoformat(pos[0])
        before_id = UUID(pos[1])

    found = rows(
        _LIST_SHARES_SQL,
        {
            "owner_id": user_id,
            "board_id": None,
            "state": state,
            "before_at": before_at,
            "before_id": before_id,
            "limit": limit + 1,
        },
    )
    page_rows = found[:limit]
    more = len(found) > limit

    pairs = [
        (r["source_id"], item["field"])
        for r in page_rows
        if r["has_source_access"]
        for item in _parse_row_scope(r["row_scope"])
    ]
    field_names = _batch_open_field_names(pairs)
    items = [_format_share_item(r, field_names) for r in page_rows]

    next_cursor = None
    if more and page_rows:
        last = page_rows[-1]
        next_cursor = encode_cursor(
            [last["created_at"].isoformat(), str(last["share_id"])], bind=bind
        )
    return items, next_cursor


def get_board_share(user_id: UUID, board_id: UUID) -> tuple[dict[str, Any], int | None]:
    """查询看板当前的有效链接及上一条失效记录；有当前链接时同时返回其修订号。"""
    board = Board.objects.filter(id=board_id, owner_id=user_id).values("id").first()
    if board is None:
        raise Problem("NOT_FOUND")

    current_rows = rows(
        _LIST_SHARES_SQL,
        {
            "owner_id": user_id,
            "board_id": board_id,
            "state": "active",
            "before_at": None,
            "before_id": None,
            "limit": 1,
        },
    )
    active_row = current_rows[0] if current_rows else None
    current: dict[str, Any] | None = None
    revision: int | None = None
    if active_row is not None:
        pairs = [
            (active_row["source_id"], item["field"])
            for item in _parse_row_scope(active_row["row_scope"])
            if active_row["has_source_access"]
        ]
        current = _format_share_item(active_row, _batch_open_field_names(pairs))
        revision = active_row["revision"]

    prev_rows = rows(_BOARD_PREVIOUS_SHARE_SQL, [board_id])
    previous: dict[str, Any] | None = None
    if prev_rows:
        prev = prev_rows[0]
        previous = {
            "share_id": encode_id("share", prev["share_id"]),
            "end_reason": prev["end_reason"],
            "ended_at": prev["ended_at"],
        }

    return {"current": current, "previous": previous}, revision


def _idempotency_body(board_id: UUID, payload: Any | None) -> dict[str, Any]:
    """构造分享请求的幂等比对体，密码仅保留带主密钥的指纹，绝不落明文。"""
    if payload is None:
        return {"board_id": str(board_id), "settings": None}
    raw_password = payload.password.get_secret_value() if payload.password is not None else None
    return {
        "board_id": str(board_id),
        "version_id": payload.version_id,
        "row_scope": [{"field": r.field, "in": list(r.in_)} for r in payload.row_scope],
        "allow_detail": payload.allow_detail,
        "expires_in_days": payload.expires_in_days,
        "password_fp": idempotency.secret_fingerprint("share.password", raw_password),
        "theme": {"accent": payload.theme.accent, "mode": payload.theme.mode},
        "risk_acknowledged": payload.risk_acknowledged,
    }


def share_board(
    actor: CurrentUser,
    board_id: UUID,
    *,
    payload: Any | None,
    idempotency_key: str,
) -> tuple[int, dict[str, Any]]:
    """分享看板：有有效链接直接解密返回（200），没有才按设置创建（201）。

    使用 ``idempotency.claim`` 做幂等保护，幂等记录只存 ``share_id`` 和 ``created``，重放时
    重新解密生成 URL；并发创建由看板锁与数据库部分唯一索引双重保证只生成一条。
    """
    idem_body = _idempotency_body(board_id, payload)
    target_version_id = decode_id("version", payload.version_id) if payload is not None else None

    with atomic():
        assert_active(actor.id)

        replay = idempotency.claim(actor.id, "share.create", idempotency_key, idem_body)
        if replay is not None:
            replayed_id = UUID(replay.response["share_id"])
            replayed = (
                ShareLink.objects.select_related("board")
                .filter(id=replayed_id, board__owner_id=actor.id)
                .first()
            )
            if replayed is None:
                raise Problem("NOT_FOUND")
            secret = _decrypt_secret(replayed)
            return replay.status_code, _link_result(
                replayed, secret, created=bool(replay.response["created"])
            )

        # 预读看板、已有有效链接和目标版本的来源 ID，以便按全局顺序先锁 data_source 再锁 board
        board_meta = (
            Board.objects.filter(id=board_id, owner_id=actor.id).values("id", "source_id").first()
        )
        if board_meta is None:
            raise Problem("NOT_FOUND")

        source_ids: set[UUID] = {board_meta["source_id"]}
        existing_meta = (
            ShareLink.objects.filter(board_id=board_id, revoked_at__isnull=True)
            .values("version_id")
            .first()
        )
        if existing_meta is not None:
            ev_source = (
                BoardVersion.objects.filter(id=existing_meta["version_id"])
                .values_list("source_id", flat=True)
                .first()
            )
            if ev_source is not None:
                source_ids.add(ev_source)
        if target_version_id is not None:
            tv_source = (
                BoardVersion.objects.filter(id=target_version_id, board_id=board_id)
                .values_list("source_id", flat=True)
                .first()
            )
            if tv_source is not None:
                source_ids.add(tv_source)

        locked_sources = {s.id: s for s in lock_many(DataSource, source_ids, share=True)}
        board = lock(Board, board_id)
        if board.owner_id != actor.id:
            raise Problem("NOT_FOUND")
        if board.archived_at is not None:
            raise Problem("BOARD_ARCHIVED", "看板已归档，请先恢复看板后再分享")

        # 先把到期的链接写成永久失效，腾出唯一索引位置
        execute(_EXPIRE_BOARD_SHARES_SQL, [board_id])

        existing = ShareLink.objects.filter(board_id=board_id, revoked_at__isnull=True).first()
        if existing is not None:
            ev = BoardVersion.objects.get(id=existing.version_id)
            if ev.source_id not in locked_sources:
                lock(DataSource, ev.source_id, share=True)
            if not catalog_resolve.has_grant(ev.source_id, actor.id):
                # 兜底：若存在漏标的失权链接，标记失效并拒绝
                execute(
                    """
                    UPDATE share_link
                    SET revoked_at = now(), revoke_reason = 'access_lost',
                        scope_revision = scope_revision + 1, updated_at = now()
                    WHERE id = %s AND revoked_at IS NULL
                    """,
                    [existing.id],
                )
                raise Problem("ACCESS_REVOKED", "你已没有这个数据源的权限，无法继续分享")
            secret = _decrypt_secret(existing)
            idempotency.complete(
                actor.id,
                "share.create",
                idempotency_key,
                {"share_id": str(existing.id), "created": False},
                status_code=200,
            )
            return 200, _link_result(existing, secret, created=False)

        if payload is None:
            if not catalog_resolve.has_grant(board.source_id, actor.id):
                raise Problem("ACCESS_REVOKED", "你没有这个数据源的权限，无法分享")
            raise Problem("SHARE_SETTINGS_REQUIRED")

        assert target_version_id is not None
        version = BoardVersion.objects.filter(id=target_version_id, board_id=board_id).first()
        if version is None:
            raise Problem("NOT_FOUND", "没有找到这个看板版本")

        source = locked_sources.get(version.source_id) or lock(
            DataSource, version.source_id, share=True
        )
        if source.deleted_at is not None or not catalog_resolve.has_grant(
            version.source_id, actor.id
        ):
            raise Problem("ACCESS_REVOKED", "你没有这个数据源的权限，无法分享")

        catalog = _load_version_catalog(version, source)
        normalized_scope = _validate_row_scope(version, catalog, payload.row_scope)

        raw_password = payload.password.get_secret_value() if payload.password is not None else None
        if raw_password is not None:
            passwords.check_strength(raw_password, field="password", need_letter_and_digit=False)
            password_hash: str | None = passwords.hash_password(raw_password)
        else:
            password_hash = None

        share_id = new_uuid()
        secret = secrets.token_urlsafe(24)
        secret_hash = hashlib.sha256(secret.encode("ascii")).digest()
        sealed = crypto.seal(secret.encode("ascii"), aad=share_id.bytes)

        with connection.cursor() as cur:
            cur.execute(
                _INSERT_SHARE_SQL,
                [
                    share_id,
                    board.id,
                    version.id,
                    actor.id,
                    secret_hash,
                    sealed.ciphertext,
                    sealed.nonce,
                    sealed.key_version,
                    password_hash,
                    json.dumps(normalized_scope, ensure_ascii=False),
                    payload.allow_detail,
                    payload.theme.accent,
                    payload.theme.mode,
                    payload.expires_in_days,
                    payload.expires_in_days,
                ],
            )
            inserted = cur.fetchone()

        if inserted is None:
            # 并发兜底：读取先提交的有效链接并解密返回
            winner = ShareLink.objects.get(board_id=board_id, revoked_at__isnull=True)
            winner_secret = _decrypt_secret(winner)
            idempotency.complete(
                actor.id,
                "share.create",
                idempotency_key,
                {"share_id": str(winner.id), "created": False},
                status_code=200,
            )
            return 200, _link_result(winner, winner_secret, created=False)

        inserted_id, inserted_expires_at = inserted
        audit.record(
            "share.create",
            target_kind="share",
            target_id=inserted_id,
            actor_id=actor.id,
            source_id=version.source_id,
            detail={
                "name": board.title,
                "board_id": encode_id("board", board.id),
                "version_id": encode_id("version", version.id),
                "version_no": version.version_no,
                "has_password": password_hash is not None,
                "allow_detail": payload.allow_detail,
                "row_scope_fields": [item["field"] for item in normalized_scope],
                "expires_in_days": payload.expires_in_days,
            },
        )
        log.info(
            "share_created",
            extra={
                "share_id": str(inserted_id),
                "board_id": str(board.id),
                "version_id": str(version.id),
                "has_password": password_hash is not None,
            },
        )
        idempotency.complete(
            actor.id,
            "share.create",
            idempotency_key,
            {"share_id": str(inserted_id), "created": True},
            status_code=201,
        )
        return 201, {
            "created": True,
            "share_id": encode_id("share", inserted_id),
            "url": build_share_url(inserted_id, secret),
            "expires_at": inserted_expires_at,
            "has_password": password_hash is not None,
        }


def update_share_binding(
    actor: CurrentUser,
    share_id: UUID,
    *,
    version_id: UUID,
    row_scope: Sequence[Any],
    allow_detail: bool,
    dry_run: bool,
    confirmed: bool,
    expected_revision: int,
) -> tuple[dict[str, Any], int]:
    """预览或更新分享绑定的版本、范围和明细开关。

    ``dry_run=True`` 仅计算新增暴露内容不写库；``confirmed=True`` 原子更新并递增
    ``scope_revision``，使访客旧会话立即失效。
    """
    if dry_run == confirmed:
        raise Problem("VALIDATION_FAILED", "dry_run 和 confirmed 必须且只能有一个为真")

    with atomic():
        if confirmed:
            assert_active(actor.id)

        meta = (
            ShareLink.objects.select_related("board")
            .filter(id=share_id, board__owner_id=actor.id)
            .values("id", "board_id", "version_id")
            .first()
        )
        if meta is None:
            raise Problem("NOT_FOUND")

        old_version = BoardVersion.objects.get(id=meta["version_id"])
        new_version = BoardVersion.objects.filter(id=version_id, board_id=meta["board_id"]).first()
        if new_version is None:
            raise Problem("NOT_FOUND", "没有找到这个看板版本")

        source_ids = {old_version.source_id, new_version.source_id}
        locked_sources = {s.id: s for s in lock_many(DataSource, source_ids, share=True)}
        board = lock(Board, meta["board_id"], share=True)
        if board.owner_id != actor.id:
            raise Problem("NOT_FOUND")
        share = lock(ShareLink, share_id, share=dry_run)

        if board.archived_at is not None:
            raise Problem("BOARD_ARCHIVED", "看板已归档，无法更新分享")

        state_row = rows("SELECT state FROM share_state WHERE share_id = %s", [share_id])
        if not state_row or state_row[0]["state"] in ("ended", "no_access"):
            raise Problem("STATE_CONFLICT", "链接已失效，请重新分享")

        if share.scope_revision != expected_revision:
            raise Problem(
                "REVISION_CONFLICT",
                "分享设置已被修改，请重新加载",
                details={"current_revision": share.scope_revision},
            )

        new_source = locked_sources[new_version.source_id]
        if new_source.deleted_at is not None or not catalog_resolve.has_grant(
            new_version.source_id, actor.id
        ):
            raise Problem("ACCESS_REVOKED", "你没有目标版本数据源的权限")

        new_catalog = _load_version_catalog(new_version, new_source)
        normalized_scope = _validate_row_scope(new_version, new_catalog, row_scope)
        added = _compute_exposure_diff(
            old_version,
            bool(share.allow_detail),
            new_version,
            allow_detail,
            new_catalog,
        )

        if dry_run:
            return (
                {
                    "applied": False,
                    "share_id": encode_id("share", share.id),
                    "revision": share.scope_revision,
                    "added": added,
                },
                share.scope_revision,
            )

        new_revision = share.scope_revision + 1
        updated = execute(
            """
            UPDATE share_link
            SET version_id = %s, row_scope = %s::jsonb, allow_detail = %s,
                scope_revision = %s, updated_at = now()
            WHERE id = %s AND revoked_at IS NULL
            """,
            [
                new_version.id,
                json.dumps(normalized_scope, ensure_ascii=False),
                allow_detail,
                new_revision,
                share.id,
            ],
        )
        if updated == 0:
            raise Problem("STATE_CONFLICT", "链接已失效，请重新分享")

        audit.record(
            "share.update_binding",
            target_kind="share",
            target_id=share.id,
            actor_id=actor.id,
            source_id=new_version.source_id,
            detail={
                "name": board.title,
                "board_id": encode_id("board", board.id),
                "old_version_id": encode_id("version", old_version.id),
                "version_id": encode_id("version", new_version.id),
                "version_no": new_version.version_no,
                "allow_detail": allow_detail,
                "row_scope_fields": [item["field"] for item in normalized_scope],
                "revision": new_revision,
            },
        )
        log.info(
            "share_binding_updated",
            extra={
                "share_id": str(share.id),
                "version_id": str(new_version.id),
                "revision": new_revision,
            },
        )
        return (
            {
                "applied": True,
                "share_id": encode_id("share", share.id),
                "revision": new_revision,
                "added": added,
            },
            new_revision,
        )


def revoke_share(actor: CurrentUser, share_id: UUID) -> dict[str, Any]:
    """当前所有者取消分享，天然幂等：重复调用返回首次失效的时间和原因。"""
    with atomic():
        assert_active(actor.id)

        meta = (
            ShareLink.objects.select_related("board")
            .filter(id=share_id, board__owner_id=actor.id)
            .values("id", "board_id", "version_id")
            .first()
        )
        if meta is None:
            raise Problem("NOT_FOUND")

        board = lock(Board, meta["board_id"], share=True)
        if board.owner_id != actor.id:
            raise Problem("NOT_FOUND")
        share = lock(ShareLink, share_id)

        if share.revoked_at is not None:
            return {
                "share_id": encode_id("share", share.id),
                "end_reason": share.revoke_reason,
                "ended_at": share.revoked_at,
            }

        # 已到期的链接先落为 expired，避免覆写成 revoked
        expired = rows(
            """
            UPDATE share_link
            SET revoked_at = expires_at, revoke_reason = 'expired',
                scope_revision = scope_revision + 1, updated_at = now()
            WHERE id = %s AND revoked_at IS NULL AND expires_at <= now()
            RETURNING revoke_reason, revoked_at
            """,
            [share.id],
        )
        if expired:
            return {
                "share_id": encode_id("share", share.id),
                "end_reason": expired[0]["revoke_reason"],
                "ended_at": expired[0]["revoked_at"],
            }

        done = rows(
            """
            UPDATE share_link
            SET revoked_at = now(), revoke_reason = 'revoked',
                scope_revision = scope_revision + 1, updated_at = now()
            WHERE id = %s AND revoked_at IS NULL
            RETURNING revoke_reason, revoked_at
            """,
            [share.id],
        )
        source_id = (
            BoardVersion.objects.filter(id=share.version_id)
            .values_list("source_id", flat=True)
            .first()
        )
        audit.record(
            "share.revoke",
            target_kind="share",
            target_id=share.id,
            actor_id=actor.id,
            source_id=source_id,
            detail={
                "name": board.title,
                "board_id": encode_id("board", board.id),
                "reason": "所有者取消分享",
            },
        )
        log.info("share_revoked", extra={"share_id": str(share.id), "board_id": str(board.id)})
        return {
            "share_id": encode_id("share", share.id),
            "end_reason": done[0]["revoke_reason"],
            "ended_at": done[0]["revoked_at"],
        }


# ---------------------------------------------------------------- 管理员撤销
def list_user_shares(
    viewer_id: UUID,
    target_user_id: UUID,
    *,
    cursor: str | None = None,
    limit: int = limits.PAGE_DEFAULT,
) -> tuple[list[dict[str, Any]], str | None]:
    """管理员查看某账号名下的有效链接（``ok`` / ``paused`` / ``detached``），不含链接与范围。"""
    if not UserAccount.objects.filter(id=target_user_id).exists():
        raise Problem("NOT_FOUND")

    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "admin_user_shares", "viewer": viewer_id, "target": target_user_id}
    before_at: datetime | None = None
    before_id: UUID | None = None
    if cursor:
        pos = decode_cursor(cursor, bind=bind)
        before_at = datetime.fromisoformat(pos[0])
        before_id = UUID(pos[1])

    found = rows(
        _ADMIN_USER_SHARES_SQL,
        {
            "owner_id": target_user_id,
            "before_at": before_at,
            "before_id": before_id,
            "limit": limit + 1,
        },
    )
    page_rows = found[:limit]
    more = len(found) > limit
    items = [
        {
            "share_id": encode_id("share", r["share_id"]),
            "board_title": r["board_title"],
            "created_at": r["created_at"],
            "expires_at": r["expires_at"],
            "state": r["state"],
        }
        for r in page_rows
    ]
    next_cursor = None
    if more and page_rows:
        last = page_rows[-1]
        next_cursor = encode_cursor(
            [last["created_at"].isoformat(), str(last["share_id"])], bind=bind
        )
    return items, next_cursor


def admin_revoke_share(actor: CurrentUser, share_id: UUID) -> dict[str, Any]:
    """管理员撤销已停用账号名下的分享链接；所有者账号仍启用时返回 409 ``STATE_CONFLICT``。"""
    with atomic():
        meta = (
            ShareLink.objects.select_related("board")
            .filter(id=share_id)
            .values("id", "board_id", "board__owner_id", "version_id")
            .first()
        )
        if meta is None:
            raise Problem("NOT_FOUND")
        owner_id: UUID = meta["board__owner_id"]

        # 按编号顺序共享锁操作人和所有者账号，与资产交接的独占锁互斥
        locked_users = {a.id: a for a in lock_many(UserAccount, {actor.id, owner_id}, share=True)}
        me = locked_users.get(actor.id)
        if me is None or not me.is_active or me.session_epoch != actor.session_epoch:
            raise Problem("UNAUTHENTICATED")
        if me.role != "admin":
            raise Problem("FORBIDDEN")

        owner = locked_users.get(owner_id)
        if owner is None:
            raise Problem("NOT_FOUND")

        board = lock(Board, meta["board_id"], share=True)
        if board.owner_id != owner_id:
            raise Problem("STATE_CONFLICT", "看板归属已变更，请刷新后重试")
        if owner.is_active:
            raise Problem(
                "STATE_CONFLICT", "所有者账号仍处于启用状态，只有账号停用后管理员才能直接撤销其分享"
            )

        share = lock(ShareLink, share_id)
        if share.revoked_at is not None:
            return {
                "share_id": encode_id("share", share.id),
                "end_reason": share.revoke_reason,
                "ended_at": share.revoked_at,
            }

        expired = rows(
            """
            UPDATE share_link
            SET revoked_at = expires_at, revoke_reason = 'expired',
                scope_revision = scope_revision + 1, updated_at = now()
            WHERE id = %s AND revoked_at IS NULL AND expires_at <= now()
            RETURNING revoke_reason, revoked_at
            """,
            [share.id],
        )
        if expired:
            return {
                "share_id": encode_id("share", share.id),
                "end_reason": expired[0]["revoke_reason"],
                "ended_at": expired[0]["revoked_at"],
            }

        done = rows(
            """
            UPDATE share_link
            SET revoked_at = now(), revoke_reason = 'admin_revoked',
                scope_revision = scope_revision + 1, updated_at = now()
            WHERE id = %s AND revoked_at IS NULL
            RETURNING revoke_reason, revoked_at
            """,
            [share.id],
        )
        source_id = (
            BoardVersion.objects.filter(id=share.version_id)
            .values_list("source_id", flat=True)
            .first()
        )
        audit.record(
            "share.admin_revoke",
            target_kind="share",
            target_id=share.id,
            actor_id=actor.id,
            source_id=source_id,
            detail={
                "name": board.title,
                "board_id": encode_id("board", board.id),
                "owner_id": encode_id("user", owner.id),
                "reason": "管理员撤销已停用账号的分享",
            },
        )
        log.info(
            "share_admin_revoked",
            extra={
                "share_id": str(share.id),
                "board_id": str(board.id),
                "actor_id": str(actor.id),
            },
        )
        return {
            "share_id": encode_id("share", share.id),
            "end_reason": done[0]["revoke_reason"],
            "ended_at": done[0]["revoked_at"],
        }
