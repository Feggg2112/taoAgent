"""任务处理函数的登记。``tasks`` 不关心任务内容，由 Worker 启动时把各类处理函数放进来。"""

from collections.abc import Callable
from typing import Literal, Protocol
from uuid import UUID

Kind = Literal["business_turn", "admin_turn", "file_parse", "introspect", "model_probe"]


class TaskRun(Protocol):
    """处理函数拿到的执行句柄。所有写入都带租约号，被接管或取消后写不进去。"""

    task_id: UUID
    kind: str
    lease_no: int
    attempt: int
    input: dict
    conversation_id: UUID | None
    source_id: UUID | None

    def check(self) -> None:
        """确认租约仍有效且没有被取消，否则抛 ``TaskStopped``。耗时步骤之间调用。"""

    def stage(self, name: str) -> None:
        """更新进度步骤，只用于显示。"""


Handler = Callable[[TaskRun], dict | None]
_handlers: dict[str, Handler] = {}


def register(kind: Kind, handler: Handler) -> None:
    """登记一类任务的处理函数。返回值写进 ``task.result``，只能是摘要，不能有数据行。"""
    _handlers[kind] = handler


def get(kind: str) -> Handler | None:
    """取处理函数，没有登记时返回 ``None``。"""
    return _handlers.get(kind)
