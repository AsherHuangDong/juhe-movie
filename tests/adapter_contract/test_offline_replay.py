"""离线故障样本回放：7 类脱敏样本不联网回放，分类必须与期望一致。"""

from __future__ import annotations

import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe import evidence, health  # noqa: E402
from juhe.evidence import ERROR_CLASSES, classify_error, load_fixtures, replay_fixtures  # noqa: E402
from tests.adapter_contract.fakes import FakeAdapter, make_source  # noqa: E402

FIXTURE_DIR = Path(__file__).parent / "fixtures"

# 真实站点域名不得出现在样本里（脱敏验收）。
_REAL_DOMAINS = (
    "lizhidj.com", "liz01.com", "youzidj.com", "2048ai.vip", "yeguodj.com",
    "2346dv1m.work", "jw5cqzrc.work", "mdaiapi",
)
# 凭证类键值不得出现在样本原始文本里。
_SECRET_PATTERN = re.compile(
    r"(?i)(cookie\s*[:=]|token\s*=|signature\s*=|sign\s*=|sessionid\s*=|access_token\s*=)")


class OfflineReplayTest(unittest.TestCase):
    def setUp(self) -> None:
        self.samples = load_fixtures(FIXTURE_DIR)
        self.report = replay_fixtures(FIXTURE_DIR)

    def test_seven_samples(self) -> None:
        self.assertEqual(len(self.samples), 7, "故障样本应为 7 条")
        ids = [s["id"] for s in self.samples]
        self.assertEqual(len(ids), len(set(ids)), "样本 id 不能重复")

    def test_all_samples_replay_match_expected(self) -> None:
        self.assertTrue(self.report["ok"], "全部样本分类都应与期望一致")
        for result in self.report["results"]:
            self.assertTrue(result["ok"], f"{result['id']} 分类不符")
            self.assertEqual(result["errorClass"], result["expected"], result["id"])

    def test_error_class_distribution(self) -> None:
        dist = self.report["errorClass_distribution"]
        self.assertEqual(dist, {"network": 2, "http": 2, "parse": 2, "dependency": 1},
                         f"四类分布不符：{dist}")

    def test_error_class_summary_matches_results(self) -> None:
        summary = self.report["errorClass_summary"]
        self.assertEqual(sum(summary["counts"].values()), len(self.report["results"]))
        self.assertEqual(summary["counts"], self.report["errorClass_distribution"])
        self.assertEqual(len(summary["failures"]), len(self.report["results"]))
        for item in summary["failures"]:
            self.assertIn(item["errorClass"], ERROR_CLASSES)
            self.assertTrue(item["source_id"], "每条失败要能定位到样本")
            self.assertTrue(item["stage"], "每条失败要能定位到环节")

    def test_parse_sample_is_not_dependency(self) -> None:
        """负向回归：结构类坏样本必须判 parse，不能落兜底 dependency。"""
        sample = {
            "id": "parse-empty-catalog",
            "stage": "homepage",
            "exception_type": "RuntimeError",
            "error": "目录为空",
            "expected": {"errorClass": "parse"},
        }
        result = evidence.replay_sample(sample)
        self.assertEqual(result["errorClass"], "parse", result)
        self.assertNotEqual(result["errorClass"], "dependency", result)

    def test_every_class_is_in_enum(self) -> None:
        for sample in self.samples:
            self.assertIn(sample["expected"]["errorClass"], ERROR_CLASSES, sample["id"])
        for result in self.report["results"]:
            self.assertIn(result["errorClass"], ERROR_CLASSES, result["id"])

    def test_replay_row_has_evidence_fields(self) -> None:
        for result in self.report["results"]:
            for key in ("id", "stage", "ok", "error", "errorClass", "expected"):
                self.assertIn(key, result, f"{result['id']} 缺 {key}")
            self.assertTrue(result["error"], "错误文本不能为空")

    def test_fixtures_are_redacted(self) -> None:
        for sample in self.samples:
            raw = json.dumps(sample, ensure_ascii=False)
            self.assertNotRegex(raw, _SECRET_PATTERN, f"{sample['id']} 含凭证类键值")
            for domain in _REAL_DOMAINS:
                self.assertNotIn(domain, raw, f"{sample['id']} 含真实域名 {domain}")
            self.assertNotIn("?", sample["url"], f"{sample['id']} URL 不得带查询串")
            self.assertTrue(sample["url"].startswith("https://example.invalid/"),
                            f"{sample['id']} 主机名应为占位域")
            self.assertIn("redaction", sample)

    def test_classifier_unit_cases(self) -> None:
        import requests

        cases = [
            (requests.exceptions.ConnectionError("Connection refused"), "network"),
            (requests.exceptions.Timeout("Read timed out"), "network"),
            (requests.exceptions.SSLError("UNEXPECTED_EOF_WHILE_READING"), "network"),
            (requests.exceptions.HTTPError("接口 HTTP 403"), "http"),
            (RuntimeError("媒体地址 HTTP 404"), "http"),
            (KeyError("videoUrl"), "parse"),
            (json.JSONDecodeError("Expecting value", "", 0), "parse"),
            (RuntimeError("目录为空"), "parse"),
            (ModuleNotFoundError("No module named 'Crypto'"), "dependency"),
        ]
        for exc, expected in cases:
            self.assertEqual(classify_error(exc), expected, f"{type(exc).__name__}: {exc}")

    def test_classifier_never_returns_unknown(self) -> None:
        for exc in (RuntimeError("别的什么失败"), ValueError("无法解析作品 id"),
                    OSError("其它系统错误")):
            self.assertIn(classify_error(exc), ERROR_CLASSES)

    def test_live_stage_row_carries_error_class(self) -> None:
        adapter = FakeAdapter(make_source(), broken="cover")
        with mock.patch.object(health, "adapter_for", return_value=adapter), \
                mock.patch.object(health, "_probe_media",
                                  return_value={"kind": "direct", "bytes": 65536}):
            row = health.probe_source(make_source(), deep=True)
        self.assertFalse(row["ok"])
        cover = row["stages"]["cover"]
        # 合成的通用 RuntimeError 不含结构/网络/HTTP 特征，按兜底口径落 dependency。
        self.assertEqual(cover["errorClass"], "dependency")
        self.assertEqual(row["errorClass"], "dependency", "行级分类应与失败环节一致")
        self.assertEqual(row["stages"]["search"]["errorClass"], "",
                         "成功环节 errorClass 应为空串")

    def test_adapter_exception_carries_error_class(self) -> None:
        """适配器对外抛出的异常边界上必须挂同一套四类 errorClass。"""
        adapter = FakeAdapter(make_source(), broken="detail")
        with self.assertRaises(Exception) as ctx:
            adapter.detail("https://fake.local/d/1")
        self.assertIn(ctx.exception.errorClass, ERROR_CLASSES)
        self.assertEqual(ctx.exception.errorClass, "dependency")


if __name__ == "__main__":
    unittest.main()
