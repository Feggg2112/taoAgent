"""启动时的登记。"""

from tao.accounts.service import check_identity
from tao.common import access


def register() -> None:
    """登记取数前的身份检查。"""
    access.register("identity", check_identity)
