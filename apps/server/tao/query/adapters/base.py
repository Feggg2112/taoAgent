"""方言适配器基类：把引擎无关的计算树翻译成参数化 SQLAlchemy ``Select`` 语句。

所有用户取值一律作为 SQLAlchemy 绑定参数传入，绝不做字符串拼接。
计算语义（精确文本比较、除零返回空值、精确十进制、半开时间区间、MD5 前 14 位键校验和、
``not_in`` 保留空值、显式空值排后）在这里统一定义，各方言子类只覆写必要的语法差异。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal

import sqlalchemy as sa

from tao.catalog.resolve import Catalog, FieldInfo, KeyInfo, TableInfo
from tao.common.limits import AGGREGATE_MAX_GROUPS, MEMBERS_MAX
from tao.query.tree import (
    COMPARE,
    Cond,
    Const,
    FieldAt,
    Leaf,
    Node,
    Op,
    Rollup,
    RuleViolation,
    SearchCond,
    Step,
    Tree,
    leaves,
)

if TYPE_CHECKING:
    from tao.query.compiled import Statement


def _stmt(name: str, select: sa.Select | sa.CompoundSelect, max_rows: int) -> Statement:
    """延迟构造 ``Statement``，避免 ``compiled`` 与 ``adapters`` 循环导入。"""
    from tao.query.compiled import Statement

    return Statement(name=name, select=select, max_rows=max_rows)


#: 合并语句拆回结果时的目标列类型
ColumnKind = Literal["text", "int", "decimal", "date", "datetime", "bool"]

#: 非线性公式按业务键逐行核对的上限（超过则判为依据不足）
BASELINE_KEY_LIMIT = 200_000


@dataclass(frozen=True, slots=True)
class StatementSpec:
    """一条参数化语句及各列类型说明，供 ``combined`` 与 ``split`` 无损往返使用。"""

    statement: Statement
    schema: tuple[ColumnKind, ...]


@dataclass(frozen=True, slots=True)
class BaselineKeyStep:
    """基准查询沿已确认业务键走的一步，不依赖计划里的关系。"""

    left: TableInfo
    right: TableInfo
    ref_fields: tuple[FieldInfo, ...]
    target_fields: tuple[FieldInfo, ...]
    right_identity: tuple[FieldInfo, ...]


def field_column_kind(data_type: str) -> ColumnKind:
    """目录字段类型映射到语句结果列类型。"""
    if data_type == "integer":
        return "int"
    if data_type == "decimal":
        return "decimal"
    if data_type == "date":
        return "date"
    if data_type == "datetime":
        return "datetime"
    if data_type == "boolean":
        return "bool"
    return "text"


def sa_type_for(field: FieldInfo) -> sa.types.TypeEngine:
    """目录字段类型映射到 SQLAlchemy 类型，用于表列声明和参数绑定。"""
    kind = field.data_type
    if kind == "integer":
        return sa.BigInteger()
    if kind == "decimal":
        return sa.Numeric(field.precision or 38, field.scale if field.scale is not None else 6)
    if kind == "date":
        return sa.Date()
    if kind == "datetime":
        return sa.DateTime()
    if kind == "boolean":
        return sa.Boolean()
    return sa.UnicodeText()


def escape_like(text: str) -> str:
    """转义 LIKE 通配符，防止 ``%``、``_``、``\\`` 改变匹配含义。"""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def deserialize_combined_value(value: Any, kind: ColumnKind) -> Any:
    """把 ``combined`` 合并查询返回的文本值无损还原回目标 Python 类型。"""
    if value is None:
        return None
    if kind == "text":
        return str(value)
    if kind == "int":
        num = Decimal(str(value))
        return int(num)
    if kind == "decimal":
        return Decimal(str(value))
    if kind == "bool":
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        return text in ("1", "true", "t", "yes")
    if kind == "date":
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        text = str(value).strip()
        return date.fromisoformat(text[:10])
    if kind == "datetime":
        if isinstance(value, datetime):
            return value
        text = str(value).strip().replace(" ", "T")
        # 去掉末尾可能出现的时区偏移，保留解析好的本地时间或原值
        return datetime.fromisoformat(text)
    return value


class Adapter(ABC):
    """数据库/文件方言适配器基类。"""

    kind: str

    @abstractmethod
    def dialect(self) -> sa.engine.Dialect:
        """返回用于编译校验和调试的 SQLAlchemy 方言对象。"""

    @abstractmethod
    def key_hash(self, expr: sa.ColumnElement, data_type: str) -> sa.ColumnElement:
        """键校验和单行表达式：MD5 前 14 位十六进制转整数。"""

    @abstractmethod
    def row_div(self, a: sa.ColumnElement, b: sa.ColumnElement) -> sa.ColumnElement:
        """每行相除：除数为 0 返回 NULL，商截断至 ``QUOTIENT_DIGITS`` 位小数。"""

    @abstractmethod
    def time_bucket(
        self, expr: sa.ColumnElement, bucket: str, field: FieldInfo, timezone: str
    ) -> sa.ColumnElement:
        """按业务时区把时间列归并成标准周期文本（日/ISO周/月/季/年）。"""

    @abstractmethod
    def cast_text(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        """将任意表达式转为文本，用于检索、组合键拼接与合并输出。"""

    @abstractmethod
    def cast_decimal(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        """将数值表达式转为精确十进制。"""

    @abstractmethod
    def text_search(
        self, expr: sa.ColumnElement, data_type: str, text: str, *, contains: bool
    ) -> sa.ColumnElement:
        """精确或包含检索条件（区分大小写，转义通配符，参数化绑定）。"""

    def text_expr(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        """需要严格区分大小写与尾部空格时的文本表达式。PostgreSQL 默认已满足。"""
        return expr

    def text_expr_if_text(self, expr: sa.ColumnElement, data_type: str) -> sa.ColumnElement:
        """仅当字段类型为文本时套用严格比较规则。"""
        return self.text_expr(expr) if data_type == "text" else expr

    def combine_cast(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        """``combined`` 合并语句中把各分支列统一成相同文本类型与排序规则。"""
        return self.cast_text(expr)

    def combine_null(self) -> sa.ColumnElement:
        """``combined`` 合并语句中补齐列数用的空值。"""
        return self.combine_cast(sa.null())

    def combine_tag(self, name: str) -> sa.ColumnElement:
        """``combined`` 合并语句中的来源标记列。"""
        return self.combine_cast(sa.literal(name))

    def any_value_agg(self, expr: sa.ColumnElement, data_type: str) -> sa.ColumnElement:
        """去重 ``keymap`` 中取任意代表值的聚合表达式。"""
        return sa.func.min(self.text_expr_if_text(expr, data_type))

    def concat_text(self, *parts: sa.ColumnElement) -> sa.ColumnElement:
        """拼接多个文本表达式。"""
        return sa.func.concat(*parts)

    def char_length(self, expr: sa.ColumnElement) -> sa.ColumnElement:
        """文本字符长度，用于组合键长度前缀编码。"""
        return sa.func.char_length(expr)

    # ------------------------------------------------------------ 表与基础表达式
    def table_ref(self, table: TableInfo) -> sa.TableClause:
        """按目录快照构造 SQLAlchemy 表对象。"""
        cols = [sa.column(f.physical_name, sa_type_for(f)) for f in table.fields.values()]
        schema = table.physical_schema or None
        return sa.table(table.physical_name, *cols, schema=schema)

    def canonical_key(self, cols: Sequence[tuple[sa.ColumnElement, str]]) -> sa.ColumnElement:
        """单列键直接返回；组合键采用长度前缀编码，避免分隔符碰撞。"""
        if len(cols) == 1:
            return cols[0][0]
        parts: list[sa.ColumnElement] = []
        for idx, (col, _) in enumerate(cols):
            if idx > 0:
                parts.append(sa.literal("|"))
            as_text = self.cast_text(col)
            parts.append(self.cast_text(self.char_length(as_text)))
            parts.append(sa.literal(":"))
            parts.append(as_text)
        return self.concat_text(*parts)

    def key_hash_cols(self, cols: Sequence[tuple[sa.ColumnElement, str]]) -> sa.ColumnElement:
        """业务键（单列或组合键）的 MD5 前 14 位整数哈希。"""
        if len(cols) == 1:
            return self.key_hash(cols[0][0], cols[0][1])
        any_null = sa.or_(*(c.is_(None) for c, _ in cols))
        return sa.case((any_null, sa.null()), else_=self.key_hash(self.canonical_key(cols), "text"))

    def distinct_key_count(self, cols: Sequence[tuple[sa.ColumnElement, str]]) -> sa.ColumnElement:
        """精确去重键数统计；组合键任一列为空时不计入去重数。"""
        if len(cols) == 1:
            return sa.func.count(sa.distinct(self.text_expr_if_text(cols[0][0], cols[0][1])))
        any_null = sa.or_(*(c.is_(None) for c, _ in cols))
        encoded = sa.case((any_null, sa.null()), else_=self.text_expr(self.canonical_key(cols)))
        return sa.func.count(sa.distinct(encoded))

    def eq_expr(self, left: sa.ColumnElement, right: Any, data_type: str) -> sa.ColumnElement:
        """按协议规则做精确相等比较。"""
        if data_type == "text":
            rhs = (
                self.text_expr(right)
                if isinstance(right, sa.ColumnElement)
                else self.text_expr(sa.bindparam(None, right, type_=sa.UnicodeText()))
            )
            return self.text_expr(left) == rhs
        return left == right

    def join_on(
        self,
        left_from: Any,
        right_from: Any,
        pairs: Sequence[tuple[FieldInfo, FieldInfo]],
    ) -> sa.ColumnElement:
        """构造两表连接条件，文本键严格区分大小写与尾部空格。"""
        preds = [
            self.eq_expr(
                left_from.c[fa.physical_name],
                right_from.c[fb.physical_name],
                fa.data_type,
            )
            for fa, fb in pairs
        ]
        return sa.and_(*preds) if len(preds) > 1 else preds[0]

    def cond_expr(
        self,
        cond: Cond | SearchCond,
        resolve_col: Callable[[FieldAt], sa.ColumnElement],
    ) -> sa.ColumnElement:
        """把计算树的过滤条件翻译为参数化 SQLAlchemy 布尔表达式。"""
        if isinstance(cond, SearchCond):
            if not cond.columns:
                return sa.false()
            preds = [
                self.text_search(
                    resolve_col(col), col.field.data_type, cond.text, contains=cond.contains
                )
                for col in cond.columns
            ]
            return sa.or_(*preds) if len(preds) > 1 else preds[0]

        op = cond.op
        if op == "never":
            return sa.false()
        raw_col = resolve_col(cond.column)
        dtype = cond.column.field.data_type
        if op == "is_null":
            return raw_col.is_(None)
        if op == "not_null":
            return raw_col.is_not(None)

        col = self.text_expr_if_text(raw_col, dtype)
        vals = cond.values
        if op == "in":
            if not vals:
                return sa.false()
            if dtype == "text":
                return (
                    sa.or_(*(self.eq_expr(raw_col, v, dtype) for v in vals))
                    if len(vals) == 1
                    else col.in_(
                        [
                            self.text_expr(sa.bindparam(None, v, type_=sa.UnicodeText()))
                            for v in vals
                        ]
                    )
                )
            return col.in_(list(vals))
        if op == "not_in":
            # 协议硬约束：not_in 必须保留空值行，避免静默漏单
            if not vals:
                return sa.true()
            if dtype == "text":
                inner = col.in_(
                    [self.text_expr(sa.bindparam(None, v, type_=sa.UnicodeText())) for v in vals]
                )
                return sa.or_(raw_col.is_(None), sa.not_(inner))
            return sa.or_(raw_col.is_(None), col.not_in(list(vals)))
        if op == "in_window":
            return sa.and_(raw_col >= vals[0], raw_col < vals[1])
        if op == "between":
            if dtype == "text":
                v0 = self.text_expr(sa.bindparam(None, vals[0], type_=sa.UnicodeText()))
                v1 = self.text_expr(sa.bindparam(None, vals[1], type_=sa.UnicodeText()))
                return sa.and_(col >= v0, col <= v1)
            return sa.and_(col >= vals[0], col <= vals[1])
        val = vals[0]
        if dtype == "text":
            rhs = self.text_expr(sa.bindparam(None, val, type_=sa.UnicodeText()))
        else:
            rhs = val
        if op == "eq":
            return col == rhs
        if op == "ne":
            return col != rhs
        if op == "gt":
            return col > rhs
        if op == "ge":
            return col >= rhs
        if op == "lt":
            return col < rhs
        if op == "le":
            return col <= rhs
        raise RuleViolation("ENGINE_UNSUPPORTED", f"不支持的条件运算：{op}")

    def node_expr(
        self, node: Node, resolve_leaf: Callable[[Leaf], sa.ColumnElement]
    ) -> sa.ColumnElement:
        """把计算树公式节点翻译为精确十进制 SQLAlchemy 表达式。"""
        if isinstance(node, Leaf):
            return resolve_leaf(node)
        if isinstance(node, Const):
            if node.value is None:
                return sa.null()
            return self.cast_decimal(sa.literal(node.value))
        assert isinstance(node, Op)
        op = node.op
        if op == "coalesce":
            return sa.func.coalesce(*(self.node_expr(a, resolve_leaf) for a in node.args))
        if op == "if":
            cond_node, then_node, else_node = node.args
            assert isinstance(cond_node, Op) and cond_node.op in COMPARE
            lhs = self.node_expr(cond_node.args[0], resolve_leaf)
            rhs = self.node_expr(cond_node.args[1], resolve_leaf)
            cmp_expr = self._compare_expr(cond_node.op, lhs, rhs)
            then_e = self.node_expr(then_node, resolve_leaf)
            else_e = self.node_expr(else_node, resolve_leaf)
            # 协议语义：比较任一侧为空时条件无法判断，if 结果必须为空而非落入 else
            return sa.case(
                (sa.or_(lhs.is_(None), rhs.is_(None)), sa.null()),
                (cmp_expr, then_e),
                else_=else_e,
            )
        if op in COMPARE:
            lhs = self.node_expr(node.args[0], resolve_leaf)
            rhs = self.node_expr(node.args[1], resolve_leaf)
            return self._compare_expr(op, lhs, rhs)
        compiled = [self.node_expr(a, resolve_leaf) for a in node.args]
        if op == "add":
            acc = self.cast_decimal(compiled[0])
            for item in compiled[1:]:
                acc = acc + self.cast_decimal(item)
            return acc
        if op == "sub":
            return self.cast_decimal(compiled[0]) - self.cast_decimal(compiled[1])
        if op == "mul":
            acc = self.cast_decimal(compiled[0])
            for item in compiled[1:]:
                acc = acc * self.cast_decimal(item)
            return acc
        if op == "div":
            return self.row_div(compiled[0], compiled[1])
        raise RuleViolation("ENGINE_UNSUPPORTED", f"不支持的公式运算：{op}")

    def _compare_expr(
        self, op: str, lhs: sa.ColumnElement, rhs: sa.ColumnElement
    ) -> sa.ColumnElement:
        a, b = self.cast_decimal(lhs), self.cast_decimal(rhs)
        return {
            "eq": a == b,
            "ne": a != b,
            "gt": a > b,
            "ge": a >= b,
            "lt": a < b,
            "le": a <= b,
        }[op]

    def empty_input_expr(
        self, nodes: Sequence[Node], resolve_leaf: Callable[[Leaf], sa.ColumnElement]
    ) -> sa.ColumnElement:
        """若任意输入叶节点为 NULL（且未设默认值），返回 1，否则返回 0。"""
        unique_leaves: list[Leaf] = []
        for node in nodes:
            for leaf in leaves(node):
                if leaf.kind != "row" and leaf not in unique_leaves:
                    unique_leaves.append(leaf)
        if not unique_leaves:
            return sa.literal(0)
        conds = [resolve_leaf(leaf).is_(None) for leaf in unique_leaves]
        return sa.case((sa.or_(*conds), 1), else_=0)

    def nulls_last_order(
        self, expr: sa.ColumnElement, data_type: str, *, desc: bool
    ) -> tuple[sa.ColumnElement, sa.ColumnElement]:
        """显式空值排后，屏蔽不同数据库默认的 NULL 排序差异。"""
        null_flag = sa.case((expr.is_(None), 1), else_=0).asc()
        val_expr = self.text_expr_if_text(expr, data_type)
        return (null_flag, val_expr.desc() if desc else val_expr.asc())

    def keyset_after(
        self,
        sort_cols: Sequence[tuple[sa.ColumnElement, str, bool]],
        cursor: Sequence[Any],
    ) -> sa.ColumnElement:
        """构造稳定排序键续读的字典序游标过滤条件（与 ``nulls_last_order`` 一致）。"""
        branches: list[sa.ColumnElement] = []
        prefix_eq: list[sa.ColumnElement] = []
        for (raw_col, dtype, is_desc), val in zip(sort_cols, cursor, strict=True):
            col = self.text_expr_if_text(raw_col, dtype)
            if val is None:
                # 当前游标已处于空值尾段，此列之后不再有更大/更小的值
                prefix_eq.append(raw_col.is_(None))
                continue
            rhs = (
                self.text_expr(sa.bindparam(None, val, type_=sa.UnicodeText()))
                if dtype == "text"
                else val
            )
            after_here = (
                sa.or_(col < rhs, raw_col.is_(None))
                if is_desc
                else sa.or_(col > rhs, raw_col.is_(None))
            )
            branches.append(sa.and_(*prefix_eq, after_here) if prefix_eq else after_here)
            prefix_eq.append(col == rhs)
        return sa.or_(*branches) if branches else sa.false()

    # ------------------------------------------------------------ 合并与拆分
    def build_combined(self, specs: Sequence[StatementSpec]) -> Statement:
        """把多条语句合并为一条带标记列的 ``UNION ALL``，用于语句级一致读取。"""
        max_cols = max((len(spec.schema) for spec in specs), default=0)
        parts: list[sa.Select] = []
        for idx, spec in enumerate(specs):
            sub = spec.statement.select.subquery(f"u_{idx}")
            sub_cols = list(sub.c)
            projected: list[sa.ColumnElement] = [
                self.combine_tag(spec.statement.name).label("_tag")
            ]
            for c_idx in range(max_cols):
                if c_idx < len(sub_cols):
                    projected.append(self.combine_cast(sub_cols[c_idx]).label(f"_c{c_idx}"))
                else:
                    projected.append(self.combine_null().label(f"_c{c_idx}"))
            parts.append(sa.select(*projected).select_from(sub))
        query = sa.union_all(*parts) if len(parts) > 1 else parts[0]
        return _stmt(
            name="combined",
            select=query,
            max_rows=sum(spec.statement.max_rows for spec in specs),
        )

    def split_combined(
        self, specs: Sequence[StatementSpec], rows: Sequence[tuple[Any, ...]]
    ) -> dict[str, list[tuple[Any, ...]]]:
        """把 ``combined`` 返回的行按标记列无损拆回各条语句并还原类型。"""
        schemas = {spec.statement.name: spec.schema for spec in specs}
        out: dict[str, list[tuple[Any, ...]]] = {spec.statement.name: [] for spec in specs}
        for row in rows:
            tag = str(row[0])
            schema = schemas[tag]
            values = tuple(
                deserialize_combined_value(row[1 + i], kind) for i, kind in enumerate(schema)
            )
            out[tag].append(values)
        return out

    # ------------------------------------------------------------ 辅助工具语句
    def build_coverage(
        self, tree: Tree, *, row_limit_conds: Sequence[Cond] = ()
    ) -> StatementSpec | None:
        """归期字段最大时间查询，仅附带分享强制范围（不带时间窗筛选）。"""
        if tree.period is None:
            return None
        b = self.table_ref(tree.base).alias("cov_b")
        env: dict[str, Any] = {"base": b}
        src: Any = b
        needed_lookups = set()
        if tree.period.at != "base":
            needed_lookups.add(tree.period.at)
        for cond in row_limit_conds:
            if cond.column.at != "base":
                needed_lookups.add(cond.column.at)
        for lk_id in sorted(needed_lookups):
            lk = tree.lookups[lk_id]
            cur = b
            for si, step in enumerate(lk.steps):
                nxt = self.table_ref(step.right).alias(f"cov_{lk_id}_{si}")
                src = src.outerjoin(nxt, self.join_on(cur, nxt, step.pairs))
                cur = nxt
            env[lk_id] = cur

        def resolve_col(col: FieldAt) -> sa.ColumnElement:
            return env[col.at].c[col.field.physical_name]

        period_expr = resolve_col(tree.period)
        where = [self.cond_expr(c, resolve_col) for c in row_limit_conds]
        stmt = sa.select(sa.func.max(period_expr).label("latest")).select_from(src)
        if where:
            stmt = stmt.where(*where)
        kind = field_column_kind(tree.period.field.data_type)
        return StatementSpec(_stmt("coverage", stmt, max_rows=1), (kind,))

    def build_members(self, tree: Tree, target: FieldAt, keyword: str | None) -> Statement:
        """成员筛选候选值：去重非空值，按文本排序，受固定过滤和分享范围限制。"""
        b = self.table_ref(tree.base).alias("mem_b")
        env: dict[str, Any] = {"base": b}
        src: Any = b
        needed_lookups = set()
        if target.at != "base":
            needed_lookups.add(target.at)
        for cond in tree.filters:
            if isinstance(cond, Cond) and cond.column.at != "base":
                needed_lookups.add(cond.column.at)
            elif isinstance(cond, SearchCond):
                for c in cond.columns:
                    if c.at != "base":
                        needed_lookups.add(c.at)
        for lk_id in sorted(needed_lookups):
            lk = tree.lookups[lk_id]
            cur = b
            for si, step in enumerate(lk.steps):
                nxt = self.table_ref(step.right).alias(f"mem_{lk_id}_{si}")
                src = src.outerjoin(nxt, self.join_on(cur, nxt, step.pairs))
                cur = nxt
            env[lk_id] = cur

        def resolve_col(col: FieldAt) -> sa.ColumnElement:
            return env[col.at].c[col.field.physical_name]

        raw_target = resolve_col(target)
        as_text = self.text_expr(self.cast_text(raw_target))
        where: list[sa.ColumnElement] = [raw_target.is_not(None)]
        for cond in tree.filters:
            where.append(self.cond_expr(cond, resolve_col))
        if keyword:
            where.append(
                self.text_search(raw_target, target.field.data_type, keyword, contains=True)
            )
        stmt = (
            sa.select(as_text.label("item"))
            .distinct()
            .select_from(src)
            .where(*where)
            .order_by(as_text.asc())
            .limit(MEMBERS_MAX + 1)
        )
        return _stmt("members", stmt, max_rows=MEMBERS_MAX + 1)

    def build_key_stats(
        self, catalog: Catalog, table_id: str, groups: Sequence[Sequence[str]]
    ) -> list[Statement]:
        """统计若干组列在整张表上的行数、不同值数和空值行数。"""
        table = catalog.tables[table_id]
        tbl = self.table_ref(table).alias("ks_t")
        out: list[Statement] = []
        for idx, group in enumerate(groups):
            fields = [table.fields[fid] for fid in group]
            cols = [(tbl.c[f.physical_name], f.data_type) for f in fields]
            any_null = sa.or_(*(c.is_(None) for c, _ in cols))
            stmt = sa.select(
                sa.func.count().label("rows"),
                self.distinct_key_count(cols).label("distinct_count"),
                sa.func.coalesce(sa.func.sum(sa.case((any_null, 1), else_=0)), 0).label(
                    "null_rows"
                ),
            ).select_from(tbl)
            out.append(_stmt(f"key_stats_{idx}", stmt, max_rows=1))
        return out

    def build_match_stats(
        self, catalog: Catalog, pairs: Sequence[tuple[str, str]], samples: int
    ) -> list[Statement]:
        """统计多侧键列在一侧的匹配率与目标唯一性；需要时另取示例键。"""
        from_fields = [catalog.field(a) for a, _ in pairs]
        to_fields = [catalog.field(b) for _, b in pairs]
        assert all(f is not None for f in from_fields) and all(f is not None for f in to_fields)
        f_list = [f for f in from_fields if f is not None]
        t_list = [f for f in to_fields if f is not None]
        from_table = catalog.tables[f_list[0].table_id]
        to_table = catalog.tables[t_list[0].table_id]

        ft = self.table_ref(from_table).alias("ms_from")
        tt = self.table_ref(to_table).alias("ms_to")
        from_cols = [(ft.c[f.physical_name], f.data_type) for f in f_list]
        from_any_null = sa.or_(*(c.is_(None) for c, _ in from_cols))
        join_pred = self.join_on(ft, tt, list(zip(f_list, t_list, strict=True)))

        matched_exists = sa.exists(sa.select(sa.literal(1)).select_from(tt).where(join_pred))
        summary = sa.select(
            sa.func.count().label("from_rows"),
            sa.func.coalesce(
                sa.func.sum(sa.case((sa.and_(sa.not_(from_any_null), matched_exists), 1), else_=0)),
                0,
            ).label("matched_rows"),
            sa.func.coalesce(sa.func.sum(sa.case((from_any_null, 1), else_=0)), 0).label(
                "null_keys"
            ),
        ).select_from(ft)

        tt2 = self.table_ref(to_table).alias("ms_to_uniq")
        to_cols2 = [(tt2.c[f.physical_name], f.data_type) for f in t_list]
        to_any_null2 = sa.or_(*(c.is_(None) for c, _ in to_cols2))
        target_unique = sa.select(
            sa.func.count().label("rows"),
            self.distinct_key_count(to_cols2).label("distinct_count"),
            sa.func.coalesce(sa.func.sum(sa.case((to_any_null2, 1), else_=0)), 0).label(
                "null_rows"
            ),
        ).select_from(tt2)

        stmts = [
            _stmt("match_summary", summary, max_rows=1),
            _stmt("target_unique", target_unique, max_rows=1),
        ]
        if samples > 0:
            limit_n = min(samples, 5)
            ft_s = self.table_ref(from_table).alias("ms_sf")
            tt_s = self.table_ref(to_table).alias("ms_st")
            f_s_cols = [(ft_s.c[f.physical_name], f.data_type) for f in f_list]
            t_s_cols = [(tt_s.c[f.physical_name], f.data_type) for f in t_list]
            f_s_null = sa.or_(*(c.is_(None) for c, _ in f_s_cols))
            f_text = self.cast_text(self.canonical_key(f_s_cols))
            t_text = self.cast_text(self.canonical_key(t_s_cols))
            sample_q = (
                sa.select(f_text.label("from_key"), t_text.label("to_key"))
                .distinct()
                .select_from(
                    ft_s.join(
                        tt_s, self.join_on(ft_s, tt_s, list(zip(f_list, t_list, strict=True)))
                    )
                )
                .where(sa.not_(f_s_null))
                .limit(limit_n)
            )
            stmts.append(_stmt("match_samples", sample_q, max_rows=limit_n))
        return stmts

    # ------------------------------------------------------------ 主查询构造
    def _build_main_kept_and_rollups(
        self,
        tree: Tree,
        used_rollups: Sequence[Rollup],
        extra_field_ats: Sequence[FieldAt],
        lookup_presence_ids: Sequence[str],
        *,
        prefix: str,
        include_dims: bool,
    ) -> tuple[Any, dict[str, str], dict[str, str], dict[str, str], dict[str, Any]]:
        """构造主查询共用的 ``kept`` CTE 及所有预汇总 CTE，返回连接后的 FROM 源与列映射。"""
        b = self.table_ref(tree.base).alias(f"{prefix}b")
        env: dict[str, Any] = {"base": b}
        lk_right_keys: dict[str, sa.ColumnElement] = {}
        src: Any = b
        for lk_id, lk in tree.lookups.items():
            cur = b
            for si, step in enumerate(lk.steps):
                nxt = self.table_ref(step.right).alias(f"{prefix}{lk_id}_{si}")
                src = src.outerjoin(nxt, self.join_on(cur, nxt, step.pairs))
                cur = nxt
            env[lk_id] = cur
            last_right_field = lk.steps[-1].pairs[0][1]
            lk_right_keys[lk_id] = cur.c[last_right_field.physical_name]

        def resolve_col(col: FieldAt) -> sa.ColumnElement:
            return env[col.at].c[col.field.physical_name]

        pick: list[sa.ColumnElement] = []
        for gi, g in enumerate(tree.grain):
            pick.append(b.c[g.physical_name].label(f"k_{gi}"))

        if include_dims:
            for di, dim in enumerate(tree.dims):
                raw_d = resolve_col(dim.column)
                if dim.bucket:
                    d_expr = self.time_bucket(
                        raw_d, dim.bucket, dim.column.field, tree.catalog.timezone
                    )
                else:
                    d_expr = self.text_expr_if_text(raw_d, dim.column.field.data_type)
                pick.append(d_expr.label(f"d_{di}"))

        field_aliases: dict[str, str] = {}
        for fi, fa in enumerate(extra_field_ats):
            key = f"{fa.at}:{fa.field.id}"
            if key in field_aliases:
                continue
            alias_name = f"f_{fi}"
            field_aliases[key] = alias_name
            pick.append(resolve_col(fa).label(alias_name))

        presence_aliases: dict[str, str] = {}
        for pi, lk_id in enumerate(lookup_presence_ids):
            if lk_id in presence_aliases:
                continue
            alias_name = f"p_{pi}"
            presence_aliases[lk_id] = alias_name
            pick.append(sa.case((lk_right_keys[lk_id].is_(None), 0), else_=1).label(alias_name))

        where = [self.cond_expr(c, resolve_col) for c in tree.filters]
        kept_select = sa.select(*pick).select_from(src)
        if where:
            kept_select = kept_select.where(*where)
        kept = kept_select.cte(f"{prefix}kept")

        out_from: Any = kept
        measure_ctes: dict[str, Any] = {}
        measure_cols: dict[str, str] = {}
        for rui, ru in enumerate(used_rollups):
            f_tbl = self.table_ref(ru.table).alias(f"{prefix}rf_{rui}")
            ru_src: Any = f_tbl
            cur = f_tbl
            for si, step in enumerate(ru.steps[:-1]):
                nxt = self.table_ref(step.right).alias(f"{prefix}rs_{rui}_{si}")
                ru_src = ru_src.join(nxt, self.join_on(cur, nxt, step.pairs))
                cur = nxt
            last_step = ru.steps[-1]
            # 按基表 grain 顺序对齐最后一步外键列
            base_to_left = {fb.id: cur.c[fa.physical_name] for fa, fb in last_step.pairs}
            ru_key_cols = [base_to_left[g.id] for g in tree.grain]

            ru_pick: list[sa.ColumnElement] = [
                self.text_expr_if_text(kc, g.data_type).label(f"k_{gi}")
                for gi, (kc, g) in enumerate(zip(ru_key_cols, tree.grain, strict=True))
            ]
            for mi, ms in enumerate(ru.measures):
                m_alias = f"m_{mi}"
                measure_cols[ms.id] = m_alias
                if ms.agg == "count_rows":
                    agg_expr = sa.func.count()
                else:
                    assert ms.field is not None
                    col_e = f_tbl.c[ms.field.physical_name]
                    agg_expr = {
                        "sum": sa.func.sum(col_e),
                        "min": sa.func.min(col_e),
                        "max": sa.func.max(col_e),
                    }[ms.agg]
                ru_pick.append(agg_expr.label(m_alias))

            ru_where: list[sa.ColumnElement] = [
                self.cond_expr(rf, lambda fa, _f=f_tbl: _f.c[fa.field.physical_name])
                for rf in ru.filters
            ]
            if len(tree.grain) == 1:
                g0 = tree.grain[0]
                if g0.data_type == "text":
                    ru_where.append(
                        self.text_expr(ru_key_cols[0]).in_(sa.select(self.text_expr(kept.c.k_0)))
                    )
                else:
                    ru_where.append(ru_key_cols[0].in_(sa.select(kept.c.k_0)))
            else:
                exists_preds = [
                    self.eq_expr(kc, kept.c[f"k_{gi}"], g.data_type)
                    for gi, (kc, g) in enumerate(zip(ru_key_cols, tree.grain, strict=True))
                ]
                ru_where.append(sa.exists(sa.select(sa.literal(1)).where(*exists_preds)))

            group_keys = [
                self.text_expr_if_text(kc, g.data_type)
                for kc, g in zip(ru_key_cols, tree.grain, strict=True)
            ]
            ru_cte = (
                sa.select(*ru_pick)
                .select_from(ru_src)
                .where(*ru_where)
                .group_by(*group_keys)
                .cte(f"{prefix}ru_{rui}")
            )
            join_preds = [
                self.eq_expr(ru_cte.c[f"k_{gi}"], kept.c[f"k_{gi}"], g.data_type)
                for gi, g in enumerate(tree.grain)
            ]
            out_from = out_from.outerjoin(
                ru_cte, sa.and_(*join_preds) if len(join_preds) > 1 else join_preds[0]
            )
            for ms in ru.measures:
                measure_ctes[ms.id] = ru_cte

        return (
            out_from,
            field_aliases,
            presence_aliases,
            measure_cols,
            {
                "kept": kept,
                "measure_ctes": measure_ctes,
            },
        )

    def _make_main_leaf_resolver(
        self,
        kept: Any,
        field_aliases: Mapping[str, str],
        presence_aliases: Mapping[str, str],
        measure_ctes: Mapping[str, Any],
        measure_cols: Mapping[str, str],
    ) -> Callable[[Leaf], sa.ColumnElement]:
        """主查询外层叶节点解析：严格区分缺失行（``when_missing``）与空单元格（``empty_as``）。"""

        def resolve(leaf: Leaf) -> sa.ColumnElement:
            if leaf.kind == "row":
                return sa.literal(1)
            if leaf.kind == "measure":
                assert leaf.measure is not None
                col = measure_ctes[leaf.measure].c[measure_cols[leaf.measure]]
                if leaf.missing is not None:
                    return sa.func.coalesce(col, self.cast_decimal(sa.literal(leaf.missing)))
                return col
            assert leaf.column is not None
            col = kept.c[field_aliases[f"{leaf.column.at}:{leaf.column.field.id}"]]
            if leaf.column.at == "base":
                if leaf.empty is not None:
                    return sa.func.coalesce(col, self.cast_decimal(sa.literal(leaf.empty)))
                return col
            present = kept.c[presence_aliases[leaf.column.at]]
            present_val = (
                sa.func.coalesce(col, self.cast_decimal(sa.literal(leaf.empty)))
                if leaf.empty is not None
                else col
            )
            if leaf.missing is not None:
                return sa.case(
                    (present == 0, self.cast_decimal(sa.literal(leaf.missing))),
                    else_=present_val,
                )
            return sa.case((present == 0, sa.null()), else_=present_val)

        return resolve

    def build_aggregate_main(
        self,
        tree: Tree,
        used_rollups: Sequence[Rollup],
        *,
        grouped: bool,
        name: str,
        prefix: str,
    ) -> StatementSpec:
        """构造分组统计的主查询（按组汇总或总计）。"""
        metric_nodes: list[Node] = []
        for m in tree.metrics:
            if m.value is not None:
                metric_nodes.append(m.value)
            if m.under is not None:
                metric_nodes.append(m.under)
        extra_fields: list[FieldAt] = []
        presence_ids: list[str] = []
        for n in metric_nodes:
            for leaf in leaves(n):
                if leaf.kind == "field" and leaf.column is not None:
                    extra_fields.append(leaf.column)
                    if leaf.column.at != "base":
                        presence_ids.append(leaf.column.at)

        out_from, field_aliases, presence_aliases, measure_cols, meta = (
            self._build_main_kept_and_rollups(
                tree,
                used_rollups,
                extra_fields,
                presence_ids,
                prefix=prefix,
                include_dims=grouped,
            )
        )
        kept = meta["kept"]
        resolve_leaf = self._make_main_leaf_resolver(
            kept, field_aliases, presence_aliases, meta["measure_ctes"], measure_cols
        )

        grain_cols = [(kept.c[f"k_{gi}"], g.data_type) for gi, g in enumerate(tree.grain)]
        select_cols: list[sa.ColumnElement] = []
        schema: list[ColumnKind] = []
        group_by_cols: list[sa.ColumnElement] = []

        if grouped:
            for di, dim in enumerate(tree.dims):
                d_col = kept.c[f"d_{di}"]
                select_cols.append(d_col.label(f"d_{di}"))
                group_by_cols.append(d_col)
                schema.append(
                    "text" if dim.bucket else field_column_kind(dim.column.field.data_type)
                )

        select_cols.append(sa.func.count().label("_rows"))
        schema.append("int")
        select_cols.append(self.distinct_key_count(grain_cols).label("_distinct_keys"))
        schema.append("int")
        select_cols.append(
            sa.func.coalesce(sa.func.sum(self.key_hash_cols(grain_cols)), 0).label("_checksum")
        )
        schema.append("int")

        for mi, metric in enumerate(tree.metrics):
            if metric.agg == "count_rows":
                select_cols.append(sa.func.count().label(f"m_{mi}"))
                schema.append("int")
            elif metric.agg == "sum":
                assert metric.value is not None
                expr = self.node_expr(metric.value, resolve_leaf)
                select_cols.append(sa.func.sum(expr).label(f"m_{mi}"))
                schema.append("decimal")
            elif metric.agg == "avg":
                assert metric.value is not None
                expr = self.node_expr(metric.value, resolve_leaf)
                select_cols.append(sa.func.sum(expr).label(f"m_{mi}_num"))
                schema.append("decimal")
                select_cols.append(sa.func.count(expr).label(f"m_{mi}_den"))
                schema.append("int")
            elif metric.agg == "ratio":
                assert metric.value is not None and metric.under is not None
                over_e = self.node_expr(metric.value, resolve_leaf)
                under_e = self.node_expr(metric.under, resolve_leaf)
                select_cols.append(sa.func.sum(over_e).label(f"m_{mi}_num"))
                schema.append("decimal")
                select_cols.append(sa.func.sum(under_e).label(f"m_{mi}_den"))
                schema.append("decimal")
            elif metric.agg in ("min", "max"):
                assert metric.value is not None
                expr = self.node_expr(metric.value, resolve_leaf)
                fn = sa.func.min if metric.agg == "min" else sa.func.max
                select_cols.append(fn(expr).label(f"m_{mi}"))
                schema.append(field_column_kind(metric.value.type))
            elif metric.agg == "count_distinct":
                assert metric.value is not None
                expr = self.node_expr(metric.value, resolve_leaf)
                select_cols.append(
                    sa.func.count(
                        sa.distinct(self.text_expr_if_text(expr, metric.value.type))
                    ).label(f"m_{mi}")
                )
                schema.append("int")
            else:
                raise RuleViolation("ENGINE_UNSUPPORTED", f"不支持的汇总方式：{metric.agg}")

        # 统计因输入为空而未计入合计的行数（仅作为不阻断提示）
        if metric_nodes:
            empty_flag = self.empty_input_expr(metric_nodes, resolve_leaf)
            select_cols.append(sa.func.coalesce(sa.func.sum(empty_flag), 0).label("_empty_rows"))
        else:
            select_cols.append(sa.literal(0).label("_empty_rows"))
        schema.append("int")

        stmt = sa.select(*select_cols).select_from(out_from)
        if group_by_cols:
            stmt = stmt.group_by(*group_by_cols)
        max_rows = AGGREGATE_MAX_GROUPS if grouped else 1
        return StatementSpec(_stmt(name, stmt, max_rows=max_rows), tuple(schema))

    # ------------------------------------------------------------ 基准查询构造
    def _keymap_subquery(
        self,
        table: TableInfo,
        key_fields: Sequence[FieldInfo],
        extra_fields: Sequence[FieldInfo],
        alias: str,
    ) -> Any:
        """把一张表按已确认业务键去重：每个键只留一行，``_n`` 大于 1 说明键重复。"""
        t = self.table_ref(table).alias(f"{alias}_t")
        seen: set[str] = {f.id for f in key_fields}
        pick: list[sa.ColumnElement] = [
            self.text_expr_if_text(t.c[f.physical_name], f.data_type).label(f"k_{i}")
            for i, f in enumerate(key_fields)
        ]
        for ef in extra_fields:
            if ef.id in seen:
                continue
            seen.add(ef.id)
            pick.append(self.any_value_agg(t.c[ef.physical_name], ef.data_type).label(ef.id))
        pick.append(sa.func.count().label("_n"))
        group_cols = [self.text_expr_if_text(t.c[f.physical_name], f.data_type) for f in key_fields]
        return sa.select(*pick).select_from(t).group_by(*group_cols).subquery(alias)

    def _join_keymap(
        self,
        src: Any,
        left_cols: Sequence[tuple[sa.ColumnElement, str]],
        km: Any,
        *,
        outer: bool,
    ) -> Any:
        preds = [
            self.eq_expr(col, km.c[f"k_{i}"], dtype) for i, (col, dtype) in enumerate(left_cols)
        ]
        on = sa.and_(*preds) if len(preds) > 1 else preds[0]
        return src.outerjoin(km, on) if outer else src.join(km, on)

    def _needed_lookup_fields(
        self,
        tree: Tree,
        lookup_key_steps: Mapping[str, tuple[BaselineKeyStep, ...]],
        extra_field_ats: Sequence[FieldAt],
    ) -> dict[tuple[str, int], list[FieldInfo]]:
        """计算基准查询中每个 lookup 沿途 keymap 需要携带哪些列。"""
        by_step: dict[tuple[str, int], dict[str, FieldInfo]] = {}

        def need(lk_id: str, step_idx: int, field: FieldInfo) -> None:
            by_step.setdefault((lk_id, step_idx), {})[field.id] = field

        for lk_id, steps in lookup_key_steps.items():
            for si in range(len(steps) - 1):
                for rf in steps[si + 1].ref_fields:
                    need(lk_id, si, rf)

        def register_fa(fa: FieldAt) -> None:
            if fa.at != "base" and fa.at in lookup_key_steps:
                need(fa.at, len(lookup_key_steps[fa.at]) - 1, fa.field)

        for dim in tree.dims:
            register_fa(dim.column)
        for cond in tree.filters:
            if isinstance(cond, Cond):
                register_fa(cond.column)
            else:
                for col in cond.columns:
                    register_fa(col)
        for fa in extra_field_ats:
            register_fa(fa)
        return {k: list(v.values()) for k, v in by_step.items()}

    def _build_baseline_base_from(
        self,
        tree: Tree,
        base_identity: tuple[FieldInfo, ...],
        lookup_key_steps: Mapping[str, tuple[BaselineKeyStep, ...]],
        extra_field_ats: Sequence[FieldAt],
        *,
        prefix: str,
    ) -> tuple[
        Any, Any, Callable[[FieldAt], sa.ColumnElement], list[Any], dict[str, sa.ColumnElement]
    ]:
        """按已确认业务键与引用键构造基准 ``base + lookups`` 连接图，绝不读取计划关系。"""
        b = self.table_ref(tree.base).alias(f"{prefix}b")
        base_km = self._keymap_subquery(tree.base, base_identity, (), f"{prefix}bkm")
        base_id_cols = [(b.c[f.physical_name], f.data_type) for f in base_identity]
        src = self._join_keymap(b, base_id_cols, base_km, outer=True)
        keymaps: list[Any] = [base_km]

        step_fields = self._needed_lookup_fields(tree, lookup_key_steps, extra_field_ats)
        lk_sources: dict[str, Any] = {}
        lk_key_cols: dict[str, sa.ColumnElement] = {}
        lk_target_ids: dict[str, dict[str, str]] = {}

        for lk_id, steps in lookup_key_steps.items():
            cur_source: Any = b
            cur_is_raw = True
            cur_target_map: dict[str, str] = {}
            for si, step in enumerate(steps):
                target_fields = step.target_fields
                km = self._keymap_subquery(
                    step.right,
                    target_fields,
                    step_fields.get((lk_id, si), ()),
                    f"{prefix}{lk_id}_{si}",
                )
                left_cols = [
                    (
                        cur_source.c[rf.physical_name]
                        if cur_is_raw
                        else cur_source.c[cur_target_map.get(rf.id, rf.id)],
                        rf.data_type,
                    )
                    for rf in step.ref_fields
                ]
                src = self._join_keymap(src, left_cols, km, outer=True)
                keymaps.append(km)
                cur_source = km
                cur_is_raw = False
                cur_target_map = {tf.id: f"k_{ti}" for ti, tf in enumerate(target_fields)}
            lk_sources[lk_id] = cur_source
            lk_key_cols[lk_id] = cur_source.c.k_0
            lk_target_ids[lk_id] = cur_target_map

        def resolve_col(col: FieldAt) -> sa.ColumnElement:
            if col.at == "base":
                return b.c[col.field.physical_name]
            tmap = lk_target_ids[col.at]
            return lk_sources[col.at].c[tmap.get(col.field.id, col.field.id)]

        return src, b, resolve_col, keymaps, lk_key_cols

    def build_aggregate_baseline_base(
        self,
        tree: Tree,
        base_identity: tuple[FieldInfo, ...],
        lookup_key_steps: Mapping[str, tuple[BaselineKeyStep, ...]],
        base_metrics: Sequence[tuple[int, str, Node | None, Node | None]],
        *,
        grouped: bool,
        name: str,
        prefix: str,
    ) -> StatementSpec:
        """策略 1 基准基表查询：只查基表和已确认引用键路径，输出键统计、重复标记与基表指标。"""
        extra_fields: list[FieldAt] = []
        for _, _, v_node, u_node in base_metrics:
            for n in (v_node, u_node):
                if n is None:
                    continue
                for leaf in leaves(n):
                    if leaf.kind == "field" and leaf.column is not None:
                        extra_fields.append(leaf.column)

        src, b, resolve_col, keymaps, lk_key_cols = self._build_baseline_base_from(
            tree, base_identity, lookup_key_steps, extra_fields, prefix=prefix
        )

        def resolve_leaf(leaf: Leaf) -> sa.ColumnElement:
            if leaf.kind == "row":
                return sa.literal(1)
            assert leaf.kind == "field" and leaf.column is not None
            col = resolve_col(leaf.column)
            if leaf.column.at == "base":
                if leaf.empty is not None:
                    return sa.func.coalesce(col, self.cast_decimal(sa.literal(leaf.empty)))
                return col
            lk_key = lk_key_cols[leaf.column.at]
            present_val = (
                sa.func.coalesce(col, self.cast_decimal(sa.literal(leaf.empty)))
                if leaf.empty is not None
                else col
            )
            if leaf.missing is not None:
                return sa.case(
                    (lk_key.is_(None), self.cast_decimal(sa.literal(leaf.missing))),
                    else_=present_val,
                )
            return sa.case((lk_key.is_(None), sa.null()), else_=present_val)

        grain_cols = [(b.c[g.physical_name], g.data_type) for g in tree.grain]
        null_grain = sa.or_(*(c.is_(None) for c, _ in grain_cols))
        dup_cond = sa.or_(*(km.c._n > 1 for km in keymaps))

        select_cols: list[sa.ColumnElement] = []
        schema: list[ColumnKind] = []
        group_by_cols: list[sa.ColumnElement] = []

        if grouped:
            for di, dim in enumerate(tree.dims):
                raw_d = resolve_col(dim.column)
                d_expr = (
                    self.time_bucket(raw_d, dim.bucket, dim.column.field, tree.catalog.timezone)
                    if dim.bucket
                    else self.text_expr_if_text(raw_d, dim.column.field.data_type)
                )
                select_cols.append(d_expr.label(f"d_{di}"))
                group_by_cols.append(d_expr)
                schema.append(
                    "text" if dim.bucket else field_column_kind(dim.column.field.data_type)
                )

        select_cols.append(sa.func.count().label("_rows"))
        schema.append("int")
        select_cols.append(self.distinct_key_count(grain_cols).label("_distinct_keys"))
        schema.append("int")
        select_cols.append(
            sa.func.coalesce(sa.func.sum(self.key_hash_cols(grain_cols)), 0).label("_checksum")
        )
        schema.append("int")
        select_cols.append(
            sa.func.coalesce(sa.func.max(sa.case((dup_cond, 1), else_=0)), 0).label("_dup")
        )
        schema.append("int")
        select_cols.append(
            sa.func.coalesce(sa.func.sum(sa.case((null_grain, 1), else_=0)), 0).label("_null_grain")
        )
        schema.append("int")

        for slot_idx, agg, v_node, u_node in base_metrics:
            if agg == "sum":
                assert v_node is not None
                select_cols.append(
                    sa.func.sum(self.node_expr(v_node, resolve_leaf)).label(f"bm_{slot_idx}")
                )
                schema.append("decimal")
            elif agg == "avg":
                assert v_node is not None
                expr = self.node_expr(v_node, resolve_leaf)
                select_cols.append(sa.func.sum(expr).label(f"bm_{slot_idx}_num"))
                schema.append("decimal")
                select_cols.append(sa.func.count(expr).label(f"bm_{slot_idx}_den"))
                schema.append("int")
            elif agg == "ratio":
                assert v_node is not None and u_node is not None
                select_cols.append(
                    sa.func.sum(self.node_expr(v_node, resolve_leaf)).label(f"bm_{slot_idx}_num")
                )
                schema.append("decimal")
                select_cols.append(
                    sa.func.sum(self.node_expr(u_node, resolve_leaf)).label(f"bm_{slot_idx}_den")
                )
                schema.append("decimal")
            elif agg in ("min", "max"):
                assert v_node is not None
                fn = sa.func.min if agg == "min" else sa.func.max
                select_cols.append(fn(self.node_expr(v_node, resolve_leaf)).label(f"bm_{slot_idx}"))
                schema.append(field_column_kind(v_node.type))
            elif agg == "count_distinct":
                assert v_node is not None
                expr = self.node_expr(v_node, resolve_leaf)
                select_cols.append(
                    sa.func.count(sa.distinct(self.text_expr_if_text(expr, v_node.type))).label(
                        f"bm_{slot_idx}"
                    )
                )
                schema.append("int")

        where = [self.cond_expr(c, resolve_col) for c in tree.filters]
        stmt = sa.select(*select_cols).select_from(src)
        if where:
            stmt = stmt.where(*where)
        if group_by_cols:
            stmt = stmt.group_by(*group_by_cols)
        return StatementSpec(
            _stmt(name, stmt, max_rows=AGGREGATE_MAX_GROUPS if grouped else 1),
            tuple(schema),
        )

    def build_aggregate_baseline_rollup(
        self,
        tree: Tree,
        ru: Rollup,
        ru_key_steps: tuple[BaselineKeyStep, ...],
        base_identity: tuple[FieldInfo, ...],
        lookup_key_steps: Mapping[str, tuple[BaselineKeyStep, ...]],
        *,
        name: str,
        prefix: str,
    ) -> tuple[StatementSpec, StatementSpec]:
        """策略 1 基准预汇总表查询：沿已确认引用键把事实表归属到基表分组，并单独检测无归属记录。"""
        f_tbl = self.table_ref(ru.table).alias(f"{prefix}f")
        src: Any = f_tbl
        cur_source: Any = f_tbl
        cur_is_raw = True
        cur_target_map: dict[str, str] = {}
        keymaps: list[Any] = []

        # 收集基表 keymap 需要携带的列（用于过滤、维度与后续 lookup 引用键）
        base_extra: dict[str, FieldInfo] = {}
        for lk_steps in lookup_key_steps.values():
            for rf in lk_steps[0].ref_fields:
                base_extra[rf.id] = rf
        for dim in tree.dims:
            if dim.column.at == "base":
                base_extra[dim.column.field.id] = dim.column.field
        for cond in tree.filters:
            if isinstance(cond, Cond) and cond.column.at == "base":
                base_extra[cond.column.field.id] = cond.column.field
            elif isinstance(cond, SearchCond):
                for col in cond.columns:
                    if col.at == "base":
                        base_extra[col.field.id] = col.field
        for g in tree.grain:
            base_extra[g.id] = g

        # 沿已确认引用键从事实表走到基表
        for si, step in enumerate(ru_key_steps):
            is_last = si == len(ru_key_steps) - 1
            if is_last:
                extras = list(base_extra.values())
                target_keys = step.target_fields
            else:
                extras = list(ru_key_steps[si + 1].ref_fields)
                target_keys = step.target_fields
            km = self._keymap_subquery(step.right, target_keys, extras, f"{prefix}rkm_{si}")
            left_cols = [
                (
                    cur_source.c[rf.physical_name]
                    if cur_is_raw
                    else cur_source.c[cur_target_map.get(rf.id, rf.id)],
                    rf.data_type,
                )
                for rf in step.ref_fields
            ]
            src = self._join_keymap(src, left_cols, km, outer=False)
            keymaps.append(km)
            cur_source = km
            cur_is_raw = False
            cur_target_map = {tf.id: f"k_{ti}" for ti, tf in enumerate(target_keys)}

        base_km = cur_source
        base_tmap = cur_target_map

        # 再从基表 keymap 沿已确认引用键走到各 lookup 表
        step_fields = self._needed_lookup_fields(tree, lookup_key_steps, ())
        lk_sources: dict[str, Any] = {}
        lk_target_ids: dict[str, dict[str, str]] = {}
        for lk_id, steps in lookup_key_steps.items():
            cur_s: Any = base_km
            cur_tmap = base_tmap
            for si, step in enumerate(steps):
                km = self._keymap_subquery(
                    step.right,
                    step.target_fields,
                    step_fields.get((lk_id, si), ()),
                    f"{prefix}lkm_{lk_id}_{si}",
                )
                left_cols = [
                    (cur_s.c[cur_tmap.get(rf.id, rf.id)], rf.data_type) for rf in step.ref_fields
                ]
                src = self._join_keymap(src, left_cols, km, outer=True)
                keymaps.append(km)
                cur_s = km
                cur_tmap = {tf.id: f"k_{ti}" for ti, tf in enumerate(step.target_fields)}
            lk_sources[lk_id] = cur_s
            lk_target_ids[lk_id] = cur_tmap

        def resolve_col(col: FieldAt) -> sa.ColumnElement:
            if col.at == "base":
                return base_km.c[base_tmap.get(col.field.id, col.field.id)]
            return lk_sources[col.at].c[lk_target_ids[col.at].get(col.field.id, col.field.id)]

        select_cols: list[sa.ColumnElement] = []
        schema: list[ColumnKind] = []
        group_by_cols: list[sa.ColumnElement] = []
        for di, dim in enumerate(tree.dims):
            raw_d = resolve_col(dim.column)
            d_expr = (
                self.time_bucket(raw_d, dim.bucket, dim.column.field, tree.catalog.timezone)
                if dim.bucket
                else self.text_expr_if_text(raw_d, dim.column.field.data_type)
            )
            select_cols.append(d_expr.label(f"d_{di}"))
            group_by_cols.append(d_expr)
            schema.append("text" if dim.bucket else field_column_kind(dim.column.field.data_type))

        for mi, ms in enumerate(ru.measures):
            if ms.agg == "count_rows":
                select_cols.append(sa.func.count().label(f"ms_{mi}"))
                schema.append("int")
            else:
                assert ms.field is not None
                col_e = f_tbl.c[ms.field.physical_name]
                agg_expr = {
                    "sum": sa.func.sum(col_e),
                    "min": sa.func.min(col_e),
                    "max": sa.func.max(col_e),
                }[ms.agg]
                select_cols.append(agg_expr.label(f"ms_{mi}"))
                schema.append(
                    "decimal" if ms.agg == "sum" else field_column_kind(ms.field.data_type)
                )

        base_grain_cols = [(base_km.c[base_tmap.get(g.id, g.id)], g.data_type) for g in tree.grain]
        select_cols.append(self.distinct_key_count(base_grain_cols).label("_matched_keys"))
        schema.append("int")
        dup_cond = sa.or_(*(km.c._n > 1 for km in keymaps))
        select_cols.append(
            sa.func.coalesce(sa.func.max(sa.case((dup_cond, 1), else_=0)), 0).label("_dup")
        )
        schema.append("int")

        where = [
            self.cond_expr(rf, lambda fa, _f=f_tbl: _f.c[fa.field.physical_name])
            for rf in ru.filters
        ]
        where.extend(self.cond_expr(c, resolve_col) for c in tree.filters)

        stmt = sa.select(*select_cols).select_from(src)
        if where:
            stmt = stmt.where(*where)
        if group_by_cols:
            stmt = stmt.group_by(*group_by_cols)
        group_spec = StatementSpec(
            _stmt(name, stmt, max_rows=AGGREGATE_MAX_GROUPS if group_by_cols else 1),
            tuple(schema),
        )

        orphan_spec = self.build_rollup_orphan(
            ru, ru_key_steps, name=f"{name}_orphan", prefix=f"{prefix}o_"
        )
        return group_spec, orphan_spec

    def build_rollup_orphan(
        self,
        ru: Rollup,
        ru_key_steps: tuple[BaselineKeyStep, ...],
        *,
        name: str,
        prefix: str,
    ) -> StatementSpec:
        """检测预汇总事实表中无法沿已确认引用键归属到基表的孤儿记录（不阻断，只提示）。"""
        f_tbl = self.table_ref(ru.table).alias(f"{prefix}f")
        # 构造 NOT EXISTS 子查询：检查是否存在沿已确认引用键直达基表的记录
        first_step = ru_key_steps[0]
        chain_tables = [
            self.table_ref(step.right).alias(f"{prefix}t_{si}")
            for si, step in enumerate(ru_key_steps)
        ]
        ex_from: Any = chain_tables[0]
        for si in range(1, len(ru_key_steps)):
            step = ru_key_steps[si]
            prev_t = chain_tables[si - 1]
            cur_t = chain_tables[si]
            ex_from = ex_from.join(
                cur_t,
                self.join_on(
                    prev_t, cur_t, list(zip(step.ref_fields, step.target_fields, strict=True))
                ),
            )
        first_on = self.join_on(
            f_tbl,
            chain_tables[0],
            list(zip(first_step.ref_fields, first_step.target_fields, strict=True)),
        )
        not_matched = sa.not_(
            sa.exists(sa.select(sa.literal(1)).select_from(ex_from).where(first_on))
        )

        amount_measure = next(
            (
                m
                for m in ru.measures
                if m.agg == "sum" and m.field is not None and m.field.unit_code
            ),
            next((m for m in ru.measures if m.agg == "sum" and m.field is not None), None),
        )
        amt_expr = (
            sa.func.sum(f_tbl.c[amount_measure.field.physical_name])
            if amount_measure and amount_measure.field
            else sa.null()
        )
        where = [
            self.cond_expr(rf, lambda fa, _f=f_tbl: _f.c[fa.field.physical_name])
            for rf in ru.filters
        ]
        where.append(not_matched)
        stmt = (
            sa.select(sa.func.count().label("_orphan_rows"), amt_expr.label("_orphan_amount"))
            .select_from(f_tbl)
            .where(*where)
        )
        return StatementSpec(_stmt(name, stmt, max_rows=1), ("int", "decimal"))

    def build_aggregate_baseline_rows(
        self,
        tree: Tree,
        base_identity: tuple[FieldInfo, ...],
        lookup_key_steps: Mapping[str, tuple[BaselineKeyStep, ...]],
        used_rollups: Sequence[Rollup],
        rollup_key_steps: Mapping[str, tuple[BaselineKeyStep, ...]],
        needed_field_ats: Sequence[FieldAt],
        needed_presence_ids: Sequence[str],
        *,
        prefix: str,
    ) -> tuple[list[StatementSpec], dict[str, int], dict[str, int]]:
        """策略 2 基准查询：按业务键逐行取回基表与各预汇总表，由服务端十进制计算并核对。"""
        src, b, resolve_col, keymaps, lk_key_cols = self._build_baseline_base_from(
            tree, base_identity, lookup_key_steps, needed_field_ats, prefix=f"{prefix}b_"
        )
        grain_cols = [(b.c[g.physical_name], g.data_type) for g in tree.grain]
        null_grain = sa.or_(*(c.is_(None) for c, _ in grain_cols))
        dup_cond = sa.or_(*(km.c._n > 1 for km in keymaps))

        select_cols: list[sa.ColumnElement] = []
        schema: list[ColumnKind] = []
        for gi, g in enumerate(tree.grain):
            select_cols.append(b.c[g.physical_name].label(f"k_{gi}"))
            schema.append(field_column_kind(g.data_type))
        select_cols.append(sa.func.coalesce(self.key_hash_cols(grain_cols), 0).label("_hash"))
        schema.append("int")
        select_cols.append(sa.case((dup_cond, 1), else_=0).label("_dup"))
        schema.append("int")
        select_cols.append(sa.case((null_grain, 1), else_=0).label("_null_grain"))
        schema.append("int")

        for di, dim in enumerate(tree.dims):
            raw_d = resolve_col(dim.column)
            d_expr = (
                self.time_bucket(raw_d, dim.bucket, dim.column.field, tree.catalog.timezone)
                if dim.bucket
                else self.text_expr_if_text(raw_d, dim.column.field.data_type)
            )
            select_cols.append(d_expr.label(f"d_{di}"))
            schema.append("text" if dim.bucket else field_column_kind(dim.column.field.data_type))

        field_idx: dict[str, int] = {}
        for fa in needed_field_ats:
            key = f"{fa.at}:{fa.field.id}"
            if key in field_idx:
                continue
            field_idx[key] = len(select_cols)
            select_cols.append(resolve_col(fa).label(f"f_{len(field_idx)}"))
            schema.append(field_column_kind(fa.field.data_type))

        presence_idx: dict[str, int] = {}
        for lk_id in needed_presence_ids:
            if lk_id in presence_idx:
                continue
            presence_idx[lk_id] = len(select_cols)
            select_cols.append(
                sa.case((lk_key_cols[lk_id].is_(None), 0), else_=1).label(f"p_{len(presence_idx)}")
            )
            schema.append("int")

        where = [self.cond_expr(c, resolve_col) for c in tree.filters]
        base_stmt = sa.select(*select_cols).select_from(src)
        if where:
            base_stmt = base_stmt.where(*where)
        base_stmt = base_stmt.limit(BASELINE_KEY_LIMIT + 1)
        specs = [
            StatementSpec(
                _stmt("base_rows", base_stmt, max_rows=BASELINE_KEY_LIMIT + 1),
                tuple(schema),
            )
        ]

        for rui, ru in enumerate(used_rollups):
            ru_spec, orphan_spec = self._build_baseline_rollup_by_key(
                tree,
                ru,
                rollup_key_steps[ru.id],
                lookup_key_steps,
                name=f"base_ru_{ru.id}",
                prefix=f"{prefix}r{rui}_",
                limit_rows=BASELINE_KEY_LIMIT + 1,
            )
            specs.append(ru_spec)
            specs.append(orphan_spec)
        return specs, field_idx, presence_idx

    def _build_baseline_rollup_by_key(
        self,
        tree: Tree,
        ru: Rollup,
        ru_key_steps: tuple[BaselineKeyStep, ...],
        lookup_key_steps: Mapping[str, tuple[BaselineKeyStep, ...]],
        *,
        name: str,
        prefix: str,
        limit_rows: int,
    ) -> tuple[StatementSpec, StatementSpec]:
        """按基表业务键汇总一张事实表（沿已确认引用键），用于策略 2 和明细全量核对。"""
        f_tbl = self.table_ref(ru.table).alias(f"{prefix}f")
        src: Any = f_tbl
        cur_source: Any = f_tbl
        cur_is_raw = True
        cur_target_map: dict[str, str] = {}
        keymaps: list[Any] = []

        base_extra: dict[str, FieldInfo] = {g.id: g for g in tree.grain}
        for lk_steps in lookup_key_steps.values():
            for rf in lk_steps[0].ref_fields:
                base_extra[rf.id] = rf
        for cond in tree.filters:
            if isinstance(cond, Cond) and cond.column.at == "base":
                base_extra[cond.column.field.id] = cond.column.field
            elif isinstance(cond, SearchCond):
                for col in cond.columns:
                    if col.at == "base":
                        base_extra[col.field.id] = col.field

        for si, step in enumerate(ru_key_steps):
            is_last = si == len(ru_key_steps) - 1
            extras = list(base_extra.values()) if is_last else list(ru_key_steps[si + 1].ref_fields)
            km = self._keymap_subquery(step.right, step.target_fields, extras, f"{prefix}rkm_{si}")
            left_cols = [
                (
                    cur_source.c[rf.physical_name]
                    if cur_is_raw
                    else cur_source.c[cur_target_map.get(rf.id, rf.id)],
                    rf.data_type,
                )
                for rf in step.ref_fields
            ]
            src = self._join_keymap(src, left_cols, km, outer=False)
            keymaps.append(km)
            cur_source = km
            cur_is_raw = False
            cur_target_map = {tf.id: f"k_{ti}" for ti, tf in enumerate(step.target_fields)}

        base_km = cur_source
        base_tmap = cur_target_map
        step_fields = self._needed_lookup_fields(tree, lookup_key_steps, ())
        lk_sources: dict[str, Any] = {}
        lk_target_ids: dict[str, dict[str, str]] = {}
        for lk_id, steps in lookup_key_steps.items():
            cur_s: Any = base_km
            cur_tmap = base_tmap
            for si, step in enumerate(steps):
                km = self._keymap_subquery(
                    step.right,
                    step.target_fields,
                    step_fields.get((lk_id, si), ()),
                    f"{prefix}lkm_{lk_id}_{si}",
                )
                left_cols = [
                    (cur_s.c[cur_tmap.get(rf.id, rf.id)], rf.data_type) for rf in step.ref_fields
                ]
                src = self._join_keymap(src, left_cols, km, outer=True)
                keymaps.append(km)
                cur_s = km
                cur_tmap = {tf.id: f"k_{ti}" for ti, tf in enumerate(step.target_fields)}
            lk_sources[lk_id] = cur_s
            lk_target_ids[lk_id] = cur_tmap

        def resolve_col(col: FieldAt) -> sa.ColumnElement:
            if col.at == "base":
                return base_km.c[base_tmap.get(col.field.id, col.field.id)]
            return lk_sources[col.at].c[lk_target_ids[col.at].get(col.field.id, col.field.id)]

        select_cols: list[sa.ColumnElement] = []
        schema: list[ColumnKind] = []
        group_by_cols: list[sa.ColumnElement] = []
        for gi, g in enumerate(tree.grain):
            g_col = base_km.c[base_tmap.get(g.id, g.id)]
            select_cols.append(g_col.label(f"k_{gi}"))
            group_by_cols.append(g_col)
            schema.append(field_column_kind(g.data_type))
        for mi, ms in enumerate(ru.measures):
            if ms.agg == "count_rows":
                select_cols.append(sa.func.count().label(f"ms_{mi}"))
                schema.append("int")
            else:
                assert ms.field is not None
                col_e = f_tbl.c[ms.field.physical_name]
                agg_expr = {
                    "sum": sa.func.sum(col_e),
                    "min": sa.func.min(col_e),
                    "max": sa.func.max(col_e),
                }[ms.agg]
                select_cols.append(agg_expr.label(f"ms_{mi}"))
                schema.append(
                    "decimal" if ms.agg == "sum" else field_column_kind(ms.field.data_type)
                )
        dup_cond = sa.or_(*(km.c._n > 1 for km in keymaps))
        select_cols.append(
            sa.func.coalesce(sa.func.max(sa.case((dup_cond, 1), else_=0)), 0).label("_dup")
        )
        schema.append("int")

        where = [
            self.cond_expr(rf, lambda fa, _f=f_tbl: _f.c[fa.field.physical_name])
            for rf in ru.filters
        ]
        where.extend(self.cond_expr(c, resolve_col) for c in tree.filters)
        stmt = (
            sa.select(*select_cols)
            .select_from(src)
            .where(*where)
            .group_by(*group_by_cols)
            .limit(limit_rows)
        )
        ru_spec = StatementSpec(_stmt(name, stmt, max_rows=limit_rows), tuple(schema))
        orphan_spec = self.build_rollup_orphan(
            ru, ru_key_steps, name=f"{name}_orphan", prefix=f"{prefix}o_"
        )
        return ru_spec, orphan_spec

    # ------------------------------------------------------------ 明细主查询与基准
    def build_detail_main(
        self,
        tree: Tree,
        used_rollups: Sequence[Rollup],
        sort_spec: Sequence[tuple[str, bool, str]],
        page_size: int,
        position: Sequence[Any] | None,
        *,
        prefix: str,
    ) -> StatementSpec:
        """构造明细主查询：按稳定排序键续读，多取 1 行用于判断是否有下一页。"""
        extra_fields: list[FieldAt] = []
        presence_ids: list[str] = []
        for col in tree.columns:
            if col.column is not None:
                extra_fields.append(col.column)
            elif col.value is not None:
                for leaf in leaves(col.value):
                    if leaf.kind == "field" and leaf.column is not None:
                        extra_fields.append(leaf.column)
                        if leaf.column.at != "base":
                            presence_ids.append(leaf.column.at)

        out_from, field_aliases, presence_aliases, measure_cols, meta = (
            self._build_main_kept_and_rollups(
                tree,
                used_rollups,
                extra_fields,
                presence_ids,
                prefix=prefix,
                include_dims=False,
            )
        )
        kept = meta["kept"]
        resolve_leaf = self._make_main_leaf_resolver(
            kept, field_aliases, presence_aliases, meta["measure_ctes"], measure_cols
        )
        grain_cols = [(kept.c[f"k_{gi}"], g.data_type) for gi, g in enumerate(tree.grain)]

        col_expr_by_id: dict[str, tuple[sa.ColumnElement, str]] = {}
        for col in tree.columns:
            if col.column is not None:
                expr = kept.c[field_aliases[f"{col.column.at}:{col.column.field.id}"]]
                col_expr_by_id[col.id] = (expr, col.column.field.data_type)
            else:
                assert col.value is not None
                expr = self.node_expr(col.value, resolve_leaf)
                col_expr_by_id[col.id] = (expr, col.value.type)

        out_expr_by_id: dict[str, tuple[sa.ColumnElement, str]] = {}
        for out in tree.outputs:
            out_expr_by_id[out.info.id] = col_expr_by_id[out.source]

        select_cols: list[sa.ColumnElement] = []
        schema: list[ColumnKind] = []
        for gi, g in enumerate(tree.grain):
            select_cols.append(kept.c[f"k_{gi}"].label(f"k_{gi}"))
            schema.append(field_column_kind(g.data_type))
        select_cols.append(sa.func.coalesce(self.key_hash_cols(grain_cols), 0).label("_hash"))
        schema.append("int")

        for oi, out in enumerate(tree.outputs):
            expr, dtype = out_expr_by_id[out.info.id]
            select_cols.append(expr.label(f"o_{oi}"))
            schema.append(field_column_kind(dtype))

        # 排序键表达式（plan.sort 加上补齐的 grain 稳定 tie-breaker）
        sort_exprs: list[tuple[sa.ColumnElement, str, bool]] = []
        for sort_key, is_desc, dtype in sort_spec:
            if sort_key.startswith("grain:"):
                gi = int(sort_key.split(":", 1)[1])
                sort_exprs.append((kept.c[f"k_{gi}"], dtype, is_desc))
            else:
                expr, _ = out_expr_by_id[sort_key]
                sort_exprs.append((expr, dtype, is_desc))

        for si, (s_expr, s_dtype, _) in enumerate(sort_exprs):
            select_cols.append(s_expr.label(f"s_{si}"))
            schema.append(field_column_kind(s_dtype))

        order_clauses: list[sa.ColumnElement] = []
        for s_expr, s_dtype, is_desc in sort_exprs:
            order_clauses.extend(self.nulls_last_order(s_expr, s_dtype, desc=is_desc))

        stmt = sa.select(*select_cols).select_from(out_from)
        if position is not None:
            stmt = stmt.where(self.keyset_after(sort_exprs, position))
        stmt = stmt.order_by(*order_clauses).limit(page_size + 1)
        return StatementSpec(_stmt("main_detail", stmt, max_rows=page_size + 1), tuple(schema))

    def build_detail_baseline_page(
        self,
        tree: Tree,
        base_identity: tuple[FieldInfo, ...],
        lookup_key_steps: Mapping[str, tuple[BaselineKeyStep, ...]],
        used_rollups: Sequence[Rollup],
        rollup_key_steps: Mapping[str, tuple[BaselineKeyStep, ...]],
        needed_field_ats: Sequence[FieldAt],
        needed_presence_ids: Sequence[str],
        sort_sources: Sequence[tuple[FieldAt, bool]],
        page_size: int,
        position: Sequence[Any] | None,
        *,
        prefix: str,
    ) -> tuple[list[StatementSpec], dict[str, int], dict[str, int]]:
        """明细基准（排序键全在基表/lookup 上时）：按页仅取 ``page_size + 1`` 行并核对每个键。"""
        all_needed = list(needed_field_ats) + [fa for fa, _ in sort_sources]
        src, b, resolve_col, keymaps, lk_key_cols = self._build_baseline_base_from(
            tree, base_identity, lookup_key_steps, all_needed, prefix=f"{prefix}b_"
        )
        grain_cols = [(b.c[g.physical_name], g.data_type) for g in tree.grain]
        null_grain = sa.or_(*(c.is_(None) for c, _ in grain_cols))
        dup_cond = sa.or_(*(km.c._n > 1 for km in keymaps))

        select_cols: list[sa.ColumnElement] = []
        schema: list[ColumnKind] = []
        for gi, g in enumerate(tree.grain):
            select_cols.append(b.c[g.physical_name].label(f"k_{gi}"))
            schema.append(field_column_kind(g.data_type))
        select_cols.append(sa.func.coalesce(self.key_hash_cols(grain_cols), 0).label("_hash"))
        schema.append("int")
        select_cols.append(sa.case((dup_cond, 1), else_=0).label("_dup"))
        schema.append("int")
        select_cols.append(sa.case((null_grain, 1), else_=0).label("_null_grain"))
        schema.append("int")

        field_idx: dict[str, int] = {}
        for fa in needed_field_ats:
            key = f"{fa.at}:{fa.field.id}"
            if key in field_idx:
                continue
            field_idx[key] = len(select_cols)
            select_cols.append(resolve_col(fa).label(f"f_{len(field_idx)}"))
            schema.append(field_column_kind(fa.field.data_type))

        presence_idx: dict[str, int] = {}
        for lk_id in needed_presence_ids:
            if lk_id in presence_idx:
                continue
            presence_idx[lk_id] = len(select_cols)
            select_cols.append(
                sa.case((lk_key_cols[lk_id].is_(None), 0), else_=1).label(f"p_{len(presence_idx)}")
            )
            schema.append("int")

        sort_exprs = [
            (resolve_col(fa), fa.field.data_type, is_desc) for fa, is_desc in sort_sources
        ]
        order_clauses: list[sa.ColumnElement] = []
        for s_expr, s_dtype, is_desc in sort_exprs:
            order_clauses.extend(self.nulls_last_order(s_expr, s_dtype, desc=is_desc))

        where = [self.cond_expr(c, resolve_col) for c in tree.filters]
        if position is not None:
            where.append(self.keyset_after(sort_exprs, position))

        base_stmt = sa.select(*select_cols).select_from(src)
        if where:
            base_stmt = base_stmt.where(*where)
        base_stmt = base_stmt.order_by(*order_clauses).limit(page_size + 1)
        specs = [
            StatementSpec(
                _stmt("base_detail", base_stmt, max_rows=page_size + 1),
                tuple(schema),
            )
        ]

        # 每个预汇总表只取当前页这 page_size + 1 个键的聚合值
        for rui, ru in enumerate(used_rollups):
            ru_spec, orphan_spec = self._build_detail_baseline_rollup_page(
                tree,
                ru,
                rollup_key_steps[ru.id],
                base_identity,
                lookup_key_steps,
                sort_sources,
                page_size,
                position,
                name=f"base_ru_{ru.id}",
                prefix=f"{prefix}r{rui}_",
            )
            specs.append(ru_spec)
            specs.append(orphan_spec)
        return specs, field_idx, presence_idx

    def _build_detail_baseline_rollup_page(
        self,
        tree: Tree,
        ru: Rollup,
        ru_key_steps: tuple[BaselineKeyStep, ...],
        base_identity: tuple[FieldInfo, ...],
        lookup_key_steps: Mapping[str, tuple[BaselineKeyStep, ...]],
        sort_sources: Sequence[tuple[FieldAt, bool]],
        page_size: int,
        position: Sequence[Any] | None,
        *,
        name: str,
        prefix: str,
    ) -> tuple[StatementSpec, StatementSpec]:
        """明细基准单页预汇总查询：先用已确认业务键算出当前页键集合，再汇总该事实表。"""
        p_src, p_b, p_resolve, _, _ = self._build_baseline_base_from(
            tree,
            base_identity,
            lookup_key_steps,
            [fa for fa, _ in sort_sources],
            prefix=f"{prefix}p_",
        )
        p_sort = [(p_resolve(fa), fa.field.data_type, is_desc) for fa, is_desc in sort_sources]
        p_order: list[sa.ColumnElement] = []
        for s_expr, s_dtype, is_desc in p_sort:
            p_order.extend(self.nulls_last_order(s_expr, s_dtype, desc=is_desc))
        p_where = [self.cond_expr(c, p_resolve) for c in tree.filters]
        if position is not None:
            p_where.append(self.keyset_after(p_sort, position))
        page_keys_q = sa.select(
            *(p_b.c[g.physical_name].label(f"k_{gi}") for gi, g in enumerate(tree.grain))
        ).select_from(p_src)
        if p_where:
            page_keys_q = page_keys_q.where(*p_where)
        page_keys = page_keys_q.order_by(*p_order).limit(page_size + 1).cte(f"{prefix}page_keys")

        f_tbl = self.table_ref(ru.table).alias(f"{prefix}f")
        src: Any = f_tbl
        cur_source: Any = f_tbl
        cur_is_raw = True
        cur_target_map: dict[str, str] = {}
        keymaps: list[Any] = []
        for si, step in enumerate(ru_key_steps):
            is_last = si == len(ru_key_steps) - 1
            extras = list(tree.grain) if is_last else list(ru_key_steps[si + 1].ref_fields)
            km = self._keymap_subquery(step.right, step.target_fields, extras, f"{prefix}rkm_{si}")
            left_cols = [
                (
                    cur_source.c[rf.physical_name]
                    if cur_is_raw
                    else cur_source.c[cur_target_map.get(rf.id, rf.id)],
                    rf.data_type,
                )
                for rf in step.ref_fields
            ]
            src = self._join_keymap(src, left_cols, km, outer=False)
            keymaps.append(km)
            cur_source = km
            cur_is_raw = False
            cur_target_map = {tf.id: f"k_{ti}" for ti, tf in enumerate(step.target_fields)}

        base_km = cur_source
        base_tmap = cur_target_map
        select_cols: list[sa.ColumnElement] = []
        schema: list[ColumnKind] = []
        group_by_cols: list[sa.ColumnElement] = []
        for gi, g in enumerate(tree.grain):
            g_col = base_km.c[base_tmap.get(g.id, g.id)]
            select_cols.append(g_col.label(f"k_{gi}"))
            group_by_cols.append(g_col)
            schema.append(field_column_kind(g.data_type))
        for mi, ms in enumerate(ru.measures):
            if ms.agg == "count_rows":
                select_cols.append(sa.func.count().label(f"ms_{mi}"))
                schema.append("int")
            else:
                assert ms.field is not None
                col_e = f_tbl.c[ms.field.physical_name]
                agg_expr = {
                    "sum": sa.func.sum(col_e),
                    "min": sa.func.min(col_e),
                    "max": sa.func.max(col_e),
                }[ms.agg]
                select_cols.append(agg_expr.label(f"ms_{mi}"))
                schema.append(
                    "decimal" if ms.agg == "sum" else field_column_kind(ms.field.data_type)
                )
        dup_cond = sa.or_(*(km.c._n > 1 for km in keymaps))
        select_cols.append(
            sa.func.coalesce(sa.func.max(sa.case((dup_cond, 1), else_=0)), 0).label("_dup")
        )
        schema.append("int")

        where = [
            self.cond_expr(rf, lambda fa, _f=f_tbl: _f.c[fa.field.physical_name])
            for rf in ru.filters
        ]
        distinct_pk = (
            sa.select(*(page_keys.c[f"k_{gi}"] for gi in range(len(tree.grain))))
            .distinct()
            .subquery(f"{prefix}pk_uniq")
        )
        pk_join_preds = [
            self.eq_expr(
                base_km.c[base_tmap.get(g.id, g.id)], distinct_pk.c[f"k_{gi}"], g.data_type
            )
            for gi, g in enumerate(tree.grain)
        ]
        src = src.join(
            distinct_pk,
            sa.and_(*pk_join_preds) if len(pk_join_preds) > 1 else pk_join_preds[0],
        )

        stmt = sa.select(*select_cols).select_from(src)
        if where:
            stmt = stmt.where(*where)
        stmt = stmt.group_by(*group_by_cols)
        ru_spec = StatementSpec(_stmt(name, stmt, max_rows=page_size + 1), tuple(schema))
        orphan_spec = self.build_rollup_orphan(
            ru, ru_key_steps, name=f"{name}_orphan", prefix=f"{prefix}o_"
        )
        return ru_spec, orphan_spec


def resolve_baseline_steps(
    catalog: Catalog, steps: Sequence[Step]
) -> tuple[tuple[BaselineKeyStep, ...] | None, list[str]]:
    """把计划里的一条路径解析为已确认的业务键与引用键步进，不读取计划的关系连接列。"""
    resolved: list[BaselineKeyStep] = []
    missing: list[str] = []
    for step in steps:
        right_ident = catalog.identity(step.right.id)
        if right_ident is None:
            missing.append(f"缺少“{step.right.display_name}”表的已确认业务标识")
            continue
        right_id_fields = tuple(
            step.right.fields[fid] for fid in right_ident.fields if fid in step.right.fields
        )
        if len(right_id_fields) != len(right_ident.fields) or any(
            not f.is_open for f in right_id_fields
        ):
            missing.append(f"“{step.right.display_name}”表的业务标识列不可用")
            continue

        refs = [
            k
            for k in catalog.keys
            if k.kind == "reference"
            and k.decision == "confirmed"
            and k.table == step.left.id
            and k.target_table == step.right.id
        ]
        if not refs:
            missing.append(
                f"缺少“{step.left.display_name}”表指向“{step.right.display_name}”表的已确认引用键"
            )
            continue

        chosen: KeyInfo = refs[0]
        if len(refs) > 1:
            step_pair_ids = tuple((a.id, b.id) for a, b in step.pairs)
            for candidate in refs:
                cand_targets = candidate.targets or right_ident.fields
                if tuple(zip(candidate.fields, cand_targets, strict=False)) == step_pair_ids:
                    chosen = candidate
                    break

        target_ids = chosen.targets or right_ident.fields
        ref_fields = tuple(
            step.left.fields[fid] for fid in chosen.fields if fid in step.left.fields
        )
        target_fields = tuple(
            step.right.fields[fid] for fid in target_ids if fid in step.right.fields
        )
        if (
            len(ref_fields) != len(chosen.fields)
            or len(target_fields) != len(target_ids)
            or len(ref_fields) != len(target_fields)
            or any(not f.is_open for f in (*ref_fields, *target_fields))
        ):
            missing.append(
                f"“{step.left.display_name}”表指向“{step.right.display_name}”表的引用键列不可用"
            )
            continue
        resolved.append(
            BaselineKeyStep(
                left=step.left,
                right=step.right,
                ref_fields=ref_fields,
                target_fields=target_fields,
                right_identity=right_id_fields,
            )
        )
    if missing:
        return None, missing
    return tuple(resolved), []
