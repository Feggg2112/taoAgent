"""导出 OpenAPI 与三类定义的 JSON Schema，供前端生成类型和校验器。前后端共用同一份。"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand

from tao.api.app import api
from tao.definitions.analysis import Analysis
from tao.definitions.interaction import Interaction
from tao.definitions.page import PageDoc


class Command(BaseCommand):
    """输出内容稳定排序，重复执行不产生差异。``--check`` 只比对，不一致时退出码为 1。"""

    help = "导出接口与协议 Schema"

    def add_arguments(self, parser) -> None:
        parser.add_argument("--out", default="../studio/src/contract")
        parser.add_argument("--check", action="store_true")

    def handle(self, *args, **options) -> None:
        out = Path(options["out"])
        files = {
            "openapi.json": api.get_openapi_schema(path_prefix="/api/v1"),
            "analysis.schema.json": Analysis.model_json_schema(by_alias=True),
            "page.schema.json": PageDoc.model_json_schema(by_alias=True),
            "interaction.schema.json": Interaction.model_json_schema(by_alias=True),
        }
        stale = []
        for name, content in files.items():
            text = (
                json.dumps(content, ensure_ascii=False, indent=2, sort_keys=True, default=str)
                + "\n"
            )
            path = out / name
            if path.exists() and path.read_text(encoding="utf-8") == text:
                continue
            stale.append(name)
            if not options["check"]:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
        if options["check"] and stale:
            raise SystemExit("契约文件没有更新：" + "、".join(stale))
        self.stdout.write("已更新：" + ("、".join(stale) or "没有变化"))
