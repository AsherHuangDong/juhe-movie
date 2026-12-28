"""荔枝短剧适配器的离线回归：URL 识别、目录分页、封面解密、播放解析。"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.domain import Episode, Source  # noqa: E402
from juhe.sites.modules.litchi import LitchiAdapter  # noqa: E402


class _Resp:
    def __init__(self, content: bytes = b"", text: str = "", status_code: int = 200) -> None:
        self.content = content
        self.text = text
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class LitchiAdapterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.a = LitchiAdapter(Source("lizhi", "荔枝短剧", "https://lizhidj.com", "litchi"))

    def test_url_and_ids(self) -> None:
        item = self.a._item({"id": 1122, "slug": "demo", "title": "示例", "totalEpisodes": 20})
        self.assertEqual(item.url, "https://lizhidj.com/drama/1122-demo/")
        self.assertEqual(self.a._drama_id(item.url), "1122")
        self.assertEqual(self.a._episode_no("https://lizhidj.com/drama/1122/ep-3/"), 3)

    def test_discover_total(self) -> None:
        self.a._api = lambda *a, **k: {
            "page": {"page": 1, "size": 24, "total": 1017,
                     "items": [{"id": 1, "slug": "a", "title": "A", "partial": True,
                                "publishedEpisodeCount": 3}]}
        }
        page = self.a.discover("updated", 1)
        self.assertEqual(page.total_count, 1017)
        self.assertEqual(page.pages, 43)
        self.assertEqual(page.sections[0].items[0].sub, "更新至 3 集")

    def test_cover_decrypt(self) -> None:
        key = bytes.fromhex("ea19c21e85d768da4165f5964ab886b2")
        iv = bytes.fromhex("f4d53ecbc273901e0d9cd7848233c702")
        plain = b"\x89PNG\r\n\x1a\n" + b"0" * 24
        cipher = AES.new(key, AES.MODE_CBC, iv).encrypt(pad(plain, 16))
        html = ('imageAesKeyHex:"ea19c21e85d768da4165f5964ab886b2",'
                'imageAesIvHex:"f4d53ecbc273901e0d9cd7848233c702"')
        with mock.patch("juhe.sites.modules.litchi.requests.get",
                        side_effect=[_Resp(cipher), _Resp(text=html)]):
            out = self.a.fetch_cover("https://www.xnimgtopaiser.com/demo")
        self.assertTrue(out.startswith(b"\x89PNG"))

    def test_resolve_returns_hls(self) -> None:
        self.a._api = lambda *a, **k: {
            "playbackUrl": "/api/v1/cdn/video/x/manifest.m3u8?sign=1",
            "epTitle": "第1集",
        }
        spec = self.a.resolve(Episode(index=1, name="第1集",
                                      url="https://lizhidj.com/drama/1122/ep-1/"))
        self.assertEqual(spec.kind, "hls")
        self.assertTrue(spec.url.endswith("/manifest.m3u8?sign=1"))


if __name__ == "__main__":
    unittest.main()
