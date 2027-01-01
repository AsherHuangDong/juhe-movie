"""中文展示译文：Google 标准通道、批量断行、缓存与数据层接线。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.catalog import CatalogService
from juhe.domain import CatalogItem, PreviewAsset, TitleDetail
from juhe.translate import GoogleTranslator, needs_translation


class _Resp:
    def __init__(self, body, status_code=200) -> None:
        self._body = body
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._body


class _FakeTranslator:
    def __init__(self, mapping=None) -> None:
        self.mapping = dict(mapping or {})
        self.calls = []

    def translate_many(self, texts):
        values = [" ".join(str(x or "").split()) for x in texts]
        self.calls.append(values)
        return {x: self.mapping[x] for x in values if x in self.mapping}


class _Service:
    def __init__(self, translator) -> None:
        self.translator = translator


class NeedsTranslationTest(unittest.TestCase):
    def test_chinese_and_codes_are_skipped(self) -> None:
        self.assertFalse(needs_translation("短剧：我在长安开饭店"))
        self.assertFalse(needs_translation("短剧 DLDSS-608"))
        self.assertFalse(needs_translation("DLDSS-608"))
        self.assertFalse(needs_translation(""))
        self.assertTrue(needs_translation("A home visit with unprotected"))
        self.assertTrue(needs_translation("【VR】あの娘は美少女"))


class GoogleBatchTest(unittest.TestCase):
    def test_two_lines_map_by_order_and_query_uses_gtx(self) -> None:
        body = [[["标题一\n", "Title one\n"], ["标题二", "Title two"]], None, "en"]
        with tempfile.TemporaryDirectory() as tmp, patch(
                "juhe.translate.requests.get", return_value=_Resp(body)) as get:
            tr = GoogleTranslator(os.path.join(tmp, "translations.json"))
            got = tr.translate_many(["Title one", "Title two"])
            self.assertEqual({"Title one": "标题一", "Title two": "标题二"}, got)
            params = get.call_args.kwargs["params"]
            self.assertEqual("gtx", params["client"])
            self.assertEqual("zh-CN", params["tl"])
            self.assertIn("Title one\nTitle two", params["q"])

    def test_cache_hit_does_not_require_network(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch(
                "juhe.translate.requests.get", return_value=_Resp([[["你好", "Hello"]]])):
            path = os.path.join(tmp, "translations.json")
            first = GoogleTranslator(path)
            self.assertEqual({"Hello": "你好"}, first.translate_many(["Hello"]))
            second = GoogleTranslator(path)
            with patch("juhe.translate.requests.get", side_effect=AssertionError("no network")):
                self.assertEqual({"Hello": "你好"}, second.translate_many(["Hello"]))

    def test_network_failure_keeps_original(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch(
                "juhe.translate.requests.get", side_effect=RuntimeError("offline")):
            tr = GoogleTranslator(os.path.join(tmp, "translations.json"))
            self.assertEqual({}, tr.translate_many(["Hello there"]))

    def test_chinese_content_never_requests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch(
                "juhe.translate.requests.get", side_effect=AssertionError("no request")):
            tr = GoogleTranslator(os.path.join(tmp, "translations.json"))
            self.assertEqual({}, tr.translate_many(["中文标题", "DLDSS-608"]))


class CatalogTranslationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.service = object.__new__(CatalogService)
        self.fake = _FakeTranslator({
            "English title": "中文标题",
            "English preview": "中文预告",
            "English desc": "中文简介",
            "English tag": "中文标签",
        })
        self.service.translator = self.fake

    def test_cards_and_preview_assets_get_translation(self) -> None:
        asset = PreviewAsset(title="English preview", url="https://p.test/1")
        card = CatalogItem(title="English title", url="https://p.test/x", previews=[asset])
        other = CatalogItem(title="中文作品", url="https://p.test/y")
        self.service.translate_cards([card, other])
        self.assertEqual("中文标题", card.title_zh)
        self.assertEqual("中文标题", card.display_title)
        self.assertEqual("中文预告", asset.title_zh)
        self.assertFalse(other.title_zh)
        self.assertTrue(any("English title" in call for call in self.fake.calls))

    def test_detail_title_desc_tags_are_translated(self) -> None:
        detail = TitleDetail(
            title="English title", desc="English desc", tags=["English tag", "中文标签"],
            source_id="javtrailers-com",
        )
        self.service._translate_detail(detail)
        self.assertEqual("中文标题", detail.display_title)
        self.assertEqual("中文简介", detail.display_desc)
        self.assertEqual(["中文标签", "中文标签"], detail.display_tags)


if __name__ == "__main__":
    unittest.main()
