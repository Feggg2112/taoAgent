"""命令行入口。缺省使用 Web 配置，建库与迁移用 tao.settings.migrate。"""

import os
import sys

if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tao.settings.web")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)
