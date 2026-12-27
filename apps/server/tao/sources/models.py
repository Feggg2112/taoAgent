"""数据源、连接、文件版本与结构快照的表映射。

表由 tao/schema 的迁移建立，约束以数据库为准，这里只做读写映射。
"""

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models.functions import Now

from tao.common.ids import new_uuid


class DataSource(models.Model):
    """数据源。每行一个逻辑来源：一个数据库连接，或一份持续更新的文件（Excel 或 CSV）。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    name = models.TextField()
    # mysql、postgresql、sqlserver、doris、excel、csv
    kind = models.TextField()
    # platform 平台来源，personal 个人来源
    scope = models.TextField(default="platform")
    # 个人来源的当前所有者。资产交接时改变
    owner = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="owner_id", related_name="+", null=True
    )
    # draft 配置中，active 可用，maintenance 维护中，暂停取数，不改变授权和分享
    status = models.TextField(default="draft")
    # 解析“本月”的业务时区
    timezone = models.TextField(default="Asia/Shanghai")
    # none 不向模型发送任何数据值，aggregates 允许发送汇总结果。原始记录和明细任何情况下都不发
    model_data_level = models.TextField(default="none")
    # 收回 AI 授权或汇总外发授权时加一
    ai_scope_epoch = models.BigIntegerField(default=1)
    # 已发布的结构
    current_structure = models.ForeignKey(
        "sources.StructureRevision",
        models.DO_NOTHING,
        db_column="current_structure_id",
        related_name="+",
        null=True,
    )
    # 当前文件版本。页面据此判断有没有新版
    current_file_version = models.ForeignKey(
        "sources.SourceFileVersion",
        models.DO_NOTHING,
        db_column="current_file_version_id",
        related_name="+",
        null=True,
    )
    # 授权、开放范围、关系、状态任一变化就加一
    grant_epoch = models.BigIntegerField(default=1)
    # 同时执行的查询数，超出的排队。4 只是压测起点
    max_concurrency = models.SmallIntegerField(default=4)
    # 单次查询超时
    timeout_ms = models.IntegerField(default=15000)
    row_version = models.IntegerField(default=1)
    created = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="created_by", related_name="+"
    )
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())
    # 已删除。行保留，历史版本仍能说明当时用的是哪个来源
    deleted_at = models.DateTimeField(null=True)

    class Meta:
        managed = False
        db_table = "data_source"


class SourceConnection(models.Model):
    """数据库连接。每个数据库来源一行。只有 sources 模块能读取。"""

    source = models.OneToOneField(
        "sources.DataSource",
        models.DO_NOTHING,
        db_column="source_id",
        related_name="+",
        primary_key=True,
    )
    host = models.TextField()
    port = models.IntegerField()
    database_name = models.TextField()
    # 允许读取的模式
    schema_names = ArrayField(models.TextField(), default=list)
    # 只读账号
    username = models.TextField()
    # 以来源 ID 作附加校验数据，密文换到别的来源会解密失败
    secret_ciphertext = models.BinaryField()
    secret_nonce = models.BinaryField()
    key_version = models.TextField()
    # disable、require、verify_full
    tls_mode = models.TextField(default="verify_full")
    # 最近一次测试得到
    server_version = models.TextField(null=True)
    # 由连接测试判定：transaction 事务快照，statement 语句快照，live 没有快照、按最新数据读取，unknown 未测试
    read_consistency = models.TextField(default="unknown")
    # 账号是否确实只读
    is_read_only = models.BooleanField(null=True)
    last_checked_at = models.DateTimeField(null=True)
    # 空表示成功
    last_check_code = models.TextField(null=True)
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "source_connection"


class SourceFileVersion(models.Model):
    """文件版本。每行一次上传，内容不可变。界面上的 F1、F2 就是 version_no。更新文件只新增一行，不改旧行。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    source = models.ForeignKey(
        "sources.DataSource", models.DO_NOTHING, db_column="source_id", related_name="+"
    )
    version_no = models.IntegerField()
    # 只作显示
    original_name = models.TextField()
    # xlsx、xls、csv。Excel 来源的两种格式可以互换，CSV 来源只能用 CSV 更新
    format = models.TextField()
    size_bytes = models.BigIntegerField()
    # 相同内容重复上传时提示
    sha256 = models.TextField()
    # 解析得到的结构，解析完成前为空
    structure_id = models.UUIDField(null=True)
    # uploaded、parsing、needs_action 等人处理、ready、failed、deleted 文件已被主动删除
    status = models.TextField(default="uploaded")
    # 每个工作表的表头行、忽略的列、指定类型。CSV 另有编码、分隔符和日期写法
    parse_config = models.JSONField(default=dict)
    # 行数、类型判断依据、精度警告，CSV 另有识别出的编码、分隔符和出错行号
    parse_report = models.JSONField(null=True)
    # 业务键是否唯一、关系匹配率、金额列合计等统计，只有数字
    data_check = models.JSONField(null=True)
    parser_version = models.TextField(null=True)
    failure_code = models.TextField(null=True)
    uploaded = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="uploaded_by", related_name="+"
    )
    created_at = models.DateTimeField(db_default=Now())
    deleted = models.ForeignKey(
        "accounts.UserAccount",
        models.DO_NOTHING,
        db_column="deleted_by",
        related_name="+",
        null=True,
    )
    # 只能由管理员或文件所有者主动删除，记录保留
    deleted_at = models.DateTimeField(null=True)

    class Meta:
        managed = False
        db_table = "source_file_version"


class SourceFileContent(models.Model):
    """文件内容。有这一行，就表示该文件版本的内容还在。文件长期保留，没有自动清理。主动删除文件时删掉这一行和磁盘上的文件，source_file_version 的记录不动。"""

    file_version = models.OneToOneField(
        "sources.SourceFileVersion",
        models.DO_NOTHING,
        db_column="file_version_id",
        related_name="+",
        primary_key=True,
    )
    # 原始文件的随机路径
    storage_key = models.TextField()
    # 解析后 Parquet 的随机路径
    parsed_key = models.TextField(null=True)
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "source_file_content"


class StructureRevision(models.Model):
    """结构快照。每行是一份完整结构，发布后不可变。旧页面靠它把稳定字段 ID 换算成当时的列名，所以新旧结构可以同时使用。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    source = models.ForeignKey(
        "sources.DataSource", models.DO_NOTHING, db_column="source_id", related_name="+"
    )
    revision_no = models.IntegerField()
    # 表、字段 ID、物理名、类型、位置、声明的主外键
    snapshot = models.JSONField()
    # 表名、列名、类型的摘要，不含列的顺序
    fingerprint = models.TextField()
    # 与上一版的差异：改名、变型、缺失、新增
    diff = models.JSONField(null=True)
    # pending 待核对，published，discarded
    status = models.TextField(default="pending")
    # 为空表示没有需要人处理的变化，自动发布
    published = models.ForeignKey(
        "accounts.UserAccount",
        models.DO_NOTHING,
        db_column="published_by",
        related_name="+",
        null=True,
    )
    published_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "structure_revision"
