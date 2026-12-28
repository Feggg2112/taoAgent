"""操作审计。只追加，与业务写入在同一个事务里。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from tao.audit.models import AuditLog
from tao.common import limits
from tao.common.context import request_id
from tao.common.db import rows
from tao.common.pagination import decode_cursor, encode_cursor

# 动作的中文说明，供治理审计列表显示。新增动作时在这里补一行，失败的动作写成 …_failed，不用另外登记
_LABELS = {
    "account.local_switch": "本机开发切换账号",
    "account.register": "自行注册",
    "account.create": "添加账号",
    "account.change_role": "调整角色",
    "account.reset_password": "重置密码",
    "account.disable": "停用账号",
    "account.enable": "启用账号",
    "account.handover": "资产交接",
    "source.create": "新建数据源",
    "source.update": "更新数据源设置",
    "source.replace_connection": "更新数据库连接",
    "source.activate": "启用数据源",
    "source.end_maintenance": "结束数据源维护",
    "source.maintenance": "数据源进入维护",
    "source.delete": "删除数据源",
    "structure.publish": "发布数据结构",
    "catalog.identify": "识别业务标识与关系",
    "catalog.update_table": "修改表说明",
    "catalog.update_field": "修改字段说明",
    "catalog.access_policy": "调整来源授权与开放范围",
    "catalog.my_access_policy": "调整个人文件 AI 范围",
    "business_key.create": "登记业务标识",
    "business_key.confirm": "确认业务标识",
    "business_key.reject": "拒绝业务标识",
    "relation.create": "登记表关系",
    "relation.probe": "验证表关系",
    "relation.confirm": "确认关系",
    "relation.defer": "暂不确认关系",
    "relation.reject": "拒绝关系",
    "board.rename": "修改看板名称",
    "board.archive": "归档看板",
    "board.restore": "恢复看板",
    "board.remap": "换绑看板字段或数据源",
    "board.save_version": "保存正式版本",
    "board.restore_version": "恢复历史版本为草稿",
    "board.release_data": "解除看板数据绑定",
    "board.attach_data": "重新绑定版本数据",
    "caliber.confirm": "确认口径说明",
    "share.create": "创建分享",
    "share.update_binding": "更新分享绑定",
    "share.revoke": "取消分享",
    "share.admin_revoke": "管理员撤销分享",
    "file.upload": "上传文件版本",
    "file.parse_config": "修改文件解析配置",
    "file.activate": "启用文件版本",
    "file.revert": "退回历史文件版本",
    "file.release_references": "代为解除文件引用",
    "file.delete": "删除文件内容",
    "my_source.create": "上传个人文件",
    "my_source.delete": "删除个人文件来源",
    "personal_file.update": "调整个人文件汇总外发设置",
    "board.switch_data": "自动切换页面文件版本",
    "model_provider.create": "添加模型供应商",
    "model_provider.update": "更新模型供应商",
    "model_provider.fetch_models": "获取供应商模型列表",
    "model_entry.create": "添加模型",
    "model_entry.update": "更新模型配置",
    "model_entry.check": "检测模型能力",
    "model.input_blocked": "模型输入外发拦截",
}


def record(
    action: str,
    *,
    target_kind: str,
    target_id: UUID | None = None,
    actor_kind: Literal["user", "share", "system"] = "user",
    actor_id: UUID | None = None,
    source_id: UUID | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """写一条审计。

    Args:
        action: 动作代码，如 ``share.revoke``、``account.handover_failed``。
        target_kind: 对象种类，如 ``board``、``source``、``user``。
        detail: 前后变化。只放编号、名称、数量和原因代码，不能有密码、链接、查询结果和消息内容。
            其中 ``name`` 是对象当时的名称，``reason`` 是可以直接显示的原因，治理审计列表只取这两项。
            失败的操作把动作写成 ``…_failed``，列表据此显示结果。
    """
    AuditLog.objects.create(
        actor_kind=actor_kind,
        actor_id=actor_id,
        action=action,
        target_kind=target_kind,
        target_id=target_id,
        source_id=source_id,
        detail=detail or {},
        request_id=request_id.get(),
    )


def label(action: str) -> str:
    """返回动作的中文说明。没有登记的返回动作代码，不隐藏这条记录。"""
    return _LABELS.get(action) or _LABELS.get(action.removesuffix("_failed")) or action


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """治理审计的一行。只有展示需要的内容，``detail`` 的其余部分不返回。"""

    id: int
    occurred_at: datetime
    actor_kind: Literal["user", "share", "system"]
    actor_id: UUID | None
    #: 操作人当前的姓名。访客和系统没有姓名
    actor_name: str | None
    action: str
    target_kind: str
    target_id: UUID | None
    target_name: str | None
    result: Literal["succeeded", "failed"]
    #: 可以直接显示的原因，由写审计的一方给出
    reason: str | None


# 名称取现在的；对象已经不在，或这类对象没有自己的名称时，依次用写审计时记下的名称和所属来源的名称。
_LIST_SQL = """
WITH page AS (
  SELECT * FROM audit_log
  WHERE %(before)s::bigint IS NULL OR id < %(before)s
  ORDER BY id DESC LIMIT %(limit)s
)
SELECT p.id, p.occurred_at, p.actor_kind, p.actor_id, a.display_name AS actor_name,
  p.action, p.target_kind, p.target_id,
  coalesce(
    CASE p.target_kind
      WHEN 'user' THEN (SELECT display_name FROM user_account WHERE id = p.target_id)
      WHEN 'board' THEN (SELECT title FROM board WHERE id = p.target_id)
      WHEN 'version' THEN (SELECT b.title FROM board_version v JOIN board b ON b.id = v.board_id
                           WHERE v.id = p.target_id)
      WHEN 'share' THEN (SELECT b.title FROM share_link s JOIN board b ON b.id = s.board_id
                         WHERE s.id = p.target_id)
      WHEN 'source' THEN (SELECT name FROM data_source WHERE id = p.target_id)
      WHEN 'file_version' THEN (SELECT original_name FROM source_file_version WHERE id = p.target_id)
      WHEN 'table' THEN (SELECT display_name FROM catalog_table WHERE id = p.target_id)
      WHEN 'provider' THEN (SELECT name FROM model_provider WHERE id = p.target_id)
      WHEN 'model' THEN (SELECT display_name FROM model_entry WHERE id = p.target_id)
    END,
    p.detail ->> 'name',
    (SELECT name FROM data_source WHERE id = p.source_id)
  ) AS target_name,
  CASE WHEN right(p.action, 7) = '_failed' THEN 'failed' ELSE 'succeeded' END AS result,
  p.detail ->> 'reason' AS reason
FROM page p
LEFT JOIN user_account a ON a.id = p.actor_id AND p.actor_kind = 'user'
ORDER BY p.id DESC
"""


def list_entries(
    viewer_id: UUID, *, cursor: str | None = None, limit: int = limits.PAGE_DEFAULT
) -> tuple[list[AuditEntry], str | None]:
    """治理审计，新的在前，返回这一页和续读游标。只有管理员能调用，由接口层检查身份。"""
    limit = max(1, min(limit, limits.PAGE_MAX))
    bind = {"list": "audit", "user": viewer_id}
    before = int(decode_cursor(cursor, bind=bind)) if cursor else None
    found = [AuditEntry(**r) for r in rows(_LIST_SQL, {"before": before, "limit": limit + 1})]
    items = found[:limit]
    more = len(found) > limit
    return items, encode_cursor(items[-1].id, bind=bind) if more else None
