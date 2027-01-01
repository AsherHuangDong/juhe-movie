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
        self.pages_by_category = {}
        self.calls = []
        self.rev = "1"
        self.role = {}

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

    def discover_works(self, sort="updated", page=1, exclude=None, category=None,
                       feed_source=None, cancel=None):
        self.calls.append(("discover", category, page, feed_source))
        pages = int(self.pages_by_category.get(category, 2) or 2)
        return CatalogPage(sections=[], pages=pages, page=page, aggregated=True)

    def search_works(self, keyword, page=1, exclude=None, category=None,
                     cancel=None):
        self.calls.append(("search", category, page, keyword))
        return CatalogPage(sections=[], pages=1, page=page, aggregated=True)

    def source_asset_role(self, source_id):
        return self.role.get(source_id, "feature")

    def revision(self):
        return self.rev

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

    def test_pager_keeps_target_page_text_while_loading(self) -> None:
        catalog = _FakeCatalog({
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"other": True})
        page = _page(catalog)
        page.category = "other"
        page.pages = 5
        pending = []
        with patch("juhe.ui.pages.run_async",
                   side_effect=lambda work, ok, bad: pending.append((work, ok, bad))):
            page.reload(2, force=True)
        self.assertEqual("其他 · 第 2 / 5 页", page.page_label.text())
        self.assertNotIn("加载", page.page_label.text())
        self.assertFalse(page.btn_prev.isEnabled())
        self.assertFalse(page.btn_next.isEnabled())
        self.assertEqual(1, len(pending))

    def test_pager_has_first_last_and_custom_jump(self) -> None:
        catalog = _FakeCatalog({
            "all": [Source("a", "全部", "https://a.test", category="drama")],
        }, searchable={"all": True})
        catalog.pages_by_category = {"all": 5}
        page = _page(catalog)
        page.category = "all"
        page.pages = 5
        page.page = 3
        page._set_pager_enabled(True)
        with patch("juhe.ui.pages.run_async",
                   side_effect=lambda work, ok, bad: ok(work())), \
                patch.object(page, "reload") as reload:
            page.btn_first.click()
            reload.assert_called_once_with(1)
            reload.reset_mock()
            page.btn_last.click()
            reload.assert_called_once_with(5)
            reload.reset_mock()
            page.page = 3
            page._set_pager_enabled(True)
            page.page_jump.setValue(4)
            page.btn_jump.click()
            reload.assert_called_once_with(4)

    def test_jump_spinbox_only_reacts_to_enter_not_focus_out(self) -> None:
        """点「下一页」时焦点离开页码框，不能拿旧页码把刚翻过去的页跳回来。"""
        catalog = _FakeCatalog({
            "all": [Source("a", "全部", "https://a.test", category="drama")],
        }, searchable={"all": True})
        page = _page(catalog)
        page.category = "all"
        page.pages = 5
        page.page = 3
        page._set_pager_enabled(True)
        page.page_jump.setValue(1)
        with patch.object(page, "reload") as reload:
            page.page_jump.editingFinished.emit()
            reload.assert_not_called()
            page.page_jump.lineEdit().returnPressed.emit()
            reload.assert_called_once_with(1)

    def test_pager_spinbox_value_follows_clicked_page(self) -> None:
        catalog = _FakeCatalog({
            "all": [Source("a", "全部", "https://a.test", category="drama")],
        }, searchable={"all": True})
        page = _page(catalog)
        page.category = "all"
        page.pages = 5
        page.page = 1
        page._set_pager_enabled(True)
        pending = []
        with patch("juhe.ui.pages.run_async",
                   side_effect=lambda work, ok, bad: pending.append((work, ok, bad))):
            page.btn_next.click()
        self.assertEqual(2, page.page)
        self.assertEqual(2, page.page_jump.value())

    def test_category_switch_keeps_known_total_pages(self) -> None:
        catalog = _FakeCatalog({
            "all": [Source("a", "全部", "https://a.test", category="drama")],
            "drama": [Source("d", "短剧", "https://d.test", category="drama")],
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"all": True, "drama": True, "other": True})
        page = _page(catalog)
        page.category = "all"
        page.pages = 12
        page._pages_by_category["all"] = 12
        page._pages_by_category["other"] = 7
        with patch("juhe.ui.pages.run_async",
                   side_effect=lambda work, ok, bad: None):
            page._on_category(page.cat_group.buttons()[2])
        self.assertEqual("other", page.category)
        self.assertEqual(1, page.page)
        self.assertEqual(7, page.pages)
        self.assertIn("其他 · 第 1 / 7 页", page.page_label.text())
        self.assertFalse(page.btn_last.isEnabled())

    def test_prime_category_pages_fills_all_tabs(self) -> None:
        catalog = _FakeCatalog({
            "all": [Source("a", "全部", "https://a.test", category="drama")],
            "drama": [Source("d", "短剧", "https://d.test", category="drama")],
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"all": True, "drama": True, "other": True})
        catalog.pages_by_category = {"all": 3, "drama": 5, "other": 9}
        page = _page(catalog)
        page.category = "all"
        page.pages = 3
        page._sources_rev = "1"
        with patch("juhe.ui.pages.run_async",
                   side_effect=lambda work, ok, bad: ok(work())):
            page._prime_category_pages()
        self.assertEqual({"all": 3, "drama": 5, "other": 9}, page._pages_by_category)
        self.assertIn("全部 · 第 1 / 3 页", page.page_label.text())

    def test_page_count_is_shown_at_top_not_in_pager(self) -> None:
        catalog = _FakeCatalog({
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"other": True})
        page = _page(catalog)
        page.category = "other"
        item = CatalogItem(title="剧", url="https://o.test/a", source_id="o",
                           source_name="其他")
        feed = CatalogPage(sections=[Section("全部作品", [item])],
                           pages=5, page=2, aggregated=True)
        page._render(feed)
        self.assertEqual("本页 1 部", page.page_count_label.text())
        self.assertNotIn("本页", page.page_label.text())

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

    def test_last_preview_source_drives_other_home_feed(self) -> None:
        missav = Source("m", "旧片源", "https://m.test", category="other")
        jav = Source("j", "新片源", "https://j.test", category="other")
        catalog = _FakeCatalog({"other": [missav, jav]}, searchable={"other": True})
        catalog.role = {"j": "preview"}
        page = _page(catalog)
        with patch("juhe.ui.pages.run_async", side_effect=lambda work, ok, bad: ok(work())):
            page.reload(1)
            page._on_category(page.cat_group.buttons()[2])
        self.assertEqual(("discover", "other", 1, "j"), catalog.calls[-1])

    def test_last_page_is_normal_page_with_previous_enabled(self) -> None:
        catalog = _FakeCatalog({
            "drama": [Source("d", "短剧", "https://d.test", category="drama")],
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"all": True})
        catalog.pages_by_category = {"all": 418}
        page = _page(catalog)
        with patch("juhe.ui.pages.run_async", side_effect=lambda work, ok, bad: ok(work())):
            page.reload(1)
            page.btn_last.click()
        self.assertEqual(("discover", "all", 418, None), catalog.calls[-1])
        self.assertEqual("全部 · 第 418 / 418 页", page.page_label.text())
        self.assertNotIn("末页", page.page_label.text())
        self.assertTrue(page.btn_prev.isEnabled())
        self.assertFalse(page.btn_next.isEnabled())
        self.assertFalse(page.btn_last.isEnabled())
        self.assertTrue(page.btn_jump.isEnabled())

    def test_last_page_loading_uses_normal_copy(self) -> None:
        catalog = _FakeCatalog({
            "all": [Source("a", "全部", "https://a.test", category="drama")],
        }, searchable={"all": True})
        catalog.pages_by_category = {"all": 5}
        page = _page(catalog)
        page.category = "all"
        page.pages = 5
        page.page = 1
        page._set_pager_enabled(True)
        pending = []
        with patch("juhe.ui.pages.run_async",
                   side_effect=lambda work, ok, bad: pending.append((work, ok, bad))):
            page.btn_last.click()
        self.assertEqual("正在加载…", page.placeholder.text())
        self.assertEqual("全部 · 第 5 / 5 页", page.page_label.text())
        work, ok, _bad = pending[0]
        ok(work())
        self.assertTrue(page.btn_prev.isEnabled())
        self.assertFalse(page.btn_next.isEnabled())

    def test_last_page_failure_re_enables_previous(self) -> None:
        catalog = _FakeCatalog({
            "drama": [Source("d", "短剧", "https://d.test", category="drama")],
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"all": True})
        catalog.pages_by_category = {"all": 418}
        page = _page(catalog)
        with patch("juhe.ui.pages.run_async", side_effect=lambda work, ok, bad: ok(work())):
            page.reload(1)
        with patch("juhe.ui.pages.run_async",
                   side_effect=lambda work, ok, bad: bad("超时")):
            page.btn_last.click()
        self.assertFalse(page._loading)
        self.assertTrue(page.btn_first.isEnabled())
        self.assertTrue(page.btn_prev.isEnabled())
        self.assertFalse(page.btn_next.isEnabled())

    def test_external_source_revision_clears_discover_cache(self) -> None:
        catalog = _FakeCatalog({
            "other": [Source("o", "其他", "https://o.test", category="other")],
        }, searchable={"other": True})
        page = _page(catalog)
        with patch("juhe.ui.pages.run_async", side_effect=lambda work, ok, bad: ok(work())):
            page.reload(1)
            page._on_category(page.cat_group.buttons()[2])
            before = len(catalog.calls)
            page.reload(1)  # 命中缓存，不发请求
            self.assertEqual(before, len(catalog.calls))
            catalog.rev = "2"
            page.reload(1)
        self.assertEqual(before + 1, len(catalog.calls))


if __name__ == "__main__":
    unittest.main()
