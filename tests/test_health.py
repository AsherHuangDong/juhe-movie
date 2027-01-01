"""片源契约与体检的离线回归。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.domain import (CatalogItem, CatalogPage, PreviewAsset, Section, Source,
                         TitleDetail)  # noqa: E402
from juhe.health import SourceHealthStore, health_text, health_tip, probe_source  # noqa: E402


class _PreviewAdapter:
    asset_role = "preview"
    supports_discover = True
    supports_search = True

    def __init__(self, source: Source) -> None:
        self.source = source
        self.items = [
            CatalogItem(title="VR-001 Trailer", url="https://j.test/vr1",
                        source_id=source.id, source_name=source.name,
                        asset_role="preview", product_code="VR-001",
                        cover="https://j.test/vr1.webp"),
            CatalogItem(title="SNOS-377 Trailer", url="https://j.test/snos377",
                        source_id=source.id, source_name=source.name,
                        asset_role="preview", product_code="SNOS-377",
                        cover="https://j.test/snos377.webp"),
        ]

    def contract(self):
        return {"discover": True, "search": True, "detail": True, "resolve": True}

    def discover(self, sort="updated", page=1):
        return CatalogPage(sections=[Section("预告", self.items)], pages=1, page=1)

    def search(self, keyword, page=1):
        return CatalogPage(sections=[Section("搜索", self.items[:1])], pages=1, page=1)

    def probe_keyword(self, title):
        return "SNOS-377"

    def fetch_cover(self, url):
        return b"\x89PNG\r\n\x1a\n" + b"0" * 20

    def detail(self, url):
        if url.endswith("vr1"):
            raise RuntimeError("javtrailers 详情页没有公开 free preview 列表")
        return TitleDetail(title="SNOS-377", url=url, asset_role="preview",
                           product_code="SNOS-377", preview_only=True,
                           previews=[PreviewAsset(title="SNOS-377", url=url,
                                                  source_id=self.source.id,
                                                  product_code="SNOS-377")])


class HealthTest(unittest.TestCase):
    def test_direct_contract_and_skip(self) -> None:
        row = probe_source(Source("d1", "直链", "", kind="direct"))
        self.assertTrue(row["ok"])
        self.assertEqual(row["stage"], "skipped")
        self.assertIn("不提供发现目录", row["error"])
        self.assertFalse(row["contract"]["search"])

    def test_preview_source_detail_accepts_preview_without_episodes(self) -> None:
        source = Source("j1", "预告源", "https://j.test", kind="javtrailers")
        with mock.patch("juhe.health.adapter_for", return_value=_PreviewAdapter(source)):
            row = probe_source(source, deep=False)
        self.assertTrue(row["ok"])
        self.assertEqual("ok", row["stage"])
        self.assertEqual(0, row["episodes"])
        self.assertEqual(1, row["previews"])
        self.assertEqual(1, row["stages"]["detail"]["without_preview"])
        self.assertEqual("正常 · " + str(row["latency_ms"]) + "ms", health_text(row))
        self.assertIn("条无公开预告", health_tip(row))

    def test_store_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SourceHealthStore(os.path.join(tmp, "health.json"))
            store.merge({"a": {"ok": True, "latency_ms": 12}})
            self.assertTrue(store.get("a")["ok"])
            self.assertEqual(health_text(store.get("a")), "正常 · 12ms")
            self.assertEqual(health_text({}), "未体检")


if __name__ == "__main__":
    unittest.main()
