"""播放解析缓存单元测试。"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import unittest

from juhe.domain import PlaySpec
from juhe.playback import ResolveCache


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class ResolveCacheTest(unittest.TestCase):
    def test_put_and_get(self) -> None:
        clock = FakeClock()
        cache = ResolveCache(ttl=60, clock=clock)
        spec = PlaySpec(kind="hls", url="https://example.test/a.m3u8")
        cache.put("a", spec)
        self.assertIs(cache.get("a"), spec)
        self.assertIsNone(cache.get("missing"))

    def test_expiry(self) -> None:
        clock = FakeClock()
        cache = ResolveCache(ttl=10, clock=clock)
        cache.put("a", PlaySpec(kind="hls", url="u"))
        clock.now += 11
        self.assertIsNone(cache.get("a"))
        self.assertEqual(len(cache), 0)

    def test_lru_limit(self) -> None:
        clock = FakeClock()
        cache = ResolveCache(ttl=60, max_entries=2, clock=clock)
        cache.put("a", PlaySpec(kind="hls", url="a"))
        cache.put("b", PlaySpec(kind="hls", url="b"))
        cache.get("a")
        cache.put("c", PlaySpec(kind="hls", url="c"))
        self.assertIsNone(cache.get("b"))
        self.assertIsNotNone(cache.get("a"))
        self.assertIsNotNone(cache.get("c"))

    def test_pop_invalidates(self) -> None:
        cache = ResolveCache()
        cache.put("a", PlaySpec(kind="hls", url="u"))
        self.assertIsNotNone(cache.pop("a"))
        self.assertIsNone(cache.get("a"))


if __name__ == "__main__":
    unittest.main()
