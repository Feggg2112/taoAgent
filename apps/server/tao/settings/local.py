"""仅供 tao-local 的回环 Web 服务，正式镜像排除此配置及其路由。"""

from tao.settings.web import *  # noqa: F403

if (
    DATABASES["default"]["HOST"] != "127.0.0.1"  # noqa: F405
    or DATABASES["default"]["NAME"] != "tao"  # noqa: F405
    or ALLOWED_HOSTS != ["127.0.0.1"]  # noqa: F405
    or SESSION_COOKIE_SECURE  # noqa: F405
):
    raise RuntimeError("快切仅允许本机开发库")

ROOT_URLCONF = "tao.local_urls"
TAO_LOCAL_GRANT = env("TAO_LOCAL_GRANT")  # noqa: F405
