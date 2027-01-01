"""HLS 分片缓存命中与缓存进度恢复测试。"""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe import net


class HlsCacheHitTest(unittest.TestCase):
    def setUp(self) -> None:
        self._reset()
        self.key = "https://example.test/playlist.m3u8"
        self.url = "https://example.test/seg-0.ts"
        self.segments = [net.HlsSegment(url=self.url, duration=4.0)]

    def tearDown(self) -> None:
        self._reset()

    def _reset(self) -> None:
        with net._hls_lock:
            net._hls_states.clear()
        with net._cache_lock:
            net._segment_cache.clear()
            net._segment_order.clear()
            net._segment_locks.clear()
            net._cache_bytes = 0
        net._cache_meta.clear()
        net._seg_meta.clear()
        with net._hls_lock:
            net._hls_children.clear()
            net._hls_alias.clear()

    def _state(self, key: str) -> net._HlsState:
        state = net._HlsState(key=key, segments=list(self.segments), headers={})
        with net._hls_lock:
            net._hls_states[key] = state
        return state

    def test_cache_hit_marks_current_state(self) -> None:
        net._cache_put(self.url, b"segment-bytes", "video/mp2t")
        state = self._state(self.key)

        body, ctype = net._load_segment(self.url, {}, self.key, 0)

        self.assertEqual(b"segment-bytes", body)
        self.assertEqual("video/mp2t", ctype)
        self.assertTrue(state.is_cached(0))
        self.assertEqual(4000, state.buffered_ms())

    def test_new_state_after_switch_back_restores_progress(self) -> None:
        net._cache_put(self.url, b"segment-bytes", "video/mp2t")
        old = self._state(self.key)
        old.mark(0)

        # 模拟切到另一集：旧会话被丢弃，但内存分片仍在。
        net._retain_hls("https://example.test/other.m3u8")
        with net._hls_lock:
            self.assertNotIn(self.key, net._hls_states)

        fresh = self._state(self.key)
        self.assertFalse(fresh.is_cached(0))
        self.assertEqual(0, fresh.buffered_ms())

        net._load_segment(self.url, {}, self.key, 0)

        self.assertTrue(fresh.is_cached(0))
        self.assertEqual(4000, fresh.buffered_ms())

    def test_eviction_retracts_cached_progress(self) -> None:
        state = self._state(self.key)
        net._cache_put(self.url, b"01234567", "video/mp2t")
        net._cache_meta[self.url] = (self.key, 0)
        state.mark(0)

        with patch.object(net, "_CACHE_LIMIT", 8):
            net._cache_put("https://example.test/seg-1.ts", b"89abcdef", "video/mp2t")

        self.assertFalse(state.is_cached(0))
        self.assertEqual(0, state.buffered_ms())

    def test_master_playlist_reads_child_cache_progress(self) -> None:
        master = "https://example.test/master.m3u8"
        child = "https://example.test/720p/video.m3u8"
        self.segments = [net.HlsSegment(url="https://example.test/seg-0.ts", duration=4.0)]
        with net._hls_lock:
            net._hls_children[master] = (child,)
        state = net._hls_state_for(child, list(self.segments), {})
        state.mark(0)

        # 播放页拿主列表地址查缓存，必须沿 alias 读到子列表的真实进度。
        self.assertEqual(4000, net.StreamServer.instance().hls_buffered_ms(master))
        net._retain_hls(master)
        with net._hls_lock:
            self.assertIn(child, net._hls_states)
            self.assertEqual(child, net._hls_alias.get(master))
        net._retain_hls("https://example.test/other.m3u8")
        with net._hls_lock:
            self.assertNotIn(child, net._hls_states)
            self.assertNotIn(master, net._hls_alias)


if __name__ == "__main__":
    unittest.main()
