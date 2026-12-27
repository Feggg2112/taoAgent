"""加密游标。

游标里会带排序值和主键，所以加密后才交给浏览器；同时绑定用户与查询条件，
条件变化后继续使用旧游标返回 422。
"""

import base64
import json
from typing import Any

from tao.common.crypto import seal, unseal
from tao.common.errors import Problem


def _aad(bind: Any) -> bytes:
    return json.dumps(bind, ensure_ascii=False, sort_keys=True, default=str).encode()


def encode_cursor(position: Any, *, bind: Any) -> str:
    """把续读位置写成不透明的字符串。``bind`` 传用户、接口和筛选条件。"""
    box = seal(json.dumps(position, ensure_ascii=False, default=str).encode(), aad=_aad(bind))
    head = box.key_version.encode()
    raw = bytes([len(head)]) + head + box.nonce + box.ciphertext
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(text: str, *, bind: Any) -> Any:
    """还原续读位置。被改动、换了用户或换了条件时返回 422。"""
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        size = raw[0]
        version, rest = raw[1 : 1 + size].decode(), raw[1 + size :]
        return json.loads(unseal(rest[12:], rest[:12], version, aad=_aad(bind)))
    except (ValueError, IndexError, UnicodeDecodeError):
        raise Problem("VALIDATION_FAILED", "翻页位置已失效，请从第一页重新加载") from None
