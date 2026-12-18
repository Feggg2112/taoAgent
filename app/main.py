from time import monotonic
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from . import config_store as store, model_client, planner
from .schemas import Agent, Model, RequestPlan

app=FastAPI(title="Agent Studio")
app.add_middleware(TrustedHostMiddleware,allowed_hosts=["localhost","127.0.0.1","testserver"])

@app.middleware("http")
async def local(request,call_next):
    response=await call_next(request)
    response.headers["Cache-Control"]="no-store"
    response.headers["Content-Security-Policy"]="default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; img-src 'self' data:"
    return response

def public(kind, item):
    if kind!="models":
        return item
    data=item.copy()
    data["hasApiKey"]=bool(data.pop("apiKey",None))
    return data

def resolve_key(data, saved_id):
    if saved_id and not data.apiKey and not data.keyEnv:
        saved=store.get("models",saved_id)
        if str(data.baseUrl)!=str(Model.model_validate({k:v for k,v in saved.items() if k!="id"}).baseUrl):
            raise HTTPException(400,"更换服务地址后请重新输入 API Key")
        data.apiKey=saved.get("apiKey","")
        if not data.apiKey:
            raise HTTPException(400,"请填写 API Key")
    if data.apiKey:
        data.keyEnv=""
    return data

def register(kind,schema):
    path="/api/"+kind

    @app.get(path)
    def listing():
        return [public(kind,item) for item in store.read(kind)]

    @app.post(path)
    def create(data:schema):
        return public(kind,store.save(kind,data))

    @app.put(path+"/{key}")
    def update(key:str,data:schema,keepKey:bool=False):
        with store.lock:
            if kind=="models" and keepKey:
                resolve_key(data,key)
            return public(kind,store.save(kind,data,key))

    @app.delete(path+"/{key}")
    def delete(key:str):
        return store.save(kind,key=key)

register("agents",Agent)
register("models",Model)

@app.post("/api/models/test")
async def test_connection(data:Model,savedId:str=""):
    resolve_key(data,savedId)
    start=monotonic()
    result=await model_client.complete(data,[{"role":"user","content":'Return only JSON {"ok":true}'}])
    if result.get("ok") is not True:
        raise HTTPException(502,"返回的 JSON 不符合测试约定")
    return {"ms":round((monotonic()-start)*1000)}

@app.post("/api/plan")
async def plan(data:RequestPlan):
    return await planner.plan(data)

app.mount("/",StaticFiles(directory=store.ROOT/"static",html=True))
