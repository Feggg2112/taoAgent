"""鉴权安全模块：scrypt 密码哈希、HMAC 会话令牌、停用即时失效、凭据加密与初始数据引导。"""

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from typing import Any

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config_store, settings
from .db import get_db
from .models import AIModel, PlatformAgent, User

logger = logging.getLogger(__name__)
SESSION_COOKIE_NAME = "agent_studio_session"


def hash_password(password: str) -> str:
    """使用 Python 标准库 scrypt 生成带随机盐的密码哈希。"""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${base64.urlsafe_b64encode(salt).decode()}${base64.urlsafe_b64encode(derived).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """恒定时间校验明文密码与 scrypt 哈希。"""
    try:
        scheme, salt_b64, hash_b64 = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = base64.urlsafe_b64decode(salt_b64.encode())
        expected = base64.urlsafe_b64decode(hash_b64.encode())
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _secret_key() -> bytes:
    """从 ``AUTH_SECRET`` 派生固定 32 字节密钥。"""
    return hashlib.sha256(settings.get_auth_secret().encode("utf-8")).digest()


def encrypt_secret(plain: str) -> str:
    """对外部数据库密码/模型 API Key 做 HMAC 流加密并 Base64 编码（避免明文落库）。"""
    if not plain:
        return ""
    nonce = secrets.token_bytes(16)
    key = _secret_key()
    raw = plain.encode("utf-8")
    stream = bytearray()
    counter = 0
    while len(stream) < len(raw):
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        stream.extend(block)
        counter += 1
    cipher = bytes(a ^ b for a, b in zip(raw, stream))
    tag = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + tag + cipher).decode()


def decrypt_secret(encoded: str) -> str:
    """解密并校验由 ``encrypt_secret`` 生成的密文。"""
    if not encoded:
        return ""
    data = base64.urlsafe_b64decode(encoded.encode())
    nonce, tag, cipher = data[:16], data[16:48], data[48:]
    key = _secret_key()
    expected = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("凭据校验失败，请检查 AUTH_SECRET 配置")
    stream = bytearray()
    counter = 0
    while len(stream) < len(cipher):
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        stream.extend(block)
        counter += 1
    return bytes(a ^ b for a, b in zip(cipher, stream)).decode("utf-8")


def issue_token(user: User) -> str:
    """签发带过期时间的 HMAC-SHA256 会话令牌。"""
    now = int(time.time())
    payload = {
        "sub": user.id,
        "role": user.role,
        "iat": now,
        "exp": now + settings.get_session_ttl_seconds(),
    }
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).rstrip(
        b"="
    )
    sig = hmac.new(_secret_key(), body, hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=")
    return f"{body.decode()}.{sig_b64.decode()}"


def decode_token(token: str) -> dict[str, Any]:
    """校验签名与有效期并解析载荷。"""
    try:
        body_str, sig_str = token.split(".", 1)
        body = body_str.encode()
        expected = hmac.new(_secret_key(), body, hashlib.sha256).digest()
        pad_sig = sig_str + "=" * (-len(sig_str) % 4)
        actual = base64.urlsafe_b64decode(pad_sig.encode())
        if not hmac.compare_digest(expected, actual):
            raise HTTPException(401, "登录态无效，请重新登录")
        pad_body = body_str + "=" * (-len(body_str) % 4)
        payload = json.loads(base64.urlsafe_b64decode(pad_body.encode()).decode())
        if int(payload.get("exp", 0)) < int(time.time()):
            raise HTTPException(401, "登录已过期，请重新登录")
        return payload
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(401, "登录态无效，请重新登录") from exc


def _extract_token(request: Request, authorization: str | None) -> str:
    """优先从 Authorization Bearer 提取令牌，其次读取 HttpOnly Cookie。"""
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
    if cookie_token:
        return cookie_token
    raise HTTPException(401, "请先登录")


def get_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    """解析当前登录用户并实时查库校验启用状态（停用后已有会话立即失效）。"""
    token = _extract_token(request, authorization)
    payload = decode_token(token)
    user = db.get(User, payload.get("sub", ""))
    if not user:
        raise HTTPException(401, "账号不存在或已移除，请重新登录")
    if not user.is_active:
        raise HTTPException(403, "账号已被停用，请联系管理员")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    """校验当前用户为管理员角色。"""
    if user.role != "admin":
        raise HTTPException(403, "仅管理员可执行此操作")
    return user


def bootstrap_admin(db: Session) -> User | None:
    """按环境变量 ``ADMIN_USERNAME`` / ``ADMIN_PASSWORD`` 幂等初始化首位管理员。"""
    username = os.getenv("ADMIN_USERNAME", "").strip()
    password = os.getenv("ADMIN_PASSWORD", "")
    if not username or not password:
        logger.info("未配置 ADMIN_USERNAME / ADMIN_PASSWORD，跳过自动初始化管理员。")
        return None
    existing = db.scalar(select(User).where(User.username == username))
    if existing:
        if existing.role != "admin":
            existing.role = "admin"
            db.commit()
        return existing
    admin = User(
        username=username,
        display_name=username,
        password_hash=hash_password(password),
        role="admin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    logger.info("已初始化管理员账号：%s", username)
    return admin


def migrate_legacy_config(db: Session, admin_id: str | None = None) -> dict[str, int]:
    """将旧本地 ``config/models.json`` 与 ``config/agents.json`` 幂等迁移为系统记录。

    迁移规则：模型密钥加密落库且不对外回显；旧智能体标记为 ``is_builtin=True``，
    仅管理员可修改，不会自动公开旧配置中的敏感凭据。
    """
    imported_models = 0
    imported_agents = 0
    legacy_model_map: dict[str, str] = {}

    try:
        legacy_models = config_store.read("models")
    except FileNotFoundError:
        legacy_models = []

    for m in legacy_models:
        name = str(m.get("name", "")).strip()
        if not name:
            continue
        existing = db.scalar(select(AIModel).where(AIModel.name == name))
        if existing:
            legacy_model_map[str(m.get("id", ""))] = existing.id
            continue
        row = AIModel(
            name=name,
            base_url=str(m.get("baseUrl", "")),
            model_name=str(m.get("model", "")),
            api_key_encrypted=encrypt_secret(str(m.get("apiKey", ""))),
            key_env=str(m.get("keyEnv", "")),
            timeout_seconds=int(m.get("timeout", 45)),
            is_default=bool(m.get("isDefault", False)),
            is_active=True,
            created_by=admin_id,
        )
        db.add(row)
        db.flush()
        legacy_model_map[str(m.get("id", ""))] = row.id
        imported_models += 1

    try:
        legacy_agents = config_store.read("agents")
    except FileNotFoundError:
        legacy_agents = []

    for a in legacy_agents:
        name = str(a.get("name", "")).strip()
        if not name:
            continue
        existing = db.scalar(
            select(PlatformAgent).where(
                PlatformAgent.name == name, PlatformAgent.is_builtin.is_(True)
            )
        )
        if existing:
            continue
        raw_model_id = str(a.get("modelId", ""))
        mapped_model_id = legacy_model_map.get(raw_model_id) if raw_model_id else None
        model_ref = "offline" if raw_model_id == "offline" else (mapped_model_id or "")
        agent_row = PlatformAgent(
            name=name,
            description=str(a.get("description", "")),
            system_prompt=str(a.get("systemPrompt", "")),
            knowledge_json=list(a.get("knowledge", [])),
            field_aliases_json=dict(a.get("fieldAliases", {})),
            model_ref=model_ref,
            model_id=mapped_model_id,
            tools_json=[],
            default_page_size=int(a.get("defaultPageSize", 20)),
            is_builtin=True,
            owner_id=None,
            is_active=True,
        )
        db.add(agent_row)
        imported_agents += 1

    if imported_models or imported_agents:
        db.commit()
    return {"models": imported_models, "agents": imported_agents}
