"""进程启动时的登记与核对。

各模块在自己的 ``hooks.py`` 里登记事件处理和访问检查，这里统一调用一次，再确认没有遗漏。
迁移等管理命令只登记、不核对。
"""

from importlib import import_module
from importlib.util import find_spec

from tao.common import access, events

_MODULES = ("accounts", "boards", "sharing", "conversations", "catalog", "sources", "tasks")


def register_all() -> None:
    """依次执行各模块的登记。没有 ``hooks.py`` 的模块跳过。"""
    for name in _MODULES:
        if find_spec(f"tao.{name}.hooks"):
            import_module(f"tao.{name}.hooks").register()


def verify() -> None:
    """登记不全时拒绝启动，避免出现“授权已收回，分享却还有效”的中间状态。"""
    gaps = [f"事件 {x}" for x in events.missing()] + [f"检查 {x}" for x in access.missing()]
    if gaps:
        raise RuntimeError("以下登记缺失，进程不能启动：" + "；".join(gaps))
