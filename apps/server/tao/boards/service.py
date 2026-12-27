"""看板、草稿与版本。草稿可以反复改，正式版本不可变。

版本里只保存“怎么算、怎么显示”，不保存数据和权限，所以重开时一定重新取数、重新检查授权。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from django.db.models.functions import Now

from tao.accounts.models import UserAccount
from tao.accounts.service import assert_active
from tao.audit import service as audit
from tao.boards import binding as binding_mod
from tao.boards import gate
from tao.boards.binding import attach_version_data, is_file_kind, release_board_data
from tao.boards.gate import content_hash, plan_hash
from tao.boards.models import (
    Board,
    BoardDraft,
    BoardVersion,
    CaliberConfirmation,
    VersionDataBinding,
)
from tao.catalog import resolve as catalog_resolve
from tao.common import events, idempotency, limits
from tao.common.db import atomic, execute, lock, rows
from tao.common.errors import Problem
from tao.common.ids import decode_id, encode_id, new_uuid
from tao.common.pagination import decode_cursor, encode_cursor
from tao.definitions import upgrade
from tao.definitions.analysis import Analysis
from tao.definitions.interaction import Interaction
from tao.definitions.page import PageDoc
from tao.query import calibers as caliber_mod
from tao.query import planner
from tao.query.types import Target
from tao.sources.models import DataSource, SourceFileContent, SourceFileVersion

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True, slots=True)
class Definitions:
    """一份草稿或版本的三类定义，以及现在从哪里读数据。"""

    analysis: Analysis
    page: PageDoc
    interaction: Interaction
    target: Target
    binding_no: int | None


@dataclass(frozen=True, slots=True)
class CaliberConfirmReceipt:
    """确认口径后返回的记录编号与新草稿修订号。"""

    confirmation_id: UUID
    revision: int


# ---------------------------------------------------------------- 内部辅助
def _clean_title(title: str) -> str:
    cleaned = (title or "").strip()
    if not cleaned or len(cleaned) > 60 or _CONTROL_RE.search(cleaned):
        raise Problem("VALIDATION_FAILED", "看板名称须为 1 至 60 个可见字符")
    return cleaned


def _revision_conflict(draft: BoardDraft) -> Problem:
    who = "助手" if draft.updated_by_kind == "agent" else "其他窗口"
    return Problem(
        "REVISION_CONFLICT",
        f"草稿已被{who}修改，请重新加载",
        details={"revision": draft.revision, "updated_by": draft.updated_by_kind},
    )


def _check_definition_limits(
    raw_a: dict[str, Any], raw_p: dict[str, Any], raw_i: dict[str, Any]
) -> None:
    total = sum(
        len(json.dumps(x, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        for x in (raw_a, raw_p, raw_i)
    )
    if total > limits.DEFINITIONS_MAX_BYTES:
        raise Problem("VALIDATION_FAILED", "页面内容超过 1 MB，请减少组件或计划")
    if len(raw_a.get("plans") or []) > limits.DEFINITIONS_MAX_PLANS:
        raise Problem("VALIDATION_FAILED", f"计划不能超过 {limits.DEFINITIONS_MAX_PLANS} 份")
    holders = (raw_p.get("pages") or []) + (raw_p.get("panels") or [])
    widget_count = sum(len(h.get("widgets") or []) for h in holders if isinstance(h, dict))
    if widget_count > limits.DEFINITIONS_MAX_WIDGETS:
        raise Problem(
            "VALIDATION_FAILED",
            f"所有页面的组件合计不能超过 {limits.DEFINITIONS_MAX_WIDGETS} 个",
        )


def _parse_json(value: Any, default: Any) -> Any:
    """兼容原生 SQL 返回的 jsonb 字符串或已解码对象。"""
    if value is None:
        return default
    if isinstance(value, str):
        return json.loads(value)
    return value


def _latest_caliber_confirmations(
    board_id: UUID,
) -> tuple[dict[str, list[dict[str, str]]], dict[str, dict[str, str]]]:
    """按口径读取该看板最近一次确认时的计算说明与依据指纹，供 ``changed_from`` 对比。"""
    found = rows(
        """
        SELECT DISTINCT ON (caliber_id) caliber_id, summary, basis
        FROM caliber_confirmation
        WHERE board_id = %s
        ORDER BY caliber_id, confirmed_at DESC, id DESC
        """,
        [board_id],
    )
    summaries: dict[str, list[dict[str, str]]] = {}
    bases: dict[str, dict[str, str]] = {}
    for row in found:
        summary = _parse_json(row["summary"], None)
        basis = _parse_json(row["basis"], None)
        if isinstance(summary, list):
            summaries[row["caliber_id"]] = summary
        if isinstance(basis, dict):
            bases[row["caliber_id"]] = basis
    return summaries, bases


def _saved_version_no(
    board: Board, analysis: Analysis, page: PageDoc, interaction: Interaction
) -> int | None:
    if board.latest_version_no <= 0:
        return None
    latest = (
        BoardVersion.objects.filter(board_id=board.id, version_no=board.latest_version_no)
        .values("version_no", "content_hash")
        .first()
    )
    if latest is None:
        return None
    if latest["content_hash"] == content_hash(analysis, page, interaction):
        return int(latest["version_no"])
    return None


def _board_detail_dict(board: Board) -> dict[str, Any]:
    source = DataSource.objects.get(id=board.source_id)
    latest_ref: dict[str, Any] | None = None
    if board.latest_version_no > 0:
        latest = (
            BoardVersion.objects.filter(board_id=board.id, version_no=board.latest_version_no)
            .values("id", "version_no")
            .first()
        )
        if latest is not None:
            latest_ref = {
                "id": encode_id("version", latest["id"]),
                "version_no": latest["version_no"],
            }
    conv_rows = rows("SELECT id FROM conversation WHERE board_id = %s LIMIT 1", [board.id])
    conv_id = encode_id("conversation", conv_rows[0]["id"]) if conv_rows else ""
    return {
        "id": encode_id("board", board.id),
        "title": board.title,
        "source": {
            "id": encode_id("source", source.id),
            "name": source.name,
            "kind": source.kind,
        },
        "latest_version": latest_ref,
        "conversation_id": conv_id,
        "created_at": board.created_at,
        "updated_at": board.updated_at,
        "archived_at": board.archived_at,
    }


def _format_explanations(
    board_id: UUID, analysis: Analysis, catalog: catalog_resolve.Catalog | None
) -> list[dict[str, Any]]:
    if catalog is None or not analysis.calibers:
        return []
    previous_summaries, previous_bases = _latest_caliber_confirmations(board_id)
    exps = caliber_mod.explain(analysis, catalog, previous=previous_summaries)
    out: list[dict[str, Any]] = []
    for exp in exps:
        old_text = {x["key"]: x["text"] for x in previous_summaries.get(exp.caliber_id, ())}
        old_basis = previous_bases.get(exp.caliber_id, {})
        lines = []
        for line in exp.lines:
            changed_from = line.changed_from
            # 换绑清空 confirmed 后，仍对照最近一次 caliber_confirmation 给出差异项
            if (
                changed_from is None
                and old_basis
                and line.key in old_text
                and old_basis.get(line.key) != exp.basis.get(line.key)
            ):
                changed_from = old_text[line.key]
            lines.append(
                {
                    "item": line.item,
                    "text": line.text,
                    **({"changed_from": changed_from} if changed_from is not None else {}),
                }
            )
        out.append(
            {
                "caliber_id": exp.caliber_id,
                "confirmed": exp.confirmed,
                "basis_digest": exp.digest,
                "plan_ids": list(exp.plan_ids),
                "lines": lines,
            }
        )
    return out


def _load_draft_catalog(
    source: DataSource, draft: BoardDraft, user_id: UUID
) -> catalog_resolve.Catalog | None:
    if source.deleted_at is not None or not catalog_resolve.has_grant(source.id, user_id):
        return None
    structure_id = draft.structure_id if is_file_kind(source.kind) else source.current_structure_id
    if structure_id is None:
        return None
    try:
        return catalog_resolve.load(source.id, structure_id)
    except Problem:
        return None


# ---------------------------------------------------------------- 基础核心函数
def create_board(
    owner_id: UUID, source_id: UUID, title: str, *, board_id: UUID | None = None
) -> Board:
    """新建看板和空草稿，在调用方的事务里执行。来源必须已授权且不在维护中。"""
    cleaned_title = _clean_title(title)
    with atomic():
        assert_active(owner_id)
        source = lock(DataSource, source_id, share=True)
        if source.deleted_at is not None or not catalog_resolve.has_grant(source_id, owner_id):
            raise Problem("NOT_FOUND")
        if source.status == "maintenance":
            raise Problem("SOURCE_PAUSED")
        if source.status != "active" or source.current_structure_id is None:
            raise Problem("STATE_CONFLICT", "数据源尚未启用")

        file_version_id: UUID | None = None
        checked_file_version_id: UUID | None = None
        draft_structure_id: UUID | None = None
        if is_file_kind(source.kind):
            if source.current_file_version_id is None:
                raise Problem("STATE_CONFLICT", "文件数据源尚未准备好可用的文件版本")
            file_version_id = source.current_file_version_id
            checked_file_version_id = source.current_file_version_id
            draft_structure_id = source.current_structure_id

        analysis, page, interaction = upgrade.empty_definitions(source.timezone)
        board = Board.objects.create(
            id=board_id or new_uuid(),
            owner_id=owner_id,
            source_id=source_id,
            title=cleaned_title,
            latest_version_no=0,
        )
        BoardDraft.objects.create(
            board_id=board.id,
            revision=1,
            structure_id=draft_structure_id,
            file_version_id=file_version_id,
            checked_file_version_id=checked_file_version_id,
            data_issues=[],
            analysis=analysis.to_json(),
            page=page.to_json(),
            interaction=interaction.to_json(),
            updated_by_kind="user",
        )
        return board


def owned_board(user_id: UUID, board_id: UUID, *, allow_archived: bool = False) -> Board:
    """取当前所有者的看板。别人的返回 404，已归档且不允许时返回 ``BOARD_ARCHIVED``。"""
    board = Board.objects.filter(id=board_id, owner_id=user_id).first()
    if board is None:
        raise Problem("NOT_FOUND")
    if not allow_archived and board.archived_at is not None:
        raise Problem("BOARD_ARCHIVED")
    return board


def owned_version(user_id: UUID, version_id: UUID) -> BoardVersion:
    """取当前所有者的某个版本。不存在返回 404，不会改给最新版。"""
    version = (
        BoardVersion.objects.select_related("board", "source")
        .filter(id=version_id, board__owner_id=user_id)
        .first()
    )
    if version is None:
        raise Problem("NOT_FOUND")
    return version


def draft_definitions(board_id: UUID) -> Definitions:
    """草稿的三类定义和当前读取的数据。"""
    draft = (
        BoardDraft.objects.select_related("board", "board__source")
        .filter(board_id=board_id)
        .first()
    )
    if draft is None:
        raise Problem("NOT_FOUND")
    source = draft.board.source
    analysis = upgrade.load_analysis(draft.analysis)
    page = upgrade.load_page(draft.page)
    interaction = upgrade.load_interaction(draft.interaction)

    if is_file_kind(source.kind):
        if draft.file_version_id is None:
            raise Problem("DATA_DETACHED")
        structure_id = draft.structure_id or source.current_structure_id
        if structure_id is None:
            raise Problem("STRUCTURE_CHANGED", "数据源还没有读取结构")
        target = Target(
            source_id=source.id,
            structure_id=structure_id,
            file_version_id=draft.file_version_id,
        )
    else:
        if source.current_structure_id is None:
            raise Problem("STRUCTURE_CHANGED", "数据源还没有读取结构")
        target = Target(
            source_id=source.id,
            structure_id=source.current_structure_id,
            file_version_id=None,
        )
    return Definitions(
        analysis=analysis,
        page=page,
        interaction=interaction,
        target=target,
        binding_no=None,
    )


def version_definitions(version_id: UUID) -> Definitions:
    """版本的三类定义和当前读取的数据。已解除绑定抛 ``DATA_DETACHED``。"""
    version = BoardVersion.objects.select_related("source").filter(id=version_id).first()
    if version is None:
        raise Problem("NOT_FOUND")
    source = version.source
    analysis = upgrade.load_analysis(version.analysis)
    page = upgrade.load_page(version.page)
    interaction = upgrade.load_interaction(version.interaction)

    if is_file_kind(source.kind):
        binding = VersionDataBinding.objects.filter(version_id=version.id).first()
        if binding is None or binding.state == "detached" or binding.file_version_id is None:
            raise Problem("DATA_DETACHED")
        structure_id = binding.structure_id or version.structure_id
        target = Target(
            source_id=version.source_id,
            structure_id=structure_id,
            file_version_id=binding.file_version_id,
        )
        binding_no: int | None = binding.binding_no
    else:
        if source.current_structure_id is None:
            raise Problem("STRUCTURE_CHANGED", "数据源还没有读取结构")
        target = Target(
            source_id=version.source_id,
            structure_id=source.current_structure_id,
            file_version_id=None,
        )
        binding_no = None
    return Definitions(
        analysis=analysis,
        page=page,
        interaction=interaction,
        target=target,
        binding_no=binding_no,
    )


def write_draft(
    board_id: UUID,
    *,
    expected_revision: int,
    by: Literal["user", "agent"],
    analysis: Analysis | None = None,
    page: PageDoc | None = None,
    interaction: Interaction | None = None,
) -> BoardDraft:
    """写草稿，没有传入的定义保持不变。修订号不符返回 412，附最新修订号和修改者。"""
    with atomic():
        board = lock(Board, board_id)
        if board.archived_at is not None:
            raise Problem("BOARD_ARCHIVED")
        current = BoardDraft.objects.filter(board_id=board_id).first()
        if current is None:
            raise Problem("NOT_FOUND")

        raw_a = analysis.to_json() if analysis is not None else current.analysis
        raw_p = page.to_json() if page is not None else current.page
        raw_i = interaction.to_json() if interaction is not None else current.interaction
        _check_definition_limits(raw_a, raw_p, raw_i)

        sets = ["revision = revision + 1", "updated_by_kind = %s", "updated_at = now()"]
        params: list[Any] = [by]
        if analysis is not None:
            sets.append("analysis = %s::jsonb")
            params.append(json.dumps(raw_a, ensure_ascii=False))
        if page is not None:
            sets.append("page = %s::jsonb")
            params.append(json.dumps(raw_p, ensure_ascii=False))
        if interaction is not None:
            sets.append("interaction = %s::jsonb")
            params.append(json.dumps(raw_i, ensure_ascii=False))
        params.extend([board_id, expected_revision])

        affected = execute(
            f"UPDATE board_draft SET {', '.join(sets)} WHERE board_id = %s AND revision = %s",
            params,
        )
        if affected == 0:
            latest = BoardDraft.objects.filter(board_id=board_id).first()
            if latest is None:
                raise Problem("NOT_FOUND")
            raise _revision_conflict(latest)

        Board.objects.filter(id=board_id).update(updated_at=Now())
        return BoardDraft.objects.get(board_id=board_id)


# ---------------------------------------------------------------- 看板管理
_LIST_BOARDS_SQL = """
SELECT b.id, b.title, b.updated_at, b.archived_at, b.latest_version_no,
       s.id AS source_id, s.name AS source_name, s.kind AS source_kind,
       lv.id AS latest_version_id,
       (
         (d.data_issues IS NOT NULL AND d.data_issues <> '[]'::jsonb)
         OR EXISTS (
           SELECT 1
           FROM board_version bv
           JOIN version_data_binding vdb ON vdb.version_id = bv.id
           WHERE bv.board_id = b.id AND vdb.state = 'held'
         )
       ) AS data_held
FROM board b
JOIN data_source s ON s.id = b.source_id
LEFT JOIN board_draft d ON d.board_id = b.id
LEFT JOIN board_version lv
  ON lv.board_id = b.id AND b.latest_version_no > 0 AND lv.version_no = b.latest_version_no
WHERE b.owner_id = %(owner_id)s
  AND (
    (%(archived)s = true AND b.archived_at IS NOT NULL)
    OR (%(archived)s = false AND b.archived_at IS NULL)
  )
  AND (%(q)s::text IS NULL OR position(%(q)s in lower(b.title)) > 0)
  AND (
    %(cursor_updated_at)s::timestamptz IS NULL
    OR (b.updated_at, b.id) < (%(cursor_updated_at)s::timestamptz, %(cursor_id)s::uuid)
  )
ORDER BY b.updated_at DESC, b.id DESC
LIMIT %(limit)s
"""


def list_boards(
    user_id: UUID,
    *,
    q: str | None = None,
    archived: bool = False,
    cursor: str | None = None,
    limit: int = limits.PAGE_DEFAULT,
) -> tuple[list[dict[str, Any]], str | None]:
    """列出当前用户的看板（支持名称搜索、归档筛选与 ``updated_at DESC, id DESC`` 游标分页）。"""
    needle = (q or "").replace("\0", "").strip().lower() or None
    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "boards", "user": user_id, "q": needle, "archived": archived}

    cursor_updated_at: datetime | None = None
    cursor_id: UUID | None = None
    if cursor:
        pos = decode_cursor(cursor, bind=bind)
        try:
            cursor_updated_at = datetime.fromisoformat(pos[0])
            cursor_id = UUID(pos[1])
        except (TypeError, IndexError, ValueError):
            raise Problem("VALIDATION_FAILED", "翻页位置已失效，请从第一页重新加载") from None

    found = rows(
        _LIST_BOARDS_SQL,
        {
            "owner_id": user_id,
            "archived": archived,
            "q": needle,
            "cursor_updated_at": cursor_updated_at,
            "cursor_id": cursor_id,
            "limit": limit + 1,
        },
    )
    page = found[:limit]
    more = len(found) > limit
    items = [
        {
            "id": encode_id("board", r["id"]),
            "title": r["title"],
            "source": {
                "id": encode_id("source", r["source_id"]),
                "name": r["source_name"],
                "kind": r["source_kind"],
            },
            "latest_version": (
                {
                    "id": encode_id("version", r["latest_version_id"]),
                    "version_no": r["latest_version_no"],
                }
                if r["latest_version_id"] is not None
                else None
            ),
            "data_held": bool(r["data_held"]),
            "updated_at": r["updated_at"],
            "archived_at": r["archived_at"],
        }
        for r in page
    ]
    next_cursor = (
        encode_cursor([page[-1]["updated_at"].isoformat(), str(page[-1]["id"])], bind=bind)
        if more
        else None
    )
    return items, next_cursor


def get_board(board_id: UUID, user_id: UUID) -> dict[str, Any]:
    """读取看板详情（含会话编号）。已归档看板也可以读取。"""
    board = owned_board(user_id, board_id, allow_archived=True)
    return _board_detail_dict(board)


def rename_board(board_id: UUID, user_id: UUID, *, title: str) -> dict[str, Any]:
    """修改看板名称。"""
    cleaned = _clean_title(title)
    with atomic():
        assert_active(user_id)
        board = lock(Board, board_id)
        if board.owner_id != user_id:
            raise Problem("NOT_FOUND")
        if board.archived_at is not None:
            raise Problem("BOARD_ARCHIVED")
        if cleaned != board.title:
            old_title = board.title
            Board.objects.filter(id=board.id).update(title=cleaned, updated_at=Now())
            audit.record(
                "board.rename",
                target_kind="board",
                target_id=board.id,
                actor_id=user_id,
                source_id=board.source_id,
                detail={"name": cleaned, "from": old_title, "to": cleaned},
            )
        refreshed = Board.objects.get(id=board.id)
        return _board_detail_dict(refreshed)


def archive_board(board_id: UUID, user_id: UUID, *, confirmed: bool) -> dict[str, Any]:
    """归档看板。

    ``confirmed=False`` 时只读查询将失效的有效分享数量；``confirmed=True`` 时写 ``archived_at``、
    同事务发出 ``BoardArchived`` 事件通知 ``sharing`` 与 ``conversations``，并记录审计。重复归档幂等。
    """
    if not confirmed:
        with atomic():
            assert_active(user_id)
        board = owned_board(user_id, board_id, allow_archived=True)
        if board.archived_at is not None:
            return {"archived": True, "shares_ending": 0}
        cnt = rows(
            "SELECT count(*) AS cnt FROM share_state"
            " WHERE board_id = %s AND state IN ('ok', 'paused', 'detached')",
            [board_id],
        )[0]["cnt"]
        return {"archived": False, "shares_ending": int(cnt)}

    with atomic():
        assert_active(user_id)
        board = lock(Board, board_id)
        if board.owner_id != user_id:
            raise Problem("NOT_FOUND")
        if board.archived_at is not None:
            return {"archived": True, "shares_ending": 0}

        shares_ending = int(
            rows(
                "SELECT count(*) AS cnt FROM share_state"
                " WHERE board_id = %s AND state IN ('ok', 'paused', 'detached')",
                [board_id],
            )[0]["cnt"]
        )
        Board.objects.filter(id=board.id).update(archived_at=Now(), updated_at=Now())
        events.emit(events.BoardArchived(board_id=board.id))
        audit.record(
            "board.archive",
            target_kind="board",
            target_id=board.id,
            actor_id=user_id,
            source_id=board.source_id,
            detail={"name": board.title, "shares_ending": shares_ending},
        )
        return {"archived": True, "shares_ending": shares_ending}


def restore_board(board_id: UUID, user_id: UUID) -> dict[str, Any]:
    """恢复已归档看板。已失效的分享链接不恢复；重复恢复幂等。"""
    with atomic():
        assert_active(user_id)
        board = lock(Board, board_id)
        if board.owner_id != user_id:
            raise Problem("NOT_FOUND")
        if board.archived_at is not None:
            Board.objects.filter(id=board.id).update(archived_at=None, updated_at=Now())
            audit.record(
                "board.restore",
                target_kind="board",
                target_id=board.id,
                actor_id=user_id,
                source_id=board.source_id,
                detail={"name": board.title},
            )
        refreshed = Board.objects.get(id=board.id)
        return _board_detail_dict(refreshed)


# ---------------------------------------------------------------- 草稿编辑、校验、计划与换绑
def get_draft(board_id: UUID, user_id: UUID) -> dict[str, Any]:
    """读取草稿的三类定义（含内存协议升级）、计算说明、阻断项与文件状态。"""
    board = owned_board(user_id, board_id, allow_archived=False)
    draft = BoardDraft.objects.get(board_id=board.id)
    source = DataSource.objects.get(id=board.source_id)

    analysis = upgrade.load_analysis(draft.analysis)
    page = upgrade.load_page(draft.page)
    interaction = upgrade.load_interaction(draft.interaction)
    catalog = _load_draft_catalog(source, draft, user_id)

    explanations = _format_explanations(board.id, analysis, catalog)
    draft_blockers = gate.blockers_for_draft(
        board,
        draft,
        user_id,
        analysis=analysis,
        page=page,
        interaction=interaction,
    )
    saved_no = _saved_version_no(board, analysis, page, interaction)
    page_data = binding_mod.draft_page_data(source, draft)

    result: dict[str, Any] = {
        "revision": draft.revision,
        "updated_by": draft.updated_by_kind,
        "analysis": analysis.to_json(),
        "page": page.to_json(),
        "interaction": interaction.to_json(),
        "explanations": explanations,
        "blockers": draft_blockers,
        "saved_version_no": saved_no,
    }
    if page_data is not None:
        result["data"] = page_data
    return result


def save_draft(
    board_id: UUID,
    user_id: UUID,
    *,
    expected_revision: int,
    page: PageDoc,
    interaction: Interaction,
) -> dict[str, Any]:
    """保存草稿的页面定义与交互定义（带乐观锁），返回新修订号和阻断项。"""
    with atomic():
        assert_active(user_id)
        board = lock(Board, board_id)
        if board.owner_id != user_id:
            raise Problem("NOT_FOUND")
        if board.archived_at is not None:
            raise Problem("BOARD_ARCHIVED")
        updated = write_draft(
            board_id,
            expected_revision=expected_revision,
            by="user",
            page=page,
            interaction=interaction,
        )

    analysis = upgrade.load_analysis(updated.analysis)
    draft_blockers = gate.blockers_for_draft(
        board,
        updated,
        user_id,
        analysis=analysis,
        page=page,
        interaction=interaction,
    )
    saved_no = _saved_version_no(board, analysis, page, interaction)
    return {
        "revision": updated.revision,
        "blockers": draft_blockers,
        "saved_version_no": saved_no,
    }


def validate_draft(
    board_id: UUID,
    user_id: UUID,
    *,
    page: PageDoc | None = None,
    interaction: Interaction | None = None,
) -> list[dict[str, Any]]:
    """只校验不保存，组合结构/引用检查与目录业务检查返回完整错误列表。"""
    board = owned_board(user_id, board_id, allow_archived=False)
    draft = BoardDraft.objects.get(board_id=board.id)
    source = DataSource.objects.get(id=board.source_id)

    analysis = upgrade.load_analysis(draft.analysis)
    page_doc = page if page is not None else upgrade.load_page(draft.page)
    inter_doc = (
        interaction if interaction is not None else upgrade.load_interaction(draft.interaction)
    )
    catalog = _load_draft_catalog(source, draft, user_id)
    return gate.filter_validation_issues(analysis, page_doc, inter_doc, catalog)


def create_draft_plan(
    board_id: UUID,
    user_id: UUID,
    *,
    expected_revision: int,
    selection: dict[str, Any],
) -> tuple[bool, dict[str, Any]]:
    """根据属性面板选择生成计划并写回草稿；能复用已有计划时返回 ``(False, ...)`` 且修订号不变。"""
    with atomic():
        assert_active(user_id)
        board = lock(Board, board_id)
        if board.owner_id != user_id:
            raise Problem("NOT_FOUND")
        if board.archived_at is not None:
            raise Problem("BOARD_ARCHIVED")
        draft = lock(BoardDraft, board_id)
        if draft.revision != expected_revision:
            raise _revision_conflict(draft)

        source = DataSource.objects.filter(id=board.source_id, deleted_at__isnull=True).first()
        if source is None or not catalog_resolve.has_grant(board.source_id, user_id):
            raise Problem("ACCESS_REVOKED")
        if is_file_kind(source.kind):
            if draft.file_version_id is None:
                raise Problem("DATA_DETACHED")
            structure_id = draft.structure_id or source.current_structure_id
        else:
            structure_id = source.current_structure_id
        if structure_id is None:
            raise Problem("STRUCTURE_CHANGED", "数据源还没有读取结构")

        catalog = catalog_resolve.load(source.id, structure_id)
        analysis = upgrade.load_analysis(draft.analysis)
        old_plan_ids = {p.id for p in analysis.plans}
        old_caliber_ids = {c.id for c in analysis.calibers}

        new_analysis, plan = planner.build_plan(analysis, catalog, selection)
        category, values = planner.plan_outputs(new_analysis, plan, catalog, selection)

        if plan.id in old_plan_ids:
            return False, {
                "revision": draft.revision,
                "plan": plan.to_json(),
                "category": category,
                "values": values,
            }

        updated = write_draft(
            board_id,
            expected_revision=expected_revision,
            by="user",
            analysis=new_analysis,
        )

        # 为字段直接汇总自动生成的已确认口径补录只追加确认记录，便于后续差异比对
        new_confirmed = [
            c
            for c in new_analysis.calibers
            if c.id not in old_caliber_ids and c.confirmed is not None
        ]
        if new_confirmed:
            exp_map = {e.caliber_id: e for e in caliber_mod.explain(new_analysis, catalog)}
            for cal in new_confirmed:
                assert cal.confirmed is not None
                exp = exp_map.get(cal.id)
                CaliberConfirmation.objects.create(
                    id=decode_id("confirmation", cal.confirmed.confirmation_id),
                    board_id=board.id,
                    caliber_id=cal.id,
                    draft_revision=updated.revision,
                    plan_ids=list(exp.plan_ids) if exp else [plan.id],
                    summary=caliber_mod.summary(exp) if exp else [],
                    basis=dict(cal.confirmed.basis),
                    clarification_id=None,
                    confirmed_id=user_id,
                )

        return True, {
            "revision": updated.revision,
            "plan": plan.to_json(),
            "category": category,
            "values": values,
        }


def remap_draft(
    board_id: UUID,
    user_id: UUID,
    *,
    expected_revision: int,
    to_source_id: UUID,
    to_file_version_id: UUID | None = None,
    tables: dict[str, str] | None = None,
    fields: dict[str, str] | None = None,
) -> BoardDraft:
    """换绑草稿的表/字段引用，或把看板更换到另一个已授权数据源。"""
    with atomic():
        assert_active(user_id)
        # 严格遵循 user_account → data_source → board → board_draft 加锁顺序
        target_source = lock(DataSource, to_source_id, share=True)
        if target_source.deleted_at is not None:
            raise Problem("NOT_FOUND")
        board = lock(Board, board_id)
        if board.owner_id != user_id:
            raise Problem("NOT_FOUND")
        if board.archived_at is not None:
            raise Problem("BOARD_ARCHIVED")

        if not catalog_resolve.has_grant(to_source_id, user_id):
            if to_source_id != board.source_id:
                raise Problem("NOT_FOUND")
            raise Problem("ACCESS_REVOKED")
        if target_source.status == "maintenance":
            raise Problem("SOURCE_PAUSED")
        if target_source.status != "active":
            raise Problem("STATE_CONFLICT", "目标数据源尚未启用")

        draft = lock(BoardDraft, board_id)
        if draft.revision != expected_revision:
            raise _revision_conflict(draft)

        new_file_version_id: UUID | None = None
        new_checked_fv_id: UUID | None = None
        if is_file_kind(target_source.kind):
            chosen_fv_id = to_file_version_id or target_source.current_file_version_id
            if chosen_fv_id is None:
                raise Problem("STATE_CONFLICT", "目标数据源没有可用的文件版本")
            fv = SourceFileVersion.objects.filter(
                id=chosen_fv_id,
                source_id=target_source.id,
                status="ready",
                deleted_at__isnull=True,
            ).first()
            if fv is None or fv.structure_id is None:
                raise Problem("NOT_FOUND")
            if not SourceFileContent.objects.filter(file_version_id=fv.id).exists():
                raise Problem("STATE_CONFLICT", "目标文件版本内容已删除")
            target_structure_id = fv.structure_id
            new_file_version_id = fv.id
            new_checked_fv_id = target_source.current_file_version_id or fv.id
        else:
            if to_file_version_id is not None:
                raise Problem("VALIDATION_FAILED", "数据库数据源不能指定文件版本")
            if target_source.current_structure_id is None:
                raise Problem("STRUCTURE_CHANGED", "目标数据源还没有读取结构")
            target_structure_id = target_source.current_structure_id

        target_catalog = catalog_resolve.load(target_source.id, target_structure_id)
        analysis = upgrade.load_analysis(draft.analysis)
        remapped = planner.remap(
            analysis,
            target_catalog,
            tables=tables or {},
            fields=fields or {},
        )

        old_source_id = board.source_id
        raw_a = remapped.to_json()
        _check_definition_limits(raw_a, draft.page, draft.interaction)

        draft_structure_id = target_structure_id if is_file_kind(target_source.kind) else None
        affected = execute(
            """
            UPDATE board_draft
            SET revision = revision + 1,
                structure_id = %s,
                file_version_id = %s,
                checked_file_version_id = %s,
                data_issues = '[]'::jsonb,
                analysis = %s::jsonb,
                updated_by_kind = 'user',
                updated_at = now()
            WHERE board_id = %s AND revision = %s
            """,
            [
                draft_structure_id,
                new_file_version_id,
                new_checked_fv_id,
                json.dumps(raw_a, ensure_ascii=False),
                board.id,
                expected_revision,
            ],
        )
        if affected == 0:
            raise _revision_conflict(BoardDraft.objects.get(board_id=board.id))

        Board.objects.filter(id=board.id).update(source_id=target_source.id, updated_at=Now())
        audit.record(
            "board.remap",
            target_kind="board",
            target_id=board.id,
            actor_id=user_id,
            source_id=target_source.id,
            detail={
                "name": board.title,
                "from_source_id": encode_id("source", old_source_id),
                "to_source_id": encode_id("source", target_source.id),
                "tables": len(tables or {}),
                "fields": len(fields or {}),
            },
        )
        return BoardDraft.objects.get(board_id=board.id)


def confirm_caliber(
    board_id: UUID,
    user_id: UUID,
    caliber_id: str,
    *,
    basis_digest: str,
    expected_revision: int,
    clarification_id: UUID | None = None,
) -> CaliberConfirmReceipt:
    """确认草稿中一条口径的计算说明。

    核对 ``If-Match`` 修订号与口径说明摘要 ``basis_digest``；追加只追加表
    ``caliber_confirmation``，并将确认指纹写回草稿 ``analysis`` 同时递增修订号。

    Raises:
        Problem: 修订号不符返回 412 ``REVISION_CONFLICT``；缺输入返回 409 ``CALIBER_INPUT_MISSING``；
            阅读期间说明变化或算法不一致返回 409 ``STATE_CONFLICT``。
    """
    with atomic():
        assert_active(user_id)
        board = lock(Board, board_id)
        if board.owner_id != user_id:
            raise Problem("NOT_FOUND")
        if board.archived_at is not None:
            raise Problem("BOARD_ARCHIVED")
        draft = lock(BoardDraft, board_id)
        if draft.revision != expected_revision:
            raise _revision_conflict(draft)

        source = DataSource.objects.filter(id=board.source_id, deleted_at__isnull=True).first()
        if source is None or not catalog_resolve.has_grant(board.source_id, user_id):
            raise Problem("ACCESS_REVOKED")
        if is_file_kind(source.kind):
            if draft.file_version_id is None:
                raise Problem("DATA_DETACHED")
            structure_id = draft.structure_id or source.current_structure_id
        else:
            structure_id = source.current_structure_id
        if structure_id is None:
            raise Problem("STRUCTURE_CHANGED", "数据源还没有读取结构")

        catalog = catalog_resolve.load(source.id, structure_id)
        analysis = upgrade.load_analysis(draft.analysis)
        caliber = analysis.caliber(caliber_id)
        if caliber is None:
            raise Problem("NOT_FOUND", "草稿里没有这个口径")

        # 先检查是否存在缺数据项，避免把缺数据的口径误报成摘要不符
        for plan in analysis.plans:
            link = next((x for x in plan.calibers if x.caliber_id == caliber_id), None)
            if link is not None:
                missing = caliber_mod.missing_items(caliber, link)
                if missing:
                    names = "、".join(f"“{x}”" for x in missing)
                    raise Problem(
                        "CALIBER_INPUT_MISSING",
                        f"数据源里缺少“{caliber.term}”需要的{names}",
                        details={"caliber_id": caliber_id, "missing": missing},
                    )

        exps = [e for e in caliber_mod.explain(analysis, catalog) if e.caliber_id == caliber_id]
        if not exps:
            raise Problem("STATE_CONFLICT", "当前草稿里还没有使用该口径的计划")
        if len(exps) > 1:
            raise Problem("STATE_CONFLICT", "该口径在多份计划里的算法不一致，请先统一后再确认")
        exp = exps[0]

        if exp.digest != basis_digest:
            raise Problem(
                "STATE_CONFLICT",
                "计算说明在阅读期间已变化，请重新查看后再确认",
                details={"caliber_id": caliber_id, "basis_digest": exp.digest},
            )

        conf_uuid = new_uuid()
        conf_ref = encode_id("confirmation", conf_uuid)
        clar_refs = [encode_id("clarification", clarification_id)] if clarification_id else []
        new_analysis = caliber_mod.confirm(analysis, exp, conf_ref, clar_refs)

        updated = write_draft(
            board_id,
            expected_revision=expected_revision,
            by="user",
            analysis=new_analysis,
        )
        CaliberConfirmation.objects.create(
            id=conf_uuid,
            board_id=board.id,
            caliber_id=caliber_id,
            draft_revision=updated.revision,
            plan_ids=list(exp.plan_ids),
            summary=caliber_mod.summary(exp),
            basis=dict(exp.basis),
            clarification_id=clarification_id,
            confirmed_id=user_id,
        )
        audit.record(
            "caliber.confirm",
            target_kind="board",
            target_id=board.id,
            actor_id=user_id,
            source_id=board.source_id,
            detail={
                "name": board.title,
                "caliber_id": caliber_id,
                "confirmation_id": conf_ref,
                "draft_revision": updated.revision,
            },
        )
        return CaliberConfirmReceipt(confirmation_id=conf_uuid, revision=updated.revision)


# ---------------------------------------------------------------- 门禁与保存版本
def blockers(board_id: UUID, user_id: UUID) -> list[dict[str, Any]]:
    """现在不能保存正式版本的原因，逐条带代码、位置和说明。前端据此决定徽标和保存按钮。"""
    board = owned_board(user_id, board_id, allow_archived=False)
    draft = BoardDraft.objects.get(board_id=board.id)
    return gate.blockers_for_draft(board, draft, user_id)


def _lookup_idempotent_version(
    user_id: UUID, key: str, body: dict[str, Any]
) -> BoardVersion | None:
    """在执行外部查询前快速检查幂等重放，避免重复取数。"""
    found = rows(
        "SELECT request_hash, response FROM idempotency_record"
        " WHERE user_id = %s AND scope = 'save_version' AND key = %s",
        [user_id, key],
    )
    if not found:
        return None
    if found[0]["request_hash"] != idempotency.request_hash(body):
        raise Problem("IDEMPOTENCY_MISMATCH")
    stored = found[0]["response"]
    resp = stored if isinstance(stored, dict) else json.loads(stored)
    return BoardVersion.objects.get(id=UUID(resp["version_id"]))


def save_version(
    board_id: UUID,
    user_id: UUID,
    *,
    draft_revision: int,
    preview_confirmed: bool,
    session_epoch: int,
    idempotency_key: str | None = None,
) -> BoardVersion:
    """保存正式版本。三份定义同行写入，不可能只保存一半。

    取数在事务外：10 分钟内核对通过且计划、文件版本和授权未变的结果可以沿用，其余现场执行。
    有阻断项时抛 ``SAVE_BLOCKED``，``details.blockers`` 逐条列出。
    """
    idem_body = {
        "board_id": str(board_id),
        "draft_revision": draft_revision,
        "preview_confirmed": preview_confirmed,
    }
    if idempotency_key is not None:
        replayed = _lookup_idempotent_version(user_id, idempotency_key, idem_body)
        if replayed is not None:
            return replayed

    account = UserAccount.objects.filter(id=user_id).first()
    if account is None:
        raise Problem("UNAUTHENTICATED")
    if not account.is_active:
        raise Problem("ACCOUNT_DISABLED", "账号已停用，不能继续操作")
    if account.session_epoch != session_epoch:
        raise Problem("UNAUTHENTICATED")

    board = owned_board(user_id, board_id, allow_archived=False)
    draft = BoardDraft.objects.get(board_id=board.id)
    if draft.revision != draft_revision:
        raise _revision_conflict(draft)

    source = DataSource.objects.filter(id=board.source_id, deleted_at__isnull=True).first()
    if source is None:
        raise Problem(
            "SAVE_BLOCKED",
            details={"blockers": [{"code": "ACCESS_REVOKED", "message": "数据源已不可用"}]},
        )
    if is_file_kind(source.kind) and draft.file_version_id is None:
        raise Problem("DATA_DETACHED")

    analysis = upgrade.load_analysis(draft.analysis)
    page = upgrade.load_page(draft.page)
    interaction = upgrade.load_interaction(draft.interaction)

    pre_blockers = gate.blockers_for_draft(
        board,
        draft,
        user_id,
        preview_confirmed=preview_confirmed,
        analysis=analysis,
        page=page,
        interaction=interaction,
    )
    if pre_blockers:
        raise Problem("SAVE_BLOCKED", details={"blockers": pre_blockers})

    if is_file_kind(source.kind):
        checked_structure_id = draft.structure_id or source.current_structure_id
        checked_file_version_id = draft.file_version_id
    else:
        checked_structure_id = source.current_structure_id
        checked_file_version_id = None
    if checked_structure_id is None:
        raise Problem("STRUCTURE_CHANGED", "数据源还没有读取结构")

    catalog = catalog_resolve.load(source.id, checked_structure_id)
    checked_grant_epoch = catalog.grant_epoch
    target = Target(
        source_id=source.id,
        structure_id=checked_structure_id,
        file_version_id=checked_file_version_id,
    )

    # 事务外校验并执行未命中 10 分钟复用的计划（总预算 60 秒）
    evidence_executions = gate.verify_plans_for_save(
        board=board,
        draft=draft,
        analysis=analysis,
        target=target,
        grant_epoch=checked_grant_epoch,
        user_id=user_id,
        session_epoch=session_epoch,
    )

    # 事务内加锁复检修订号、授权版本、文件绑定与口径确认，原子写入不可变版本
    with atomic():
        locked_account = assert_active(user_id)
        if locked_account.session_epoch != session_epoch:
            raise Problem("UNAUTHENTICATED")

        version_id = new_uuid()
        if idempotency_key is not None:
            replay = idempotency.claim(
                user_id,
                "save_version",
                idempotency_key,
                idem_body,
                status_code=201,
                response={"version_id": str(version_id)},
            )
            if replay is not None:
                return BoardVersion.objects.get(id=UUID(replay.response["version_id"]))

        locked_source = lock(DataSource, board.source_id, share=True)
        if (
            locked_source.deleted_at is not None
            or not catalog_resolve.has_grant(locked_source.id, user_id)
            or locked_source.grant_epoch != checked_grant_epoch
        ):
            raise Problem(
                "SAVE_BLOCKED",
                details={
                    "blockers": [
                        {
                            "code": "ACCESS_REVOKED",
                            "message": "数据源授权或配置在保存期间已变化，请重新核对",
                        }
                    ]
                },
            )
        if (
            not is_file_kind(locked_source.kind)
            and locked_source.current_structure_id != checked_structure_id
        ):
            raise Problem("STRUCTURE_CHANGED", "数据源结构在保存期间已变化，请重新加载")

        locked_board = lock(Board, board.id)
        if locked_board.owner_id != user_id:
            raise Problem("NOT_FOUND")
        if locked_board.archived_at is not None:
            raise Problem("BOARD_ARCHIVED")

        locked_draft = lock(BoardDraft, board.id)
        if locked_draft.revision != draft_revision:
            raise _revision_conflict(locked_draft)
        if is_file_kind(locked_source.kind) and (
            locked_draft.file_version_id != checked_file_version_id
            or locked_draft.structure_id != checked_structure_id
        ):
            raise Problem("DATA_VERSION_CHANGED")

        fresh_catalog = catalog_resolve.load(locked_source.id, checked_structure_id)
        cal_issues = caliber_mod.caliber_issues(analysis, fresh_catalog)
        if cal_issues:
            raise Problem(
                "SAVE_BLOCKED",
                details={
                    "blockers": [
                        {
                            "code": i.rule,
                            "message": i.message,
                            "plan_id": i.plan_id,
                            "caliber_id": i.caliber_id,
                        }
                        for i in cal_issues
                    ]
                },
            )

        new_version_no = locked_board.latest_version_no + 1
        confirmation_ids = sorted(
            {c.confirmed.confirmation_id for c in analysis.calibers if c.confirmed is not None}
        )
        evidence = {
            "draft_revision": draft_revision,
            "confirmation_ids": confirmation_ids,
            "executions": evidence_executions,
        }
        version = BoardVersion.objects.create(
            id=version_id,
            board_id=locked_board.id,
            version_no=new_version_no,
            source_id=locked_board.source_id,
            structure_id=checked_structure_id,
            file_version_id=checked_file_version_id,
            analysis=analysis.to_json(),
            page=page.to_json(),
            interaction=interaction.to_json(),
            content_hash=content_hash(analysis, page, interaction),
            evidence=evidence,
            created_id=user_id,
        )

        deps = sorted(gate.extract_dependencies(analysis, fresh_catalog))
        gate.insert_dependencies(version.id, deps)

        if is_file_kind(locked_source.kind):
            assert checked_file_version_id is not None
            draft_issues = list(locked_draft.data_issues or [])
            is_held = bool(
                draft_issues
                and locked_draft.checked_file_version_id is not None
                and locked_draft.file_version_id != locked_source.current_file_version_id
            )
            VersionDataBinding.objects.create(
                version_id=version.id,
                source_id=locked_board.source_id,
                file_version_id=checked_file_version_id,
                structure_id=checked_structure_id,
                state="held" if is_held else "current",
                checked_file_version_id=(
                    locked_draft.checked_file_version_id if is_held else checked_file_version_id
                ),
                issues=draft_issues if is_held else [],
                binding_no=1,
            )

        Board.objects.filter(id=locked_board.id).update(
            latest_version_no=new_version_no, updated_at=Now()
        )
        BoardDraft.objects.filter(board_id=locked_board.id).update(
            base_version_id=version.id, recheck_since=None
        )
        if idempotency_key is not None:
            idempotency.complete(
                user_id,
                "save_version",
                idempotency_key,
                {"version_id": str(version.id), "version_no": new_version_no},
                status_code=201,
            )
        audit.record(
            "board.save_version",
            target_kind="version",
            target_id=version.id,
            actor_id=user_id,
            source_id=locked_board.source_id,
            detail={
                "name": locked_board.title,
                "board_id": encode_id("board", locked_board.id),
                "version_no": new_version_no,
                "draft_revision": draft_revision,
            },
        )
        return version


# ---------------------------------------------------------------- 历史版本
_LIST_VERSIONS_SQL = """
SELECT v.id, v.version_no, v.created_at,
       s.id AS source_id, s.name AS source_name, s.kind AS source_kind,
       u.display_name AS created_by,
       vdb.state AS binding_state, vdb.binding_no, vdb.issues AS binding_issues,
       fv.version_no AS file_version_no, fv.created_at AS file_uploaded_at,
       cfv.version_no AS checked_file_version_no
FROM board_version v
JOIN data_source s ON s.id = v.source_id
JOIN user_account u ON u.id = v.created_by
LEFT JOIN version_data_binding vdb ON vdb.version_id = v.id
LEFT JOIN source_file_version fv ON fv.id = vdb.file_version_id
LEFT JOIN source_file_version cfv ON cfv.id = vdb.checked_file_version_id
WHERE v.board_id = %(board_id)s
  AND (%(before_no)s::integer IS NULL OR v.version_no < %(before_no)s)
ORDER BY v.version_no DESC
LIMIT %(limit)s
"""


def list_versions(
    board_id: UUID,
    user_id: UUID,
    *,
    cursor: str | None = None,
    limit: int = limits.PAGE_DEFAULT,
) -> tuple[list[dict[str, Any]], str | None]:
    """按版本号从新到旧列出正式版本。已归档看板也能查看，不触发文件切换。"""
    owned_board(user_id, board_id, allow_archived=True)
    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "versions", "user": user_id, "board": board_id}
    before_no: int | None = None
    if cursor:
        try:
            before_no = int(decode_cursor(cursor, bind=bind))
        except (TypeError, ValueError):
            raise Problem("VALIDATION_FAILED", "翻页位置已失效，请从第一页重新加载") from None

    found = rows(
        _LIST_VERSIONS_SQL,
        {"board_id": board_id, "before_no": before_no, "limit": limit + 1},
    )
    page = found[:limit]
    more = len(found) > limit
    items: list[dict[str, Any]] = []
    for r in page:
        data: dict[str, Any] | None = None
        if is_file_kind(r["source_kind"]):
            state = r["binding_state"] or "detached"
            issues = list(_parse_json(r["binding_issues"], []) or [])
            newer = (
                {"file_version_no": r["checked_file_version_no"], "issues": issues}
                if state == "held" and issues and r["checked_file_version_no"] is not None
                else None
            )
            data = {
                "file_version_no": r["file_version_no"],
                "uploaded_at": r["file_uploaded_at"],
                "binding_no": r["binding_no"],
                "state": state,
                "newer": newer,
            }
        item: dict[str, Any] = {
            "id": encode_id("version", r["id"]),
            "version_no": r["version_no"],
            "source": {
                "id": encode_id("source", r["source_id"]),
                "name": r["source_name"],
                "kind": r["source_kind"],
            },
            "created_by": r["created_by"],
            "created_at": r["created_at"],
            "data": data,
        }
        items.append(item)

    next_cursor = encode_cursor(page[-1]["version_no"], bind=bind) if more else None
    return items, next_cursor


def get_version(version_id: UUID, user_id: UUID) -> dict[str, Any]:
    """读取某个正式版本的三类定义与当前数据版本，不含数据，不存在返回 404。"""
    version = owned_version(user_id, version_id)
    if version.board.archived_at is not None:
        raise Problem("BOARD_ARCHIVED")
    if not catalog_resolve.has_grant(version.source_id, user_id):
        raise Problem("ACCESS_REVOKED")

    analysis = upgrade.load_analysis(version.analysis)
    page = upgrade.load_page(version.page)
    interaction = upgrade.load_interaction(version.interaction)

    source = version.source
    binding = (
        VersionDataBinding.objects.filter(version_id=version.id).first()
        if is_file_kind(source.kind)
        else None
    )
    page_data = binding_mod.version_page_data(source, binding)

    result: dict[str, Any] = {
        "id": encode_id("version", version.id),
        "board_id": encode_id("board", version.board_id),
        "version_no": version.version_no,
        "source": {
            "id": encode_id("source", source.id),
            "name": source.name,
            "kind": source.kind,
        },
        "created_at": version.created_at,
        "analysis": analysis.to_json(),
        "page": page.to_json(),
        "interaction": interaction.to_json(),
    }
    if page_data is not None:
        result["data"] = page_data
    return result


def restore_version(version_id: UUID, user_id: UUID, *, expected_revision: int) -> BoardDraft:
    """用指定历史版本的三类定义覆盖当前草稿，不动任何已保存版本。"""
    with atomic():
        assert_active(user_id)
        version = owned_version(user_id, version_id)
        board = lock(Board, version.board_id)
        if board.owner_id != user_id:
            raise Problem("NOT_FOUND")
        if board.archived_at is not None:
            raise Problem("BOARD_ARCHIVED")

        if not catalog_resolve.has_grant(version.source_id, user_id):
            raise Problem("ACCESS_REVOKED")

        draft = lock(BoardDraft, board.id)
        if draft.revision != expected_revision:
            raise _revision_conflict(draft)

        analysis = upgrade.load_analysis(version.analysis)
        page = upgrade.load_page(version.page)
        interaction = upgrade.load_interaction(version.interaction)
        raw_a, raw_p, raw_i = analysis.to_json(), page.to_json(), interaction.to_json()
        _check_definition_limits(raw_a, raw_p, raw_i)

        ver_source = version.source
        new_fv_id: UUID | None = None
        new_struct_id: UUID | None = None
        new_checked_id: UUID | None = None
        if is_file_kind(ver_source.kind):
            binding = VersionDataBinding.objects.filter(version_id=version.id).first()
            if (
                binding is not None
                and binding.file_version_id is not None
                and SourceFileContent.objects.filter(
                    file_version_id=binding.file_version_id
                ).exists()
            ):
                new_fv_id = binding.file_version_id
                new_struct_id = binding.structure_id or version.structure_id
                new_checked_id = binding.checked_file_version_id
            elif (
                ver_source.current_file_version_id is not None
                and SourceFileContent.objects.filter(
                    file_version_id=ver_source.current_file_version_id
                ).exists()
            ):
                new_fv_id = ver_source.current_file_version_id
                new_struct_id = ver_source.current_structure_id
                new_checked_id = ver_source.current_file_version_id

        affected = execute(
            """
            UPDATE board_draft
            SET revision = revision + 1,
                base_version_id = %s,
                structure_id = %s,
                file_version_id = %s,
                checked_file_version_id = %s,
                data_issues = '[]'::jsonb,
                analysis = %s::jsonb,
                page = %s::jsonb,
                interaction = %s::jsonb,
                updated_by_kind = 'user',
                updated_at = now()
            WHERE board_id = %s AND revision = %s
            """,
            [
                version.id,
                new_struct_id,
                new_fv_id,
                new_checked_id,
                json.dumps(raw_a, ensure_ascii=False),
                json.dumps(raw_p, ensure_ascii=False),
                json.dumps(raw_i, ensure_ascii=False),
                board.id,
                expected_revision,
            ],
        )
        if affected == 0:
            raise _revision_conflict(BoardDraft.objects.get(board_id=board.id))

        Board.objects.filter(id=board.id).update(source_id=version.source_id, updated_at=Now())
        updated = BoardDraft.objects.get(board_id=board.id)
        audit.record(
            "board.restore_version",
            target_kind="board",
            target_id=board.id,
            actor_id=user_id,
            source_id=version.source_id,
            detail={
                "name": board.title,
                "version_id": encode_id("version", version.id),
                "version_no": version.version_no,
                "revision": updated.revision,
            },
        )
        return updated


__all__ = [
    "CaliberConfirmReceipt",
    "Definitions",
    "archive_board",
    "attach_version_data",
    "blockers",
    "confirm_caliber",
    "content_hash",
    "create_board",
    "create_draft_plan",
    "draft_definitions",
    "get_board",
    "get_draft",
    "get_version",
    "list_boards",
    "list_versions",
    "owned_board",
    "owned_version",
    "plan_hash",
    "release_board_data",
    "remap_draft",
    "rename_board",
    "restore_board",
    "restore_version",
    "save_draft",
    "save_version",
    "validate_draft",
    "version_definitions",
    "write_draft",
]
