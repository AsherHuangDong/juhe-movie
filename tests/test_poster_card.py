"""作品卡：整卡可点、可聚焦、无障碍为带名称的 Button。"""

from __future__ import annotations

import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from juhe.domain import CatalogItem
from juhe.ui.copytext import TextCopyFilter
from juhe.ui.widgets import PosterCard


class PosterCardAccessibilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.filter = TextCopyFilter(cls.app)
        cls.app.installEventFilter(cls.filter)

    def setUp(self) -> None:
        self.item = CatalogItem(
            title="测试剧名", url="https://example.com/d/1", sub="3 源 · 12 集",
            source_id="test", source_name="测试源")
        self.card = PosterCard(self.item)
        self.card.show()
        self.app.processEvents()
        self.hits = []
        self.card.activated.connect(lambda item: self.hits.append(item.title))

    def tearDown(self) -> None:
        self.card.close()
        self.card.deleteLater()
        self.app.processEvents()

    def test_accessible_role_and_name(self) -> None:
        iface = QAccessible.queryAccessibleInterface(self.card)
        self.assertIsNotNone(iface)
        self.assertEqual(iface.role(), QAccessible.Role.Button)
        self.assertEqual(iface.text(QAccessible.Name), "测试剧名")

    def test_card_accepts_focus_and_tab(self) -> None:
        self.assertTrue(self.card.focusPolicy() & Qt.TabFocus)
        self.assertTrue(self.card.focusPolicy() & Qt.ClickFocus)

    def test_every_card_region_is_clickable(self) -> None:
        points = [
            ("cover", self.card.cover.geometry().center()),
            ("title", self.card.title_label.geometry().center()),
            ("sub", self.card.sub_label.geometry().center()),
            ("bottom", QPoint(30, self.card.height() - 6)),
        ]
        for name, pos in points:
            with self.subTest(region=name):
                target = QApplication.widgetAt(self.card.mapToGlobal(pos))
                self.assertIs(target, self.card, f"{name} 区域应落在卡片按钮上")
                before = len(self.hits)
                QTest.mouseClick(self.card, Qt.LeftButton, pos=pos)
                self.app.processEvents()
                self.assertEqual(len(self.hits), before + 1)

    def test_enter_activates_card(self) -> None:
        self.card.setFocus()
        self.app.processEvents()
        QTest.keyClick(self.card, Qt.Key_Return)
        self.app.processEvents()
        self.assertEqual(self.hits, ["测试剧名"])

    def test_long_title_stays_two_lines_and_elides_the_second(self) -> None:
        title = "DLDSS-608 " + "very long title " * 20
        item = CatalogItem(title=title, url="https://example.com/d/2", sub="仅预告",
                           source_id="test", source_name="测试源")
        card = PosterCard(item)
        card.show()
        self.app.processEvents()
        try:
            lines = card.title_label.text().splitlines()
            self.assertEqual(2, len(lines), lines)
            self.assertTrue(lines[1].endswith("…"), lines)
            self.assertEqual(title, card.title_label.toolTip())
            self.assertLessEqual(card.title_label.height(),
                                 card.title_label.fontMetrics().lineSpacing() * 2 + 4)
        finally:
            card.close()
            card.deleteLater()
            self.app.processEvents()


    def test_translated_title_is_displayed_and_original_is_in_tooltip(self) -> None:
        item = CatalogItem(
            title="DLDSS-608 A home / visit with unprotected",
            title_zh="DLDSS-608 未经保护的家庭访问",
            url="https://example.com/d/3", sub="仅预告",
            source_id="test", source_name="测试源")
        card = PosterCard(item)
        card.show()
        self.app.processEvents()
        try:
            self.assertIn("未经保护", card.title_label.text())
            self.assertIn("原文：DLDSS-608 A home", card.title_label.toolTip())
            self.assertEqual(item.title, card.title_label.property("copyText"))
        finally:
            card.close()
            card.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
