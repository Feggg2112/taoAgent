"""受限子进程运行器：在独立进程中执行文件解析与前 5 行现场预览。

子进程特点：
- 不继承平台密钥、数据库密码等环境变量，不初始化 Django；
- 设置内存、CPU 与单文件大小资源上限（``RLIMIT_AS`` / ``RLIMIT_CPU`` / ``RLIMIT_FSIZE``）
  及墙钟超时，防止畸形压缩包或超大文件拖垮 Web/Worker 进程。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tao.sources.files import PARSER_VERSION
from tao.sources.structure import RawField, RawStructure, RawTable

log = logging.getLogger("tao.sources")

#: 子进程虚拟地址空间上限（2 GiB：足够 PyArrow + Calamine 正常解析 50 MiB 文件，阻断内存炸弹）
_SUBPROCESS_MEM_BYTES = 2 * 1024 * 1024 * 1024
#: 子进程最大写出单文件上限（600 MiB）
_SUBPROCESS_FSIZE_BYTES = 600 * 1024 * 1024
#: 解析墙钟超时（秒）
_PARSE_TIMEOUT_S = 120
#: 现场预览超时（秒）
_PREVIEW_TIMEOUT_S = 15

#: 仅保留解析必需的最小环境变量，不向子进程传递数据库密码、主密钥等敏感项
_SAFE_ENV_KEYS = ("PATH", "PYTHONPATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR", "HOME")


@dataclass(frozen=True, slots=True)
class ParseResult:
    """一次受限子进程解析的结果摘要（不含任何业务行数据）。"""

    failure_code: str | None
    parser_version: str
    structure: RawStructure | None
    row_count: int | None
    csv: dict[str, Any] | None
    problems: list[dict[str, Any]]
    notices: list[dict[str, Any]]
    totals: dict[str, dict[str, str]]
    coverage: dict[str, dict[str, dict[str, str]]]


def _clean_env() -> dict[str, str]:
    """构造最小化且包含 ``apps/server`` 搜索路径的子进程环境。"""
    env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
    server_root = str(Path(__file__).resolve().parents[3])
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{server_root}{os.pathsep}{existing}" if existing else server_root
    # 限制 PyArrow 内部线程池规模，避免受限内存下过多线程预占虚拟地址空间
    env["OMP_NUM_THREADS"] = "1"
    if os.name == "nt":
        env.update(SystemRoot=os.environ["SystemRoot"], PYTHONUTF8="1")
    return env


def _make_preexec(cpu_limit_s: int):
    """生成 POSIX 子进程资源限制钩子。"""

    # Windows 没有 POSIX 资源上限，仍用独立进程和墙钟超时。
    if os.name == "nt":
        return None
    import resource

    def _apply_limits() -> None:
        for res_name, limit_val in (
            ("RLIMIT_AS", _SUBPROCESS_MEM_BYTES),
            ("RLIMIT_CPU", cpu_limit_s),
            ("RLIMIT_FSIZE", _SUBPROCESS_FSIZE_BYTES),
        ):
            res = getattr(resource, res_name, None)
            if res is None:
                continue
            try:
                _, hard = resource.getrlimit(res)
                target = limit_val if hard == resource.RLIM_INFINITY else min(limit_val, hard)
                resource.setrlimit(res, (target, target))
            except (OSError, ValueError):
                # 部分宿主环境（如 macOS）不支持收紧 RLIMIT_AS，继续应用其余限制
                continue

    return _apply_limits


def _run_subprocess(payload: dict[str, Any], *, timeout_s: int) -> dict[str, Any] | None:
    """启动 ``python -m tao.sources.files.parser`` 并解析 JSON 标准输出。"""
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "tao.sources.files.parser"],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_s,
            env=_clean_env(),
            preexec_fn=_make_preexec(timeout_s),
            check=False,
        )
    except subprocess.TimeoutExpired:
        log.warning("file_parse_subprocess_timeout", extra={"timeout_s": timeout_s})
        return None
    except OSError as exc:
        log.warning("file_parse_subprocess_error", extra={"error_type": type(exc).__name__})
        return None

    if proc.returncode != 0:
        log.warning(
            "file_parse_subprocess_failed",
            extra={"returncode": proc.returncode},
        )
        return None

    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        log.warning("file_parse_subprocess_bad_output")
        return None


def _to_raw_structure(tables_data: list[dict[str, Any]]) -> RawStructure:
    tables = tuple(
        RawTable(
            schema=t.get("schema", ""),
            name=t["name"],
            display_name=t.get("display_name"),
            fields=tuple(
                RawField(
                    name=f["name"],
                    data_type=f["data_type"],
                    physical_type=f["physical_type"],
                    precision=f.get("precision"),
                    scale=f.get("scale"),
                    nullable=bool(f.get("nullable", True)),
                    time_basis=f.get("time_basis"),
                )
                for f in t["fields"]
            ),
        )
        for t in tables_data
    )
    return RawStructure(tables=tables)


def parse_file(
    *,
    raw_path: Path,
    file_format: str,
    output_dir: Path,
    parse_config: dict[str, Any] | None = None,
    expected_types: Mapping[tuple[str | None, str], str] | None = None,
    original_name: str | None = None,
    timezone: str = "Asia/Shanghai",
    timeout_s: int = _PARSE_TIMEOUT_S,
) -> ParseResult:
    """在受限子进程中完整解析文件并原子写入 Parquet 目录。"""
    tmp_dir = output_dir.parent / f".{output_dir.name}.part"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    payload = {
        "input_path": str(raw_path),
        "format": file_format,
        "output_dir": str(tmp_dir),
        "parse_config": dict(parse_config or {}),
        "expected_types": [
            {"sheet": sheet, "column": col, "type": dtype}
            for (sheet, col), dtype in (expected_types or {}).items()
        ],
        "original_name": original_name or raw_path.name,
        "timezone": timezone,
        "preview_only": False,
    }
    raw_out = _run_subprocess(payload, timeout_s=timeout_s)
    if raw_out is None:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return ParseResult(
            failure_code="FILE_UNREADABLE",
            parser_version=PARSER_VERSION,
            structure=None,
            row_count=None,
            csv=None,
            problems=[],
            notices=[],
            totals={},
            coverage={},
        )

    failure_code = raw_out.get("failure_code")
    if failure_code is not None:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return ParseResult(
            failure_code=failure_code,
            parser_version=raw_out.get("parser_version") or PARSER_VERSION,
            structure=None,
            row_count=None,
            csv=raw_out.get("csv"),
            problems=list(raw_out.get("problems") or []),
            notices=list(raw_out.get("notices") or []),
            totals={},
            coverage={},
        )

    # 原子切换临时目录到正式输出目录
    if output_dir.exists():
        shutil.rmtree(output_dir, ignore_errors=True)
    os.replace(tmp_dir, output_dir)

    return ParseResult(
        failure_code=None,
        parser_version=raw_out.get("parser_version") or PARSER_VERSION,
        structure=_to_raw_structure(raw_out.get("tables") or []),
        row_count=raw_out.get("row_count"),
        csv=raw_out.get("csv"),
        problems=list(raw_out.get("problems") or []),
        notices=list(raw_out.get("notices") or []),
        totals=dict(raw_out.get("totals") or {}),
        coverage=dict(raw_out.get("coverage") or {}),
    )


def read_preview(
    *,
    raw_path: Path,
    file_format: str,
    parse_config: dict[str, Any] | None = None,
    timeout_s: int = _PREVIEW_TIMEOUT_S,
) -> list[dict[str, Any]]:
    """在受限子进程中现场读取前 5 行纯文本预览（绝不入库）。"""
    if not raw_path.is_file():
        return []
    payload = {
        "input_path": str(raw_path),
        "format": file_format,
        "output_dir": None,
        "parse_config": dict(parse_config or {}),
        "expected_types": [],
        "original_name": raw_path.name,
        "preview_only": True,
    }
    raw_out = _run_subprocess(payload, timeout_s=timeout_s)
    if raw_out is None:
        return []
    return list(raw_out.get("preview") or [])
