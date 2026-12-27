"""资产交接记录的表映射。

表由 tao/schema 的迁移建立，约束以数据库为准，这里只做读写映射。
"""

from django.db import models
from django.db.models.functions import Now

from tao.common.ids import new_uuid


class AssetHandover(models.Model):
    """资产交接。每行一次**成功**的交接，只追加。失败会整体回退，这里不留记录，原因写在 audit_log。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    # 原账号
    from_user = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="from_user_id", related_name="+"
    )
    # 接收人
    to_user = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="to_user_id", related_name="+"
    )
    # 操作的管理员
    requested = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="requested_by", related_name="+"
    )
    # 是否同时转交平台管理员身份
    with_admin = models.BooleanField(default=False)
    # 转交对象的编号：看板、会话、个人文件和来源授权
    items = models.JSONField()
    # 开始时每条链接的状态。提交前重算一次，必须逐条相同
    share_states = models.JSONField()
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "asset_handover"
