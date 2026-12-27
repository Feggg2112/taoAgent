"""模型供应商、可用模型与调用记录的表映射。

表由 tao/schema 的迁移建立，约束以数据库为准，这里只做读写映射。
"""

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models.functions import Now

from tao.common.ids import new_uuid


class ModelProvider(models.Model):
    """模型供应商。每行一个供应商。密钥只写不读，接口只返回是否已设置。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    name = models.TextField()
    # openai_compatible、anthropic_messages、gemini
    protocol = models.TextField()
    # 保存时检查协议和主机
    base_url = models.TextField()
    # AES-256-GCM 密文
    key_ciphertext = models.BinaryField(null=True)
    key_nonce = models.BinaryField(null=True)
    # 使用的主密钥版本，便于轮换
    key_version = models.TextField(null=True)
    is_enabled = models.BooleanField(default=False)
    # off、low、medium、high
    default_effort = models.TextField(default="off")
    models_fetched_at = models.DateTimeField(null=True)
    row_version = models.IntegerField(default=1)
    created = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="created_by", related_name="+"
    )
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "model_provider"


class ModelEntry(models.Model):
    """可用模型。每行是某供应商下的一个模型。业务侧只能看到已启用的。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    provider = models.ForeignKey(
        "aiconfig.ModelProvider", models.DO_NOTHING, db_column="provider_id", related_name="+"
    )
    # 调用时使用的名称
    model_name = models.TextField()
    display_name = models.TextField()
    is_enabled = models.BooleanField(default=False)
    # 平台默认模型
    is_default = models.BooleanField(default=False)
    # 未知时界面不显示剩余容量
    context_window = models.IntegerField(null=True)
    # 该模型支持的档位，空表示不支持
    reasoning_levels = ArrayField(models.TextField(), default=list)
    # 空表示沿用供应商设置
    default_effort = models.TextField(null=True)
    # 对话检测：untested、passed、failed
    chat_check = models.TextField(default="untested")
    # 工具调用检测
    tools_check = models.TextField(default="untested")
    # 结构化输出检测
    structured_check = models.TextField(default="untested")
    checked_at = models.DateTimeField(null=True)
    check_latency_ms = models.IntegerField(null=True)
    check_error_code = models.TextField(null=True)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "model_entry"


class ModelCall(models.Model):
    """模型调用记录。每行一次模型请求，只追加，包括被出口检查拦下、没有发出的。不保存提示词和回答。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    task = models.ForeignKey("tasks.Task", models.DO_NOTHING, db_column="task_id", related_name="+")
    model = models.ForeignKey(
        "aiconfig.ModelEntry", models.DO_NOTHING, db_column="model_id", related_name="+"
    )
    # turn 对话，capability_check 能力检测
    purpose = models.TextField()
    # succeeded、failed、cancelled、blocked 没有发出
    status = models.TextField()
    error_code = models.TextField(null=True)
    # 本次输入引用的表、字段、关系编号，不含名称和数值
    context_refs = models.JSONField(default=list)
    # 组装输入时的 AI 授权版本，能力检测时为空
    ai_scope_epoch = models.BigIntegerField(null=True)
    # 供应商返回的用量
    input_tokens = models.IntegerField(null=True)
    # 命中供应商缓存的输入量，没有返回时为空
    cached_tokens = models.IntegerField(null=True)
    output_tokens = models.IntegerField(null=True)
    started_at = models.DateTimeField(db_default=Now())
    duration_ms = models.IntegerField(null=True)

    class Meta:
        managed = False
        db_table = "model_call"
