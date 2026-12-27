"""取得源库或文件的只读会话。这是接触凭据和文件路径的唯一途径。

``query`` 只拿到会话对象，看不到连接参数、密码和路径。编译器只产生 ``SELECT``，
来源支持时再加只读事务，文件会话只能打开指定的 Parquet。
"""

import hashlib
import json
import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Protocol
from uuid import UUID

import duckdb
import sqlalchemy as sa
from django.conf import settings
from sqlalchemy.dialects import postgresql as pg_dialect

from tao.common.errors import Problem
from tao.common.files import FileStore, store
from tao.sources import drivers, snapshot
from tao.sources.models import (
    DataSource,
    SourceConnection,
    SourceFileContent,
    SourceFileVersion,
    StructureRevision,
)

log = logging.getLogger("tao.sources")

#: 两侧怎么读：``snapshot`` 同一时点；``live`` 依次读取最新数据；``file`` 固定文件版本
ReadMode = Literal["snapshot", "live", "file"]

#: 按来源编号缓存的数据库引擎，连接参数变化或删除来源时释放旧池
_POOL_LOCK = threading.Lock()
_POOLS: dict[UUID, tuple[tuple[Any, ...], sa.Engine]] = {}


class Session(Protocol):
    """一条只读会话。同一会话里的语句依次执行。"""

    #: 来源类型：mysql、postgresql、sqlserver、doris、excel、csv
    kind: str
    mode: ReadMode

    def fetch(self, statement: sa.Executable, *, max_rows: int) -> list[tuple[Any, ...]]:
        """执行一条查询并取回，超过 ``max_rows`` 行抛 ``RESULT_TOO_LARGE``。

        驱动异常在这里转成 ``QUERY_TIMEOUT`` 或 ``SOURCE_UNAVAILABLE``，原文只进服务端日志的错误类型。
        """

    def cancel(self) -> None:
        """从另一个线程请求停止正在执行的语句，按各库自己的方式取消。"""


def _connection_signature(kind: str, conn: SourceConnection) -> tuple[Any, ...]:
    """连接池缓存指纹，不含明文密码。任一连接参数或密文变化都会重建连接池。"""
    return (
        kind,
        conn.host,
        conn.port,
        conn.database_name,
        tuple(conn.schema_names or ()),
        conn.username,
        conn.tls_mode,
        bytes(conn.secret_ciphertext),
        bytes(conn.secret_nonce),
        conn.key_version,
    )


def _pooled_engine(kind: str, conn: SourceConnection) -> sa.Engine:
    """取得或重建某个数据库来源的复用引擎。"""
    sig = _connection_signature(kind, conn)
    stale: sa.Engine | None = None
    with _POOL_LOCK:
        cached = _POOLS.get(conn.source_id)
        if cached is not None and cached[0] == sig:
            return cached[1]
        if cached is not None:
            stale = cached[1]
        engine = drivers.make_engine(drivers.target_from_connection(kind, conn), pooled=True)
        _POOLS[conn.source_id] = (sig, engine)
    if stale is not None:
        stale.dispose()
    return engine


def invalidate_engine(source_id: UUID) -> None:
    """释放已缓存的源库连接池，在更换连接参数或删除来源提交后调用。"""
    with _POOL_LOCK:
        cached = _POOLS.pop(source_id, None)
    if cached is not None:
        cached[1].dispose()


@lru_cache(maxsize=8)
def compile_dialect(kind: str) -> sa.engine.Dialect:
    """某种来源的 SQLAlchemy 方言，供适配器编译和计算语句指纹使用。"""
    if kind == "postgresql":
        return sa.URL.create("postgresql+psycopg").get_dialect()()
    if kind in ("mysql", "doris"):
        return sa.URL.create("mysql+pymysql").get_dialect()()
    if kind == "sqlserver":
        return sa.URL.create("mssql+mssqlpython").get_dialect()()
    if kind in drivers.FILE_KINDS:
        # DuckDB 兼容 PostgreSQL 语法并使用 $1、$2 位置参数
        return pg_dialect.dialect(paramstyle="numeric_dollar")
    raise ValueError(f"不支持的来源类型：{kind}")


def consistency(source_id: UUID) -> Literal["transaction", "statement", "live", "file"]:
    """来源能做到的读取方式。``TAO_FORCE_LIVE_READ`` 打开时数据库一律返回 ``live``。

    ``transaction`` 用同一个快照事务；``statement`` 要把两侧合成一条语句；``live`` 依次读取。
    """
    source = DataSource.objects.filter(id=source_id, deleted_at__isnull=True).values("kind").first()
    if source is None:
        raise Problem("NOT_FOUND")
    if source["kind"] in drivers.FILE_KINDS:
        return "file"
    if getattr(settings, "TAO_FORCE_LIVE_READ", False):
        return "live"
    conn = SourceConnection.objects.filter(source_id=source_id).values("read_consistency").first()
    if conn is None:
        return "live"
    value = conn["read_consistency"]
    if value in ("transaction", "statement"):
        return value
    return "live"


class _DbSession:
    """四种数据库的只读会话，支持线程安全取消、行数上限保护与驱动异常归类。"""

    def __init__(
        self,
        *,
        source_id: UUID,
        kind: str,
        mode: ReadMode,
        timeout_ms: int,
        engine: sa.Engine,
        conn: sa.Connection,
        conn_id: int | None,
    ) -> None:
        self._source_id = source_id
        self.kind = kind
        self.mode: ReadMode = mode
        self._timeout_ms = max(1, int(timeout_ms))
        self._engine = engine
        self._conn = conn
        self._conn_id = conn_id
        self._lock = threading.Lock()
        self._active_cursor: Any = None
        self._cancelled = False
        self._closed = False
        self._invalidated = False
        sa.event.listen(self._conn, "before_cursor_execute", self._on_before_cursor)

    def _on_before_cursor(self, conn, cursor, statement, parameters, context, executemany) -> None:
        """记录正在执行的底层游标，供 SQL Server 从另一线程取消。"""
        with self._lock:
            self._active_cursor = cursor

    def _apply_pg_timeout(self) -> None:
        """PostgreSQL 在当前事务中生效的语句超时（毫秒）。"""
        self._conn.exec_driver_sql(f"SET LOCAL statement_timeout = {self._timeout_ms}")

    def _execute_once(self, statement: sa.Executable, max_rows: int) -> list[tuple[Any, ...]]:
        if self.kind == "postgresql":
            self._apply_pg_timeout()
        result = self._conn.execute(statement)
        try:
            # 多取一行判断是否超出上限，避免把超大结果集全部拉入内存
            fetched = result.fetchmany(max_rows + 1)
        finally:
            result.close()
        if len(fetched) > max_rows:
            raise Problem("RESULT_TOO_LARGE")
        return [tuple(row) for row in fetched]

    def fetch(self, statement: sa.Executable, *, max_rows: int) -> list[tuple[Any, ...]]:
        if max_rows < 0:
            raise ValueError("max_rows 不能为负数")
        with self._lock:
            if self._closed:
                raise Problem("SOURCE_UNAVAILABLE", "数据源会话已关闭")
            if self._cancelled:
                raise Problem("QUERY_TIMEOUT", "查询已取消")

        try:
            rows = self._execute_once(statement, max_rows)
            if self.mode == "live" and self.kind in ("postgresql", "mysql", "sqlserver"):
                # 依次读取模式下每条语句结束后结束事务，确保下一条读到最新已提交数据
                self._conn.rollback()
            return rows
        except Problem:
            raise
        except Exception as exc:  # noqa: BLE001 驱动异常类型各异，统一归类
            if self.mode == "snapshot" and drivers.is_snapshot_refused(self.kind, exc):
                # 测试连接后源库关闭了快照隔离时，退回已提交读并重跑本次查询
                log.warning(
                    "snapshot_refused_fallback_live",
                    extra={"source_id": str(self._source_id), "kind": self.kind},
                )
                self._conn.rollback()
                self._conn = self._conn.execution_options(isolation_level="READ COMMITTED")
                self.mode = "live"
                try:
                    rows = self._execute_once(statement, max_rows)
                    self._conn.rollback()
                    return rows
                except Problem:
                    raise
                except Exception as retry_exc:  # noqa: BLE001
                    self._handle_driver_error(retry_exc)
            self._handle_driver_error(exc)
            raise  # 不会到达，供类型检查收窄
        finally:
            with self._lock:
                self._active_cursor = None

    def _handle_driver_error(self, exc: BaseException) -> None:
        category = drivers.query_failure(self.kind, exc)
        with self._lock:
            cancelled = self._cancelled
        code = drivers.error_code(exc)
        log.warning(
            "source_query_failed",
            extra={
                "source_id": str(self._source_id),
                "kind": self.kind,
                "category": category,
                "cancelled": cancelled,
                "driver_code": code,
                "error_type": type(drivers.original(exc)).__name__,
            },
        )
        # 超时、取消或断开后废弃物理连接，避免污染连接池
        if category != "structure":
            self._invalidate_conn()
        else:
            try:
                self._conn.rollback()
            except Exception:  # noqa: BLE001
                self._invalidate_conn()

        if category == "structure":
            raise Problem("STRUCTURE_CHANGED") from None
        if cancelled:
            raise Problem("QUERY_TIMEOUT", "查询已取消") from None
        if category == "timeout":
            raise Problem("QUERY_TIMEOUT") from None
        raise Problem("SOURCE_UNAVAILABLE") from None

    def _invalidate_conn(self) -> None:
        self._invalidated = True
        try:
            self._conn.invalidate()
        except Exception:  # noqa: BLE001
            pass

    def cancel(self) -> None:
        """线程安全地请求源库停止当前执行中的语句。"""
        with self._lock:
            if self._closed:
                return
            self._cancelled = True
            cursor = self._active_cursor
            conn_id = self._conn_id
            raw = getattr(self._conn.connection, "driver_connection", None)
        try:
            if self.kind == "postgresql" and raw is not None:
                raw.cancel_safe()
            elif self.kind == "sqlserver" and cursor is not None:
                cursor.cancel()
            elif self.kind in ("mysql", "doris") and isinstance(conn_id, int):
                with self._engine.connect() as killer:
                    killer.exec_driver_sql(f"KILL QUERY {conn_id}")
        except Exception as exc:  # noqa: BLE001 取消请求允许在语句刚好结束时失败
            log.info(
                "source_cancel_ignored",
                extra={
                    "source_id": str(self._source_id),
                    "kind": self.kind,
                    "error_type": type(drivers.original(exc)).__name__,
                },
            )

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._active_cursor = None
        try:
            sa.event.remove(self._conn, "before_cursor_execute", self._on_before_cursor)
        except Exception:  # noqa: BLE001
            pass
        try:
            if not self._invalidated:
                self._conn.rollback()
        except Exception:  # noqa: BLE001
            self._invalidate_conn()
        finally:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass


def _prepare_db_session(
    source_id: UUID, kind: str, mode: ReadMode, timeout_ms: int, engine: sa.Engine
) -> _DbSession:
    """打开并初始化单条数据库只读连接。"""
    timeout = max(1, int(timeout_ms))
    conn: sa.Connection | None = None
    try:
        conn = engine.connect()
        conn_id: int | None = None
        if kind == "postgresql":
            isolation = "REPEATABLE READ" if mode == "snapshot" else "READ COMMITTED"
            conn = conn.execution_options(isolation_level=isolation, postgresql_readonly=True)
            conn.exec_driver_sql(f"SET statement_timeout = {timeout}")
            # 结束参数设置产生的隐式事务，确保快照从业务查询开始或统一由只读事务管理
            conn.rollback()
        elif kind == "mysql":
            raw_id = conn.exec_driver_sql("SELECT CONNECTION_ID()").scalar()
            conn_id = int(raw_id) if raw_id is not None else None
            conn.rollback()
            isolation = "REPEATABLE READ" if mode == "snapshot" else "READ COMMITTED"
            conn.exec_driver_sql(f"SET SESSION TRANSACTION ISOLATION LEVEL {isolation}")
            conn.exec_driver_sql("SET SESSION TRANSACTION READ ONLY")
            conn.exec_driver_sql(f"SET SESSION max_execution_time = {timeout}")
            conn.exec_driver_sql("SET SESSION time_zone = '+00:00'")
            conn.rollback()
            if mode == "snapshot":
                conn.exec_driver_sql("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        elif kind == "sqlserver":
            raw = conn.connection.driver_connection
            raw.timeout = drivers.seconds(timeout)
            isolation = "SNAPSHOT" if mode == "snapshot" else "READ COMMITTED"
            conn = conn.execution_options(isolation_level=isolation)
        elif kind == "doris":
            raw_id = conn.exec_driver_sql("SELECT CONNECTION_ID()").scalar()
            conn_id = int(raw_id) if raw_id is not None else None
            conn.exec_driver_sql(f"SET query_timeout = {drivers.seconds(timeout)}")
        else:
            raise ValueError(f"不支持的数据库类型：{kind}")
        return _DbSession(
            source_id=source_id,
            kind=kind,
            mode=mode,
            timeout_ms=timeout,
            engine=engine,
            conn=conn,
            conn_id=conn_id,
        )
    except Problem:
        if conn is not None:
            conn.close()
        raise
    except Exception as exc:  # noqa: BLE001
        if conn is not None:
            try:
                conn.invalidate()
            except Exception:  # noqa: BLE001
                pass
            conn.close()
        code = drivers.connect_failure(kind, exc)
        log.warning(
            "source_session_open_failed",
            extra={
                "source_id": str(source_id),
                "kind": kind,
                "check_code": code,
                "driver_code": drivers.error_code(exc),
                "error_type": type(drivers.original(exc)).__name__,
            },
        )
        if code == "TIMEOUT":
            raise Problem("QUERY_TIMEOUT") from None
        raise Problem("SOURCE_UNAVAILABLE") from None


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _sha256_file(path: Path) -> str:
    """分块计算文件摘要，避免大文件整块读入内存。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_file_views(
    source_kind: str,
    version: SourceFileVersion,
    content: SourceFileContent,
    file_store: FileStore,
) -> list[tuple[str, Path]]:
    """校验文件完整性和摘要，并解析各工作表对应的 Parquet 路径列表。"""
    try:
        raw_path = file_store.final_path(content.storage_key)
    except ValueError:
        raise Problem("SOURCE_UNAVAILABLE", "文件位置无效，无法读取") from None
    if not raw_path.is_file():
        raise Problem("SOURCE_UNAVAILABLE", "原始文件已丢失，无法读取")
    if version.sha256 and _sha256_file(raw_path) != version.sha256:
        raise Problem("SOURCE_UNAVAILABLE", "文件校验摘要不符，无法读取")
    if not content.parsed_key:
        raise Problem("SOURCE_UNAVAILABLE", "文件尚未生成解析结果，无法读取")
    try:
        parsed_path = file_store.final_path(content.parsed_key)
    except ValueError:
        raise Problem("SOURCE_UNAVAILABLE", "解析文件路径无效，无法读取") from None

    table_names: list[str] = []
    if version.structure_id:
        rev = (
            StructureRevision.objects.filter(id=version.structure_id, source_id=version.source_id)
            .values("snapshot")
            .first()
        )
        if rev is not None:
            table_names = [t.raw.name for t in snapshot.load(rev["snapshot"])]

    views: list[tuple[str, Path]] = []
    if parsed_path.is_file():
        if parsed_path.suffix.lower() == ".json":
            manifest = json.loads(parsed_path.read_text(encoding="utf-8"))
            for name, rel in manifest.items():
                target = file_store.final_path(rel)
                if not target.is_file():
                    raise Problem("SOURCE_UNAVAILABLE", "解析文件不完整，无法读取")
                views.append((name, target))
        else:
            name = table_names[0] if table_names else ("data" if source_kind == "csv" else "sheet1")
            views.append((name, parsed_path))
    elif parsed_path.is_dir():
        manifest_file = parsed_path / "manifest.json"
        if manifest_file.is_file():
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            for name, rel in manifest.items():
                target = (parsed_path / rel).resolve()
                if parsed_path not in target.parents or not target.is_file():
                    raise Problem("SOURCE_UNAVAILABLE", "解析文件不完整，无法读取")
                views.append((name, target))
        else:
            for idx, name in enumerate(table_names):
                candidate = (parsed_path / f"{name}.parquet").resolve()
                if parsed_path not in candidate.parents or not candidate.is_file():
                    candidate = (parsed_path / f"{idx}.parquet").resolve()
                if parsed_path not in candidate.parents or not candidate.is_file():
                    raise Problem("SOURCE_UNAVAILABLE", "解析文件不完整，无法读取")
                views.append((name, candidate))
    else:
        raise Problem("SOURCE_UNAVAILABLE", "解析文件已丢失，无法读取")

    if not views:
        raise Problem("SOURCE_UNAVAILABLE", "没有可读取的解析数据")
    return views


class _DuckDbSession:
    """文件来源的受限 DuckDB 只读会话：禁用外网、扩展和挂载，仅放行指定 Parquet。"""

    def __init__(
        self,
        *,
        source_id: UUID,
        kind: str,
        timeout_ms: int,
        views: list[tuple[str, Path]],
    ) -> None:
        self._source_id = source_id
        self.kind = kind
        self.mode: ReadMode = "file"
        self._timeout_ms = max(1, int(timeout_ms))
        self._dialect = compile_dialect(kind)
        self._lock = threading.Lock()
        self._cancelled = False
        self._timed_out = False
        self._closed = False

        con = duckdb.connect(
            ":memory:",
            config={
                "allow_community_extensions": False,
                "allow_unsigned_extensions": False,
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
                "threads": 2,
            },
        )
        try:
            allowed = [str(path) for _, path in views]
            con.execute("SET allowed_paths = ?", [allowed])
            con.execute("SET enable_external_access = false")
            con.execute("SET lock_configuration = true")
            for name, path in views:
                con.execute(
                    f"CREATE VIEW {_quote_ident(name)} AS "
                    f"SELECT * FROM read_parquet({_quote_literal(str(path))})"
                )
        except Exception as exc:  # noqa: BLE001
            con.close()
            log.warning(
                "duckdb_session_open_failed",
                extra={"source_id": str(source_id), "error_type": type(exc).__name__},
            )
            raise Problem("SOURCE_UNAVAILABLE") from None
        self._con = con

    def _on_timeout(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._timed_out = True
        try:
            self._con.interrupt()
        except Exception:  # noqa: BLE001
            pass

    def fetch(self, statement: sa.Executable, *, max_rows: int) -> list[tuple[Any, ...]]:
        if max_rows < 0:
            raise ValueError("max_rows 不能为负数")
        with self._lock:
            if self._closed:
                raise Problem("SOURCE_UNAVAILABLE", "文件会话已关闭")
            if self._cancelled:
                raise Problem("QUERY_TIMEOUT", "查询已取消")
            self._timed_out = False

        compiled = statement.compile(
            dialect=self._dialect, compile_kwargs={"render_postcompile": True}
        )
        params = [compiled.params[name] for name in (compiled.positiontup or ())]
        timer = threading.Timer(self._timeout_ms / 1000, self._on_timeout)
        timer.daemon = True
        timer.start()
        try:
            cursor = self._con.execute(str(compiled), params)
            fetched = cursor.fetchmany(max_rows + 1)
            if len(fetched) > max_rows:
                raise Problem("RESULT_TOO_LARGE")
            return [tuple(row) for row in fetched]
        except Problem:
            raise
        except duckdb.InterruptException:
            with self._lock:
                cancelled = self._cancelled
            if cancelled:
                raise Problem("QUERY_TIMEOUT", "查询已取消") from None
            raise Problem("QUERY_TIMEOUT") from None
        except (duckdb.CatalogException, duckdb.BinderException) as exc:
            log.warning(
                "duckdb_structure_changed",
                extra={"source_id": str(self._source_id), "error_type": type(exc).__name__},
            )
            raise Problem("STRUCTURE_CHANGED") from None
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "duckdb_query_failed",
                extra={"source_id": str(self._source_id), "error_type": type(exc).__name__},
            )
            raise Problem("SOURCE_UNAVAILABLE") from None
        finally:
            timer.cancel()

    def cancel(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._cancelled = True
        try:
            self._con.interrupt()
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._con.close()
        except Exception:  # noqa: BLE001
            pass


@contextmanager
def open_session(
    source_id: UUID,
    *,
    mode: ReadMode,
    timeout_ms: int,
    file_version_id: UUID | None = None,
) -> Iterator[Session]:
    """打开会话，退出时结束事务并归还连接。

    数据库来源的表用 ``sa.table(名称, schema=模式)`` 引用；文件来源的每个工作表注册成只读视图，
    视图名就是目录里的 ``physical_name``，没有模式。

    Args:
        source_id: 来源。调用方已完成授权检查。
        mode: 见 ``ReadMode``。复核的第二轮必须重新打开会话，否则可能一直读到旧快照。
        timeout_ms: 单条语句的执行上限。
        file_version_id: 文件来源必填。文件丢失或摘要不符时抛 ``SOURCE_UNAVAILABLE``。
    """
    source = (
        DataSource.objects.filter(id=source_id, deleted_at__isnull=True)
        .values("id", "kind")
        .first()
    )
    if source is None:
        raise Problem("NOT_FOUND")
    kind = source["kind"]

    if kind in drivers.FILE_KINDS:
        if file_version_id is None:
            raise ValueError("文件来源必须指定 file_version_id")
        version = SourceFileVersion.objects.filter(id=file_version_id, source_id=source_id).first()
        if version is None or version.status in ("deleted", "failed"):
            raise Problem("SOURCE_UNAVAILABLE", "指定的文件版本不可用")
        content = SourceFileContent.objects.filter(file_version_id=file_version_id).first()
        if content is None:
            raise Problem("SOURCE_UNAVAILABLE", "指定的文件内容已删除或丢失")
        views = _resolve_file_views(kind, version, content, store())
        session: _DbSession | _DuckDbSession = _DuckDbSession(
            source_id=source_id, kind=kind, timeout_ms=timeout_ms, views=views
        )
    else:
        if mode == "file":
            raise ValueError("数据库来源不能使用 file 读取模式")
        conn = SourceConnection.objects.filter(source_id=source_id).first()
        if conn is None:
            raise Problem("SOURCE_UNAVAILABLE", "数据源连接配置缺失")
        engine = _pooled_engine(kind, conn)
        session = _prepare_db_session(source_id, kind, mode, timeout_ms, engine)

    try:
        yield session
    finally:
        session.close()
