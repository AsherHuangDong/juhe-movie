"""换源续播回归：旧媒体 stop/loaded 信号不能把新片源的待恢复进度吃掉。"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import unittest
from types import SimpleNamespace

from PySide6.QtMultimedia import QMediaPlayer

from juhe.ui.player import PlayerPage


class _Toast:
    def __init__(self) -> None:
        self.messages = []

    def emit(self, text: str) -> None:
        self.messages.append(text)


class _Player:
    def __init__(self, duration: int, state, position: int = 0) -> None:
        self._duration = duration
        self._state = state
        self._position = position
        self.seeks = []

    def duration(self) -> int:
        return self._duration

    def position(self) -> int:
        return self._position

    def playbackState(self):
        return self._state

    def setPosition(self, value: int) -> None:
        self.seeks.append(value)


def _page(pending: int, *, exact: bool, loading: bool, state, duration: int = 438_392,
          index: int = 0):
    return SimpleNamespace(
        _pending_seek=pending,
        _resume_exact=exact,
        _loading=loading,
        _last_known_position=0,
        index=index,
        player=_Player(duration, state),
        toast=_Toast(),
    )


class PlayerResumeTest(unittest.TestCase):
    def test_skip_while_new_media_loading(self):
        page = _page(58_050, exact=True, loading=True, state=QMediaPlayer.StoppedState)
        PlayerPage._apply_pending_seek(page)
        self.assertEqual(page.player.seeks, [])
        self.assertEqual(page._pending_seek, 58_050)

    def test_skip_while_player_stopped(self):
        page = _page(58_050, exact=True, loading=False, state=QMediaPlayer.StoppedState)
        PlayerPage._apply_pending_seek(page)
        self.assertEqual(page.player.seeks, [])
        self.assertEqual(page._pending_seek, 58_050)

    def test_exact_source_switch_resumes_even_near_head(self):
        page = _page(1_500, exact=True, loading=False, state=QMediaPlayer.PlayingState)
        PlayerPage._apply_pending_seek(page)
        self.assertEqual(page.player.seeks, [1_500])
        self.assertEqual(page._pending_seek, 0)

    def test_plain_history_still_skips_tiny_offset(self):
        page = _page(1_500, exact=False, loading=False, state=QMediaPlayer.PlayingState)
        PlayerPage._apply_pending_seek(page)
        self.assertEqual(page.player.seeks, [])
        self.assertEqual(page._pending_seek, 0)


class PlayerSwitchSourceTest(unittest.TestCase):
    def test_failed_position_falls_back_and_episode_stays(self):
        """失败后播放器 position 归零时，换源仍用最近真实进度和当前集。"""
        episodes = [SimpleNamespace(index=i, name=f"第{i + 1}集") for i in range(10)]
        new_detail = SimpleNamespace(source_id="fake-b", all_episodes=episodes)
        captured = []
        page = SimpleNamespace(
            index=4,
            player=_Player(0, QMediaPlayer.StoppedState, position=0),
            _last_known_position=42_000,
            _pending_seek=0,
            variants=[],
            play_series=lambda detail, sid, **kw: captured.append((sid, kw)),
        )
        page._resume_position_for_switch = lambda: PlayerPage._resume_position_for_switch(page)
        PlayerPage._switch_alt_source(page, new_detail)

        self.assertEqual(page.index, 4, "换源不能改变当前选集")
        self.assertEqual(captured[0][0], "fake-b")
        self.assertEqual(captured[0][1]["start"], 4)
        self.assertLess(abs(captured[0][1]["resume_ms"] - 42_000), 2_000)

        # 新源起播后按精确进度 seek，差仍小于 2 秒。
        resumed = _page(42_000, exact=True, loading=False,
                        state=QMediaPlayer.PlayingState, index=4)
        PlayerPage._apply_pending_seek(resumed)
        self.assertEqual(len(resumed.player.seeks), 1)
        self.assertLess(abs(resumed.player.seeks[0] - 42_000), 2_000)
        self.assertEqual(resumed.index, 4)


if __name__ == "__main__":
    unittest.main()
