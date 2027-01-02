"""进度条悬浮帧预览：尺寸/方向、hover 信号与预览解码器状态机。"""

from __future__ import annotations

import os
import sys
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication

from juhe.ui.player import (PREVIEW_MAX_H, PREVIEW_MAX_W, PlayerPage, SeekBar, SeekPreview,
                            preview_box_size, video_orientation)

_APP = QApplication.instance() or QApplication([])


class PreviewGeometryTest(unittest.TestCase):
    def test_landscape_keeps_16_9(self) -> None:
        size = preview_box_size(1920, 1080)
        self.assertEqual((size.width(), size.height()), (PREVIEW_MAX_W, 135))

    def test_portrait_keeps_9_16_and_uses_height_limit(self) -> None:
        size = preview_box_size(1080, 1920)
        self.assertEqual((size.width(), size.height()), (112, PREVIEW_MAX_H))

    def test_square_and_invalid(self) -> None:
        self.assertEqual(preview_box_size(0, 0).width(), 160)
        square = preview_box_size(1000, 1000)
        self.assertEqual(square.width(), square.height())

    def test_orientation_threshold(self) -> None:
        self.assertEqual(video_orientation(1280, 720), "横屏")
        self.assertEqual(video_orientation(720, 1280), "竖屏")
        self.assertEqual(video_orientation(1000, 1000), "横屏")


class SeekPreviewWidgetTest(unittest.TestCase):
    def test_portrait_frame_resizes_card(self) -> None:
        widget = SeekPreview()
        img = QImage(720, 1280, QImage.Format_RGB32)
        img.fill(0)
        widget.set_frame(img)
        self.assertEqual((widget.width(), widget.height()), (112, 200))
        self.assertEqual(widget._orientation, "竖屏")

    def test_landscape_frame_resizes_card(self) -> None:
        widget = SeekPreview()
        img = QImage(1280, 720, QImage.Format_RGB32)
        img.fill(0)
        widget.set_frame(img)
        self.assertEqual((widget.width(), widget.height()), (240, 135))
        self.assertEqual(widget._orientation, "横屏")

    def test_unavailable_only_replaces_placeholder(self) -> None:
        widget = SeekPreview()
        widget.set_unavailable()
        self.assertEqual(widget._message, "预览不可用")
        img = QImage(1280, 720, QImage.Format_RGB32)
        img.fill(0)
        widget.set_frame(img)
        self.assertEqual(widget._message, "")
        widget.set_unavailable()
        self.assertEqual(widget._message, "", "已有帧时不应被超时文案覆盖")


class SeekBarHoverTest(unittest.TestCase):
    def setUp(self) -> None:
        self.bar = SeekBar()
        self.bar.resize(400, 22)
        self.bar.set_range(100_000)
        self.events = []
        self.ended = []
        self.bar.hoverAt.connect(lambda value, x: self.events.append((value, x)))
        self.bar.hoverEnded.connect(lambda: self.ended.append(True))

    def _move(self, x: int) -> None:
        ev = QMouseEvent(QEvent.MouseMove, QPointF(x, 10), QPointF(x, 10),
                         Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        self.bar.mouseMoveEvent(ev)

    def test_mouse_move_emits_time_and_x(self) -> None:
        self._move(200)
        self.assertTrue(self.events)
        self.assertEqual(self.events[-1][1], 200)
        self.assertGreater(self.events[-1][0], 40_000)
        self.assertLess(self.events[-1][0], 60_000)

    def test_leave_emits_hover_end(self) -> None:
        self.bar.leaveEvent(SimpleNamespace())
        self.assertEqual(self.ended, [True])

    def test_drag_keeps_emitting_for_preview(self) -> None:
        self.bar._drag = True
        self._move(300)
        self.assertTrue(self.events)
        self.assertEqual(self.bar.value, self.events[-1][0])


class _PreviewPlayer:
    def __init__(self) -> None:
        self.state = QMediaPlayer.PlayingState
        self.seeks = []
        self.paused = 0

    def playbackState(self):
        return self.state

    def pause(self) -> None:
        self.paused += 1
        self.state = QMediaPlayer.PausedState

    def setPosition(self, value: int) -> None:
        self.seeks.append(value)


class PreviewDecoderStateTest(unittest.TestCase):
    def test_loaded_media_pauses_and_seeks_to_hover_target(self) -> None:
        page = SimpleNamespace(
            _preview_player=_PreviewPlayer(),
            _preview_ready=False,
            _preview_waiting=True,
            _preview_target=42_000,
        )
        PlayerPage._on_preview_status(page, QMediaPlayer.LoadedMedia)
        self.assertTrue(page._preview_ready)
        self.assertFalse(page._preview_waiting)
        self.assertEqual(page._preview_player.paused, 1)
        self.assertEqual(page._preview_player.seeks, [42_000])

    def test_buffered_media_does_not_repeat_seek(self) -> None:
        page = SimpleNamespace(
            _preview_player=_PreviewPlayer(),
            _preview_ready=True,
            _preview_waiting=False,
            _preview_target=42_000,
        )
        PlayerPage._on_preview_status(page, QMediaPlayer.BufferedMedia)
        self.assertEqual(page._preview_player.seeks, [])

    def test_invalid_media_clears_ready(self) -> None:
        page = SimpleNamespace(
            _preview_player=_PreviewPlayer(),
            _preview_ready=True,
            _preview_waiting=True,
            _preview_target=42_000,
        )
        PlayerPage._on_preview_status(page, QMediaPlayer.InvalidMedia)
        self.assertFalse(page._preview_ready)
        self.assertFalse(page._preview_waiting)


if __name__ == "__main__":
    unittest.main()
