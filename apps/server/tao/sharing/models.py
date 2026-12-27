"""分享链接与访问者的表映射。

表由 tao/schema 的迁移建立，约束以数据库为准，这里只做读写映射。
"""

from django.db import models
from django.db.models.functions import Now

from tao.common.ids import new_uuid


class ShareLink(models.Model):
    """分享。链接归看板的**当前所有者**管理。每个看板最多一条有效链接，所有者可以反复复制同一条。到期、取消、归档和失权都是永久失效，不能延期，再次分享会生成新链接。能不能访问由 share_state 现算，见08 只读分享 · 一条链接现在能不能用。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    board = models.ForeignKey(
        "boards.Board", models.DO_NOTHING, db_column="board_id", related_name="+"
    )
    # 与 board_id 组成联合外键
    version_id = models.UUIDField()
    # 谁创建的，只作追溯，不代表管理权
    created = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="created_by", related_name="+"
    )
    # 链接密钥的 SHA-256，访客提交后用它比对
    secret_hash = models.BinaryField()
    # 链接密钥的 AES-256-GCM 密文，以分享 ID 作附加校验数据。只在当前所有者复制链接时解密
    secret_ciphertext = models.BinaryField()
    secret_nonce = models.BinaryField()
    # 使用的主密钥版本，便于轮换
    key_version = models.TextField()
    # argon2id。只在创建时写入，之后不能查看，也不能修改
    password_hash = models.TextField(null=True)
    # 固定的数据范围，如只含甲区
    row_scope = models.JSONField(default=list)
    # 是否允许明细和下钻
    allow_detail = models.BooleanField(default=False)
    # 更新绑定、永久失效时加一，旧访问会话失效
    scope_revision = models.IntegerField(default=1)
    # 发布时锁定的色系
    theme_accent = models.TextField()
    # 发布时锁定的深浅
    theme_mode = models.TextField()
    # 创建时设置，之后不能改，为空表示不设有效期。到期就是永久失效
    expires_at = models.DateTimeField(null=True)
    # 永久失效的时间，写入后不能改
    revoked_at = models.DateTimeField(null=True)
    # expired 到期，revoked 所有者取消，admin_revoked 管理员撤销，archived 看板归档，access_lost 当前所有者失去来源授权
    revoke_reason = models.TextField(null=True)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "share_link"


class ShareVisitor(models.Model):
    """分享访问者。每行是一个访问者在一条链接上的输错记录。连续输错 5 次只暂停这个访问者 15 分钟，不影响其他人。"""

    pk = models.CompositePrimaryKey("share_id", "visitor_hash")
    share = models.ForeignKey(
        "sharing.ShareLink", models.DO_NOTHING, db_column="share_id", related_name="+"
    )
    # 访问者标识的摘要。标识是首次打开链接时发的随机 Cookie
    visitor_hash = models.BinaryField()
    # 连续输错次数，输对后清零
    failed_attempts = models.SmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True)
    last_seen_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "share_visitor"
