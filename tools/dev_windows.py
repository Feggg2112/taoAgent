"""让 Windows 后台 Python 服务收到本地停止请求后走正常的中断处理。"""

import _thread
import runpy
import sys
import threading
import time
from pathlib import Path


def watch(marker: Path) -> None:
    while not marker.exists():
        time.sleep(0.25)
    _thread.interrupt_main()


if __name__ == "__main__":
    _, path, module, *args = sys.argv
    sys.path[0] = str(Path.cwd())
    sys.argv = [module, *args]
    threading.Thread(target=watch, args=(Path(path),), daemon=True).start()
    runpy.run_module(module, run_name="__main__", alter_sys=True)
