"""自适应网格布局：按可用宽度换行，避免固定列数导致的横向溢出。"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QSizePolicy, QWidget


class FlowLayout(QLayout):
    def __init__(self, parent: QWidget | None = None, margin: int = 0,
                 h_spacing: int = 14, v_spacing: int = 16) -> None:
        super().__init__(parent)
        self.setContentsMargins(margin, margin, margin, margin)
        self._h = h_spacing
        self._v = v_spacing
        self._items = []
        self.setSpacing(0)

    def __del__(self) -> None:
        while self._items:
            item = self._items.pop()
            del item

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientations:  # noqa: N802
        return Qt.Orientations(Qt.Orientation(0))

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_h = eff.x(), eff.y(), 0
        for item in self._items:
            w = item.sizeHint()
            if x + w.width() > eff.right() + 1 and line_h > 0:
                x = eff.x()
                y += line_h + self._v
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), w))
            x += w.width() + self._h
            line_h = max(line_h, w.height())
        return y + line_h - rect.y() + m.bottom()


class FlowWidget(QWidget):
    """带 FlowLayout 的容器，高度跟着宽度走。"""

    def __init__(self, parent: QWidget | None = None, h_spacing: int = 14,
                 v_spacing: int = 16) -> None:
        super().__init__(parent)
        self._flow = FlowLayout(self, 0, h_spacing, v_spacing)
        # 不要用 Minimum：QSizePolicy.Minimum 会把 sizeHint 当成最小高度，
        # 而 FlowLayout 在宽度未知时会按单列算出很高的 heightForWidth。
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.setLayout(self._flow)

    def _layout_width(self) -> int:
        width = self.width()
        if width > 1:
            return width
        parent = self.parentWidget()
        if parent is not None and parent.width() > 1:
            return parent.width()
        return 1200

    def sizeHint(self) -> QSize:  # noqa: N802
        width = self._layout_width()
        return QSize(width, self._flow.heightForWidth(width))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        # 按当前可用宽度算完整高度：只报一行会被 QVBoxLayout 裁掉后面的行。
        width = self._layout_width()
        return QSize(0, self._flow.heightForWidth(width))

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self.updateGeometry()

    def add(self, widget: QWidget) -> None:
        self._flow.addWidget(widget)
        widget.setParent(self)

    def clear(self) -> None:
        while self._flow.count():
            item = self._flow.takeAt(0)
            w = item.widget() if item else None
            if w:
                w.setParent(None)
                w.deleteLater()
        self._flow.update()
