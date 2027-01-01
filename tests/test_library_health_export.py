"""片库体检清单导出的离线回归：CSV 列头、UTF-8 BOM 与 JSON 元信息。"""

from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe import library_health as lh  # noqa: E402


ISSUES = [
    {
        "id": "unreadable|C:\\media\\剧-2.mp4|2|0",
        "severity": "error",
        "kind": "unreadable",
        "title": "示例剧",
        "season": 1,
        "episode": 2,
        "path": r"C:\media\剧-2.mp4",
        "message": "无法读取这个文件",
        "evidence": "ffprobe 输出不是合法 JSON",
    },
    {
        "id": "episode_gap||0|1",
        "severity": "info",
        "kind": "episode_gap",
        "title": "示例剧",
        "season": 1,
        "episode": 0,
        "path": "",
        "message": "本地集数不连续，缺第 3 集",
        "evidence": "现有第 1–4 集中的 3 集",
    },
]


class HealthExportTest(unittest.TestCase):
    def test_csv_has_bom_columns_and_rows(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "health.csv")
            lh.export_issues(path, ISSUES)
            with open(path, "rb") as handle:
                self.assertTrue(handle.read(3) == b"\xef\xbb\xbf")
            with open(path, "r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(list(rows[0].keys()), list(lh._EXPORT_COLUMNS))
            self.assertEqual(rows[0]["级别"], "错误")
            self.assertEqual(rows[0]["集"], "2")
            self.assertEqual(rows[0]["文件路径"], r"C:\media\剧-2.mp4")
            self.assertEqual(rows[1]["集"], "")
            self.assertEqual(rows[1]["问题类型"], "episode_gap")

    def test_json_carries_summary_and_issues(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "health.json")
            report = {"generated_at": "2027-01-01 12:00:00",
                      "summary": {"error": 1, "warn": 0, "info": 1, "issues": 2}}
            lh.export_issues(path, ISSUES, report)
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            self.assertEqual(data["generated_at"], "2027-01-01 12:00:00")
            self.assertEqual(data["summary"]["issues"], 2)
            self.assertEqual(data["exported_count"], 2)
            self.assertEqual(data["issues"][0]["kind"], "unreadable")

    def test_unsupported_extension_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "health.txt")
            with self.assertRaises(ValueError):
                lh.export_issues(path, ISSUES)


if __name__ == "__main__":
    unittest.main()
