"""幂等登记。

记录与业务写入在同一个事务里：业务回滚，登记也随之消失，用同一个键可以重新执行。
并发时后到的请求在唯一键上等待，先到的提交后读到它的结果。
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django.db import connection

from tao.common.crypto import keyed_digest
from tao.common.errors import Problem


@dataclass(frozen=True, slots=True)
class Replay:
    """同一个键已经处理过，直接返回首次的结果。"""

    status_code: int
    response: dict[str, Any]


def secret_fingerprint(purpose: str, value: str | None) -> str | None:
    """把密码等敏感字段转成带主密钥的摘要再参与幂等比对。

    不能传 ``SecretStr``（会全部变成星号，换密码查不出来），也不能传明文（SHA-256 不加盐，
    会在数据库里留下可离线猜测的摘要）。
    """
    if value is None:
        return None
    return keyed_digest(f"idempotency.{purpose}", value).hex()


def request_hash(body: Any) -> str:
    """正文摘要。键的顺序和空白不影响结果。"""
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def claim(
    user_id: UUID,
    scope: str,
    key: str,
    body: Any,
    *,
    status_code: int = 201,
    response: dict | None = None,
) -> Replay | None:
    """登记一次提交。

    Args:
        user_id: 提交人。
        scope: 用途，如 ``first_send``、``save_version``。
        key: ``client_message_id`` 或请求头 ``Idempotency-Key``。
        body: 参与比对的正文。
        status_code: 首次成功时的状态码。
        response: 只含编号的响应。编号事先生成的可以直接传入，否则稍后用 ``complete`` 补上。

    Returns:
        首次提交返回 ``None``，继续执行；重复提交返回首次结果。

    Raises:
        Problem: 同一个键的内容不同，``IDEMPOTENCY_MISMATCH``。
    """
    if not connection.in_atomic_block:
        raise RuntimeError("幂等登记必须与业务写入在同一个事务里")
    digest = request_hash(body)
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO idempotency_record (user_id, scope, key, request_hash, status_code, response)"
            " VALUES (%s, %s, %s, %s, %s, %s::jsonb) ON CONFLICT DO NOTHING RETURNING key",
            [user_id, scope, key, digest, status_code, json.dumps(response or {})],
        )
        if cur.fetchone():
            return None
        cur.execute(
            "SELECT request_hash, status_code, response FROM idempotency_record"
            " WHERE user_id = %s AND scope = %s AND key = %s",
            [user_id, scope, key],
        )
        found = cur.fetchone()
    if found is None or found[0] != digest:
        raise Problem("IDEMPOTENCY_MISMATCH")
    stored = found[2]
    return Replay(found[1], stored if isinstance(stored, dict) else json.loads(stored))


def complete(user_id: UUID, scope: str, key: str, response: dict, status_code: int = 201) -> None:
    """补上首次结果。响应里只能有编号，不能有数据、链接或密码。"""
    with connection.cursor() as cur:
        cur.execute(
            "UPDATE idempotency_record SET response = %s::jsonb, status_code = %s"
            " WHERE user_id = %s AND scope = %s AND key = %s",
            [json.dumps(response), status_code, user_id, scope, key],
        )
