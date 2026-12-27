"""时钟。技术时间用数据库的 now()，只有“本月”一类的业务时间从这里取。"""

import os
from datetime import UTC, datetime
from zoneinfo import ZoneInfo


def now() -> datetime:
    """当前时间，带 UTC 时区。"""
    return datetime.now(UTC)


def business_now(timezone: str) -> datetime:
    """业务时区的当前时间，不带偏移，用来解析相对时间。

    验收和演示要把参考日期固定下来，此时由部署配置 ``TAO_BUSINESS_NOW`` 提供，
    写法如 ``2026-12-26T12:00:00``。它不影响到期、限速等技术时间。
    """
    fixed = os.environ.get("TAO_BUSINESS_NOW")
    if fixed:
        return datetime.fromisoformat(fixed).replace(tzinfo=None)
    return datetime.now(ZoneInfo(timezone)).replace(tzinfo=None)
