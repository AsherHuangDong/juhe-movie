"""片源页分类：下拉可选、表格有分类列、保存后能读回。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from juhe.config import Settings


class _Health:
    def load(self):
        return {}

    def merge(self, data):
        return None


class SourcePageCategoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_category_combo_and_table_column(self) -> None:
        from juhe.ui.pages import SourcesPage

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "jy_sources.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump([], fh)
            with patch("juhe.config.SOURCES_FILE", path), \
                    patch("juhe.sites.spec.spec_sources", return_value=[]), \
                    patch("juhe.ui.pages.SourceHealthStore", return_value=_Health()), \
                    patch.object(SourcesPage, "_check_health", lambda self: None):
                page = SourcesPage(Settings())
                self.assertEqual(page.table.columnCount(), 7)
                self.assertEqual(page.category.count(), 2)
                page.url.setText("https://new.test")
                page.name.setText("新源")
                page.category.setCurrentIndex(1)
                page._add()
                row = next(i for i in range(page.table.rowCount())
                           if page.table.item(i, 1).text() == "新源")
                self.assertEqual(page.table.item(row, 4).text(), "其他")
                saved = [x for x in page.settings.load_sources() if x.name == "新源"][0]
                self.assertEqual(saved.category, "other")


if __name__ == "__main__":
    unittest.main()
