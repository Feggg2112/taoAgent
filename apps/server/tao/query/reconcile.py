"""多个来源按分组逐项对账（支持探针与平台应用级编译执行双模式）。

只比较总数或分组个数发现不了漏一单又重复一单、两区对调等错误，所以按分组名对齐，
逐组比较订单数、实收净额和订单号校验和。校验和是 20 位左右的整数，全程用整数与精确
``Decimal``，避免浮点舍入掩盖差异。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from tao.catalog.resolve import Catalog, FieldInfo, KeyInfo, RelationInfo, TableInfo
from tao.definitions.analysis import Analysis
from tao.query.calibers import confirm, explain
from tao.query.plan_check import check_analysis
from tao.sources import drivers
from tao.sources import engines as source_engines

#: 四库短名到平台数据源类型映射
ENGINE_KINDS: dict[str, str] = {
    "pg": "postgresql",
    "my": "mysql",
    "ms": "sqlserver",
    "doris": "doris",
}

#: 四库短名到可读名称映射
ENGINE_NAMES: dict[str, str] = {
    "pg": "PostgreSQL",
    "my": "MySQL",
    "ms": "SQL Server",
    "doris": "Doris",
}

#: 样本库本机映射端口
ENGINE_PORTS: dict[str, int] = {
    "pg": 25432,
    "my": 23306,
    "ms": 21433,
    "doris": 29030,
}

#: 样本库默认模式名
ENGINE_SCHEMAS: dict[str, tuple[str, ...]] = {
    "pg": ("public",),
    "my": (),
    "ms": ("dbo",),
    "doris": (),
}

#: 四库默认一致性执行策略（对齐《四库实测记录》）
ENGINE_CONSISTENCY: dict[str, Literal["transaction", "statement", "live"]] = {
    "pg": "transaction",
    "my": "transaction",
    "ms": "live",
    "doris": "statement",
}


@dataclass(frozen=True, slots=True)
class GroupFact:
    """一个分组的订单数、订单号校验和与可选实收净额（元）。"""

    orders: int
    checksum: int
    net: Decimal | None = None


#: 四库共同的 2026 年 12 月固定样本基准（元、单数、20 位整数键校验和）
DECEMBER_EXPECTED: dict[str, GroupFact] = {
    "华东": GroupFact(577, 19925143377196969306, Decimal("502032.48")),
    "华北": GroupFact(595, 21884980469138022411, Decimal("531019.99")),
    "华南": GroupFact(553, 19816240734910747752, Decimal("490704.94")),
    "西南": GroupFact(585, 22076443069522137791, Decimal("530358.46")),
}


@dataclass(frozen=True, slots=True)
class Mismatch:
    """一处不符。"""

    source: str
    group: str
    item: str
    expected: str
    actual: str

    def line(self) -> str:
        """输出为一行，便于在日志里检索。"""
        return (
            f"不符 | {self.source} | {self.group} | {self.item} | "
            f"预期 {self.expected} | 实际 {self.actual}"
        )


@dataclass(frozen=True, slots=True)
class AppReconcileOutcome:
    """单个数据库经平台编译、真实执行与独立核对后的分组结果。"""

    engine: str
    kind: str
    consistency: str
    read_mode: str
    verification: str
    rows: tuple[tuple[str, int, int, Decimal], ...]
    totals: list[Any] | None
    latest_order: str | None


class AppVerificationError(RuntimeError):
    """应用级对账期间计划校验或独立核对未通过。"""

    def __init__(self, status: str, detail: str) -> None:
        self.status = status
        super().__init__(detail)


def exact_int(value: Any) -> int:
    """把驱动返回的整数、十进制或文本转成整数。遇到浮点或小数直接报错，不四舍五入。"""
    if isinstance(value, bool | float):
        raise TypeError("计数和校验和不能是浮点数")
    number = Decimal(str(value))
    if number != number.to_integral_value():
        raise ValueError("计数和校验和必须是整数")
    return int(number)


def exact_decimal(value: Any) -> Decimal:
    """把驱动返回的十进制、整数或文本转成精确 ``Decimal``，拒绝浮点与非有限数。"""
    if isinstance(value, bool | float):
        raise TypeError("金额不能是浮点数")
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("金额格式无效") from exc
    if not number.is_finite():
        raise ValueError("金额必须是有限十进制数")
    return number


def _format_decimal(value: Decimal) -> str:
    return format(value, "f")


def _collect(
    source: str, rows: Sequence[tuple[Any, ...]]
) -> tuple[dict[str, GroupFact], list[Mismatch]]:
    names = Counter(str(r[0]) for r in rows)
    repeated = [
        Mismatch(source, name, "分组重复", "1 行", f"{n} 行") for name, n in names.items() if n > 1
    ]
    facts: dict[str, GroupFact] = {}
    for row in rows:
        if len(row) == 3:
            g, n, h = row
            net_val: Decimal | None = None
        elif len(row) == 4:
            g, n, h, raw_net = row
            net_val = None if raw_net is None else exact_decimal(raw_net)
        else:
            raise ValueError(f"对账行必须包含 3 或 4 列，实际 {len(row)} 列")
        facts[str(g)] = GroupFact(exact_int(n), exact_int(h), net_val)
    return facts, repeated


def _against(
    source: str, expected: Mapping[str, GroupFact], actual: Mapping[str, GroupFact]
) -> list[Mismatch]:
    out: list[Mismatch] = []
    for name in sorted(expected.keys() | actual.keys()):
        want, got = expected.get(name), actual.get(name)
        if got is None:
            out.append(Mismatch(source, name, "分组缺失", "存在", "没有"))
        elif want is None:
            out.append(Mismatch(source, name, "多出分组", "没有", "存在"))
        else:
            if want.orders != got.orders:
                out.append(Mismatch(source, name, "订单数", str(want.orders), str(got.orders)))
            if want.net is not None:
                if got.net is None:
                    out.append(
                        Mismatch(source, name, "实收净额", _format_decimal(want.net), "没有")
                    )
                elif want.net != got.net:
                    out.append(
                        Mismatch(
                            source,
                            name,
                            "实收净额",
                            _format_decimal(want.net),
                            _format_decimal(got.net),
                        )
                    )
            if want.checksum != got.checksum:
                out.append(
                    Mismatch(source, name, "订单号校验和", str(want.checksum), str(got.checksum))
                )
    return out


def reconcile(
    results: Mapping[str, Sequence[tuple[Any, ...]]],
    *,
    sources: Sequence[str],
    expected: Mapping[str, GroupFact] | None = None,
) -> list[Mismatch]:
    """逐组对账，返回全部不符，空列表表示一致。

    Args:
        results: 来源名 → 行（``(分组名, 订单数, 校验和)`` 或 ``(分组名, 订单数, 校验和, 实收净额)``），
            行的先后不影响结果。
        sources: 必须到齐的来源，缺一个就不符。
        expected: 固定基准。提供时每个来源先与基准比；无论有没有，都再与第一个来源横向比较。
    """
    out: list[Mismatch] = []
    facts: dict[str, dict[str, GroupFact]] = {}
    for source in sources:
        if source not in results:
            out.append(Mismatch(source, "全部", "来源缺失", "有结果", "没有结果"))
            continue
        facts[source], repeated = _collect(source, results[source])
        out += repeated
        if not facts[source]:
            out.append(Mismatch(source, "全部", "分组缺失", "至少一组", "0 组"))
        if expected is not None:
            out += _against(source, expected, facts[source])
    present = [s for s in sources if s in facts]
    for other in present[1:]:
        out += [
            Mismatch(f"{m.source} 对 {present[0]}", m.group, m.item, m.expected, m.actual)
            for m in _against(other, facts[present[0]], facts[other])
        ]
    return out


# ---------------------------------------------------------------- 应用级四库对账
_SALES_TABLES: dict[str, tuple[str, str, str, list[tuple[str, str, str, str, int | None]]]] = {
    "tb_orders": (
        "orders",
        "订单",
        "一张订单",
        [
            ("fd_o_id", "id", "订单号", "integer", None),
            ("fd_o_store", "store_id", "门店", "integer", None),
            ("fd_o_customer", "customer_id", "客户", "integer", None),
            ("fd_o_channel", "channel", "渠道", "text", None),
            ("fd_o_at", "ordered_at", "下单时间", "datetime", None),
            ("fd_o_status", "status", "状态", "text", None),
            ("fd_o_due", "due_cents", "应收金额", "integer", -2),
        ],
    ),
    "tb_payments": (
        "payments",
        "支付",
        "一次支付尝试",
        [
            ("fd_p_id", "id", "支付号", "integer", None),
            ("fd_p_order", "order_id", "订单号", "integer", None),
            ("fd_p_at", "paid_at", "支付时间", "datetime", None),
            ("fd_p_method", "method", "支付方式", "text", None),
            ("fd_p_status", "status", "支付状态", "text", None),
            ("fd_p_amount", "amount_cents", "支付金额", "integer", -2),
        ],
    ),
    "tb_refunds": (
        "refunds",
        "退款",
        "一次退款",
        [
            ("fd_r_id", "id", "退款号", "integer", None),
            ("fd_r_item", "item_id", "订单行", "integer", None),
            ("fd_r_payment", "payment_id", "支付号", "integer", None),
            ("fd_r_at", "refunded_at", "退款时间", "datetime", None),
            ("fd_r_reason", "reason", "退款原因", "text", None),
            ("fd_r_amount", "amount_cents", "退款金额", "integer", -2),
        ],
    ),
    "tb_stores": (
        "stores",
        "门店",
        "一家门店",
        [
            ("fd_s_id", "id", "门店号", "integer", None),
            ("fd_s_city", "city_id", "城市", "integer", None),
            ("fd_s_name", "name", "门店名称", "text", None),
        ],
    ),
    "tb_customers": (
        "customers",
        "客户",
        "一位客户",
        [
            ("fd_u_id", "id", "客户号", "integer", None),
            ("fd_u_city", "city_id", "城市", "integer", None),
            ("fd_u_tier", "tier", "等级", "text", None),
        ],
    ),
    "tb_cities": (
        "cities",
        "城市",
        "一座城市",
        [
            ("fd_c_id", "id", "城市号", "integer", None),
            ("fd_c_region", "region_id", "区域", "integer", None),
            ("fd_c_name", "name", "城市名称", "text", None),
        ],
    ),
    "tb_regions": (
        "regions",
        "区域",
        "一个区域",
        [
            ("fd_g_id", "id", "区域号", "integer", None),
            ("fd_g_name", "name", "区域", "text", None),
        ],
    ),
}

_SALES_RELATIONS: dict[str, tuple[str, str, str, str]] = {
    "rl_payment_order": ("tb_payments", "fd_p_order", "tb_orders", "fd_o_id"),
    "rl_refund_payment": ("tb_refunds", "fd_r_payment", "tb_payments", "fd_p_id"),
    "rl_order_store": ("tb_orders", "fd_o_store", "tb_stores", "fd_s_id"),
    "rl_order_customer": ("tb_orders", "fd_o_customer", "tb_customers", "fd_u_id"),
    "rl_store_city": ("tb_stores", "fd_s_city", "tb_cities", "fd_c_id"),
    "rl_customer_city": ("tb_customers", "fd_u_city", "tb_cities", "fd_c_id"),
    "rl_city_region": ("tb_cities", "fd_c_region", "tb_regions", "fd_g_id"),
}


def _reconcile_uid(ref: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"tao-reconcile/{ref}")


def sales_reconcile_catalog(engine: str) -> Catalog:
    """构造销售样本 ``sales_lab`` 的应用级目录快照（含已确认业务标识与引用键）。"""
    kind = ENGINE_KINDS[engine]
    schema = ENGINE_SCHEMAS[engine][0] if ENGINE_SCHEMAS[engine] else ""
    tables: dict[str, TableInfo] = {}
    for ref, (phys_name, title, row_meaning, raw_fields) in _SALES_TABLES.items():
        fields = {
            fid: FieldInfo(
                id=fid,
                uuid=_reconcile_uid(f"{engine}:{fid}"),
                table_id=ref,
                physical_name=col,
                display_name=label,
                comment=None,
                data_type=typ,
                physical_type=typ,
                precision=18 if typ == "decimal" else None,
                scale=2 if typ == "decimal" else None,
                nullable=False,
                position=idx,
                is_open=True,
                ai_visible=True,
                time_basis="business" if typ == "datetime" else None,
                unit_code="CNY" if exp is not None else None,
                unit_exponent=exp,
            )
            for idx, (fid, col, label, typ, exp) in enumerate(raw_fields, 1)
        }
        tables[ref] = TableInfo(
            id=ref,
            uuid=_reconcile_uid(f"{engine}:{ref}"),
            physical_schema=schema,
            physical_name=phys_name,
            display_name=title,
            row_meaning=row_meaning,
            comment=None,
            is_open=True,
            allow_detail=True,
            allow_sampling=True,
            ai_visible=True,
            fields=fields,
        )

    relations = {
        rid: RelationInfo(
            id=rid,
            uuid=_reconcile_uid(f"{engine}:{rid}"),
            from_table=a,
            to_table=z,
            cardinality="many_to_one",
            origin="declared",
            decision="confirmed",
            pairs=((af, zf),),
        )
        for rid, (a, af, z, zf) in _SALES_RELATIONS.items()
    }
    keys = tuple(
        [
            KeyInfo(
                id=f"bk_{ref[3:]}",
                uuid=_reconcile_uid(f"{engine}:bk_{ref[3:]}"),
                table=ref,
                kind="identity",
                target_table=None,
                origin="declared",
                decision="confirmed",
                fields=(raw_fields[0][0],),
            )
            for ref, (_, _, _, raw_fields) in _SALES_TABLES.items()
        ]
        + [
            KeyInfo(
                id=f"bk_{rid[3:]}",
                uuid=_reconcile_uid(f"{engine}:bk_{rid[3:]}"),
                table=a,
                kind="reference",
                target_table=z,
                origin="declared",
                decision="confirmed",
                fields=(af,),
                targets=(zf,),
            )
            for rid, (a, af, z, zf) in _SALES_RELATIONS.items()
        ]
    )
    return Catalog(
        source_id=_reconcile_uid(f"{engine}:src_sales"),
        source_ref="src_sales",
        name=f"销售样本（{ENGINE_NAMES[engine]}）",
        kind=kind,
        scope="platform",
        owner_id=None,
        status="active",
        timezone="Asia/Shanghai",
        structure_id=_reconcile_uid(f"{engine}:st_sales_3"),
        structure_ref="st_sales_3",
        structure_no=1,
        grant_epoch=1,
        ai_scope_epoch=1,
        model_data_level="none",
        max_concurrency=4,
        timeout_ms=15000,
        tables=tables,
        relations=relations,
        keys=keys,
    )


def sales_reconcile_analysis(catalog: Catalog) -> Analysis:
    """构造并确认应用级四库对账用的 ``pl_sales`` 分析定义（同协议示例）。"""
    raw: dict[str, Any] = {
        "schema": "tao.analysis/1.0",
        "timezone": "Asia/Shanghai",
        "calibers": [
            {
                "id": "cb_net",
                "term": "销售额",
                "statement": "实收 = 实际支付金额 − 退款金额，按订单合计。不含已取消的订单，按下单时间归月，地区按成交门店所在区域",
                "row": "一张订单",
                "inputs": [
                    {"id": "in_paid", "meaning": "实际支付金额", "when_missing": "0"},
                    {"id": "in_refund", "meaning": "退款金额", "when_missing": "0"},
                ],
                "value": {
                    "op": "sub",
                    "args": [{"input": "in_paid"}, {"input": "in_refund"}],
                },
                "aggregate": "sum",
                "conditions": [{"id": "cn_valid", "meaning": "不含已取消的订单"}],
                "period_by": "下单时间",
            }
        ],
        "plans": [
            {
                "id": "pl_sales",
                "title": "本月各区实收",
                "mode": "aggregate",
                "question_ids": ["qs_1"],
                "calibers": [
                    {
                        "caliber_id": "cb_net",
                        "as": "rw_net",
                        "inputs": {
                            "in_paid": {"ref": "ms_paid"},
                            "in_refund": {"ref": "ms_refund"},
                        },
                        "conditions": {"cn_valid": "ft_valid"},
                        "period": "ft_month",
                    }
                ],
                "source": {"source_id": catalog.source_ref, "structure_id": catalog.structure_ref},
                "base": {"table": "tb_orders", "grain": ["fd_o_id"]},
                "lookups": [
                    {
                        "id": "lk_region",
                        "table": "tb_regions",
                        "path": ["rl_order_store", "rl_store_city", "rl_city_region"],
                    }
                ],
                "rollups": [
                    {
                        "id": "ru_paid",
                        "table": "tb_payments",
                        "path": ["rl_payment_order"],
                        "filters": [{"field": "fd_p_status", "op": "eq", "value": "success"}],
                        "measures": [{"id": "ms_paid", "agg": "sum", "field": "fd_p_amount"}],
                    },
                    {
                        "id": "ru_refund",
                        "table": "tb_refunds",
                        "path": ["rl_refund_payment", "rl_payment_order"],
                        "filters": [],
                        "measures": [{"id": "ms_refund", "agg": "sum", "field": "fd_r_amount"}],
                    },
                ],
                "filters": [
                    {
                        "id": "ft_valid",
                        "at": "base",
                        "field": "fd_o_status",
                        "op": "not_in",
                        "value": ["cancelled"],
                    },
                    {
                        "id": "ft_month",
                        "at": "base",
                        "field": "fd_o_at",
                        "op": "in_window",
                        "param": "pa_month",
                    },
                    {
                        "id": "ft_region",
                        "at": "lk_region",
                        "field": "fd_g_name",
                        "op": "in",
                        "param": "pa_region",
                    },
                ],
                "dimensions": [{"id": "dm_region", "at": "lk_region", "field": "fd_g_name"}],
                "metrics": [
                    {"id": "mt_net", "caliber_id": "cb_net"},
                    {"id": "mt_orders", "agg": "count_rows"},
                ],
                "params": [
                    {
                        "id": "pa_month",
                        "type": "time_window",
                        "required": True,
                        "default": {"unit": "month", "offset": 0, "length": 1},
                        "allow": {
                            "units": ["month"],
                            "min_offset": -36,
                            "max_offset": 0,
                            "max_length": 12,
                            "absolute": True,
                        },
                    },
                    {
                        "id": "pa_region",
                        "type": "member",
                        "required": False,
                        "default": None,
                        "allow": {"max_items": 50},
                    },
                ],
                "outputs": [
                    {
                        "id": "ou_region",
                        "from": "dm_region",
                        "role": "dimension",
                        "type": "text",
                        "label": "区域",
                    },
                    {
                        "id": "ou_net",
                        "from": "mt_net",
                        "role": "metric",
                        "type": "decimal",
                        "label": "实收",
                        "unit": {"code": "CNY", "stored_exponent": -2},
                        "digits": 2,
                    },
                    {
                        "id": "ou_orders",
                        "from": "mt_orders",
                        "role": "metric",
                        "type": "integer",
                        "label": "订单数",
                    },
                ],
                "totals": True,
                "sort": [{"by": "ou_net", "dir": "desc"}, {"by": "ou_region", "dir": "asc"}],
                "limit": 200,
            }
        ],
    }
    analysis = Analysis.model_validate(raw)
    for idx, exp in enumerate(explain(analysis, catalog), 1):
        analysis = confirm(analysis, exp, f"cc_reconcile_{idx}")
    return analysis


def execute_app_plan_on_session(
    session: source_engines.Session,
    engine: str,
    catalog: Catalog,
    analysis: Analysis,
    *,
    plan_id: str = "pl_sales",
    consistency_mode: Literal["transaction", "statement", "live"] = "live",
    raw_params: dict[str, Any] | None = None,
) -> AppReconcileOutcome:
    """在已打开的只读会话上通过真实 ``compiled`` 与适配器执行 ``pl_sales`` 并校验独立核对。"""
    from tao.query.compiled import compile_plan, resolve_params

    plan = analysis.plan(plan_id)
    if plan is None:
        raise AppVerificationError("missing_plan", f"分析定义中缺少计划 {plan_id}")
    issues = check_analysis(analysis, catalog, plan_ids=[plan_id])
    if issues:
        raise AppVerificationError(
            "plan_invalid", "; ".join(f"{i.rule}: {i.message}" for i in issues)
        )

    resolved = resolve_params(plan, raw_params or {}, timezone=catalog.timezone)
    compiled = compile_plan(analysis, plan, catalog, resolved)

    if consistency_mode == "statement":
        comb = compiled.combined()
        raw_rows = session.fetch(comb.select, max_rows=comb.max_rows)
        results: dict[str, Sequence[tuple[Any, ...]]] = dict(compiled.split(raw_rows))
        if compiled.coverage is not None and compiled.coverage.name not in results:
            results[compiled.coverage.name] = session.fetch(
                compiled.coverage.select, max_rows=compiled.coverage.max_rows
            )
        actual_consistency = "statement"
        read_mode = "snapshot"
    else:
        stmts = [*compiled.main, *compiled.baseline]
        if compiled.coverage is not None:
            stmts.append(compiled.coverage)
        results = {stmt.name: session.fetch(stmt.select, max_rows=stmt.max_rows) for stmt in stmts}
        actual_consistency = "transaction" if session.mode == "snapshot" else "live"
        read_mode = "snapshot" if session.mode == "snapshot" else "live"

    verdict = compiled.judge(results)
    if verdict.status != "passed":
        failed_codes = [c["code"] for c in verdict.checks if c.get("result") == "failed"]
        raise AppVerificationError(
            verdict.status,
            f"独立核对未通过（{verdict.status}，失败项：{', '.join(failed_codes) or '无'}）",
        )

    assembled = compiled.assemble(results)
    checksum_by_group = {str(row[0]): exact_int(row[3]) for row in results.get("main_groups", ())}
    group_rows: list[tuple[str, int, int, Decimal]] = []
    for row in assembled.rows:
        region = str(row[0])
        net_val = exact_decimal(row[1])
        orders_val = exact_int(row[2])
        if region not in checksum_by_group:
            raise AppVerificationError("checksum_missing", f"主查询缺少区域“{region}”的校验和")
        group_rows.append((region, orders_val, checksum_by_group[region], net_val))

    latest_order: str | None = None
    cov_rows = results.get("coverage", ())
    if cov_rows and cov_rows[0] and cov_rows[0][0] is not None:
        raw_latest = cov_rows[0][0]
        latest_order = (
            raw_latest.isoformat() if hasattr(raw_latest, "isoformat") else str(raw_latest)
        )

    return AppReconcileOutcome(
        engine=engine,
        kind=catalog.kind,
        consistency=actual_consistency,
        read_mode=read_mode,
        verification=verdict.status,
        rows=tuple(group_rows),
        totals=assembled.totals,
        latest_order=latest_order,
    )


def reconcile_app_engine(
    engine: str,
    *,
    host: str = "host.docker.internal",
    secrets_dir: Path | str = "../../tools/sales",
    timeout_ms: int = 15_000,
    consistency_mode: Literal["transaction", "statement", "live"] | None = None,
    raw_params: dict[str, Any] | None = None,
) -> AppReconcileOutcome:
    """通过 ``sources.drivers`` + ``sources.engines`` 只读会话与真实编译器执行单库对账。

    密码仅从只读密钥文件读取并装入 ``drivers.Target``（不进 ``repr``，绝不打印）。
    """
    kind = ENGINE_KINDS[engine]
    secret_path = Path(secrets_dir) / f".env.{engine}_reader"
    password = secret_path.read_text(encoding="utf-8").rstrip("\r\n")
    target = drivers.Target(
        kind=kind,
        host=host,
        port=ENGINE_PORTS[engine],
        database="sales_lab",
        username="analyst",
        password=password,
        tls_mode="require" if engine in ("my", "ms") else "disable",
        schemas=ENGINE_SCHEMAS[engine],
    )
    catalog = sales_reconcile_catalog(engine)
    analysis = sales_reconcile_analysis(catalog)
    eff_consistency = consistency_mode or ENGINE_CONSISTENCY[engine]
    open_mode: source_engines.ReadMode = "snapshot" if eff_consistency == "transaction" else "live"

    db_engine = drivers.make_engine(target, pooled=False)
    try:
        session = source_engines._prepare_db_session(
            catalog.source_id, kind, open_mode, timeout_ms, db_engine
        )
        try:
            return execute_app_plan_on_session(
                session,
                engine,
                catalog,
                analysis,
                consistency_mode=eff_consistency,
                raw_params=raw_params,
            )
        finally:
            session.close()
    finally:
        db_engine.dispose()


def run_app_reconcile(
    engine_list: Sequence[str],
    *,
    host: str = "host.docker.internal",
    secrets_dir: Path | str = "../../tools/sales",
    expected: Mapping[str, GroupFact] | None = None,
    timeout_ms: int = 15_000,
) -> tuple[dict[str, AppReconcileOutcome], list[Mismatch]]:
    """对多库执行应用级 ``pl_sales`` 查询与独立核对，再逐区交叉对账。"""
    outcomes: dict[str, AppReconcileOutcome] = {}
    results: dict[str, Sequence[tuple[Any, ...]]] = {}
    failures: list[Mismatch] = []
    for eng in engine_list:
        try:
            outcome = reconcile_app_engine(
                eng, host=host, secrets_dir=secrets_dir, timeout_ms=timeout_ms
            )
            outcomes[eng] = outcome
            results[eng] = outcome.rows
        except AppVerificationError as exc:
            failures.append(Mismatch(eng, "全部", "独立核对", "passed", exc.status))
        except Exception as exc:  # noqa: BLE001 一库失败也要继续其余各库并统一判失败，绝不外泄密码
            failures.append(Mismatch(eng, "全部", "取数失败", "成功", type(exc).__name__))
    found = failures + reconcile(results, sources=engine_list, expected=expected)
    return outcomes, found
