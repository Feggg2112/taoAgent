"""目录、业务标识、关系与来源授权的表映射。

表由 tao/schema 的迁移建立，约束以数据库为准，这里只做读写映射。
"""

from django.db import models
from django.db.models.functions import Now

from tao.common.ids import new_uuid


class CatalogTable(models.Model):
    """表或工作表。每行是来源内的一张表，ID 在改名和换版后保持不变。这里的物理名和类型只反映当前结构，旧文件版本的列名从它自己的结构快照里取。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    source = models.ForeignKey(
        "sources.DataSource", models.DO_NOTHING, db_column="source_id", related_name="+"
    )
    # 文件来源为空字符串
    physical_schema = models.TextField(default="")
    # 表名或工作表名。CSV 只有一张表，固定为 data，不随文件名变化
    physical_name = models.TextField()
    display_name = models.TextField()
    # 来源里的注释
    comment = models.TextField(null=True)
    # 每行代表什么，如“一次退款”
    row_meaning = models.TextField(null=True)
    # 是否对业务开放
    is_open = models.BooleanField(default=False)
    # 是否允许看逐行明细和下钻
    allow_detail = models.BooleanField(default=False)
    # 是否允许 AI 使用，须先开放
    ai_visible = models.BooleanField(default=False)
    # 是否允许少量采样验证关系，只用于本地，不等于允许发给模型
    allow_sampling = models.BooleanField(default=False)
    # 当前结构中已不存在
    is_missing = models.BooleanField(default=False)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "catalog_table"


class CatalogField(models.Model):
    """字段。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    table = models.ForeignKey(
        "catalog.CatalogTable", models.DO_NOTHING, db_column="table_id", related_name="+"
    )
    physical_name = models.TextField()
    display_name = models.TextField()
    comment = models.TextField(null=True)
    # 原始列顺序
    position = models.IntegerField()
    # 平台统一类型
    data_type = models.TextField()
    # 来源的原始类型
    physical_type = models.TextField()
    numeric_precision = models.IntegerField(null=True)
    numeric_scale = models.IntegerField(null=True)
    is_nullable = models.BooleanField(default=True)
    # 默认不开放，如工资
    is_open = models.BooleanField(default=False)
    # 是否允许 AI 使用。所在的表也允许时才生效
    ai_visible = models.BooleanField(default=False)
    # 时间字段的含义：business 业务时区的本地时间，utc，offset 自带时区
    time_basis = models.TextField(null=True)
    # 如 CNY
    unit_code = models.TextField(null=True)
    # 存储单位相对主单位的指数，-2 表示以分存储
    unit_exponent = models.SmallIntegerField(null=True)
    is_missing = models.BooleanField(default=False)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "catalog_field"


class BusinessKey(models.Model):
    """业务键。独立核对的依据。identity 说明“这张表靠哪些列认出一行”，reference 说明“这张表的哪些列记录了另一张表的键”。它不由查询关系推导。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    table = models.ForeignKey(
        "catalog.CatalogTable", models.DO_NOTHING, db_column="table_id", related_name="+"
    )
    # identity、reference
    kind = models.TextField()
    # 仅 reference
    target_table = models.ForeignKey(
        "catalog.CatalogTable",
        models.DO_NOTHING,
        db_column="target_table_id",
        related_name="+",
        null=True,
    )
    # declared 数据库声明，inferred 系统推测，manual 人工指定
    origin = models.TextField()
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "business_key"


class BusinessKeyField(models.Model):
    """业务键的列。"""

    pk = models.CompositePrimaryKey("business_key_id", "position")
    business_key = models.ForeignKey(
        "catalog.BusinessKey", models.DO_NOTHING, db_column="business_key_id", related_name="+"
    )
    # 组合键的顺序
    position = models.SmallIntegerField()
    field = models.ForeignKey(
        "catalog.CatalogField", models.DO_NOTHING, db_column="field_id", related_name="+"
    )
    # 引用键对应的目标列
    target_field = models.ForeignKey(
        "catalog.CatalogField",
        models.DO_NOTHING,
        db_column="target_field_id",
        related_name="+",
        null=True,
    )

    class Meta:
        managed = False
        db_table = "business_key_field"


class BusinessKeyConfirmation(models.Model):
    """业务键结论。每行是一个业务键在一版结构上的结论。没有对应行就是“待确认”。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    business_key = models.ForeignKey(
        "catalog.BusinessKey", models.DO_NOTHING, db_column="business_key_id", related_name="+"
    )
    structure = models.ForeignKey(
        "sources.StructureRevision", models.DO_NOTHING, db_column="structure_id", related_name="+"
    )
    # 与业务键一致，由组合外键保证
    table_id = models.UUIDField()
    # 同上
    kind = models.TextField()
    # 同上
    target_table_id = models.UUIDField(null=True)
    # confirmed、rejected
    status = models.TextField()
    # declared 数据库约束保证且核实无误，manual 人工，carried_over 键列和类型未变且检查通过，自动沿用
    basis = models.TextField(default="manual")
    # 唯一性、空值率、匹配率等统计
    evidence = models.JSONField(default=dict)
    # 只有人工确认时填写
    decided = models.ForeignKey(
        "accounts.UserAccount",
        models.DO_NOTHING,
        db_column="decided_by",
        related_name="+",
        null=True,
    )
    decided_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "business_key_confirmation"


class Relation(models.Model):
    """表关系。每行一条候选或已确认的关系，方向固定为“多的一侧 → 一的一侧”。创建后不改键，纠正时新建一条并指向被替换的旧关系，历史依据因此保留。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    source = models.ForeignKey(
        "sources.DataSource", models.DO_NOTHING, db_column="source_id", related_name="+"
    )
    # 多的一侧
    from_table = models.ForeignKey(
        "catalog.CatalogTable", models.DO_NOTHING, db_column="from_table_id", related_name="+"
    )
    # 一的一侧
    to_table = models.ForeignKey(
        "catalog.CatalogTable", models.DO_NOTHING, db_column="to_table_id", related_name="+"
    )
    # many_to_one、one_to_one
    cardinality = models.TextField(default="many_to_one")
    # declared 数据库声明，inferred 系统或 AI 推测，manual 人工指定
    origin = models.TextField()
    # 名称、类型、匹配率等依据
    evidence = models.JSONField(default=dict)
    replaces = models.ForeignKey(
        "catalog.Relation", models.DO_NOTHING, db_column="replaces_id", related_name="+", null=True
    )
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "relation"


class RelationKeyPair(models.Model):
    """关系的键对。"""

    pk = models.CompositePrimaryKey("relation_id", "position")
    relation = models.ForeignKey(
        "catalog.Relation", models.DO_NOTHING, db_column="relation_id", related_name="+"
    )
    position = models.SmallIntegerField()
    from_field = models.ForeignKey(
        "catalog.CatalogField", models.DO_NOTHING, db_column="from_field_id", related_name="+"
    )
    to_field = models.ForeignKey(
        "catalog.CatalogField", models.DO_NOTHING, db_column="to_field_id", related_name="+"
    )

    class Meta:
        managed = False
        db_table = "relation_key_pair"


class RelationConfirmation(models.Model):
    """关系结论。每行是一条关系在一版结构上的结论。没有对应行就是“待确认”。平台来源由管理员作出，个人文件由当前所有者作出。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    relation = models.ForeignKey(
        "catalog.Relation", models.DO_NOTHING, db_column="relation_id", related_name="+"
    )
    structure = models.ForeignKey(
        "sources.StructureRevision", models.DO_NOTHING, db_column="structure_id", related_name="+"
    )
    # confirmed、deferred 暂不确认、rejected
    status = models.TextField()
    # manual 人工，carried_over 键和类型未变且检查通过，自动沿用
    basis = models.TextField(default="manual")
    # 在这版结构上的唯一性、匹配率等统计
    evidence = models.JSONField(default=dict)
    note = models.TextField(null=True)
    # 自动沿用时为空
    decided = models.ForeignKey(
        "accounts.UserAccount",
        models.DO_NOTHING,
        db_column="decided_by",
        related_name="+",
        null=True,
    )
    decided_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "relation_confirmation"


class SourceGrant(models.Model):
    """来源授权。每行把一个平台来源授权给一个账号。个人来源没有授权记录，只认所有者。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    source = models.ForeignKey(
        "sources.DataSource", models.DO_NOTHING, db_column="source_id", related_name="+"
    )
    user = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="user_id", related_name="+"
    )
    granted = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="granted_by", related_name="+"
    )
    created_at = models.DateTimeField(db_default=Now())
    # 结束时间
    revoked_at = models.DateTimeField(null=True)
    # revoked 管理员收回，handover 随资产交接转走
    end_reason = models.TextField(null=True)
    # 因交接而新增或结束时填写
    handover = models.ForeignKey(
        "handover.AssetHandover",
        models.DO_NOTHING,
        db_column="handover_id",
        related_name="+",
        null=True,
    )

    class Meta:
        managed = False
        db_table = "source_grant"
