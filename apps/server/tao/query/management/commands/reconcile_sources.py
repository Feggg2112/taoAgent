"""四库逐区对账。任何一处不符都逐行列出，并以退出码 1 结束。

两种方式分开运行、分开报告，不能互相代替：

- ``--mode probe`` / ``--probe``：候选驱动直连样本库，用独立写成的语句。只说明驱动和样本一致。
- ``--mode app`` / ``--app``：经过平台目录快照、口径确认、计划编译（四库适配器）、
  ``sources.engines`` 只读会话执行与独立核对 ``passed``，逐区比较订单数、实收净额与订单号校验和。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from django.core.management.base import BaseCommand, CommandError
from sqlalchemy.pool import NullPool

from tao.query.reconcile import (
    DECEMBER_EXPECTED,
    ENGINE_NAMES,
    AppReconcileOutcome,
    GroupFact,
    Mismatch,
    exact_decimal,
    reconcile,
    run_app_reconcile,
)

NAMES = ENGINE_NAMES
_DEFAULT_EXPECTED = "tests/fixtures/sales_december.json"
_CONNECT = {
    "pg": ("postgresql+psycopg", 25432), "my": ("mysql+pymysql", 23306),
    "ms": ("mssql+mssqlpython", 21433), "doris": ("mysql+pymysql", 29030),
}  # fmt: skip
_HASH = {
    "pg": "(('x'||substr(md5(o.id::text),1,14))::bit(56)::bigint)::numeric",
    "my": "CAST(CONV(SUBSTRING(MD5(o.id),1,14),16,10) AS DECIMAL(38,0))",
    "ms": "CAST(CAST(SUBSTRING(HASHBYTES('MD5',CAST(o.id AS varchar(64))),1,7) AS bigint) AS decimal(38,0))",
    "doris": "CAST(CONV(SUBSTRING(MD5(CAST(o.id AS STRING)),1,14),16,10) AS DECIMAL(38,0))",
}


def probe_sql(engine: str) -> str:
    """独立写成的分区统计，不使用平台的编译器。固定为 2026 年 12 月、不含已取消的订单。"""
    return (
        f"SELECT g.name, COUNT(*), SUM({_HASH[engine]}) FROM orders o"
        " JOIN stores s ON o.store_id = s.id JOIN cities c ON s.city_id = c.id"
        " JOIN regions g ON c.region_id = g.id"
        " WHERE o.status <> 'cancelled' AND o.ordered_at >= '2026-12-01' AND o.ordered_at < '2027-01-01'"
        " GROUP BY g.name"
    )


def _resolve_mode(options: dict[str, Any]) -> str:
    """解析运行模式：兼容 ``--app``、``--probe`` 与 ``--mode app|probe``，缺省走应用级对账。"""
    explicit = options.get("mode")
    use_app = bool(options.get("app"))
    use_probe = bool(options.get("probe"))
    if use_app and use_probe:
        raise CommandError("不能同时指定 --app 和 --probe")
    if explicit and use_app and explicit != "app":
        raise CommandError("--app 与 --mode probe 冲突")
    if explicit and use_probe and explicit != "probe":
        raise CommandError("--probe 与 --mode app 冲突")
    if explicit:
        return explicit
    if use_probe:
        return "probe"
    return "app"


def _load_expected(expected_path: str, *, mode: str) -> dict[str, GroupFact]:
    raw = json.loads(Path(expected_path).read_text(encoding="utf-8"))
    is_default = expected_path == _DEFAULT_EXPECTED
    out: dict[str, GroupFact] = {}
    for name, item in raw.items():
        if "net" in item and item["net"] is not None:
            net_val = exact_decimal(item["net"])
        elif mode == "app" and is_default and name in DECEMBER_EXPECTED:
            net_val = DECEMBER_EXPECTED[name].net
        else:
            net_val = None
        out[name] = GroupFact(int(item["orders"]), int(item["checksum"]), net_val)
    return out


class Command(BaseCommand):
    """逐区核对订单数、实收净额和订单号校验和。"""

    help = "四库逐区对账，不符时退出码为 1"

    def add_arguments(self, parser) -> None:
        parser.add_argument("engines", nargs="*", default=[], help="pg my ms doris，缺省为全部")
        parser.add_argument(
            "--mode",
            choices=("probe", "app"),
            default=None,
            help="probe 探针直连；app 应用级编译执行与核对（缺省）",
        )
        parser.add_argument("--app", action="store_true", help="等同于 --mode app")
        parser.add_argument("--probe", action="store_true", help="等同于 --mode probe")
        parser.add_argument("--host", default="host.docker.internal", help="样本库主机地址")
        parser.add_argument("--secrets", default="../../tools/sales", help="只读密码文件所在目录")
        parser.add_argument("--expected", default=_DEFAULT_EXPECTED)

    def handle(self, *args, **options) -> None:
        mode = _resolve_mode(options)
        engines = options["engines"] or list(NAMES)
        if unknown := set(engines) - NAMES.keys():
            raise CommandError(f"未知的数据库：{'、'.join(sorted(unknown))}")
        expected = _load_expected(options["expected"], mode=mode)

        if mode == "app":
            outcomes, found = run_app_reconcile(
                engines,
                host=options["host"],
                secrets_dir=options["secrets"],
                expected=expected,
            )
            self._write_app_report(engines, outcomes)
            kind_label = "应用实测，经平台编译与核对"
        else:
            results: dict[str, Sequence[tuple[Any, ...]]] = {}
            failures: list[Mismatch] = []
            for engine in engines:
                try:
                    results[engine] = self._probe(engine, options)
                except Exception as exc:  # noqa: BLE001 一库连不上也要继续核对其余各库，最后统一判失败
                    failures.append(
                        Mismatch(engine, "全部", "取数失败", "成功", type(exc).__name__)
                    )
            found = failures + reconcile(results, sources=engines, expected=expected)
            for engine in engines:
                for name, orders, checksum in sorted(
                    results.get(engine, []), key=lambda r: str(r[0])
                ):
                    self.stdout.write(f"{NAMES[engine]} | {name} | {orders} 单 | 校验和 {checksum}")
            kind_label = "探针，候选驱动直连"

        for item in found:
            self.stderr.write(item.line())
        if found:
            raise SystemExit(1)
        self.stdout.write(f"一致：{len(engines)} 库 × {len(expected)} 区（{kind_label}）")

    def _write_app_report(
        self, engines: Sequence[str], outcomes: dict[str, AppReconcileOutcome]
    ) -> None:
        for engine in engines:
            outcome = outcomes.get(engine)
            if outcome is None:
                continue
            for name, orders, checksum, net in sorted(outcome.rows, key=lambda r: r[0]):
                self.stdout.write(
                    f"{NAMES[engine]} | {name} | {orders} 单 | 实收 {net:.2f} | "
                    f"校验和 {checksum} | 核对 {outcome.verification}（{outcome.consistency}）"
                )

    def _probe(self, engine: str, options: dict[str, Any]) -> Sequence[tuple[Any, ...]]:
        dialect, port = _CONNECT[engine]
        secret = (Path(options["secrets"]) / f".env.{engine}_reader").read_text().rstrip("\r\n")
        args = {
            "my": {"ssl": {"check_hostname": False}, "charset": "utf8mb4"},
            "doris": {"charset": "utf8mb4"},
        }.get(engine, {})
        query = {"Encrypt": "yes", "TrustServerCertificate": "yes"} if engine == "ms" else {}
        url = sa.URL.create(
            dialect, "analyst", secret, options["host"], port, "sales_lab", query=query
        )
        db = sa.create_engine(url, poolclass=NullPool, connect_args=args, hide_parameters=True)
        try:
            with db.connect() as con:
                return [tuple(r) for r in con.execute(sa.text(probe_sql(engine)))]
        finally:
            db.dispose()
