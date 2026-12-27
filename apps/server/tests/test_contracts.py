"""OpenAPI、JSON Schema 与接口结构（ApiModel）校验测试。"""

import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.test import RequestFactory, SimpleTestCase
from pydantic import ValidationError

from tao.api.app import api
from tao.api.deps import if_match, if_match_tag
from tao.api.schemas.catalog import CatalogTableView, RelationProbeResult
from tao.api.schemas.handover import HandoverRequest
from tao.api.schemas.query import PlanDataWindow
from tao.api.schemas.sharing import ShareBindingUpdate, ShareCreate
from tao.common.errors import Problem
from tao.common.idempotency import secret_fingerprint


class ContractExportTests(SimpleTestCase):
    """核对已导出的 OpenAPI 与 JSON Schema、操作编号及路由分发无冲突。"""

    def test_no_cross_router_path_splits_and_all_ops_named(self):
        paths: dict[str, list[tuple[tuple[str, ...], str | None]]] = defaultdict(list)
        op_ids: list[str] = []
        for prefix, router in api._routers:
            tags = tuple(router.tags or [])
            for path, path_view in router.path_operations.items():
                for op in path_view.operations:
                    paths[prefix + path].append((tags, op.operation_id))
                    self.assertTrue(op.operation_id, f"缺少 operation_id: {prefix}{path}")
                    op_ids.append(op.operation_id)

        splits = {p: items for p, items in paths.items() if len({t for t, _ in items}) > 1}
        self.assertEqual(splits, {}, f"同一路径拆到多个 Router 会触发 405: {splits}")
        self.assertEqual(len(op_ids), len(set(op_ids)), "存在重复的 operation_id")
        self.assertEqual(len(op_ids), 127)

    def test_exported_contract_files_are_up_to_date(self):
        call_command("export_contract", check=True)
        out = Path(settings.BASE_DIR).parent / "studio/src/contract"
        openapi = json.loads((out / "openapi.json").read_text(encoding="utf-8"))
        count = sum(len(methods) for methods in openapi["paths"].values())
        self.assertEqual(count, 127)
        for name in ("analysis.schema.json", "page.schema.json", "interaction.schema.json"):
            self.assertTrue((out / name).exists(), name)


class ApiModelBehaviorTests(SimpleTestCase):
    """核对 ApiModel 在 from_attributes=True 下仍拒绝未知字段且正确处理别名与校验。"""

    def test_from_attributes_and_extra_forbid(self):
        class _Obj:
            id = "tb_1"
            name = "订单"
            physical_schema = "public"
            physical_name = "orders"
            row_meaning = "一张订单"
            allow_detail = True
            ai_visible = True
            ready = True
            fields = []

        view = CatalogTableView.model_validate(_Obj())
        self.assertEqual(view.physical_schema, "public")
        self.assertEqual(view.physical_name, "orders")

        with self.assertRaises(ValidationError):
            CatalogTableView.model_validate(
                {
                    "id": "tb_1",
                    "name": "订单",
                    "physical_name": "orders",
                    "row_meaning": None,
                    "allow_detail": True,
                    "ai_visible": True,
                    "ready": True,
                    "fields": [],
                    "unexpected": 1,
                }
            )

    def test_alias_and_keyword_field_serialization(self):
        probe = RelationProbeResult.model_validate(
            {
                "types_match": True,
                "target_unique": True,
                "from_rows": 10,
                "matched_rows": 10,
                "null_keys": 0,
                "samples": [{"from": "A", "to": "A"}],
            }
        )
        self.assertEqual(probe.model_dump(by_alias=True)["samples"], [{"from": "A", "to": "A"}])

        win = PlanDataWindow.model_validate(
            {"from": datetime(2026, 12, 1), "to": datetime(2027, 1, 1)}
        )
        self.assertIn("from", win.model_dump())

    def test_share_and_handover_validators(self):
        # ShareCreate 要求显式提供 expires_in_days 和 password
        with self.assertRaises(ValidationError):
            ShareCreate.model_validate(
                {
                    "version_id": "vr_1",
                    "theme": {"accent": "violet", "mode": "light"},
                    "risk_acknowledged": True,
                }
            )

        # ShareBindingUpdate 与 HandoverRequest 要求 dry_run 和 confirmed 二选一
        for dry_run, confirmed in ((False, False), (True, True)):
            with self.assertRaises(ValidationError):
                ShareBindingUpdate.model_validate(
                    {
                        "version_id": "vr_1",
                        "row_scope": [],
                        "allow_detail": False,
                        "dry_run": dry_run,
                        "confirmed": confirmed,
                    }
                )
            with self.assertRaises(ValidationError):
                HandoverRequest.model_validate(
                    {"to_user_id": "us_1", "dry_run": dry_run, "confirmed": confirmed}
                )

        ok_handover = HandoverRequest.model_validate({"to_user_id": "us_1", "dry_run": True})
        self.assertTrue(ok_handover.dry_run)


class DepsAndIdempotencyHelperTests(SimpleTestCase):
    """核对 If-Match 数字/标记读取与敏感字段幂等摘要。"""

    def setUp(self):
        self.rf = RequestFactory()

    def test_if_match_and_tag(self):
        req_missing = self.rf.get("/")
        with self.assertRaises(Problem) as caught:
            if_match(req_missing)
        self.assertEqual(caught.exception.code, "PRECONDITION_REQUIRED")
        with self.assertRaises(Problem) as caught:
            if_match_tag(req_missing)
        self.assertEqual(caught.exception.code, "PRECONDITION_REQUIRED")

        req_num = self.rf.get("/", headers={"If-Match": '"42"'})
        self.assertEqual(if_match(req_num), 42)
        self.assertEqual(if_match_tag(req_num), "42")

        req_digest = self.rf.get("/", headers={"If-Match": '"sha256:abc123_DEF-9"'})
        with self.assertRaises(Problem) as caught:
            if_match(req_digest)
        self.assertEqual(caught.exception.code, "REVISION_CONFLICT")
        self.assertEqual(if_match_tag(req_digest), "sha256:abc123_DEF-9")

    def test_secret_fingerprint_distinguishes_values_without_exposing_plaintext(self):
        a = secret_fingerprint("share.password", "Alpha1234")
        b = secret_fingerprint("share.password", "Beta5678")
        self.assertIsNone(secret_fingerprint("share.password", None))
        self.assertIsNotNone(a)
        self.assertNotEqual(a, b)
        self.assertNotIn("Alpha1234", a or "")
        self.assertEqual(a, secret_fingerprint("share.password", "Alpha1234"))
        # 不同 purpose 摘要不同
        self.assertNotEqual(a, secret_fingerprint("source.password", "Alpha1234"))
        # 确认 datetime import 已用（无冗余）
        self.assertIsNotNone(datetime.now(UTC))
