import json
import os
from pathlib import Path
from threading import RLock
from uuid import uuid4
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / "config"
lock = RLock()

def read(kind):
    if kind=="models" and not (DIRECTORY/"models.json").exists():
        return []
    return json.loads((DIRECTORY / f"{kind}.json").read_text("utf8"))[kind]

def get(kind, key):
    for item in read(kind):
        if item["id"] == key:
            return item
    raise HTTPException(404,"找不到配置，请刷新后重试")

def save(kind, body=None, key=None):
    with lock:
        items = read(kind)
        if key:
            items.remove(get(kind,key))
        if body is None:
            if kind=="models" and any(a["modelId"]==key for a in read("agents")):
                raise HTTPException(409,"请先解除智能体绑定")
            item = {"deleted":True}
        else:
            item = dict(body.model_dump(mode="json"), id=key or uuid4().hex)
            if kind=="agents" and body.modelId and body.modelId!="offline":
                get("models",body.modelId)
            if kind=="models" and body.isDefault:
                for other in items:
                    other["isDefault"]=False
            items.append(item)
        tmp = DIRECTORY / f"{kind}.tmp"
        tmp.write_text(json.dumps({kind:items},ensure_ascii=False,indent=2),"utf8")
        os.replace(tmp,DIRECTORY / f"{kind}.json")
        return item
