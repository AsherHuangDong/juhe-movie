"""分类聚合回归：drama/other 各取各的源，同名作品不跨类合卡。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.catalog import CatalogService, _WorkStream
from juhe.config import Settings
from juhe.domain import CatalogItem, CatalogPage, Section, Source


def _item(title: str, url: str, sid: str, name: str) -> CatalogItem:
    return CatalogItem(title=title, url=url, source_id=sid, source_name=name)


class _Adapter:
    def __init__(self, items) -> None:
        self.items = items

    def discover(self, sort="updated", page=1) -> CatalogPage:
        chunk = self.items[(page - 1) * 24:page * 24]
        return CatalogPage(sections=[Section("x", chunk)], pages=1, page=page)

    def search(self, keyword: str, page=1) -> CatalogPage:
        return self.discover("updated", page)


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


class CategoryStreamTest(unittest.TestCase):
    def test_each_category_only_uses_its_own_sources(self) -> None:
        drama = Source("d", "短剧源", "https://d.test", category="drama")
        other = Source("o", "其他源", "https://o.test", category="other")
        service = _Service([
            (drama, _Adapter([_item("短剧作品", "d1", "d", "短剧源")])),
            (other, _Adapter([_item("其他作品", "o1", "o", "其他源")])),
        ])
        drama_feed = _WorkStream(service, "discover", "updated", category="drama").get_page(1)
        other_feed = _WorkStream(service, "discover", "updated", category="other").get_page(1)
        self.assertEqual([x.title for x in drama_feed.sections[0].items], ["短剧作品"])
        self.assertEqual([x.title for x in other_feed.sections[0].items], ["其他作品"])

    def test_same_title_in_two_categories_stays_separate(self) -> None:
        drama = Source("d", "短剧源", "https://d.test", category="drama")
        other = Source("o", "其他源", "https://o.test", category="other")
        service = _Service([
            (drama, _Adapter([_item("同名作品", "d1", "d", "短剧源")])),
            (other, _Adapter([_item("同名作品", "o1", "o", "其他源")])),
        ])
        d = _WorkStream(service, "discover", "updated", category="drama").get_page(1)
        o = _WorkStream(service, "discover", "updated", category="other").get_page(1)
        self.assertEqual(len(d.sections[0].items), 1)
        self.assertEqual(len(o.sections[0].items), 1)
        self.assertEqual(d.sections[0].items[0].source_id, "d")
        self.assertEqual(o.sections[0].items[0].source_id, "o")

    def test_category_none_keeps_all_sources_for_compat(self) -> None:
        drama = Source("d", "短剧源", "https://d.test", category="drama")
        other = Source("o", "其他源", "https://o.test", category="other")
        service = _Service([
            (drama, _Adapter([_item("甲", "d1", "d", "短剧源")])),
            (other, _Adapter([_item("乙", "o1", "o", "其他源")])),
        ])
        feed = _WorkStream(service, "discover", "updated").get_page(1)
        self.assertEqual({x.title for x in feed.sections[0].items}, {"甲", "乙"})

    def test_catalog_stream_cache_key_includes_category(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "jy_sources.json")
            import json

            with open(path, "w", encoding="utf-8") as fh:
                json.dump([
                    {"id": "d", "name": "短剧源", "base": "https://d.test",
                     "kind": "generic", "category": "drama"},
                    {"id": "o", "name": "其他源", "base": "https://o.test",
                     "kind": "generic", "category": "other"},
                ], fh)
            with patch("juhe.config.SOURCES_FILE", path), \
                    patch("juhe.sites.spec.spec_sources", return_value=[]), \
                    patch("juhe.catalog.adapter_for", side_effect=lambda src: _Adapter([
                        _item(src.name, f"{src.id}1", src.id, src.name)
                    ])):
                service = CatalogService(Settings())
                service.discover_works(category="drama")
                service.discover_works(category="other")
        keys = list(service._streams.keys())
        self.assertEqual({key[3] for key in keys}, {"drama", "other"})


if __name__ == "__main__":
    unittest.main()
