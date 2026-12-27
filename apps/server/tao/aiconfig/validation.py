"""模型供应商地址校验与 SSRF 防护。

保存供应商配置与 Worker 实际发起请求前均经过本模块：
- 仅允许 ``http`` / ``https`` 协议，拒绝携带账号密码的 URL；
- 私网、回环、链路本地、保留段及本机/内网单段主机名，必须命中部署方配置的
  ``settings.TAO_MODEL_PRIVATE_HOSTS`` 白名单，否则返回 422；
- 实际发起外网请求前开启 ``resolve_dns=True``，防范 DNS 重绑定到内网地址。
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Sequence
from urllib.parse import urlparse

from django.conf import settings

from tao.common.errors import Problem

#: 支持的模型供应商协议
PROTOCOLS = frozenset({"openai_compatible", "anthropic_messages", "gemini"})
#: 支持的推理强度档位
EFFORTS = frozenset({"off", "low", "medium", "high"})

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s")
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")
_LOCAL_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "host.docker.internal",
        "gateway.docker.internal",
        "metadata.google.internal",
    }
)


def validate_protocol(protocol: str) -> str:
    """校验供应商协议种类。"""
    if protocol not in PROTOCOLS:
        raise Problem("VALIDATION_FAILED", "不支持的模型供应商协议")
    return protocol


def validate_effort(effort: str) -> str:
    """校验推理强度档位。"""
    if effort not in EFFORTS:
        raise Problem("VALIDATION_FAILED", "不支持的推理强度档位")
    return effort


def validate_reasoning_levels(levels: Sequence[str] | None) -> list[str]:
    """校验并去重模型支持的推理档位列表。"""
    if not levels:
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in levels:
        validate_effort(item)
        if item not in seen:
            seen.add(item)
            cleaned.append(item)
    return cleaned


def _parse_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _is_non_global_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """判断 IP 是否属于私网、回环、链路本地、多播、未指定或保留地址。"""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def _normalize_allowlist() -> tuple[str, ...]:
    raw = getattr(settings, "TAO_MODEL_PRIVATE_HOSTS", ()) or ()
    return tuple(item.strip().lower().rstrip(".") for item in raw if item and item.strip())


def _host_in_allowlist(
    host: str,
    allowlist: Sequence[str],
    *,
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None,
) -> bool:
    """检查主机名或 IP 是否命中 ``TAO_MODEL_PRIVATE_HOSTS`` 白名单（支持精确匹配、CIDR 与通配后缀）。"""
    if not allowlist:
        return False
    parsed_ip = ip if ip is not None else _parse_ip(host)
    if isinstance(parsed_ip, ipaddress.IPv6Address) and parsed_ip.ipv4_mapped is not None:
        parsed_ip = parsed_ip.ipv4_mapped

    for entry in allowlist:
        if entry == host:
            return True
        if entry.startswith("*.") and host.endswith(entry[1:]) and len(host) > len(entry) - 1:
            return True
        if parsed_ip is not None:
            if "/" in entry:
                try:
                    net = ipaddress.ip_network(entry, strict=False)
                except ValueError:
                    continue
                if parsed_ip.version == net.version and parsed_ip in net:
                    return True
            else:
                entry_ip = _parse_ip(entry)
                if entry_ip is not None and entry_ip == parsed_ip:
                    return True
    return False


def _is_private_hostname(host: str) -> bool:
    """判断非 IP 字面量的主机名是否明显指向本机或内网服务。"""
    if host in _LOCAL_HOSTNAMES:
        return True
    if any(host.endswith(suffix) for suffix in _LOCAL_SUFFIXES):
        return True
    # 不含点号的单段主机名（如 ollama、vllm、db）均视为内网主机
    return "." not in host


def validate_provider_url(base_url: str, *, resolve_dns: bool = False) -> str:
    """校验模型供应商地址的协议、格式与 SSRF 白名单边界。

    Args:
        base_url: 管理员填写的供应商基础地址。
        resolve_dns: 为真时解析域名并复验全部解析结果均未指向白名单外的私网地址，
            用于 Worker 真正发出 HTTP 请求前防范 DNS 重绑定。

    Returns:
        去除首尾空白与末尾多余斜杠后的规范地址。

    Raises:
        Problem: 协议不合法、格式错误或私网地址不在白名单时抛 ``VALIDATION_FAILED``；
            ``resolve_dns=True`` 且域名无法解析时抛 ``MODEL_UNAVAILABLE``。
    """
    cleaned = (base_url or "").strip()
    if (
        not cleaned
        or len(cleaned) > 500
        or _CONTROL_RE.search(cleaned)
        or _WHITESPACE_RE.search(cleaned)
    ):
        raise Problem("VALIDATION_FAILED", "供应商地址格式不正确")

    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise Problem("VALIDATION_FAILED", "供应商地址仅支持 http 或 https 协议")
    if parsed.username is not None or parsed.password is not None:
        raise Problem("VALIDATION_FAILED", "供应商地址不能包含认证凭据")
    try:
        port = parsed.port
    except ValueError:
        raise Problem("VALIDATION_FAILED", "供应商地址端口不正确") from None
    if port is not None and not (1 <= port <= 65535):
        raise Problem("VALIDATION_FAILED", "供应商地址端口超出有效范围")

    raw_host = parsed.hostname
    if not raw_host:
        raise Problem("VALIDATION_FAILED", "供应商地址缺少主机名")
    host = raw_host.strip().lower().rstrip(".")
    if not host:
        raise Problem("VALIDATION_FAILED", "供应商地址缺少主机名")

    allowlist = _normalize_allowlist()
    ip_literal = _parse_ip(host)
    if ip_literal is not None:
        if _is_non_global_ip(ip_literal) and not _host_in_allowlist(host, allowlist, ip=ip_literal):
            raise Problem("VALIDATION_FAILED", "私网或本机地址必须先加入部署白名单")
        return cleaned.rstrip("/")

    if _is_private_hostname(host):
        if not _host_in_allowlist(host, allowlist):
            raise Problem("VALIDATION_FAILED", "私网或本机地址必须先加入部署白名单")
        return cleaned.rstrip("/")

    if resolve_dns and not _host_in_allowlist(host, allowlist):
        target_port = port or (443 if scheme == "https" else 80)
        try:
            infos = socket.getaddrinfo(host, target_port, type=socket.SOCK_STREAM)
        except OSError:
            raise Problem("MODEL_UNAVAILABLE", "无法解析模型供应商主机地址") from None
        for info in infos:
            addr = info[4][0]
            resolved_ip = _parse_ip(addr)
            if resolved_ip is not None and _is_non_global_ip(resolved_ip):
                if not _host_in_allowlist(addr, allowlist, ip=resolved_ip):
                    raise Problem("VALIDATION_FAILED", "目标地址解析到未授权的私网地址")

    return cleaned.rstrip("/")
