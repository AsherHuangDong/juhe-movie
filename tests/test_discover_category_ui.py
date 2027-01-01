"""发现页分类 chip：默认短剧、切类重置页码、搜索状态与无源占位。"""

from __future__ import annotations

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from juhe.domain import CatalogItem, CatalogPage, Section, Source


class _FakeCatalog:
    def __init__(self, sources_by_category, searchable=None) -> None:
        self.sources_by_category = sources_by_category
        self.searchable = searchable or {}
        self.calls = []

    def category_sources(self, category):
        if category == "all":
            rows = []
            for group in self.sources_by_category.values():
                for src in group:
                    if src not in rows:
                        rows.append(src)
            return rows
        return self.sources_by_category.get(category, [])

    def category_searchable(self, category):
        return self.searchable.get(category, True)

    def discover_works(self, sort="updated", page=1, exclude=None, category=None):
        self.calls.append(("discover", category, page))
        return CatalogPage(sections=[], pages=2, page=page, aggregated=True)

    def search_works(self, keyword, page=1, exclude=None, category=None):
        self.calls.append(("search", category, page, keyword))
        return CatalogPage(sections=[], pages=1, page=page, aggregated=True)

    def invalidate_works(self):
        return None


def _page(catalog):
    from juhe.ui.pages import DiscoverPage

    history = SimpleNamespace(recent=lambda n: [])
    return DiscoverPage(catalog, history=history)


class DiscoverCategoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_default_is_all_and_switch_resets_page(self) -> None:
        catalog = _FakeCatalog({
            "drama": [Source("d", "短剧", "https://d.test", category="drama")],
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"all": True, "drama": True, "other": True})
        page = _page(catalog)
        with patch("juhe.ui.pages.run_async", side_effect=lambda work, ok, bad: ok(work())):
            page.reload(1)
            self.assertEqual(page.category, "all")
            page.page, page.pages = 2, 5
            page._on_category(page.cat_group.buttons()[2])
        self.assertEqual(page.category, "other")
        self.assertEqual(page.page, 1)
        self.assertEqual(page.pages, 2)

    def test_all_category_uses_all_sources_and_is_searchable(self) -> None:
        catalog = _FakeCatalog({
            "all": [Source("d", "短剧", "https://d.test", category="drama"),
                    Source("o", "其他", "https://o.test", category="other")],
            "drama": [Source("d", "短剧", "https://d.test", category="drama")],
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"all": True, "drama": True, "other": True})
        page = _page(catalog)
        with patch("juhe.ui.pages.run_async", side_effect=lambda work, ok, bad: ok(work())):
            page.reload(1)
            page._on_category(page.cat_group.buttons()[0])
            page._on_search_changed("老师")
        self.assertEqual(page.category, "all")
        self.assertEqual(catalog.calls[-1], ("search", "all", 1, "老师"))
        self.assertIn("全部搜索", page.page_label.text())
        self.assertIn("全部片源", page.search.placeholderText())

    def test_search_is_disabled_for_non_searchable_category(self) -> None:
        catalog = _FakeCatalog({
            "drama": [Source("d", "短剧", "https://d.test", category="drama")],
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"drama": True, "other": False})
        page = _page(catalog)
        with patch("juhe.ui.pages.run_async", side_effect=lambda work, ok, bad: ok(work())):
            page.reload(1)
            page._on_category(page.cat_group.buttons()[2])
        self.assertFalse(page.search.isEnabled())
        self.assertIn("暂不支持", page.search.placeholderText())
        self.assertEqual(catalog.calls[-1][1], "other")
        self.assertEqual(page.stack.currentWidget(), page.scroll)

    def test_keyword_on_non_searchable_category_shows_placeholder(self) -> None:
        catalog = _FakeCatalog({
            "drama": [Source("d", "短剧", "https://d.test", category="drama")],
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"drama": True, "other": False})
        page = _page(catalog)
        with patch("juhe.ui.pages.run_async", side_effect=lambda work, ok, bad: ok(work())):
            page.reload(1)
            page._on_category(page.cat_group.buttons()[2])
            page.keyword = "词"
            page.reload(1, "词")
        self.assertIn("暂不支持", page.placeholder.text())
        self.assertEqual(catalog.calls[-1][1], "other")

    def test_keyword_is_kept_per_category(self) -> None:
        catalog = _FakeCatalog({
            "drama": [Source("d", "短剧", "https://d.test", category="drama")],
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"drama": True, "other": True})
        page = _page(catalog)
        with patch("juhe.ui.pages.run_async", side_effect=lambda work, ok, bad: ok(work())):
            page.reload(1)
            page.keyword = "词"
            page._keywords_by_category["drama"] = "词"
            page._on_category(page.cat_group.buttons()[2])
            page._on_category(page.cat_group.buttons()[1])
        self.assertEqual(page.keyword, "词")
        self.assertEqual(page.search.text(), "词")

    def test_search_is_scoped_to_current_category(self) -> None:
        catalog = _FakeCatalog({
            "drama": [Source("d", "短剧", "https://d.test", category="drama")],
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"drama": True, "other": True})
        page = _page(catalog)
        with patch("juhe.ui.pages.run_async", side_effect=lambda work, ok, bad: ok(work())):
            page.reload(1)
            page._on_category(page.cat_group.buttons()[1])
            page._on_search_changed("老师")
        self.assertEqual(catalog.calls[-1], ("search", "drama", 1, "老师"))
        self.assertIn("短剧搜索 · 第 1", page.page_label.text())

    def test_same_keyword_can_be_searched_again_after_category_switch(self) -> None:
        catalog = _FakeCatalog({
            "drama": [Source("d", "短剧", "https://d.test", category="drama")],
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"all": True, "drama": True, "other": True})
        page = _page(catalog)
        with patch("juhe.ui.pages.run_async", side_effect=lambda work, ok, bad: ok(work())):
            page.reload(1)
            page.search.setText("abp532")
            page.search._emit_now()
            page.cat_group.buttons()[1].click()
            page.search.setText("abp532")
            page.search._emit_now()
        self.assertEqual(catalog.calls[-1], ("search", "drama", 1, "abp532"))
        self.assertEqual(page.keyword, "abp532")

    def test_no_source_category_shows_placeholder_without_request(self) -> None:
        catalog = _FakeCatalog({
            "drama": [Source("d", "短剧", "https://d.test", category="drama")],
            "other": [],
        })
        page = _page(catalog)
        with patch("juhe.ui.pages.run_async", side_effect=lambda work, ok, bad: ok(work())):
            page.reload(1)
            before = len(catalog.calls)
            page._on_category(page.cat_group.buttons()[2])
        self.assertEqual(len(catalog.calls), before)
        self.assertIn("还没有片源", page.placeholder.text())
        self.assertFalse(page.search.isEnabled())

    def test_same_source_different_versions_render_two_cards(self) -> None:
        catalog = _FakeCatalog({
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"other": True})
        page = _page(catalog)
        items = [
            CatalogItem(title="同一部剧", url="https://o.test/a", sub="单集 · 2:12:18",
                        source_id="o", source_name="其他"),
            CatalogItem(title="同一部剧", url="https://o.test/a-uncensored",
                        sub="無修正 · 单集 · 2:13:46",
                        source_id="o", source_name="其他"),
        ]
        feed = CatalogPage(sections=[Section("全部作品", items)],
                           source_total=1, source_ok=1, note="本页 2 部")
        page._render(feed)
        from juhe.ui.widgets import PosterCard

        cards = page._work_flow.findChildren(PosterCard)
        self.assertEqual(2, len(cards))
        self.assertEqual({item.url for item in items}, {card.item.url for card in cards})


if __name__ == "__main__":
    unittest.main()
