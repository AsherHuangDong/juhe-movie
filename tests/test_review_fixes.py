"""体验评审问题的离线回归：错误翻译、真实总数、片库状态、分项体检。"""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.domain import (CatalogItem, CatalogPage, Episode, Section, Season, Source,
                         TitleDetail)
from juhe.errors import humanize_error
from juhe.health import health_text, health_tip, probe_source  # noqa: E402
from juhe.ui.pages import LibraryPage  # noqa: E402


class ErrorHumanizeTest(unittest.TestCase):
    def test_ssl_raw_is_human_first(self) -> None:
        raw = ("HTTPConnectionPool(host='www.yeguodj.com', port=443): Max retries exceeded "
               "with url: /api.php (Caused by SSLError(SSLEOFError(8, 'EOF occurred in "
               "violation of protocol (_ssl.c:1016)')))")
        info = humanize_error(raw)
        self.assertEqual(info.title, "片源连接被中断")
        self.assertNotIn("HTTPConnectionPool", info.title)
        self.assertNotIn("SSLEOF", info.hint)
        self.assertIn("SSL", info.detail)

    def test_timeout_and_empty(self) -> None:
        self.assertEqual(humanize_error("ReadTimeout: timed out").kind, "timeout")
        self.assertEqual(humanize_error("没有找到可用内容").kind, "empty")


class CatalogPageTotalTest(unittest.TestCase):
    def test_total_actual_prefers_declared_total(self) -> None:
        page = CatalogPage(sections=[Section("x", [CatalogItem("a", "u")])], total_count=102)
        self.assertEqual(page.total, 1)
        self.assertEqual(page.total_actual, 102)

    def test_total_actual_falls_back_to_items(self) -> None:
        page = CatalogPage(sections=[Section("x", [CatalogItem("a", "u")])])
        self.assertEqual(page.total_actual, 1)


class LibraryStatusTest(unittest.TestCase):
    def _page(self) -> LibraryPage:
        # 只测纯判定方法，不初始化 QWidget。
        return LibraryPage.__new__(LibraryPage)

    def _row(self, local: int, source: int, files=None) -> dict:
        return {
            "path": r"C:\tmp\剧-1.mp4",
            "enabled": True,
            "latest_local": local,
            "latest_source": source,
            "files": files or [{"role": "merged", "episode": local,
                                "name": f"剧-{local}.mp4"}],
        }

    def test_local_ahead_is_not_latest(self) -> None:
        page = self._page()
        text, _ = page._status(self._row(2, 1))
        self.assertEqual(text, "本地领先 1 集")

    def test_equal_contiguous_is_latest(self) -> None:
        page = self._page()
        text, _ = page._status(self._row(5, 5))
        self.assertEqual(text, "已最新")

    def test_equal_with_gap_is_missing(self) -> None:
        page = self._page()
        files = [{"role": "download", "episode": 1, "name": "剧-1.mp4"},
                 {"role": "download", "episode": 3, "name": "剧-3.mp4"}]
        text, _ = page._status(self._row(3, 3, files))
        self.assertEqual(text, "缺集")

    def test_leading_range_file_counts_contiguous(self) -> None:
        page = self._page()
        files = [{"role": "download", "episode": 20, "name": "剧-1-20.mp4"}]
        text, _ = page._status(self._row(20, 20, files))
        self.assertEqual(text, "已最新")


class _FakeAdapter:
    supports_discover = True
    supports_search = True
    supports_resolve = True

    def contract(self) -> dict:
        return {"discover": True, "search": True, "detail": True, "resolve": True}

    def discover(self, sort="updated", page=1) -> CatalogPage:
        return CatalogPage(sections=[Section("x", [CatalogItem("测试剧", "u1")])],
                           pages=1, page=1, total_count=1)

    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        raise RuntimeError("SSL: SSLEOFError EOF occurred")

    def detail(self, url: str) -> TitleDetail:
        return TitleDetail(title="测试剧", source_id="fake", source_name="测试源",
                           seasons=[Season("全部", [Episode(1, "第1集", "e1")])])

    def resolve(self, episode, line=0, quality=""):
        raise RuntimeError("Could not open file")


class HealthStageTest(unittest.TestCase):
    def test_partial_stages(self) -> None:
        with patch("juhe.health.adapter_for", return_value=_FakeAdapter()):
            row = probe_source(Source("fake", "测试源", "https://example.test"), deep=True)
        self.assertFalse(row["ok"])
        self.assertTrue(row["partial"])
        self.assertTrue(row["stages"]["homepage"]["ok"])
        self.assertFalse(row["stages"]["search"]["ok"])
        self.assertTrue(row["stages"]["detail"]["ok"])
        self.assertFalse(row["stages"]["resolve"]["ok"])
        self.assertIn("部分不可用", health_text(row))
        self.assertIn("搜索接口", health_text(row))
        self.assertIn("播放解析：失败", health_tip(row))


if __name__ == "__main__":
    unittest.main()
