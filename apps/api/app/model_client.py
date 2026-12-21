"""OpenAI 兼容模型客户端，负责鉴权装配、JSON 输出模式回退与异常状态映射。"""

import json
import os

import httpx
from fastapi import HTTPException


async def complete(model, messages):
    """调用 ``/chat/completions`` 接口并解析返回的 JSON 对象。

    Args:
        model: 模型配置对象（含 ``baseUrl``、``model``、密钥与超时秒数）。
        messages: OpenAI 对话格式消息列表。

    Returns:
        模型返回的 JSON 字典对象。

    Raises:
        HTTPException: 环境变量缺失（400）、模型超时（504）、网络/状态码或 JSON 解析失败（502）时抛出。
    """
    headers = {}
    key = model.apiKey
    if not key and model.keyEnv:
        key = os.getenv(model.keyEnv)
        if not key:
            raise HTTPException(400, "服务端未设置密钥环境变量 " + model.keyEnv)
    if key:
        headers["Authorization"] = "Bearer " + key
    body = {
        "model": model.model,
        "messages": messages,
        "response_format": {"type": "json_object"},
    }
    url = str(model.baseUrl).rstrip("/") + "/chat/completions"
    try:
        async with httpx.AsyncClient(timeout=model.timeout) as client:
            response = await client.post(url, json=body, headers=headers)
            reason = response.text.lower()
            # 部分兼容服务不支持 response_format，检测到明确拒绝后去掉该字段重试一次
            if (
                response.status_code in (400, 422)
                and "response_format" in reason
                and any(
                    x in reason
                    for x in ("unsupported", "not support", "not allowed", "unknown", "不支持")
                )
            ):
                body.pop("response_format")
                response = await client.post(url, json=body, headers=headers)
            response.raise_for_status()
            raw = response.json()["choices"][0]["message"]["content"].strip()
            # 兼容模型在 JSON 外层包裹 Markdown 代码块的情况
            result = json.loads(raw.removeprefix("```json").removeprefix("```").removesuffix("```"))
            if not isinstance(result, dict):
                raise ValueError
            return result
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            502, f"模型返回 HTTP {e.response.status_code}，请检查地址、授权和模型名称"
        ) from e
    except httpx.TimeoutException as e:
        raise HTTPException(504, "模型请求超时") from e
    except httpx.RequestError as e:
        raise HTTPException(502, "无法连接模型服务，请检查 Base URL 和网络") from e
    except (ValueError, KeyError, AttributeError, IndexError, TypeError) as e:
        raise HTTPException(502, "模型未返回有效的 JSON 对象") from e
