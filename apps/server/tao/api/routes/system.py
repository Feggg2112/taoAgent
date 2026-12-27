"""系统状态。前端据此提示助手是否可用，不影响读页入口。"""

from datetime import datetime

from ninja import Router

from tao.aiconfig.models import ModelEntry
from tao.api.schemas.common import ApiModel
from tao.common.db import rows

router = Router(tags=["system"])


class WorkerStatus(ApiModel):
    """Worker 是否在线。超过 30 秒没有心跳视为离线。"""

    online: bool
    last_seen_at: datetime | None


class ModelStatus(ApiModel):
    """默认模型是否可用。``reason`` 说明不可用的原因代码。"""

    available: bool
    reason: str | None


class PageStatus(ApiModel):
    """读页是否可用。只要能返回这个响应，读页就可用。"""

    available: bool


class SystemStatus(ApiModel):
    """系统状态。"""

    worker: WorkerStatus
    model: ModelStatus
    pages: PageStatus


@router.get(
    "/system/status",
    operation_id="get_system_status",
    response=SystemStatus,
    summary="Worker 与默认模型是否可用",
)
def system_status(request):
    """只读平台库，不访问模型。"""
    beat = rows(
        "SELECT max(last_seen_at) AS at, coalesce(max(last_seen_at) > now() - interval '30 seconds', false)"
        " AS online FROM worker_heartbeat"
    )[0]
    default = (
        ModelEntry.objects.select_related("provider")
        .filter(is_default=True, is_enabled=True)
        .first()
    )
    reason = None
    if default is None:
        reason = "NO_ENABLED_MODEL"
    elif not default.provider.is_enabled:
        reason = "PROVIDER_DISABLED"
    return {
        "worker": {"online": beat["online"], "last_seen_at": beat["at"]},
        "model": {"available": reason is None, "reason": reason},
        "pages": {"available": True},
    }
