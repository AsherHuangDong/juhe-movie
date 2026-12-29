"""多源选择回归：详情展示最全集数，播放/下载优先最高清晰度。"""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.domain import Episode, Season, TitleDetail
from juhe.source_plan import (detail_quality, episode_at, group_by_source,
                              pick_episode_source, pick_primary, quality_height)


def _detail(sid: str, name: str, count: int, meta: str = "") -> TitleDetail:
    eps = [Episode(index=i, name=f"第{i}集", url=f"https://{sid}.test/{i}")
           for i in range(1, count + 1)]
    return TitleDetail(title="同一部剧", meta=meta, source_id=sid, source_name=name,
                       url=f"https://{sid}.test/detail", seasons=[Season("全部剧集", eps)])


class SourcePlanTest(unittest.TestCase):
    def test_quality_text(self) -> None:
        self.assertEqual(quality_height("1080x1920"), 1080)
        self.assertEqual(quality_height("1920x1080"), 1080)
        self.assertEqual(quality_height("480x852"), 480)
        self.assertEqual(quality_height("720P"), 720)
        self.assertEqual(quality_height("4K"), 2160)
        self.assertEqual(quality_height("共 3 集"), 0)
        self.assertEqual(detail_quality(_detail("a", "甲", 2, "1080x1920")), 1080)

    def test_primary_is_longest_not_highest_quality(self) -> None:
        short_hd = _detail("hd", "高清短版", 2)
        long_sd = _detail("sd", "标清全版", 3)
        primary = pick_primary([short_hd, long_sd], {"hd": 1080, "sd": 480})
        self.assertEqual(primary.source_id, "sd")
        self.assertEqual(len(primary.all_episodes), 3)

    def test_play_uses_highest_quality_source_that_has_episode(self) -> None:
        short_hd = _detail("hd", "高清短版", 2)
        long_sd = _detail("sd", "标清全版", 3)
        rows = [long_sd, short_hd]
        quality = {"hd": 1080, "sd": 480}
        first = pick_episode_source(rows, 1, 1, quality)
        third = pick_episode_source(rows, 1, 3, quality)
        self.assertEqual((first[0].source_id, first[1]), ("hd", 0))
        self.assertEqual((third[0].source_id, third[1]), ("sd", 2))

    def test_locked_episode_is_deprioritized(self) -> None:
        hd = _detail("hd", "高清短版", 1)
        sd = _detail("sd", "标清全版", 1)
        hd.all_episodes[0].locked = True
        hit = pick_episode_source([hd, sd], 1, 1, {"hd": 1080, "sd": 480})
        self.assertEqual(hit[0].source_id, "sd")

    def test_group_download_follows_per_episode_source(self) -> None:
        short_hd = _detail("hd", "高清短版", 2)
        long_sd = _detail("sd", "标清全版", 3)
        groups = group_by_source([short_hd, long_sd], [(1, 1), (1, 3)],
                                 {"hd": 1080, "sd": 480})
        self.assertEqual([e.index for e in groups["hd"]], [1])
        self.assertEqual([e.index for e in groups["sd"]], [3])

    def test_episode_at_uses_season_position(self) -> None:
        detail = _detail("a", "甲", 2)
        detail.seasons.append(Season("第二季", [
            Episode(index=1, name="第1集", url="https://a.test/s2/1")]))
        hit = episode_at(detail, 2, 1)
        self.assertIsNotNone(hit)
        self.assertEqual(hit[1], 2)
        self.assertEqual(hit[0].url, "https://a.test/s2/1")


if __name__ == "__main__":
    unittest.main()
