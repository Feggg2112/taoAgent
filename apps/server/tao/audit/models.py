"""取数记录、核对结论与操作审计的表映射。

表由 tao/schema 的迁移建立，约束以数据库为准，这里只做读写映射。
"""

from django.db import models
from django.db.models.functions import Now

from tao.common.ids import new_uuid


class QueryExecution(models.Model):
    """取数记录。每行一次真实取数，包括排队中、失败和被拒绝的。主查询和基准查询在同一行，占用一个并发名额。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    # explore、members 候选值、sample、relation_probe、preview、save_check、switch_check 换文件前的试算、render、drill
    purpose = models.TextField()
    # user、agent、share、system 后台试算
    actor_kind = models.TextField()
    # 分享访问时为空
    user = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="user_id", related_name="+", null=True
    )
    share = models.ForeignKey(
        "sharing.ShareLink", models.DO_NOTHING, db_column="share_id", related_name="+", null=True
    )
    task = models.ForeignKey(
        "tasks.Task", models.DO_NOTHING, db_column="task_id", related_name="+", null=True
    )
    board = models.ForeignKey(
        "boards.Board", models.DO_NOTHING, db_column="board_id", related_name="+", null=True
    )
    version = models.ForeignKey(
        "boards.BoardVersion",
        models.DO_NOTHING,
        db_column="version_id",
        related_name="+",
        null=True,
    )
    # 计划在文档内的编号
    plan_id = models.TextField(null=True)
    # 计划内容摘要
    plan_hash = models.TextField(null=True)
    source = models.ForeignKey(
        "sources.DataSource", models.DO_NOTHING, db_column="source_id", related_name="+"
    )
    structure = models.ForeignKey(
        "sources.StructureRevision",
        models.DO_NOTHING,
        db_column="structure_id",
        related_name="+",
        null=True,
    )
    file_version = models.ForeignKey(
        "sources.SourceFileVersion",
        models.DO_NOTHING,
        db_column="file_version_id",
        related_name="+",
        null=True,
    )
    # 执行时的授权版本，保存时据此判断能否沿用预览的核对
    grant_epoch = models.BigIntegerField(null=True)
    # 实际参数。检索词只存摘要
    params = models.JSONField(default=dict)
    # 相对时间解析后的起止
    resolved_window = models.JSONField(null=True)
    # 参数化语句的摘要
    statement_hash = models.TextField(null=True)
    # 实际使用的一致性级别：transaction、statement、live、file 固定文件版本
    consistency = models.TextField(null=True)
    # 第几轮。数据库来源首次不一致时才有第 2 轮
    round = models.SmallIntegerField(default=1)
    # 第 2 轮指向第 1 轮
    retry = models.ForeignKey(
        "audit.QueryExecution", models.DO_NOTHING, db_column="retry_of", related_name="+", null=True
    )
    # queued 排队，running、succeeded、failed、cancelled、rejected
    status = models.TextField(default="queued")
    error_code = models.TextField(null=True)
    row_count = models.IntegerField(null=True)
    # 规范化结果的摘要
    result_digest = models.TextField(null=True)
    # web、worker
    process = models.TextField()
    request_id = models.TextField(null=True)
    # 与 started_at 之差就是排队时长
    queued_at = models.DateTimeField(db_default=Now())
    # 开始执行的时间，也是界面显示的读取时间
    started_at = models.DateTimeField(null=True)
    # 排队时由请求方每秒续期，执行时按超时设定。过期就让出名额
    lease_expires_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)

    class Meta:
        managed = False
        db_table = "query_execution"


class VerificationResult(models.Model):
    """核对结论。"""

    execution = models.OneToOneField(
        "audit.QueryExecution",
        models.DO_NOTHING,
        db_column="execution_id",
        related_name="+",
        primary_key=True,
    )
    # passed、failed、inconclusive 未核实、insufficient 依据不足
    status = models.TextField()
    # 如 MISMATCH_FIRST 首次不一致、已安排复核，MISMATCH_AGAIN 复核后仍不一致
    reason_code = models.TextField(null=True)
    # 每项检查的两侧数值摘要
    checks = models.JSONField()
    # 最多 20 组差异
    diff_sample = models.JSONField(null=True)
    # 到期清空差异
    diff_expires_at = models.DateTimeField(null=True)
    # 基准语句的摘要
    baseline_hash = models.TextField(null=True)
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "verification_result"


class AuditLog(models.Model):
    """操作审计。只追加。应用账号没有 UPDATE、DELETE 权限。"""

    id = models.BigAutoField(primary_key=True)
    occurred_at = models.DateTimeField(db_default=Now())
    # user、share、system
    actor_kind = models.TextField()
    # 不设外键，用户删除后仍保留
    actor_id = models.UUIDField(null=True)
    # 如 relation.confirm、share.revoke、account.handover、account.handover_failed
    action = models.TextField()
    target_kind = models.TextField()
    target_id = models.UUIDField(null=True)
    source_id = models.UUIDField(null=True)
    # 前后变化，已去除敏感值
    detail = models.JSONField(default=dict)
    request_id = models.TextField(null=True)

    class Meta:
        managed = False
        db_table = "audit_log"
