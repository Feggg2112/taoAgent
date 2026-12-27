"""后台任务、进度事件与心跳的表映射。

表由 tao/schema 的迁移建立，约束以数据库为准，这里只做读写映射。
"""

from django.db import models
from django.db.models.functions import Now

from tao.common.ids import new_uuid


class Task(models.Model):
    """后台任务。既是业务事实，也是队列。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    # business_turn、admin_turn、file_parse、introspect、model_probe
    kind = models.TextField()
    conversation = models.ForeignKey(
        "conversations.Conversation",
        models.DO_NOTHING,
        db_column="conversation_id",
        related_name="+",
        null=True,
    )
    source = models.ForeignKey(
        "sources.DataSource", models.DO_NOTHING, db_column="source_id", related_name="+", null=True
    )
    # 谁发起的，只作追溯。执行时的身份取会话或来源的当前所有者
    created = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="created_by", related_name="+"
    )
    # 见任务机制 · 任务状态
    status = models.TextField(default="queued")
    # 当前步骤，供界面显示
    stage = models.TextField(null=True)
    # 非对话任务的参数，如文件版本 ID
    input = models.JSONField(default=dict)
    # 非对话任务的结果摘要
    result = models.JSONField(null=True)
    error_code = models.TextField(null=True)
    # 对话高于解析
    priority = models.SmallIntegerField(default=0)
    # 重试退避
    run_after = models.DateTimeField(db_default=Now())
    # 连续执行但没有进展的次数，上限 3。每完成一步或进入等待时清零
    attempt = models.SmallIntegerField(default=0)
    # 每次领取加一，旧持有者的写入据此被拒
    lease_no = models.IntegerField(default=0)
    lease_owner = models.TextField(null=True)
    lease_expires_at = models.DateTimeField(null=True)
    cancel_requested_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(db_default=Now())
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)

    class Meta:
        managed = False
        db_table = "task"


class TaskEvent(models.Model):
    """进度事件。每行一个可重放的流片段。保留 7 天，之后由 message.parts 代替。"""

    id = models.BigAutoField(primary_key=True)
    task = models.ForeignKey("tasks.Task", models.DO_NOTHING, db_column="task_id", related_name="+")
    message = models.ForeignKey(
        "conversations.Message", models.DO_NOTHING, db_column="message_id", related_name="+"
    )
    # 消息内序号，从 1 开始
    seq = models.IntegerField()
    # 已过滤的流片段
    chunk = models.JSONField()
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "task_event"


class WorkerHeartbeat(models.Model):
    """Worker 心跳。### 执行与审计的表"""

    worker_id = models.TextField(primary_key=True)
    # 镜像版本
    version = models.TextField()
    running_tasks = models.IntegerField(default=0)
    started_at = models.DateTimeField(db_default=Now())
    # 超过 30 秒视为离线
    last_seen_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "worker_heartbeat"
