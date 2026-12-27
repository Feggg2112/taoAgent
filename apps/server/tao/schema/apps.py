"""结构应用。所有应用载入后统一登记跨模块的事件处理和访问检查。"""

from django.apps import AppConfig


class SchemaConfig(AppConfig):
    """放在 INSTALLED_APPS 首位，迁移只在这一个应用里，顺序因此唯一。"""

    name = "tao.schema"
    label = "schema"

    def ready(self) -> None:
        from tao.bootstrap import register_all

        register_all()
