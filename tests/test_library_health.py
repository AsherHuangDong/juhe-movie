"""片库健康检查的离线回归：文件探针全部用假数据，不依赖 ffprobe。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe import library_health as lh  # noqa: E402


def _make(tmp: str, name: str, data: bytes = b"x") -> str:
    path = os.path.join(tmp, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


def _file(path: str, episode: int, role: str = "download") -> dict:
    return {"path": path, "name": os.path.basename(path),
            "size": os.path.getsize(path), "episode": episode, "role": role}


def _row(tmp: str, files: list[dict], latest: int = 4) -> dict:
    return {"title": "测试剧", "season": 1, "latest_local": latest,
            "latest_source": latest, "path": files[0]["path"] if files else "",
            "files": files}


def _probe(**kw) -> dict:
    data = {"ok": True, "duration": 60.0, "width": 1920, "height": 1080,
            "bit_rate": 3_000_000, "has_video": True, "has_audio": True, "error": ""}
    data.update(kw)
    return data


class LibraryHealthTest(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_probe = lh.probe_file

    def tearDown(self) -> None:
        lh.probe_file = self._orig_probe

    def test_clean_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = _make(tmp, "测试剧-1.mp4")
            lh.probe_file = lambda _p: _probe()
            self.assertEqual(lh.inspect_row(_row(tmp, [_file(p, 1)], 1))["issues"], [])

    def test_missing_file_is_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            row = _row(tmp, [{"path": os.path.join(tmp, "不存在.mp4"), "name": "不存在.mp4",
                              "size": 0, "episode": 1, "role": "download"}], 1)
            issues = lh.inspect_row(row)["issues"]
            self.assertTrue(any(x["kind"] == "missing_file" and x["severity"] == "error"
                                for x in issues))

    def test_low_quality_and_outlier_and_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            files = [
                _file(_make(tmp, "测试剧-1.mp4"), 1),
                _file(_make(tmp, "测试剧-2.mp4"), 2),
                _file(_make(tmp, "测试剧-3.mp4"), 3),
                _file(_make(tmp, "测试剧-4-1080p.mp4"), 4),
                _file(_make(tmp, "测试剧-1-副本.mp4"), 1),
            ]
            def fake(path: str) -> dict:
                if "副本" in path:
                    return _probe()
                if "1080p" in path:
                    return _probe(width=640, height=360, duration=300.0)
                return _probe()
            lh.probe_file = fake
            issues = lh.inspect_row(_row(tmp, files, 4))["issues"]
            kinds = {x["kind"] for x in issues}
            self.assertIn("fake_hd", kinds)
            self.assertIn("duration_outlier", kinds)
            self.assertIn("duplicate", kinds)
            self.assertNotIn("low_resolution", kinds)
            outlier = next(x for x in issues if x["kind"] == "duration_outlier")
            self.assertEqual(outlier["episode"], 4)

    def test_range_filename_matches_latest_episode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = _make(tmp, "测试剧-1-2.mp4")
            lh.probe_file = lambda _p: _probe()
            issues = lh.inspect_row(_row(tmp, [_file(p, 2)], 2))["issues"]
            self.assertFalse(any(x["kind"] == "episode_mismatch" for x in issues))

    def test_range_file_does_not_trigger_duration_outlier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            files = [
                _file(_make(tmp, "测试剧-1.mp4"), 1),
                _file(_make(tmp, "测试剧-2.mp4"), 2),
                _file(_make(tmp, "测试剧-3-10.mp4"), 10),
            ]
            def fake(path: str) -> dict:
                return _probe(duration=600.0 if "3-10" in path else 60.0)
            lh.probe_file = fake
            issues = lh.inspect_row(_row(tmp, files, 10))["issues"]
            self.assertFalse(any(x["kind"] == "duration_outlier" for x in issues))

    def test_single_episode_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = _make(tmp, "测试剧-1.mp4")
            lh.probe_file = lambda _p: _probe()
            issues = lh.inspect_row(_row(tmp, [_file(p, 2)], 2))["issues"]
            self.assertTrue(any(x["kind"] == "episode_mismatch" for x in issues))

    def test_cache_hit_and_invalidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = _make(tmp, "测试剧-1.mp4", b"a" * 100)
            calls = []
            def fake(path: str) -> dict:
                calls.append(path)
                return _probe()
            lh.probe_file = fake
            cache = lh.HealthCache(os.path.join(tmp, "health.json"))
            row = _row(tmp, [_file(p, 1)], 1)
            lh.inspect_row(row, cache)
            lh.inspect_row(row, cache)
            self.assertEqual(len(calls), 1)
            with open(p, "ab") as f:
                f.write(b"b")
            lh.inspect_row(_row(tmp, [_file(p, 1)], 1), cache)
            self.assertEqual(len(calls), 2)

    def test_scan_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = _make(tmp, "测试剧-1.mp4")
            lh.probe_file = lambda _p: _probe(has_audio=False)
            report = lh.scan_library_health([_row(tmp, [_file(p, 1)], 1)],
                                            lh.HealthCache(os.path.join(tmp, "h.json")))
            self.assertEqual(report["summary"]["warn"], 1)
            self.assertEqual(report["summary"]["issues"], 1)
            self.assertEqual(report["checked_files"], 1)


if __name__ == "__main__":
    unittest.main()
