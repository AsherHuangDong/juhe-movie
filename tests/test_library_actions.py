"""片库行操作：右键按鼠标所在行生效，并保留“打开所在文件夹”。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QTableWidget, QWidget

from juhe.ui.copytext import TextCopyFilter
from juhe.ui.pages import LibraryPage


class LibraryActionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.page = LibraryPage.__new__(LibraryPage)
        QWidget.__init__(self.page)
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "测试剧-1.mp4")

    def tearDown(self) -> None:
        self.page.deleteLater()
        self.tmp.cleanup()

    def test_open_folder_uses_row_path(self) -> None:
        with patch("juhe.ui.pages.os.startfile") as startfile:
            self.page._open_folder_for({"title": "测试剧", "path": self.path})
        startfile.assert_called_once_with(self.tmp.name)

    def test_missing_folder_emits_toast(self) -> None:
        seen: list[str] = []
        self.page.toast.connect(seen.append)
        self.page._open_folder_for({"title": "测试剧", "path": ""})
        self.assertTrue(seen and "不存在" in seen[0])

    def test_table_keeps_its_own_context_menu(self) -> None:
        table = QTableWidget(1, 1)
        table.setProperty("ownContextMenu", True)
        event = QContextMenuEvent(QContextMenuEvent.Mouse, table.rect().center(),
                                  table.mapToGlobal(table.rect().center()))
        self.assertFalse(TextCopyFilter(table).eventFilter(table, event))


if __name__ == "__main__":
    unittest.main()
