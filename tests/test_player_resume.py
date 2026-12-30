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
    def __init__(self, duration: int, state) -> None:
        self._duration = duration
        self._state = state
        self.seeks = []

    def duration(self) -> int:
        return self._duration

    def playbackState(self):
        return self._state

    def setPosition(self, value: int) -> None:
        self.seeks.append(value)


def _page(pending: int, *, exact: bool, loading: bool, state, duration: int = 438_392):
    return SimpleNamespace(
        _pending_seek=pending,
        _resume_exact=exact,
        _loading=loading,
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


if __name__ == "__main__":
    unittest.main()
