"""查询方言适配器注册表。"""

from __future__ import annotations

from tao.query.adapters.base import Adapter, BaselineKeyStep, ColumnKind, StatementSpec
from tao.query.adapters.doris import DorisAdapter
from tao.query.adapters.duckdb import DuckDBAdapter
from tao.query.adapters.mysql import MySQLAdapter
from tao.query.adapters.postgresql import PostgreSQLAdapter
from tao.query.adapters.sqlserver import SQLServerAdapter, SqlServerAdapter
from tao.query.tree import RuleViolation

#: 已完整交付并可编译语句的适配器（覆盖四库及 Excel/CSV 文件）
_ACTIVE_ADAPTERS: dict[str, Adapter] = {
    "postgresql": PostgreSQLAdapter(),
    "mysql": MySQLAdapter(),
    "sqlserver": SQLServerAdapter(),
    "doris": DorisAdapter(),
    "excel": DuckDBAdapter(),
    "csv": DuckDBAdapter(),
}

#: 已预留扩展骨架但尚未开放的适配器（当前 6 类来源已全部启用）
_SKELETON_ADAPTERS: dict[str, Adapter] = {}


def get_adapter(kind: str) -> Adapter:
    """按数据源类型返回已启用的方言适配器；未支持的来源报 ``ENGINE_UNSUPPORTED``。"""
    adapter = _ACTIVE_ADAPTERS.get(kind)
    if adapter is not None:
        return adapter
    if kind in _SKELETON_ADAPTERS:
        raise RuleViolation("ENGINE_UNSUPPORTED", f"数据源类型“{kind}”暂未启用查询编译")
    raise RuleViolation("ENGINE_UNSUPPORTED", f"不支持的数据源类型：{kind}")


__all__ = [
    "Adapter",
    "BaselineKeyStep",
    "ColumnKind",
    "DorisAdapter",
    "DuckDBAdapter",
    "MySQLAdapter",
    "PostgreSQLAdapter",
    "SQLServerAdapter",
    "SqlServerAdapter",
    "StatementSpec",
    "get_adapter",
]
