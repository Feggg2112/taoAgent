import json
import os
import httpx
from fastapi import HTTPException

async def complete(model,messages):
    headers={}
    key=model.apiKey
    if not key and model.keyEnv:
        key=os.getenv(model.keyEnv)
        if not key:
            raise HTTPException(400,"服务端未设置密钥环境变量 "+model.keyEnv)
    if key:
        headers["Authorization"]="Bearer "+key
    body={"model":model.model,"messages":messages,"response_format":{"type":"json_object"}}
    url=str(model.baseUrl).rstrip("/")+"/chat/completions"
    try:
        async with httpx.AsyncClient(timeout=model.timeout) as client:
            response=await client.post(url,json=body,headers=headers)
            reason=response.text.lower()
            if response.status_code in (400,422) and "response_format" in reason and any(
                x in reason for x in ("unsupported","not support","not allowed","unknown","不支持")
            ):
                body.pop("response_format")
                response=await client.post(url,json=body,headers=headers)
            response.raise_for_status()
            raw=response.json()["choices"][0]["message"]["content"].strip()
            result=json.loads(raw.removeprefix("\u0060\u0060\u0060json").removeprefix("\u0060\u0060\u0060").removesuffix("\u0060\u0060\u0060"))
            if not isinstance(result,dict):
                raise ValueError
            return result
    except httpx.HTTPStatusError as e:
        raise HTTPException(502,f"模型返回 HTTP {e.response.status_code}，请检查地址、授权和模型名称")
    except httpx.TimeoutException:
        raise HTTPException(504,"模型请求超时")
    except httpx.RequestError:
        raise HTTPException(502,"无法连接模型服务，请检查 Base URL 和网络")
    except (ValueError,KeyError,AttributeError,IndexError,TypeError):
        raise HTTPException(502,"模型未返回有效的 JSON 对象")
