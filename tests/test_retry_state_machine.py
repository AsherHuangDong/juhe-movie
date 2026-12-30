"""第九轮：下载失败→重试→完成的状态机，以及“完成必须有真实文件”的兜底。"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import Qt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe import applog
from juhe.domain import PlaySpec
from juhe.downloads import DownloadManager


class _NoPersistManager(DownloadManager):
    def _load(self) -> None:
        self._jobs = []
        self._seq = 0

    def _save(self) -> None:
        return None


def _settings(out_dir: str):
    return SimpleNamespace(out_dir=out_dir, quality="自动（最高）", jobs=2, max_tasks=1)


class _ToggleHandler(BaseHTTPRequestHandler):
    fail = True
    hits = 0
    payload = b"R" * 16384

    def do_GET(self):  # noqa: N802
        type(self).hits += 1
        if type(self).fail:
            self.send_response(500)
            self.send_header("Content-Length", "3")
            self.end_headers()
            self.wfile.write(b"err")
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(type(self).payload)))
        self.end_headers()
        self.wfile.write(type(self).payload)

    def log_message(self, *args):
        return None


def _wait(predicate, timeout: float = 12.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        threading.Event().wait(0.01)
    return predicate()


def _compact(states):
    out = []
    for state in states:
        if not out or out[-1] != state:
            out.append(state)
    return out


class DownloadRetryStateMachineTest(unittest.TestCase):
    def test_fail_retry_run_done_sequence_and_file_exists(self) -> None:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _ToggleHandler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with patch.object(applog, "LOG_FILE", os.path.join(tmp, "app.log")):
                    mgr = _NoPersistManager(_settings(tmp), catalog=None)
                    states = []
                    mgr.jobsChanged.connect(
                        lambda jobs: states.append(jobs[0]["state"]),
                        Qt.DirectConnection,
                    )
                    jid = mgr.add(
                        PlaySpec(kind="direct",
                                 url=f"http://127.0.0.1:{srv.server_port}/x.mp4"),
                        "重试样-1")
                    job = mgr._find(jid)

                    mgr.start()
                    self.assertTrue(_wait(lambda: job.state == "fail"))
                    self.assertEqual(job.state, "fail")
                    _ToggleHandler.fail = False
                    mgr.retry(jid)
                    self.assertTrue(_wait(lambda: job.state == "done"))

                    seq = _compact(states)
                    self.assertEqual(seq[-4:], ["fail", "wait", "run", "done"],
                                     f"实际状态序列：{seq}")
                    self.assertEqual(job.state, "done")
                    self.assertEqual(job.pct, 100)
                    self.assertTrue(job.dest, "完成态必须有目标路径")
                    self.assertTrue(os.path.isfile(job.dest), "完成态文件必须真实存在")
                    self.assertEqual(os.path.getsize(job.dest), len(_ToggleHandler.payload))
        finally:
            srv.shutdown()
            srv.server_close()
            _ToggleHandler.fail = True
            _ToggleHandler.hits = 0

    def test_done_without_file_is_downgraded_to_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(applog, "LOG_FILE", os.path.join(tmp, "app.log")):
                mgr = _NoPersistManager(_settings(tmp), catalog=None)
                jid = mgr.add(PlaySpec(kind="direct", url="http://example.invalid/x.mp4"),
                              "缺失样本-1")
                job = mgr._find(jid)
                missing = os.path.join(tmp, "not-created.mp4")
                mgr._finish(job, "done", "已完成", missing)
                self.assertEqual(job.state, "fail")
                self.assertEqual(job.detail, "下载完成但文件缺失")
                self.assertEqual(job.error_title, "下载文件没有生成")
                self.assertIn("目标文件不存在", job.error_text)
                self.assertEqual(job.pct, 0)


if __name__ == "__main__":
    unittest.main()
