"""测试共用的样例：示例定义、手工目录快照、小样本，以及只读连接四库样本的办法。

目录快照沿用文档里的可读编号（``tb_orders``、``fd_o_id``），不需要平台库就能测试编译和口径。
真实样本库只在设置 ``TAO_SAMPLES=pg,my,ms,doris`` 时使用，只用只读账号，密码从文件读取，不打印。
"""

import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

import sqlalchemy as sa
from sqlalchemy.pool import NullPool

from tao.catalog.resolve import Catalog, FieldInfo, KeyInfo, RelationInfo, TableInfo
from tao.definitions.analysis import Analysis
from tao.definitions.interaction import Interaction
from tao.definitions.page import PageDoc

ROOT = Path(__file__).resolve().parents[3]
DOCS = ROOT / "docs/milestones/05-tao-agent/develop"
#: 验收参考日期
BUSINESS_NOW = "2026-12-26T12:00:00"

KINDS = {"pg": "postgresql", "my": "mysql", "ms": "sqlserver", "doris": "doris"}
_DIALECT = {
    "pg": ("postgresql+psycopg", 25432),
    "my": ("mysql+pymysql", 23306),
    "ms": ("mssql+mssqlpython", 21433),
    "doris": ("mysql+pymysql", 29030),
}
_SCHEMA = {"pg": "public", "ms": "dbo"}

# 表名、每行含义、字段（编号、列名、类型、单位指数）
_TABLES = {
    "tb_orders": ("orders", "订单", "一张订单", [
        ("fd_o_id", "id", "订单号", "integer", None), ("fd_o_store", "store_id", "门店", "integer", None),
        ("fd_o_customer", "customer_id", "客户", "integer", None), ("fd_o_channel", "channel", "渠道", "text", None),
        ("fd_o_at", "ordered_at", "下单时间", "datetime", None), ("fd_o_status", "status", "状态", "text", None),
        ("fd_o_due", "due_cents", "应收金额", "integer", -2),
    ]),
    "tb_payments": ("payments", "支付", "一次支付尝试", [
        ("fd_p_id", "id", "支付号", "integer", None), ("fd_p_order", "order_id", "订单号", "integer", None),
        ("fd_p_at", "paid_at", "支付时间", "datetime", None), ("fd_p_method", "method", "支付方式", "text", None),
        ("fd_p_status", "status", "支付状态", "text", None), ("fd_p_amount", "amount_cents", "支付金额", "integer", -2),
    ]),
    "tb_refunds": ("refunds", "退款", "一次退款", [
        ("fd_r_id", "id", "退款号", "integer", None), ("fd_r_item", "item_id", "订单行", "integer", None),
        ("fd_r_payment", "payment_id", "支付号", "integer", None), ("fd_r_at", "refunded_at", "退款时间", "datetime", None),
        ("fd_r_reason", "reason", "退款原因", "text", None), ("fd_r_amount", "amount_cents", "退款金额", "integer", -2),
    ]),
    "tb_stores": ("stores", "门店", "一家门店", [
        ("fd_s_id", "id", "门店号", "integer", None), ("fd_s_city", "city_id", "城市", "integer", None),
        ("fd_s_name", "name", "门店名称", "text", None),
    ]),
    "tb_customers": ("customers", "客户", "一位客户", [
        ("fd_u_id", "id", "客户号", "integer", None), ("fd_u_city", "city_id", "城市", "integer", None),
        ("fd_u_tier", "tier", "等级", "text", None),
    ]),
    "tb_cities": ("cities", "城市", "一座城市", [
        ("fd_c_id", "id", "城市号", "integer", None), ("fd_c_region", "region_id", "区域", "integer", None),
        ("fd_c_name", "name", "城市名称", "text", None),
    ]),
    "tb_regions": ("regions", "区域", "一个区域", [
        ("fd_g_id", "id", "区域号", "integer", None), ("fd_g_name", "name", "区域", "text", None),
    ]),
}  # fmt: skip
# 关系编号 → 多的一侧、列、一的一侧、列
_RELATIONS = {
    "rl_payment_order": ("tb_payments", "fd_p_order", "tb_orders", "fd_o_id"),
    "rl_refund_payment": ("tb_refunds", "fd_r_payment", "tb_payments", "fd_p_id"),
    "rl_order_store": ("tb_orders", "fd_o_store", "tb_stores", "fd_s_id"),
    "rl_order_customer": ("tb_orders", "fd_o_customer", "tb_customers", "fd_u_id"),
    "rl_store_city": ("tb_stores", "fd_s_city", "tb_cities", "fd_c_id"),
    "rl_customer_city": ("tb_customers", "fd_u_city", "tb_cities", "fd_c_id"),
    "rl_city_region": ("tb_cities", "fd_c_region", "tb_regions", "fd_g_id"),
}


def uid(ref: str) -> UUID:
    """可读编号对应的固定 uuid。"""
    return uuid5(NAMESPACE_URL, f"tao-sample/{ref}")


def make_table(
    ref: str, name: str, title: str, row: str, fields: list, *, schema: str = "", nullable=False
) -> TableInfo:
    """按简写生成一张全部开放的表。字段为（编号、列名、显示名、类型、单位指数）。"""
    infos = {
        fid: FieldInfo(
            id=fid, uuid=uid(fid), table_id=ref, physical_name=col, display_name=label, comment=None,
            data_type=typ, physical_type=typ, precision=18 if typ == "decimal" else None,
            scale=2 if typ == "decimal" else None, nullable=nullable, position=i, is_open=True, ai_visible=True,
            time_basis="business" if typ == "datetime" else None,
            unit_code="CNY" if exp is not None else None, unit_exponent=exp,
        )
        for i, (fid, col, label, typ, exp) in enumerate(fields, 1)
    }  # fmt: skip
    return TableInfo(
        id=ref, uuid=uid(ref), physical_schema=schema, physical_name=name, display_name=title, row_meaning=row,
        comment=None, is_open=True, allow_detail=True, allow_sampling=True, ai_visible=True, fields=infos,
    )  # fmt: skip


def make_catalog(
    kind: str, tables: dict[str, TableInfo], relations: dict, identities: dict[str, tuple[str, ...]],
    *, source_ref: str = "src_sales", structure_ref: str = "st_sales_3",
) -> Catalog:  # fmt: skip
    """组装快照。引用键按关系各登记一份，两者在真实数据里是分开确认的。"""
    rels = {
        rid: RelationInfo(rid, uid(rid), a, z, "many_to_one", "declared", "confirmed", ((af, zf),))
        for rid, (a, af, z, zf) in relations.items()
    }
    keys = [
        KeyInfo(
            f"bk_{t[3:]}",
            uid(f"bk_{t[3:]}"),
            t,
            "identity",
            None,
            "declared",
            "confirmed",
            tuple(cols),
        )
        for t, cols in identities.items()
    ] + [
        KeyInfo(
            f"bk_{r[3:]}",
            uid(f"bk_{r[3:]}"),
            a,
            "reference",
            z,
            "declared",
            "confirmed",
            (af,),
            (zf,),
        )
        for r, (a, af, z, zf) in relations.items()
    ]
    return Catalog(
        source_id=uid(source_ref), source_ref=source_ref, name="样例来源", kind=kind, scope="platform", owner_id=None,
        status="active", timezone="Asia/Shanghai", structure_id=uid(structure_ref), structure_ref=structure_ref,
        structure_no=1, grant_epoch=1, ai_scope_epoch=1, model_data_level="none", max_concurrency=4,
        timeout_ms=15000, tables=tables, relations=rels, keys=tuple(keys),
    )  # fmt: skip


def sales_catalog(engine: str = "pg") -> Catalog:
    """销售样本中示例计划用到的七张表。"""
    tables = {
        ref: make_table(ref, name, title, row, fields, schema=_SCHEMA.get(engine, ""))
        for ref, (name, title, row, fields) in _TABLES.items()
    }
    identities = {ref: (fields[0][0],) for ref, (_, _, _, fields) in _TABLES.items()}
    return make_catalog(KINDS[engine], tables, _RELATIONS, identities)


def without_relation(catalog: Catalog, relation_id: str) -> Catalog:
    """去掉一条关系，用于“缺少关系”的用例。"""
    return replace(
        catalog, relations={k: v for k, v in catalog.relations.items() if k != relation_id}
    )


def _examples(name: str, schema: str) -> list[dict]:
    text = (DOCS / name).read_text(encoding="utf-8")
    found = [json.loads(x) for x in re.findall(r"```json\n(.*?)```", text, flags=re.S)]
    return [x for x in found if x.get("schema") == schema]


def sales_analysis() -> Analysis:
    """文档里的四份数据库计划，编号与 ``sales_catalog`` 一致。口径带的是示例指纹，不能直接用于校验。"""
    return Analysis.model_validate(_examples("查询计划与页面协议.md", "tao.analysis/1.0")[0])


def sales_page() -> PageDoc:
    """文档里的页面定义。"""
    return PageDoc.model_validate(_examples("shared/查询与页面协议.md", "tao.page/1.0")[0])


def sales_interaction() -> Interaction:
    """文档里的交互定义。"""
    return Interaction.model_validate(
        _examples("shared/查询与页面协议.md", "tao.interaction/1.0")[0]
    )


def enabled_samples() -> list[str]:
    """本次允许连接的样本库，来自环境变量。"""
    return [x for x in os.environ.get("TAO_SAMPLES", "").split(",") if x in KINDS]


def sample_params(engine: str) -> dict:
    """样本库的连接参数，密码从只读密码文件读取。只能传给连接函数，不能打印或写进断言信息。"""
    return {
        "host": "host.docker.internal", "port": _DIALECT[engine][1], "database_name": "sales_lab",
        "schema_names": [_SCHEMA[engine]] if engine in _SCHEMA else [], "username": "analyst",
        "password": (ROOT / f"tools/sales/.env.{engine}_reader").read_text().rstrip("\r\n"),
        "tls_mode": "require" if engine in ("my", "ms") else "disable",
    }  # fmt: skip


@contextmanager
def raw_connection(engine: str) -> Iterator[sa.Connection]:
    """不经过平台代码的只读连接，用来取得对照值。"""
    p = sample_params(engine)
    args = {
        "my": {"ssl": {"check_hostname": False}, "charset": "utf8mb4"},
        "doris": {"charset": "utf8mb4"},
    }.get(engine, {})
    query = {"Encrypt": "yes", "TrustServerCertificate": "yes"} if engine == "ms" else {}
    url = sa.URL.create(
        _DIALECT[engine][0],
        p["username"],
        p["password"],
        p["host"],
        p["port"],
        "sales_lab",
        query=query,
    )
    eng = sa.create_engine(url, poolclass=NullPool, connect_args=args, hide_parameters=True)
    try:
        with eng.connect() as con:
            yield con
    finally:
        eng.dispose()


#: 四库共同的固定答案，2026 年 12 月按区域：净额（元）、单数、订单号校验和
DECEMBER = {
    "华东": ("502032.48", 577, 19925143377196969306),
    "华北": ("531019.99", 595, 21884980469138022411),
    "华南": ("490704.94", 553, 19816240734910747752),
    "西南": ("530358.46", 585, 22076443069522137791),
}
