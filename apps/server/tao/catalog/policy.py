"""授权与开放范围：整份替换，收回授权时在同一事务里使分享失效。

遵循全局加锁顺序 ``user_account → data_source``：先对操作人和新授权账号加共享锁，再锁来源行并
比对 ``row_version``，防止并发改权或与资产交接产生死锁。
"""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from django.db.models import F
from django.db.models.functions import Now

from tao.accounts.models import UserAccount
from tao.accounts.service import CurrentUser, assert_active
from tao.audit import service as audit
from tao.catalog import ai_view
from tao.catalog.models import (
    BusinessKeyConfirmation,
    CatalogField,
    CatalogTable,
    Relation,
    RelationConfirmation,
    RelationKeyPair,
    SourceGrant,
)
from tao.common.db import CHANNEL_AI_SCOPE, atomic, lock, lock_many, notify, rows
from tao.common.errors import Problem
from tao.common.events import SourceAccessRevoked, SourceDataChanged, emit
from tao.common.ids import encode_id
from tao.sources.models import DataSource

# 与 share_state 视图保持一致，统计收回授权后会永久失效的链接数
_SHARES_ENDING_SQL = """
SELECT s.owner_id, count(*) AS cnt
FROM share_state s
JOIN board_version v ON v.id = s.version_id
WHERE v.source_id = %s
  AND s.owner_id = ANY(%s)
  AND s.state IN ('ok', 'paused', 'detached')
GROUP BY s.owner_id
"""


def _validate_platform_tables(
    tables: Sequence[dict[str, Any]],
    source_tables: dict[UUID, CatalogTable],
    source_fields: dict[UUID, CatalogField],
) -> dict[UUID, dict[str, Any]]:
    """校验平台来源的表与字段开放规则，返回按表 UUID 索引的配置映射。"""
    configs: dict[UUID, dict[str, Any]] = {}
    for item in tables:
        tid: UUID = item["table_id"]
        if tid in configs:
            raise Problem("VALIDATION_FAILED", "存在重复的表配置")
        ct = source_tables.get(tid)
        if ct is None:
            raise Problem("VALIDATION_FAILED", "包含不属于该来源的表")

        is_open = bool(item["is_open"])
        allow_detail = bool(item["allow_detail"])
        allow_sampling = bool(item["allow_sampling"])
        ai_visible = bool(item["ai_visible"])
        open_ids = set(item["open_field_ids"])
        ai_ids = set(item["ai_field_ids"])

        if not is_open:
            if ai_visible:
                raise Problem("VALIDATION_FAILED", "未开放的表不能允许 AI 使用")
            if open_ids or ai_ids:
                raise Problem("VALIDATION_FAILED", "未开放的表不能包含开放字段或 AI 字段")
        if not ai_set_valid(open_ids, ai_ids, ai_visible=ai_visible):
            if not ai_ids <= open_ids:
                raise Problem("VALIDATION_FAILED", "允许 AI 使用的字段必须是已开放字段的子集")
            raise Problem("VALIDATION_FAILED", "未允许 AI 使用的表不能指定 AI 字段")

        if ct.is_missing and (is_open or ai_visible or allow_detail or allow_sampling):
            raise Problem("VALIDATION_FAILED", "当前结构中已缺失的表不能设为开放或允许 AI 使用")

        for fid in open_ids | ai_ids:
            cf = source_fields.get(fid)
            if cf is None or cf.table_id != tid:
                raise Problem("VALIDATION_FAILED", "字段不属于指定的表")
            if cf.is_missing:
                raise Problem("VALIDATION_FAILED", "当前结构中已缺失的字段不能设为开放")

        configs[tid] = {
            "is_open": is_open,
            "allow_detail": allow_detail if is_open else False,
            "allow_sampling": allow_sampling,
            "ai_visible": ai_visible if is_open else False,
            "open_field_ids": open_ids,
            "ai_field_ids": ai_ids if (is_open and ai_visible) else set(),
        }
    return configs


def ai_set_valid(open_ids: set[UUID], ai_ids: set[UUID], *, ai_visible: bool) -> bool:
    """检查 AI 字段集是否合法：必须是开放字段子集，且表未开启 AI 时必须为空。"""
    if not ai_ids <= open_ids:
        return False
    if not ai_visible and ai_ids:
        return False
    return True


def _validate_personal_tables(
    tables: Sequence[dict[str, Any]],
    source_tables: dict[UUID, CatalogTable],
    source_fields: dict[UUID, CatalogField],
) -> dict[UUID, dict[str, Any]]:
    """校验个人文件的 AI 范围配置（表和字段对本人始终开放，这里只配置 AI 开关）。"""
    configs: dict[UUID, dict[str, Any]] = {}
    for item in tables:
        tid: UUID = item["table_id"]
        if tid in configs:
            raise Problem("VALIDATION_FAILED", "存在重复的表配置")
        ct = source_tables.get(tid)
        if ct is None:
            raise Problem("VALIDATION_FAILED", "包含不属于该来源的表")
        ai_visible = bool(item["ai_visible"])
        ai_ids = set(item["ai_field_ids"])
        if not ai_visible and ai_ids:
            raise Problem("VALIDATION_FAILED", "未允许 AI 使用的表不能指定 AI 字段")
        if ct.is_missing and (ai_visible or ai_ids):
            raise Problem("VALIDATION_FAILED", "当前结构中已缺失的表不能设为允许 AI 使用")
        for fid in ai_ids:
            cf = source_fields.get(fid)
            if cf is None or cf.table_id != tid:
                raise Problem("VALIDATION_FAILED", "字段不属于指定的表")
            if cf.is_missing:
                raise Problem("VALIDATION_FAILED", "当前结构中已缺失的字段不能设为允许 AI 使用")
        configs[tid] = {
            "ai_visible": ai_visible,
            "ai_field_ids": ai_ids if ai_visible else set(),
        }
    return configs


def _shares_ending_counts(source_id: UUID, revoked_user_ids: Sequence[UUID]) -> dict[UUID, int]:
    """统计每位将被收回授权的用户在该来源下即将永久失效的有效分享数。"""
    if not revoked_user_ids:
        return {}
    found = rows(_SHARES_ENDING_SQL, [source_id, list(revoked_user_ids)])
    return {r["owner_id"]: int(r["cnt"]) for r in found}


def _collect_unready_and_unusable(
    source_id: UUID,
    structure_id: UUID | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """汇总当前已开放但未就绪的表，以及已确认但键列未开放的关系。"""
    open_tables = list(
        CatalogTable.objects.filter(source_id=source_id, is_open=True, is_missing=False).order_by(
            "physical_schema", "physical_name", "id"
        )
    )
    open_table_ids = {t.id for t in open_tables}
    if structure_id is None:
        return (
            [{"table_id": encode_id("table", t.id), "name": t.display_name} for t in open_tables],
            [],
        )

    ready_table_ids = set(
        BusinessKeyConfirmation.objects.filter(
            structure_id=structure_id,
            table_id__in=open_table_ids,
            kind="identity",
            status="confirmed",
        ).values_list("table_id", flat=True)
    )
    unready_tables = [
        {"table_id": encode_id("table", t.id), "name": t.display_name}
        for t in open_tables
        if t.id not in ready_table_ids
    ]

    confirmed_rel_ids = list(
        RelationConfirmation.objects.filter(
            structure_id=structure_id,
            status="confirmed",
            relation__source_id=source_id,
        ).values_list("relation_id", flat=True)
    )
    if not confirmed_rel_ids or not open_table_ids:
        return unready_tables, []

    rels = list(
        Relation.objects.filter(
            id__in=confirmed_rel_ids,
            from_table_id__in=open_table_ids,
            to_table_id__in=open_table_ids,
        ).order_by("created_at", "id")
    )
    if not rels:
        return unready_tables, []

    pairs = list(
        RelationKeyPair.objects.filter(relation_id__in=[r.id for r in rels])
        .select_related("from_field", "to_field")
        .order_by("position")
    )
    pairs_by_rel: dict[UUID, list[RelationKeyPair]] = {}
    for p in pairs:
        pairs_by_rel.setdefault(p.relation_id, []).append(p)

    unusable_relations: list[dict[str, Any]] = []
    for r in rels:
        closed: list[str] = []
        seen: set[UUID] = set()
        for p in pairs_by_rel.get(r.id, ()):
            for fld in (p.from_field, p.to_field):
                if (not fld.is_open or fld.is_missing) and fld.id not in seen:
                    seen.add(fld.id)
                    closed.append(encode_id("field", fld.id))
        if closed:
            unusable_relations.append(
                {
                    "relation_id": encode_id("relation", r.id),
                    "from_table": encode_id("table", r.from_table_id),
                    "to_table": encode_id("table", r.to_table_id),
                    "closed_field_ids": closed,
                }
            )
    return unready_tables, unusable_relations


def replace_access_policy(
    actor: CurrentUser,
    source_id: UUID,
    *,
    user_ids: Sequence[UUID],
    tables: Sequence[dict[str, Any]],
    expected_version: int,
    dry_run: bool = False,
    ai_disclosure_acknowledged: bool = False,
) -> tuple[dict[str, Any], int]:
    """整份替换平台来源的授权名单与开放范围，支持 ``dry_run`` 预览与正式提交。

    Returns:
        ``(响应体字典, 来源当前修订号)``；预览不改库、修订号不变，正式提交修订号加一。
    """
    new_user_ids = set(user_ids)

    with atomic():
        if not dry_run:
            # 严格遵守加锁顺序：先锁 user_account，再锁 data_source
            lock_many(UserAccount, {actor.id, *new_user_ids}, share=True)
            assert_active(actor.id)
            source = lock(DataSource, source_id)
        else:
            source = DataSource.objects.filter(id=source_id).first()
            if source is None:
                raise Problem("NOT_FOUND")

        if source.deleted_at is not None or source.scope != "platform":
            raise Problem("NOT_FOUND")
        if source.row_version != expected_version:
            raise Problem(
                "REVISION_CONFLICT",
                "开放范围已被其他人修改，请重新加载",
                details={"current_version": source.row_version},
            )

        existing_user_ids = set(
            SourceGrant.objects.filter(source_id=source_id, revoked_at__isnull=True).values_list(
                "user_id", flat=True
            )
        )
        added_user_ids = sorted(new_user_ids - existing_user_ids)
        revoked_user_ids = sorted(existing_user_ids - new_user_ids)

        if not dry_run:
            # 仅要求新授权账号启用；原本在名单里的已停用账号可继续保留直到交接或移出
            for uid in added_user_ids:
                try:
                    assert_active(uid)
                except Problem as exc:
                    if exc.code == "ACCOUNT_DISABLED":
                        raise Problem("STATE_CONFLICT", "不能把数据源授权给已停用的账号") from None
                    raise

        source_tables = {t.id: t for t in CatalogTable.objects.filter(source_id=source_id)}
        source_fields = {f.id: f for f in CatalogField.objects.filter(table__source_id=source_id)}
        configs = _validate_platform_tables(tables, source_tables, source_fields)

        old_ai_tables = {
            t.id for t in source_tables.values() if t.is_open and t.ai_visible and not t.is_missing
        }
        old_ai_fields = {
            f.id
            for f in source_fields.values()
            if f.table_id in old_ai_tables and f.is_open and f.ai_visible and not f.is_missing
        }
        new_ai_tables = {
            tid for tid, cfg in configs.items() if cfg["is_open"] and cfg["ai_visible"]
        }
        new_ai_fields = {
            fid
            for tid, cfg in configs.items()
            if tid in new_ai_tables
            for fid in cfg["ai_field_ids"]
        }
        ai_expanded = bool((new_ai_tables - old_ai_tables) or (new_ai_fields - old_ai_fields))
        ai_shrank = bool((old_ai_tables - new_ai_tables) or (old_ai_fields - new_ai_fields))

        if dry_run:
            will_send, held_back = ai_view.preview_disclosure(
                source_id, ai_table_ids=new_ai_tables, ai_field_ids=new_ai_fields
            )
            ending = _shares_ending_counts(source_id, revoked_user_ids)
            revoked_list = [
                {"user_id": encode_id("user", uid), "shares_ending": ending.get(uid, 0)}
                for uid in revoked_user_ids
            ]
            return (
                {"will_send": will_send, "held_back": held_back, "revoked_users": revoked_list},
                source.row_version,
            )

        if ai_expanded and not ai_disclosure_acknowledged:
            raise Problem("VALIDATION_FAILED", "允许 AI 使用的范围已扩大，请先预览并确认外发内容")

        # 整份替换授权名单
        if revoked_user_ids:
            SourceGrant.objects.filter(
                source_id=source_id, user_id__in=revoked_user_ids, revoked_at__isnull=True
            ).update(revoked_at=Now(), end_reason="revoked")
        for uid in added_user_ids:
            SourceGrant.objects.create(source_id=source_id, user_id=uid, granted_id=actor.id)

        # 整份替换表与字段开关，未列出的表统一关闭
        open_table_count = 0
        for tid in source_tables:
            cfg = configs.get(tid)
            if cfg is not None:
                if cfg["is_open"]:
                    open_table_count += 1
                CatalogTable.objects.filter(id=tid).update(
                    is_open=cfg["is_open"],
                    allow_detail=cfg["allow_detail"],
                    allow_sampling=cfg["allow_sampling"],
                    ai_visible=cfg["ai_visible"],
                    updated_at=Now(),
                )
                open_set = cfg["open_field_ids"]
                ai_set = cfg["ai_field_ids"]
                if open_set:
                    if ai_set:
                        CatalogField.objects.filter(table_id=tid, id__in=ai_set).update(
                            is_open=True, ai_visible=True, updated_at=Now()
                        )
                    open_only = open_set - ai_set
                    if open_only:
                        CatalogField.objects.filter(table_id=tid, id__in=open_only).update(
                            is_open=True, ai_visible=False, updated_at=Now()
                        )
                    CatalogField.objects.filter(table_id=tid).exclude(id__in=open_set).update(
                        is_open=False, ai_visible=False, updated_at=Now()
                    )
                else:
                    CatalogField.objects.filter(table_id=tid).update(
                        is_open=False, ai_visible=False, updated_at=Now()
                    )
            else:
                CatalogTable.objects.filter(id=tid).update(
                    is_open=False,
                    allow_detail=False,
                    allow_sampling=False,
                    ai_visible=False,
                    updated_at=Now(),
                )
                CatalogField.objects.filter(table_id=tid).update(
                    is_open=False, ai_visible=False, updated_at=Now()
                )

        new_row_version = source.row_version + 1
        ds_updates: dict[str, Any] = {
            "row_version": new_row_version,
            "grant_epoch": F("grant_epoch") + 1,
            "updated_at": Now(),
        }
        if ai_shrank:
            ds_updates["ai_scope_epoch"] = F("ai_scope_epoch") + 1
        DataSource.objects.filter(id=source_id).update(**ds_updates)
        if ai_shrank:
            notify(CHANNEL_AI_SCOPE, str(source_id))

        if revoked_user_ids:
            emit(SourceAccessRevoked(source_id=source_id, user_ids=tuple(revoked_user_ids)))
        emit(SourceDataChanged(source_id=source_id, reason="access_policy_updated"))

        audit.record(
            "catalog.access_policy",
            target_kind="source",
            target_id=source_id,
            actor_id=actor.id,
            source_id=source_id,
            detail={
                "name": source.name,
                "granted_users": len(new_user_ids),
                "added_users": len(added_user_ids),
                "revoked_users": len(revoked_user_ids),
                "open_tables": open_table_count,
                "ai_tables": len(new_ai_tables),
                "ai_shrank": ai_shrank,
            },
        )

        unready_tables, unusable_relations = _collect_unready_and_unusable(
            source_id, source.current_structure_id
        )
        return (
            {"unready_tables": unready_tables, "unusable_relations": unusable_relations},
            new_row_version,
        )


def replace_my_access_policy(
    actor: CurrentUser,
    source_id: UUID,
    *,
    tables: Sequence[dict[str, Any]],
    expected_version: int,
    dry_run: bool = False,
    ai_disclosure_acknowledged: bool = False,
) -> tuple[dict[str, Any], int]:
    """整份替换个人文件允许 AI 使用的范围。

    表、字段、明细和本地采样始终对本人开放，不可授权给他人，因此预览中的 ``revoked_users`` 恒为空。
    """
    with atomic():
        if not dry_run:
            assert_active(actor.id)
            source = lock(DataSource, source_id)
        else:
            source = DataSource.objects.filter(id=source_id).first()
            if source is None:
                raise Problem("NOT_FOUND")

        if (
            source.deleted_at is not None
            or source.scope != "personal"
            or source.owner_id != actor.id
        ):
            raise Problem("NOT_FOUND")
        if source.current_structure_id is None:
            raise Problem("STATE_CONFLICT", "文件尚未解析完成，暂时不能设置 AI 范围")
        if source.row_version != expected_version:
            raise Problem(
                "REVISION_CONFLICT",
                "设置已被修改，请重新加载",
                details={"current_version": source.row_version},
            )

        source_tables = {t.id: t for t in CatalogTable.objects.filter(source_id=source_id)}
        source_fields = {f.id: f for f in CatalogField.objects.filter(table__source_id=source_id)}
        configs = _validate_personal_tables(tables, source_tables, source_fields)

        old_ai_tables = {
            t.id for t in source_tables.values() if t.is_open and t.ai_visible and not t.is_missing
        }
        old_ai_fields = {
            f.id
            for f in source_fields.values()
            if f.table_id in old_ai_tables and f.is_open and f.ai_visible and not f.is_missing
        }
        new_ai_tables = {tid for tid, cfg in configs.items() if cfg["ai_visible"]}
        new_ai_fields = {
            fid
            for tid, cfg in configs.items()
            if tid in new_ai_tables
            for fid in cfg["ai_field_ids"]
        }
        ai_expanded = bool((new_ai_tables - old_ai_tables) or (new_ai_fields - old_ai_fields))
        ai_shrank = bool((old_ai_tables - new_ai_tables) or (old_ai_fields - new_ai_fields))

        if dry_run:
            will_send, held_back = ai_view.preview_disclosure(
                source_id, ai_table_ids=new_ai_tables, ai_field_ids=new_ai_fields
            )
            return (
                {"will_send": will_send, "held_back": held_back, "revoked_users": []},
                source.row_version,
            )

        if ai_expanded and not ai_disclosure_acknowledged:
            raise Problem("VALIDATION_FAILED", "允许 AI 使用的范围已扩大，请先预览并确认外发内容")

        for tid, ct in source_tables.items():
            if ct.is_missing:
                continue
            cfg = configs.get(tid)
            t_ai = cfg["ai_visible"] if cfg is not None else False
            ai_set = cfg["ai_field_ids"] if cfg is not None else set()
            # 个人文件对本人始终保持开放、明细和采样为真，仅切换 AI 开关
            CatalogTable.objects.filter(id=tid).update(
                is_open=True,
                allow_detail=True,
                allow_sampling=True,
                ai_visible=t_ai,
                updated_at=Now(),
            )
            if ai_set:
                CatalogField.objects.filter(table_id=tid, id__in=ai_set, is_missing=False).update(
                    is_open=True, ai_visible=True, updated_at=Now()
                )
                CatalogField.objects.filter(table_id=tid, is_missing=False).exclude(
                    id__in=ai_set
                ).update(is_open=True, ai_visible=False, updated_at=Now())
            else:
                CatalogField.objects.filter(table_id=tid, is_missing=False).update(
                    is_open=True, ai_visible=False, updated_at=Now()
                )

        new_row_version = source.row_version + 1
        ds_updates: dict[str, Any] = {
            "row_version": new_row_version,
            "grant_epoch": F("grant_epoch") + 1,
            "updated_at": Now(),
        }
        if ai_shrank:
            ds_updates["ai_scope_epoch"] = F("ai_scope_epoch") + 1
        DataSource.objects.filter(id=source_id).update(**ds_updates)
        if ai_shrank:
            notify(CHANNEL_AI_SCOPE, str(source_id))

        emit(SourceDataChanged(source_id=source_id, reason="access_policy_updated"))

        audit.record(
            "catalog.my_access_policy",
            target_kind="source",
            target_id=source_id,
            actor_id=actor.id,
            source_id=source_id,
            detail={
                "name": source.name,
                "ai_tables": len(new_ai_tables),
                "ai_shrank": ai_shrank,
            },
        )

        unready_tables, unusable_relations = _collect_unready_and_unusable(
            source_id, source.current_structure_id
        )
        return (
            {"unready_tables": unready_tables, "unusable_relations": unusable_relations},
            new_row_version,
        )
