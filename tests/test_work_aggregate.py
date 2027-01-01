"""作品级聚合回归：同一部剧跨源只出一张卡，分页不重复。"""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.catalog import _WorkStream
from juhe.domain import CatalogItem, CatalogPage, Section, Source


def _item(title: str, url: str, sid: str, name: str, count: int = 1) -> CatalogItem:
    return CatalogItem(title=title, url=url, source_id=sid, source_name=name,
                       sub=f"全{count}集", extra={"episode_count": str(count)})


class _Adapter:
    def __init__(self, source: Source, items, pages: int = 1, fail: bool = False) -> None:
        self.source = source
        self.items = items
        self.pages = pages
        self.fail = fail

    def _page(self, page: int) -> CatalogPage:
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


if __name__ == "__main__":
    unittest.main()
