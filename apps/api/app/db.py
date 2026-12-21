"""SQLAlchemy 数据库引擎、会话工厂与通用 JSON 列类型封装。"""

from collections.abc import Generator
from typing import Any

from sqlalchemy import JSON, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from . import settings

# 在 PostgreSQL 中自动使用 JSONB 以支持索引与高效查询，在 SQLite 单测中平滑回退为 JSON。
JSONType = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    """全部平台 ORM 表的声明式基类。"""


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_engine_url: str | None = None


def _build_engine(url: str) -> Engine:
    """根据数据库方言创建合适的 SQLAlchemy Engine。"""
    kwargs: dict[str, Any] = {"pool_pre_ping": True, "future": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(url, **kwargs)


def get_engine() -> Engine:
    """获取（或按最新 ``DATABASE_URL`` 重建）全局数据库引擎。"""
    global _engine, _session_factory, _engine_url
    url = settings.get_database_url()
    if _engine is None or _engine_url != url:
        if _engine is not None:
            _engine.dispose()
        _engine = _build_engine(url)
        _session_factory = sessionmaker(
            bind=_engine, autoflush=False, autocommit=False, expire_on_commit=False
        )
        _engine_url = url
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """返回绑定当前引擎的会话工厂。"""
    get_engine()
    assert _session_factory is not None
    return _session_factory


def get_db() -> Generator[Session, None, None]:
    """FastAPI 请求级数据库会话依赖，请求结束自动关闭。"""
    db = get_session_factory()()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """创建尚未存在的表结构（开发/单测辅助；生产通过 ``alembic upgrade head`` 迁移）。"""
    # 导入 models 以确保 Base.metadata 注册全部 11 张表
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=get_engine())


def reset_engine() -> None:
    """释放当前引擎缓存（供测试切换临时数据库使用）。"""
    global _engine, _session_factory, _engine_url
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
    _engine_url = None
