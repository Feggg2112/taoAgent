"""账号、登录会话与角色。账号决定“能不能登录”，来源授权由 catalog 管理，两者分开。"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from django.db import IntegrityError
from django.http import HttpRequest
from django.middleware.csrf import get_token, rotate_token

from tao.accounts import rules
from tao.accounts.models import UserAccount
from tao.audit import service as audit
from tao.common import limits, ratelimit
from tao.common.access import AccessContext
from tao.common.db import atomic, lock
from tao.common.errors import Problem
from tao.common.passwords import hash_password, verify_password, waste_time

_SESSION_USER = "user_id"
_SESSION_EPOCH = "session_epoch"


@dataclass(frozen=True, slots=True)
class CurrentUser:
    """当前登录用户。"""

    id: UUID
    login_name: str
    display_name: str
    role: Literal["admin", "member"]
    session_epoch: int

    @property
    def is_admin(self) -> bool:
        """是否平台管理员。管理员身份不能绕过业务授权。"""
        return self.role == "admin"


def _as_current(account: UserAccount) -> CurrentUser:
    return CurrentUser(
        id=account.id,
        login_name=account.login_name,
        display_name=account.display_name,
        role=account.role,
        session_epoch=account.session_epoch,
    )


def current_user(request: HttpRequest) -> CurrentUser | None:
    """读取登录会话。账号停用或 ``session_epoch`` 变化后，旧会话立即失效。

    每次都读库，不在请求里缓存：事件流会在同一个请求里反复调用它来判断是否该断开。
    """
    try:
        user_id = UUID(request.session.get(_SESSION_USER) or "")
    except ValueError:
        return None
    account = UserAccount.objects.filter(id=user_id, is_active=True).first()
    if account is None or account.session_epoch != request.session.get(_SESSION_EPOCH):
        return None
    return _as_current(account)


def csrf_token(request: HttpRequest) -> str:
    """当前的 CSRF 令牌。Cookie 设为 ``HttpOnly``，前端只能从响应里取，未登录时也要能取到。"""
    return get_token(request)


def _start_session(request: HttpRequest, account: UserAccount) -> CurrentUser:
    """换一个全新的会话，不沿用登录前的编号和内容，CSRF 令牌一并更换。

    记下的是核对密码那一刻的 ``session_epoch``。核对之后账号被停用或改密，这个会话随即无效。
    """
    request.session.flush()
    request.session[_SESSION_USER] = str(account.id)
    request.session[_SESSION_EPOCH] = account.session_epoch
    rotate_token(request)
    return _as_current(account)


def _too_many(hit: ratelimit.Hit, what: str) -> Problem:
    wait = hit.retry_after(datetime.now(UTC))
    minutes = -(-wait // 60)
    return Problem("RATE_LIMITED", f"{what}，请 {minutes} 分钟后再试", retry_after=wait)


def insert_account(
    *,
    login_name: str,
    display_name: str,
    password_hash: str,
    role: Literal["admin", "member"],
    registered_via: Literal["self", "admin"],
) -> UserAccount:
    """写入账号，在调用方的事务里执行。重名由唯一约束判断，同时提交也只有一个成功。"""
    try:
        with atomic():
            return UserAccount.objects.create(
                login_name=login_name,
                display_name=display_name,
                password_hash=password_hash,
                role=role,
                registered_via=registered_via,
            )
    except IntegrityError as exc:
        diag = getattr(exc.__cause__, "diag", None)
        if diag is None or diag.constraint_name != "user_account_uq1":
            raise
        raise Problem("STATE_CONFLICT", "这个账号名已被使用，请换一个") from None


def register(
    request: HttpRequest, *, login_name: str, password: str, display_name: str, addr: str
) -> CurrentUser:
    """自行注册并直接登录。身份固定为业务人员，没有任何平台数据源。

    次数先提交再校验，所以账号名已被占用、格式不对的尝试也计入每小时的上限。

    Args:
        addr: 代理写入的网络地址。
    """
    hit = ratelimit.hit("register", addr, 3600)
    if hit.hits > limits.REGISTER_MAX_PER_HOUR:
        raise _too_many(hit, "这个网络地址注册过于频繁")
    login_name = rules.check_login_name(login_name)
    display_name = rules.check_display_name(display_name)
    rules.check_password(password)
    digest = hash_password(password)
    with atomic():
        account = insert_account(
            login_name=login_name,
            display_name=display_name,
            password_hash=digest,
            role="member",
            registered_via="self",
        )
        audit.record(
            "account.register",
            target_kind="user",
            target_id=account.id,
            actor_id=account.id,
            detail={"name": display_name, "login_name": login_name},
        )
    return _start_session(request, account)


def login(request: HttpRequest, *, login_name: str, password: str, addr: str) -> CurrentUser:
    """核对密码并建立会话。

    先计数再核对：每个请求拿到的次数都不同，同时提交再多也只有前几次会核对密码。
    只按账号名计数会让任何人都能把别人锁在外面，所以同时按网络地址区分。

    Raises:
        Problem: ``RATE_LIMITED`` 次数过多；``LOGIN_FAILED`` 账号名或密码不对，不说明是哪一个；
            ``ACCOUNT_DISABLED`` 密码正确但账号已停用。
    """
    subject = f"{login_name.lower()}|{addr}"
    hit = ratelimit.hit("login", subject, limits.LOGIN_WINDOW_S)
    if hit.hits > limits.LOGIN_MAX_FAILURES:
        raise _too_many(hit, "输错次数过多")
    name = rules.try_login_name(login_name)
    account = UserAccount.objects.filter(login_name=name).first() if name else None
    if account is None:
        waste_time(password)
        raise Problem("LOGIN_FAILED")
    if not verify_password(password, account.password_hash):
        raise Problem("LOGIN_FAILED")
    if not account.is_active:
        raise Problem(
            "ACCOUNT_DISABLED", "账号已停用，请联系管理员。已经分享出去的有效链接不受影响"
        )
    ratelimit.clear("login", subject)
    return _start_session(request, account)


def logout(request: HttpRequest) -> None:
    """退出。删除服务端会话，重复退出同样成功。"""
    request.session.flush()


def assert_active(user_id: UUID) -> UserAccount:
    """对账号加共享锁并确认仍启用。以本人名义写入的事务，第一步都要调用它。

    资产交接会独占账号行，所以不会在交接的同时又给原账号留下新的看板、文件或分享。
    """
    account = lock(UserAccount, user_id, share=True)
    if not account.is_active:
        raise Problem("ACCOUNT_DISABLED", "账号已停用，不能继续操作")
    return account


def check_identity(ctx: AccessContext) -> None:
    """取数前的身份检查，登记给 ``common.access``。

    登录用户要核对会话是否仍有效。助手代表会话当前所有者，任务可能跨过一次改密，只要求账号启用。
    """
    account = UserAccount.objects.filter(id=ctx.user_id).first() if ctx.user_id else None
    if ctx.actor == "agent":
        if account is None or not account.is_active:
            raise Problem("ACCOUNT_DISABLED", "账号已停用，不能继续操作")
        return
    if account is None or not account.is_active or account.session_epoch != ctx.session_epoch:
        raise Problem("UNAUTHENTICATED")
