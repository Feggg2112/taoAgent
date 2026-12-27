"""应用登记，只为提供管理命令。"""

from django.apps import AppConfig


class ApiConfig(AppConfig):
    """没有自己的表。"""

    name = "tao.api"
    label = "api"
