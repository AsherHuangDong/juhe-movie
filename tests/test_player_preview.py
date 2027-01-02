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

    def test_landscape_frame_resizes_card(self) -> None:
        widget = SeekPreview()
        img = QImage(1280, 720, QImage.Format_RGB32)
        img.fill(0)
        widget.set_frame(img)
        self.assertEqual((widget.width(), widget.height()), (240, 135))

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
        self.plays = 0

    def playbackState(self):
        return self.state

    def pause(self) -> None:
        self.paused += 1
        self.state = QMediaPlayer.PausedState

    def play(self) -> None:
        self.plays += 1
        self.state = QMediaPlayer.PlayingState

    def setPosition(self, value: int) -> None:
        self.seeks.append(value)


class _PreviewTimer:
    def __init__(self) -> None:
        self.started = 0

    def start(self) -> None:
        self.started += 1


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


class PreviewRequestTest(unittest.TestCase):
    def test_uncached_seek_plays_until_frame_arrives(self) -> None:
        player = _PreviewPlayer()
        player.state = QMediaPlayer.PausedState
        page = SimpleNamespace(
            seek_preview=SimpleNamespace(isVisible=lambda: True, time_ms=lambda: 42_000),
            controls=SimpleNamespace(seek=SimpleNamespace(maximum=100_000)),
            _preview_playlist_url="",
            _preview_clip_url="",
            _preview_clip_start=0,
            _preview_clip_end=0,
            _preview_ready=True,
            _preview_waiting=False,
            _preview_player=player,
            _preview_target=0,
            _preview_expect=0,
            _preview_timeout=_PreviewTimer(),
        )
        PlayerPage._request_preview_frame(page)
        self.assertEqual(player.seeks, [42_000])
        self.assertEqual(player.plays, 1, "只暂停 seek 不会解码未缓存分片，必须短暂播放")
        self.assertEqual(page._preview_timeout.started, 1)


class _FilePlayer(_PreviewPlayer):
    def __init__(self) -> None:
        super().__init__()
        self.source_url = ""
        self.stopped = 0

    def stop(self) -> None:
        self.stopped += 1

    def setSource(self, url) -> None:
        self.source_url = url.toString()


class SegmentFilePreviewTest(unittest.TestCase):
    def test_segment_bytes_write_temp_file_and_seek_inside(self) -> None:
        player = _FilePlayer()
        page = SimpleNamespace(
            _preview_seg_token=7,
            _preview_seg_pending=3,
            _preview_temp_path="",
            _preview_seg_index=-1,
            _preview_seg_start=0,
            _preview_playlist_url="",
            _preview_target=1400,
            _preview_player=player,
            _preview_ready=False,
            _preview_expect=1,
            seek_preview=SimpleNamespace(isVisible=lambda: True),
        )
        PlayerPage._on_preview_segment(page, 7, (b"segment-bytes", 3, 1000, 3000))
        try:
            self.assertTrue(os.path.exists(page._preview_temp_path))
            with open(page._preview_temp_path, "rb") as fh:
                self.assertEqual(fh.read(), b"segment-bytes")
            self.assertEqual(page._preview_seg_index, 3)
            self.assertEqual(page._preview_ready, True)
            self.assertEqual(page._preview_expect, 400)
            self.assertIn("segment-3-7.mp4", player.source_url)
            self.assertEqual(player.seeks, [400])
            self.assertEqual(player.plays, 1)
        finally:
            if page._preview_temp_path and os.path.exists(page._preview_temp_path):
                os.remove(page._preview_temp_path)

    def test_loaded_temp_file_seeks_to_hover_offset(self) -> None:
        player = _PreviewPlayer()
        player.state = QMediaPlayer.PausedState
        page = SimpleNamespace(
            _preview_player=player,
            _preview_temp_path="segment.mp4",
            _preview_ready=False,
            _preview_waiting=False,
            _preview_expect=400,
            _preview_target=42_000,
        )
        PlayerPage._on_preview_status(page, QMediaPlayer.LoadedMedia)
        self.assertEqual(player.seeks, [400])
        self.assertEqual(player.plays, 1, "临时片段暂停时无法 seek 出帧")


class PreviewIndexTest(unittest.TestCase):
    def test_target_lands_on_150th_two_second_segment(self) -> None:
        from unittest.mock import patch
        from juhe.net import StreamServer
        state = SimpleNamespace(segments=[SimpleNamespace(duration=2.0) for _ in range(158)])
        with patch("juhe.net._hls_state_for_key", return_value=state):
            index, start = StreamServer.instance().preview_index("any", 300_863)
        self.assertEqual(index, 150)
        self.assertEqual(start, 300_000)


if __name__ == "__main__":
    unittest.main()
