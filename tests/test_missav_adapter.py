"""MissAV 公开镜像爬虫适配器的离线回归。

覆盖列表/搜索卡片解析、站点真实分页、`.ws` 到 `.live` 镜像、详情单集、
packer 解码与 HLS 选择；不访问真实网络。
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.domain import Episode, Source  # noqa: E402
from juhe.sites.modules.missav import (  # noqa: E402
    MissavAdapter, _parse_cards, _total_pages, choose_hls, decode_packer, extract_hls,
)

LIST_HTML = """
<div class="thumbnail group" x-show="!recommendItems[0].length">
  <div class="relative aspect-w-16 aspect-h-9 rounded overflow-hidden shadow-lg">
    <a href="https://missav.live/cn/foo-one">
      <img class="lozad w-full" src="data:image/png;base64,AAAA"
           data-src="https://d.surrit.com/foo-one/cover-t.jpg">
      <span class="absolute bottom-1 right-1 rounded-lg">12:34</span>
    </a>
  </div>
  <div class="my-2 text-sm text-nord4 truncate">
    <a class="text-secondary" href="https://missav.live/cn/foo-one">作品一</a>
  </div>
</div>
<div class="thumbnail group">
  <a href="#">广告</a>
  <div class="my-2 text-sm text-nord4 truncate">广告卡片</div>
</div>
<div class="thumbnail group">
  <a href="/cn/foo-two">
    <img class="lozad w-full" data-src="/cover2.jpg">
    <span class="absolute bottom-1 right-1 rounded-lg">2:00</span>
  </a>
  <div class="my-2 text-sm text-nord4 truncate"><a href="/cn/foo-two">作品二</a></div>
</div>
"""

PACKER_HTML = r"""
<div>广告 <a href="https://wheelroot.com/ad/not-media.m3u8">ad</a></div>
<script>
eval(function(p,a,c,k,e,d){return p}('f=\'8://c.7.6/5-4-3-2-1/f.0\';d=\'8://c.7.6/5-4-3-2-1/d/9.0\';b=\'8://c.7.6/5-4-3-2-1/a/9.0\';',17,17,'m3u8|token|9280|4f14|beea|d304|com|surrit|https|video|1080p|source1280||720p|source842|playlist|source'.split('|'),0,{}))
</script>
"""

DETAIL_HTML = """
<html><head>
<meta property="og:image" content="https://d.surrit.com/foo-one/cover-t.jpg">
<meta property="og:title" content="作品一">
<meta name="description" content="公开简介">
</head><body>
<h1>作品一</h1>
<a href="/cn/genres/sample">标签A</a>
<video class="player" data-poster="https://d.surrit.com/foo-one/cover-t.jpg"></video>
</body></html>
"""

MASTER_PLAYLIST = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=1400000,RESOLUTION=1280x720
720p/video.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2800000,RESOLUTION=1920x1080
1080p/video.m3u8
"""

SEARCH_HTML = LIST_HTML + """
<form action="" method="GET">
  <input name="page" value="1">
  <span id="price-currency"> / 4 </span>
</form>
"""

DM_LIST_HTML = """
<div class="thumbnail group">
  <a href="https://missav.live/dm18/cn/abp-532">
    <img class="lozad w-full" data-src="https://d.surrit.com/abp-532/cover-t.jpg">
    <span class="absolute bottom-1 right-1 rounded-lg">2:12:18</span>
  </a>
  <div class="my-2 text-sm text-nord4 truncate">
    <a href="https://missav.live/dm18/cn/abp-532">ABP-532 驯服Sana Imanaga。 1</a>
  </div>
</div>
<div class="thumbnail group">
  <a href="https://missav.live/dm13/cn/abp-532-uncensored-leak">
    <img class="lozad w-full" data-src="https://d.surrit.com/abp-532-uncensored-leak/cover-t.jpg">
    <span class="absolute bottom-1 right-1 rounded-lg">2:13:46</span>
  </a>
  <div class="my-2 text-sm text-nord4 truncate">
    <a href="https://missav.live/dm13/cn/abp-532-uncensored-leak">ABP-532 驯服Sana Imanaga。 1</a>
  </div>
</div>
"""


class _Resp:
    def __init__(self, text: str = "", status_code: int = 200) -> None:
        self.text = text
        self.content = text.encode("utf-8")
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class MissavAdapterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.a = MissavAdapter(Source(
            "missav-ws", "missav", "https://missav.ws/dm247/cn", "missav",
            category="other",
        ))

    def test_parse_cards_keeps_only_detail_cards(self) -> None:
        cards = _parse_cards(LIST_HTML, "https://missav.live/dm247/cn")
        self.assertEqual([c["title"] for c in cards], ["作品一", "作品二"])
        self.assertEqual(cards[0]["url"], "https://missav.live/cn/foo-one")
        self.assertEqual(cards[0]["cover"], "https://d.surrit.com/foo-one/cover-t.jpg")
        self.assertEqual(cards[0]["duration"], "12:34")
        self.assertEqual(cards[1]["url"], "https://missav.live/cn/foo-two")
        self.assertEqual(cards[1]["duration"], "2:00")

    def test_search_cards_with_mirror_partition_prefix(self) -> None:
        """搜索页详情链接带 /dm18、/dm13 分区前缀，不能被当成非详情链接丢掉。"""
        cards = _parse_cards(DM_LIST_HTML, "https://missav.live/cn/search/abp532")
        self.assertEqual(len(cards), 2)
        self.assertTrue(cards[0]["url"].endswith("/dm18/cn/abp-532"))
        self.assertTrue(cards[1]["url"].endswith("/dm13/cn/abp-532-uncensored-leak"))
        self.assertEqual(cards[0]["title"], "ABP-532 驯服Sana Imanaga。 1")

    def test_total_pages_reads_site_marker(self) -> None:
        self.assertEqual(_total_pages(SEARCH_HTML), 4)
        self.assertEqual(_total_pages('<span id="price-currency"> / 400 </span>'), 400)
        self.assertEqual(_total_pages("<html></html>"), 1)

    def test_discover_uses_real_site_pages(self) -> None:
        page2_html = LIST_HTML.replace("foo-one", "bar-one").replace("作品一", "作品三")
        def fake_get(url, **kwargs):
            if "page=2" in url:
                return _Resp(page2_html)
            return _Resp(LIST_HTML)
        with mock.patch("juhe.sites.modules.missav.requests.get",
                        side_effect=fake_get) as get:
            page = self.a.discover("updated", 1)
            self.assertEqual(get.call_args.args[0],
                             "https://missav.live/dm247/cn")
            self.assertIn("missav.live", get.call_args.kwargs["headers"]["Referer"])
            self.assertEqual(page.pages, 2)
            self.assertEqual(page.total, 2)
            self.assertEqual(page.sections[0].items[0].sub, "单集 · 12:34")
            self.assertEqual(page.sections[0].items[0].extra["episode_count"], "1")

            page2 = self.a.discover("updated", 2)
            self.assertEqual(get.call_args.args[0],
                             "https://missav.live/dm247/cn?page=2")
            self.assertEqual(page2.pages, 2)
            self.assertEqual(page2.page, 2)
            self.assertTrue(page2.sections[0].items[0].url.endswith("/cn/bar-one"))

            calls = get.call_count
            page3 = self.a.discover("updated", 3)
            self.assertEqual(get.call_count, calls)
            self.assertEqual(page3.pages, 2)
            self.assertEqual(page3.total, 0)
            self.assertIn("未请求第 3 页", page3.note)

    def test_discover_403_is_classified_http(self) -> None:
        with mock.patch("juhe.sites.modules.missav.requests.get",
                        return_value=_Resp("", 403)):
            with self.assertRaises(RuntimeError) as ctx:
                self.a.discover("updated", 1)
        self.assertEqual(getattr(ctx.exception, "errorClass", ""), "http")

    def test_search_quotes_keyword_and_uses_site_page_count(self) -> None:
        with mock.patch("juhe.sites.modules.missav.requests.get",
                        return_value=_Resp(SEARCH_HTML)) as get:
            page = self.a.search("美", 1)
            self.assertEqual(get.call_args.args[0],
                             "https://missav.live/cn/search/%E7%BE%8E")
            self.assertEqual(page.pages, 4)
            self.assertEqual(page.total, 2)
            self.assertIn("第 1/4 页", page.note)
        with mock.patch("juhe.sites.modules.missav.requests.get",
                        return_value=_Resp(SEARCH_HTML)) as get:
            page2 = self.a.search("美", 2)
            self.assertEqual(get.call_args.args[0],
                             "https://missav.live/cn/search/%E7%BE%8E?page=2")
            self.assertEqual(page2.page, 2)
            self.assertEqual(page2.pages, 4)
            self.assertIn("第 2/4 页", page2.note)

    def test_search_parses_mirror_prefixed_cards(self) -> None:
        with mock.patch("juhe.sites.modules.missav.requests.get",
                        return_value=_Resp(DM_LIST_HTML)) as get:
            page = self.a.search("abp532", 1)
            self.assertEqual(get.call_args.args[0],
                             "https://missav.live/cn/search/abp532")
            self.assertEqual(page.total, 2)
            self.assertEqual(len(page.sections[0].items), 2)
            self.assertEqual(page.sections[0].items[0].sub, "单集 · 2:12:18")
            self.assertEqual(page.sections[0].items[1].sub, "無修正 · 单集 · 2:13:46")

    def test_detail_maps_ws_to_mirror_and_is_single_episode(self) -> None:
        with mock.patch("juhe.sites.modules.missav.requests.get",
                        return_value=_Resp(DETAIL_HTML)) as get:
            detail = self.a.detail("https://missav.ws/cn/foo-one")
            self.assertEqual(get.call_args.args[0], "https://missav.live/cn/foo-one")
            self.assertEqual(detail.title, "作品一")
            self.assertEqual(detail.cover, "https://d.surrit.com/foo-one/cover-t.jpg")
            self.assertEqual(detail.desc, "公开简介")
            self.assertEqual(len(detail.all_episodes), 1)
            self.assertEqual(detail.all_episodes[0].index, 1)
            self.assertEqual(detail.all_episodes[0].url, "https://missav.live/cn/foo-one")
            self.assertIn("单集", detail.meta)

    def test_packer_decode_and_hls_choice(self) -> None:
        decoded = decode_packer(PACKER_HTML)
        self.assertTrue(decoded)
        self.assertTrue(any(v.endswith("/playlist.m3u8") for v in decoded.values()))
        rows = extract_hls(PACKER_HTML)
        self.assertEqual(len(rows), 3)
        self.assertTrue(any(r["url"].endswith("/playlist.m3u8") for r in rows))
        self.assertFalse(any("wheelroot.com" in r["url"] for r in rows))
        self.assertEqual(choose_hls(rows)["name"], "自动")
        self.assertEqual(choose_hls(rows, "720")["name"], "720p")
        self.assertEqual(choose_hls([], "720"), {})

    def test_resolve_returns_media_line_and_quality_line(self) -> None:
        with mock.patch.object(self.a, "_get", return_value=PACKER_HTML), \
                mock.patch.object(self.a, "_playlist", return_value=MASTER_PLAYLIST):
            spec = self.a.resolve(Episode(1, "正片", "https://missav.live/cn/foo-one"))
            self.assertEqual(spec.kind, "hls")
            # 主列表没有分片，必须落到一条真实子列表，缓存进度才有键可挂。
            self.assertTrue(spec.url.endswith("/1080p/video.m3u8"))
            self.assertEqual(len(spec.lines), 3)
            self.assertEqual(spec.quality, "1080")
            self.assertIn("missav.live", spec.headers["Referer"])
        with mock.patch.object(self.a, "_get", return_value=PACKER_HTML):
            spec = self.a.resolve(
                Episode(1, "正片", "https://missav.live/cn/foo-one"), line=1)
            self.assertTrue(spec.url.endswith("/720p/video.m3u8"))
        with mock.patch.object(self.a, "_get", return_value=PACKER_HTML):
            spec = self.a.resolve(
                Episode(1, "正片", "https://missav.live/cn/foo-two"), quality="720")
            self.assertTrue(spec.url.endswith("/720p/video.m3u8"))
            self.assertEqual(spec.quality, "720")

    def test_contract_declares_real_paging(self) -> None:
        contract = self.a.contract()
        self.assertTrue(contract["paging"])
        self.assertEqual(contract["list_pages"], 2)
        self.assertTrue(contract["search"])
        self.assertEqual(contract["mirror"], "https://missav.live")
        self.assertIn("Cloudflare", contract["note"])


if __name__ == "__main__":
    unittest.main()
