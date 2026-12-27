"""会话、消息、问题、追问、待办与断点的表映射。

表由 tao/schema 的迁移建立，约束以数据库为准，这里只做读写映射。
"""

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models.functions import Now

from tao.common.ids import new_uuid


class Conversation(models.Model):
    """会话。业务会话与看板一一对应，更换数据源后 source_id 随之改变。管理会话按“管理员 + 来源”各一条当前会话，两类会话互不可见。读取管理会话要同时满足两条：归本人所有，且本人当前是管理员。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    # business、admin
    kind = models.TextField()
    # 仅业务会话
    board = models.ForeignKey(
        "boards.Board", models.DO_NOTHING, db_column="board_id", related_name="+", null=True
    )
    source = models.ForeignKey(
        "sources.DataSource", models.DO_NOTHING, db_column="source_id", related_name="+"
    )
    owner = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="owner_id", related_name="+"
    )
    # 下一条消息的序号，在行锁内分配
    next_seq = models.BigIntegerField(default=1)
    # 空表示用平台默认
    model = models.ForeignKey(
        "aiconfig.ModelEntry", models.DO_NOTHING, db_column="model_id", related_name="+", null=True
    )
    reasoning_effort = models.TextField(null=True)
    # 仅管理会话。交接时接收人已有同一来源的会话，转来的就变为只读历史
    closed_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "conversation"


class Message(models.Model):
    """消息。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    conversation = models.ForeignKey(
        "conversations.Conversation",
        models.DO_NOTHING,
        db_column="conversation_id",
        related_name="+",
    )
    # 会话内顺序
    seq = models.BigIntegerField()
    # user、assistant、system
    role = models.TextField()
    # 用户消息必填，由浏览器生成
    client_message_id = models.UUIDField(null=True)
    # 由哪个任务产生
    task = models.ForeignKey(
        "tasks.Task", models.DO_NOTHING, db_column="task_id", related_name="+", null=True
    )
    # streaming、complete、aborted、failed
    status = models.TextField(default="complete")
    # 文本和结构化片段。数字以执行编号引用，不写入数值
    parts = models.JSONField()
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "message"


class QuestionItem(models.Model):
    """问题。每行是用户原话中的一个问题，各自带条件和状态。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    conversation = models.ForeignKey(
        "conversations.Conversation",
        models.DO_NOTHING,
        db_column="conversation_id",
        related_name="+",
    )
    # 来自哪条消息
    message = models.ForeignKey(
        "conversations.Message", models.DO_NOTHING, db_column="message_id", related_name="+"
    )
    position = models.IntegerField()
    # 原话片段，不改写
    original_text = models.TextField()
    # 该问题自己的时间、范围。共用条件也各存一份
    conditions = models.JSONField(default=dict)
    # 见05 对话分析 · 问题状态
    status = models.TextField(default="pending")
    # 终止或等待的原因代码
    status_reason = models.TextField(null=True)
    # 回答该问题的计划
    plan_ids = ArrayField(models.TextField(), default=list)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "question_item"


class Clarification(models.Model):
    """追问。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    conversation = models.ForeignKey(
        "conversations.Conversation",
        models.DO_NOTHING,
        db_column="conversation_id",
        related_name="+",
    )
    task = models.ForeignKey("tasks.Task", models.DO_NOTHING, db_column="task_id", related_name="+")
    # 模型工具调用编号，恢复时对应
    tool_call_id = models.TextField()
    # 影响哪些问题
    question_ids = ArrayField(models.UUIDField())
    # choice 选择口径，binding 确认字段对应，missing_input 缺少必要数据
    kind = models.TextField(default="choice")
    prompt = models.TextField()
    # 可点选的选项。口径类选项附带服务端生成的计算说明和指纹
    options = models.JSONField()
    # open、answered、cancelled
    status = models.TextField(default="open")
    # 选项编号或自由填写内容
    answer = models.JSONField(null=True)
    answered = models.ForeignKey(
        "accounts.UserAccount",
        models.DO_NOTHING,
        db_column="answered_by",
        related_name="+",
        null=True,
    )
    answered_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "clarification"


class AdminRequest(models.Model):
    """管理员待办。业务任务遇到要管理员处理的事时生成：缺少已确认的关系、某张表的业务标识没有核实，或来源结构变了。管理员在自己的空间处理，业务对话里只说明原因，不出现配置步骤。界面显示为 #REQ-0501 这类编号。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    # 显示用编号
    ticket_no = models.BigIntegerField(db_default=models.Value(0), editable=False)
    # relation 缺关系，business_key 业务标识未核实，structure 结构变化
    kind = models.TextField()
    source = models.ForeignKey(
        "sources.DataSource", models.DO_NOTHING, db_column="source_id", related_name="+"
    )
    task = models.ForeignKey("tasks.Task", models.DO_NOTHING, db_column="task_id", related_name="+")
    # 受阻的问题
    question_ids = ArrayField(models.UUIDField())
    # 业务标识或结构问题涉及的表
    table = models.ForeignKey(
        "catalog.CatalogTable", models.DO_NOTHING, db_column="table_id", related_name="+", null=True
    )
    # 仅缺关系时
    from_table = models.ForeignKey(
        "catalog.CatalogTable",
        models.DO_NOTHING,
        db_column="from_table_id",
        related_name="+",
        null=True,
    )
    # 仅缺关系时
    to_table = models.ForeignKey(
        "catalog.CatalogTable",
        models.DO_NOTHING,
        db_column="to_table_id",
        related_name="+",
        null=True,
    )
    # 需要处理的原因，不含业务对话原文
    reason = models.TextField()
    requested = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="requested_by", related_name="+"
    )
    # open、deferred、resolved、rejected、withdrawn
    status = models.TextField(default="open")
    # 最终采用的关系
    relation = models.ForeignKey(
        "catalog.Relation", models.DO_NOTHING, db_column="relation_id", related_name="+", null=True
    )
    handled = models.ForeignKey(
        "accounts.UserAccount",
        models.DO_NOTHING,
        db_column="handled_by",
        related_name="+",
        null=True,
    )
    handled_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "admin_request"


class AgentCheckpoint(models.Model):
    """会话断点。每个会话一行，保存模型上下文。权威事实（问题、口径、草稿）在各自的表里，断点丢失时可以据此重建，只是要多调用一次模型。"""

    conversation = models.OneToOneField(
        "conversations.Conversation",
        models.DO_NOTHING,
        db_column="conversation_id",
        related_name="+",
        primary_key=True,
    )
    # 最后写入的任务
    task = models.ForeignKey("tasks.Task", models.DO_NOTHING, db_column="task_id", related_name="+")
    lease_no = models.IntegerField()
    # 同一任务内递增
    step_no = models.IntegerField(default=0)
    # 模型消息，其中的表和字段以编号表示
    model_messages = models.JSONField()
    # 上下文里出现过的表、字段、关系编号
    context_refs = models.JSONField(default=list)
    # 生成这份上下文时的 AI 授权版本
    ai_scope_epoch = models.BigIntegerField()
    # 等待人回答的工具调用
    pending_calls = models.JSONField(default=list)
    # 已读到第几条用户消息
    consumed_seq = models.BigIntegerField(default=0)
    # 暂停时的授权版本
    grant_epoch = models.BigIntegerField()
    structure = models.ForeignKey(
        "sources.StructureRevision",
        models.DO_NOTHING,
        db_column="structure_id",
        related_name="+",
        null=True,
    )
    draft_revision = models.BigIntegerField(null=True)
    # 最近一次请求的实际用量
    context_tokens = models.IntegerField(default=0)
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "agent_checkpoint"
