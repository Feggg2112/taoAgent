"""本机启动涉及的跨平台通知和解析进程边界。"""

import os
import select
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from django.test import SimpleTestCase

from tao.sources.files import runner
from tao.tasks.notify import NotificationHub, WorkerListener


class LocalRuntimeTests(SimpleTestCase):
    def test_listener_wakeup(self):
        listener = WorkerListener()
        self.addCleanup(listener.close)
        listener.wake()
        self.assertTrue(select.select([listener._wake_r], [], [], 0)[0])
        with mock.patch.object(listener, "_ensure_conn", return_value=None):
            self.assertEqual(listener.poll(0), [])
        self.assertFalse(select.select([listener._wake_r], [], [], 0)[0])
        listener.close()
        self.assertEqual(listener.poll(0), [])

    def test_hub_wakeup(self):
        hub = NotificationHub()
        hub._ensure_sockets()
        self.addCleanup(hub._close_sockets)
        hub._wake_thread()
        self.assertTrue(select.select([hub._wake_r], [], [], 0)[0])
        hub._drain_sockets()
        self.assertFalse(select.select([hub._wake_r], [], [], 0)[0])

    def test_parser_environment(self):
        with mock.patch.dict(
            os.environ, PYTHONPATH="path with spaces", TAO_DB_PASSWORD_FILE="private"
        ):
            env = runner._clean_env()
        self.assertTrue(env["PYTHONPATH"].endswith(os.pathsep + "path with spaces"))
        self.assertNotIn("TAO_DB_PASSWORD_FILE", env)
        with mock.patch.object(runner.os, "name", "nt"):
            self.assertIsNone(runner._make_preexec(15))

    def test_csv_preview_in_directory_with_spaces(self):
        with TemporaryDirectory(prefix="tao local ") as folder:
            path = Path(folder) / "数据 文件.csv"
            path.write_text("商品,数量\n茶,2\n", encoding="utf-8")
            preview = runner.read_preview(raw_path=path, file_format="csv")
            self.assertIn("茶", str(preview))
