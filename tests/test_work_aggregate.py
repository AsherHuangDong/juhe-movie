"""作品级聚合回归：同一部剧跨源只出一张卡，分页不重复。"""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.catalog import _WorkStream
from juhe.content import product_code, product_code_aliases
from juhe.domain import CatalogItem, CatalogPage, Section, Source
from juhe.ui.player import PlayerPage


def _item(title: str, url: str, sid: str, name: str, count: int = 1,
          role: str = "feature", code: str = "", duration: str = "",
          cover: str = "") -> CatalogItem:
    return CatalogItem(title=title, url=url, source_id=sid, source_name=name,
                       cover=cover,
                       sub=f"全{count}集", extra={"episode_count": str(count),
                                                  "work_duration": duration},
                       asset_role=role, product_code=code)


class _Adapter:
    def __init__(self, source: Source, items, pages: int = 1, fail: bool = False,
                 asset_role: str = "feature") -> None:
        self.source = source
        self.items = items
        self.pages = pages
        self.fail = fail
        self.asset_role = asset_role
        self.calls = []

    def _page(self, page: int) -> CatalogPage:
        self.calls.append(page)
        if self.fail:
            raise RuntimeError("boom")
        chunk = self.items[(page - 1) * 24: page * 24]
        return CatalogPage(sections=[Section("x", chunk)], pages=self.pages, page=page)

    def discover(self, sort="updated", page=1) -> CatalogPage:
        return self._page(page)

    def search(self, keyword: str, page=1) -> CatalogPage:
        return self._page(page)


class _Service:
    def __init__(self, rows) -> None:
        self.sources = [r[0] for r in rows]
        self.adapters = {r[0].id: r[1] for r in rows}

    def active(self):
        return self.sources

    def _adapter(self, source_id: str):
        return self.adapters[source_id]

    def match_title(self, title: str) -> int:
        return 0


class WorkAggregateTest(unittest.TestCase):
    def test_same_title_across_sources_is_one_card(self) -> None:
        s1 = Source("a", "甲源", "https://a.test")
        s2 = Source("b", "乙源", "https://b.test")
        a = _Adapter(s1, [_item("同一部剧", "a1", "a", "甲源", 12),
                          _item("另一部", "a2", "a", "甲源", 3)])
        b = _Adapter(s2, [_item("同一部剧", "b1", "b", "乙源", 20),
                          _item("第三部", "b2", "b", "乙源", 1)])
        feed = _WorkStream(_Service([(s1, a), (s2, b)]), "discover", "updated").get_page(1)
        items = feed.sections[0].items
        self.assertEqual([x.title for x in items].count("同一部剧"), 1)
        same = next(x for x in items if x.title == "同一部剧")
        self.assertEqual(same.source_count, 2)
        self.assertEqual(same.source_id, "b")       # 集数更多的源做默认
        self.assertEqual(len(items), 3)

    def test_same_source_different_versions_are_two_cards(self) -> None:
        s1 = Source("a", "甲源", "https://a.test")
        a = _Adapter(s1, [
            _item("同一部剧", "a-censored", "a", "甲源", 1),
            _item("同一部剧", "a-uncensored", "a", "甲源", 1),
        ])
        feed = _WorkStream(_Service([(s1, a)]), "search", "同一部剧").get_page(1)
        items = feed.sections[0].items
        self.assertEqual(2, len(items))
        self.assertEqual({"a-censored", "a-uncensored"}, {x.url for x in items})
        self.assertTrue(all(x.source_count == 1 for x in items))

    def test_same_source_same_url_duplicate_is_skipped_and_page_still_fills(self) -> None:
        s1 = Source("a", "甲源", "https://a.test")
        rows = [_item(f"作品{i}", f"u{i}", "a", "甲源") for i in range(24)]
        # 站点推荐流把同一个详情页用另一个标题又推了一次。
        rows.insert(1, _item("作品0 别名", "u0", "a", "甲源"))
        rows += [_item(f"作品{i}", f"u{i}", "a", "甲源") for i in range(24, 30)]
        a = _Adapter(s1, rows, pages=2)
        stream = _WorkStream(_Service([(s1, a)]), "discover", "updated")
        p1 = stream.get_page(1)
        items = p1.sections[0].items
        self.assertEqual(24, len(items))
        self.assertEqual(24, len({x.url for x in items}))
        self.assertEqual(1, sum(1 for x in items if x.url == "u0"))
        self.assertIn("u23", {x.url for x in items})
        self.assertNotIn("u23", {x.url for x in stream.get_page(2).sections[0].items})

    def test_stream_pages_do_not_repeat_works(self) -> None:
        s1 = Source("a", "甲源", "https://a.test")
        s2 = Source("b", "乙源", "https://b.test")
        a_items = [_item(f"剧{i}", f"a{i}", "a", "甲源") for i in range(30)]
        b_items = [_item(f"剧{i}", f"b{i}", "b", "乙源") for i in range(30)]
        stream = _WorkStream(_Service([
            (s1, _Adapter(s1, a_items, pages=2)),
            (s2, _Adapter(s2, b_items, pages=2)),
        ]), "discover", "updated")
        p1 = stream.get_page(1)
        p2 = stream.get_page(2)
        t1 = [x.title for x in p1.sections[0].items]
        t2 = [x.title for x in p2.sections[0].items]
        self.assertEqual(len(t1), 24)
        self.assertEqual(len(t2), 6)
        self.assertFalse(set(t1) & set(t2))
        self.assertEqual(len(set(t1 + t2)), 30)

    def test_failed_source_is_reported_without_blocking_others(self) -> None:
        s1 = Source("a", "甲源", "https://a.test")
        s2 = Source("b", "乙源", "https://b.test")
        a = _Adapter(s1, [_item("可看剧", "a1", "a", "甲源")])
        b = _Adapter(s2, [], fail=True)
        feed = _WorkStream(_Service([(s1, a), (s2, b)]), "discover", "updated").get_page(1)
        self.assertEqual(feed.sections[0].items[0].title, "可看剧")
        self.assertEqual(feed.source_total, 2)
        self.assertEqual(feed.source_ok, 1)
        self.assertEqual(len(feed.errors), 1)
        self.assertIn("boom", feed.errors[0][1])

    def test_preview_attaches_to_matching_feature_instead_of_second_card(self) -> None:
        s1 = Source("missav", "正片源", "https://m.test")
        s2 = Source("javtrailers-com", "预告源", "https://j.test")
        a = _Adapter(s1, [_item("SNOS-377 正片", "https://m.test/m1", "missav", "正片源", 1)])
        b = _Adapter(s2, [_item("SNOS-377 Trailer", "https://j.test/j1",
                               "javtrailers-com", "预告源", 0, "preview", "SNOS-377", "2:40:00")],
                     asset_role="preview")
        feed = _WorkStream(_Service([(s1, a), (s2, b)]), "search", "SNOS-377").get_page(1)
        items = feed.sections[0].items
        self.assertEqual(1, len(items))
        self.assertEqual("SNOS-377 正片", items[0].title)
        self.assertEqual(1, len(items[0].previews))
        self.assertEqual("https://j.test/j1", items[0].previews[0].url)
        self.assertFalse(items[0].preview_only)

    def test_preview_only_card_when_no_feature(self) -> None:
        s2 = Source("javtrailers-com", "预告源", "https://j.test")
        b = _Adapter(s2, [_item("SIVR-490 Trailer", "j1", "javtrailers-com", "预告源",
                               0, "preview", "SIVR-490", "1:26:00")],
                     asset_role="preview")
        feed = _WorkStream(_Service([(s2, b)]), "search", "SIVR-490").get_page(1)
        items = feed.sections[0].items
        self.assertEqual(1, len(items))
        self.assertTrue(items[0].preview_only)
        self.assertEqual("仅预告 · 正片 1:26:00", items[0].sub)
        self.assertEqual(1, len(items[0].previews))

    def test_preview_cover_is_vertical_and_does_not_count_as_source(self) -> None:
        s1 = Source("missav", "正片源", "https://m.test")
        s2 = Source("javtrailers-com", "预告源", "https://j.test")
        a = _Adapter(s1, [_item("SNOS-377 正片", "https://m.test/m1", "missav",
                               "正片源", 1, cover="https://m.test/cover-t.jpg")])
        b = _Adapter(s2, [_item("SNOS-377 Trailer", "https://j.test/j1",
                               "javtrailers-com", "预告源", 0, "preview", "SNOS-377",
                               "2:40:00", cover="https://j.test/snos00377ps.w360.webp")],
                     asset_role="preview")
        feed = _WorkStream(_Service([(s1, a), (s2, b)]), "search", "SNOS-377").get_page(1)
        card = feed.sections[0].items[0]
        self.assertEqual(1, len(feed.sections[0].items))
        self.assertEqual("https://j.test/snos00377ps.w360.webp", card.cover)
        self.assertEqual("javtrailers-com", card.cover_source_id)
        self.assertEqual(["missav"], [v.source_id for v in card.variants])

    def test_preview_attaches_on_later_aggregate_page(self) -> None:
        s1 = Source("missav", "正片源", "https://m.test")
        s2 = Source("javtrailers-com", "预告源", "https://j.test")
        rows = [_item(f"作品{i}", f"https://m.test/m{i}", "missav", "正片源", 1,
                      code=f"TEST-{i}", cover=f"https://m.test/m{i}.jpg")
                for i in range(1, 26)]
        a = _Adapter(s1, rows, pages=2)
        b = _Adapter(s2, [_item("TEST-25 Trailer", "https://j.test/j25",
                               "javtrailers-com", "预告源", 0, "preview", "TEST-25",
                               "2:00:00", cover="https://j.test/j25ps.webp")],
                     asset_role="preview")
        stream = _WorkStream(_Service([(s1, a), (s2, b)]), "search", "TEST-25")
        p1 = stream.get_page(1)
        p2 = stream.get_page(2)
        self.assertEqual(24, len(p1.sections[0].items))
        card = p2.sections[0].items[0]
        self.assertEqual(1, len(card.previews))
        self.assertEqual("https://j.test/j25ps.webp", card.cover)
        self.assertEqual("javtrailers-com", card.cover_source_id)

    def test_series_preview_is_not_used_as_another_search_result(self) -> None:
        s1 = Source("missav", "正片源", "https://m.test")
        s2 = Source("javtrailers-com", "预告源", "https://j.test")
        a = _Adapter(s1, [_item("SNOS-377 正片", "m1", "missav", "正片源", 1)])
        b = _Adapter(s2, [
            _item("SNOS-377 Trailer", "j1", "javtrailers-com", "预告源", 0,
                  "preview", "SNOS-377", "2:40:00"),
            _item("SNOS-443 Other", "j2", "javtrailers-com", "预告源", 0,
                  "preview", "SNOS-443", "2:00:00"),
        ], asset_role="preview")
        feed = _WorkStream(_Service([(s1, a), (s2, b)]), "search", "SNOS-377").get_page(1)
        self.assertEqual(1, len(feed.sections[0].items))
        self.assertEqual("SNOS-377 正片", feed.sections[0].items[0].title)

    def test_preview_feed_shows_last_source_cards_and_real_pages(self) -> None:
        s2 = Source("javtrailers-com", "预告源", "https://j.test",
                    category="other")
        rows = [_item(f"TEST-{i} Trailer", f"j{i}", "javtrailers-com", "预告源",
                      0, "preview", f"TEST-{i}", "2:00:00",
                      cover=f"https://j.test/j{i}.webp") for i in range(1, 51)]
        b = _Adapter(s2, rows, pages=3, asset_role="preview")
        stream = _WorkStream(_Service([(s2, b)]), "discover", "updated",
                             category="other", feed_source="javtrailers-com")
        p1 = stream.get_page(1)
        p2 = stream.get_page(2)
        self.assertEqual(24, len(p1.sections[0].items))
        self.assertEqual(24, len(p2.sections[0].items))
        self.assertEqual(3, p1.pages)
        self.assertTrue(all(x.preview_only for x in p1.sections[0].items))
        self.assertEqual("javtrailers-com", p1.sections[0].items[0].cover_source_id)
        self.assertFalse(
            {x.url for x in p1.sections[0].items} & {x.url for x in p2.sections[0].items})
        self.assertIn("预告源 首页", p1.note)

    def test_deep_page_jumps_without_scanning_every_page(self) -> None:
        s1 = Source("a", "甲源", "https://a.test")
        s2 = Source("b", "乙源", "https://b.test")
        a = _Adapter(s1, [_item(f"甲{i}", f"a{i}", "a", "甲源") for i in range(240)],
                     pages=10)
        b = _Adapter(s2, [_item(f"乙{i}", f"b{i}", "b", "乙源") for i in range(120)],
                     pages=5)
        stream = _WorkStream(_Service([(s1, a), (s2, b)]), "discover", "updated")
        stream.pages.update({"a": 10, "b": 5})
        stream._known_pages.update({"a", "b"})
        stream.first_page_size.update({"a": 24, "b": 24})
        feed = stream.get_page(100)
        # 第 100 页按比例直达各源深页，不把第 1~99 页顺序扫一遍。
        self.assertEqual([10], a.calls)
        self.assertEqual([5], b.calls)
        self.assertEqual(100, feed.page)
        self.assertEqual(100, feed.pages)
        self.assertFalse(feed.tail)
        self.assertEqual(24, len(feed.sections[0].items))

    def test_last_page_has_previous_page_and_normal_note(self) -> None:
        s1 = Source("a", "甲源", "https://a.test")
        a = _Adapter(s1, [_item(f"甲{i}", f"a{i}", "a", "甲源") for i in range(120)],
                     pages=5)
        stream = _WorkStream(_Service([(s1, a)]), "discover", "updated")
        stream.pages.update({"a": 5})
        stream._known_pages.update({"a"})
        stream.first_page_size.update({"a": 24})
        feed = stream.get_page(5)
        self.assertEqual(5, a.calls[0])
        self.assertNotIn(1, a.calls)
        self.assertEqual(24, len(feed.sections[0].items))
        self.assertEqual(5, feed.page)
        self.assertIn("本页", feed.note)
        self.assertNotIn("末页", feed.note)

    def test_cancelled_page_raises_before_scan(self) -> None:
        import threading

        from juhe.catalog import CatalogCancelled

        s1 = Source("a", "甲源", "https://a.test")
        a = _Adapter(s1, [_item("甲", "a1", "a", "甲源")])
        stream = _WorkStream(_Service([(s1, a)]), "discover", "updated")
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(CatalogCancelled):
            stream.get_page(2, cancel=cancel)

    def test_product_code_aliases_cover_leading_digit(self) -> None:
        self.assertEqual("DLDSS-670", product_code("DLDSS-670 Company Trip"))
        self.assertEqual("DLDSS-670", product_code('"1DLDSS-670" Company Trip'))
        self.assertIn("DLDSS-670", product_code_aliases("1DLDSS-670 Company Trip"))
        self.assertEqual([], product_code_aliases("没有番号的普通剧名"))

    def test_episode_cache_key_separates_preview_and_feature(self) -> None:
        from juhe.domain import Episode, Season, TitleDetail

        class Stub:
            detail = TitleDetail(title="SNOS-377", url="https://m/snos-377",
                                 seasons=[Season("正片", [Episode(1, "第1集", "https://m/1")])])
            source_id = "missav"
            line = 0
            _preview_mode = False

        feature = PlayerPage._episode_cache_key(Stub(), 0)
        Stub._preview_mode = True
        preview = PlayerPage._episode_cache_key(Stub(), 0)
        self.assertNotEqual(feature, preview)
        self.assertTrue(preview.endswith("|preview"))


if __name__ == "__main__":
    unittest.main()
