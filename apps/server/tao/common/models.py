"""限速计数与幂等记录的表映射。

表由 tao/schema 的迁移建立，约束以数据库为准，这里只做读写映射。
"""

from django.db import models
from django.db.models.functions import Now


class RateCounter(models.Model):
    """限速计数。每行是一个对象在当前时段里的次数，写法见01 账号与权限 · 登录、注册和访问者标识的限速。"""

    pk = models.CompositePrimaryKey("scope", "key_hash")
    # login 登录输错，register 自行注册，share_visitor 领取分享访问者标识
    scope = models.TextField()
    # 计数对象的 HMAC 摘要，如“账号名 + 网络地址”。不存原文
    key_hash = models.BinaryField()
    # 本时段的开始时间
    window_started_at = models.DateTimeField(db_default=Now())
    # 本时段里的次数
    hits = models.IntegerField(default=1)

    class Meta:
        managed = False
        db_table = "rate_counter"


class IdempotencyRecord(models.Model):
    """幂等记录。"""

    pk = models.CompositePrimaryKey("user_id", "scope", "key")
    user = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="user_id", related_name="+"
    )
    # 如 first_send、save_version
    scope = models.TextField()
    key = models.TextField()
    # 正文摘要，不同则返回 422
    request_hash = models.TextField()
    status_code = models.SmallIntegerField()
    # 只含编号，不含数据
    response = models.JSONField()
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "idempotency_record"
