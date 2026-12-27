"""看板、草稿、版本、口径确认与数据绑定的表映射。

表由 tao/schema 的迁移建立，约束以数据库为准，这里只做读写映射。
"""

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models.functions import Now

from tao.common.ids import new_uuid


class Board(models.Model):
    """看板。看板只能归档和恢复，没有删除。草稿、版本和会话随看板长期保留。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    # 当前所有者，查看、编辑和分享都看它。资产交接时改变
    owner = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="owner_id", related_name="+"
    )
    # 当前来源，也是草稿的来源。更换数据源时改变，旧版本各自保留原来的来源
    source = models.ForeignKey(
        "sources.DataSource", models.DO_NOTHING, db_column="source_id", related_name="+"
    )
    # 初始取首条消息前 40 字
    title = models.TextField()
    # 0 表示从未保存
    latest_version_no = models.IntegerField(default=0)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())
    # 归档时间，恢复后为空
    archived_at = models.DateTimeField(null=True)

    class Meta:
        managed = False
        db_table = "board"


class BoardDraft(models.Model):
    """草稿。每个看板一行，随编辑覆盖。"""

    board = models.OneToOneField(
        "boards.Board", models.DO_NOTHING, db_column="board_id", related_name="+", primary_key=True
    )
    # 每次成功写入加一
    revision = models.BigIntegerField(default=1)
    # 从哪个版本改起
    base_version = models.ForeignKey(
        "boards.BoardVersion",
        models.DO_NOTHING,
        db_column="base_version_id",
        related_name="+",
        null=True,
    )
    structure = models.ForeignKey(
        "sources.StructureRevision",
        models.DO_NOTHING,
        db_column="structure_id",
        related_name="+",
        null=True,
    )
    # 草稿当前读的文件版本
    file_version = models.ForeignKey(
        "sources.SourceFileContent",
        models.DO_NOTHING,
        db_column="file_version_id",
        related_name="+",
        null=True,
    )
    # 最近检查过的文件版本
    checked_file_version = models.ForeignKey(
        "sources.SourceFileVersion",
        models.DO_NOTHING,
        db_column="checked_file_version_id",
        related_name="+",
        null=True,
    )
    # 与新文件不兼容的项
    data_issues = models.JSONField(default=list)
    # 分析定义
    analysis = models.JSONField()
    # 页面定义
    page = models.JSONField()
    # 交互定义
    interaction = models.JSONField()
    # 任务被取消的时间。此后全部计划重新核对并确认预览，才清空
    recheck_since = models.DateTimeField(null=True)
    # user、agent
    updated_by_kind = models.TextField(default="user")
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "board_draft"


class BoardVersion(models.Model):
    """正式版本。每行一个不可变版本。三份 JSON 在同一行，写入是原子的。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    board = models.ForeignKey(
        "boards.Board", models.DO_NOTHING, db_column="board_id", related_name="+"
    )
    # 界面上的 V1、V2
    version_no = models.IntegerField()
    # 这一版的来源
    source = models.ForeignKey(
        "sources.DataSource", models.DO_NOTHING, db_column="source_id", related_name="+"
    )
    # 保存时的结构
    structure = models.ForeignKey(
        "sources.StructureRevision", models.DO_NOTHING, db_column="structure_id", related_name="+"
    )
    # 保存时核对所用的文件，只作追溯，不妨碍删除文件。之后读哪份见 version_data_binding
    file_version = models.ForeignKey(
        "sources.SourceFileVersion",
        models.DO_NOTHING,
        db_column="file_version_id",
        related_name="+",
        null=True,
    )
    analysis = models.JSONField()
    page = models.JSONField()
    interaction = models.JSONField()
    # 三份 JSON 规范化后的摘要
    content_hash = models.TextField()
    # 保存依据：草稿修订号、口径确认编号、各计划的预览执行编号
    evidence = models.JSONField(default=dict)
    created = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="created_by", related_name="+"
    )
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "board_version"


class CaliberConfirmation(models.Model):
    """口径确认。每行是业务人员对一个口径的一次确认，只追加。计算依据变化后，旧的确认失效，要再确认一次。"""

    id = models.UUIDField(primary_key=True, default=new_uuid, editable=False)
    board = models.ForeignKey(
        "boards.Board", models.DO_NOTHING, db_column="board_id", related_name="+"
    )
    # 口径在文档内的编号
    caliber_id = models.TextField()
    # 确认时的草稿修订号
    draft_revision = models.BigIntegerField()
    # 计算说明取自哪些计划
    plan_ids = ArrayField(models.TextField())
    # 用户当时看到的计算说明
    summary = models.JSONField()
    # 各项计算依据的指纹，用来判断是否变化、展示差异
    basis = models.JSONField()
    # 在对话中选择时填写
    clarification = models.ForeignKey(
        "conversations.Clarification",
        models.DO_NOTHING,
        db_column="clarification_id",
        related_name="+",
        null=True,
    )
    confirmed = models.ForeignKey(
        "accounts.UserAccount", models.DO_NOTHING, db_column="confirmed_by", related_name="+"
    )
    confirmed_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "caliber_confirmation"


class VersionDataBinding(models.Model):
    """页面版本的数据绑定。每个文件看板的正式版本一行，说明它现在读哪个文件版本。切换数据只改这一行，不改页面版本。数据库来源没有这一行，始终按来源当前结构执行。"""

    version = models.OneToOneField(
        "boards.BoardVersion",
        models.DO_NOTHING,
        db_column="version_id",
        related_name="+",
        primary_key=True,
    )
    # 与 version_id 组成联合外键
    source_id = models.UUIDField()
    # 当前读取的文件版本。解除绑定后为空
    file_version = models.ForeignKey(
        "sources.SourceFileContent",
        models.DO_NOTHING,
        db_column="file_version_id",
        related_name="+",
        null=True,
    )
    # 该文件的结构
    structure_id = models.UUIDField(null=True)
    # current 已是最新，held 停在旧版等待处理，detached 已解除绑定
    state = models.TextField(default="current")
    # 最近检查过的文件版本。与来源当前版本不同时需要再检查
    checked_file_version = models.ForeignKey(
        "sources.SourceFileVersion",
        models.DO_NOTHING,
        db_column="checked_file_version_id",
        related_name="+",
    )
    # 不兼容的原因，及受影响的计划、组件、字段编号
    issues = models.JSONField(default=list)
    # 每次切换加一，用来发现页面打开期间换了数据
    binding_no = models.IntegerField(default=1)
    switched_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "version_data_binding"


class VersionDependency(models.Model):
    """版本依赖。保存版本时从计划中提取，用于影响分析。"""

    pk = models.CompositePrimaryKey("version_id", "kind", "ref_id")
    version = models.ForeignKey(
        "boards.BoardVersion", models.DO_NOTHING, db_column="version_id", related_name="+"
    )
    kind = models.TextField()
    # 被引用对象的 ID
    ref_id = models.UUIDField()

    class Meta:
        managed = False
        db_table = "version_dependency"
