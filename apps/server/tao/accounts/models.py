"""账号的表映射。

表由 tao/schema 的迁移建立，约束以数据库为准，这里只做读写映射。
"""

from django.db import models
from django.db.models.functions import Now

from tao.common.ids import new_uuid


class UserAccount(models.Model):
    """用户。每行一个登录用户，用账号名和密码登录，不需要邮箱。可以自行注册，也可以由管理员添加。自行注册的是普通业务人员，注册后可直接登录，默认没有任何平台数据源权限。首个管理员由部署命令创建。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    # 账号名，全平台唯一，按小写保存
    login_name = models.TextField()
    # 姓名，注册或添加账号时填写
    display_name = models.TextField()
    # argon2id
    password_hash = models.TextField()
    # admin 管理员，member 业务人员
    role = models.TextField(default="member")
    # self 自行注册，admin 管理员添加
    registered_via = models.TextField(default="admin")
    # 停用只阻止本人登录，名下的看板、文件、授权和分享都不变
    is_active = models.BooleanField(default=True)
    # 停用、改密时加一，旧登录会话立即失效
    session_epoch = models.IntegerField(default=1)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "user_account"
