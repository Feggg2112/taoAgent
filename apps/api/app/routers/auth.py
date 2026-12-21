"""用户认证与账号级主题偏好路由。"""

from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..security import (
    SESSION_COOKIE_NAME,
    decode_token,
    get_current_user,
    hash_password,
    issue_token,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    """用户自助注册请求。"""

    username: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=6, max_length=128)
    displayName: str = Field(default="", max_length=128)


class LoginRequest(BaseModel):
    """用户登录请求。"""

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class ThemeUpdateRequest(BaseModel):
    """账号级双维主题偏好更新请求。"""

    accent: Literal["violet", "blue", "emerald", "amber"]
    appearance: Literal["light", "dark", "system"]


def _serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "displayName": user.display_name or user.username,
        "role": user.role,
        "isActive": user.is_active,
        "themeAccent": user.theme_accent,
        "themeAppearance": user.theme_appearance,
    }


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        path="/",
    )


@router.post("/register", status_code=201)
def register(body: RegisterRequest, response: Response, db: Session = Depends(get_db)):
    """注册新普通用户并签发登录会话（默认角色固定为 ``user``）。"""
    exists = db.scalar(select(User).where(User.username == body.username))
    if exists:
        raise HTTPException(409, "用户名已存在")
    user = User(
        username=body.username,
        display_name=body.displayName.strip() or body.username,
        password_hash=hash_password(body.password),
        role="user",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = issue_token(user)
    _set_session_cookie(response, token)
    return {"token": token, "user": _serialize_user(user)}


@router.post("/login")
def login(body: LoginRequest, response: Response, db: Session = Depends(get_db)):
    """校验账号密码并签发会话；已停用账号拒绝登录。"""
    user = db.scalar(select(User).where(User.username == body.username))
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "用户名或密码错误")
    if not user.is_active:
        raise HTTPException(403, "账号已被停用，请联系管理员")
    token = issue_token(user)
    _set_session_cookie(response, token)
    return {"token": token, "user": _serialize_user(user)}


@router.post("/logout")
def logout(response: Response):
    """清除会话 Cookie。"""
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/session")
def get_session_status(
    request: Request,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """无异常登录态探测（始终返回 HTTP 200），避免未登录首次进入页面在控制台产生 401 红字。"""
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token:
        token = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
    if not token:
        return {"authenticated": False, "user": None, "reason": None}
    try:
        payload = decode_token(token)
    except HTTPException:
        return {"authenticated": False, "user": None, "reason": "expired"}
    user = db.get(User, str(payload.get("sub", "")))
    if not user:
        return {"authenticated": False, "user": None, "reason": "invalid"}
    if not user.is_active:
        return {"authenticated": False, "user": None, "reason": "disabled"}
    return {"authenticated": True, "user": _serialize_user(user), "reason": None}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    """返回当前登录用户信息与账号主题偏好。"""
    return _serialize_user(user)


@router.put("/me/theme")
def update_theme(
    body: ThemeUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """保存当前账号的双维主题偏好（与其他账号隔离）。"""
    user.theme_accent = body.accent
    user.theme_appearance = body.appearance
    db.commit()
    db.refresh(user)
    return _serialize_user(user)
