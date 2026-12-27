"""跨模块的同事务动作。

导入方向不允许下层调用上层，例如 ``catalog`` 不能导入 ``sharing``。做法是在这里声明事件，
进程启动时由各模块登记处理函数，触发后在**同一个数据库事务**里同步执行：
任何一个处理失败就整体回滚，少登记一个则进程拒绝启动。
"""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from django.db import transaction


@dataclass(frozen=True, slots=True)
class SourceAccessRevoked:
    """收回来源授权。``catalog`` 触发，``sharing`` 把这些用户名下看板的相关分享写成永久失效。"""

    source_id: UUID
    user_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class BoardArchived:
    """归档看板。``boards`` 触发，``sharing`` 使分享失效，``conversations`` 取消进行中的任务。"""

    board_id: UUID


@dataclass(frozen=True, slots=True)
class CatalogDecided:
    """关系或业务标识有了结论。``conversations`` 更新待办并唤醒等待的任务。

    ``object_kind`` 为 ``relation`` 或 ``business_key``，``decision`` 为
    ``confirmed``、``deferred`` 或 ``rejected``。关系给出两端的表，业务标识给出所在的表。
    """

    source_id: UUID
    object_kind: str
    object_id: UUID
    decision: str
    table_ids: tuple[UUID, ...]
    decided_by: UUID | None


@dataclass(frozen=True, slots=True)
class SourceDataChanged:
    """启用新文件、发布新结构或调整开放范围。``conversations`` 唤醒等数据的任务。"""

    source_id: UUID
    reason: str


Handler = Callable[[object], None]

#: 每种事件必须有哪些模块处理。启动时逐项核对
REQUIRED: dict[type, frozenset[str]] = {
    SourceAccessRevoked: frozenset({"sharing"}),
    BoardArchived: frozenset({"sharing", "conversations"}),
    CatalogDecided: frozenset({"conversations"}),
    SourceDataChanged: frozenset({"conversations"}),
}

_handlers: dict[type, dict[str, Handler]] = {kind: {} for kind in REQUIRED}


def register(kind: type, module: str, handler: Handler) -> None:
    """登记处理函数，在各模块 ``AppConfig.ready`` 里调用。重复登记以最后一次为准。"""
    if module not in REQUIRED[kind]:
        raise RuntimeError(f"{module} 不在 {kind.__name__} 的处理名单里，先更新 REQUIRED")
    _handlers[kind][module] = handler


def emit(event: object) -> None:
    """在当前事务里依次执行处理函数，按模块名排序，保证每次顺序相同。"""
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError(f"{type(event).__name__} 必须在事务里触发")
    handlers = _handlers[type(event)]
    for module in sorted(handlers):
        handlers[module](event)


def missing() -> list[str]:
    """列出还没有登记的处理，供启动检查使用。"""
    return [
        f"{kind.__name__} → {module}"
        for kind, modules in REQUIRED.items()
        for module in sorted(modules - _handlers[kind].keys())
    ]
