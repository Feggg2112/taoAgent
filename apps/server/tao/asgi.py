"""Web 进程入口。启动时核对跨模块登记，缺一项就拒绝启动。"""

from django.core.asgi import get_asgi_application

application = get_asgi_application()

from tao.bootstrap import verify  # noqa: E402

verify()
