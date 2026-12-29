"""片库行内动作：每一行都要有独立的“打开文件夹”，并保留右键菜单入口。"""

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
from PySide6.QtWidgets import QApplication, QPushButton, QTableWidget, QWidget

from juhe.ui.copytext import TextCopyFilter
from juhe.ui.pages import LibraryPage


class LibraryRowActionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.page = LibraryPage.__new__(LibraryPage)
        QWidget.__init__(self.page)
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "测试剧-1.mp4")
        self.row = {"title": "测试剧", "path": self.path}

    def tearDown(self) -> None:
        self.page.deleteLater()
        self.tmp.cleanup()

    def test_each_row_has_folder_button(self) -> None:
        cell = self.page._folder_cell(self.row)
        btn = cell.findChild(QPushButton)
        self.assertIsNotNone(btn)
        self.assertEqual(btn.text(), "打开文件夹")
        self.assertIn("测试剧", btn.accessibleName())
        self.assertTrue(btn.isEnabled())

    def test_click_opens_row_parent_folder(self) -> None:
        cell = self.page._folder_cell(self.row)
        with patch("juhe.ui.pages.os.startfile") as startfile:
            cell.findChild(QPushButton).click()
        startfile.assert_called_once_with(self.tmp.name)

    def test_row_without_file_is_disabled(self) -> None:
        cell = self.page._folder_cell({"title": "无文件", "path": ""})
        self.assertFalse(cell.findChild(QPushButton).isEnabled())

    def test_table_keeps_its_own_context_menu(self) -> None:
        table = QTableWidget(1, 1)
        table.setProperty("ownContextMenu", True)
        event = QContextMenuEvent(QContextMenuEvent.Mouse, table.rect().center(),
                                  table.mapToGlobal(table.rect().center()))
        self.assertFalse(TextCopyFilter(table).eventFilter(table, event))


if __name__ == "__main__":
    unittest.main()
