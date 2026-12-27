"""建库与迁移，使用可以改结构的账号。只在部署步骤里运行，不提供服务。"""

from tao.settings.base import *  # noqa: F403

DATABASES["default"]["OPTIONS"] = {}  # noqa: F405
