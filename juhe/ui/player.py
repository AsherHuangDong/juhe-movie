"""播放页：全自绘播放器（悬浮控制条 / 选集侧栏 / 真全屏）。

设计约束：
- 不依赖网页容器，画面由 `QVideoWidget` 出，控件全部 Qt 自绘；
- 全屏时视频独占整屏：侧栏、顶部信息条、应用侧边栏全部隐藏，控制条浮在画面上并自动隐藏；
- 线路切换 = 重新解析（适配器可把分辨率档位映射成线路）。
"""

from __future__ import annotations

import html
import json
import os
import re
import tempfile
import time
from typing import List, Optional

from PySide6.QtCore import (QEvent, QPoint, QRect, QSize, QSizeF, Qt, QTimer, QUrl, Signal)
from PySide6.QtGui import (QColor, QFont, QKeySequence, QLinearGradient, QPainter,
                          QPainterPath, QPen, QPixmap, QShortcut)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea,
                               QSizePolicy, QSlider, QToolButton, QVBoxLayout, QWidget)

from ..config import PLAYBACK_FILE
from ..domain import CatalogItem, Episode, PlaySpec, PreviewAsset, Season, TitleDetail
from ..history import HistoryStore, format_clock, normalize_title
from ..net import StreamServer
from ..playback import ResolveCache
from .async_task import run_async
from .error_view import incident, log_link_html
from .theme import C
from .widgets import link_icon

SPEEDS = [("0.5x", 0.5), ("0.75x", 0.75), ("1.0x", 1.0), ("1.25x", 1.25),
          ("1.5x", 1.5), ("2.0x", 2.0)]


def _load_playback_prefs() -> dict:
    try:
        with open(PLAYBACK_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_playback_pref(title: str, source_id: str) -> None:
    """记住每个作品上次成功出首帧的片源，下次播放失败时优先列它。"""
    key = normalize_title(title)
    if not key or not source_id:
        return
    data = _load_playback_prefs()
    works = data.get("works")
    if not isinstance(works, dict):
        works = {}
    works[key] = str(source_id)
    data["works"] = works
    try:
        tmp = PLAYBACK_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, PLAYBACK_FILE)
    except Exception:  # noqa: BLE001
        pass


def _last_good_source(title: str) -> str:
    works = _load_playback_prefs().get("works") or {}
    return str(works.get(normalize_title(title)) or "")


def episode_caption(title: str, ep: Episode) -> str:
    """顶部副标题只保留“第 N 集 + 真正的集标题”，去掉重复。

    部分源返回的集标题会带作品名和/或再一次“第 N 集”，甚至带换行：
    `第 17 集 · 妈妈…… 第17集`。顶部已经显示作品名，再原样拼接就会重复。
    这里统一折叠空白、去掉首尾的集号与作品名，标题为空时只显示集号。
    """
    index = max(1, int(ep.index or 1))
    name = " ".join(str(ep.name or "").split())
    name = re.sub(r"^第\s*\d+\s*集\s*(?:[：:·.\-—|]\s*)?", "", name)
    name = re.sub(r"\s*第\s*\d+\s*集\s*$", "", name)

    work = " ".join(str(title or "").split())
    if work and name:
        # 只有作品名是完整前缀/后缀时才剥离，避免把“妈妈”误从“妈妈的秘密”里删掉。
        for _ in range(2):
            if name == work:
                name = ""
                break
            if name.startswith(work) and (len(name) == len(work) or name[len(work)] in " \t:：·.-—|"):
                name = name[len(work):]
            elif name.endswith(work) and (len(name) == len(work) or name[-len(work) - 1] in " \t:：·.-—|"):
                name = name[:-len(work)]
        name = re.sub(r"^[\s：:·.\-—|]+|[\s：:·.\-—|]+$", "", name)
    name = re.sub(r"^第\s*\d+\s*集\s*(?:[：:·.\-—|]\s*)?", "", name)
    name = re.sub(r"\s*第\s*\d+\s*集\s*$", "", name)
    name = " ".join(name.split())
    prefix = f"第 {index} 集"
    return f"{prefix} · {name}" if name else prefix


class VideoCanvas(QWidget):
    """自绘视频画布：QVideoSink 收帧，QPainter 绘制，控件可稳定叠加在画面之上。

    不用 QVideoWidget / QGraphicsView 的原因：两者在 Windows 上会占独立原生表面，
    悬浮控制条会被视频盖住（这正是旧版“控件看不见/样式丑”的根因）。
    """

    frameReady = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background:#000000;")
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setMouseTracking(True)
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self._on_frame)
        self._image = None
        self._accept_frames = False
        self._first_frame = True

    def clear(self) -> None:
        """换集/换源时立刻清掉旧画面，避免解析期间还显示上一集首帧。"""
        self._image = None
        self._accept_frames = False
        self._first_frame = True
        self.update()

    def arm(self) -> None:
        """重新接上新视频输出后才接收帧，防止旧 sink 的尾帧漏进来。"""
        self._accept_frames = True
        self._first_frame = True

    def frame_size(self) -> QSize:
        img = self._image
        if img is None or img.isNull():
            return QSize()
        return QSize(img.width(), img.height())

    def orientation(self) -> str:
        size = self.frame_size()
        if not size.isValid():
            return "横屏"
        return video_orientation(size.width(), size.height())

    def _on_frame(self, frame) -> None:
        if not self._accept_frames or not frame.isValid():
            return
        img = frame.toImage()
        if img.isNull():
            return
        self._image = img
        self.update()
        if self._first_frame:
            self._first_frame = False
            self.frameReady.emit()

    def paintEvent(self, ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#000000"))
        img = self._image
        if img is None or img.isNull():
            p.end()
            return
        w, h = self.width(), self.height()
        iw, ih = img.width(), img.height()
        if not iw or not ih:
            p.end()
            return
        scale = min(w / iw, h / ih)
        tw, th = int(iw * scale), int(ih * scale)
        target = QRect((w - tw) // 2, (h - th) // 2, tw, th)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawImage(target, img)
        p.end()


def fmt_ms(ms: int) -> str:
    ms = max(0, int(ms or 0))
    sec = ms // 1000
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# 进度条悬浮预览：横屏限宽、竖屏限高，两种方向都保持原片比例。
PREVIEW_MAX_W = 240
PREVIEW_MAX_H = 200


def preview_box_size(iw: int, ih: int, max_w: int = PREVIEW_MAX_W,
                     max_h: int = PREVIEW_MAX_H) -> QSize:
    """按视频帧实际宽高算出预览卡尺寸；竖屏不会被拉成横条。"""
    iw, ih = int(iw or 0), int(ih or 0)
    if iw <= 0 or ih <= 0:
        return QSize(160, 90)
    scale = min(float(max_w) / iw, float(max_h) / ih)
    return QSize(max(56, int(round(iw * scale))), max(32, int(round(ih * scale))))


def video_orientation(iw: int, ih: int) -> str:
    return "竖屏" if int(ih or 0) > int(iw or 0) else "横屏"


class SeekPreview(QWidget):
    """进度条上方的当前帧预览卡：圆角画面 + 时间标签。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._image = None
        self._time = 0
        self._has_frame = False
        self._message = "正在取帧…"
        self.setFixedSize(160, 90)
        self.hide()

    def set_time(self, ms: int) -> None:
        self._time = max(0, int(ms or 0))
        self.update()

    def time_ms(self) -> int:
        return self._time

    def set_placeholder(self, size: QSize) -> None:
        """还没取到帧时先按正片方向占位，避免预览卡忽大忽小。"""
        if size and size.isValid() and size != self.size():
            self.setFixedSize(size)
        if self._has_frame:
            self._image = None
            self._has_frame = False
        self._message = "正在取帧…"
        self.update()

    def set_frame(self, image) -> None:
        if image is None or image.isNull():
            return
        size = preview_box_size(image.width(), image.height())
        if size != self.size():
            self.setFixedSize(size)
        self._image = image
        self._has_frame = True
        self._message = ""
        self.update()

    def set_unavailable(self) -> None:
        if not self._has_frame:
            self._message = "预览不可用"
            self.update()

    def clear_frame(self) -> None:
        self._image = None
        self._has_frame = False
        self._message = "正在取帧…"
        self.update()

    def paintEvent(self, ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        outer = self.rect().adjusted(0, 0, -1, -1)
        body = outer.adjusted(4, 4, -4, -4)
        if body.width() <= 2 or body.height() <= 2:
            p.end()
            return

        # 阴影 + 底板
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 110))
        p.drawRoundedRect(body.translated(0, 3), 9, 9)
        p.setBrush(QColor(6, 8, 12, 238))

        clip = QPainterPath()
        clip.addRoundedRect(body, 8, 8)
        p.setClipPath(clip)
        p.fillRect(body, QColor(6, 8, 12, 238))

        if self._image is not None and not self._image.isNull():
            iw, ih = self._image.width(), self._image.height()
            if iw > 0 and ih > 0:
                scale = min(body.width() / iw, body.height() / ih)
                tw, th = max(1, int(iw * scale)), max(1, int(ih * scale))
                target = QRect(body.x() + (body.width() - tw) // 2,
                               body.y() + (body.height() - th) // 2, tw, th)
                p.drawImage(target, self._image)
        else:
            p.setPen(QColor(210, 220, 235, 190))
            f = p.font()
            f.setPixelSize(12)
            p.setFont(f)
            p.drawText(body, Qt.AlignCenter, self._message or "正在取帧…")
        p.setClipping(False)

        # 时间标签：贴着预览卡左下角，和 B 站一致。
        label = fmt_ms(self._time)
        f = p.font()
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(label) + 12
        th = fm.height() + 2
        tag = QRect(body.x() + 6, body.bottom() - th - 5, tw, th)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 190))
        p.drawRoundedRect(tag, 5, 5)
        p.setPen(QColor("#ffffff"))
        p.drawText(tag, Qt.AlignCenter, label)

        p.setPen(QPen(QColor(255, 255, 255, 55), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(body, 8, 8)
        p.end()


class CenterAction(QWidget):
    """画面中央的播放/暂停/加载图标；鼠标事件透传给画布。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(92, 92)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._mode = "play"
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._tick)

    def set_mode(self, mode: str) -> None:
        if mode == self._mode:
            return
        self._mode = mode
        if mode == "loading":
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _tick(self) -> None:
        self._angle = (self._angle + 18) % 360
        self.update()

    def paintEvent(self, ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        cx, cy = w / 2, h / 2
        r = min(w, h) / 2 - 4
        p.setPen(QPen(QColor(255, 255, 255, 42), 1))
        p.setBrush(QColor(10, 12, 18, 196))
        p.drawEllipse(QRect(int(cx - r), int(cy - r), int(r * 2), int(r * 2)))

        if self._mode == "loading":
            arc = QRect(int(cx - r * 0.52), int(cy - r * 0.52), int(r * 1.04), int(r * 1.04))
            p.setPen(QPen(QColor("#6b92ff"), 4))
            p.drawArc(arc, -self._angle * 16, 260 * 16)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#ffffff"))
            if self._mode == "play":
                tri = QPainterPath()
                tri.moveTo(cx - r * 0.28, cy - r * 0.42)
                tri.lineTo(cx + r * 0.46, cy)
                tri.lineTo(cx - r * 0.28, cy + r * 0.42)
                p.drawPath(tri)
            else:
                bw, bh = r * 0.24, r * 0.92
                p.drawRoundedRect(QRect(int(cx - r * 0.36), int(cy - bh / 2), int(bw), int(bh)), 2, 2)
                p.drawRoundedRect(QRect(int(cx + r * 0.12), int(cy - bh / 2), int(bw), int(bh)), 2, 2)
        p.end()


# --------------------------------------------------------------------------- 自绘控件
class IconButton(QAbstractButton):
    """矢量图标按钮：QPainter 画线，不依赖字体/emoji，DPI 变化不失真。"""

    def __init__(self, kind: str, tip: str = "", size: int = 36, parent=None) -> None:
        super().__init__(parent)
        self.kind = kind
        self._hover = False
        self._on = False
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)

    def set_on(self, on: bool) -> None:
        self._on = bool(on)
        self.update()

    def enterEvent(self, ev) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = self.rect().adjusted(0, 0, -1, -1)
        if self._hover or self.isDown():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 38 if self.isDown() else 24))
            p.drawRoundedRect(r, 8, 8)
        col = QColor("#ffffff") if (self._hover or self._on) else QColor(214, 221, 233, 220)
        p.setPen(QPen(col, 2))
        p.setBrush(Qt.NoBrush)
        w, h = self.width(), self.height()
        cx, cy = w / 2, h / 2
        s = min(w, h) * 0.5
        k = self.kind

        if k in ("play", "pause"):
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            if k == "play":
                tri = QPainterPath()
                tri.moveTo(cx - s * 0.42, cy - s * 0.62)
                tri.lineTo(cx + s * 0.66, cy)
                tri.lineTo(cx - s * 0.42, cy + s * 0.62)
                p.drawPath(tri)
            else:
                bw, bh = s * 0.26, s * 1.28
                p.drawRoundedRect(QRect(int(cx - s * 0.42), int(cy - bh / 2), int(bw), int(bh)), 2, 2)
                p.drawRoundedRect(QRect(int(cx + s * 0.16), int(cy - bh / 2), int(bw), int(bh)), 2, 2)
        elif k in ("prev", "next"):
            d = -1 if k == "prev" else 1
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            tri = QPainterPath()
            tri.moveTo(cx - d * s * 0.55, cy - s * 0.55)
            tri.lineTo(cx + d * s * 0.18, cy)
            tri.lineTo(cx - d * s * 0.55, cy + s * 0.55)
            p.drawPath(tri)
            p.drawRect(QRect(int(cx + d * s * 0.3) - 1, int(cy - s * 0.6), 3, int(s * 1.2)))
        elif k in ("back10", "fwd10"):
            d = -1 if k == "back10" else 1
            rect = QRect(int(cx - s * 0.62), int(cy - s * 0.62), int(s * 1.24), int(s * 1.24))
            start = 60 if d > 0 else 120
            span = -300 if d > 0 else 300
            p.drawArc(rect, start * 16, span * 16)
            # 箭头
            tip = QPoint(int(cx + d * s * 0.62), int(cy - s * 0.05))
            path = QPainterPath()
            path.moveTo(tip)
            path.lineTo(tip.x() - d * 9, tip.y() - 7)
            path.lineTo(tip.x() - d * 9, tip.y() + 7)
            p.setBrush(col)
            p.drawPath(path)
            p.setBrush(Qt.NoBrush)
            f = QFont(self.font())
            f.setPointSize(7)
            f.setBold(True)
            p.setFont(f)
            p.drawText(rect, Qt.AlignCenter, "10")
        elif k in ("volume", "mute"):
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            spk = QPainterPath()
            spk.moveTo(cx - s * 0.55, cy - s * 0.22)
            spk.lineTo(cx - s * 0.2, cy - s * 0.22)
            spk.lineTo(cx + s * 0.15, cy - s * 0.58)
            spk.lineTo(cx + s * 0.15, cy + s * 0.58)
            spk.lineTo(cx - s * 0.2, cy + s * 0.22)
            spk.lineTo(cx - s * 0.55, cy + s * 0.22)
            spk.closeSubpath()
            p.drawPath(spk)
            p.setPen(QPen(col, 2))
            if k == "mute":
                p.drawLine(int(cx + s * 0.32), int(cy - s * 0.24), int(cx + s * 0.62), int(cy + s * 0.24))
                p.drawLine(int(cx + s * 0.62), int(cy - s * 0.24), int(cx + s * 0.32), int(cy + s * 0.24))
            else:
                p.drawArc(QRect(int(cx - s * 0.05), int(cy - s * 0.4), int(s * 0.55), int(s * 0.8)), -70 * 16, 140 * 16)
                p.drawArc(QRect(int(cx - s * 0.2), int(cy - s * 0.6), int(s * 0.9), int(s * 1.2)), -70 * 16, 140 * 16)
        elif k in ("fullscreen", "fullscreen_exit"):
            d = 1 if k == "fullscreen" else -1
            L = s * 0.9
            for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                ax, ay = cx + sx * s * 0.7, cy + sy * s * 0.7
                p.drawLine(int(ax), int(ay), int(ax - sx * L * 0.55), int(ay))
                p.drawLine(int(ax), int(ay), int(ax), int(ay - sy * L * 0.55))
        elif k == "list":
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            for i in (-1, 0, 1):
                y = int(cy + i * s * 0.42)
                p.drawRect(QRect(int(cx - s * 0.72), y, 4, 4))
                p.drawRoundedRect(QRect(int(cx - s * 0.42), y + 1, int(s * 1.15), 3), 1, 1)
        elif k == "download":
            p.drawLine(int(cx), int(cy - s * 0.55), int(cx), int(cy + s * 0.18))
            p.setBrush(col)
            path = QPainterPath()
            path.moveTo(int(cx - s * 0.3), int(cy + s * 0.12))
            path.lineTo(int(cx), int(cy + s * 0.52))
            path.lineTo(int(cx + s * 0.3), int(cy + s * 0.12))
            p.drawPath(path)
            p.setBrush(Qt.NoBrush)
            p.drawLine(int(cx - s * 0.55), int(cy + s * 0.7), int(cx + s * 0.55), int(cy + s * 0.7))
        elif k == "close":
            p.drawLine(int(cx - s * 0.45), int(cy - s * 0.45), int(cx + s * 0.45), int(cy + s * 0.45))
            p.drawLine(int(cx + s * 0.45), int(cy - s * 0.45), int(cx - s * 0.45), int(cy + s * 0.45))
        elif k == "back":
            p.drawLine(int(cx + s * 0.5), int(cy), int(cx - s * 0.45), int(cy))
            p.setBrush(col)
            path = QPainterPath()
            path.moveTo(int(cx - s * 0.5), int(cy))
            path.lineTo(int(cx - s * 0.1), int(cy - s * 0.34))
            path.lineTo(int(cx - s * 0.1), int(cy + s * 0.34))
            p.drawPath(path)
        p.end()


class SeekBar(QWidget):
    """进度条：点哪跳哪、拖动时显示目标时间。"""

    seeked = Signal(int)
    scrubbing = Signal(bool)
    hoverAt = Signal(int, int)
    hoverEnded = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(22)
        self.setCursor(Qt.PointingHandCursor)
        self.maximum = 0
        self.value = 0
        self.buffered: List[tuple[int, int]] = []
        self._drag = False
        self._hover = False
        self.setMouseTracking(True)

    def set_range(self, maximum: int) -> None:
        self.maximum = max(0, int(maximum or 0))
        self.buffered = [(max(0, min(a, self.maximum)), max(0, min(b, self.maximum)))
                         for a, b in self.buffered if b > 0 and a < self.maximum]
        self.update()

    def set_buffered(self, ranges: List[tuple[int, int]]) -> None:
        """传入已缓存的时间区间（毫秒），画在播放进度前方作为预加载条。"""
        if self.maximum <= 0:
            self.buffered = []
            self.update()
            return
        cleaned: List[tuple[int, int]] = []
        for a, b in ranges:
            a = max(0, min(int(a), self.maximum))
            b = max(0, min(int(b), self.maximum))
            if b > a:
                cleaned.append((a, b))
        self.buffered = cleaned
        self.update()

    def set_value(self, value: int) -> None:
        if self._drag:
            return
        self.value = max(0, min(int(value or 0), self.maximum))
        self.update()

    def _x_to_value(self, x: float) -> int:
        if self.maximum <= 0:
            return 0
        left, right = 6, self.width() - 6
        ratio = max(0.0, min(1.0, (x - left) / max(1, right - left)))
        return int(self.maximum * ratio)

    def _ratio(self) -> float:
        return (self.value / self.maximum) if self.maximum else 0.0

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if ev.button() == Qt.LeftButton and self.maximum > 0:
            self._drag = True
            self._hover = True
            self.value = self._x_to_value(ev.position().x())
            self.scrubbing.emit(True)
            self.hoverAt.emit(self.value, int(ev.position().x()))
            self.update()

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        self._hover = True
        if self._drag:
            self.value = self._x_to_value(ev.position().x())
            if self.maximum > 0:
                self.hoverAt.emit(self.value, int(ev.position().x()))
        elif self.maximum > 0:
            self.hoverAt.emit(self._x_to_value(ev.position().x()), int(ev.position().x()))
        self.update()

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self._hover = False
        # 拖动时 Qt 会保持鼠标抓取，即使指针移出进度条也不该把预览收掉。
        if not self._drag:
            self.hoverEnded.emit()
        self.update()

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if self._drag and ev.button() == Qt.LeftButton:
            self._drag = False
            self.value = self._x_to_value(ev.position().x())
            self.scrubbing.emit(False)
            self.seeked.emit(self.value)
            if not self.rect().contains(ev.position().toPoint()):
                self.hoverEnded.emit()
            self.update()

    def paintEvent(self, ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        left, right = 6, self.width() - 6
        y = self.height() / 2
        hgt = 4 if not (self._hover or self._drag) else 6
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 40))
        p.drawRoundedRect(QRect(left, int(y - hgt / 2), right - left, hgt), hgt / 2, hgt / 2)

        # 预加载/已缓存区间：浅蓝灰，位于播放进度后面，类似 B 站缓冲条。
        if self.buffered:
            span = max(1, right - left)
            p.setBrush(QColor(126, 154, 197, 120))
            for a, b in self.buffered:
                x0 = left + int(span * a / self.maximum)
                x1 = left + int(span * b / self.maximum)
                if x1 > x0:
                    p.drawRoundedRect(QRect(x0, int(y - hgt / 2), x1 - x0, hgt), hgt / 2, hgt / 2)

        w = int((right - left) * self._ratio())
        if w > 0:
            grad = QLinearGradient(left, 0, right, 0)
            grad.setColorAt(0, QColor(C["accent"]))
            grad.setColorAt(1, QColor(C["accent_hi"]))
            p.setBrush(grad)
            p.drawRoundedRect(QRect(left, int(y - hgt / 2), w, hgt), hgt / 2, hgt / 2)
        if self._hover or self._drag:
            p.setBrush(QColor("#ffffff"))
            p.drawEllipse(QPoint(int(left + w), int(y)), 6, 6)
        if self._drag and self.maximum:
            txt = f"{fmt_ms(self.value)} / {fmt_ms(self.maximum)}"
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(txt) + 16
            bx = max(4, min(int(left + w - tw / 2), self.width() - tw - 4))
            p.setBrush(QColor(0, 0, 0, 190))
            p.drawRoundedRect(QRect(bx, 0, tw, 20), 6, 6)
            p.setPen(QColor("#ffffff"))
            p.drawText(QRect(bx, 0, tw, 20), Qt.AlignCenter, txt)
        p.end()


class LineSelector(QPushButton):
    """控制条线路/清晰度选择器。

    用按钮 + 向上弹出的菜单，而不是原生 QComboBox：原生下拉在窗口底部会向下
    压到状态栏，而且再次点击选择器时不会稳定收起。这里统一成“点击展开、再次
    点击收起”，菜单始终贴着按钮上沿往上长。
    """

    currentIndexChanged = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__("默认线路  ▾", parent)
        self.setObjectName("LineSelector")
        self.setFixedSize(92, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("线路 / 清晰度")
        self.setStyleSheet(
            "QPushButton#LineSelector{background:rgba(255,255,255,0.08);color:#e8ecf4;"
            "border:1px solid rgba(255,255,255,0.14);border-radius:6px;padding:0 8px;"
            "font-size:12px;text-align:left;}"
            "QPushButton#LineSelector:hover{border-color:#4d7cff;color:#fff;}")
        self._items: List[str] = []
        self._index = -1
        self._menu_closed_at = 0.0
        self.menu = QMenu(self)
        self.menu.setAttribute(Qt.WA_NoMouseReplay, True)
        self.menu.setStyleSheet(
            "QMenu{background:#171b23;color:#e8ecf4;border:1px solid #262c38;padding:4px;}"
            "QMenu::item{padding:6px 20px;border-radius:4px;}"
            "QMenu::item:selected{background:#22304f;}")
        self.menu.aboutToHide.connect(self._on_menu_hidden)
        self.clicked.connect(self._toggle_menu)

    def _sync_text(self) -> None:
        label = self._items[self._index] if 0 <= self._index < len(self._items) else "线路"
        if len(label) > 7:
            label = label[:6] + "…"
        self.setText(f"{label}  ▾")

    def clear(self) -> None:
        self.menu.hide()
        self.menu.clear()
        self._items = []
        self._index = -1
        self._sync_text()

    def addItem(self, text: str, data=None) -> None:  # noqa: N802 - 兼容 QComboBox 调用
        self._items.append(str(text))
        if self._index < 0:
            self._index = 0
            self._sync_text()

    def count(self) -> int:
        return len(self._items)

    def currentIndex(self) -> int:  # noqa: N802
        return self._index

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        index = int(index)
        if not 0 <= index < len(self._items):
            return
        old = self._index
        self._index = index
        self._sync_text()
        if index != old and not self.signalsBlocked():
            self.currentIndexChanged.emit(index)

    def _build_menu(self) -> None:
        self.menu.clear()
        for i, label in enumerate(self._items):
            act = self.menu.addAction(label)
            act.triggered.connect(lambda _checked=False, idx=i: self._choose(idx))

    def _choose(self, index: int) -> None:
        self.menu.hide()
        self.setCurrentIndex(index)

    def _on_menu_hidden(self) -> None:
        # 点击按钮关闭 QMenu 时，Qt 可能把同一次鼠标点击重放给按钮，
        # 导致 clicked 立刻又把菜单重新打开；记录时间窗用于吞掉这次重放。
        self._menu_closed_at = time.monotonic()

    def _toggle_menu(self) -> None:
        # 同一次点击刚关掉菜单后，忽略紧随其后的重放 click，保证是“关”而不是“关完又开”。
        if time.monotonic() - self._menu_closed_at < 0.3:
            self._menu_closed_at = 0.0
            return
        if self.menu.isVisible():
            self.menu.hide()
            return
        if not self._items:
            return
        self._build_menu()
        self.menu.adjustSize()
        height = self.menu.sizeHint().height()
        pos = self.mapToGlobal(QPoint(0, -height - 4))
        screen = self.screen().availableGeometry()
        # 控制条贴着窗口底部，正常情况一定有空间向上展开；极端小屏才回退向下。
        if pos.y() < screen.top():
            pos = self.mapToGlobal(QPoint(0, self.height() + 4))
        self.menu.popup(pos)


class PlayerControls(QFrame):
    playToggled = Signal()
    skip = Signal(int)
    seeked = Signal(int)
    volumeChanged = Signal(int)
    speedChanged = Signal(float)
    fullscreenToggled = Signal()
    nextEpisode = Signal()
    prevEpisode = Signal()
    downloadClicked = Signal()
    listToggled = Signal()
    hoverChanged = Signal(bool)
    interactionStarted = Signal()
    interactionEnded = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PlayerControls")
        self.setStyleSheet(
            f"QFrame#PlayerControls{{background:rgba(9,11,15,0.90);border-top:1px solid rgba(255,255,255,0.10);}}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 8, 16, 8)
        outer.setSpacing(2)

        self.seek = SeekBar()
        self.seek.seeked.connect(self.seeked.emit)
        outer.addWidget(self.seek)

        row = QHBoxLayout()
        row.setSpacing(2)
        self.btn_prev = IconButton("prev", "上一集")
        self.btn_prev.clicked.connect(self.prevEpisode.emit)
        self.btn_back10 = IconButton("back10", "后退 10 秒")
        self.btn_back10.clicked.connect(lambda: self.skip.emit(-10_000))
        self.btn_play = IconButton("play", "播放/暂停（空格）", 42)
        self.btn_play.clicked.connect(self.playToggled.emit)
        self.btn_fwd10 = IconButton("fwd10", "前进 10 秒")
        self.btn_fwd10.clicked.connect(lambda: self.skip.emit(10_000))
        self.btn_next = IconButton("next", "下一集")
        self.btn_next.clicked.connect(self.nextEpisode.emit)

        self.time = QLabel("00:00 / 00:00")
        self.time.setStyleSheet("color:#c9d2e2; font-size:12px; background:transparent;")

        for w in (self.btn_prev, self.btn_back10, self.btn_play, self.btn_fwd10,
                  self.btn_next, self.time):
            row.addWidget(w)
        row.addStretch(1)

        self.line_box = LineSelector()
        self.line_box.menu.aboutToShow.connect(self.interactionStarted.emit)
        self.line_box.menu.aboutToHide.connect(self.interactionEnded.emit)

        self.btn_speed = QPushButton("1.0x")
        self.btn_speed.setObjectName("SpeedBtn")
        self.btn_speed.setFixedSize(54, 28)
        self.btn_speed.setCursor(Qt.PointingHandCursor)
        self.btn_speed.setStyleSheet(
            "QPushButton#SpeedBtn{background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.12);"
            "border-radius:6px;color:#e8ecf4;font-size:12px;padding:0;}"
            "QPushButton#SpeedBtn:hover{border-color:#4d7cff;color:#fff;}")
        self._speed_menu = QMenu(self)
        self._speed_menu.setAttribute(Qt.WA_NoMouseReplay, True)
        self._speed_menu.setStyleSheet(
            "QMenu{background:#171b23;color:#e8ecf4;border:1px solid #262c38;padding:4px;}"
            "QMenu::item{padding:6px 20px;border-radius:4px;}"
            "QMenu::item:selected{background:#22304f;}")
        for label, value in SPEEDS:
            act = self._speed_menu.addAction(label)
            act.triggered.connect(lambda _c=False, v=value, l=label: self._pick_speed(v, l))
        self.btn_speed.clicked.connect(self._toggle_speed_menu)
        self._speed_menu.aboutToShow.connect(self.interactionStarted.emit)
        self._speed_menu.aboutToHide.connect(self.interactionEnded.emit)
        self._speed_menu.aboutToHide.connect(self._on_speed_menu_hidden)
        self._speed_menu_closed_at = 0.0
        self._rate = 1.0

        self.vol_icon = IconButton("volume", "音量", 32)
        self.vol_icon.clicked.connect(self._toggle_mute)
        self._last_vol = 60
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(60)
        self.volume.setFixedWidth(78)
        self.volume.setStyleSheet(
            "QSlider::groove:horizontal{height:3px;background:rgba(255,255,255,0.25);border-radius:2px;}"
            "QSlider::sub-page:horizontal{background:#4d7cff;border-radius:2px;}"
            "QSlider::handle:horizontal{width:10px;height:10px;margin:-4px 0;border-radius:5px;background:#fff;}")
        self.volume.valueChanged.connect(self.volumeChanged.emit)
        self.volume.sliderPressed.connect(self.interactionStarted.emit)
        self.volume.sliderReleased.connect(self.interactionEnded.emit)

        self.btn_dl = IconButton("download", "下载本集")
        self.btn_dl.clicked.connect(self.downloadClicked.emit)
        self.btn_list = IconButton("list", "选集")
        self.btn_list.clicked.connect(self.listToggled.emit)
        self.btn_fs = IconButton("fullscreen", "全屏（F11 / F / 双击画面）")
        self.btn_fs.clicked.connect(self.fullscreenToggled.emit)

        row.addWidget(self.line_box)
        row.addSpacing(4)
        row.addWidget(self.btn_speed)
        row.addSpacing(8)
        row.addWidget(self.vol_icon)
        row.addWidget(self.volume)
        row.addWidget(self.btn_dl)
        row.addWidget(self.btn_list)
        row.addWidget(self.btn_fs)
        outer.addLayout(row)

    def _pick_speed(self, value: float, label: str) -> None:
        self._rate = value
        self.btn_speed.setText(label)
        self.speedChanged.emit(value)

    def _on_speed_menu_hidden(self) -> None:
        self._speed_menu_closed_at = time.monotonic()

    def _toggle_speed_menu(self) -> None:
        """速度菜单：点击展开，再点一次收起，并向上弹出。"""
        if time.monotonic() - self._speed_menu_closed_at < 0.3:
            self._speed_menu_closed_at = 0.0
            return
        if self._speed_menu.isVisible():
            self._speed_menu.hide()
            return
        self._speed_menu.adjustSize()
        height = self._speed_menu.sizeHint().height()
        pos = self.btn_speed.mapToGlobal(QPoint(0, -height - 4))
        screen = self.screen().availableGeometry()
        if pos.y() < screen.top():
            pos = self.btn_speed.mapToGlobal(QPoint(0, self.btn_speed.height() + 4))
        self._speed_menu.popup(pos)

    def is_interacting(self) -> bool:
        """控制条是否处于展开/拖动等交互中；期间不允许自动隐藏。"""
        if self.line_box.menu.isVisible() or self._speed_menu.isVisible():
            return True
        if self.volume.isSliderDown() or self.seek._drag:
            return True
        return False

    def enterEvent(self, ev) -> None:  # noqa: N802
        super().enterEvent(ev)
        self.hoverChanged.emit(True)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        super().leaveEvent(ev)
        self.hoverChanged.emit(False)

    def _toggle_mute(self) -> None:
        if self.volume.value() > 0:
            self._last_vol = self.volume.value()
            self.volume.setValue(0)
        else:
            self.volume.setValue(self._last_vol or 60)

    def set_playing(self, playing: bool) -> None:
        self.btn_play.kind = "pause" if playing else "play"
        self.btn_play.update()

    def set_times(self, pos: int, dur: int) -> None:
        self.time.setText(f"{fmt_ms(pos)} / {fmt_ms(dur)}")

    def set_seek(self, pos: int, dur: int) -> None:
        if self.seek._drag:
            return
        if dur > 0:
            self.seek.set_range(dur)
        self.seek.set_value(pos)


class EpisodeRail(QFrame):
    playIndex = Signal(int)
    closeRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("EpisodeRail")
        self.setFixedWidth(212)
        self.setStyleSheet(f"QFrame#EpisodeRail{{background:{C['bg_soft']};border-left:1px solid {C['line']};}}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 12, 12)
        lay.setSpacing(9)

        head = QHBoxLayout()
        self.title = QLabel("选集")
        self.title.setStyleSheet("font-size:13px; font-weight:600; background:transparent;")
        self.count = QLabel("")
        self.count.setStyleSheet(f"color:{C['text_mute']}; font-size:11px; background:transparent;")
        btn_close = IconButton("close", "收起选集", 28)
        btn_close.clicked.connect(self.closeRequested.emit)
        head.addWidget(self.title)
        head.addWidget(self.count)
        head.addStretch(1)
        head.addWidget(btn_close)
        lay.addLayout(head)

        self.hint = QLabel("")
        self.hint.setStyleSheet(f"color:{C['text_mute']}; font-size:11px; background:transparent;")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("background:transparent;")
        self.holder = QWidget()
        self.holder.setStyleSheet("background:transparent;")
        self.grid = QGridLayout(self.holder)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(6)
        self.scroll.setWidget(self.holder)
        lay.addWidget(self.scroll, 1)
        self._buttons: List[QPushButton] = []

    def refresh(self, detail: Optional[TitleDetail], index: int) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._buttons = []
        if not detail:
            self.title.setText("选集")
            self.count.setText("")
            self.hint.setText("本机直链没有选集")
            return
        eps = detail.all_episodes
        self.title.setText("选集")
        self.count.setText(f"共 {len(eps)} 集")
        self.hint.setText(detail.source_name)
        cols = 4
        for i, ep in enumerate(eps):
            text = f"{ep.index:02d}"
            b = QPushButton(text)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(("付费 · " if ep.locked else "") + ep.name + "\n右键复制本集链接")
            b.setProperty("copyLink", ep.url)
            b.setFixedHeight(30)
            b.setStyleSheet(
                "QPushButton{background:transparent;border:1px solid #2a3140;border-radius:6px;"
                "color:#c9d2e2;font-size:12px;padding:0;}"
                "QPushButton:hover{border-color:#4d7cff;color:#fff;}"
                "QPushButton:checked{background:#22304f;border-color:#4d7cff;color:#fff;font-weight:600;}")
            b.clicked.connect(lambda _c=False, i=i: self.playIndex.emit(i))
            self.grid.addWidget(b, i // cols, i % cols)
            self._buttons.append(b)
        self.grid.setRowStretch(len(eps) // cols + 1, 1)
        if 0 <= index < len(self._buttons):
            self._buttons[index].setChecked(True)
            QTimer.singleShot(0, lambda b=self._buttons[index]: self.scroll.ensureWidgetVisible(b, 0, 20))

    def set_current(self, index: int) -> None:
        for i, b in enumerate(self._buttons):
            b.setChecked(i == index)


class PlayerNotice(QFrame):
    """播放/解析失败时唯一的人话卡片；技术原文默认折叠。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PlayerNotice")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMaximumWidth(620)
        self.setStyleSheet(
            "QFrame#PlayerNotice{background:rgba(18,22,30,0.95);"
            "border:1px solid rgba(255,255,255,0.16);border-radius:12px;}"
            "QFrame#PlayerNotice QLabel{background:transparent;}"
            "QLabel#NoticeTitle{color:#f2f5fb;font-size:14px;font-weight:600;}"
            "QLabel#NoticeBody{color:#aeb9cc;font-size:12px;}"
            "QLabel#NoticeDetail{color:#7e899c;font-size:11px;}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(9)
        self.title = QLabel("", self)
        self.title.setObjectName("NoticeTitle")
        self.title.setWordWrap(True)
        self.body = QLabel("", self)
        self.body.setObjectName("NoticeBody")
        self.body.setWordWrap(True)
        self.actions = QGridLayout()
        self.actions.setHorizontalSpacing(8)
        self.actions.setVerticalSpacing(7)
        self.detail = QLabel("", self)
        self.detail.setObjectName("NoticeDetail")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.RichText)
        self.detail.setOpenExternalLinks(True)
        self.detail.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.detail.hide()
        self.btn_detail = QPushButton("详情 / 日志", self)
        self.btn_detail.setCheckable(True)
        self.btn_detail.setCursor(Qt.PointingHandCursor)
        self.btn_detail.setFixedHeight(26)
        self.btn_detail.setStyleSheet(
            "QPushButton{background:transparent;border:0;color:#6b92ff;font-size:12px;"
            "text-align:left;padding:0;}"
            "QPushButton:hover{color:#a9c0ff;}")
        self.btn_detail.toggled.connect(self._toggle_detail)
        self.btn_detail.hide()
        lay.addWidget(self.title)
        lay.addWidget(self.body)
        lay.addLayout(self.actions)
        lay.addWidget(self.btn_detail)
        lay.addWidget(self.detail)
        self.hide()

    def _toggle_detail(self, checked: bool) -> None:
        self.detail.setVisible(bool(checked))
        self.btn_detail.setText("收起详情 / 日志" if checked else "详情 / 日志")
        self.adjustSize()

    def set_message(self, title: str, body: str, detail: str = "",
                    log_path: str = "") -> None:
        self.title.setText(title)
        self.body.setText(body)
        text = f"技术详情：{html.escape(detail)}" if detail else "技术详情：没有更多信息"
        if log_path:
            text += f"<br/>{log_link_html(log_path)}"
        self.detail.setText(text)
        self.detail.hide()
        self.btn_detail.setChecked(False)
        self.btn_detail.setText("详情 / 日志")
        self.btn_detail.setVisible(bool(detail or log_path))
        self.clear_actions()

    def clear_actions(self) -> None:
        while self.actions.count():
            item = self.actions.takeAt(0)
            w = item.widget()
            if w is not None:
                # deleteLater 在事件循环空闲前仍会让旧按钮可见；失败卡片刷新时
                # 会出现两套按钮叠在一起，这里先隐藏并脱离父级再延迟销毁。
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def add_action(self, text: str, callback, primary: bool = False) -> None:
        b = QPushButton(text, self)
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedHeight(30)
        if primary:
            b.setStyleSheet(
                "QPushButton{background:#4d7cff;border:1px solid #4d7cff;color:#fff;"
                "border-radius:6px;padding:0 14px;font-size:12px;font-weight:600;}"
                "QPushButton:hover{background:#6b92ff;}")
        else:
            b.setStyleSheet(
                "QPushButton{background:rgba(255,255,255,0.06);border:1px solid #394252;"
                "color:#d5deed;border-radius:6px;padding:0 12px;font-size:12px;}"
                "QPushButton:hover{border-color:#5d86ff;color:#fff;}")
        b.clicked.connect(callback)
        idx = self.actions.count()
        self.actions.addWidget(b, idx // 3, idx % 3)
        self.adjustSize()


# --------------------------------------------------------------------------- 播放页
class PlayerPage(QWidget):
    backRequested = Signal()
    downloadRequested = Signal(object, str)
    toast = Signal(str)
    fullscreenRequested = Signal(bool)
    historySaved = Signal()

    def __init__(self, catalog, history: Optional[HistoryStore] = None, parent=None) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self.history = history or HistoryStore()
        self.detail: Optional[TitleDetail] = None
        self.source_id = ""
        self.index = 0
        self.line = 0
        self.spec: Optional[PlaySpec] = None
        self._full = False
        self._rail_open = True
        self._hint_timer = 0
        self._resolve_gen = 0
        self._last_volume = 60
        self._loading = False
        self._cache_key = ""
        self._local_media = False
        self._resume_override: Optional[int] = None
        self._resume_exact = False
        self._last_known_position = 0
        self._last_history_save = 0.0
        self._history_key = ""
        self._resolved = ResolveCache()
        self._prefetching: set[str] = set()
        self._prefetch_tried: set[str] = set()
        self._alt_gen = 0
        self._alt_cache: dict[str, List[TitleDetail]] = {}
        self.variants: List[CatalogItem] = []
        self._source_gen = 0
        self._auto_switch_done = False
        self._auto_tried: set = set()
        self._preview_mode = False
        self._preview_parent: Optional[TitleDetail] = None
        self._preview_parent_source = ""
        self._preview_parent_variants: List[CatalogItem] = []

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.stage = QFrame()
        self.stage.setStyleSheet("background:#000000;")
        self.stage.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.stage.setMouseTracking(True)
        root.addWidget(self.stage, 1)

        self.canvas = VideoCanvas(self.stage)
        self.canvas.installEventFilter(self)
        self.canvas.frameReady.connect(self._on_first_frame)
        self.video = self.canvas  # 事件过滤统一走画布
        self.stage.installEventFilter(self)

        self.center = CenterAction(self.stage)

        # 悬浮顶部条
        self.top = QFrame(self.stage)
        self.top.setObjectName("PlayerTop")
        self.top.setStyleSheet(
            "QFrame#PlayerTop{background:qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            "stop:0 rgba(0,0,0,0.78), stop:1 rgba(0,0,0,0.0));}")
        tlay = QHBoxLayout(self.top)
        tlay.setContentsMargins(12, 10, 16, 10)
        tlay.setSpacing(10)
        self.btn_back = IconButton("back", "返回详情", 34)
        self.btn_back.clicked.connect(self._go_back)
        self.title = QLabel("播放")
        self.title.setStyleSheet("font-size:15px; font-weight:600; background:transparent;")
        self.subtitle = QLabel("")
        self.subtitle.setStyleSheet("color:#9aa4b6; font-size:12px; background:transparent;")
        self.badge = QLabel("")
        self.badge.setStyleSheet(
            "color:#bcd0ff; background:rgba(77,124,255,0.18); border:1px solid rgba(77,124,255,0.45);"
            "border-radius:6px; padding:2px 7px; font-size:11px;")
        self.source_box = QComboBox(self.top)
        self.source_box.setFixedWidth(138)
        self.source_box.setCursor(Qt.PointingHandCursor)
        self.source_box.setToolTip("切换播放源，保持当前季/集和进度")
        self.source_box.setStyleSheet(
            "QComboBox{background:rgba(15,20,30,0.86);color:#e8ecf4;border:1px solid rgba(255,255,255,0.18);"
            "border-radius:6px;padding:3px 8px;font-size:12px;}"
            "QComboBox:hover{border-color:#4d7cff;}"
            "QComboBox::drop-down{border:0;width:18px;}"
            "QComboBox QAbstractItemView{background:#171b23;color:#e8ecf4;border:1px solid #2a3140;"
            "selection-background-color:#22304f;padding:3px;}")
        self.source_box.currentIndexChanged.connect(self._on_source_changed)
        self.source_box.hide()
        self.status = QLabel("")
        self.status.setStyleSheet("color:#9aa4b6; font-size:12px; background:transparent;")
        self.btn_copy_link = QToolButton()
        self.btn_copy_link.setObjectName("PlayerLink")
        self.btn_copy_link.setIcon(link_icon("#c9d2e2"))
        self.btn_copy_link.setIconSize(QSize(16, 16))
        self.btn_copy_link.setFixedSize(28, 28)
        self.btn_copy_link.setCursor(Qt.PointingHandCursor)
        self.btn_copy_link.setToolTip("复制当前集链接")
        self.btn_copy_link.clicked.connect(self._copy_link)
        self.btn_play_feature = QPushButton("播放正片", self.top)
        self.btn_play_feature.setCursor(Qt.PointingHandCursor)
        self.btn_play_feature.setFixedHeight(26)
        self.btn_play_feature.setToolTip("退出预告，回到同一部作品的正片")
        self.btn_play_feature.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,0.10);border:1px solid rgba(255,255,255,0.28);"
            "color:#f0f4ff;border-radius:6px;padding:0 10px;font-size:12px;font-weight:600;}"
            "QPushButton:hover{background:rgba(77,124,255,0.35);border-color:#6b92ff;}")
        self.btn_play_feature.clicked.connect(self._play_feature_from_preview)
        self.btn_play_feature.hide()
        tlay.addWidget(self.btn_back)
        tlay.addWidget(self.badge)
        tlay.addWidget(self.source_box)
        tlay.addWidget(self.title)
        tlay.addWidget(self.subtitle)
        tlay.addWidget(self.btn_play_feature)
        tlay.addStretch(1)
        tlay.addWidget(self.status)
        tlay.addWidget(self.btn_copy_link)

        # 悬浮控制条
        self.controls = PlayerControls(self.stage)
        self.controls.playToggled.connect(self.toggle_play)
        self.controls.skip.connect(self._skip)
        self.controls.seeked.connect(self._seek_to)
        self.controls.volumeChanged.connect(self._set_volume)
        self.controls.speedChanged.connect(self._set_speed)
        self.controls.fullscreenToggled.connect(lambda: self.set_fullscreen(not self._full))
        self.controls.nextEpisode.connect(lambda: self._step(1))
        self.controls.prevEpisode.connect(lambda: self._step(-1))
        self.controls.downloadClicked.connect(self._download_current)
        self.controls.listToggled.connect(self.toggle_rail)
        self.controls.line_box.currentIndexChanged.connect(self._on_line_changed)
        self.controls.seek.scrubbing.connect(self._on_scrub)
        self.controls.seek.seeked.connect(lambda _v: setattr(self, "_dragging", False))
        self.controls.seek.hoverAt.connect(self._on_seek_hover)
        self.controls.seek.hoverEnded.connect(self._on_seek_hover_end)

        # 进度条悬浮帧预览：独立解码器 + 画布上层预览卡。
        self.seek_preview = SeekPreview(self.stage)
        self.seek_preview.hide()

        # 提示 / 重试
        self.hint = QLabel("", self.stage)
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(
            "color:#d7deec; font-size:13px; background:rgba(0,0,0,0.66); border-radius:10px; padding:14px 18px;")
        self.hint.hide()
        self.retry = QPushButton("重新解析", self.stage)
        self.retry.setObjectName("Primary")
        self.retry.setFixedHeight(30)
        self.retry.setStyleSheet(
            "QPushButton{background:#4d7cff;border:1px solid #4d7cff;color:#fff;border-radius:6px;"
            "padding:0 14px;font-size:12px;font-weight:600;}"
            "QPushButton:hover{background:#6b92ff;}")
        self.retry.hide()
        self.retry.clicked.connect(lambda: self._load(self.index))

        # 错误提示只保留一个卡片：人话 + 操作按钮 + 可折叠技术详情。
        self.notice = PlayerNotice(self.stage)
        self.notice.hide()

        # 选集侧栏
        self.rail = EpisodeRail()
        self.rail.playIndex.connect(self._on_rail_index)
        self.rail.closeRequested.connect(lambda: self.toggle_rail(False))
        root.addWidget(self.rail)

        # 媒体引擎
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.canvas.sink)
        self.audio.setVolume(0.6)
        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.mediaStatusChanged.connect(self._on_media_status)
        self.player.bufferProgressChanged.connect(self._sync_buffer)
        self.player.errorOccurred.connect(self._on_error)

        # 预览帧解码器：独立 QMediaPlayer（不出声、不接管主视频），只在进度条 hover
        # 时 seek 到目标时间取一帧；和主播放器解耦，不会因为预览把正片拖走。
        self._preview_player = QMediaPlayer(self)
        self._preview_sink = QVideoSink(self)
        self._preview_player.setVideoOutput(self._preview_sink)
        self._preview_sink.videoFrameChanged.connect(self._on_preview_frame)
        self._preview_player.mediaStatusChanged.connect(self._on_preview_status)
        self._preview_player.errorOccurred.connect(self._on_preview_error)
        self._preview_source_url = ""
        self._preview_playlist_url = ""
        self._preview_clip_url = ""
        self._preview_clip_start = 0
        self._preview_clip_end = 0
        self._preview_ready = False
        self._preview_waiting = False
        self._preview_target = 0
        self._preview_expect = 0
        self._preview_x = 0
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(90)
        self._preview_timer.timeout.connect(self._request_preview_frame)
        self._preview_timeout = QTimer(self)
        self._preview_timeout.setSingleShot(True)
        self._preview_timeout.setInterval(6000)
        self._preview_timeout.timeout.connect(self._on_preview_timeout)
        self._preview_temp_path = ""
        self._preview_seg_index = -1
        self._preview_seg_start = 0
        self._preview_seg_pending = -1
        self._preview_seg_token = 0
        self._preview_seg_armed = False

        # 自动隐藏
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(2600)
        self._hide_timer.timeout.connect(self._auto_hide)

        # 鼠标停在控制条上、展开菜单、拖音量/进度时都算“正在操作”，暂停自动隐藏；
        # 操作结束后再重新计时。
        self.controls.hoverChanged.connect(self._on_controls_hover)
        self.controls.interactionStarted.connect(self._hold_controls)
        self.controls.interactionEnded.connect(self._release_controls)

        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(240)
        self._click_timer.timeout.connect(self.toggle_play)

        # HLS 预取在后台继续下载，暂停时也要能看到已缓存区间增长。
        self._buffer_timer = QTimer(self)
        self._buffer_timer.setInterval(400)
        self._buffer_timer.timeout.connect(self._sync_buffer)
        self._buffer_timer.start()

        self._shortcuts: List[QShortcut] = []
        for seq, slot in (("Space", self.toggle_play),
                          ("Left", lambda: self._skip(-10_000)),
                          ("Right", lambda: self._skip(10_000)),
                          ("Up", lambda: self._nudge_volume(5)),
                          ("Down", lambda: self._nudge_volume(-5)),
                          ("Home", lambda: self._seek_to(0)),
                          ("End", lambda: self._seek_to(max(0, self.player.duration() - 1))),
                          ("M", self.toggle_mute),
                          ("F", lambda: self.set_fullscreen(not self._full)),
                          ("F11", lambda: self.set_fullscreen(not self._full)),
                          ("Escape", lambda: self._full and self.set_fullscreen(False))):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.WindowShortcut)
            sc.setEnabled(False)
            sc.activated.connect(slot)
            self._shortcuts.append(sc)

        self._dragging = False
        self._pending_seek = 0

    # ------------------------------------------------------------- 播放入口
    def play_preview(self, parent: TitleDetail, source_id: str, asset: PreviewAsset) -> None:
        """预告/视频简介是附属资产：独立进度、独立缓存，不写继续观看。"""
        if not asset or not asset.url:
            self.toast.emit("预告地址为空，无法播放")
            return
        self._preview_parent = parent
        self._preview_parent_source = str(source_id or asset.source_id or parent.source_id or "")
        self._preview_parent_variants = list(self.variants)
        ep = Episode(index=1, name="预告", url=asset.url, role="preview")
        detail = TitleDetail(
            title=str(parent.title or asset.title or "预告"),
            cover=asset.cover or parent.cover, desc=asset.desc or parent.desc,
            tags=list(parent.tags or []), meta=asset.note or "预告/视频简介",
            source_id=asset.source_id or source_id, source_name=asset.source_name or "预告源",
            kind=asset.kind or parent.kind, url=asset.url, page_url=asset.url,
            seasons=[Season("预告", [ep])], note=asset.note,
            asset_role="preview", product_code=asset.product_code or parent.product_code,
            previews=[asset], preview_only=True,
        )
        self.play_series(detail, detail.source_id, 0, variants=[], asset_role="preview")

    def _play_feature_from_preview(self) -> None:
        parent = self._preview_parent
        if not parent:
            return
        variants = list(getattr(self, "_preview_parent_variants", []) or [])
        source_id = str(getattr(self, "_preview_parent_source", "") or parent.source_id)
        self.play_series(parent, source_id, 0, variants=variants, manual=True)

    def play_series(self, detail: TitleDetail, source_id: str, start: int = 0,
                    line: int = 0, resume_ms: Optional[int] = None,
                    variants: Optional[List[CatalogItem]] = None,
                    manual: bool = True, asset_role: str = "feature") -> None:
        # 换作品前先把上一部/上一集的进度落盘；随后清掉旧 spec，防止 _load
        # 把“新详情 + 旧媒体”写成一条错误记录。
        self._save_progress(force=True)
        self.spec = None
        self._resolved.clear()
        self._prefetching.clear()
        self._prefetch_tried.clear()
        self._resume_override = resume_ms
        self._resume_exact = resume_ms is not None
        self.detail = detail
        self.source_id = source_id
        self._preview_mode = asset_role == "preview" or detail.asset_role == "preview"
        if not self._preview_mode:
            self._preview_parent = None
            self._preview_parent_source = ""
            self._preview_parent_variants = []
        self.line = line
        self._auto_switch_done = False
        if manual:
            self._auto_tried = set()
        if variants is not None:
            self.variants = list(variants)
        else:
            self.variants = [CatalogItem(
                title=detail.title, url=detail.url or detail.page_url, cover=detail.cover,
                sub=f"{len(detail.all_episodes)} 集", source_id=source_id,
                source_name=detail.source_name or source_id, kind=detail.kind,
                extra={"episode_count": str(len(detail.all_episodes))},
                title_zh=getattr(detail, "title_zh", ""))]
        link = detail.url or detail.page_url
        self.setProperty("copyLink", link)
        self.title.setProperty("copyLink", link)
        if self._preview_mode:
            parent_title = str(getattr(self._preview_parent, "display_title", "")
                               or getattr(self._preview_parent, "title", "") or detail.title)
            self.title.setText(f"{parent_title} · 预告")
            origin = detail.source_name or detail.source_id or "预告源"
            self.subtitle.setText(f"预告 · 来自 {origin}")
            self.badge.setText("预告")
            self.badge.setStyleSheet(
                "color:#1a1206; background:rgba(232,168,72,0.92); border:1px solid rgba(255,255,255,0.35);"
                "border-radius:6px; padding:2px 7px; font-size:11px; font-weight:700;")
            self.btn_play_feature.setVisible(bool(self._preview_parent))
            self.source_box.hide()
            self.rail.hide()
            self.controls.btn_list.hide()
        else:
            self.title.setText(getattr(detail, "display_title", "") or detail.title)
            self.subtitle.setText("")
            self.badge.setText(detail.source_name)
            self.badge.setStyleSheet(
                "color:#bcd0ff; background:rgba(77,124,255,0.18); border:1px solid rgba(77,124,255,0.45);"
                "border-radius:6px; padding:2px 7px; font-size:11px;")
            self.btn_play_feature.hide()
            self.controls.btn_list.show()
            self.rail.setVisible(self._rail_open and not self._full)
        self._sync_source_box()
        self.rail.refresh(detail, max(0, start))
        self._load(start)
        self._load_source_options()

    def _detail_variant(self, detail: TitleDetail, source_id: str = "") -> CatalogItem:
        count = len(detail.all_episodes)
        return CatalogItem(
            title=detail.title, url=detail.url or detail.page_url, cover=detail.cover,
            sub=f"{len(detail.seasons)} 季 · {count} 集" if len(detail.seasons) > 1 else f"{count} 集",
            source_id=source_id or detail.source_id or self.source_id,
            source_name=detail.source_name or source_id or self.source_id,
            kind=detail.kind, extra={"episode_count": str(count)},
            title_zh=getattr(detail, "title_zh", ""),
        )

    def _merge_source_items(self, rows: List[CatalogItem]) -> None:
        merged: dict[str, CatalogItem] = {}
        for item in list(self.variants) + list(rows):
            sid = str(item.source_id or "")
            if not sid:
                continue
            old = merged.get(sid)
            if old is None or int(item.extra.get("episode_count") or 0) > int(
                    old.extra.get("episode_count") or 0):
                merged[sid] = item
        current = self.source_id
        items = list(merged.values())
        items.sort(key=lambda it: (0 if it.source_id == current else 1,
                                   -int(it.extra.get("episode_count") or 0),
                                   it.source_name))
        self.variants = items
        self._sync_source_box()

    def _sync_source_box(self) -> None:
        self.source_box.blockSignals(True)
        self.source_box.clear()
        for item in self.variants:
            self.source_box.addItem(item.source_name or item.source_id, item)
        idx = next((i for i, it in enumerate(self.variants)
                    if it.source_id == self.source_id), 0)
        if self.variants:
            self.source_box.setCurrentIndex(max(0, idx))
        self.source_box.blockSignals(False)
        multi = len(self.variants) > 1
        self.source_box.setVisible(multi)
        # 有下拉时源名已在下拉里，隐藏重复徽标；单源仍用徽标显示来源
        self.badge.setVisible(not multi)

    def _load_source_options(self) -> None:
        """常驻源选择：详情页带来的源先显示，再异步补齐同剧其它源。"""
        if self._preview_mode:
            self.variants = []
            self._sync_source_box()
            return
        if not self.detail:
            self.variants = []
            self._sync_source_box()
            return
        self._merge_source_items([self._detail_variant(self.detail)])
        title = self.detail.title
        current = self.source_id
        cached = self._alt_cache.get(title)
        if cached is not None:
            self._merge_source_items([self._detail_variant(d) for d in cached])
            return
        self._source_gen += 1
        gen = self._source_gen

        def work():
            norm = lambda s: "".join(ch for ch in (s or "").lower() if ch.isalnum())
            want = norm(title)
            groups = self.catalog.search_all(title, 1, exclude=[current])
            rows: List[TitleDetail] = []
            for src, page, err in groups:
                if err or src.id == current:
                    continue
                match = None
                for sec in getattr(page, "sections", []) or []:
                    for item in list(getattr(sec, "items", []) or []):
                        got = norm(getattr(item, "title", ""))
                        if got and (want == got or want in got or got in want):
                            match = item
                            break
                    if match:
                        break
                if not match:
                    continue
                try:
                    other = self.catalog.detail(src.id, match.url)
                except Exception:  # noqa: BLE001
                    continue
                if not other.all_episodes:
                    continue
                if not other.source_id:
                    other.source_id = src.id
                if not other.source_name:
                    other.source_name = src.name
                rows.append(other)
            rows.sort(key=lambda d: len(d.all_episodes), reverse=True)
            return rows[:8]

        def ok(rows: object) -> None:
            if gen != self._source_gen or not self.detail:
                return
            data = list(rows) if isinstance(rows, list) else []
            self._alt_cache[title] = data
            self._merge_source_items([self._detail_variant(d) for d in data])
            self._merge_source_items([self._detail_variant(self.detail)])

        def bad(_msg: str) -> None:
            if gen == self._source_gen and self.detail:
                self._merge_source_items([self._detail_variant(self.detail)])

        run_async(work, ok, bad)

    def _context(self) -> tuple[int, int]:
        if not self.detail:
            return 1, max(1, self.index + 1)
        flat = 0
        for si, season in enumerate(self.detail.seasons, 1):
            for ei, _ep in enumerate(season.episodes, 1):
                if flat == self.index:
                    return si, ei
                flat += 1
        return 1, max(1, self.index + 1)

    @staticmethod
    def _index_for_context(detail: TitleDetail, season_no: int, episode_no: int) -> int:
        flat = 0
        for si, season in enumerate(detail.seasons, 1):
            for ei, _ep in enumerate(season.episodes, 1):
                if si == season_no and ei == episode_no:
                    return flat
                flat += 1
        return 0

    def _on_source_changed(self, idx: int) -> None:
        item = self.source_box.itemData(idx)
        if not isinstance(item, CatalogItem) or not self.detail:
            return
        if item.source_id == self.source_id or not item.url:
            return
        season_no, episode_no = self._context()
        pos = self._resume_position_for_switch()
        self.badge.setText(f"切换到 {item.source_name or item.source_id}…")
        self.status.setText("正在切换片源…")
        gen = self._source_gen + 1
        self._source_gen = gen

        def work():
            return self.catalog.detail(item.source_id, item.url)

        def ok(other: object) -> None:
            if gen != self._source_gen or not self.detail:
                return
            d = other  # type: ignore[assignment]
            if not getattr(d, "all_episodes", None):
                bad("该片源没有可播放剧集")
                return
            if not getattr(d, "source_id", ""):
                d.source_id = item.source_id  # type: ignore[attr-defined]
            if not getattr(d, "source_name", ""):
                d.source_name = item.source_name  # type: ignore[attr-defined]
            target = self._index_for_context(d, season_no, episode_no)  # type: ignore[arg-type]
            self.play_series(d, item.source_id, start=target,  # type: ignore[arg-type]
                             resume_ms=pos or None, variants=self.variants,
                             manual=False)
            self.toast.emit(f"已切到「{getattr(d, 'source_name', '') or item.source_name}」")

        def bad(msg: str) -> None:
            if gen != self._source_gen:
                return
            self.status.setText("")
            self.badge.setText(self.detail.source_name if self.detail else "")
            self._sync_source_box()
            self.toast.emit(f"切换片源失败：{msg}")

        run_async(work, ok, bad)

    def play_direct(self, spec: PlaySpec, title: str) -> None:
        self._save_progress(force=True)
        self.spec = None
        self.detail = None
        self._resume_override = None
        self._resume_exact = False
        self._resolved.clear()
        self._prefetching.clear()
        self._prefetch_tried.clear()
        self._history_key = ""
        self._pending_seek = 0
        self.variants = []
        self._source_gen += 1
        self._sync_source_box()
        self.rail.refresh(None, 0)
        link = spec.url if spec.url.startswith(("http://", "https://")) else ""
        self.setProperty("copyLink", link)
        self.title.setProperty("copyLink", link)
        self.title.setText(title or spec.title or "在线播放")
        self.badge.setText("本机直链")
        self.subtitle.setText("")
        self._prepare_new_media()
        self._apply_spec(spec)

    def _save_progress(self, force: bool = False, position: Optional[int] = None) -> None:
        """定时落盘播放进度；预告只保留缓存，不写正片进度/继续观看。"""
        if self._preview_mode or not self.detail or not self.spec:
            return
        try:
            pos = int(self.player.position() if position is None else position)
            dur = int(self.player.duration())
        except Exception:
            return
        if pos <= 0 or dur <= 0:
            return
        now = time.monotonic()
        if not force and now - self._last_history_save < 5.0:
            return
        key = self.history.save(self.detail, self.source_id, self.index, pos, dur)
        if key:
            self._last_history_save = now
            self._history_key = key

    def _copy_link(self) -> None:
        url = ""
        if self.detail:
            episodes = self.detail.all_episodes
            if 0 <= self.index < len(episodes):
                url = episodes[self.index].url
        url = url or str(self.property("copyLink") or "")
        if not url:
            self.toast.emit("当前没有可复制的链接")
            return
        QApplication.clipboard().setText(url)
        self.toast.emit("本集链接已复制" if self.detail else "链接已复制")

    def _prepare_new_media(self) -> None:
        """换集/换源先回到暂停态并清空旧首帧；解析期间只显示中央 loading。"""
        self._loading = True
        self._last_known_position = 0
        self.spec = None
        self.player.stop()
        self.player.setVideoOutput(None)
        self.canvas.clear()
        self.controls.set_playing(False)
        self.controls.seek.set_range(0)
        self.controls.seek.set_value(0)
        self.controls.seek.set_buffered([])
        self._reset_preview()
        self._cache_key = ""
        self._local_media = False
        self.controls.set_times(0, 0)
        self.status.setText("")
        self._show_hint("")
        if hasattr(self, "notice"):
            self.notice.hide()
        self._sync_center()

    def _finish_loading(self) -> None:
        self._loading = False
        self._sync_center()

    def _on_first_frame(self) -> None:
        if self._loading:
            self._finish_loading()
        if self.detail and self.source_id and not self._preview_mode:
            _save_playback_pref(self.detail.title, self.source_id)
        self._apply_pending_seek()
        # 正片首帧后再预热预览解码器，避免起播阶段多开一路连接抢带宽。
        if self._preview_source_url:
            QTimer.singleShot(260, self._arm_preview)

    def _sync_center(self) -> None:
        """中央图标：加载 > 暂停；错误卡片显示时不叠播放图标。

        播放中移动鼠标只应把底部控制条唤出，画面中央保持干净；只有真正暂停
        （或加载中）才显示中央状态图标。
        """
        if self._loading:
            mode, visible = "loading", True
        elif self.hint.isVisible() or (hasattr(self, "notice") and self.notice.isVisible()):
            mode, visible = "pause", False
        elif self.player.playbackState() in (QMediaPlayer.PausedState, QMediaPlayer.StoppedState):
            mode, visible = "play", True
        else:
            mode, visible = "pause", False
        self.center.set_mode(mode)
        self.center.setVisible(visible)
        if visible:
            self.center.raise_()
            self.top.raise_()
            self.controls.raise_()

    def _episode_cache_key(self, index: int, line: Optional[int] = None) -> str:
        """缓存键包含片源、作品详情页、集、线路和集地址，换源不会串片。"""
        if not self.detail:
            return ""
        episodes = self.detail.all_episodes
        if not 0 <= int(index) < len(episodes):
            return ""
        ep = episodes[int(index)]
        base = self.detail.url or self.detail.page_url or self.detail.title
        return "|".join((
            str(self.source_id or ""),
            str(base or ""),
            str(int(index)),
            str(self.line if line is None else int(line)),
            str(ep.url or ep.episode_id or ""),
            "preview" if (self._preview_mode or getattr(ep, "role", "") == "preview") else "feature",
        ))

    def _load(self, index: int) -> None:
        if not self.detail:
            return
        episodes = self.detail.all_episodes
        if not episodes:
            self._show_hint("这部作品没有可播放的剧集")
            return
        # 同一条详情内切集/换线路：先把当前真实位置存下来，再进入下一集。
        if self.spec:
            self._save_progress(force=True)
        self.index = max(0, min(index, len(episodes) - 1))
        ep = episodes[self.index]
        resume = self._resume_override
        self._resume_override = None
        # 换源/外部指定进度属于“精确续播”：即使是片头几秒或接近片尾，
        # 也要落到同一个时间点，不能按普通历史续播的阈值跳过。
        self._resume_exact = resume is not None
        if resume is None and not self._preview_mode:
            resume = self.history.resume_position(self.detail, self.source_id, self.index)
        self._pending_seek = max(0, int(resume or 0))
        self.setProperty("copyLink", ep.url)
        self.title.setProperty("copyLink", ep.url)
        self.rail.set_current(self.index)
        if self._preview_mode:
            self.subtitle.setText(f"预告 · 来自 {self.detail.source_name or self.detail.source_id}")
        else:
            self.subtitle.setText(episode_caption(self.detail.title, ep))
        self._prepare_new_media()
        self._resolve_gen += 1
        gen = self._resolve_gen
        cache_key = self._episode_cache_key(self.index)
        cached = self._resolved.get(cache_key)
        if cached is not None:
            # 预解析命中：不再等网络，直接挂到播放器；仍走一次 gen 校验，
            # 防止用户连续切集时旧缓存覆盖新集。
            QTimer.singleShot(0, lambda: self._apply_spec(cached) if gen == self._resolve_gen else None)
            return

        def resolve():
            return self.catalog.resolve(self.source_id, ep, self.line)

        def ok(spec: object) -> None:
            if gen != self._resolve_gen:
                return
            self._resolved.put(cache_key, spec)  # type: ignore[arg-type]
            self._apply_spec(spec)  # type: ignore[arg-type]

        def bad(msg: str) -> None:
            if gen != self._resolve_gen:
                return
            self._finish_loading()
            self.status.setText("解析失败")
            self._show_play_error("这集暂时解析不出来", str(msg), self.index)

        run_async(resolve, ok, bad)

    def _maybe_prefetch(self, pos: int) -> None:
        """播到 85% 后静默解析下一集，只放内存；失败不影响当前播放。"""
        if not self.detail or self._loading:
            return
        episodes = self.detail.all_episodes
        nxt = self.index + 1
        if nxt >= len(episodes):
            return
        dur = int(self.player.duration())
        if dur <= 0 or int(pos) < dur * 0.85:
            return
        key = self._episode_cache_key(nxt)
        if not key or key in self._prefetch_tried or self._resolved.get(key) is not None:
            return
        self._prefetch_tried.add(key)
        self._prefetching.add(key)
        source_id, line, ep = self.source_id, self.line, episodes[nxt]

        def work():
            return self.catalog.resolve(source_id, ep, line)

        def ok(spec: object) -> None:
            self._prefetching.discard(key)
            self._resolved.put(key, spec)  # type: ignore[arg-type]

        def bad(_msg: str) -> None:
            self._prefetching.discard(key)

        run_async(work, ok, bad)

    def _show_play_error(self, title: str, detail: str, index: int) -> None:
        """只显示一个人话错误卡片；技术详情折叠，并异步列出真实可选源。"""
        if not hasattr(self, "notice"):
            return
        # 刚开播就失败：同剧还有没试过的源时自动兜底一次，避免用户手动找源
        try:
            early = self.player.position() <= 15000
        except Exception:
            early = True
        if early and len(self.variants) > 1:
            self._auto_tried.add(self.source_id)
            nxt = next((i for i, it in enumerate(self.variants)
                        if it.source_id not in self._auto_tried), None)
            if nxt is not None:
                target = self.variants[nxt]
                name = target.source_name or target.source_id
                self.badge.setVisible(True)
                self.badge.setText(f"自动换到 {name}…")
                self.status.setText("当前源播放失败，正在自动换源…")
                self.toast.emit(f"当前源播放失败，自动换到「{name}」")
                self._auto_switch_done = True
                QTimer.singleShot(200, lambda: self._on_source_changed(nxt))
                return
        info, log_path = incident(
            "player", detail,
            context=(self.detail.title if self.detail else title) + f" 第 {index + 1} 集")
        body = "先换一个可用片源继续看；也可以重新解析当前源。"
        self.hint.hide()
        self.retry.hide()
        self.notice.set_message(title or info.title, body, info.detail, log_path)
        # 失败后的第一动作是换源继续看，而不是反复点重试；重试保留为次要动作。
        self.notice.add_action("换源播放", self._switch_first_alt, primary=True)
        self.notice.add_action("重新解析", lambda: self._load(index))
        if self.spec and self.spec.lines:
            for i, line in enumerate(self.spec.lines):
                if i == self.line:
                    continue
                name = str(line.get("name") or f"线路{i + 1}")
                self.notice.add_action(
                    f"线路：{name}", lambda _c=False, n=i: self._switch_line(n))
        self.notice.show()
        self.notice.raise_()
        self._layout_overlays()
        self._sync_center()
        self._list_alternate_sources()

    def _switch_line(self, line: int) -> None:
        self.line = max(0, int(line))
        self._load(self.index)

    def _resume_position_for_switch(self) -> int:
        """换源时取真实进度；播放器报错/停止时 position 可能已归零，退回最近已知位置。"""
        try:
            current = int(self.player.position() or 0)
        except Exception:  # noqa: BLE001
            current = 0
        last = int(getattr(self, "_last_known_position", 0) or 0)
        pending = int(getattr(self, "_pending_seek", 0) or 0)
        return max(0, current, last, pending)

    def _switch_alt_source(self, detail: TitleDetail) -> None:
        start = max(0, min(self.index, len(detail.all_episodes) - 1))
        pos = self._resume_position_for_switch()
        self.play_series(detail, detail.source_id, start=start, resume_ms=pos or None,
                         variants=self.variants)

    def _switch_first_alt(self) -> None:
        """错误卡片上的「换源播放」：优先用已找到的同剧源，其次用详情页带来的源。"""
        if not self.detail:
            return
        rows = self._alt_cache.get(self.detail.title) or []
        if rows:
            self._switch_alt_source(rows[0])
            return
        idx = next((i for i, item in enumerate(self.variants)
                    if item.source_id and item.source_id != self.source_id and item.url), None)
        if idx is not None:
            self._on_source_changed(idx)
            return
        self.toast.emit("没有找到其它可用的同名片源")

    def _list_alternate_sources(self) -> None:
        """按标题找同剧其它源，列出可点的换源按钮，而不是悄悄失败。"""
        if not self.detail or not self.detail.title or not hasattr(self, "notice"):
            return
        title = self.detail.title
        current = self.source_id
        cached = self._alt_cache.get(title)
        if cached is not None:
            self._paint_alternate_sources(cached)
            return
        self._alt_gen += 1
        gen = self._alt_gen
        preferred = _last_good_source(title)

        def work():
            norm = lambda s: "".join(ch for ch in (s or "").lower() if ch.isalnum())
            want = norm(title)
            groups = self.catalog.search_all(title, 1, exclude=[current])
            rows: List[TitleDetail] = []
            for src, page, err in groups:
                if err or src.id == current:
                    continue
                match = None
                for sec in getattr(page, "sections", []) or []:
                    for item in getattr(sec, "items", []) or []:
                        got = norm(getattr(item, "title", ""))
                        if got and (want == got or want in got or got in want):
                            match = item
                            break
                    if match:
                        break
                if not match:
                    continue
                try:
                    other = self.catalog.detail(src.id, match.url)
                except Exception:  # noqa: BLE001
                    continue
                if not other.all_episodes:
                    continue
                if not other.source_id:
                    other.source_id = src.id
                if not other.source_name:
                    other.source_name = src.name
                rows.append(other)
            rows.sort(key=lambda d: (0 if d.source_id == preferred else 1,
                                     -len(d.all_episodes)))
            return rows[:6]

        def ok(rows: object) -> None:
            if gen != self._alt_gen:
                return
            data = list(rows) if isinstance(rows, list) else []
            self._alt_cache[title] = data
            if self.notice.isVisible():
                self._paint_alternate_sources(data)

        def bad(_msg: str) -> None:
            if gen == self._alt_gen and self.notice.isVisible():
                self._paint_alternate_sources([])

        run_async(work, ok, bad)

    def _paint_alternate_sources(self, rows: List[TitleDetail]) -> None:
        current = self.source_id
        shown = 0
        for other in rows:
            if other.source_id == current:
                continue
            label = f"换到 {other.source_name or other.source_id}"
            self.notice.add_action(
                label,
                lambda _c=False, d=other: self._switch_alt_source(d))
            shown += 1
            if shown >= 4:
                break
        if not shown:
            self.notice.body.setText(
                self.notice.body.text().split("\n")[0] + "\n没有找到其它可用的同名片源。")
        self.notice.adjustSize()
        self._layout_overlays()

    def _apply_spec(self, spec: PlaySpec) -> None:
        self.spec = spec
        lower_url = str(spec.url or "").split("?", 1)[0].lower()
        self._cache_key = (spec.url if (str(spec.kind or "") == "hls"
                                        or lower_url.endswith((".m3u8", ".m3u"))) else "")
        self._local_media = not str(spec.url or "").startswith("http")
        self.controls.seek.set_buffered([])
        try:
            StreamServer.instance().retain_hls(self._cache_key)
        except Exception:
            pass
        if not self._loading:
            self._loading = True
            self._sync_center()
        self.controls.line_box.blockSignals(True)
        self.controls.line_box.clear()
        if spec.lines:
            for i, l in enumerate(spec.lines):
                self.controls.line_box.addItem(str(l.get("name") or f"线路{i + 1}"), i)
            self.controls.line_box.setCurrentIndex(max(0, min(self.line, self.controls.line_box.count() - 1)))
        else:
            self.controls.line_box.addItem(spec.quality or "默认线路", 0)
        self.controls.line_box.blockSignals(False)

        url = spec.url
        if url.startswith("http"):
            try:
                url = StreamServer.instance().playable_url(url, spec.headers)
            except Exception:  # noqa: BLE001
                pass
        elif os.path.exists(url):
            url = QUrl.fromLocalFile(url).toString()

        self._preview_playlist_url = self._cache_key
        self._preview_source_url = str(url or "")
        self._preview_clip_url = ""
        self._preview_clip_start = 0
        self._preview_clip_end = 0
        self.player.setSource(QUrl(url))  # QUrl 可接受字符串
        self.player.setVideoOutput(self.canvas.sink)
        self.canvas.arm()
        self.player.play()
        self.status.setText("")
        self._show_hint("")
        self._sync_center()

    # ------------------------------------------------------------- 控件回调
    def toggle_play(self) -> None:
        if self._loading:
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            if self.player.source().isEmpty() and self.detail:
                self._load(self.index)
            else:
                self.player.play()

    def _skip(self, ms: int) -> None:
        self._pending_seek = 0
        dur = self.player.duration()
        pos = max(0, min(self.player.position() + ms, dur or 0))
        self._last_known_position = int(pos)
        self.player.setPosition(pos)

    def _seek_to(self, value: int) -> None:
        self._dragging = False
        self._pending_seek = 0
        self._last_known_position = int(value)
        self.player.setPosition(value)

    def _on_scrub(self, on: bool) -> None:
        self._dragging = on
        self._show_controls()

    # --------------------------------------------------------- 进度条帧预览
    def _on_seek_hover(self, value: int, x: int) -> None:
        if self.controls.seek.maximum <= 0:
            self._on_seek_hover_end()
            return
        self._show_controls()
        self._hide_timer.stop()
        self._preview_x = int(x)
        value = max(0, min(int(value), self.controls.seek.maximum - 1))
        self.seek_preview.set_time(value)
        if not self.seek_preview.isVisible():
            size = self.canvas.frame_size()
            self.seek_preview.set_placeholder(
                preview_box_size(size.width(), size.height()) if size.isValid() else QSize(160, 90))
            self.seek_preview.show()
        self._layout_preview()
        self.seek_preview.raise_()
        self._preview_timer.start()

    def _on_seek_hover_end(self) -> None:
        self._preview_timer.stop()
        self._preview_timeout.stop()
        if self._preview_player.playbackState() == QMediaPlayer.PlayingState:
            self._preview_player.pause()
        self.seek_preview.hide()
        self.seek_preview.clear_frame()
        self._release_controls()

    def _layout_preview(self) -> None:
        if not self.seek_preview.isVisible():
            return
        seek = self.controls.seek
        # 预览卡按鼠标在进度条上的位置居中，再夹在舞台内，避免贴边被裁掉。
        anchor = seek.mapTo(self.stage, QPoint(int(self._preview_x), 0))
        top = seek.mapTo(self.stage, QPoint(0, 0)).y()
        pw, ph = self.seek_preview.width(), self.seek_preview.height()
        x = max(8, min(anchor.x() - pw // 2, self.stage.width() - pw - 8))
        # 预览卡底边压住控制条顶部 2px，视觉上紧贴进度条而不是浮在画面中间。
        y = max(8, top + 2 - ph)
        self.seek_preview.setGeometry(x, y, pw, ph)

    def _request_preview_frame(self) -> None:
        if not self.seek_preview.isVisible():
            return
        target = max(0, min(int(self.seek_preview.time_ms()), self.controls.seek.maximum - 1))
        if self._preview_playlist_url:
            index, start = StreamServer.instance().preview_index(
                self._preview_playlist_url, target)
            if index >= 0:
                rel = max(0, target - start)
                self._preview_target = target
                self._preview_expect = rel
                self._preview_timeout.start()
                if index == self._preview_seg_index and self._preview_temp_path:
                    # 同一分片的本地片段已就绪：直接在片段内 seek 到鼠标时间点。
                    self._preview_player.setPosition(rel)
                    if self._preview_player.playbackState() != QMediaPlayer.PlayingState:
                        self._preview_player.play()
                    return
                self._start_preview_fetch(index, target)
                return
        # 本地文件或非 HLS 源：原播放器直接 seek 后短暂播放即可出帧。
        self._preview_target = target
        self._preview_expect = target
        self._preview_timeout.start()
        if self._preview_ready:
            self._preview_player.setPosition(target)
            if self._preview_player.playbackState() != QMediaPlayer.PlayingState:
                self._preview_player.play()
            return
        self._preview_waiting = True
        self._arm_preview()

    def _arm_preview(self) -> None:
        url = self._preview_source_url
        if not url or not self.isVisible():
            self._preview_waiting = False
            return
        qurl = QUrl(url)
        if self._preview_player.source().toString() == qurl.toString():
            return
        self.seek_preview.clear_frame()
        self._preview_ready = False
        self._preview_player.stop()
        self._preview_player.setSource(qurl)
        self._preview_player.play()

    def _start_preview_fetch(self, index: int, target: int) -> None:
        """后台取目标分片的 init+分片字节，写成临时 mp4 后按时间点 seek 出帧。

        远端 HLS 未缓存位置不能交给 QMediaPlayer 直接 seek：FFmpeg 会打开
        目标分片却不送帧。把 init 与分片拼成独立 fMP4，再从分片内 seek 到
        鼠标时间点，既能出图，也保持画面与时间标签一致。
        """
        if self._preview_seg_pending == index:
            return
        self._preview_seg_pending = index
        self._preview_seg_token += 1
        token = self._preview_seg_token
        playlist = self._preview_playlist_url
        self._preview_ready = False
        self.seek_preview.clear_frame()
        run_async(
            lambda: StreamServer.instance().preview_segment(playlist, target),
            lambda result: self._on_preview_segment(token, result),
            lambda error: self._on_preview_segment_error(token, error),
        )

    def _on_preview_segment(self, token: int, result) -> None:
        if token != self._preview_seg_token or not self.seek_preview.isVisible():
            return
        data, index, start, _end = result or (b"", -1, 0, 0)
        self._preview_seg_pending = -1
        if not data or index < 0:
            self._on_preview_segment_error(token, "empty segment")
            return
        desired, _ = StreamServer.instance().preview_index(
            self._preview_playlist_url, int(self._preview_target))
        if desired >= 0 and desired != index:
            return
        folder = os.path.join(tempfile.gettempdir(), "juhe_preview")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"segment-{index}-{token}.mp4")
        with open(path, "wb") as fh:
            fh.write(data)
        old = self._preview_temp_path
        self._preview_temp_path = path
        if old and old != path and os.path.exists(old):
            try:
                os.remove(old)
            except OSError:
                pass
        self._preview_seg_index = index
        self._preview_seg_start = int(start)
        self._preview_ready = True
        self._preview_seg_armed = False
        self._preview_expect = max(0, int(self._preview_target) - self._preview_seg_start)
        self._preview_player.stop()
        self._preview_player.setSource(QUrl.fromLocalFile(path))
        self._preview_player.setPosition(self._preview_expect)
        self._preview_player.play()

    def _on_preview_segment_error(self, token: int, _error: str) -> None:
        if token != self._preview_seg_token:
            return
        self._preview_seg_pending = -1
        self._preview_ready = False
        self._preview_timeout.stop()
        if self.seek_preview.isVisible():
            self.seek_preview.clear_frame()
            self.seek_preview.set_unavailable()

    def _on_preview_status(self, status) -> None:
        if status not in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            if status in (QMediaPlayer.InvalidMedia, QMediaPlayer.NoMedia):
                self._preview_ready = False
                self._preview_waiting = False
            return
        if getattr(self, "_preview_temp_path", ""):
            # 临时片段文件：只在首次 Loaded 后 seek 一次，避免状态回调里反复 seek。
            if not getattr(self, "_preview_seg_armed", False):
                self._preview_seg_armed = True
                self._preview_player.setPosition(self._preview_expect)
                if self._preview_player.playbackState() != QMediaPlayer.PlayingState:
                    self._preview_player.play()
            return
        if self._preview_player.playbackState() == QMediaPlayer.PlayingState:
            self._preview_player.pause()
        self._preview_ready = True
        if self._preview_waiting:
            self._preview_waiting = False
            self._preview_player.setPosition(self._preview_target)
            self._preview_player.play()

    def _on_preview_frame(self, frame) -> None:
        if not self.seek_preview.isVisible() or not frame.isValid():
            return
        img = frame.toImage()
        if img.isNull():
            return
        # 冷启动会先送来第 0 秒的帧；和 hover 目标差太远就丢掉。
        pos = int(self._preview_player.position())
        if abs(pos - self._preview_expect) > 120:
            return
        if self._preview_player.playbackState() == QMediaPlayer.PlayingState:
            self._preview_player.pause()
        self._preview_timeout.stop()
        self.seek_preview.set_frame(img)
        self._layout_preview()

    def _on_preview_timeout(self) -> None:
        if self._preview_player.playbackState() == QMediaPlayer.PlayingState:
            self._preview_player.pause()
        if self.seek_preview.isVisible():
            self.seek_preview.set_unavailable()

    def _on_preview_error(self, _error, _message: str) -> None:
        # 预览只是辅助功能，取帧失败不能让正片报错或弹窗；保留占位卡即可。
        if self._preview_player.playbackState() == QMediaPlayer.PlayingState:
            self._preview_player.pause()
        self._preview_ready = False
        self._preview_waiting = False
        self._preview_timeout.stop()
        self.seek_preview.clear_frame()
        self.seek_preview.set_unavailable()

    def _reset_preview(self) -> None:
        self._preview_timer.stop()
        self._preview_timeout.stop()
        self.seek_preview.hide()
        self.seek_preview.clear_frame()
        self._preview_source_url = ""
        self._preview_playlist_url = ""
        self._preview_clip_url = ""
        self._preview_clip_start = 0
        self._preview_clip_end = 0
        self._preview_ready = False
        self._preview_waiting = False
        self._preview_target = 0
        self._preview_expect = 0
        self._preview_seg_token += 1
        self._preview_seg_pending = -1
        self._preview_seg_index = -1
        self._preview_seg_start = 0
        self._preview_seg_armed = False
        if self._preview_temp_path and os.path.exists(self._preview_temp_path):
            try:
                os.remove(self._preview_temp_path)
            except OSError:
                pass
        self._preview_temp_path = ""
        self._preview_player.stop()
        self._preview_player.setSource(QUrl())

    def _set_volume(self, value: int) -> None:
        self.audio.setVolume(max(0.0, min(1.0, value / 100)))
        if value > 0:
            self._last_volume = value
        self.controls.vol_icon.kind = "mute" if value == 0 else "volume"
        self.controls.vol_icon.update()

    def _nudge_volume(self, delta: int) -> None:
        self.controls.volume.setValue(max(0, min(100, self.controls.volume.value() + delta)))

    def toggle_mute(self) -> None:
        if self.controls.volume.value() > 0:
            self._last_volume = self.controls.volume.value()
            self.controls.volume.setValue(0)
        else:
            self.controls.volume.setValue(self._last_volume or 60)

    def _set_speed(self, value: float) -> None:
        self.player.setPlaybackRate(value)

    def _step(self, delta: int) -> None:
        if not self.detail:
            return
        target = self.index + delta
        if 0 <= target < len(self.detail.all_episodes):
            self._load(target)

    def _on_rail_index(self, row: int) -> None:
        if row >= 0 and row != self.index:
            self._load(row)

    def _on_line_changed(self, idx: int) -> None:
        if idx < 0 or not self.detail:
            return
        if idx != self.line:
            self.line = idx
            self._load(self.index)

    def _download_current(self) -> None:
        if not self.spec:
            self.toast.emit("还没有可下载的地址")
            return
        name = self.title.text()
        if self.detail:
            if self._preview_mode:
                parent_title = getattr(self._preview_parent, "title", "") or self.detail.title
                name = f"{parent_title}-预告"
            else:
                ep = self.detail.all_episodes[self.index]
                # 统一下载命名：剧名-集数，例如 修仙-1。
                number = int(ep.index or 0) or (self.index + 1)
                name = f"{self.detail.title}-{number}"
        self.downloadRequested.emit(self.spec, name)
        self.toast.emit("已加入下载队列")

    # ------------------------------------------------------------- 引擎事件
    def _on_position(self, pos: int) -> None:
        if pos > 0:
            self._last_known_position = int(pos)
        # 换源后的续播要等真实时长就绪；部分 HLS 源起播时先报 0，等
        # Loaded/首帧时 duration 仍为 0，之后再没有机会触发 seek。
        # 只要已经开始出位置，就再尝试一次，避免从 0 重新播放。
        if self._pending_seek > 0 and pos > 0:
            self._apply_pending_seek()
        if self.player.duration() > 0:
            self.controls.set_seek(pos, self.player.duration())
        self.controls.set_times(pos, self.player.duration())
        # 位置变化时同步刷新缓冲区间；有些后端不会持续发 bufferProgressChanged。
        self._sync_buffer()
        self._save_progress()
        self._maybe_prefetch(pos)

    def _on_duration(self, dur: int) -> None:
        self.controls.seek.set_range(max(0, dur))
        self.controls.set_times(self.player.position(), dur)
        self._sync_buffer()
        if self._pending_seek > 0 and dur > 1000:
            # duration 已知不代表已经可 seek，等 LoadedMedia/首帧再跳到上次位置。
            QTimer.singleShot(0, self._apply_pending_seek)

    def _apply_pending_seek(self) -> None:
        if self._pending_seek <= 0:
            return
        # 旧媒体 stop()/Loaded 信号可能在新地址挂载前到达；此时 duration 还是
        # 上一条视频的，seek 会被丢掉。等新片首帧、确实进入播放态再恢复。
        if self._loading or self.player.playbackState() == QMediaPlayer.StoppedState:
            return
        dur = self.player.duration()
        if dur <= 1000:
            return
        target = min(self._pending_seek, max(0, dur - 1000))
        self._pending_seek = 0
        if target <= 0:
            return
        # 换源/外部带入的进度按精确值恢复；普通历史续播仍跳过片头和片尾，
        # 避免刚开始就结束。
        if self._resume_exact or 3000 <= target < dur * 0.95:
            self._last_known_position = int(target)
            self.player.setPosition(target)
            self.toast.emit(f"已续播到 {format_clock(target)}")

    def _sync_buffer(self, _progress=None) -> None:
        """把真实的预加载数据画到进度条：HLS 用代理已连续缓存的时长。"""
        dur = max(0, self.player.duration())
        if dur <= 0:
            self.controls.seek.set_buffered([])
            return
        ranges: List[tuple[int, int]] = []
        if not self._cache_key:
            try:
                for iv in self.player.bufferedTimeRange().intervals():
                    a, b = max(0, int(iv.start())), max(0, int(iv.end()))
                    if b > a:
                        ranges.append((a, b))
            except Exception:  # noqa: BLE001 - 不同 Qt 后端支持程度不同
                ranges = []

        # HLS：代理层按分片真实下载情况给出“从 0 连续缓存到哪”。
        # 不再用 QMediaPlayer.bufferProgress 给远端流伪造整条已加载。
        cache_end = 0
        if self._cache_key:
            try:
                cache_end = StreamServer.instance().hls_buffered_ms(self._cache_key)
            except Exception:  # noqa: BLE001
                cache_end = 0
        if cache_end > 0:
            ranges.append((0, min(dur, cache_end)))

        # 本地文件确实是完整可读的；只有本机媒体才允许用 bufferProgress 兜底。
        if not ranges and self._local_media:
            pct = float(self.player.bufferProgress() or 0.0)
            if 0 < pct <= 1.0:
                pct *= 100.0
            end = int(dur * min(max(pct, 0.0), 100.0) / 100.0)
            if end > 0:
                ranges = [(0, end)]

        if ranges != self.controls.seek.buffered:
            self.controls.seek.set_buffered(ranges)

    def _on_state(self, state) -> None:
        playing = state == QMediaPlayer.PlayingState
        self.controls.set_playing(playing)
        if playing:
            self.status.setText("")
            self._show_hint("")
            # 只让“已经在显示”的控制条按正常节奏自动隐藏；不因播放/暂停强制弹出或消失。
            if self.controls.isVisible():
                self._schedule_hide()
        elif state == QMediaPlayer.PausedState:
            self._save_progress(force=True)
        self._sync_center()

    def _on_media_status(self, status) -> None:
        if status == QMediaPlayer.BufferingMedia:
            self.status.setText("")
        elif status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            self.status.setText("")
            QTimer.singleShot(0, self._apply_pending_seek)
        elif status == QMediaPlayer.EndOfMedia:
            # 结束瞬间部分后端会把 position 归零，用 duration 明确标记已看完。
            self._save_progress(force=True, position=self.player.duration())
            if self.detail and self.index + 1 < len(self.detail.all_episodes):
                self._step(1)
            else:
                self._finish_loading()
                self.status.setText("播放结束")
                self._sync_center()

    def _on_error(self, error, message: str) -> None:
        # 签名地址可能过期或被片源拒绝；把这集缓存丢掉，重新解析时不再复用坏地址。
        self._resolved.pop(self._episode_cache_key(self.index))
        self._finish_loading()
        self.status.setText("播放出错")
        raw = f"{message or error}"
        self._show_play_error("这集暂时放不出来", raw, self.index)

    # ------------------------------------------------------------- 视图辅助
    def _show_hint(self, text: str, retry: bool = False) -> None:
        self.hint.setText(text)
        if text:
            if hasattr(self, "notice"):
                self.notice.hide()
            self.hint.show()
            self.retry.setVisible(retry)
            self._layout_overlays()
            self.hint.raise_()
            if retry:
                self.retry.raise_()
        else:
            self.hint.hide()
            self.retry.hide()
        self._sync_center()

    def _show_controls(self) -> None:
        self.unsetCursor()
        self.controls.show()
        if not self._full:
            self.top.show()
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self._schedule_hide()
        self._sync_center()

    def _schedule_hide(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self._hide_timer.start()

    def _on_controls_hover(self, inside: bool) -> None:
        if inside:
            self._hold_controls()
        else:
            self._release_controls()

    def _hold_controls(self) -> None:
        self._hide_timer.stop()

    def _release_controls(self) -> None:
        # 菜单收起/音量松开后，如果鼠标已经离开控制条，恢复正常的自动隐藏节奏。
        if not self.controls.underMouse():
            self._schedule_hide()

    def _auto_hide(self) -> None:
        if self.player.playbackState() != QMediaPlayer.PlayingState:
            return
        # 鼠标停在控制条、菜单/qcombobox 弹出、拖进度或音量时，一律不自动隐藏。
        if (self._dragging or self.controls.underMouse() or self.controls.is_interacting()
                or QApplication.activePopupWidget() is not None):
            return
        self.controls.hide()
        self.top.hide()
        self._preview_timer.stop()
        self.seek_preview.hide()
        self._sync_center()
        if self._full:
            self.setCursor(Qt.BlankCursor)

    def _layout_overlays(self) -> None:
        w, h = self.stage.width(), self.stage.height()
        self.canvas.setGeometry(0, 0, w, h)
        self.top.setGeometry(0, 0, w, 58)
        cw, ch = self.center.width(), self.center.height()
        self.center.setGeometry((w - cw) // 2, (h - ch) // 2, cw, ch)
        self.center.raise_()
        ch = 82
        self.controls.setGeometry(0, h - ch, w, ch)
        if self.hint.isVisible():
            hw = min(560, max(320, w // 2))
            hh = max(88, self.hint.sizeHint().height() + 10)
            self.hint.setGeometry((w - hw) // 2, (h - hh) // 2 - 12, hw, hh)
            if self.retry.isVisible():
                self.retry.setGeometry((w - 110) // 2, (h - hh) // 2 + hh - 30, 110, 30)
        if hasattr(self, "notice") and self.notice.isVisible():
            self.notice.adjustSize()
            nw = min(620, max(380, w // 2))
            self.notice.setFixedWidth(nw)
            nh = max(120, self.notice.sizeHint().height())
            self.notice.setGeometry((w - nw) // 2, (h - nh) // 2, nw, nh)
            self.notice.raise_()
        self._layout_preview()

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self._layout_overlays()

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self._layout_overlays()
        self._show_controls()
        self._sync_center()
        for sc in self._shortcuts:
            sc.setEnabled(True)
        self.setFocus(Qt.OtherFocusReason)

    def hideEvent(self, ev) -> None:  # noqa: N802
        self._click_timer.stop()
        self._on_seek_hover_end()
        self._preview_player.pause()
        for sc in self._shortcuts:
            sc.setEnabled(False)
        super().hideEvent(ev)

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        self._show_controls()
        super().mouseMoveEvent(ev)

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj in (self.video, self.stage):
            t = ev.type()
            if t == QEvent.Resize:
                # 真全屏切换时 stage 会先变宽、布局随后才生效；必须跟着 stage 重排画布，
                # 否则 canvas 仍停在旧宽度，右侧会留出一条选集栏宽的空白。
                self._layout_overlays()
            elif t == QEvent.MouseMove:
                self._show_controls()
                if self._full:
                    self.unsetCursor()
            elif t == QEvent.MouseButtonDblClick and ev.button() == Qt.LeftButton:
                self._click_timer.stop()
                self.set_fullscreen(not self._full)
                return True
            elif t == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
                self.setFocus(Qt.MouseFocusReason)
                self._click_timer.start()
            elif t == QEvent.ContextMenu:
                self._show_context_menu(ev.globalPosition().toPoint())
                return True
            elif t == QEvent.Wheel:
                dy = ev.angleDelta().y()
                if dy:
                    self._nudge_volume(5 if dy > 0 else -5)
                    self._show_controls()
                return True
        return super().eventFilter(obj, ev)

    def _show_context_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu{background:#171b23;color:#e8ecf4;border:1px solid #262c38;padding:4px;}"
            "QMenu::item{padding:6px 20px;border-radius:4px;}"
            "QMenu::item:selected{background:#22304f;}")
        playing = self.player.playbackState() == QMediaPlayer.PlayingState
        menu.addAction("暂停" if playing else "播放").triggered.connect(self.toggle_play)
        menu.addAction("退出全屏" if self._full else "全屏").triggered.connect(
            lambda: self.set_fullscreen(not self._full))
        menu.addAction("取消静音" if self.controls.volume.value() == 0 else "静音").triggered.connect(
            self.toggle_mute)
        if self.spec:
            menu.addAction("下载本集").triggered.connect(self._download_current)
        menu.exec(pos)

    # ------------------------------------------------------------- 全屏 / 侧栏
    def is_fullscreen(self) -> bool:
        return self._full

    def set_fullscreen(self, on: bool) -> None:
        if on == self._full:
            return
        self.fullscreenRequested.emit(on)

    def apply_fullscreen(self, on: bool) -> None:
        """由主窗口在窗口状态切换后回调，保证控件与窗口一致。"""
        self._full = bool(on)
        self.controls.btn_fs.kind = "fullscreen_exit" if on else "fullscreen"
        self.controls.btn_fs.update()
        self.top.setVisible(not on)
        self.controls.btn_list.setVisible(not on and not self._preview_mode)
        if on:
            self.rail.hide()
        elif self._rail_open and not self._preview_mode:
            self.rail.show()
        self._layout_overlays()
        self._show_controls()
        self._sync_center()
        self.setFocus(Qt.OtherFocusReason)
        QTimer.singleShot(0, self._layout_overlays)

    def toggle_rail(self, on: Optional[bool] = None) -> None:
        if self._preview_mode:
            self.rail.hide()
            return
        if self._full:  # 真全屏：画面独占整屏，不允许选集栏重新出现
            self.rail.hide()
            return
        self._rail_open = (not self._rail_open) if on is None else bool(on)
        self.rail.setVisible(self._rail_open and not self._full)
        self.controls.btn_list.set_on(self._rail_open)

    def _go_back(self) -> None:
        if self._full:
            self.set_fullscreen(False)
            return
        self.stop()
        self.backRequested.emit()

    def stop(self) -> None:
        self._save_progress(force=True)
        self._reset_preview()
        self.player.stop()
        self._loading = False

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        key = ev.key()
        if key == Qt.Key_Left:
            self._skip(-10_000)
        elif key == Qt.Key_Right:
            self._skip(10_000)
        elif key == Qt.Key_Up:
            self.controls.volume.setValue(min(100, self.controls.volume.value() + 5))
        elif key == Qt.Key_Down:
            self.controls.volume.setValue(max(0, self.controls.volume.value() - 5))
        else:
            super().keyPressEvent(ev)
