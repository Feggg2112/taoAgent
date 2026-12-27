"""协议文档里的完整示例都能按结构读入，写回后内容不变。"""

import json
import re
import unittest
from pathlib import Path

from django.test import SimpleTestCase

from tao.definitions.analysis import Analysis
from tao.definitions.interaction import Interaction
from tao.definitions.page import PageDoc

DOCS = Path(__file__).resolve().parents[3] / "docs/milestones/05-tao-agent/develop"


def examples(path: Path) -> list[dict]:
    """取出文档里可以解析的 JSON 示例。"""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    return [json.loads(x) for x in re.findall(r"```json\n(.*?)```", text, flags=re.S)]


@unittest.skipUnless(DOCS.exists(), "没有挂载文档目录")
class DocumentExampleTests(SimpleTestCase):
    """示例定义是前后端共用的样例。"""

    def test_examples_round_trip(self):
        found = {"tao.analysis/1.0": 0, "tao.page/1.0": 0, "tao.interaction/1.0": 0}
        kinds = {
            "tao.analysis/1.0": Analysis,
            "tao.page/1.0": PageDoc,
            "tao.interaction/1.0": Interaction,
        }
        for name in ("查询计划与页面协议.md", "shared/查询与页面协议.md"):
            for raw in examples(DOCS / name):
                kind = kinds.get(raw.get("schema"))
                if kind:
                    self.assertEqual(kind.model_validate(raw).to_json(), raw)
                    found[raw["schema"]] += 1
        self.assertEqual(
            found, {"tao.analysis/1.0": 2, "tao.page/1.0": 1, "tao.interaction/1.0": 1}
        )
