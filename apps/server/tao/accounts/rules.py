"""账号名、姓名和密码的规则。注册、管理员添加、重置密码和部署命令共用同一套。"""

import re
import unicodedata

from tao.common.errors import Problem
from tao.common.passwords import check_strength

DISPLAY_NAME_MAX = 20

# 只认 ASCII：先检查再转小写，避免形似字母的字符转换后变成合法账号名
_LOGIN_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{2,19}")


def _invalid(field: str, message: str) -> Problem:
    return Problem(
        "VALIDATION_FAILED", message, details={"errors": [{"field": field, "message": message}]}
    )


def try_login_name(raw: str) -> str | None:
    """返回小写账号名，格式不符时返回 ``None``。登录时用它，不向对方说明格式问题。"""
    return raw.lower() if _LOGIN_NAME.fullmatch(raw) else None


def check_login_name(raw: str) -> str:
    """检查账号名并转成小写，不合格抛 422。"""
    name = try_login_name(raw)
    if name is None:
        raise _invalid("login_name", "账号名以字母开头，3 至 20 位字母、数字或下划线")
    return name


def check_display_name(raw: str) -> str:
    """检查姓名，去掉首尾空白。

    控制字符和零宽、换向字符会让管理员看到的名字与实际不符，一律拒绝。
    """
    name = raw.strip()
    if not name:
        raise _invalid("display_name", "请填写姓名")
    if len(name) > DISPLAY_NAME_MAX:
        raise _invalid("display_name", f"姓名最多 {DISPLAY_NAME_MAX} 个字")
    if any(unicodedata.category(ch).startswith("C") for ch in name):
        raise _invalid("display_name", "姓名里有不能使用的字符")
    return name


def check_password(raw: str) -> None:
    """登录密码的要求：至少 8 位，同时含字母和数字，不能是常见弱密码。"""
    check_strength(raw, field="password", need_letter_and_digit=True)
