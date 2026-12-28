"""2048ai AI 短剧适配器的离线回归：剧集目录、搜索、详情、选集与 m3u8 网关。"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.domain import Episode, Source  # noqa: E402
from juhe.sites.modules.madou import (  # noqa: E402
    COVER_KEY, MadouAdapter, decode_cover, playback_url,
)


class _Resp:
    def __init__(self, content: bytes = b"", status_code: int = 200) -> None:
        self.content = content
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class MadouAdapterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.a = MadouAdapter(Source("2048ai-vip", "2048ai",
                                     "https://2048ai.vip/media", "madou"))

    def test_item_is_short_drama_series(self) -> None:
        item = self.a._item({
            "id": 369, "title": "示例短剧", "coverUrl": "https://x/a.webp",
            "episodeCount": 5, "completed": False, "rating": 9.9,
        })
        self.assertEqual(item.url, "https://2048ai.vip/media/short-dramas/369")
        self.assertEqual(item.sub, "★ 9.9 · 全5集")

    def test_media_base_keeps_origin_without_path(self) -> None:
        headers = self.a.headers()
        self.assertEqual(headers["Origin"], "https://2048ai.vip")
        self.assertEqual(headers["Referer"], "https://2048ai.vip/media/")

    def test_discover_uses_short_drama_endpoint(self) -> None:
        calls = []

        def fake(path, params=None, referer=""):
            calls.append((path, dict(params or {})))
            return {
                "items": [{"id": 1, "title": "A", "episodeCount": 3},
                          {"id": 2, "title": "B", "episodeCount": 7}],
                "total": 371, "page": 1, "size": 24, "totalPages": 16,
            }

        self.a._api = fake
        page = self.a.discover("updated", 1)
        self.assertEqual(calls[0][0], "/short-dramas")
        self.assertEqual(calls[0][1]["sortBy"], "latest")
        self.assertEqual(page.total_count, 371)
        self.assertEqual(page.pages, 16)
        self.assertEqual(page.sections[0].title, "AI短剧")
        self.assertEqual(page.sections[0].items[0].url,
                         "https://2048ai.vip/media/short-dramas/1")

    def test_discover_heat_sort(self) -> None:
        calls = []
        self.a._api = lambda path, params=None, referer="": (
            calls.append(dict(params or {})) or
            {"items": [], "total": 0, "size": 24}
        )
        self.a.discover("heat", 1)
        self.assertEqual(calls[0]["sortBy"], "heat")

    def test_search_filters_drama(self) -> None:
        calls = []

        def fake(path, params=None, referer=""):
            calls.append((path, dict(params or {})))
            return {
                "items": [
                    {"id": 3, "title": "C", "contentType": "drama", "episodeCount": 9},
                    {"id": 4, "title": "D", "contentType": "video"},
                ],
                "total": 9, "size": 24,
            }

        self.a._api = fake
        page = self.a.search("示例", 1)
        self.assertEqual(calls[0][0], "/search")
        self.assertEqual(calls[0][1]["contentType"], "drama")
        self.assertEqual(page.total_count, 9)
        self.assertEqual(len(page.sections[0].items), 1)
        self.assertEqual(page.sections[0].items[0].url,
                         "https://2048ai.vip/media/short-dramas/3")

    def test_detail_returns_episode_list(self) -> None:
        self.a._api = lambda *a, **k: {
            "id": 369, "title": "示例短剧", "coverUrl": "https://x/a.webp",
            "rating": 9.9, "completed": False, "episodeCount": 2,
            "heatCount": 1958866, "description": "简介",
            "episodes": [
                {"videoId": 101, "episodeNo": 2, "durationSec": 454},
                {"videoId": 100, "episodeNo": 1, "durationSec": 481},
            ],
        }
        detail = self.a.detail("https://2048ai.vip/media/short-dramas/369")
        self.assertEqual(detail.title, "示例短剧")
        self.assertEqual(detail.page_url,
                         "https://2048ai.vip/media/short-dramas/369")
        self.assertEqual(len(detail.all_episodes), 2)
        self.assertEqual([e.index for e in detail.all_episodes], [1, 2])
        self.assertEqual(detail.all_episodes[1].episode_id, 101)
        self.assertEqual(detail.all_episodes[1].url,
                         "https://2048ai.vip/media/short-dramas/369/episodes/2")
        self.assertIn("全2集", detail.meta)

    def test_resolve_selects_episode_and_wraps_gateway(self) -> None:
        seen = []

        def fake(path, params=None, referer=""):
            seen.append(referer)
            return {
                "title": "示例短剧",
                "episodes": [
                    {"videoId": 100, "episodeNo": 1,
                     "videoUrl": "https://x/jpg/a/one.m3u8"},
                    {"videoId": 101, "episodeNo": 2,
                     "videoUrl": "https://x/jpg/a/two.m3u8"},
                ],
            }

        self.a._api = fake
        ep = Episode(index=2, name="第2集",
                     url="https://2048ai.vip/media/short-dramas/369/episodes/2",
                     episode_id=101)
        spec = self.a.resolve(ep)
        self.assertEqual(spec.kind, "hls")
        self.assertIn("path=jpg%2Fa%2Ftwo.m3u8", spec.url)
        self.assertTrue(spec.title.endswith("第2集"))
        self.assertIn("/short-dramas/369/episodes/2", seen[0])

    def test_resolve_by_episode_id_when_url_has_no_episode(self) -> None:
        self.a._api = lambda *a, **k: {
            "title": "示例短剧",
            "episodes": [
                {"videoId": 100, "episodeNo": 1, "videoUrl": "https://x/jpg/a/one.m3u8"},
                {"videoId": 101, "episodeNo": 2, "videoUrl": "https://x/jpg/a/two.m3u8"},
            ],
        }
        ep = Episode(index=9, name="第2集",
                     url="https://2048ai.vip/media/short-dramas/369",
                     episode_id=101)
        spec = self.a.resolve(ep)
        self.assertIn("two.m3u8", spec.url)

    def test_playback_url_rules(self) -> None:
        self.assertEqual(
            playback_url("https://x/jpg/a/b.m3u8"),
            "https://gwbe.jw5cqzrc.work/api/resource-pool/m3u8/decode/by/path"
            "?path=jpg%2Fa%2Fb.m3u8",
        )
        direct = "https://x/video/a.mp4"
        self.assertEqual(playback_url(direct), direct)
        already = "https://gwbe.jw5cqzrc.work/api/resource-pool/m3u8/decode/by/path?path=a"
        self.assertEqual(playback_url(already), already)

    def test_cover_xor_restore(self) -> None:
        plain = b"RIFF" + b"\x00" * 4 + b"WEBP" + b"0" * 40
        cipher = bytearray(plain)
        for i in range(min(100, len(cipher))):
            cipher[i] ^= COVER_KEY[i % len(COVER_KEY)]
        restored = decode_cover(bytes(cipher))
        self.assertEqual(restored, plain)

    def test_fetch_cover_uses_xor(self) -> None:
        plain = b"RIFF" + b"\x00" * 4 + b"WEBP" + b"0" * 40
        cipher = bytearray(plain)
        for i in range(len(cipher)):
            cipher[i] ^= COVER_KEY[i % len(COVER_KEY)]
        with mock.patch("juhe.sites.modules.madou.requests.get",
                        return_value=_Resp(bytes(cipher))):
            out = self.a.fetch_cover("https://x/a.webp")
        self.assertEqual(out, plain)


if __name__ == "__main__":
    unittest.main()
