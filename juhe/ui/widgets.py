"""通用控件：封面卡、分区标题、筛选 chip、状态条。"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from . import images
from .theme import C


def _line_icon(kind: str, color: str) -> QIcon:
    """画放大镜 / 叉号图标，避免依赖平台图标主题。"""
    pm = QPixmap(32, 32)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(color), 2.2))
    if kind == "search":
        p.drawEllipse(QRectF(10, 10, 12, 12))
        p.drawLine(QPointF(21, 21), QPointF(25, 25))
    else:
        p.drawLine(QPointF(11, 11), QPointF(21, 21))
        p.drawLine(QPointF(21, 11), QPointF(11, 21))
    p.end()
    return QIcon(pm)


def link_icon(color: str = C["text_dim"]) -> QIcon:
    """两条相扣的链环，用于「复制链接」动作，避免用 emoji。"""
    pm = QPixmap(32, 32)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(16, 16)
    p.rotate(-45)
    p.setPen(QPen(QColor(color), 2.2))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(-13, -5, 12, 10), 5, 5)
    p.drawRoundedRect(QRectF(1, -5, 12, 10), 5, 5)
    p.drawLine(QPointF(-1.5, 0), QPointF(1.5, 0))
    p.end()
    return QIcon(pm)


def link_action(text: str = "复制链接") -> QPushButton:
    btn = ghost(text)
    btn.setIcon(link_icon(C["text_dim"]))
    btn.setIconSize(QSize(15, 15))
    btn.setCursor(Qt.PointingHandCursor)
    return btn



class CoverLabel(QWidget):
    """圆角封面：加载完成前显示渐变占位。"""

    def __init__(self, w: int = 152, h: int = 202, radius: int = 8, parent=None) -> None:
        super().__init__(parent)
        self._w, self._h, self._r = w, h, radius
        self._pm: Optional[QPixmap] = None
        self._text = ""
        self.setFixedSize(w, h)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_text(self, text: str) -> None:
        self._text = text[:2]
        self.update()

    def load(self, url: str, loader=None, referer: str = "") -> None:
        if not url:
            self.update()
            return

        def cb(_url: str, img) -> None:
            if img is None:
                self.update()
                return
            self._pm = images.pixmap(img, self._w, self._h)
            self.update()

        images.fetch(url, cb, loader, referer=referer)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, self._w, self._h), self._r, self._r)
        p.setClipPath(path)
        if self._pm and not self._pm.isNull():
            p.drawPixmap(QRectF(0, 0, self._w, self._h), self._pm,
                         QRectF(self._pm.rect()))
        else:
            grad = QColor(C["panel_hi"])
            p.fillRect(0, 0, self._w, self._h, grad)
            p.setPen(QPen(QColor(C["text_mute"])))
            f = QFont("Microsoft YaHei UI", 22)
            p.setFont(f)
            p.drawText(QRectF(0, 0, self._w, self._h), Qt.AlignCenter, self._text or "影")
        p.end()


class PosterCard(QFrame):
    clicked = Signal(object)

    def __init__(self, item, card_w: int = 152, cover_bytes=None, parent=None) -> None:
        super().__init__(parent)
        self.item = item
        self.setObjectName("Card")
        self.setFixedWidth(card_w)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        if getattr(item, "url", ""):
            self.setProperty("copyLink", item.url)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(7, 7, 7, 9)
        lay.setSpacing(6)

        self.cover = CoverLabel(card_w - 14, int((card_w - 14) * 4 / 3))
        self.cover.set_text(item.title)
        self.cover.load(item.cover, cover_bytes, referer=item.url)
        lay.addWidget(self.cover)
        count = int(getattr(item, "source_count", 1) or 1)
        if count > 1:
            badge = QLabel(f"{count} 源", self.cover)
            badge.setStyleSheet(
                "background:rgba(10,14,22,0.78); color:#eaf0ff; border:1px solid rgba(255,255,255,0.20);"
                "border-radius:6px; padding:1px 6px; font-size:10px; font-weight:600;")
            badge.adjustSize()
            badge.move(max(4, self.cover.width() - badge.width() - 6), 6)
            badge.raise_()

        title = QLabel(item.title or "未命名")
        title.setWordWrap(False)
        title.setFixedHeight(20)
        title.setStyleSheet(f"color:{C['text']}; font-size:12px; font-weight:600;")
        title.setProperty("copyText", item.title or "未命名")
        title.setToolTip(item.title or "")
        fm = title.fontMetrics()
        title.setText(fm.elidedText(item.title or "未命名", Qt.ElideRight, card_w - 22))
        lay.addWidget(title)

        sub = QLabel(item.sub or item.source_name or "")
        sub.setStyleSheet(f"color:{C['text_mute']}; font-size:11px;")
        sub.setProperty("copyText", item.sub or item.source_name or "")
        fm2 = sub.fontMetrics()
        sub.setText(fm2.elidedText(item.sub or item.source_name or "", Qt.ElideRight, card_w - 22))
        lay.addWidget(sub)

        # 文案可以拖选；单击未选中的文字仍然按原来的整卡点击处理。
        self._text_labels = (title, sub)
        self._text_press = None
        self._text_drag = False
        self._suppress_card_click = False
        for lbl in self._text_labels:
            lbl.installEventFilter(self)

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj in getattr(self, "_text_labels", ()):
            if ev.type() == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
                self._text_press = ev.position()
                self._text_drag = False
                self._suppress_card_click = False
            elif ev.type() == QEvent.MouseMove and self._text_press is not None:
                if (ev.position() - self._text_press).manhattanLength() > 4:
                    self._text_drag = True
                    self._suppress_card_click = True
            elif ev.type() == QEvent.MouseButtonRelease and ev.button() == Qt.LeftButton:
                dragged = self._text_drag
                self._text_press = None
                self._text_drag = False
                if dragged:
                    QTimer.singleShot(0, self._clear_suppress)
                elif not obj.hasSelectedText():
                    self.clicked.emit(self.item)
                    return True
        return super().eventFilter(obj, ev)

    def _clear_suppress(self) -> None:
        self._suppress_card_click = False

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        self._suppress_card_click = False
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if self._suppress_card_click:
            self._suppress_card_click = False
            return
        if ev.button() == Qt.LeftButton and self.rect().contains(ev.position().toPoint()):
            self.clicked.emit(self.item)
        super().mouseReleaseEvent(ev)


class SectionHeader(QWidget):
    def __init__(self, title: str, note: str = "", parent=None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.title = QLabel(title)
        self.title.setObjectName("SectionTitle")
        self.note = QLabel(note)
        self.note.setObjectName("SectionNote")
        lay.addWidget(self.title)
        lay.addWidget(self.note)
        lay.addStretch(1)

    def set_text(self, title: str, note: str = "") -> None:
        self.title.setText(title)
        self.note.setText(note)


def chip(text: str, checkable: bool = True, size: int = 13) -> QPushButton:
    btn = QPushButton(text)
    btn.setObjectName("Chip")
    btn.setCheckable(checkable)
    btn.setCursor(Qt.PointingHandCursor)
    btn.setStyleSheet(f"font-size:{size}px;")
    return btn


def primary(text: str) -> QPushButton:
    btn = QPushButton(text)
    btn.setObjectName("Primary")
    btn.setCursor(Qt.PointingHandCursor)
    return btn


def ghost(text: str) -> QPushButton:
    btn = QPushButton(text)
    btn.setObjectName("Ghost")
    btn.setCursor(Qt.PointingHandCursor)
    return btn


class SearchEdit(QLineEdit):
    """胶囊搜索框：右侧放大镜 / 清空；输入停顿后再搜索，避免每个按键都请求。"""

    searchChanged = Signal(str)
    DEBOUNCE_MS = 320
    HEIGHT = 38
    RADIUS = 19

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("SearchEdit")
        self.setPlaceholderText("搜索剧名 / 标签")
        self.setClearButtonEnabled(False)
        self.setFixedHeight(self.HEIGHT)
        self.setFrame(False)
        self.setTextMargins(16, 0, 76, 0)
        # 背景与边框由 paintEvent 画，避免 QSS 在 Windows 上盖掉自绘焦点光晕
        self.setStyleSheet("QLineEdit#SearchEdit { background: transparent; border: none; padding: 0; }")

        self._hover = False
        self._find_btn = self._icon_button("search", C["text_mute"], "搜索")
        self._find_btn.clicked.connect(self.setFocus)
        self._clear_btn = self._icon_button("clear", C["text_dim"], "清空搜索")
        self._clear_btn.clicked.connect(self.clear)
        self._clear_btn.hide()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.DEBOUNCE_MS)
        self._timer.timeout.connect(self._emit_now)
        self._last = ""

        self.textChanged.connect(self._on_text)
        self.returnPressed.connect(self._emit_now)
        self.editingFinished.connect(self._emit_now)
        self._place_buttons()

    def _icon_button(self, kind: str, color: str, tip: str) -> QToolButton:
        btn = QToolButton(self)
        btn.setIcon(_line_icon(kind, color))
        btn.setIconSize(QSize(18, 18))
        btn.setFixedSize(28, 28)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFocusPolicy(Qt.NoFocus)
        btn.setToolTip(tip)
        btn.setStyleSheet(
            "QToolButton { background: transparent; border: none; border-radius: 14px; }"
            "QToolButton:hover { background: rgba(255,255,255,0.07); }"
            "QToolButton:pressed { background: rgba(255,255,255,0.13); }"
        )
        return btn

    def _place_buttons(self) -> None:
        y = (self.height() - 28) // 2
        self._find_btn.move(self.width() - 12 - 28, y)
        self._clear_btn.move(self._find_btn.x() - 30, y)
        self._find_btn.raise_()
        self._clear_btn.raise_()

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self._place_buttons()

    def enterEvent(self, ev) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(ev)

    def focusInEvent(self, ev) -> None:  # noqa: N802
        super().focusInEvent(ev)
        self._find_btn.setIcon(_line_icon("search", C["accent_hi"]))
        self.update()

    def focusOutEvent(self, ev) -> None:  # noqa: N802
        super().focusOutEvent(ev)
        self._find_btn.setIcon(_line_icon("search", C["text_mute"]))
        self.update()

    def paintEvent(self, ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        focus = self.hasFocus()
        fill = "#1b2230" if focus else ("#171d28" if self._hover else "#151a23")
        border = C["accent"] if focus else ("#3a465c" if self._hover else "#222a37")
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        p.setBrush(QColor(fill))
        p.setPen(QPen(QColor(border), 2 if focus else 1))
        p.drawRoundedRect(rect, self.RADIUS - 0.5, self.RADIUS - 0.5)
        if focus:
            # 内圈一层很淡的强调色，等效于设计稿 3px 外发光的暗色版本
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(77, 124, 255, 48), 3))
            p.drawRoundedRect(rect.adjusted(3, 3, -3, -3),
                              self.RADIUS - 3, self.RADIUS - 3)
        p.end()
        super().paintEvent(ev)

    def _on_text(self, text: str) -> None:
        self._clear_btn.setVisible(bool(text))
        if text:
            self._clear_btn.raise_()
            self._timer.start()
        else:
            # 清空要立刻退出搜索态，不再等防抖
            self._timer.stop()
            self._emit_now()

    def _emit_now(self) -> None:
        self._timer.stop()
        text = self.text().strip()
        if text == self._last:
            return
        self._last = text
        self.searchChanged.emit(text)

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if ev.key() == Qt.Key_Escape and self.text():
            self.clear()
            return
        super().keyPressEvent(ev)

    def set_text_silently(self, text: str) -> None:
        """外部同步文本时不触发搜索。"""
        self.blockSignals(True)
        self.setText(text)
        self.blockSignals(False)
        self._last = text.strip()
        self._clear_btn.setVisible(bool(text))



class StatRow(QWidget):
    """下载页顶部统计：总数/进行中/已完成 + 总体进度。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel("暂无任务")
        self.label.setObjectName("Dim")
        lay.addWidget(self.label)
        lay.addStretch(1)


def hline() -> QFrame:
    line = QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet(f"background:{C['line']};")
    return line


def elide(label: QLabel, text: str, width: int) -> None:
    label.setText(label.fontMetrics().elidedText(text, Qt.ElideRight, width))
    label.setProperty("copyText", text)
