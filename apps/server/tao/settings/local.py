"""仅供本地启动器和开发镜像使用，正式 Web 不含快切路由。"""

from tao.settings.base import env, flag
from tao.settings.web import *  # noqa: F403

TAO_ENV = env("TAO_ENV", "")
TAO_DEVTOOLS = flag("TAO_DEVTOOLS", False)
if TAO_DEVTOOLS and TAO_ENV in {"local", "development"}:
    ROOT_URLCONF = "tao.local_urls"
