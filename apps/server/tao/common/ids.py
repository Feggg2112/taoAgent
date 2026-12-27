"""编号的生成与对外写法。

库里一律是 uuid。接口和 JSON 里写成“类型前缀 + 26 位编码”，两者只在这里互转，不另存一列。
"""

import os
import secrets
import time
from uuid import UUID

from tao.common.errors import Problem

# Crockford Base32：去掉容易看混的 I、L、O、U
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_VALUE = {c: i for i, c in enumerate(_ALPHABET)}

#: 库中对象的前缀。计划、组件等只在 JSON 里出现的编号见 LOCAL_PREFIXES
PREFIXES = {
    "user": "us", "source": "src", "structure": "st", "file_version": "fv",
    "table": "tb", "field": "fd", "relation": "rl", "business_key": "bk",
    "board": "bd", "version": "vr", "conversation": "cv", "message": "mg",
    "task": "tk", "question": "qs", "clarification": "cl", "confirmation": "cc",
    "admin_request": "rq", "share": "sh", "execution": "ex", "handover": "ho",
    "provider": "mp", "model": "md",
}  # fmt: skip

#: 三类定义内部的编号前缀，在一个看板内唯一
LOCAL_PREFIXES = frozenset("pl pa ou cb in cn ru lk ms rw ft dm mt co pg pn wg va ir op".split())


def new_uuid() -> UUID:
    """生成按时间递增的 uuid v7，与数据库的 uuidv7() 同一格式。

    首发、分享等操作要在写库之前就知道编号，所以由应用生成。
    """
    ms = time.time_ns() // 1_000_000
    tail = int.from_bytes(os.urandom(10), "big")
    value = (ms & 0xFFFFFFFFFFFF) << 80
    value |= 0x7 << 76
    value |= ((tail >> 62) & 0xFFF) << 64
    value |= 0b10 << 62
    value |= tail & 0x3FFFFFFFFFFFFFFF
    return UUID(int=value)


def encode_id(kind: str, value: UUID) -> str:
    """把 uuid 写成对外编号，例如 ``bd_01J…``。"""
    n, out = value.int, []
    for _ in range(26):
        out.append(_ALPHABET[n & 31])
        n >>= 5
    return f"{PREFIXES[kind]}_{''.join(reversed(out))}"


def try_decode_id(kind: str, text: str) -> UUID | None:
    """解析对外编号，格式或前缀不对时返回 ``None``。"""
    prefix, _, body = (text or "").partition("_")
    if prefix != PREFIXES[kind] or len(body) != 26:
        return None
    n = 0
    for ch in body.upper():
        if ch not in _VALUE:
            return None
        n = (n << 5) | _VALUE[ch]
    return UUID(int=n) if n < (1 << 128) else None


def decode_id(kind: str, text: str) -> UUID:
    """解析路径或正文里的编号。

    写错的编号与不存在的对象返回同样的 404，不透露区别。
    """
    value = try_decode_id(kind, text)
    if value is None:
        raise Problem("NOT_FOUND")
    return value


def new_local_id(prefix: str) -> str:
    """生成三类定义内部的编号，例如 ``wg_7K2M9QX4T1``。"""
    if prefix not in LOCAL_PREFIXES:
        raise ValueError(f"未登记的内部编号前缀：{prefix}")
    return f"{prefix}_{''.join(secrets.choice(_ALPHABET) for _ in range(10))}"
