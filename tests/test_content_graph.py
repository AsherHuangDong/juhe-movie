"""内容图谱 v2 的回归测试（不依赖网络和 GUI）。"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.content import ContentStore  # noqa: E402
from juhe.domain import Episode, Season, TitleDetail  # noqa: E402
from juhe.history import HistoryStore  # noqa: E402
from juhe import library  # noqa: E402


def _detail(title: str = "测试剧") -> TitleDetail:
    return TitleDetail(
        title=title, source_id="s1", source_name="源一", url="https://a.test/d/1",
        seasons=[
            Season("第一季", [Episode(1, "第1集", "https://a.test/1"), Episode(2, "第2集", "https://a.test/2")]),
            Season("第二季", [Episode(1, "第1集", "https://a.test/2-1")]),
        ],
    )


class ContentGraphTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.content = ContentStore(os.path.join(self.tmp.name, "content.db"))

    def tearDown(self) -> None:
        self.content.close()
        self.tmp.cleanup()

    def test_alias_and_episode_identity(self) -> None:
        wid = self.content.resolve_title("测试剧")
        self.content.bind_title(wid, "测试剧 别名", "s2", "https://b.test/d/1", 0.94)
        self.assertEqual(wid, self.content.match_title("测试剧 别名"))
        ref = self.content.resolve_episode("测试剧 别名", 2, 1, "s2", "https://b.test/2-1", "第1集")
        self.assertEqual(ref.work_id, wid)
        self.assertEqual(ref.season_no, 2)
        self.assertEqual(ref.episode_no, 1)
        self.assertTrue(ref.key.startswith(f"w{wid}|s2|e1"))
        self.assertEqual(ref.work_title, "测试剧")

    def test_merge_works(self) -> None:
        a = self.content.resolve_title("甲剧")
        b = self.content.resolve_title("乙剧")
        self.content.bind_title(a, "乙剧", "s2", "", 0.9)
        self.content.merge_works(b, a)
        self.assertEqual(a, self.content.match_title("乙剧"))
        self.assertIsNone(self.content.work(b))


class HistoryMigrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "history.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_old_schema_migrates_to_work_id(self) -> None:
        conn = sqlite3.connect(self.path)
        conn.executescript(
            """CREATE TABLE progress (
                key TEXT PRIMARY KEY,title_key TEXT NOT NULL,title TEXT NOT NULL,cover TEXT DEFAULT '',
                source_id TEXT DEFAULT '',source_name TEXT DEFAULT '',detail_url TEXT DEFAULT '',
                episode_url TEXT DEFAULT '',season_no INTEGER DEFAULT 1,season_name TEXT DEFAULT '',
                episode_no INTEGER DEFAULT 1,episode_name TEXT DEFAULT '',episode_index INTEGER DEFAULT 0,
                position_ms INTEGER DEFAULT 0,duration_ms INTEGER DEFAULT 0,finished INTEGER DEFAULT 0,
                updated_at REAL DEFAULT 0);"""
        )
        conn.execute(
            "INSERT INTO progress VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("旧剧|1|1", "旧剧", "旧剧", "", "s1", "源一", "https://a.test/d/1",
             "https://a.test/1", 1, "第一季", 1, "第1集", 0, 4000, 10000, 0, 100.0),
        )
        conn.commit()
        conn.close()

        store = HistoryStore(self.path)
        try:
            with store._db() as check:
                row = check.execute("SELECT * FROM progress").fetchone()
            self.assertGreater(int(row["work_id"]), 0)
            self.assertNotEqual(str(row["key"]), "旧剧|1|1")
            self.assertTrue(str(row["key"]).startswith("w"))
            self.assertEqual(store.resume_position(_detail("旧剧"), "s1", 0), 4000)
        finally:
            store.close()

    def test_save_and_resume_use_work_not_title(self) -> None:
        store = HistoryStore(self.path)
        try:
            detail = _detail()
            key = store.save(detail, "s1", 0, 5000, 10000)
            self.assertTrue(key and key.startswith("w"))
            self.assertEqual(store.resume_position(detail, "s1", 0), 5000)
            latest = store.latest_for_detail(detail)
            self.assertIsNotNone(latest)
            self.assertEqual(latest.episode_no, 1)

            # 换一个别名标题，同一部剧的进度仍然命中
            wid = store.content.match_title("测试剧")
            store.content.bind_title(wid, "测试剧 别名", "s2", "https://b.test/d/1", 0.94)
            alias_detail = _detail("测试剧 别名")
            self.assertEqual(store.resume_position(alias_detail, "s2", 0), 5000)
        finally:
            store.close()


class LibraryGraphTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.out = os.path.join(self.tmp.name, "downloads")
        self.updater = os.path.join(self.tmp.name, "updater")
        os.makedirs(self.out)
        os.makedirs(self.updater)
        for name in ("测试剧-01.mp4", "测试剧-02.mp4"):
            with open(os.path.join(self.out, name), "wb") as f:
                f.write(b"x")
        with open(os.path.join(self.updater, "watchlist.json"), "w", encoding="utf-8") as f:
            f.write('{"items":[{"id":"i1","name":"测试剧","season":1,"enabled":true,'
                    '"url":"https://a.test/d/1","source_id":"s1","have_upto":1}]}')
        with open(os.path.join(self.updater, "check_cache.json"), "w", encoding="utf-8") as f:
            f.write('{"items":{"i1|https://a.test/d/1|1":{"latest":5}}}')

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_updater_and_download_merge_by_work_id(self) -> None:
        store = ContentStore(os.path.join(self.tmp.name, "content.db"))
        try:
            rows = library.scan_series(self.out, self.updater, store)
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["latest_local"], 2)
            self.assertEqual(row["latest_source"], 5)
            self.assertGreater(int(row["work_id"]), 0)
            self.assertEqual(row["files"][0]["role"], "download")
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
