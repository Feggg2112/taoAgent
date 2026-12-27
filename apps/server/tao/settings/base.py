"""公共配置。敏感值只从 secret 文件读取，不写进环境变量、日志和代码库。"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]


def env(name: str, default: str | None = None) -> str:
    """读取环境变量，没有默认值时必须提供。"""
    value = os.environ.get(name, default)
    if value is None:
        raise RuntimeError(f"缺少环境变量 {name}")
    return value


def secret(name: str, default: str | None = None) -> str:
    """读取 ``<名称>_FILE`` 指向的 secret 文件，去掉结尾换行。"""
    path = os.environ.get(f"{name}_FILE")
    if path:
        return Path(path).read_text(encoding="utf-8").rstrip("\r\n")
    if default is None:
        raise RuntimeError(f"缺少 secret 文件 {name}_FILE")
    return default


def flag(name: str, default: bool) -> bool:
    """读取开关，只认 1 和 0。"""
    return env(name, "1" if default else "0") == "1"


DEBUG = False
SECRET_KEY = secret("TAO_SECRET_KEY", "" if os.environ.get("TAO_ALLOW_NO_SECRETS") else None)
ALLOWED_HOSTS = env("TAO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

#: 当前进程，写入每条执行记录，用来证明读页面没有经过 Worker
TAO_PROCESS = "web"
TAO_VERSION = env("TAO_VERSION", "dev")
TAO_PUBLIC_URL = env("TAO_PUBLIC_URL", "http://localhost:8780")
TAO_MASTER_KEYS_FILE = env("TAO_MASTER_KEYS_FILE", "/run/secrets/tao_master_keys")
TAO_STAGING_DIR = env("TAO_STAGING_DIR", "/data/staging")
TAO_FILES_DIR = env("TAO_FILES_DIR", "/data/files")
#: 模型供应商允许使用的私网主机，逗号分隔。默认不允许，避免被用来探测内网
TAO_MODEL_PRIVATE_HOSTS = [h for h in env("TAO_MODEL_PRIVATE_HOSTS", "").split(",") if h]
#: 验收“变一次”“一直在变”时，把数据库来源固定为依次读取。不做界面开关
TAO_FORCE_LIVE_READ = flag("TAO_FORCE_LIVE_READ", False)

INSTALLED_APPS = [
    "django.contrib.sessions",
    "django.contrib.postgres",
    "tao.schema",
    "tao.common",
    "tao.accounts",
    "tao.audit",
    "tao.aiconfig",
    "tao.sources",
    "tao.catalog",
    "tao.query",
    "tao.boards",
    "tao.sharing",
    "tao.tasks",
    "tao.conversations",
    "tao.handover",
    "tao.api",
]

MIDDLEWARE = [
    "tao.api.middleware.RequestLogMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "tao.api.middleware.CsrfMiddleware",
]

ROOT_URLCONF = "tao.urls"
ASGI_APPLICATION = "tao.asgi.application"
TEMPLATES: list[dict] = []
APPEND_SLASH = False

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": env("TAO_DB_HOST", "db"),
        "PORT": env("TAO_DB_PORT", "5432"),
        "NAME": env("TAO_DB_NAME", "tao"),
        "USER": env("TAO_DB_USER", "tao_web"),
        "PASSWORD": secret("TAO_DB_PASSWORD", ""),
        # 每个线程各取一条连接会随并发无限增长，改用进程内连接池
        "OPTIONS": {
            "pool": {
                "min_size": 2,
                "max_size": int(env("TAO_DB_POOL_MAX", "24")),
                "timeout": 10,
            }
        },
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_NAME = "tao_session"
SESSION_COOKIE_AGE = 14 * 24 * 3600
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
# 本机用 http 访问且浏览器不把 localhost 视为安全来源时，才需要关掉
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = flag("TAO_COOKIE_SECURE", True)
CSRF_COOKIE_NAME = "tao_csrf"
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_HEADER_NAME = "HTTP_X_CSRF_TOKEN"
CSRF_TRUSTED_ORIGINS = [TAO_PUBLIC_URL]

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CONTENT_TYPE_NOSNIFF = True

# 上传走流式写入暂存目录，超过此值不进内存
DATA_UPLOAD_MAX_MEMORY_SIZE = 4 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "UTC"
USE_TZ = True
USE_I18N = False

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request": {"()": "tao.common.logs.RequestIdFilter"}},
    "formatters": {"json": {"()": "tao.common.logs.JsonFormatter"}},
    "handlers": {
        "stdout": {
            "class": "logging.StreamHandler",
            "formatter": "json",
            "filters": ["request"],
        }
    },
    "root": {"handlers": ["stdout"], "level": env("TAO_LOG_LEVEL", "INFO")},
    "loggers": {
        # 访问日志由 RequestLogMiddleware 输出，不带查询串；uvicorn 自带的会带上检索词
        "uvicorn.access": {"handlers": [], "propagate": False},
        # 语句和参数可能含业务数据，任何级别都不输出
        "django.db.backends": {"handlers": [], "propagate": False},
        "sqlalchemy.engine": {"handlers": [], "propagate": False},
    },
}
