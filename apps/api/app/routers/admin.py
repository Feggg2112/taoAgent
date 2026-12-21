"""系统管理路由（仅管理员可访问）：账号启停、外部数据源、开放数据集、系统模型与内置智能体。"""

from time import monotonic
from types import SimpleNamespace
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import model_client
from ..db import get_db
from ..external_db import list_columns, list_tables, test_source_connection
from ..models import AIModel, Dataset, DataSource, PlatformAgent, User
from ..security import decrypt_secret, encrypt_secret, require_admin
from .datasets import serialize_dataset
from .platform_agents import AgentUpsertRequest, resolve_model_ref, serialize_agent

router = APIRouter(prefix="/api/admin", tags=["admin"])


class UserStatusPatch(BaseModel):
    """启用或停用账号请求。"""

    isActive: bool


class DataSourceUpsertRequest(BaseModel):
    """外部数据库连接配置（凭据与非敏感参数分离，接口永不回显密码）。"""

    name: str = Field(min_length=1, max_length=128)
    dbType: Literal["postgresql", "mysql"]
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(ge=1, le=65535)
    databaseName: str = Field(min_length=1, max_length=128)
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(default="", repr=False)
    secretEnv: str = Field(default="", pattern=r"^(AGENT_[A-Z0-9_]+_DB_PASS|[A-Z0-9_]*)$")
    keepSecret: bool = False
    isActive: bool = True


class SystemDatasetUpsertRequest(BaseModel):
    """管理员显式开放的外部数据集定义（默认不开放任何表与未选定列）。"""

    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=1000)
    dataSourceId: str
    tableName: str = Field(min_length=1, max_length=255)
    allowedColumns: list[str] = Field(min_length=1)
    rowFilters: list[dict[str, Any]] = Field(default_factory=list)
    schemaMeta: list[dict[str, Any]] = Field(default_factory=list)
    isActive: bool = True


class SystemModelUpsertRequest(BaseModel):
    """系统模型配置请求（密钥加密存储且响应脱敏）。"""

    name: str = Field(min_length=1, max_length=128)
    baseUrl: HttpUrl
    model: str = Field(min_length=1, max_length=255)
    apiKey: str = Field(default="", repr=False, pattern=r"^[!-~]*$")
    keyEnv: str = Field(default="", pattern=r"^(OPENAI_API_KEY|AGENT_[A-Z0-9_]+_KEY)?$")
    timeout: int = Field(default=45, ge=1, le=180)
    isDefault: bool = False
    keepKey: bool = False
    isActive: bool = True


def _serialize_source(row: DataSource) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "dbType": row.db_type,
        "host": row.host,
        "port": row.port,
        "databaseName": row.database_name,
        "username": row.username,
        "hasSecret": bool(row.secret_encrypted),
        "secretEnv": row.secret_env,
        "isActive": row.is_active,
        "createdAt": row.created_at.isoformat(),
    }


def _serialize_model(row: AIModel) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "baseUrl": row.base_url,
        "model": row.model_name,
        "hasApiKey": bool(row.api_key_encrypted),
        "keyEnv": row.key_env,
        "timeout": row.timeout_seconds,
        "isDefault": row.is_default,
        "isActive": row.is_active,
        "createdAt": row.created_at.isoformat(),
    }


# ---------- 账号管理 ----------


@router.get("/users")
def admin_list_users(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(User).order_by(User.created_at.desc())).all()
    return [
        {
            "id": u.id,
            "username": u.username,
            "displayName": u.display_name or u.username,
            "role": u.role,
            "isActive": u.is_active,
            "createdAt": u.created_at.isoformat(),
        }
        for u in rows
    ]


@router.patch("/users/{user_id}")
def admin_toggle_user(
    user_id: str,
    body: UserStatusPatch,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(404, "找不到用户")
    if target.id == admin.id and not body.isActive:
        raise HTTPException(400, "不能停用当前登录的管理员账号")
    target.is_active = body.isActive
    db.commit()
    db.refresh(target)
    return {"id": target.id, "username": target.username, "isActive": target.is_active}


# ---------- 外部数据库连接管理 ----------


@router.get("/data-sources")
def admin_list_sources(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(DataSource).order_by(DataSource.created_at.desc())).all()
    return [_serialize_source(r) for r in rows]


@router.post("/data-sources", status_code=201)
def admin_create_source(
    body: DataSourceUpsertRequest,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if db.scalar(select(DataSource).where(DataSource.name == body.name.strip())):
        raise HTTPException(409, "数据源名称已存在")
    row = DataSource(
        name=body.name.strip(),
        db_type=body.dbType,
        host=body.host.strip(),
        port=body.port,
        database_name=body.databaseName.strip(),
        username=body.username.strip(),
        secret_env=body.secretEnv.strip(),
        secret_encrypted="" if body.secretEnv.strip() else encrypt_secret(body.password),
        is_active=body.isActive,
        created_by=admin.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _serialize_source(row)


@router.put("/data-sources/{source_id}")
def admin_update_source(
    source_id: str,
    body: DataSourceUpsertRequest,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.get(DataSource, source_id)
    if not row:
        raise HTTPException(404, "找不到数据源")
    row.name = body.name.strip()
    row.db_type = body.dbType
    row.host = body.host.strip()
    row.port = body.port
    row.database_name = body.databaseName.strip()
    row.username = body.username.strip()
    row.is_active = body.isActive
    if body.secretEnv.strip():
        row.secret_env = body.secretEnv.strip()
        row.secret_encrypted = ""
    elif body.password:
        row.secret_env = ""
        row.secret_encrypted = encrypt_secret(body.password)
    elif not body.keepSecret:
        row.secret_env = ""
        row.secret_encrypted = ""
    db.commit()
    db.refresh(row)
    return _serialize_source(row)


@router.delete("/data-sources/{source_id}")
def admin_delete_source(
    source_id: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.get(DataSource, source_id)
    if not row:
        raise HTTPException(404, "找不到数据源")
    deps = db.scalars(select(Dataset).where(Dataset.data_source_id == row.id)).all()
    if deps:
        raise HTTPException(409, "请先删除基于该数据源开放的数据集")
    db.delete(row)
    db.commit()
    return {"deleted": True}


@router.post("/data-sources/{source_id}/test")
def admin_test_source(
    source_id: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.get(DataSource, source_id)
    if not row:
        raise HTTPException(404, "找不到数据源")
    test_source_connection(row)
    return {"ok": True}


@router.get("/data-sources/{source_id}/tables")
def admin_list_source_tables(
    source_id: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.get(DataSource, source_id)
    if not row:
        raise HTTPException(404, "找不到数据源")
    return list_tables(row)


@router.get("/data-sources/{source_id}/tables/{table_name}/columns")
def admin_list_source_columns(
    source_id: str,
    table_name: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.get(DataSource, source_id)
    if not row:
        raise HTTPException(404, "找不到数据源")
    return list_columns(row, table_name)


# ---------- 系统开放数据集管理 ----------


@router.get("/datasets")
def admin_list_datasets(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(Dataset).where(Dataset.source_type == "external").order_by(Dataset.created_at.desc())
    ).all()
    return [serialize_dataset(r) for r in rows]


@router.post("/datasets", status_code=201)
def admin_create_dataset(
    body: SystemDatasetUpsertRequest,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    source = db.get(DataSource, body.dataSourceId)
    if not source:
        raise HTTPException(404, "找不到关联数据源")
    row = Dataset(
        name=body.name.strip(),
        description=body.description.strip(),
        source_type="external",
        owner_id=None,
        data_source_id=source.id,
        table_name=body.tableName.strip(),
        allowed_columns_json=body.allowedColumns,
        row_filters_json=body.rowFilters,
        schema_json=body.schemaMeta
        or [{"name": c, "type": "string", "enumHint": False} for c in body.allowedColumns],
        row_count=0,
        is_active=body.isActive,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return serialize_dataset(row)


@router.put("/datasets/{dataset_id}")
def admin_update_dataset(
    dataset_id: str,
    body: SystemDatasetUpsertRequest,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.get(Dataset, dataset_id)
    if not row or row.source_type != "external":
        raise HTTPException(404, "找不到系统数据集")
    row.name = body.name.strip()
    row.description = body.description.strip()
    row.data_source_id = body.dataSourceId
    row.table_name = body.tableName.strip()
    row.allowed_columns_json = body.allowedColumns
    row.row_filters_json = body.rowFilters
    if body.schemaMeta:
        row.schema_json = body.schemaMeta
    row.is_active = body.isActive
    db.commit()
    db.refresh(row)
    return serialize_dataset(row)


@router.delete("/datasets/{dataset_id}")
def admin_delete_dataset(
    dataset_id: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.get(Dataset, dataset_id)
    if not row or row.source_type != "external":
        raise HTTPException(404, "找不到系统数据集")
    db.delete(row)
    db.commit()
    return {"deleted": True}


# ---------- 系统模型管理 ----------


@router.get("/models")
def admin_list_models(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(AIModel).order_by(AIModel.created_at.desc())).all()
    return [_serialize_model(r) for r in rows]


@router.post("/models", status_code=201)
def admin_create_model(
    body: SystemModelUpsertRequest,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if db.scalar(select(AIModel).where(AIModel.name == body.name.strip())):
        raise HTTPException(409, "模型名称已存在")
    if body.isDefault:
        for other in db.scalars(select(AIModel).where(AIModel.is_default.is_(True))).all():
            other.is_default = False
    row = AIModel(
        name=body.name.strip(),
        base_url=str(body.baseUrl),
        model_name=body.model.strip(),
        api_key_encrypted="" if body.keyEnv else encrypt_secret(body.apiKey),
        key_env=body.keyEnv,
        timeout_seconds=body.timeout,
        is_default=body.isDefault,
        is_active=body.isActive,
        created_by=admin.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _serialize_model(row)


@router.put("/models/{model_id}")
def admin_update_model(
    model_id: str,
    body: SystemModelUpsertRequest,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.get(AIModel, model_id)
    if not row:
        raise HTTPException(404, "找不到系统模型")
    if body.isDefault:
        for other in db.scalars(
            select(AIModel).where(AIModel.is_default.is_(True), AIModel.id != model_id)
        ).all():
            other.is_default = False
    row.name = body.name.strip()
    row.base_url = str(body.baseUrl)
    row.model_name = body.model.strip()
    row.timeout_seconds = body.timeout
    row.is_default = body.isDefault
    row.is_active = body.isActive
    if body.apiKey:
        row.api_key_encrypted = encrypt_secret(body.apiKey)
        row.key_env = ""
    elif body.keyEnv:
        row.key_env = body.keyEnv
        row.api_key_encrypted = ""
    elif not body.keepKey:
        row.api_key_encrypted = ""
        row.key_env = ""
    db.commit()
    db.refresh(row)
    return _serialize_model(row)


@router.delete("/models/{model_id}")
def admin_delete_model(
    model_id: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.get(AIModel, model_id)
    if not row:
        raise HTTPException(404, "找不到系统模型")
    deps = db.scalars(select(PlatformAgent).where(PlatformAgent.model_id == model_id)).all()
    if deps:
        raise HTTPException(409, "请先解除智能体绑定")
    db.delete(row)
    db.commit()
    return {"deleted": True}


@router.post("/models/{model_id}/test")
async def admin_test_model(
    model_id: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """测试已保存系统模型的连通性与 JSON 输出能力，返回往返耗时（毫秒）。"""
    row = db.get(AIModel, model_id)
    if not row:
        raise HTTPException(404, "找不到系统模型")
    runtime_model = SimpleNamespace(
        baseUrl=row.base_url,
        model=row.model_name,
        apiKey=decrypt_secret(row.api_key_encrypted) if row.api_key_encrypted else "",
        keyEnv=row.key_env or "",
        timeout=row.timeout_seconds,
    )
    start = monotonic()
    result = await model_client.complete(
        runtime_model, [{"role": "user", "content": 'Return only JSON {"ok":true}'}]
    )
    if result.get("ok") is not True:
        raise HTTPException(502, "返回的 JSON 不符合测试约定")
    return {"ms": round((monotonic() - start) * 1000)}


# ---------- 内置智能体管理 ----------


@router.get("/agents")
def admin_list_builtin_agents(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(PlatformAgent)
        .where(PlatformAgent.is_builtin.is_(True))
        .order_by(PlatformAgent.created_at.desc())
    ).all()
    return [serialize_agent(r) for r in rows]


@router.post("/agents", status_code=201)
def admin_create_builtin_agent(
    body: AgentUpsertRequest,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    model_ref, model_id = resolve_model_ref(db, body.modelId)
    row = PlatformAgent(
        name=body.name.strip(),
        description=body.description.strip(),
        system_prompt=body.systemPrompt.strip(),
        knowledge_json=body.knowledge,
        field_aliases_json=body.fieldAliases,
        model_ref=model_ref,
        model_id=model_id,
        tools_json=body.tools,
        default_page_size=body.defaultPageSize,
        is_builtin=True,
        owner_id=None,
        is_active=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return serialize_agent(row)


@router.put("/agents/{agent_id}")
def admin_update_builtin_agent(
    agent_id: str,
    body: AgentUpsertRequest,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.get(PlatformAgent, agent_id)
    if not row or not row.is_builtin:
        raise HTTPException(404, "找不到内置智能体")
    model_ref, model_id = resolve_model_ref(db, body.modelId)
    row.name = body.name.strip()
    row.description = body.description.strip()
    row.system_prompt = body.systemPrompt.strip()
    row.knowledge_json = body.knowledge
    row.field_aliases_json = body.fieldAliases
    row.model_ref = model_ref
    row.model_id = model_id
    row.tools_json = body.tools
    row.default_page_size = body.defaultPageSize
    db.commit()
    db.refresh(row)
    return serialize_agent(row)


@router.delete("/agents/{agent_id}")
def admin_delete_builtin_agent(
    agent_id: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.get(PlatformAgent, agent_id)
    if not row or not row.is_builtin:
        raise HTTPException(404, "找不到内置智能体")
    db.delete(row)
    db.commit()
    return {"deleted": True}
