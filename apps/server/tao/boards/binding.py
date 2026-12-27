"""文件看板的数据绑定视图、解除绑定与重新绑定试算。

页面版本不可修改，当前读取哪份文件记录在 ``version_data_binding``（草稿记录在 ``board_draft``）。
数据库来源没有数据绑定，对外接口的 ``data`` 字段为 ``None``。
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from django.db.models import F
from django.db.models.functions import Now

from tao.accounts.service import assert_active
from tao.audit import service as audit
from tao.boards.models import Board, BoardDraft, BoardVersion, VersionDataBinding
from tao.catalog import resolve as catalog_resolve
from tao.common import limits
from tao.common.access import AccessContext
from tao.common.context import request_id
from tao.common.db import atomic, lock, lock_many
from tao.common.errors import Problem
from tao.common.ids import encode_id
from tao.definitions import upgrade
from tao.definitions.analysis import Analysis
from tao.definitions.page import PageDoc
from tao.query import plan_check
from tao.query import service as query_service
from tao.query.types import RunRequest, Target
from tao.sources.models import DataSource, SourceFileContent, SourceFileVersion

FILE_KINDS = frozenset({"excel", "csv"})


def is_file_kind(kind: str) -> bool:
    """判断数据源类型是否为文件来源（Excel 或 CSV）。"""
    return kind in FILE_KINDS


def draft_page_data(source: DataSource, draft: BoardDraft) -> dict[str, Any] | None:
    """构造草稿的 ``PageData`` 视图；数据库来源返回 ``None``。"""
    if not is_file_kind(source.kind):
        return None
    if draft.file_version_id is None:
        return {
            "file_version_no": None,
            "uploaded_at": None,
            "binding_no": None,
            "state": "detached",
            "newer": None,
        }
    fv = (
        SourceFileVersion.objects.filter(id=draft.file_version_id)
        .values("version_no", "created_at")
        .first()
    )
    issues = list(draft.data_issues or [])
    state = "held" if issues else "current"
    newer: dict[str, Any] | None = None
    if state == "held":
        newer_fv_id = draft.checked_file_version_id or source.current_file_version_id
        newer_no = (
            SourceFileVersion.objects.filter(id=newer_fv_id)
            .values_list("version_no", flat=True)
            .first()
            if newer_fv_id
            else None
        )
        if newer_no is not None:
            newer = {"file_version_no": newer_no, "issues": issues}
    return {
        "file_version_no": fv["version_no"] if fv else None,
        "uploaded_at": fv["created_at"] if fv else None,
        "binding_no": None,
        "state": state,
        "newer": newer,
    }


def version_page_data(
    source: DataSource, binding: VersionDataBinding | None
) -> dict[str, Any] | None:
    """构造正式版本的 ``PageData`` 视图；数据库来源返回 ``None``。"""
    if not is_file_kind(source.kind):
        return None
    if binding is None:
        return {
            "file_version_no": None,
            "uploaded_at": None,
            "binding_no": None,
            "state": "detached",
            "newer": None,
        }
    fv = (
        SourceFileVersion.objects.filter(id=binding.file_version_id)
        .values("version_no", "created_at")
        .first()
        if binding.file_version_id
        else None
    )
    issues = list(binding.issues or [])
    newer: dict[str, Any] | None = None
    if binding.state == "held" and issues:
        newer_no = (
            SourceFileVersion.objects.filter(id=binding.checked_file_version_id)
            .values_list("version_no", flat=True)
            .first()
        )
        if newer_no is not None:
            newer = {"file_version_no": newer_no, "issues": issues}
    return {
        "file_version_no": fv["version_no"] if fv else None,
        "uploaded_at": fv["created_at"] if fv else None,
        "binding_no": binding.binding_no,
        "state": binding.state,
        "newer": newer,
    }


def _widgets_by_plan(page: PageDoc) -> dict[str, list[str]]:
    mapping: dict[str, list[str]] = {}
    for holder in (*page.pages, *page.panels):
        for widget in holder.widgets:
            bind = getattr(widget, "binding", None)
            if bind is not None:
                mapping.setdefault(bind.plan_id, []).append(widget.id)
    return mapping


def _compatibility_issues(
    analysis: Analysis, page: PageDoc, source: DataSource, target_structure_id: UUID
) -> list[dict[str, Any]]:
    """按目标文件结构检查计划兼容性，映射为 ``PageDataIssue`` 列表。"""
    target_catalog = catalog_resolve.load(source.id, target_structure_id)
    raw_issues = plan_check.check_analysis(analysis, target_catalog)
    widgets_map = _widgets_by_plan(page)
    is_personal = source.scope == "personal"

    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None, str | None]] = set()
    for item in raw_issues:
        if item.rule == "CALIBER_UNCONFIRMED":
            continue
        code = "FIELD_MISSING"
        handled_by = "owner"
        if item.rule in ("TYPE_MISMATCH", "AGG_UNSUPPORTED", "UNIT_MISMATCH", "ENGINE_UNSUPPORTED"):
            code = "TYPE_CHANGED"
            handled_by = "owner"
        elif item.rule == "KEY_UNVERIFIED":
            code = "KEY_INVALID"
            handled_by = "owner" if is_personal else "admin"
        elif item.rule in ("RELATION_UNCONFIRMED", "RELATION_DIRECTION"):
            code = "RELATION_CHANGED"
            handled_by = "owner" if is_personal else "admin"
        key = (code, item.plan_id, item.path)
        if key in seen:
            continue
        seen.add(key)
        plan_ids = [item.plan_id] if item.plan_id else []
        widget_ids = list(dict.fromkeys(w for pid in plan_ids for w in widgets_map.get(pid, ())))
        out.append(
            {
                "code": code,
                "field": None,
                "plan_ids": plan_ids,
                "widget_ids": widget_ids,
                "handled_by": handled_by,
            }
        )
    return out


def release_board_data(
    board_id: UUID,
    user_id: UUID,
    *,
    version_ids: Sequence[UUID] = (),
    include_draft: bool = False,
) -> None:
    """解除看板指定版本或草稿对文件的数据绑定，释放文件删除保护。

    已归档看板也允许解除；正式版本内容本身不改动。
    """
    unique_vids = list(dict.fromkeys(version_ids))
    if not unique_vids and not include_draft:
        raise Problem("VALIDATION_FAILED", "请至少选择一个版本或草稿")

    with atomic():
        assert_active(user_id)
        board = lock(Board, board_id)
        if board.owner_id != user_id:
            raise Problem("NOT_FOUND")

        if include_draft:
            draft_source = DataSource.objects.filter(id=board.source_id).first()
            if draft_source is None or not is_file_kind(draft_source.kind):
                raise Problem("STATE_CONFLICT", "数据库数据源不需要解除数据绑定")

        if unique_vids:
            versions = list(
                BoardVersion.objects.select_related("source").filter(
                    id__in=unique_vids, board_id=board.id
                )
            )
            if len(versions) != len(unique_vids):
                raise Problem("VALIDATION_FAILED", "包含不属于该看板的版本")
            if any(not is_file_kind(v.source.kind) for v in versions):
                raise Problem("STATE_CONFLICT", "数据库数据源的版本不能解除数据绑定")

        if include_draft:
            lock(BoardDraft, board.id)
            BoardDraft.objects.filter(board_id=board.id).update(
                file_version_id=None,
                structure_id=None,
                data_issues=[],
                updated_at=Now(),
            )

        if unique_vids:
            bindings = lock_many(VersionDataBinding, unique_vids)
            for b in bindings:
                if b.state != "detached":
                    VersionDataBinding.objects.filter(version_id=b.version_id).update(
                        file_version_id=None,
                        structure_id=None,
                        state="detached",
                        issues=[],
                        binding_no=F("binding_no") + 1,
                        updated_at=Now(),
                    )

        audit.record(
            "board.release_data",
            target_kind="board",
            target_id=board.id,
            actor_id=user_id,
            source_id=board.source_id,
            detail={
                "name": board.title,
                "version_ids": [encode_id("version", v) for v in unique_vids],
                "include_draft": include_draft,
            },
        )


def attach_version_data(version_id: UUID, user_id: UUID) -> dict[str, Any]:
    """把已解除数据绑定的正式版本重新绑定到来源当前文件版本。

    先在事务外检查结构兼容并以 ``actor="system"`` 试算全部计划（总预算 60 秒）；
    全部通过才在事务内复验并切换，未通过时保持 ``detached`` 并在 ``newer.issues`` 说明原因。
    """
    version = (
        BoardVersion.objects.select_related("board", "source")
        .filter(id=version_id, board__owner_id=user_id)
        .first()
    )
    if version is None:
        raise Problem("NOT_FOUND")
    if version.board.archived_at is not None:
        raise Problem("BOARD_ARCHIVED")

    source = DataSource.objects.filter(id=version.source_id, deleted_at__isnull=True).first()
    if source is None or not is_file_kind(source.kind):
        raise Problem("STATE_CONFLICT", "数据库数据源不能绑定文件版本")
    if not catalog_resolve.has_grant(source.id, user_id):
        raise Problem("ACCESS_REVOKED")
    if source.status == "maintenance":
        raise Problem("SOURCE_PAUSED")
    if source.current_file_version_id is None or source.current_structure_id is None:
        raise Problem("STATE_CONFLICT", "数据源当前没有可用的文件版本")

    binding = VersionDataBinding.objects.filter(version_id=version.id).first()
    if binding is None or binding.state != "detached":
        raise Problem("STATE_CONFLICT", "该版本尚未解除数据绑定")

    target_fv = SourceFileVersion.objects.filter(
        id=source.current_file_version_id,
        source_id=source.id,
        status="ready",
        deleted_at__isnull=True,
    ).first()
    if target_fv is None or target_fv.structure_id is None:
        raise Problem("STATE_CONFLICT", "当前文件版本不可用")
    if not SourceFileContent.objects.filter(file_version_id=target_fv.id).exists():
        raise Problem("STATE_CONFLICT", "当前文件版本内容已删除")

    analysis = upgrade.load_analysis(version.analysis)
    page = upgrade.load_page(version.page)
    checked_epoch = source.grant_epoch
    issues = _compatibility_issues(analysis, page, source, target_fv.structure_id)

    if not issues and analysis.plans:
        widgets_map = _widgets_by_plan(page)
        target = Target(
            source_id=source.id,
            structure_id=target_fv.structure_id,
            file_version_id=target_fv.id,
        )
        ctx = AccessContext(
            actor="system",
            process="web",
            board_id=version.board_id,
            version_id=version.id,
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
            except Problem as exc:
                if exc.code in ("SOURCE_PAUSED", "SOURCE_UNAVAILABLE", "SOURCE_BUSY"):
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

    if issues:
        with atomic():
            assert_active(user_id)
            locked_binding = lock(VersionDataBinding, version.id)
            VersionDataBinding.objects.filter(version_id=version.id).update(
                checked_file_version_id=target_fv.id, updated_at=Now()
            )
        return {
            "file_version_no": None,
            "uploaded_at": None,
            "binding_no": locked_binding.binding_no,
            "state": "detached",
            "newer": {"file_version_no": target_fv.version_no, "issues": issues},
        }

    with atomic():
        assert_active(user_id)
        locked_source = lock(DataSource, source.id, share=True)
        if (
            locked_source.current_file_version_id != target_fv.id
            or locked_source.grant_epoch != checked_epoch
        ):
            raise Problem("DATA_VERSION_CHANGED")
        locked_board = lock(Board, version.board_id, share=True)
        if locked_board.owner_id != user_id:
            raise Problem("NOT_FOUND")
        if locked_board.archived_at is not None:
            raise Problem("BOARD_ARCHIVED")
        locked_binding = lock(VersionDataBinding, version.id)
        if locked_binding.state != "detached":
            raise Problem("STATE_CONFLICT", "该版本已重新绑定")
        new_no = locked_binding.binding_no + 1
        VersionDataBinding.objects.filter(version_id=version.id).update(
            file_version_id=target_fv.id,
            structure_id=target_fv.structure_id,
            state="current",
            checked_file_version_id=target_fv.id,
            issues=[],
            binding_no=new_no,
            switched_at=Now(),
            updated_at=Now(),
        )
        audit.record(
            "board.attach_data",
            target_kind="version",
            target_id=version.id,
            actor_id=user_id,
            source_id=source.id,
            detail={
                "name": locked_board.title,
                "version_no": version.version_no,
                "file_version_no": target_fv.version_no,
                "binding_no": new_no,
            },
        )

    return {
        "file_version_no": target_fv.version_no,
        "uploaded_at": target_fv.created_at,
        "binding_no": new_no,
        "state": "current",
        "newer": None,
    }
