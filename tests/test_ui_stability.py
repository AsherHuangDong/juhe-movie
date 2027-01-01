"""第七轮 UI/稳定性回归：错误出口、取消清理、超长路径与可访问说明。"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from juhe import applog
from juhe.domain import CatalogItem, PlaySpec
from juhe.downloads import DownloadManager
from juhe.errors import humanize_error
from juhe.ui.theme import C, QSS


class ThemeScrollbarTest(unittest.TestCase):
    def test_scrollbar_groove_is_dark_and_handle_is_light(self) -> None:
        # Qt 不会把 QScrollBar 的透明背景传给 add-page/sub-page，必须显式上色，
        # 否则槽会退化成白色，和深色页面形成一条刺眼的白条。
        self.assertIn("QScrollBar::add-page:vertical", QSS)
        self.assertIn("QScrollBar::sub-page:vertical", QSS)
        self.assertIn(f"QScrollBar:vertical {{ background: #333c4d;", QSS)
        self.assertIn(f"QScrollBar::handle:vertical {{ background: {C['text']};", QSS)
        self.assertNotIn("QScrollBar:vertical {{ background: transparent;", QSS)


class _NoPersistManager(DownloadManager):
    def _load(self) -> None:
        self._jobs = []
        self._seq = 0

    def _save(self) -> None:
        return None


def _settings(out_dir: str):
    return SimpleNamespace(out_dir=out_dir, quality="自动（最高）", jobs=2, max_tasks=1)


class _NotFound(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(404)
        self.end_headers()
        self.wfile.write(b"not found")

    def log_message(self, *args):
        return None


class ErrorClassUiTest(unittest.TestCase):
    def test_permission_error_has_actionable_copy(self) -> None:
        info = humanize_error(PermissionError("Permission denied: C:\\只读目录"))
        self.assertEqual(info.errorClass, "dependency")
        self.assertEqual(info.title, "目标目录不可写")
        self.assertIn("写权限", info.hint)
        self.assertIn("Permission denied", info.detail)

    def test_http_status_survives_manager_wrapper(self) -> None:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _NotFound)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                mgr = _NoPersistManager(_settings(tmp), catalog=None)
                with self.assertRaises(RuntimeError) as ctx:
                    mgr._http_get(f"http://127.0.0.1:{srv.server_port}/x", {})
                self.assertEqual(getattr(ctx.exception, "errorClass", ""), "http")
                self.assertEqual(humanize_error(ctx.exception).errorClass, "http")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_log_redacts_signed_query(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "juhe_app.log")
            with patch.object(applog, "LOG_FILE", path):
                got = applog.record_exception(
                    "download", RuntimeError("GET https://x.test/a.m3u8?token=abc&sign=deadbeef"))
                self.assertEqual(got, path)
                with open(path, encoding="utf-8") as fh:
                    text = fh.read()
                self.assertIn("errorClass=dependency", text)
                self.assertNotIn("abc", text)
                self.assertNotIn("deadbeef", text)


class CancelCleanupTest(unittest.TestCase):
    def test_cancel_waiting_job_removes_part_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = _NoPersistManager(_settings(tmp), catalog=None)
            jid = mgr.add(PlaySpec(kind="direct", url="http://example.invalid/x.mp4"), "测试剧-1")
            job = mgr._find(jid)
            path = os.path.join(tmp, "测试剧-1.mp4.part")
            with open(path, "wb") as f:
                f.write(b"half")
            cache = mgr._cache_dir(job)
            os.makedirs(cache, exist_ok=True)
            with open(os.path.join(cache, "00001.ts.part"), "wb") as f:
                f.write(b"part")
            mgr.cancel(jid)
            self.assertEqual(job.state, "cancel")
            self.assertFalse(os.path.exists(path), "取消后不应留下半截文件")
            self.assertFalse(os.path.exists(cache), "取消后分片缓存也要清掉")
            self.assertEqual(mgr.active_count(), 0)


class DownloadsBannerTest(unittest.TestCase):
    def test_failed_job_exposes_detail_and_log_entry(self) -> None:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        from juhe.ui.pages import DownloadsPage

        page = DownloadsPage(_NoPersistManager(_settings(tempfile.gettempdir()), catalog=None))
        page.refresh([{
            "id": 1, "title": "失败样本-1", "state": "fail", "pct": 12.0,
            "speed_text": "", "eta_text": "失败", "dest": "", "detail": "失败",
            "error_title": "目标目录不可写",
            "error_hint": "换到可写目录后重试。",
            "error_text": "Permission denied",
            "error_class": "dependency", "log_path": os.path.join(tempfile.gettempdir(), "x.log"),
        }])
        self.assertFalse(page.error_banner.isHidden())
        self.assertIn("目标目录不可写", page.error_title.text())
        self.assertIn("详情 / 日志", page.btn_error_detail.text())
        page.deleteLater()
        app.processEvents()


class R8UiRegressionTest(unittest.TestCase):
    def test_two_line_title_stopped_progress_and_full_path_tooltip(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        from juhe.ui.pages import DownloadsPage
        from juhe.ui.widgets import PosterCard

        long_title = "重生后我在长安开了一家很大的连锁客栈"
        card = PosterCard(CatalogItem(
            title=long_title, url="https://example.invalid/work/1", sub="30 集",
            source_id="fake-a", source_name="示例片源 A", kind="fake"))
        self.assertFalse(card.title_label.wordWrap())
        lines = card.title_label.text().splitlines()
        self.assertEqual(2, len(lines), lines)
        self.assertEqual(card.title_label.toolTip(), long_title)
        self.assertGreaterEqual(card.title_label.height(),
                                card.title_label.fontMetrics().lineSpacing() * 2)
        self.assertLessEqual(card.cover._placeholder_px, 16)

        path = r"C:\Users\Public\下载\重生客栈-08.mp4"
        page = DownloadsPage(_NoPersistManager(_settings(tempfile.gettempdir()), catalog=None))
        page.refresh([
            {"id": 1, "title": "失败样本-1", "state": "fail", "pct": 72.0,
             "speed_text": "", "eta_text": "失败", "dest": "", "detail": "HTTP 403"},
            {"id": 2, "title": "取消样本-2", "state": "cancel", "pct": 40.0,
             "speed_text": "", "eta_text": "已取消", "dest": "", "detail": "已取消"},
            {"id": 3, "title": "完成样本-3", "state": "done", "pct": 100.0,
             "speed_text": "", "eta_text": "已完成", "dest": path, "detail": "已完成"},
        ])
        failed = page.table.cellWidget(0, 2)
        cancelled = page.table.cellWidget(1, 2)
        completed = page.table.cellWidget(2, 2)
        self.assertEqual(failed.label.text(), "已停止（72%）")
        self.assertEqual(failed.bar.value(), 72)
        self.assertIn("#b45b65", failed.bar.styleSheet())
        self.assertEqual(cancelled.label.text(), "已停止（40%）")
        self.assertIn("#7d8797", cancelled.bar.styleSheet())
        self.assertEqual(completed.label.text(), "100%")
        file_item = page.table.item(2, 5)
        self.assertEqual(file_item.text(), path)
        self.assertEqual(file_item.toolTip(), path)
        self.assertEqual(file_item.data(Qt.UserRole), path)
        page.deleteLater()
        card.deleteLater()
        app.processEvents()


class R9PlayerFailureActionTest(unittest.TestCase):
    def test_failure_notice_primary_action_is_clickable_switch_source(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QPushButton

        app = QApplication.instance() or QApplication([])
        from juhe.ui.player import PlayerNotice, PlayerPage

        notice = PlayerNotice()
        notice.set_message("旧失败", "旧卡片", "", "")
        notice.add_action("过期入口", lambda: None)
        notice.show()
        clicked = []
        hint = QPushButton()
        retry = QPushButton()
        fake = SimpleNamespace(
            notice=notice,
            player=SimpleNamespace(position=lambda: 0),
            detail=SimpleNamespace(title="失败换源测试剧"),
            source_id="fake-a",
            index=0,
            line=0,
            variants=[SimpleNamespace(source_id="fake-a", source_name="片源 A", url="x")],
            hint=hint,
            retry=retry,
            spec=None,
            _auto_tried=set(),
            _auto_switch_done=False,
            _switch_first_alt=lambda: clicked.append("switch"),
            _load=lambda _i: None,
            _switch_line=lambda _i: None,
            _layout_overlays=lambda: None,
            _sync_center=lambda: None,
            _list_alternate_sources=lambda: None,
        )
        with patch.object(applog, "LOG_FILE", os.path.join(tempfile.gettempdir(), "r9-ui.log")):
            PlayerPage._show_play_error(fake, "这集暂时放不出来", "模拟 HTTP 403", 0)
        app.processEvents()

        buttons = [b for b in notice.findChildren(QPushButton) if b.isVisible()]
        labels = [b.text() for b in buttons]
        self.assertIn("换源播放", labels)
        self.assertIn("重新解析", labels)
        self.assertNotIn("过期入口", labels, "重新显示失败卡片时不能残留旧按钮")
        primary = next(b for b in buttons if b.text() == "换源播放")
        self.assertTrue(primary.isEnabled())
        QTest.mouseClick(primary, Qt.LeftButton)
        self.assertEqual(clicked, ["switch"])
        notice.deleteLater()
        hint.deleteLater()
        retry.deleteLater()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
