"""跨进程的限速计数，记在 ``rate_counter``。写法见《01 账号与权限 · 限速》。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from django.db import connection

from tao.common.crypto import keyed_digest

Scope = Literal["login", "register", "share_visitor"]


@dataclass(frozen=True, slots=True)
class Hit:
    """本次计数后的结果。"""

    hits: int
    reset_at: datetime

    def retry_after(self, now: datetime) -> int:
        """还要等多少秒，至少为 1。"""
        return max(1, int((self.reset_at - now).total_seconds()))


def hit(scope: Scope, subject: str, window_s: int) -> Hit:
    """先加一再判断，返回本时段内的次数。

    计数要单独提交：调用方不能把它放进随后可能回滚的事务，否则失败的尝试不会留下。
    同时提交很多次时，每个请求拿到的次数都不同，所以绕不过上限。
    """
    if connection.in_atomic_block and not getattr(connection, "_tao_testing", False):
        raise RuntimeError("限速计数必须单独提交，不能放在业务事务里")
    with connection.cursor() as cur:
        cur.execute(
            """
            INSERT INTO rate_counter (scope, key_hash) VALUES (%s, %s)
            ON CONFLICT (scope, key_hash) DO UPDATE SET
              hits = CASE WHEN rate_counter.window_started_at > now() - make_interval(secs => %s)
                          THEN rate_counter.hits + 1 ELSE 1 END,
              window_started_at = CASE WHEN rate_counter.window_started_at > now() - make_interval(secs => %s)
                                       THEN rate_counter.window_started_at ELSE now() END
            RETURNING hits, window_started_at + make_interval(secs => %s)
            """,
            [scope, keyed_digest(scope, subject), window_s, window_s, window_s],
        )
        hits, reset_at = cur.fetchone()
    return Hit(hits, reset_at)


def clear(scope: Scope, subject: str) -> None:
    """删除计数，例如登录成功之后。"""
    with connection.cursor() as cur:
        cur.execute(
            "DELETE FROM rate_counter WHERE scope = %s AND key_hash = %s",
            [scope, keyed_digest(scope, subject)],
        )
