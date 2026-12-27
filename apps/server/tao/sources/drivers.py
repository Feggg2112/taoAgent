"""四种数据库的连接参数与驱动异常。

只在 ``sources`` 内部使用：``engines`` 用它取数，``probe`` 用它测试连接。驱动异常的原文会带出语句、
账号和主机，所以在这里归类成固定代码，原文不向外传，也不写日志。
"""

import math
import re
import ssl
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.pool import NullPool

from tao.common import limits
from tao.common.crypto import Sealed, seal, unseal
from tao.common.errors import Problem
from tao.sources.models import SourceConnection

DB_KINDS = ("mysql", "postgresql", "sqlserver", "doris")
FILE_KINDS = ("excel", "csv")

#: 网络不通时最多等多久。连接测试总共只有 10 秒，要给后面的权限检查留时间
CONNECT_TIMEOUT_S = 5
_DRIVERS = {
    "mysql": "mysql+pymysql",
    "postgresql": "postgresql+psycopg",
    "sqlserver": "mssql+mssqlpython",
    "doris": "mysql+pymysql",
}
#: SQL_ATTR_LOGIN_TIMEOUT。驱动没有对应的命名参数，缺省要等 15 秒
_MSSQL_LOGIN_TIMEOUT = 103

CheckCode = Literal[
    "UNREACHABLE",
    "TIMEOUT",
    "TLS_FAILED",
    "AUTH_FAILED",
    "DATABASE_NOT_FOUND",
    "NOT_READ_ONLY",
    "PRIVILEGE_UNKNOWN",
]


@dataclass(frozen=True, slots=True)
class Target:
    """一个数据库连接的完整参数。``password`` 不进入 ``repr``，避免随异常或断言信息带出去。"""

    kind: str
    host: str
    port: int
    database: str
    username: str
    password: str = field(repr=False)
    tls_mode: str = "verify_full"
    schemas: tuple[str, ...] = ()


@lru_cache(maxsize=1)
def _ca_file() -> str:
    """系统信任的证书。私有 CA 由部署时加入系统证书，平台不接收上传的证书。"""
    paths = ssl.get_default_verify_paths()
    for path in (paths.cafile, paths.openssl_cafile, "/etc/ssl/certs/ca-certificates.crt"):
        if path and Path(path).is_file():
            return path
    raise RuntimeError("镜像里没有系统证书，无法校验数据库证书")


def _secret_aad(source_id: UUID) -> bytes:
    """连接密码密文的附加校验数据，与来源编号绑定，换到其他来源会解密失败。"""
    return f"source_connection:{source_id}".encode()


def seal_password(source_id: UUID, password: str) -> Sealed:
    """用主密钥加密数据库连接密码。"""
    return seal(password.encode("utf-8"), aad=_secret_aad(source_id))


def unseal_password(conn: SourceConnection) -> str:
    """解密已保存的连接密码，失败时返回统一错误且不泄露密文细节。"""
    try:
        return unseal(
            bytes(conn.secret_ciphertext),
            bytes(conn.secret_nonce),
            conn.key_version,
            aad=_secret_aad(conn.source_id),
        ).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        raise Problem("SOURCE_UNAVAILABLE", "数据源连接凭据无法解密，请重新保存连接参数") from None


def target_from_connection(kind: str, conn: SourceConnection) -> Target:
    """由已保存的连接记录构造目标参数，用于测试连接、读取结构和打开只读会话。"""
    return Target(
        kind=kind,
        host=conn.host,
        port=conn.port,
        database=conn.database_name,
        username=conn.username,
        password=unseal_password(conn),
        tls_mode=conn.tls_mode,
        schemas=tuple(conn.schema_names or ()),
    )


def _connect_args(
    target: Target,
    *,
    connect_timeout_s: int = CONNECT_TIMEOUT_S,
    read_timeout_s: int | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """返回驱动参数和写进连接地址的参数。

    ``require`` 只加密、不校验证书；服务器不支持加密时三种驱动都会拒绝，不会悄悄改用明文。
    """
    connect_s = max(1, int(connect_timeout_s))
    if target.kind == "postgresql":
        args: dict[str, Any] = {
            "connect_timeout": connect_s,
            "application_name": "tao-agent",
            # 中间可能隔着连接池代理，不使用服务端预备语句
            "prepare_threshold": None,
            # 网络中断时几十秒内能发现，不会一直占着并发名额
            "keepalives_idle": 15,
            "keepalives_interval": 5,
            "keepalives_count": 3,
            "sslmode": {"disable": "disable", "require": "require"}.get(
                target.tls_mode, "verify-full"
            ),
        }
        if target.tls_mode == "verify_full":
            args["sslrootcert"] = _ca_file()
        return args, {}
    if target.kind == "sqlserver":
        return {"attrs_before": {_MSSQL_LOGIN_TIMEOUT: connect_s}}, {
            "Encrypt": "no" if target.tls_mode == "disable" else "yes",
            "TrustServerCertificate": "no" if target.tls_mode == "verify_full" else "yes",
        }
    # 服务端超时和强制取消都失灵时的最后一道，要比最长的单次执行更长
    default_read_s = limits.AUTHORING_TIMEOUT_MS // 1000 + 15
    args = {
        "charset": "utf8mb4",
        "connect_timeout": connect_s,
        "read_timeout": max(1, int(read_timeout_s))
        if read_timeout_s is not None
        else default_read_s,
        "write_timeout": min(15, max(1, int(read_timeout_s))) if read_timeout_s is not None else 15,
    }
    if target.tls_mode == "disable":
        args["ssl_disabled"] = True
    elif target.tls_mode == "require":
        args["ssl"] = {"check_hostname": False}
    else:
        args |= {"ssl_ca": _ca_file(), "ssl_verify_cert": True, "ssl_verify_identity": True}
    return args, {}


def make_engine(
    target: Target,
    *,
    pooled: bool,
    connect_timeout_s: int = CONNECT_TIMEOUT_S,
    read_timeout_s: int | None = None,
) -> sa.Engine:
    """建立引擎，不立即连接。

    ``pooled`` 时来源的并发由 ``query`` 的名额控制，池子只负责复用，所以上限放宽到最大并发数以上，
    留给取消语句使用的连接也从这里取。
    """
    args, query = _connect_args(
        target, connect_timeout_s=connect_timeout_s, read_timeout_s=read_timeout_s
    )
    url = sa.URL.create(
        _DRIVERS[target.kind],
        target.username,
        target.password,
        target.host,
        target.port,
        target.database,
        query=query,
    )
    pool: dict[str, Any] = (
        {
            "pool_size": 4,
            "max_overflow": 200,
            "pool_timeout": 10,
            "pool_recycle": 280,
            "pool_pre_ping": True,
            "pool_use_lifo": True,
        }
        if pooled
        else {"poolclass": NullPool}
    )
    return sa.create_engine(url, connect_args=args, hide_parameters=True, **pool)


def seconds(timeout_ms: int) -> int:
    """只支持整秒的数据库向上取整，最少 1 秒。0 在两种驱动里都表示不限时，不能出现。"""
    return max(1, math.ceil(timeout_ms / 1000))


# ---------------------------------------------------------------- 异常归类
def original(exc: BaseException) -> BaseException:
    """取出 SQLAlchemy 包着的驱动异常。"""
    return getattr(exc, "orig", None) or exc


def _errno(exc: BaseException) -> int | None:
    first = exc.args[0] if exc.args else None
    return first if isinstance(first, int) else None


def error_code(exc: BaseException) -> str | None:
    """驱动给出的错误编号，可以写日志：只有编号，没有语句和数值。"""
    raw = original(exc)
    state = getattr(raw, "sqlstate", None)
    number = _errno(raw)
    return str(number) if number is not None else (str(state) if state else None)


def query_failure(kind: str, exc: BaseException) -> Literal["timeout", "structure", "other"]:
    """执行语句时的异常属于哪一类。``structure`` 指引用的表或列已经不在了。"""
    raw = original(exc)
    state, number, text = getattr(raw, "sqlstate", None), _errno(raw), str(raw).lower()
    if kind == "postgresql":
        if (
            state == "57014"
            or isinstance(raw, TimeoutError)
            or "timeout" in text
            or "timed out" in text
        ):
            return "timeout"
        return "structure" if state in ("42P01", "42703", "3F000") else "other"
    if kind == "sqlserver":
        if (
            state in ("HYT00", "HYT01")
            or isinstance(raw, TimeoutError)
            or "timeout" in text
            or "timed out" in text
            or "operation canceled" in text
        ):
            return "timeout"
        return "structure" if state in ("42S02", "42S22") else "other"
    if kind == "mysql":
        if (
            number in (3024, 1317, 1969)
            or isinstance(raw, TimeoutError)
            or "timed out" in text
            or "max_execution_time" in text
        ):
            return "timeout"
        return "structure" if number in (1054, 1146) else "other"
    # Doris 的错误大多共用编号 1105，只能看文字。文字只用来归类，不向外传
    if (
        number == 1317
        or isinstance(raw, TimeoutError)
        or "timeout" in text
        or "timed out" in text
        or "cancelled" in text
        or "canceled" in text
    ):
        return "timeout"
    if number in (1054, 1051, 1146) or "unknown column" in text or "does not exist" in text:
        return "structure"
    return "other"


def is_snapshot_refused(kind: str, exc: BaseException) -> bool:
    """SQL Server 关闭了快照隔离。测试连接之后被改动时会出现。"""
    return kind == "sqlserver" and "snapshot isolation" in str(original(exc)).lower()


_AUTH = re.compile(
    r"password authentication failed|no password supplied|pg_hba\.conf|login failed"
    r"|role \"[^\"]*\" does not exist|authentication (?:method|failed)|is not permitted to log in"
)
_DATABASE = re.compile(r"database \"[^\"]*\" does not exist|cannot open database|unknown database")
_TLS = re.compile(r"\bssl\b|\btls\b|certificate|openssl|\[ssl")


def connect_failure(kind: str, exc: BaseException) -> CheckCode:
    """连接时的异常属于哪一类。

    同一个主机名可能解析出几个地址，驱动会把每次尝试拼成一段文字，所以先认凭据、库名和证书，
    最后才算作地址不通。
    """
    raw = original(exc)
    state, number, text = getattr(raw, "sqlstate", None), _errno(raw), str(raw).lower()
    if kind in ("mysql", "doris"):
        if number in (1044, 1049):
            return "DATABASE_NOT_FOUND"
        if number in (1045, 1130, 1251, 1698, 1820, 1862, 2059, 3118):
            return "AUTH_FAILED"
        if number in (2026, 3159) or _TLS.search(text):
            return "TLS_FAILED"
    else:
        if state == "3D000" or _DATABASE.search(text):
            return "DATABASE_NOT_FOUND"
        if state in ("28000", "28P01") or _AUTH.search(text):
            return "AUTH_FAILED"
        if _TLS.search(text):
            return "TLS_FAILED"
    if state in ("HYT00", "HYT01") or "timeout" in text or "timed out" in text:
        return "TIMEOUT"
    return "UNREACHABLE"
