"""本地 JSON 配置存储模块，负责智能体与模型配置的线程安全读写与原子持久化。"""

import json
import os
from pathlib import Path
from threading import RLock
from uuid import uuid4

from fastapi import HTTPException


def _default_directory() -> Path:
    """解析配置目录：优先使用环境变量 ``AGENT_STUDIO_CONFIG_DIR``，否则向上查找 ``config/``。"""
    configured = os.getenv("AGENT_STUDIO_CONFIG_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    here = Path(__file__).resolve()
    for parent in (here.parents[1], *here.parents[2:4]):
        candidate = parent / "config"
        if candidate.is_dir():
            return candidate
    return here.parents[1] / "config"


DIRECTORY = _default_directory()
# 使用可重入锁：save() 内部调用 get()/read()，并保护读-改-写原子性
lock = RLock()


def read(kind: str):
    """读取指定类型配置列表；模型配置文件尚未创建时返回空列表。"""
    if kind == "models" and not (DIRECTORY / "models.json").exists():
        return []
    return json.loads((DIRECTORY / f"{kind}.json").read_text("utf8"))[kind]


def get(kind: str, key: str):
    """按 ID 获取单条配置，不存在时抛出 404。"""
    for item in read(kind):
        if item["id"] == key:
            return item
    raise HTTPException(404, "找不到配置，请刷新后重试")


def save(kind: str, body=None, key: str | None = None):
    """新增、更新或删除指定配置项，并以临时文件原子替换写回磁盘。

    Args:
        kind: 配置集合名称，支持 ``models`` 与 ``agents``。
        body: 校验后的 Pydantic 配置对象；为 ``None`` 时表示删除 ``key`` 对应记录。
        key: 目标记录 ID；新增时传 ``None`` 并生成随机十六进制 ID。

    Returns:
        保存后的配置字典，或删除确认对象 ``{"deleted": True}``。

    Raises:
        HTTPException: 目标记录不存在（404）或删除仍被智能体绑定的模型（409）时抛出。
    """
    with lock:
        items = read(kind)
        if key:
            items.remove(get(kind, key))
        if body is None:
            if kind == "models" and any(a["modelId"] == key for a in read("agents")):
                raise HTTPException(409, "请先解除智能体绑定")
            item = {"deleted": True}
        else:
            item = dict(body.model_dump(mode="json"), id=key or uuid4().hex)
            # 绑定具体模型时校验目标存在；"offline" 与空字符串分别表示强制离线和跟随默认
            if kind == "agents" and body.modelId and body.modelId != "offline":
                get("models", body.modelId)
            # 同一时刻仅允许一个默认模型
            if kind == "models" and body.isDefault:
                for other in items:
                    other["isDefault"] = False
            items.append(item)
        DIRECTORY.mkdir(parents=True, exist_ok=True)
        # 先写临时文件再 os.replace，避免进程中断导致 JSON 截断损坏
        tmp = DIRECTORY / f"{kind}.tmp"
        tmp.write_text(json.dumps({kind: items}, ensure_ascii=False, indent=2), "utf8")
        os.replace(tmp, DIRECTORY / f"{kind}.json")
        return item
