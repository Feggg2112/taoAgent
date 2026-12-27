"""Worker 命令行入口：``python -m tao.worker``。"""

import os

import django


def main() -> None:
    """初始化 Django 环境并启动 Worker 主循环。"""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tao.settings.worker")
    django.setup()
    from tao.worker.loop import run_forever

    run_forever()


if __name__ == "__main__":
    main()
