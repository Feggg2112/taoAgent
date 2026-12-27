"""数据库连接测试：版本、只读权限和一致读取能力检测。

总耗时上限 10 秒。只查询系统权限视图与函数判断账号是否只读，严禁尝试任何写入语句。
连接失败或账号可写时返回 ``ok=False`` 及归类后的原因代码，不暴露原始驱动报错、密码或主机。
"""

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from django.db.models.functions import Now

from tao.common import limits
from tao.common.db import atomic
from tao.common.errors import Problem
from tao.sources import drivers
from tao.sources.drivers import CheckCode, Target
from tao.sources.models import DataSource, SourceConnection

log = logging.getLogger("tao.sources")

ReadConsistency = Literal["transaction", "statement", "live", "unknown"]

#: 错误代码对应的用户可读说明，不含连接串、账号或语句
_CODE_DETAILS: dict[CheckCode, str] = {
    "UNREACHABLE": "无法连接到数据库服务器，请检查主机地址、端口和网络策略",
    "TIMEOUT": "连接或检测超时（超过 10 秒），请检查网络连通性与数据库负载",
    "TLS_FAILED": "加密连接或证书校验失败，请检查 TLS 模式与服务器证书配置",
    "AUTH_FAILED": "数据库账号或密码不正确，或没有登录权限",
    "DATABASE_NOT_FOUND": "目标数据库不存在或账号无权访问",
    "NOT_READ_ONLY": "该账号具有写入权限，平台仅允许接入只读账号",
    "PRIVILEGE_UNKNOWN": "无法确认该账号是否为只读账号，请检查账号权限设置",
}

#: MySQL 允许出现在只读账号里的权限白名单（大写）
_MYSQL_READONLY_PRIVS = frozenset({"USAGE", "SELECT", "SHOW VIEW", "SHOW DATABASES", "PROCESS"})
#: Doris 允许出现在只读账号里的权限白名单（小写）
_DORIS_READONLY_PRIVS = frozenset({"select_priv", "usage_priv", "show_view_priv"})

_MYSQL_GRANT_RE = re.compile(r"^\s*GRANT\s+(.+?)\s+ON\s+(.+?)\s+TO\s+", re.IGNORECASE)
_DORIS_PRIV_RE = re.compile(r"\b([A-Za-z_]+_priv)\b", re.IGNORECASE)
_LIVE_WARNING = "没有开启快照，将按查询时的最新数据计算，不保证同一时点"


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """连接测试结论，结构与接口 ``ConnectionTestResult`` 一一对应。"""

    ok: bool
    server_version: str | None
    read_only: bool | None
    consistency: ReadConsistency
    warnings: list[str] = field(default_factory=list)
    code: CheckCode | None = None
    detail: str | None = None


def _remaining_seconds(deadline: float) -> int:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("连接测试超过 10 秒上限")
    return max(1, int(remaining))


def _apply_probe_timeout(kind: str, conn: sa.Connection, timeout_s: int) -> None:
    """为连接测试中的系统目录查询设置剩余预算内的超时。"""
    secs = max(1, timeout_s)
    if kind == "postgresql":
        conn.exec_driver_sql(f"SET statement_timeout = {secs * 1000}")
    elif kind == "mysql":
        conn.exec_driver_sql(f"SET SESSION max_execution_time = {secs * 1000}")
    elif kind == "doris":
        conn.exec_driver_sql(f"SET query_timeout = {secs}")
    elif kind == "sqlserver":
        conn.connection.driver_connection.timeout = secs


def _query_version(kind: str, conn: sa.Connection) -> str | None:
    if kind == "postgresql":
        val = conn.exec_driver_sql("SHOW server_version").scalar()
        return str(val).split()[0] if val else None
    if kind == "mysql":
        val = conn.exec_driver_sql("SELECT VERSION()").scalar()
        return str(val) if val else None
    if kind == "sqlserver":
        val = conn.exec_driver_sql(
            "SELECT CAST(SERVERPROPERTY('ProductVersion') AS NVARCHAR(64))"
        ).scalar()
        return str(val) if val else None
    val = conn.exec_driver_sql("SELECT @@version_comment").scalar()
    if val:
        return str(val)
    fallback = conn.exec_driver_sql("SELECT VERSION()").scalar()
    return str(fallback) if fallback else None


def _parse_mysql_grants(lines: list[str]) -> bool | None:
    """解析 MySQL ``SHOW GRANTS`` 输出。返回 ``True`` 表示只读，``False`` 表示可写，``None`` 无法判定。"""
    if not lines:
        return None
    saw_grant = False
    for line in lines:
        text = line.strip()
        if not text:
            continue
        if re.search(r"\bWITH\s+GRANT\s+OPTION\b", text, re.IGNORECASE):
            return False
        matched = _MYSQL_GRANT_RE.match(text)
        if not matched:
            # MySQL 8 角色授权（GRANT `role` TO `user`）不展开时无法确认是否含写权限
            if re.match(r"^\s*GRANT\s+", text, re.IGNORECASE):
                return None
            continue
        saw_grant = True
        raw_privs = matched.group(1)
        # 去掉列级权限列表括号，例如 SELECT (a, b) → SELECT
        cleaned = re.sub(r"\([^)]*\)", "", raw_privs)
        for token in cleaned.split(","):
            priv = " ".join(token.strip().upper().split())
            if not priv:
                continue
            if priv not in _MYSQL_READONLY_PRIVS:
                return False
    return True if saw_grant else None


def _parse_doris_grants(columns: list[str], rows: list[tuple]) -> bool | None:
    """解析 Doris ``SHOW GRANTS`` 输出，兼容多列表格格式与单列文本格式。"""
    if not rows:
        return None
    priv_indices = [i for i, col in enumerate(columns) if col.lower().endswith("privs")]
    if priv_indices:
        saw_any = False
        for row in rows:
            for idx in priv_indices:
                cell = row[idx]
                if not cell:
                    continue
                for token in _DORIS_PRIV_RE.findall(str(cell)):
                    saw_any = True
                    if token.lower() not in _DORIS_READONLY_PRIVS:
                        return False
        return True if saw_any else None

    # 兜底：若驱动或模拟结果返回单列文本
    joined = " ; ".join(str(cell) for row in rows for cell in row if cell)
    tokens = _DORIS_PRIV_RE.findall(joined)
    if tokens:
        return all(t.lower() in _DORIS_READONLY_PRIVS for t in tokens)
    return _parse_mysql_grants([str(row[0]) for row in rows if row and row[0]])


def _check_pg_readonly(
    conn: sa.Connection, schemas: tuple[str, ...]
) -> tuple[bool | None, list[str]]:
    """通过 PostgreSQL 权限函数判定账号是否只读，绝不执行写入语句。"""
    warnings: list[str] = []
    if schemas:
        existing = {
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT nspname FROM pg_namespace "
                    "WHERE nspname = ANY(:schemas) AND has_schema_privilege(oid, 'USAGE')"
                ),
                {"schemas": list(schemas)},
            ).fetchall()
        }
        missing = [s for s in schemas if s not in existing]
        if missing:
            warnings.append(f"部分指定模式不存在或无访问权限：{', '.join(missing)}")
        schema_clause = "n.nspname = ANY(:schemas)"
        params: dict[str, object] = {"schemas": list(schemas)}
    else:
        schema_clause = (
            "n.nspname NOT IN ('pg_catalog', 'information_schema') "
            "AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp%'"
        )
        params = {}

    row = conn.execute(
        sa.text(
            f"""
            SELECT
                current_setting('is_superuser') = 'on' AS is_su,
                has_database_privilege(current_database(), 'CREATE') AS db_create,
                EXISTS (
                    SELECT 1 FROM pg_namespace n
                    WHERE {schema_clause}
                      AND has_schema_privilege(n.oid, 'CREATE')
                ) AS schema_create,
                EXISTS (
                    SELECT 1 FROM pg_class cl
                    JOIN pg_namespace n ON n.oid = cl.relnamespace
                    WHERE {schema_clause}
                      AND cl.relkind IN ('r', 'p', 'v', 'm', 'f')
                      AND (
                        has_table_privilege(cl.oid, 'INSERT')
                        OR has_table_privilege(cl.oid, 'UPDATE')
                        OR has_table_privilege(cl.oid, 'DELETE')
                        OR has_table_privilege(cl.oid, 'TRUNCATE')
                        OR has_table_privilege(cl.oid, 'TRIGGER')
                      )
                ) AS table_write
            """
        ),
        params,
    ).first()
    if row is None:
        return None, warnings
    if any(bool(flag) for flag in row):
        return False, warnings
    return True, warnings


def _check_mssql_readonly(
    conn: sa.Connection, schemas: tuple[str, ...]
) -> tuple[bool | None, list[str]]:
    """通过 SQL Server 角色与 ``HAS_PERMS_BY_NAME`` 判定是否只读。"""
    warnings: list[str] = []
    base = conn.exec_driver_sql(
        """
        SELECT
            IS_SRVROLEMEMBER('sysadmin'),
            IS_MEMBER('db_owner'),
            IS_MEMBER('db_datawriter'),
            IS_MEMBER('db_ddladmin'),
            IS_MEMBER('db_securityadmin'),
            HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'INSERT'),
            HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'UPDATE'),
            HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'DELETE'),
            HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'ALTER'),
            HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'CONTROL'),
            HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'CREATE TABLE'),
            HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'CREATE VIEW'),
            HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'CREATE SCHEMA')
        """
    ).first()
    if base is None:
        return None, warnings
    if any(v == 1 for v in base):
        return False, warnings
    # HAS_PERMS_BY_NAME 在数据库级全部返回 NULL 说明无法评估当前账号权限
    if all(v is None for v in base[5:]):
        return None, warnings

    if schemas:
        stmt = sa.text("SELECT name FROM sys.schemas WHERE name IN :schemas").bindparams(
            sa.bindparam("schemas", expanding=True)
        )
        existing = {r[0] for r in conn.execute(stmt, {"schemas": list(schemas)}).fetchall()}
        missing = [s for s in schemas if s not in existing]
        if missing:
            warnings.append(f"部分指定模式不存在或无访问权限：{', '.join(missing)}")
        schema_filter = "s.name IN :schemas"
        params: dict[str, object] = {"schemas": list(schemas)}
    else:
        schema_filter = (
            "s.name NOT IN ('sys', 'INFORMATION_SCHEMA', 'guest') AND s.name NOT LIKE 'db[_]%'"
        )
        params = {}

    schema_q = sa.text(
        f"""
        SELECT TOP 1 s.name
        FROM sys.schemas s
        WHERE {schema_filter}
          AND (
            HAS_PERMS_BY_NAME(QUOTENAME(s.name), 'SCHEMA', 'INSERT') = 1
            OR HAS_PERMS_BY_NAME(QUOTENAME(s.name), 'SCHEMA', 'UPDATE') = 1
            OR HAS_PERMS_BY_NAME(QUOTENAME(s.name), 'SCHEMA', 'DELETE') = 1
            OR HAS_PERMS_BY_NAME(QUOTENAME(s.name), 'SCHEMA', 'ALTER') = 1
            OR HAS_PERMS_BY_NAME(QUOTENAME(s.name), 'SCHEMA', 'CONTROL') = 1
          )
        """
    )
    if schemas:
        schema_q = schema_q.bindparams(sa.bindparam("schemas", expanding=True))
    if conn.execute(schema_q, params).first() is not None:
        return False, warnings

    obj_q = sa.text(
        f"""
        SELECT TOP 1 s.name, o.name
        FROM sys.objects o
        JOIN sys.schemas s ON s.schema_id = o.schema_id
        WHERE o.type IN ('U', 'V')
          AND o.is_ms_shipped = 0
          AND {schema_filter}
          AND (
            HAS_PERMS_BY_NAME(QUOTENAME(s.name) + N'.' + QUOTENAME(o.name), 'OBJECT', 'INSERT') = 1
            OR HAS_PERMS_BY_NAME(QUOTENAME(s.name) + N'.' + QUOTENAME(o.name), 'OBJECT', 'UPDATE') = 1
            OR HAS_PERMS_BY_NAME(QUOTENAME(s.name) + N'.' + QUOTENAME(o.name), 'OBJECT', 'DELETE') = 1
            OR HAS_PERMS_BY_NAME(QUOTENAME(s.name) + N'.' + QUOTENAME(o.name), 'OBJECT', 'ALTER') = 1
            OR HAS_PERMS_BY_NAME(QUOTENAME(s.name) + N'.' + QUOTENAME(o.name), 'OBJECT', 'CONTROL') = 1
          )
        """
    )
    if schemas:
        obj_q = obj_q.bindparams(sa.bindparam("schemas", expanding=True))
    if conn.execute(obj_q, params).first() is not None:
        return False, warnings
    return True, warnings


def _check_readonly(target: Target, conn: sa.Connection) -> tuple[bool | None, list[str]]:
    """根据数据库类型只读检查账号权限。"""
    if target.kind == "postgresql":
        return _check_pg_readonly(conn, target.schemas)
    if target.kind == "sqlserver":
        return _check_mssql_readonly(conn, target.schemas)
    if target.kind == "mysql":
        res = conn.exec_driver_sql("SHOW GRANTS")
        lines = [str(r[0]) for r in res.fetchall() if r and r[0] is not None]
        return _parse_mysql_grants(lines), []
    res = conn.exec_driver_sql("SHOW GRANTS")
    cols = list(res.keys())
    return _parse_doris_grants(cols, [tuple(r) for r in res.fetchall()]), []


def _check_consistency(kind: str, conn: sa.Connection) -> tuple[ReadConsistency, list[str]]:
    """检测数据库能提供的一致读取级别。"""
    if kind == "postgresql":
        return "transaction", []
    if kind == "doris":
        return "statement", []
    if kind == "mysql":
        engines = [
            str(r[0]).lower()
            for r in conn.exec_driver_sql(
                "SELECT DISTINCT ENGINE FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE' AND ENGINE IS NOT NULL"
            ).fetchall()
            if r and r[0]
        ]
        if any(eng != "innodb" for eng in engines):
            return "live", ["存在非 InnoDB 表，无法保证事务级一致读取，将按查询时的最新数据计算"]
        return "transaction", []
    row = conn.exec_driver_sql(
        "SELECT snapshot_isolation_state, CAST(is_read_committed_snapshot_on AS INT) "
        "FROM sys.databases WHERE name = DB_NAME()"
    ).first()
    if row is not None:
        if row[0] == 1:
            return "transaction", []
        if row[1] == 1:
            return "statement", []
    return "live", [_LIVE_WARNING]


def probe_target(
    target: Target, *, timeout_s: float = limits.CONNECTION_TEST_TIMEOUT_S
) -> ProbeResult:
    """实连目标数据库并检测版本、只读权限和一致读取能力。

    Args:
        target: 完整连接参数。
        timeout_s: 总超时上限，默认 10 秒。
    """
    deadline = time.monotonic() + timeout_s
    connect_s = min(drivers.CONNECT_TIMEOUT_S, _remaining_seconds(deadline))
    read_s = max(1, int(timeout_s))
    engine = drivers.make_engine(
        target, pooled=False, connect_timeout_s=connect_s, read_timeout_s=read_s
    )
    try:
        with engine.connect() as conn:
            _apply_probe_timeout(target.kind, conn, _remaining_seconds(deadline))
            version = _query_version(target.kind, conn)

            _apply_probe_timeout(target.kind, conn, _remaining_seconds(deadline))
            read_only, ro_warnings = _check_readonly(target, conn)

            _apply_probe_timeout(target.kind, conn, _remaining_seconds(deadline))
            consistency_level, cs_warnings = _check_consistency(target.kind, conn)
            warnings = ro_warnings + cs_warnings

            if read_only is False:
                return ProbeResult(
                    ok=False,
                    server_version=version,
                    read_only=False,
                    consistency=consistency_level,
                    warnings=warnings,
                    code="NOT_READ_ONLY",
                    detail=_CODE_DETAILS["NOT_READ_ONLY"],
                )
            if read_only is None:
                return ProbeResult(
                    ok=False,
                    server_version=version,
                    read_only=None,
                    consistency=consistency_level,
                    warnings=warnings,
                    code="PRIVILEGE_UNKNOWN",
                    detail=_CODE_DETAILS["PRIVILEGE_UNKNOWN"],
                )
            return ProbeResult(
                ok=True,
                server_version=version,
                read_only=True,
                consistency=consistency_level,
                warnings=warnings,
                code=None,
                detail=None,
            )
    except TimeoutError:
        return ProbeResult(
            ok=False,
            server_version=None,
            read_only=None,
            consistency="unknown",
            warnings=[],
            code="TIMEOUT",
            detail=_CODE_DETAILS["TIMEOUT"],
        )
    except Exception as exc:  # noqa: BLE001 驱动异常归类后不向外传原文
        code = drivers.connect_failure(target.kind, exc)
        log.warning(
            "source_probe_failed",
            extra={
                "kind": target.kind,
                "check_code": code,
                "driver_code": drivers.error_code(exc),
                "error_type": type(drivers.original(exc)).__name__,
            },
        )
        return ProbeResult(
            ok=False,
            server_version=None,
            read_only=None,
            consistency="unknown",
            warnings=[],
            code=code,
            detail=_CODE_DETAILS[code],
        )
    finally:
        engine.dispose()


def test_connection(source_id: UUID) -> ProbeResult:
    """用已保存的连接参数测试平台数据库来源，并把结果写回 ``source_connection``。

    探测本身在数据库事务之外执行，避免长时间占用平台库连接或行锁；若测试期间管理员更换了
    连接参数，本次过期的测试结论不会覆盖新的连接状态。

    Raises:
        Problem: 来源不存在或为个人来源返回 404；文件来源返回 409 ``STATE_CONFLICT``。
    """
    source = (
        DataSource.objects.filter(id=source_id, scope="platform", deleted_at__isnull=True)
        .values("id", "kind")
        .first()
    )
    if source is None:
        raise Problem("NOT_FOUND")
    if source["kind"] not in drivers.DB_KINDS:
        raise Problem("STATE_CONFLICT", "文件来源不需要连接测试")

    conn = SourceConnection.objects.filter(source_id=source_id).first()
    if conn is None:
        raise Problem("STATE_CONFLICT", "数据源尚未配置连接参数")

    captured_updated_at = conn.updated_at
    target = drivers.target_from_connection(source["kind"], conn)
    result = probe_target(target, timeout_s=limits.CONNECTION_TEST_TIMEOUT_S)

    with atomic():
        # 仅当连接参数未被并发替换时才更新最近一次测试结果
        SourceConnection.objects.filter(source_id=source_id, updated_at=captured_updated_at).update(
            server_version=result.server_version,
            read_consistency=result.consistency,
            is_read_only=result.read_only,
            last_checked_at=Now(),
            last_check_code=result.code,
        )
    return result
