"""访问上下文，以及身份与页面两步检查的登记处。

``query`` 不相信调用方已经检查过，但它也不能导入 ``accounts``、``boards`` 和 ``sharing``。
因此由这三个模块在启动时登记检查函数，``query`` 在执行前、复核前和返回前调用
``verify``，得到“按谁的来源授权检查”。
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal
from uuid import UUID

Actor = Literal["user", "agent", "share", "system"]


@dataclass(frozen=True, slots=True)
class RowScope:
    """分享固定的数据范围：某个字段只能取这些值。"""

    field_id: UUID
    values: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ShareScope:
    """访客持有的分享范围，来自 ``share_link``，不来自浏览器。"""

    share_id: UUID
    scope_revision: int
    row_scope: tuple[RowScope, ...]
    allow_detail: bool


@dataclass(frozen=True, slots=True)
class AccessContext:
    """一次取数是谁发起、针对哪个页面。

    ``user`` 登录用户直接操作，``agent`` 助手代表会话当前所有者，``share`` 分享访客，
    ``system`` 换文件前的后台试算，按看板当前所有者检查。
    """

    actor: Actor
    process: Literal["web", "worker"]
    user_id: UUID | None = None
    session_epoch: int | None = None
    share: ShareScope | None = None
    board_id: UUID | None = None
    version_id: UUID | None = None
    task_id: UUID | None = None
    request_id: str | None = None

    def for_page(self, *, board_id: UUID, version_id: UUID | None = None) -> "AccessContext":
        """补上页面信息。草稿不填版本。"""
        return replace(self, board_id=board_id, version_id=version_id)


@dataclass(frozen=True, slots=True)
class Granted:
    """身份与页面检查的结果。``owner_id`` 是来源授权的检查对象，``detail`` 表示分享是否允许明细。"""

    owner_id: UUID
    allow_detail: bool = True


Check = Callable[[AccessContext], Granted | None]

#: identity 由 accounts 登记，board 由 boards 登记，share 由 sharing 登记
REQUIRED = frozenset({"identity", "board", "share"})
_checks: dict[str, Check] = {}


def register(name: str, check: Check) -> None:
    """登记检查函数。检查不通过时抛 ``Problem``，通过时返回 ``Granted``，身份检查返回 ``None``。"""
    if name not in REQUIRED:
        raise RuntimeError(f"未知的访问检查：{name}")
    _checks[name] = check


def verify(ctx: AccessContext) -> Granted:
    """按《权限与安全 · 每次取数的检查顺序》执行第 1、2 步，每次都读当前状态。"""
    if ctx.actor == "share":
        granted = _checks["share"](ctx)
    else:
        if ctx.actor in ("user", "agent"):
            _checks["identity"](ctx)
        granted = _checks["board"](ctx)
    if granted is None:
        raise RuntimeError("页面检查必须返回授权对象")
    return granted


def missing() -> list[str]:
    """列出还没有登记的检查，供启动检查使用。"""
    return sorted(REQUIRED - _checks.keys())
