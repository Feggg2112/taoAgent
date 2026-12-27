"""应用登记。"""

from django.apps import AppConfig


class HandoverConfig(AppConfig):
    """模块名与应用标签一致，表映射按标签互相引用。"""

    name = "tao.handover"
    label = "handover"
