"""通用控件：封面卡、分区标题、筛选 chip、状态条。"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath,
                           QPen, QPixmap, QTextLayout)
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QProgressBar, QPushButton, QSizePolicy, QToolButton, QVBoxLayout,
                               QWidget)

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



class ElidedLabel(QLabel):
    """按可用宽度省略的说明文字；窄窗口下不把同一行的按钮顶出边界。"""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(parent)
        self._full = str(text or "")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self.setToolTip(self._full)
        self._apply()

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = str(text or "")
        self.setToolTip(self._full)
        self._apply()

    def fullText(self) -> str:  # noqa: N802
        return self._full

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self._apply()

    def _apply(self) -> None:
        width = max(0, self.width() - 2)
        if width <= 0:
            super().setText(self._full)
            return
        super().setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, width))


class CoverLabel(QWidget):
    """圆角封面：加载完成前显示渐变占位。"""

    def __init__(self, w: int = 152, h: int = 202, radius: int = 8, parent=None) -> None:
        super().__init__(parent)
        self._w, self._h, self._r = w, h, radius
        self._pm: Optional[QPixmap] = None
        self._text = ""
        self._placeholder_px = max(12, min(16, int(min(w, h) * 0.10)))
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
            # 占位字不再用固定 22pt：150% 缩放下会压住标题区。
            self._placeholder_px = max(12, min(16, int(min(self._w, self._h) * 0.10)))
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(self._placeholder_px)
            p.setFont(f)
            p.drawText(QRectF(0, 0, self._w, self._h), Qt.AlignCenter, self._text or "影")
        p.end()


def fit_two_lines(text: str, font: QFont, width: int) -> str:
    """把标题压到最多两行：第二行超宽时在行尾省略。

    QLabel 的 wordWrap 会继续排第三行，而卡片高度固定两行，最后一行
    只露出半截字符，看起来像一串多余的点。这里用 QTextLayout 按真实
    字体宽度先断行，再把第二行剩余的全文交给 elidedText，保证只出现
    两行、且省略号落在第二行行尾。
    """
    text = " ".join(str(text or "").split())
    width = max(1, int(width or 1))
    if not text:
        return ""
    fm = QFontMetrics(font)
    layout = QTextLayout(text, font)
    layout.beginLayout()
    spans: list[tuple[int, int]] = []
    while len(spans) < 2:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        spans.append((line.textStart(), line.textLength()))
    layout.endLayout()
    if not spans:
        return fm.elidedText(text, Qt.ElideRight, width)
    first = text[spans[0][0]:spans[0][0] + spans[0][1]].strip()
    if len(spans) == 1:
        return first
    rest = text[spans[1][0]:].strip()
    second = fm.elidedText(rest, Qt.ElideRight, width) if rest else ""
    return f"{first}\n{second}" if second else first


class PosterCard(QAbstractButton):
    """作品卡：整卡一个 Button。

    无障碍树里必须是带作品名的 Button；鼠标点在封面、标题、标签任意位置都由卡片本身
    接收，不再让 QLabel 的文本选择吞掉点击。Tab 可聚焦，Enter/空格进详情。
    """

    activated = Signal(object)

    def __init__(self, item, card_w: int = 152, cover_bytes=None, parent=None) -> None:
        super().__init__(parent)
        self.item = item
        self.setObjectName("Card")
        self.setText(item.title or "未命名")
        self.setAccessibleName(item.title or "未命名")
        self.setAccessibleDescription(item.sub or item.source_name or "")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFixedWidth(card_w)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        if getattr(item, "url", ""):
            self.setProperty("copyLink", item.url)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(7, 7, 7, 9)
        lay.setSpacing(6)

        self.cover = CoverLabel(card_w - 14, int((card_w - 14) * 4 / 3))
        self.cover.set_text(item.title)
        cover_ref = item.url
        first_preview = (list(getattr(item, "previews", []) or []) or [None])[0]
        if first_preview is not None and getattr(first_preview, "cover", "") == item.cover:
            cover_ref = getattr(first_preview, "url", "") or cover_ref
        self.cover.load(item.cover, cover_bytes, referer=cover_ref)
        lay.addWidget(self.cover)
        count = int(getattr(item, "source_count", 1) or 1)
        if count > 1:
            badge = QLabel(f"{count} 源", self.cover)
            badge.setStyleSheet(
                "background:rgba(10,14,22,0.78); color:#eaf0ff; border:1px solid rgba(255,255,255,0.20);"
                "border-radius:6px; padding:1px 6px; font-size:10px; font-weight:600;")
            badge.adjustSize()
            badge.move(max(4, self.cover.width() - badge.width() - 6), 6)
            badge.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            badge.raise_()

        previews = list(getattr(item, "previews", []) or [])
        if previews or getattr(item, "preview_only", False):
            text = "仅预告" if getattr(item, "preview_only", False) else "预告"
            badge = QLabel(text, self.cover)
            badge.setStyleSheet(
                "background:rgba(232,168,72,0.92); color:#1a1206; border:1px solid rgba(255,255,255,0.35);"
                "border-radius:6px; padding:1px 6px; font-size:10px; font-weight:700;")
            badge.setToolTip("本作品另有预告/视频简介，详情页可单独播放")
            badge.adjustSize()
            badge.move(6, 6)
            badge.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            badge.raise_()

        title = QLabel()
        self.title_label = title
        title.setTextFormat(Qt.PlainText)
        title.setWordWrap(False)
        title.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        title.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        title.setStyleSheet(f"color:{C['text']}; font-size:12px; font-weight:600;")
        title.ensurePolished()
        fm = title.fontMetrics()
        # 标题最多两行，第二行超宽时在行尾省略；不能再让 QLabel 把
        # 第三行排到固定高度之外，露出半截字。
        title.setFixedHeight(fm.lineSpacing() * 2 + 4)
        display_title = getattr(item, "display_title", "") or item.title or "未命名"
        original_title = item.title or "未命名"
        title.setText(fit_two_lines(display_title, title.font(), card_w - 22))
        title.setProperty("copyText", original_title)
        title.setToolTip(original_title if display_title == original_title
                         else f"{display_title}\n原文：{original_title}")
        lay.addWidget(title)

        sub = QLabel(item.sub or item.source_name or "")
        self.sub_label = sub
        sub.setTextFormat(Qt.PlainText)
        sub.setStyleSheet(f"color:{C['text_mute']}; font-size:11px;")
        sub.setProperty("copyText", item.sub or item.source_name or "")
        fm2 = sub.fontMetrics()
        sub.setText(fm2.elidedText(item.sub or item.source_name or "", Qt.ElideRight, card_w - 22))
        lay.addWidget(sub)

        # 整卡是按钮：子控件全部让出鼠标，任何位置都落到 Button 自己。
        for child in (self.cover, title, sub):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        lay.activate()
        self.setFixedHeight(max(220, lay.sizeHint().height()))
        self.clicked.connect(lambda _checked=False: self.activated.emit(self.item))

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.width(), self.height())

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        bg = QColor(C["accent_soft"] if self.isDown() else
                    (C["panel_hi"] if self.underMouse() else C["panel"]))
        border = QColor(C["accent"] if (self.underMouse() or self.hasFocus()) else C["line"])
        p.setBrush(bg)
        p.setPen(QPen(border, 1))
        p.drawRoundedRect(rect, 10, 10)
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(C["accent_hi"]), 2))
            p.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 8, 8)
        p.end()

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
            ev.accept()
            return
        super().keyPressEvent(ev)

    def enterEvent(self, ev) -> None:  # noqa: N802
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self.update()
        super().leaveEvent(ev)

    def focusInEvent(self, ev) -> None:  # noqa: N802
        self.update()
        super().focusInEvent(ev)

    def focusOutEvent(self, ev) -> None:  # noqa: N802
        self.update()
        super().focusOutEvent(ev)



class DownloadProgressCell(QWidget):
    """下载进度单元格：失败/取消后不再保留“还在下”的蓝条，改灰红并写“已停止（N%）”。"""

    def __init__(self, pct: float = 0.0, state: str = "wait", parent=None) -> None:
        super().__init__(parent)
        self.state = state
        self.pct = pct
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        self.label = QLabel("")
        self.label.setStyleSheet("font-size:11px; background:transparent;")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(max(0, min(100, round(float(pct)))))
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        lay.addWidget(self.label)
        lay.addWidget(self.bar)
        self.set_state(pct, state)

    def set_state(self, pct: float, state: str) -> None:
        self.state = str(state or "wait")
        self.pct = max(0.0, min(100.0, float(pct or 0.0)))
        value = int(round(self.pct))
        if self.state in ("fail", "cancel"):
            self.label.setText(f"已停止（{value}%）")
            # 失败 = 灰红；取消 = 中性灰。两者都不再使用“下载中”的蓝色。
            chunk = "#b45b65" if self.state == "fail" else "#7d8797"
            color = C["err"] if self.state == "fail" else C["text_dim"]
            tip = f"已停止在 {value}%，不会继续下载"
        elif self.state == "done":
            self.label.setText("100%")
            chunk = C["ok"]
            color = C["ok"]
            tip = "已完成 100%"
        elif self.state == "pause":
            self.label.setText(f"已暂停（{value}%）")
            chunk = "#7d8797"
            color = C["text_dim"]
            tip = f"已暂停在 {value}%"
        elif self.state == "run":
            self.label.setText(f"{value}%")
            chunk = C["accent"]
            color = C["accent_hi"]
            tip = f"下载中 {value}%"
        elif self.state == "wait":
            self.label.setText("排队")
            chunk = "#566176"
            color = C["text_mute"]
            tip = "等待开始"
        else:
            self.label.setText(f"{value}%")
            chunk = C["accent"]
            color = C["text_dim"]
            tip = f"{value}%"
        self.label.setStyleSheet(f"font-size:11px; color:{color}; background:transparent;")
        self.bar.setValue(value)
        self.bar.setStyleSheet(
            f"QProgressBar{{background:#232b39;border:none;border-radius:2px;}}"
            f"QProgressBar::chunk{{background:{chunk};border-radius:2px;}}")
        self.setToolTip(tip)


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
