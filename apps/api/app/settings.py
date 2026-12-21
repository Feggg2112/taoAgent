"""平台运行配置模块，集中读取环境变量并提供安全默认值。"""

import os
from pathlib import Path


def _repo_root() -> Path:
    """定位 Monorepo 根目录或容器工作目录，用于解析相对数据目录。"""
    here = Path(__file__).resolve()
    for parent in (here.parents[1], *here.parents[2:4]):
        if (parent / "config").is_dir():
            return parent
    return here.parents[1]


def get_storage_dir() -> Path:
    """获取文件与 Parquet 持久存储目录（通过 ``AGENT_STUDIO_STORAGE_DIR`` 覆盖）。"""
    configured = os.getenv("AGENT_STUDIO_STORAGE_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return (_repo_root() / "storage").resolve()


def get_database_url() -> str:
    """获取平台数据库连接 URL。

    生产与 Docker Compose 固定传入 PostgreSQL（``postgresql+psycopg://...``）；
    本机未配置环境变量时回退至本地 SQLite 文件，便于零依赖开发与单测。
    """
    configured = os.getenv("DATABASE_URL", "").strip()
    if configured:
        return configured
    default_db = get_storage_dir() / "platform.db"
    default_db.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{default_db}"


def get_auth_secret() -> str:
    """获取会话签名与外部连接凭据加密使用的密钥。"""
    return os.getenv("AUTH_SECRET", "agent-studio-dev-secret-change-in-production")


def get_session_ttl_seconds() -> int:
    """获取会话令牌有效期（秒），默认 7 天。"""
    raw = os.getenv("SESSION_TTL_SECONDS", "").strip()
    if raw.isdigit() and int(raw) >= 300:
        return int(raw)
    return 7 * 24 * 3600


def get_query_timeout_seconds() -> int:
    """获取分析查询超时时间（秒），默认 15 秒。"""
    raw = os.getenv("QUERY_TIMEOUT_SECONDS", "").strip()
    if raw.isdigit() and 1 <= int(raw) <= 120:
        return int(raw)
    return 15


def get_max_query_rows() -> int:
    """获取单次明细查询返回或汇总扫描的硬上限。"""
    raw = os.getenv("MAX_QUERY_ROWS", "").strip()
    if raw.isdigit() and 100 <= int(raw) <= 100000:
        return int(raw)
    return 10000
