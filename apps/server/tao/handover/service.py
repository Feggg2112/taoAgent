"""资产交接：预览、单事务原子执行、提交前核对与记录列表，对应《09 资产交接》。

整个交接在平台库单事务内完成，不移动文件、不改分享链接、不查源库、不调模型，任一步失败
即完整回退并在独立事务写失败审计。加锁顺序严格遵循 ``user_account → data_source → board →
conversation → task``，且 ``accounts.transfer.lock_accounts`` 必须早于 ``idempotency.claim``，
防止两名管理员互相交接时在 ``idempotency_record`` 外键上死锁。
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, NoReturn
from uuid import UUID

from django.db import OperationalError, connection

from tao.accounts import transfer
from tao.accounts.models import UserAccount
from tao.audit import service as audit
from tao.common import idempotency, limits
from tao.common.db import CHANNEL_CANCEL, CHANNEL_TASK, atomic, execute, notify, rows
from tao.common.errors import Problem
from tao.common.ids import encode_id, new_uuid
from tao.common.pagination import decode_cursor, encode_cursor
from tao.tasks.lease import finalize_cancelled_side_effects

log = logging.getLogger("tao.handover")

#: 幂等记录作用域
_IDEMPOTENCY_SCOPE = "handover"

#: 交接事务等锁上限（毫秒），超时后放弃并回退，不长时间卡住其他操作
LOCK_TIMEOUT_MS = 5000


class _HandoverAbort(Exception):
    """内部可控中止信号，用于在事务退出并回退后统一补写失败审计与 503 响应。"""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True, slots=True)
class _HandoverSnapshot:
    """预览与锁内复核共用的待转清单快照，保证预览统计、ETag 与执行结果一致。"""

    source_user: UserAccount
    target_user: UserAccount
    has_assets: bool
    moves: dict[str, int]
    grants_added: list[str]
    files_renamed: list[dict[str, str]]
    rename_map: dict[UUID, str]
    shares: dict[str, int]
    etag: str


def _parse_json_object(raw: Any) -> dict[str, Any]:
    """兼容原生查询返回 JSON 字符串与已反序列化字典两种形态。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    return {}


def _party_dict(account: UserAccount) -> dict[str, Any]:
    """组装 ``HandoverParty`` 响应结构。"""
    return {
        "id": encode_id("user", account.id),
        "name": account.display_name,
        "is_active": bool(account.is_active),
    }


def _raise_with_admin_invalid() -> NoReturn:
    """原账号不是管理员却勾选转交管理员身份时抛出 422。"""
    message = "原账号不是管理员，没有可以转交的管理员身份"
    raise Problem(
        "VALIDATION_FAILED",
        message,
        details={"errors": [{"field": "with_admin", "message": message}]},
    )


def _raise_empty_assets(from_user_id: UUID) -> NoReturn:
    """原账号名下无任何可转交资产时抛 409，若曾交接过则附上次接收人信息。"""
    last = rows(
        "SELECT h.id, h.to_user_id, u.display_name AS to_name, h.created_at"
        " FROM asset_handover h"
        " JOIN user_account u ON u.id = h.to_user_id"
        " WHERE h.from_user_id = %s"
        " ORDER BY h.created_at DESC, h.id DESC"
        " LIMIT 1",
        [from_user_id],
    )
    if last:
        item = last[0]
        to_name = item["to_name"]
        raise Problem(
            "STATE_CONFLICT",
            f"该账号名下已没有可转交的内容，上次已转交给 {to_name}",
            details={
                "last_handover_id": encode_id("handover", item["id"]),
                "last_to_user_id": encode_id("user", item["to_user_id"]),
                "last_to_user_name": to_name,
            },
        )
    raise Problem("STATE_CONFLICT", "该账号名下没有可转交的内容")


def _compute_file_renames(
    from_display_name: str,
    active_from_files: list[dict[str, Any]],
    target_active_names: set[str],
) -> tuple[dict[UUID, str], list[dict[str, str]]]:
    """计算与接收人活跃个人文件重名时的目标名称，加后缀仍重名时依次追加序号。

    已占用集合同时包含接收人当前活跃文件名、原账号全部活跃文件名与已分配目标名，
    避免同批次转交的多个文件在 ``data_source_ix7`` 唯一索引上互相冲突。
    """
    occupied = set(target_active_names) | {item["name"] for item in active_from_files}
    rename_map: dict[UUID, str] = {}
    files_renamed: list[dict[str, str]] = []
    suffix = f"（来自{from_display_name}）"
    for item in sorted(active_from_files, key=lambda r: (r["name"], r["id"])):
        orig = item["name"]
        if orig not in target_active_names:
            continue
        candidate = f"{orig}{suffix}"
        if candidate in occupied:
            seq = 2
            while f"{orig}{suffix}{seq}" in occupied:
                seq += 1
            candidate = f"{orig}{suffix}{seq}"
        occupied.add(candidate)
        rename_map[item["id"]] = candidate
        files_renamed.append({"from": orig, "to": candidate})
    return rename_map, files_renamed


def _collect_snapshot(source_user: UserAccount, target_user: UserAccount) -> _HandoverSnapshot:
    """采集原账号待转清单、重名计算、新增授权、分享状态分布与确定性清单摘要 ``ETag``。"""
    from_id = source_user.id
    to_id = target_user.id

    board_rows = rows(
        "SELECT id, archived_at IS NOT NULL AS archived FROM board WHERE owner_id = %s ORDER BY id",
        [from_id],
    )
    conv_rows = rows(
        "SELECT id, kind, closed_at IS NOT NULL AS closed"
        " FROM conversation WHERE owner_id = %s ORDER BY id",
        [from_id],
    )
    file_rows = rows(
        "SELECT id, name, deleted_at IS NOT NULL AS deleted"
        " FROM data_source WHERE scope = 'personal' AND owner_id = %s ORDER BY id",
        [from_id],
    )
    target_file_rows = rows(
        "SELECT name FROM data_source"
        " WHERE scope = 'personal' AND owner_id = %s AND deleted_at IS NULL",
        [to_id],
    )
    grant_rows = rows(
        "SELECT g.source_id, d.name, d.scope, d.deleted_at IS NOT NULL AS deleted"
        " FROM source_grant g"
        " JOIN data_source d ON d.id = g.source_id"
        " WHERE g.user_id = %s AND g.revoked_at IS NULL"
        " ORDER BY g.source_id",
        [from_id],
    )
    target_grant_rows = rows(
        "SELECT source_id FROM source_grant WHERE user_id = %s AND revoked_at IS NULL",
        [to_id],
    )
    share_rows = rows(
        "SELECT share_id, state FROM share_state WHERE owner_id = %s ORDER BY share_id",
        [from_id],
    )

    active_from_files = [r for r in file_rows if not r["deleted"]]
    target_active_names = {r["name"] for r in target_file_rows}
    rename_map, files_renamed = _compute_file_renames(
        source_user.display_name, active_from_files, target_active_names
    )

    active_grants = [r for r in grant_rows if not r["deleted"]]
    target_grant_ids = {r["source_id"] for r in target_grant_rows}
    grants_added = [
        r["name"]
        for r in sorted(active_grants, key=lambda r: (r["name"], r["source_id"]))
        if r["scope"] == "platform" and r["source_id"] not in target_grant_ids
    ]

    # share_state 的 no_access 对外统一归入 ended
    shares = {"ok": 0, "paused": 0, "detached": 0, "ended": 0}
    for item in share_rows:
        st = item["state"]
        if st in ("ok", "paused", "detached"):
            shares[st] += 1
        else:
            shares["ended"] += 1

    moves = {
        "boards": len(board_rows),
        "archived_boards": sum(1 for r in board_rows if r["archived"]),
        "conversations": len(conv_rows),
        "admin_conversations": sum(1 for r in conv_rows if r["kind"] == "admin"),
        "personal_files": len(active_from_files),
        "source_grants": len(active_grants),
    }
    # 只要四类资产表任意存在归属行即允许交接，与账号列表 handover_available 和提交前核对保持一致
    has_assets = bool(board_rows or conv_rows or file_rows or grant_rows)

    digest_payload = {
        "from": {
            "id": str(from_id),
            "role": source_user.role,
            "is_active": bool(source_user.is_active),
            "display_name": source_user.display_name,
        },
        "to": {
            "id": str(to_id),
            "role": target_user.role,
            "is_active": bool(target_user.is_active),
            "display_name": target_user.display_name,
        },
        "boards": [[str(r["id"]), bool(r["archived"])] for r in board_rows],
        "conversations": [[str(r["id"]), r["kind"], bool(r["closed"])] for r in conv_rows],
        "files": [[str(r["id"]), r["name"], bool(r["deleted"])] for r in file_rows],
        "files_renamed": [[r["from"], r["to"]] for r in files_renamed],
        "grants": [str(r["source_id"]) for r in grant_rows],
        "grants_added": grants_added,
        "shares": [[str(r["share_id"]), r["state"]] for r in share_rows],
    }
    canonical = json.dumps(
        digest_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    etag = f"ho_{hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:32]}"

    return _HandoverSnapshot(
        source_user=source_user,
        target_user=target_user,
        has_assets=has_assets,
        moves=moves,
        grants_added=grants_added,
        files_renamed=files_renamed,
        rename_map=rename_map,
        shares=shares,
        etag=etag,
    )


def preview_handover(
    from_user_id: UUID,
    to_user_id: UUID | None,
    *,
    with_admin: bool = False,
) -> tuple[dict[str, Any], str]:
    """预览资产交接清单与确定性 ``ETag``，不做任何写库操作。

    Raises:
        Problem: 原账号不存在返回 404；接收人无效/已停用/为本人或名下无资产返回 409；
            原账号非管理员却勾选 ``with_admin`` 返回 422。
    """
    source_user = UserAccount.objects.filter(id=from_user_id).first()
    if source_user is None:
        raise Problem("NOT_FOUND")
    if to_user_id == from_user_id:
        raise Problem("STATE_CONFLICT", "接收人不能是原账号本人，请另选一人")
    target_user = (
        UserAccount.objects.filter(id=to_user_id).first() if to_user_id is not None else None
    )
    if target_user is None or not target_user.is_active:
        raise Problem("STATE_CONFLICT", "接收人不存在或已停用，请另选一人")
    if with_admin and source_user.role != "admin":
        _raise_with_admin_invalid()

    snapshot = _collect_snapshot(source_user, target_user)
    if not snapshot.has_assets:
        _raise_empty_assets(from_user_id)

    admin_role_available = source_user.role == "admin"
    admin_role_required = transfer.leaves_no_admin(from_user_id, with_admin=False)
    admin_conversations_readable = target_user.role == "admin" or bool(with_admin)

    body = {
        "from": _party_dict(source_user),
        "to": _party_dict(target_user),
        "moves": snapshot.moves,
        "grants_added": snapshot.grants_added,
        "files_renamed": snapshot.files_renamed,
        "shares": snapshot.shares,
        "admin_role_available": admin_role_available,
        "admin_role_required": admin_role_required,
        "admin_conversations_readable": admin_conversations_readable,
    }
    return body, snapshot.etag


def _lookup_idempotency(user_id: UUID, key: str, body: dict[str, Any]) -> idempotency.Replay | None:
    """在开启交接事务和比对 ``If-Match`` 前查已有幂等记录，避免完成后重复提交误报 412。"""
    digest = idempotency.request_hash(body)
    found = rows(
        "SELECT request_hash, status_code, response FROM idempotency_record"
        " WHERE user_id = %s AND scope = %s AND key = %s",
        [user_id, _IDEMPOTENCY_SCOPE, key],
    )
    if not found:
        return None
    row = found[0]
    if row["request_hash"] != digest:
        raise Problem("IDEMPOTENCY_MISMATCH")
    return idempotency.Replay(int(row["status_code"]), _parse_json_object(row["response"]))


def _lock_involved_sources(from_user_id: UUID) -> None:
    """按编号顺序锁住涉及的个人文件与原账号有效平台授权来源，与收回授权和改开放范围互斥。"""
    rows(
        "SELECT id FROM data_source"
        " WHERE (scope = 'personal' AND owner_id = %(from_user)s)"
        "    OR id IN ("
        "      SELECT source_id FROM source_grant"
        "      WHERE user_id = %(from_user)s AND revoked_at IS NULL"
        "    )"
        " ORDER BY id FOR UPDATE",
        {"from_user": from_user_id},
    )


def _insert_handover_record(
    *,
    handover_id: UUID,
    from_user_id: UUID,
    to_user_id: UUID,
    actor_id: UUID,
    with_admin: bool,
) -> None:
    """按《09 资产交接 · 执行语句》第 3 步登记交接清单与交接前每条链接的状态。"""
    execute(
        "INSERT INTO asset_handover"
        "  (id, from_user_id, to_user_id, requested_by, with_admin, items, share_states)"
        " SELECT %(handover)s, %(from_user)s, %(to_user)s, %(admin_user)s, %(with_admin)s,"
        "   jsonb_build_object("
        "     'boards', (SELECT coalesce(jsonb_agg(id ORDER BY id), '[]'::jsonb)"
        "                FROM board WHERE owner_id = %(from_user)s),"
        "     'conversations', (SELECT coalesce(jsonb_agg(id ORDER BY id), '[]'::jsonb)"
        "                       FROM conversation WHERE owner_id = %(from_user)s),"
        "     'files', (SELECT coalesce(jsonb_agg(id ORDER BY id), '[]'::jsonb)"
        "               FROM data_source WHERE owner_id = %(from_user)s),"
        "     'sources', (SELECT coalesce(jsonb_agg(source_id ORDER BY source_id), '[]'::jsonb)"
        "                 FROM source_grant"
        "                 WHERE user_id = %(from_user)s AND revoked_at IS NULL)),"
        "   (SELECT coalesce(jsonb_object_agg(share_id, state), '{}'::jsonb)"
        "    FROM share_state WHERE owner_id = %(from_user)s)",
        {
            "handover": handover_id,
            "from_user": from_user_id,
            "to_user": to_user_id,
            "admin_user": actor_id,
            "with_admin": bool(with_admin),
        },
    )


def _transfer_ownership(
    *,
    from_user_id: UUID,
    to_user_id: UUID,
    rename_map: dict[UUID, str],
) -> None:
    """按《09 资产交接 · 执行语句》第 4 步转移个人文件、看板、全部会话与任务。

    必须在结束原账号授权之前完成，避免触发分享失权规则。个人文件 ``ai_visible`` 保持原值。
    """
    rename_json = json.dumps({str(k): v for k, v in rename_map.items()}, ensure_ascii=False)
    execute(
        "UPDATE data_source d"
        " SET owner_id = %(to_user)s,"
        "     grant_epoch = d.grant_epoch + 1,"
        "     row_version = d.row_version + 1,"
        "     updated_at = now(),"
        "     name = COALESCE(%(rename_map)s::jsonb ->> d.id::text, d.name)"
        " WHERE d.scope = 'personal' AND d.owner_id = %(from_user)s",
        {"to_user": to_user_id, "from_user": from_user_id, "rename_map": rename_json},
    )
    execute(
        "UPDATE board SET owner_id = %(to_user)s WHERE owner_id = %(from_user)s",
        {"to_user": to_user_id, "from_user": from_user_id},
    )
    task_rows = rows(
        "WITH moved AS ("
        "  UPDATE conversation c"
        "  SET owner_id = %(to_user)s,"
        "      updated_at = now(),"
        "      closed_at = coalesce(c.closed_at, CASE WHEN c.kind = 'admin' AND EXISTS ("
        "        SELECT 1 FROM conversation x"
        "        WHERE x.kind = 'admin' AND x.owner_id = %(to_user)s"
        "          AND x.source_id = c.source_id AND x.closed_at IS NULL"
        "      ) THEN now() END)"
        "  WHERE c.owner_id = %(from_user)s"
        "  RETURNING c.id, c.closed_at IS NOT NULL AS closed"
        ")"
        " UPDATE task t"
        " SET status = CASE WHEN m.closed THEN 'cancelled' ELSE 'queued' END,"
        "     stage = NULL,"
        "     finished_at = CASE WHEN m.closed THEN now() END,"
        "     attempt = 0, run_after = now(), lease_owner = NULL, lease_expires_at = NULL"
        " FROM moved m"
        " WHERE t.conversation_id = m.id"
        "   AND (t.status = 'running'"
        "        OR (m.closed AND t.status IN ('queued', 'waiting_user', 'waiting_admin')))"
        " RETURNING t.id, t.status, m.id AS conversation_id",
        {"to_user": to_user_id, "from_user": from_user_id},
    )
    for item in task_rows:
        task_id = item["id"]
        if item["status"] == "cancelled":
            finalize_cancelled_side_effects(task_id, item["conversation_id"], None)
        else:
            # 通知旧 Worker 停手，并唤醒 Worker 按新所有者身份重新领取
            notify(CHANNEL_CANCEL, str(task_id))
            notify(CHANNEL_TASK, str(task_id))


def _grant_target_sources(
    *,
    from_user_id: UUID,
    to_user_id: UUID,
    actor_id: UUID,
    handover_id: UUID,
) -> None:
    """按《09 资产交接 · 执行语句》第 5 步为接收人补齐平台授权，已有的跳过。"""
    execute(
        "INSERT INTO source_grant (source_id, user_id, granted_by, handover_id)"
        " SELECT source_id, %(to_user)s, %(admin_user)s, %(handover)s"
        " FROM source_grant"
        " WHERE user_id = %(from_user)s AND revoked_at IS NULL"
        " ON CONFLICT (user_id, source_id) WHERE revoked_at IS NULL DO NOTHING",
        {
            "from_user": from_user_id,
            "to_user": to_user_id,
            "admin_user": actor_id,
            "handover": handover_id,
        },
    )


def _end_source_grants(*, from_user_id: UUID, handover_id: UUID) -> None:
    """按《09 资产交接 · 执行语句》第 6 步递增涉及来源版本并结束原账号授权。"""
    execute(
        "UPDATE data_source"
        " SET grant_epoch = grant_epoch + 1, row_version = row_version + 1, updated_at = now()"
        " WHERE id IN ("
        "   SELECT source_id FROM source_grant"
        "   WHERE user_id = %(from_user)s AND revoked_at IS NULL"
        " )",
        {"from_user": from_user_id},
    )
    execute(
        "UPDATE source_grant"
        " SET revoked_at = now(), end_reason = 'handover', handover_id = %(handover)s"
        " WHERE user_id = %(from_user)s AND revoked_at IS NULL",
        {"from_user": from_user_id, "handover": handover_id},
    )


def _verify_before_commit(from_user_id: UUID, handover_id: UUID) -> dict[str, int]:
    """按《09 资产交接 · 执行语句》提交前核对：原账号四类资产归零且无任何分享状态改变。"""
    found = rows(
        "SELECT"
        "  (SELECT count(*) FROM board WHERE owner_id = %(from_user)s) AS boards,"
        "  (SELECT count(*) FROM conversation WHERE owner_id = %(from_user)s) AS conversations,"
        "  (SELECT count(*) FROM data_source WHERE owner_id = %(from_user)s) AS files,"
        "  (SELECT count(*) FROM source_grant"
        "   WHERE user_id = %(from_user)s AND revoked_at IS NULL) AS grants,"
        "  (SELECT count(*)"
        "   FROM asset_handover h"
        "   CROSS JOIN LATERAL jsonb_each_text(h.share_states) e"
        "   LEFT JOIN share_state n ON n.share_id = e.key::uuid"
        "   WHERE h.id = %(handover)s AND n.state IS DISTINCT FROM e.value) AS changed_shares",
        {"from_user": from_user_id, "handover": handover_id},
    )[0]
    return {k: int(v) for k, v in found.items()}


def _is_lock_timeout(exc: BaseException) -> bool:
    """判断异常链中是否包含 PostgreSQL 锁等待超时错误码 ``55P03``。"""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        code = getattr(cur, "sqlstate", None) or getattr(cur, "pgcode", None)
        if code == "55P03":
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _record_failure_audit(
    *,
    actor_id: UUID,
    from_user_id: UUID,
    to_user_id: UUID | None,
    source_name: str | None,
    reason: str,
) -> None:
    """主事务完整回退后，在独立事务写入 ``account.handover_failed`` 审计。"""
    try:
        connection.close_if_unusable_or_obsolete()
        resolved_name = source_name
        if resolved_name is None:
            resolved_name = (
                UserAccount.objects.filter(id=from_user_id)
                .values_list("display_name", flat=True)
                .first()
            )
        detail: dict[str, Any] = {"reason": reason}
        if resolved_name:
            detail["name"] = resolved_name
        if to_user_id is not None:
            detail["to_user_id"] = encode_id("user", to_user_id)
        with atomic():
            audit.record(
                "account.handover_failed",
                target_kind="user",
                target_id=from_user_id,
                actor_kind="user",
                actor_id=actor_id,
                detail=detail,
            )
    except Exception:
        log.exception(
            "handover_failure_audit_failed",
            extra={"from_user_id": str(from_user_id), "actor_id": str(actor_id)},
        )


def execute_handover(
    actor_id: UUID,
    from_user_id: UUID,
    to_user_id: UUID | None,
    *,
    with_admin: bool,
    expected_etag: str,
    idempotency_key: str,
    to_user_ref: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """在单事务内原子执行资产交接；首次成功返回 ``(201, result)``，幂等重放返回 ``(200, result)``。

    执行前先查已提交的幂等记录，防止交接完成后清单变化导致重复提交误报 412。
    事务内先设 5 秒 ``lock_timeout`` 并调用 ``accounts.transfer.lock_accounts``，再执行
    ``idempotency.claim``，严格避免两管理员互相交接死锁；中途发生非业务异常、锁超时或
    提交前核对不通过时，完整回退事务并在独立事务写 ``account.handover_failed`` 后抛 503。
    """
    clean_key = (idempotency_key or "").strip()
    if not 8 <= len(clean_key) <= 128:
        raise Problem("VALIDATION_FAILED", "缺少 Idempotency-Key")

    idem_body = {
        "from_user_id": str(from_user_id),
        "to_user_id": str(to_user_id) if to_user_id is not None else (to_user_ref or ""),
        "with_admin": bool(with_admin),
    }

    if not UserAccount.objects.filter(id=actor_id, is_active=True, role="admin").exists():
        raise Problem("FORBIDDEN")

    # 先查已提交的幂等记录再比对 If-Match，避免首次交接完成后重复提交误报 412
    replay = _lookup_idempotency(actor_id, clean_key, idem_body)
    if replay is not None:
        return 200, dict(replay.response)

    if to_user_id is None:
        if not UserAccount.objects.filter(id=from_user_id).exists():
            raise Problem("NOT_FOUND")
        raise Problem("STATE_CONFLICT", "接收人不存在或已停用，请另选一人")

    source_display_name: str | None = None
    failure_reason: str | None = None
    try:
        with atomic():
            execute("SELECT set_config('lock_timeout', %s, true)", [f"{LOCK_TIMEOUT_MS}ms"])

            # 必须在 idempotency.claim 之前锁账号，防止两管理员互相交接时在操作人外键上死锁
            locked = transfer.lock_accounts(from_user_id, to_user_id, actor_id=actor_id)
            source_display_name = locked.source.display_name

            claimed_replay = idempotency.claim(
                actor_id,
                _IDEMPOTENCY_SCOPE,
                clean_key,
                idem_body,
                status_code=201,
            )
            if claimed_replay is not None:
                return 200, dict(claimed_replay.response)

            _lock_involved_sources(from_user_id)

            if with_admin and locked.source.role != "admin":
                _raise_with_admin_invalid()

            snapshot = _collect_snapshot(locked.source, locked.target)
            if not snapshot.has_assets:
                _raise_empty_assets(from_user_id)
            if snapshot.etag != expected_etag:
                raise Problem("REVISION_CONFLICT", "预览之后账号或待转清单已变化，请重新预览")

            handover_id = new_uuid()
            _insert_handover_record(
                handover_id=handover_id,
                from_user_id=from_user_id,
                to_user_id=to_user_id,
                actor_id=actor_id,
                with_admin=with_admin,
            )
            _transfer_ownership(
                from_user_id=from_user_id,
                to_user_id=to_user_id,
                rename_map=snapshot.rename_map,
            )
            _grant_target_sources(
                from_user_id=from_user_id,
                to_user_id=to_user_id,
                actor_id=actor_id,
                handover_id=handover_id,
            )
            _end_source_grants(from_user_id=from_user_id, handover_id=handover_id)
            transfer.stop_source(locked, with_admin=with_admin)

            check = _verify_before_commit(from_user_id, handover_id)
            if any(
                check[k] != 0
                for k in ("boards", "conversations", "files", "grants", "changed_shares")
            ):
                log.error(
                    "handover_verification_failed",
                    extra={
                        "handover_id": str(handover_id),
                        "from_user_id": str(from_user_id),
                        "to_user_id": str(to_user_id),
                        "check": check,
                    },
                )
                raise _HandoverAbort("提交前核对未通过")

            result_payload = {
                "handover_id": encode_id("handover", handover_id),
                "moves": snapshot.moves,
            }
            idempotency.complete(
                actor_id,
                _IDEMPOTENCY_SCOPE,
                clean_key,
                result_payload,
                status_code=201,
            )
            audit.record(
                "account.handover",
                target_kind="user",
                target_id=from_user_id,
                actor_kind="user",
                actor_id=actor_id,
                detail={
                    "name": locked.source.display_name,
                    "handover_id": result_payload["handover_id"],
                    "to_user_id": encode_id("user", to_user_id),
                    "to_user_name": locked.target.display_name,
                    "with_admin": bool(with_admin),
                    "moves": snapshot.moves,
                },
            )
            return 201, result_payload
    except Problem as exc:
        # 并发同键提交且交接自身时，先到请求提交后操作人已停用，后到线程在此补读幂等重放
        if exc.code in ("FORBIDDEN", "STATE_CONFLICT"):
            late_replay = _lookup_idempotency(actor_id, clean_key, idem_body)
            if late_replay is not None:
                return 200, dict(late_replay.response)
        raise
    except _HandoverAbort as exc:
        failure_reason = exc.reason
    except OperationalError as exc:
        if _is_lock_timeout(exc):
            failure_reason = "等待锁定超时"
            log.warning(
                "handover_lock_timeout",
                extra={
                    "from_user_id": str(from_user_id),
                    "to_user_id": str(to_user_id),
                    "actor_id": str(actor_id),
                },
            )
        else:
            failure_reason = "执行过程发生数据库异常"
            log.error(
                "handover_operational_error",
                exc_info=exc,
                extra={
                    "from_user_id": str(from_user_id),
                    "to_user_id": str(to_user_id),
                    "actor_id": str(actor_id),
                },
            )
    except Exception as exc:
        failure_reason = "执行过程发生异常"
        log.error(
            "handover_unexpected_error",
            exc_info=exc,
            extra={
                "from_user_id": str(from_user_id),
                "to_user_id": str(to_user_id),
                "actor_id": str(actor_id),
            },
        )

    _record_failure_audit(
        actor_id=actor_id,
        from_user_id=from_user_id,
        to_user_id=to_user_id,
        source_name=source_display_name,
        reason=failure_reason or "执行过程发生异常",
    )
    if failure_reason == "等待锁定超时":
        raise Problem("HANDOVER_FAILED", "资产交接等待锁定超时，已全部回退，请稍后重试")
    raise Problem("HANDOVER_FAILED")


# ---------------------------------------------------------------- 交接记录列表
_LIST_HANDOVERS_SQL = """
SELECT
  h.id,
  h.from_user_id,
  fu.display_name AS from_name,
  fu.is_active AS from_active,
  h.to_user_id,
  tu.display_name AS to_name,
  tu.is_active AS to_active,
  h.requested_by,
  ru.display_name AS requested_name,
  h.with_admin,
  h.items,
  h.created_at
FROM asset_handover h
JOIN user_account fu ON fu.id = h.from_user_id
JOIN user_account tu ON tu.id = h.to_user_id
JOIN user_account ru ON ru.id = h.requested_by
WHERE (h.from_user_id = %(user_id)s OR h.to_user_id = %(user_id)s)
  AND (
    %(before_at)s::timestamptz IS NULL
    OR (h.created_at, h.id) < (%(before_at)s::timestamptz, %(before_id)s::uuid)
  )
ORDER BY h.created_at DESC, h.id DESC
LIMIT %(limit)s
"""


def _parse_uuid_list(raw: Any) -> list[UUID]:
    """把 ``asset_handover.items`` 中的编号数组解析为 ``UUID`` 列表。"""
    if not isinstance(raw, list):
        return []
    out: list[UUID] = []
    for item in raw:
        try:
            out.append(item if isinstance(item, UUID) else UUID(str(item)))
        except ValueError:
            continue
    return out


def list_handovers(
    viewer_id: UUID,
    user_id: UUID,
    *,
    cursor: str | None = None,
    limit: int = limits.PAGE_DEFAULT,
) -> tuple[list[dict[str, Any]], str | None]:
    """分页查询账号转出与转入的成功交接记录，按新到旧排序并解析对象当前名称。

    Args:
        viewer_id: 当前查看记录的管理员编号，用于绑定加密游标。
        user_id: 被查询的账号编号，不存在返回 404。
    """
    if not UserAccount.objects.filter(id=user_id).exists():
        raise Problem("NOT_FOUND")

    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "user_handovers", "viewer": viewer_id, "user": user_id}
    before_at: datetime | None = None
    before_id: UUID | None = None
    if cursor:
        pos = decode_cursor(cursor, bind=bind)
        try:
            before_at = datetime.fromisoformat(pos[0])
            before_id = UUID(pos[1])
        except (TypeError, ValueError, IndexError):
            raise Problem("VALIDATION_FAILED", "翻页位置已失效，请从第一页重新加载") from None

    found = rows(
        _LIST_HANDOVERS_SQL,
        {
            "user_id": user_id,
            "before_at": before_at,
            "before_id": before_id,
            "limit": limit + 1,
        },
    )
    page_rows = found[:limit]
    more = len(found) > limit

    parsed_items: list[tuple[list[UUID], list[UUID], list[UUID], int]] = []
    all_board_ids: set[UUID] = set()
    all_source_ids: set[UUID] = set()
    for row in page_rows:
        raw_items = _parse_json_object(row["items"])
        b_ids = _parse_uuid_list(raw_items.get("boards"))
        f_ids = _parse_uuid_list(raw_items.get("files"))
        s_ids = _parse_uuid_list(raw_items.get("sources"))
        c_ids = _parse_uuid_list(raw_items.get("conversations"))
        parsed_items.append((b_ids, f_ids, s_ids, len(c_ids)))
        all_board_ids.update(b_ids)
        all_source_ids.update(f_ids)
        all_source_ids.update(s_ids)

    board_names: dict[UUID, str] = {}
    if all_board_ids:
        for r in rows("SELECT id, title FROM board WHERE id = ANY(%s)", [list(all_board_ids)]):
            board_names[r["id"]] = r["title"]

    source_names: dict[UUID, str | None] = {}
    if all_source_ids:
        for r in rows(
            "SELECT id, CASE WHEN deleted_at IS NULL THEN name ELSE NULL END AS name"
            " FROM data_source WHERE id = ANY(%s)",
            [list(all_source_ids)],
        ):
            source_names[r["id"]] = r["name"]

    records: list[dict[str, Any]] = []
    for row, (b_ids, f_ids, s_ids, conv_count) in zip(page_rows, parsed_items, strict=True):
        records.append(
            {
                "handover_id": encode_id("handover", row["id"]),
                "direction": "out" if row["from_user_id"] == user_id else "in",
                "from": {
                    "id": encode_id("user", row["from_user_id"]),
                    "name": row["from_name"],
                    "is_active": bool(row["from_active"]),
                },
                "to": {
                    "id": encode_id("user", row["to_user_id"]),
                    "name": row["to_name"],
                    "is_active": bool(row["to_active"]),
                },
                "requested_by": {
                    "id": encode_id("user", row["requested_by"]),
                    "name": row["requested_name"],
                },
                "with_admin": bool(row["with_admin"]),
                "items": {
                    "boards": [
                        {"id": encode_id("board", bid), "name": board_names.get(bid)}
                        for bid in b_ids
                    ],
                    "personal_files": [
                        {"id": encode_id("source", fid), "name": source_names.get(fid)}
                        for fid in f_ids
                    ],
                    "sources": [
                        {"id": encode_id("source", sid), "name": source_names.get(sid)}
                        for sid in s_ids
                    ],
                    "conversations": conv_count,
                },
                "created_at": row["created_at"],
            }
        )

    next_cursor = None
    if more and page_rows:
        last = page_rows[-1]
        next_cursor = encode_cursor([last["created_at"].isoformat(), str(last["id"])], bind=bind)
    return records, next_cursor
