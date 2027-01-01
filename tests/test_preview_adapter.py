"""预告源解析与附属资产落库的最小回归（不联网）。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.content import ContentStore, product_code
from juhe.domain import PreviewAsset, Source, TitleDetail
from juhe.sites.modules.javtrailers import (JavTrailersAdapter, _last_page,
                                           _parse_cards, _page_title,
                                           _work_duration)


HTML = """
<html><head><title>SNOS-377 Sample Title Jav Streaming Online - JavTrailers.com</title></head>
<body>
<a href="/video/snos00377" class="thumbnail">
  <div>2:40:00</div>
  <img data-src="https://cdn.test/snos00377.jpg" />
  <div>SNOS-377 Sample Title</div>
  <div>05 Jun 2026</div>
</a>
<a href="/video/1dldss00670">
  <img src="https://cdn.test/dldss670.jpg" />
  <div>3:07:00</div>
  <div>DLDSS-670 Company Trip</div>
  <div>01 Jan 2026</div>
</a>
<a href="/video/no-code">No code here</a>
</body></html>
"""

DETAIL_WITHOUT_PREVIEW = """
<html><head><title>GOJI-124 No public preview Jav Streaming Online - JavTrailers.com</title>
<meta property="og:image" content="https://cdn.test/goji124.jpg" /></head>
<body><div>GOJI-124 No public preview</div></body></html>
"""


class PreviewAdapterTest(unittest.TestCase):
    def test_parse_cards_extracts_code_cover_duration_and_dedupes(self) -> None:
        cards = _parse_cards(HTML, "https://javtrailers.com/videos?page=1", 24)
        self.assertEqual(2, len(cards))
        self.assertEqual("SNOS-377", cards[0]["code"])
        self.assertEqual("2:40:00", cards[0]["duration"])
        self.assertEqual("https://cdn.test/snos00377.jpg", cards[0]["cover"])
        self.assertIn("SNOS-377 Sample Title", cards[0]["title"])
        self.assertNotIn("05 Jun 2026", cards[0]["title"])
        self.assertEqual("DLDSS-670", cards[1]["code"])
        self.assertEqual("https://cdn.test/dldss670.jpg", cards[1]["cover"])

    def test_page_title_strips_site_seo_tail(self) -> None:
        self.assertEqual("SNOS-377 Sample Title",
                         _page_title("<title>SNOS-377 Sample Title Jav Streaming Online - JavTrailers.com</title>"))
        self.assertEqual(0, _work_duration("<html></html>"))
        self.assertEqual(9_600_000, _work_duration('{"duration":"PT02H40M00S"}'))

    def test_last_page_reads_real_site_page_count(self) -> None:
        page = ('<a href="/videos?page=22241" aria-label="Go to last page">'
                '<span>»</span></a>')
        self.assertEqual(22241, _last_page(page, 1))
        self.assertEqual(3, _last_page("<html>no pagination</html>", 3))

    def test_detail_without_public_preview_is_not_a_load_failure(self) -> None:
        source = Source("javtrailers-com", "javtrailers", "https://javtrailers.com",
                        kind="javtrailers", category="other")
        adapter = JavTrailersAdapter(source)
        adapter._get = lambda url, referer="", playlist=False: DETAIL_WITHOUT_PREVIEW
        detail = adapter.detail("https://javtrailers.com/video/goji00124")
        self.assertEqual("preview", detail.asset_role)
        self.assertTrue(detail.preview_only)
        self.assertEqual([], detail.previews)
        self.assertEqual("GOJI-124", detail.product_code)
        self.assertIn("暂无公开预告", detail.meta)
        self.assertIn("没有公开 free preview", detail.note)

    def test_preview_asset_is_persisted_without_creating_second_work(self) -> None:
        db = os.path.join(tempfile.mkdtemp(prefix="juhe-preview-"), "content.db")
        store = ContentStore(db)
        try:
            feature = TitleDetail(title="SNOS-377 正片", url="https://m.test/snos-377",
                                  seasons=[])
            wid = store.bind_detail(feature, "missav")
            asset = PreviewAsset(title="SNOS-377 Trailer", url="https://j.test/snos00377",
                                 source_id="javtrailers-com", source_name="预告源",
                                 duration_ms=119_796, product_code="SNOS-377")
            aid = store.bind_preview(asset, wid)
            self.assertGreater(aid, 0)
            rows = store.previews_for(wid)
            self.assertEqual(1, len(rows))
            self.assertEqual("preview", rows[0]["asset_role"])
            self.assertEqual(wid, rows[0]["parent_work_id"])
            self.assertEqual(119_796, rows[0]["duration_ms"])
            self.assertEqual(1, store.stats()["work"])
            self.assertEqual(1, store.stats()["asset"])
        finally:
            store.close()

    def test_product_code_is_explicit_not_guessed(self) -> None:
        self.assertEqual("SNOS-377", product_code("SNOS-377 hello"))
        self.assertEqual("", product_code("第 12 集 第 3 季"))
        self.assertEqual("VRKM-0199", product_code("VRKM-0199-0 extra"))


if __name__ == "__main__":
    unittest.main()
