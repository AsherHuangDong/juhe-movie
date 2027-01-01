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
from juhe.evidence import ERROR_CLASSES
from juhe.library import episode_inventory
from juhe.health import (  # noqa: E402
    error_class_summary, health_text, health_tip, probe_source,
)
from juhe.ui.library_episodes import format_episode_ranges  # noqa: E402
from juhe.ui.pages import LibraryPage  # noqa: E402


class ErrorHumanizeTest(unittest.TestCase):
    """humanize_error 只从 errorClass 派生；http 再按状态码给不同的下一步动作。"""

    TITLES = {
        "network": "网络连接失败",
        "http": "站点拒绝了请求",
        "parse": "站点可能改版",
        "dependency": "本机缺少运行组件",
    }

    def _info(self, error_class: str, raw: str):
        exc = RuntimeError(raw)
        exc.errorClass = error_class
        info = humanize_error(exc)
        self.assertIn(info.errorClass, ERROR_CLASSES)
        self.assertEqual(info.errorClass, error_class)
        if error_class != "http":
            self.assertEqual(info.title, self.TITLES[error_class])
        self.assertTrue(info.hint, "提示不能为空")
        self.assertEqual(info.detail, raw, "技术原文只进 detail")
        self.assertEqual(humanize_error(raw).errorClass, error_class,
                         "界面直接传原文字符串时也必须走同一套分类")
        return info

    def test_network_copy(self) -> None:
        info = self._info("network", "HTTPConnectionPool: Max retries exceeded (SSLError)")
        self.assertNotIn("HTTPConnectionPool", info.title + info.hint)
        self.assertIn("网络", info.title)

    def test_http_copy(self) -> None:
        info = self._info("http", "接口 HTTP 403：forbidden")
        self.assertEqual(info.title, "权限不足或登录失效")
        self.assertIn("登录态", info.hint)

    def test_http_rate_limit_copy(self) -> None:
        info = self._info("http", "接口 HTTP 429：Too Many Requests")
        self.assertEqual(info.title, "站点限流")
        self.assertIn("限流", info.hint)

    def test_http_5xx_copy(self) -> None:
        info = self._info("http", "接口 HTTP 502：Bad Gateway")
        self.assertEqual(info.title, "站点暂时故障")
        self.assertIn("稍后重试", info.hint)

    def test_parse_copy(self) -> None:
        info = self._info("parse", "KeyError: 'videoUrl'")
        self.assertEqual(info.title, "站点可能改版")
        self.assertIn("更新适配器", info.hint)

    def test_dependency_copy(self) -> None:
        info = self._info("dependency", "ModuleNotFoundError: No module named 'Crypto'")
        self.assertIn("依赖", info.hint)


class CatalogPageTotalTest(unittest.TestCase):
    def test_total_actual_prefers_declared_total(self) -> None:
        page = CatalogPage(sections=[Section("x", [CatalogItem("a", "u")])], total_count=102)
        self.assertEqual(page.total, 1)
        self.assertEqual(page.total_actual, 102)

    def test_total_actual_falls_back_to_items(self) -> None:
        page = CatalogPage(sections=[Section("x", [CatalogItem("a", "u")])])
        self.assertEqual(page.total_actual, 1)


class EpisodeInventoryTest(unittest.TestCase):
    """片库剧集总览的数据口径：全集、已有、缺集与可点播路径。"""

    def test_merged_covers_all_episodes(self) -> None:
        row = {"latest_local": 5, "latest_source": 5,
               "files": [{"role": "merged", "episode": 5, "path": r"C:\剧-5.mp4",
                          "name": "剧-5.mp4"}]}
        inv = episode_inventory(row)
        self.assertEqual(inv["max_episode"], 5)
        self.assertEqual(inv["present"], [1, 2, 3, 4, 5])
        self.assertEqual(inv["missing"], [])
        self.assertEqual(inv["paths"][3], r"C:\剧-5.mp4")

    def test_gap_against_source_is_visible(self) -> None:
        row = {"latest_local": 3, "latest_source": 5,
               "files": [
                   {"role": "download", "episode": 1, "path": r"C:\剧-1.mp4",
                    "name": "剧-1.mp4"},
                   {"role": "download", "episode": 3, "path": r"C:\剧-3.mp4",
                    "name": "剧-3.mp4"},
               ]}
        inv = episode_inventory(row)
        self.assertEqual(inv["max_episode"], 5)
        self.assertEqual(inv["present"], [1, 3])
        self.assertEqual(inv["missing"], [2, 4, 5])
        self.assertEqual(inv["present_count"], 2)

    def test_range_file_expands(self) -> None:
        row = {"latest_local": 20, "latest_source": 20,
               "files": [{"role": "download", "episode": 20, "path": r"C:\剧-1-20.mp4",
                          "name": "剧-1-20.mp4"}]}
        inv = episode_inventory(row)
        self.assertEqual(inv["present"], list(range(1, 21)))
        self.assertEqual(inv["missing"], [])

    def test_empty_row_has_no_episodes(self) -> None:
        inv = episode_inventory({"latest_local": 0, "latest_source": 0, "files": []})
        self.assertEqual(inv["max_episode"], 0)
        self.assertEqual(inv["present"], [])
        self.assertEqual(inv["missing"], [])

    def test_missing_ranges_are_compact(self) -> None:
        self.assertEqual(format_episode_ranges([2, 3, 4, 7]), "第 2–4、7 集")
        self.assertEqual(format_episode_ranges([]), "无")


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

    def test_report_error_class_summary_lists_each_failed_stage(self) -> None:
        row = {
            "source_id": "fake", "name": "测试源", "stage": "search",
            "errorClass": "http",
            "stages": {
                "homepage": {"ok": True, "errorClass": ""},
                "search": {"ok": False, "errorClass": "http"},
                "detail": {"ok": False, "errorClass": "parse"},
                "resolve": {"skipped": True, "ok": True, "errorClass": ""},
            },
        }
        summary = error_class_summary([row])
        self.assertEqual(summary["counts"],
                         {"network": 0, "http": 1, "parse": 1, "dependency": 0})
        self.assertEqual([(f["stage"], f["errorClass"]) for f in summary["failures"]],
                         [("search", "http"), ("detail", "parse")])

    def test_report_error_class_summary_keeps_probe_failure(self) -> None:
        row = {"source_id": "fake", "name": "测试源", "stage": "probe",
               "errorClass": "network", "stages": {}}
        summary = error_class_summary([row])
        self.assertEqual(summary["counts"]["network"], 1)
        self.assertEqual(summary["failures"][0]["stage"], "probe")


if __name__ == "__main__":
    unittest.main()
