"""平台 11 张核心业务表 ORM 模型定义，对应 ``docs/milestones/03-ai-dashboards/决策记录.md``。"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, JSONType


def _uuid() -> str:
    """生成无连字符十六进制唯一主键。"""
    return uuid4().hex


def _utcnow() -> datetime:
    """返回带 UTC 时区的当前时间。"""
    return datetime.now(UTC)


class User(Base):
    """平台用户表（仅区分 ``user`` 与 ``admin``，停用后已有会话立即失效）。"""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="user")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # 账号级双维主题偏好
    theme_accent: Mapped[str] = mapped_column(String(32), nullable=False, default="violet")
    theme_appearance: Mapped[str] = mapped_column(String(16), nullable=False, default="light")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class UploadedFile(Base):
    """个人上传文件表，保存逻辑存储标识、解析状态与 Parquet 分析副本位置。"""

    __tablename__ = "files"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    owner_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    file_ext: Mapped[str] = mapped_column(String(16), nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    # 逻辑存储标识与物理路径分离，预留对象存储扩展能力
    storage_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    parquet_keys_json: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    sheets_json: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ready")
    error_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class DataSource(Base):
    """管理员维护的外部业务数据库连接（首批支持 PostgreSQL 与 MySQL）。"""

    __tablename__ = "data_sources"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    db_type: Mapped[str] = mapped_column(String(24), nullable=False)  # postgresql | mysql
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    database_name: Mapped[str] = mapped_column(String(128), nullable=False)
    username: Mapped[str] = mapped_column(String(128), nullable=False)
    # 非敏感参数与凭据引用分离，接口一律不回显凭据
    secret_env: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")
    options_json: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class Dataset(Base):
    """统一数据集表：个人文件数据集或管理员显式开放的系统外部数据集二选一。"""

    __tablename__ = "datasets"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)  # file | external
    # file 类型绑定 owner_id 与 file_id；external 类型 owner_id 为 None 表示全登录用户只读开放
    owner_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True
    )
    file_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("files.id", ondelete="RESTRICT"), index=True, nullable=True
    )
    sheet_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    data_source_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("data_sources.id", ondelete="RESTRICT"), index=True, nullable=True
    )
    table_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # 明确开放的列白名单（外部数据集禁止查询未列出的字段）
    allowed_columns_json: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    row_filters_json: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    schema_json: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class AIModel(Base):
    """系统维护的 OpenAI 兼容模型配置表，密钥对前端与普通用户一律脱敏。"""

    __tablename__ = "ai_models"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    model_name: Mapped[str] = mapped_column(String(255), nullable=False)
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")
    key_env: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=45)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class PlatformAgent(Base):
    """智能体表：内置（``is_builtin=True``，管理员维护）与个人智能体共用结构。"""

    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    knowledge_json: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    field_aliases_json: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    # 空字符串表示跟随默认模型，"offline" 表示强制离线规则
    model_ref: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    model_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("ai_models.id", ondelete="SET NULL"), nullable=True
    )
    tools_json: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    default_page_size: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    is_builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    owner_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class Dashboard(Base):
    """看板主表，保存草稿页面描述、乐观锁修改序号与当前发布版本引用。"""

    __tablename__ = "dashboards"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    owner_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    protocol_version: Mapped[str] = mapped_column(String(16), nullable=False, default="1.0")
    draft_schema_json: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    published_version_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    theme_accent: Mapped[str] = mapped_column(String(32), nullable=False, default="violet")
    theme_appearance: Mapped[str] = mapped_column(String(16), nullable=False, default="light")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class DashboardVersion(Base):
    """看板不可变发布版本表，锁定页面描述、数据集引用与发布时主题。"""

    __tablename__ = "dashboard_versions"
    __table_args__ = (UniqueConstraint("dashboard_id", "version_number", name="uq_dash_ver"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    dashboard_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("dashboards.id", ondelete="CASCADE"), index=True, nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    schema_json: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    dataset_refs_json: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    published_accent: Mapped[str] = mapped_column(String(32), nullable=False, default="violet")
    published_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="light")
    published_by: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class Conversation(Base):
    """用户对话会话表，可关联本人看板。"""

    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    owner_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    dashboard_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("dashboards.id", ondelete="SET NULL"), index=True, nullable=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="新对话")
    agent_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("agents.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class Message(Base):
    """对话消息表，记录 AI 修改补丁与对应看板修订号。"""

    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    conversation_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("conversations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user | assistant | error
    content: Mapped[str] = mapped_column(Text, nullable=False)
    patch_json: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    applied_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class DashboardShare(Base):
    """看板只读分享表，绑定发布版本与允许披露的数据快照。"""

    __tablename__ = "dashboard_shares"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    dashboard_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("dashboards.id", ondelete="CASCADE"), index=True, nullable=False
    )
    version_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("dashboard_versions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    snapshot_json: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
