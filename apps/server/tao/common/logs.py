"""日志格式。只记编号、耗时、行数和错误代码，不记凭据、正文、查询结果和检索词。"""

import json
import logging
from datetime import UTC, datetime

from tao.common.context import request_id

_STANDARD = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message", "asctime", "request_id", "taskName",
}  # fmt: skip


class RequestIdFilter(logging.Filter):
    """给每条日志补上当前请求编号。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id.get()
        return True


class JsonFormatter(logging.Formatter):
    """一行一个 JSON。异常只写类型和代码位置，不写异常文字，因为驱动报错会带出语句和数值。"""

    def format(self, record: logging.LogRecord) -> str:
        out = {
            "at": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        out.update({k: v for k, v in record.__dict__.items() if k not in _STANDARD})
        if record.exc_info and record.exc_info[0]:
            out["error_type"] = record.exc_info[0].__name__
            frames = []
            tb = record.exc_info[2]
            while tb:
                code = tb.tb_frame.f_code
                if "/tao/" in code.co_filename:
                    frames.append(f"{code.co_filename.split('/tao/')[-1]}:{tb.tb_lineno}")
                tb = tb.tb_next
            out["trace"] = frames[-8:]
        return json.dumps(out, ensure_ascii=False, default=str)
