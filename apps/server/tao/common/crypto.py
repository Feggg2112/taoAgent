"""凭据加密与摘要。

源库密码、模型密钥和分享链接的密钥都用 AES-256-GCM 加密，主密钥由部署环境注入，
不进代码库、数据库和日志。``key_version`` 用于轮换：新写入用当前密钥，旧密文仍可解开。
"""

import base64
import hashlib
import hmac
import json
import os
from dataclasses import dataclass
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings


@dataclass(frozen=True, slots=True)
class Sealed:
    """一段密文，三个字段一起存库。"""

    ciphertext: bytes
    nonce: bytes
    key_version: str


@lru_cache(maxsize=1)
def _keyring() -> tuple[str, dict[str, bytes]]:
    """读取主密钥文件：``{"current": "k1", "keys": {"k1": "<base64，32 字节>"}}``。"""
    with open(settings.TAO_MASTER_KEYS_FILE, encoding="utf-8") as f:
        raw = json.load(f)
    keys = {name: base64.b64decode(value) for name, value in raw["keys"].items()}
    if raw["current"] not in keys or any(len(k) != 32 for k in keys.values()):
        raise RuntimeError("主密钥文件不完整：current 必须存在，且每个密钥为 32 字节")
    return raw["current"], keys


def seal(plaintext: bytes, *, aad: bytes) -> Sealed:
    """加密。``aad`` 传所属对象的编号，密文换到别的对象会解密失败。"""
    version, keys = _keyring()
    nonce = os.urandom(12)
    return Sealed(AESGCM(keys[version]).encrypt(nonce, plaintext, aad), nonce, version)


def unseal(ciphertext: bytes, nonce: bytes, key_version: str, *, aad: bytes) -> bytes:
    """解密。密钥缺失或密文被移动、改动时抛 ``ValueError``，错误信息不含内容。"""
    _, keys = _keyring()
    key = keys.get(key_version)
    if key is None:
        raise ValueError("找不到对应版本的主密钥")
    try:
        return AESGCM(key).decrypt(bytes(nonce), bytes(ciphertext), aad)
    except InvalidTag:
        raise ValueError("密文校验失败") from None


def keyed_digest(purpose: str, text: str) -> bytes:
    """带密钥的摘要，用于限速对象、访问者标识等不能存原文的内容。"""
    _, keys = _keyring()
    # 摘要要在轮换主密钥后保持不变才能继续计数，所以固定取编号最小的一把派生
    root = keys[min(keys)]
    return hmac.new(root, f"{purpose}\0{text}".encode(), hashlib.sha256).digest()


def sha256_hex(data: bytes) -> str:
    """内容摘要，用于文件和幂等请求的比对。"""
    return hashlib.sha256(data).hexdigest()
