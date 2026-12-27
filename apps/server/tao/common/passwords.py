"""密码摘要与强度检查，登录密码和分享密码共用。只存 argon2id 摘要，谁都不能再次查看。"""

from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from tao.common.errors import Problem

_hasher = PasswordHasher()

#: 常见弱密码，按小写比较。只拦最常见的，主要靠长度和字符种类
_WEAK = frozenset(
    "password password1 passw0rd p@ssw0rd 12345678 123456789 1234567890 11111111 00000000 88888888"
    " qwertyui qwerty123 qwer1234 1qaz2wsx abc12345 abcd1234 a1234567 a12345678 aa123456 admin123"
    " admin1234 administrator iloveyou letmein1 welcome1 woaini1314 zxcvbnm1 test1234 changeme".split()
)


def hash_password(raw: str) -> str:
    """生成摘要。"""
    return _hasher.hash(raw)


def verify_password(raw: str, digest: str) -> bool:
    """核对密码。摘要格式异常按不匹配处理。"""
    try:
        return _hasher.verify(digest, raw)
    except (VerificationError, InvalidHashError):
        return False


@lru_cache(maxsize=1)
def _dummy_digest() -> str:
    return _hasher.hash("tao-timing-equalizer")


def waste_time(raw: str) -> None:
    """账号不存在时也做一次同样耗时的核对，避免从响应快慢看出账号是否存在。"""
    verify_password(raw, _dummy_digest())


def check_strength(raw: str, *, field: str, need_letter_and_digit: bool) -> None:
    """检查强度，不合格抛 422。

    Args:
        raw: 用户输入的密码。
        field: 出错位置，写进 ``details.errors``。
        need_letter_and_digit: 登录密码为真；分享密码只要求长度并拒绝弱密码。
    """
    reason = None
    if len(raw) < 8:
        reason = "密码至少 8 位"
    elif len(raw) > 128:
        reason = "密码最多 128 位"
    elif raw.lower() in _WEAK or len(set(raw)) < 3:
        reason = "密码过于常见，请换一个"
    elif need_letter_and_digit and not (
        any(c.isalpha() for c in raw) and any(c.isdigit() for c in raw)
    ):
        reason = "密码要同时包含字母和数字"
    if reason:
        raise Problem(
            "VALIDATION_FAILED", reason, details={"errors": [{"field": field, "message": reason}]}
        )
