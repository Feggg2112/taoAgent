"""只读分享的访客鉴权、只读页面读取与取数上下文构建。

访客接口完全独立于登录会话：使用路径限定在 ``/api/v1/share/{share_id}`` 的加密会话 Cookie，
以及用于按访问者独立计数的签名访客标识 Cookie。日志、错误信息与页面定义均严禁暴露密钥、密码、
计划全文、物理表名、确认过程或文件停在旧版的原因。
"""

import base64
import hashlib
import hmac
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from django.conf import settings
from django.http import HttpRequest, HttpResponse

from tao.boards.models import Board, BoardVersion, VersionDataBinding
from tao.common import access, crypto, limits, passwords, ratelimit
from tao.common.access import AccessContext, RowScope, ShareScope
from tao.common.context import request_id
from tao.common.db import execute, rows
from tao.common.errors import Problem
from tao.common.ids import decode_id, encode_id
from tao.definitions.analysis import Analysis
from tao.query.types import Purpose, RunRequest, Target
from tao.sharing import service as sharing_service
from tao.sharing.hooks import reconcile_no_access
from tao.sharing.models import ShareLink
from tao.sources.models import DataSource, SourceFileVersion

log = logging.getLogger("tao.sharing")

#: 随机访客标识 Cookie，用于按访问者分开计算输错密码次数
VISITOR_COOKIE_NAME = "tao_share_vid"
VISITOR_COOKIE_PATH = "/api/v1/share"
VISITOR_COOKIE_MAX_AGE = 30 * 24 * 3600

#: 访客会话 Cookie，路径严格限定到单条分享
SESSION_COOKIE_NAME = "tao_share_session"
SESSION_COOKIE_MAX_AGE = 14 * 24 * 3600

_FILE_SOURCE_KINDS = frozenset({"excel", "csv"})

_SESSION_LOOKUP_SQL = """
SELECT
  s.id AS share_id,
  s.board_id,
  s.version_id,
  s.secret_hash,
  s.password_hash,
  s.scope_revision,
  s.expires_at,
  st.state,
  v.source_id,
  now() AS db_now
FROM share_link s
JOIN share_state st ON st.share_id = s.id
JOIN board_version v ON v.id = s.version_id
WHERE s.id = %s
"""

_VISITOR_CHECK_SQL = """
SELECT failed_attempts, locked_until, now() AS db_now
FROM share_visitor
WHERE share_id = %s AND visitor_hash = %s
"""

_VISITOR_FAIL_SQL = """
INSERT INTO share_visitor (share_id, visitor_hash, failed_attempts, locked_until, last_seen_at)
VALUES (
  %s, %s, 1,
  CASE WHEN 1 >= %s THEN now() + make_interval(secs => %s) ELSE NULL END,
  now()
)
ON CONFLICT (share_id, visitor_hash) DO UPDATE SET
  failed_attempts = CASE
    WHEN share_visitor.locked_until IS NOT NULL AND share_visitor.locked_until > now()
      THEN share_visitor.failed_attempts
    WHEN share_visitor.locked_until IS NOT NULL AND share_visitor.locked_until <= now()
      THEN 1
    ELSE share_visitor.failed_attempts + 1
  END,
  locked_until = CASE
    WHEN share_visitor.locked_until IS NOT NULL AND share_visitor.locked_until > now()
      THEN share_visitor.locked_until
    WHEN (CASE
            WHEN share_visitor.locked_until IS NOT NULL AND share_visitor.locked_until <= now()
              THEN 1
            ELSE share_visitor.failed_attempts + 1
          END) >= %s
      THEN now() + make_interval(secs => %s)
    ELSE NULL
  END,
  last_seen_at = now()
RETURNING failed_attempts, locked_until, now() AS db_now
"""

_VISITOR_RESET_SQL = """
INSERT INTO share_visitor (share_id, visitor_hash, failed_attempts, locked_until, last_seen_at)
VALUES (%s, %s, 0, NULL, now())
ON CONFLICT (share_id, visitor_hash) DO UPDATE SET
  failed_attempts = 0, locked_until = NULL, last_seen_at = now()
"""


@dataclass(frozen=True, slots=True)
class SessionOutcome:
    """访客建立会话的处理结果，由接口层统一写入 Cookie 或转成错误响应。"""

    visitor_cookie_value: str | None = None
    session_cookie_value: str | None = None
    session_cookie_path: str | None = None
    session_cookie_max_age: int | None = None
    problem: Problem | None = None


@dataclass(frozen=True, slots=True)
class PreparedShareQuery:
    """已通过实时鉴权的访客取数准备信息。"""

    run_request: RunRequest
    ctx: AccessContext
    source: DataSource
    file_version_no: int | None


def _sign_visitor_id(visitor_id: str) -> str:
    """给随机访客标识附加 HMAC 签名，防止伪造标识绕过新标识领取限速。"""
    sig = (
        base64.urlsafe_b64encode(crypto.keyed_digest("share.visitor_cookie", visitor_id))
        .decode("ascii")
        .rstrip("=")
    )
    return f"{visitor_id}.{sig}"


def _read_visitor_id(request: HttpRequest) -> str | None:
    """校验并读取请求里的访客标识 Cookie；缺失或签名无效返回 ``None``。"""
    raw = request.COOKIES.get(VISITOR_COOKIE_NAME)
    if not raw or "." not in raw:
        return None
    vid, _, sig = raw.partition(".")
    if not vid or not sig:
        return None
    expected = _sign_visitor_id(vid)
    if not hmac.compare_digest(raw, expected):
        return None
    return vid


def _seal_session_cookie(share_id: UUID, scope_revision: int, visitor_id: str) -> str:
    """用 AES-256-GCM 封装访客会话，以 ``share_id`` 作 AAD 防止跨分享复用。"""
    payload = json.dumps(
        {
            "share_id": str(share_id),
            "scope_revision": scope_revision,
            "visitor_id": visitor_id,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    box = crypto.seal(payload, aad=f"share_session:{share_id}".encode("ascii"))
    head = box.key_version.encode("ascii")
    raw = bytes([len(head)]) + head + box.nonce + box.ciphertext
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unseal_session_cookie(request: HttpRequest, share_id: UUID) -> tuple[int, str]:
    """读取并校验访客会话 Cookie，返回 ``(scope_revision, visitor_id)``。"""
    token = request.COOKIES.get(SESSION_COOKIE_NAME)
    if not token:
        raise Problem("UNAUTHENTICATED", "请重新打开分享链接")
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        size = raw[0]
        version, rest = raw[1 : 1 + size].decode("ascii"), raw[1 + size :]
        data = json.loads(
            crypto.unseal(
                rest[12:], rest[:12], version, aad=f"share_session:{share_id}".encode("ascii")
            )
        )
        if data.get("share_id") != str(share_id):
            raise ValueError("share_id mismatch")
        revision = data.get("scope_revision")
        visitor_id = data.get("visitor_id")
        if (
            not isinstance(revision, int)
            or isinstance(revision, bool)
            or not isinstance(visitor_id, str)
        ):
            raise ValueError("invalid session payload")
        return revision, visitor_id
    except (ValueError, IndexError, UnicodeDecodeError, TypeError):
        raise Problem("UNAUTHENTICATED", "请重新打开分享链接") from None


def apply_cookies(response: HttpResponse, outcome: SessionOutcome) -> None:
    """把会话结果里的新 Cookie 写到响应上，错误响应同样可下发访客标识 Cookie。"""
    if outcome.visitor_cookie_value is not None:
        response.set_cookie(
            VISITOR_COOKIE_NAME,
            outcome.visitor_cookie_value,
            max_age=VISITOR_COOKIE_MAX_AGE,
            path=VISITOR_COOKIE_PATH,
            httponly=True,
            secure=settings.SESSION_COOKIE_SECURE,
            samesite="Lax",
        )
    if (
        outcome.session_cookie_value is not None
        and outcome.session_cookie_path is not None
        and outcome.session_cookie_max_age is not None
    ):
        response.set_cookie(
            SESSION_COOKIE_NAME,
            outcome.session_cookie_value,
            max_age=outcome.session_cookie_max_age,
            path=outcome.session_cookie_path,
            httponly=True,
            secure=settings.SESSION_COOKIE_SECURE,
            samesite="Lax",
        )


def _issue_visitor_id(request: HttpRequest, addr: str) -> tuple[str, str | None]:
    """返回 ``(visitor_id, 需写入的 Cookie 值或 None)``；首次领取受每小时 100 次限速保护。"""
    existing = _read_visitor_id(request)
    if existing is not None:
        return existing, None
    hit = ratelimit.hit("share_visitor", addr, 3600)
    if hit.hits > limits.SHARE_VISITOR_MAX_PER_HOUR:
        wait = hit.retry_after(datetime.now(UTC))
        minutes = -(-wait // 60)
        raise Problem("RATE_LIMITED", f"操作过于频繁，请 {minutes} 分钟后再试", retry_after=wait)
    fresh = secrets.token_urlsafe(24)
    return fresh, _sign_visitor_id(fresh)


def create_share_session(
    request: HttpRequest,
    share_id: UUID,
    *,
    secret: str,
    password: str | None,
    addr: str,
) -> SessionOutcome:
    """核对链接密钥、实时状态与访问密码，成功返回待下发的访客会话 Cookie。

    分享不存在与密钥不匹配统一抛 404，不透露区别；单访问者连续输错 5 次密码后暂停 15 分钟，
    不影响同一链接上的其他访问者。
    """
    found = rows(_SESSION_LOOKUP_SQL, [share_id])
    if not found:
        raise Problem("NOT_FOUND")
    row = found[0]

    submitted_hash = hashlib.sha256(secret.encode("utf-8")).digest()
    if not hmac.compare_digest(submitted_hash, bytes(row["secret_hash"])):
        raise Problem("NOT_FOUND")

    state = row["state"]
    if state == "no_access":
        reconcile_no_access(share_id, source_id=row["source_id"], board_id=row["board_id"])
        raise Problem("SHARE_ENDED", "链接已失效，请联系分享人重新分享")
    if state == "ended":
        raise Problem("SHARE_ENDED", "链接已失效，请联系分享人重新分享")
    if state == "paused":
        raise Problem("SHARE_PAUSED", "数据源正在维护，请稍后再试")
    if state == "detached":
        raise Problem("SHARE_DETACHED", "暂时没有数据")

    visitor_id, visitor_cookie = _issue_visitor_id(request, addr)
    visitor_hash = crypto.keyed_digest("share_visitor", visitor_id)

    password_hash: str | None = row["password_hash"]
    if password_hash is not None:
        # 先查是否已被锁定，锁定期间直接返回 429，不重复消耗密码校验算力
        v_rows = rows(_VISITOR_CHECK_SQL, [share_id, visitor_hash])
        if v_rows:
            locked_until = v_rows[0]["locked_until"]
            db_now = v_rows[0]["db_now"]
            if locked_until is not None and locked_until > db_now:
                wait = max(1, int((locked_until - db_now).total_seconds()))
                return SessionOutcome(
                    visitor_cookie_value=visitor_cookie,
                    problem=Problem(
                        "SHARE_LOCKED",
                        "密码连续输错次数过多，请稍后再试",
                        retry_after=wait,
                    ),
                )

        if password is None or password == "":
            # 不带看板名称，防止未输入密码前泄露标题
            return SessionOutcome(
                visitor_cookie_value=visitor_cookie,
                problem=Problem("SHARE_PASSWORD_REQUIRED", "请输入访问密码"),
            )

        if not passwords.verify_password(password, password_hash):
            max_failures = limits.SHARE_PASSWORD_MAX_FAILURES
            lock_s = limits.SHARE_LOCK_S
            fail_row = rows(
                _VISITOR_FAIL_SQL,
                [share_id, visitor_hash, max_failures, lock_s, max_failures, lock_s],
            )[0]
            locked_until = fail_row["locked_until"]
            db_now = fail_row["db_now"]
            if locked_until is not None and locked_until > db_now:
                wait = max(1, int((locked_until - db_now).total_seconds()))
                log.info("share_visitor_locked", extra={"share_id": str(share_id)})
                return SessionOutcome(
                    visitor_cookie_value=visitor_cookie,
                    problem=Problem(
                        "SHARE_LOCKED",
                        "密码连续输错 5 次，已暂停尝试 15 分钟",
                        retry_after=wait,
                    ),
                )
            remaining = max(0, max_failures - int(fail_row["failed_attempts"]))
            return SessionOutcome(
                visitor_cookie_value=visitor_cookie,
                problem=Problem(
                    "SHARE_PASSWORD_WRONG",
                    "访问密码不正确",
                    details={"remaining_attempts": remaining},
                ),
            )

        execute(_VISITOR_RESET_SQL, [share_id, visitor_hash])

    expires_at: datetime | None = row["expires_at"]
    db_now: datetime = row["db_now"]
    max_age = SESSION_COOKIE_MAX_AGE
    if expires_at is not None:
        max_age = max(1, min(max_age, int((expires_at - db_now).total_seconds())))

    share_ref = encode_id("share", share_id)
    token = _seal_session_cookie(share_id, int(row["scope_revision"]), visitor_id)
    log.info("share_session_created", extra={"share_id": str(share_id)})
    return SessionOutcome(
        visitor_cookie_value=visitor_cookie,
        session_cookie_value=token,
        session_cookie_path=f"/api/v1/share/{share_ref}",
        session_cookie_max_age=max_age,
    )


def _build_share_context(share: ShareLink, *, cookie_revision: int) -> AccessContext:
    """根据数据库里的 ``share_link`` 与访客 Cookie 修订号构建 ``AccessContext``。"""
    row_scope = tuple(
        RowScope(field_id=decode_id("field", item["field"]), values=tuple(item["in"]))
        for item in (share.row_scope or [])
    )
    return AccessContext(
        actor="share",
        process="web",
        share=ShareScope(
            share_id=share.id,
            scope_revision=cookie_revision,
            row_scope=row_scope,
            allow_detail=bool(share.allow_detail),
        ),
        board_id=share.board_id,
        version_id=share.version_id,
        request_id=request_id.get(),
    )


def _load_verified_share(
    request: HttpRequest, share_id: UUID
) -> tuple[ShareLink, Board, BoardVersion, DataSource, AccessContext]:
    """校验访客会话 Cookie 并实时复核分享状态，返回关联对象与访问上下文。"""
    cookie_revision, _ = _unseal_session_cookie(request, share_id)
    share = ShareLink.objects.filter(id=share_id).first()
    if share is None:
        raise Problem("SHARE_ENDED", "链接已失效，请联系分享人重新分享")
    ctx = _build_share_context(share, cookie_revision=cookie_revision)
    access.verify(ctx)
    board = Board.objects.get(id=share.board_id)
    version = BoardVersion.objects.get(id=share.version_id)
    source = DataSource.objects.get(id=version.source_id)
    return share, board, version, source, ctx


def get_share_page(request: HttpRequest, share_id: UUID) -> dict[str, Any]:
    """返回访客只读页面定义、锁定主题与简明口径说明，严禁返回计划全文或物理表名。"""
    share, board, version, source, _ = _load_verified_share(request, share_id)
    analysis = Analysis.model_validate(version.analysis)

    calibers = [
        {
            "term": caliber.term,
            "statement": caliber.statement,
            "plan_ids": [
                plan.id
                for plan in analysis.plans
                if any(pc.caliber_id == caliber.id for pc in plan.calibers)
            ],
        }
        for caliber in analysis.calibers
    ]

    data_info: dict[str, Any] | None = None
    if source.kind in _FILE_SOURCE_KINDS:
        binding = VersionDataBinding.objects.filter(version_id=version.id).first()
        if binding is None or binding.state == "detached" or binding.file_version_id is None:
            raise Problem("SHARE_DETACHED", "暂时没有数据")
        file_ver = SourceFileVersion.objects.get(id=binding.file_version_id)
        data_info = {
            "file_version_no": file_ver.version_no,
            "uploaded_at": file_ver.created_at,
            "binding_no": binding.binding_no,
        }

    return {
        "title": board.title,
        "version_no": version.version_no,
        "theme": {"accent": share.theme_accent, "mode": share.theme_mode},
        "row_scope": sharing_service.resolve_row_scope_views(
            version.source_id, share.row_scope or [], show_names=True
        ),
        "allow_detail": bool(share.allow_detail),
        "page": version.page,
        "interaction": version.interaction,
        "calibers": calibers,
        "data": data_info,
    }


def prepare_plan_query(
    request: HttpRequest,
    share_id: UUID,
    plan_id: str,
    *,
    purpose: Purpose,
    params: dict[str, Any] | None = None,
    page_size: int | None = None,
    cursor: str | None = None,
    binding_no: int | None = None,
    check_detail: bool = True,
) -> PreparedShareQuery:
    """校验访客会话、计划归属、明细权和文件绑定号，构造供 ``query.service`` 执行的请求。"""
    share, _, version, source, ctx = _load_verified_share(request, share_id)
    analysis = Analysis.model_validate(version.analysis)
    plan = analysis.plan(plan_id)
    if plan is None:
        raise Problem("NOT_FOUND", "没有找到这份查询计划")
    if check_detail and plan.mode == "detail" and not share.allow_detail:
        raise Problem("ACCESS_REVOKED", "该分享未开放查看明细")

    file_version_no: int | None = None
    if source.kind in _FILE_SOURCE_KINDS:
        binding = VersionDataBinding.objects.filter(version_id=version.id).first()
        if binding is None or binding.state == "detached" or binding.file_version_id is None:
            raise Problem("SHARE_DETACHED", "暂时没有数据")
        if binding_no is not None and binding_no != binding.binding_no:
            raise Problem("DATA_VERSION_CHANGED")
        file_version_no = (
            SourceFileVersion.objects.filter(id=binding.file_version_id)
            .values_list("version_no", flat=True)
            .get()
        )
        target = Target(
            source_id=version.source_id,
            structure_id=binding.structure_id or version.structure_id,
            file_version_id=binding.file_version_id,
        )
    else:
        target = Target(
            source_id=version.source_id,
            structure_id=source.current_structure_id or version.structure_id,
            file_version_id=None,
        )

    serialized_params = {
        k: v.to_json() if hasattr(v, "to_json") else v for k, v in (params or {}).items()
    }
    run_request = RunRequest(
        analysis=analysis,
        plan_id=plan_id,
        target=target,
        purpose=purpose,
        params=serialized_params,
        page_size=page_size,
        cursor=cursor,
    )
    return PreparedShareQuery(
        run_request=run_request,
        ctx=ctx,
        source=source,
        file_version_no=file_version_no,
    )


def sanitize_guest_problem(exc: Problem) -> Problem:
    """移除仅供看板所有者查看的核对差异，避免通过错误详情泄露给访客。"""
    if "diff" not in exc.details:
        return exc
    cleaned = {k: v for k, v in exc.details.items() if k != "diff"}
    return Problem(
        exc.code,
        exc.detail,
        details=cleaned,
        retry_after=exc.retry_after,
        title=exc.title,
    )
