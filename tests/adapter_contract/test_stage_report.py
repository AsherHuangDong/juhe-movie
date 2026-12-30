"""体检的环节归因：弄坏哪一个环节，就要报在哪个环节上。"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe import health  # noqa: E402
from tests.adapter_contract.fakes import FakeAdapter, make_source  # noqa: E402

STAGES = ("homepage", "search", "cover", "detail", "resolve", "download")


class StageAttributionTest(unittest.TestCase):
    def probe(self, broken: str = "", deep: bool = True, **kw) -> dict:
        adapter = FakeAdapter(make_source(), broken=broken, **kw)
        with mock.patch.object(health, "adapter_for", return_value=adapter), \
                mock.patch.object(health, "_probe_media",
                                  return_value={"kind": "direct", "bytes": 65536}):
            return health.probe_source(make_source(), deep=deep)

    def test_all_good(self) -> None:
        row = self.probe()
        self.assertTrue(row["ok"])
        self.assertFalse(row["partial"])
        self.assertEqual(row["stage"], "ok")
        self.assertEqual(row["items"], 1)
        self.assertEqual(row["episodes"], 2)
        for name in STAGES:
            self.assertIn(name, row["stages"])
            self.assertTrue(row["stages"][name]["ok"], name)
        self.assertTrue(all(not v.get("skipped") for v in row["stages"].values()))

    def test_each_stage_failure_lands_on_its_own_stage(self) -> None:
        for name in ("homepage", "search", "cover", "detail", "resolve"):
            row = self.probe(broken=name)
            self.assertFalse(row["ok"], name)
            self.assertEqual(row["stage"], name, f"{name} 应归到 {name}，实际 {row['stage']}")
            self.assertFalse(row["stages"][name]["ok"])
            self.assertIn(f"{name} 环节故意失败", row["stages"][name]["error"])

    def test_one_stage_failure_does_not_stop_later_stages(self) -> None:
        row = self.probe(broken="cover")
        self.assertFalse(row["stages"]["cover"]["ok"])
        self.assertTrue(row["stages"]["search"]["ok"], "封面坏了不该连累搜索")
        self.assertTrue(row["stages"]["detail"]["ok"], "封面坏了不该连累详情")
        self.assertTrue(row["stages"]["resolve"]["ok"], "封面坏了不该连累播放解析")
        self.assertTrue(row["partial"], "只有部分环节失败时，整体应是「部分不可用」")

    def test_download_failure_is_a_separate_stage(self) -> None:
        adapter = FakeAdapter(make_source())
        with mock.patch.object(health, "adapter_for", return_value=adapter), \
                mock.patch.object(health, "_probe_media",
                                  side_effect=RuntimeError("媒体地址 HTTP 403")):
            row = health.probe_source(make_source(), deep=True)
        self.assertEqual(row["stage"], "download")
        self.assertTrue(row["partial"])
        self.assertIn("HTTP 403", row["stages"]["download"]["error"])

    def test_no_episodes_skips_resolve_and_download(self) -> None:
        row = self.probe(broken="no_episodes")
        self.assertEqual(row["stage"], "detail")
        self.assertTrue(row["stages"]["resolve"]["skipped"])
        self.assertTrue(row["stages"]["download"]["skipped"])
        self.assertIn("没有可解析的集", row["stages"]["resolve"]["note"])

    def test_resolve_failure_says_download_not_verified(self) -> None:
        row = self.probe(broken="resolve")
        self.assertEqual(row["stage"], "resolve")
        self.assertTrue(row["stages"]["download"]["skipped"])
        self.assertIn("播放解析失败", row["stages"]["download"]["note"])

    def test_shallow_probe_skips_deep_stages(self) -> None:
        row = self.probe(deep=False)
        self.assertTrue(row["ok"])
        self.assertTrue(row["stages"]["resolve"]["skipped"])
        self.assertIn("未要求深检", row["stages"]["resolve"]["note"])

    def test_empty_catalog_fails_homepage(self) -> None:
        row = self.probe(discover_empty=True)
        self.assertEqual(row["stage"], "homepage")
        self.assertIn("目录为空", row["stages"]["homepage"]["error"])
        self.assertTrue(row["stages"]["cover"]["skipped"])

    def test_contract_exception_reports_contract_stage(self) -> None:
        adapter = FakeAdapter(make_source())
        with mock.patch.object(health, "adapter_for", return_value=adapter), \
                mock.patch.object(FakeAdapter, "contract", side_effect=RuntimeError("没有契约")):
            row = health.probe_source(make_source(), deep=True)
        self.assertEqual(row["stage"], "contract")
        self.assertIn("没有契约", row["error"])

    def test_health_text_names_the_failed_stage(self) -> None:
        row = self.probe(broken="cover")
        text = health.health_text(row)
        self.assertIn("部分不可用", text)
        self.assertIn("封面", text)
        tip = health.health_tip(row)
        self.assertIn("封面：失败", tip)
        self.assertIn("详情：正常", tip)


if __name__ == "__main__":
    unittest.main()
