"""全局文本选择 / 复制支持。

目标：客户端里的文案都能像普通文本一样拖选，右键可复制；按钮、表格、
下拉选项等无法做原生文本选择的控件，也提供复制入口。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QGuiApplication, QKeySequence, QPalette, QTextDocument
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QGroupBox,
                               QHeaderView, QLabel, QLineEdit, QListWidget,
                               QMenu, QStatusBar, QTableWidget, QTreeWidget)

_COPY_ALL = "复制全部文字"
_COPY_SELECTED = "复制选中文字"
_COPY_LINK = "复制链接"


def _is_link(value: str) -> bool:
    return isinstance(value, str) and value.startswith(("http://", "https://"))


def _clipboard(text: str) -> None:
    if text:
        QGuiApplication.clipboard().setText(text)


def _plain_text(raw: str) -> str:
    """标签可能是富文本，复制时转成纯文本。"""
    if not raw:
        return ""
    if "<" in raw and ">" in raw:
        doc = QTextDocument()
        doc.setHtml(raw)
        return doc.toPlainText().strip()
    return raw.strip()


def _widget_text(widget) -> str:
    raw = widget.property("copyText")
    if isinstance(raw, str) and raw:
        return _plain_text(raw)
    for attr in ("text", "title", "currentText", "currentMessage"):
        getter = getattr(widget, attr, None)
        if callable(getter):
            try:
                value = getter()
            except Exception:  # noqa: BLE001
                continue
            if isinstance(value, str) and value:
                return _plain_text(value)
    return ""


def _selected_items_text(view) -> str:
    if isinstance(view, QTableWidget):
        return _table_text(view)
    try:
        items = view.selectedItems()
    except Exception:  # noqa: BLE001
        return ""
    if not items:
        return ""
    rows = []
    for item in items:
        try:
            text = item.text() if isinstance(view, QListWidget) else item.text(0)
        except Exception:  # noqa: BLE001
            text = ""
        if text:
            rows.append(text)
    return "\n".join(rows)


def _table_text(view: QTableWidget) -> str:
    items = view.selectedItems()
    if not items:
        cur = view.currentItem()
        return cur.text() if cur else ""
    cells = {(item.row(), item.column()): item.text() for item in items}
    lines = []
    for row in sorted({r for r, _ in cells}):
        cols = sorted((c, text) for (r, c), text in cells.items() if r == row)
        lines.append("\t".join(text for _, text in cols))
    return "\n".join(lines)


def _item_at_event(view, event):
    pos = view.viewport().mapFromGlobal(event.globalPos())
    if isinstance(view, QTableWidget):
        return view.itemAt(pos)
    if isinstance(view, (QListWidget, QTreeWidget)):
        return view.itemAt(pos)
    return None


def _view_of(obj):
    """右键事件常落在 viewport 上，向上找到真正的 item view。"""
    if isinstance(obj, QHeaderView):
        return None
    if isinstance(obj, (QTableWidget, QListWidget, QTreeWidget)):
        return obj
    parent = obj.parentWidget() if hasattr(obj, "parentWidget") else None
    if isinstance(parent, QHeaderView):
        return None
    if isinstance(parent, (QTableWidget, QListWidget, QTreeWidget)):
        return parent
    return None


def _link_for(obj) -> str:
    node = obj
    while node is not None:
        value = node.property("copyLink")
        if _is_link(value):
            return value
        node = node.parentWidget() if hasattr(node, "parentWidget") else None
    return ""


def _item_link(view, event) -> str:
    try:
        item = _item_at_event(view, event)
    except Exception:  # noqa: BLE001
        return ""
    if item is None:
        return ""
    data = item.data(Qt.UserRole) if hasattr(item, "data") else None
    if _is_link(data):
        return data
    text = item.text() if isinstance(view, QTableWidget) else item.text(0)
    return text if _is_link(text) else ""


def _header_text(header: QHeaderView, event) -> str:
    try:
        idx = header.logicalIndexAt(event.pos())
        model = header.model()
        if idx < 0 or model is None:
            return ""
        value = model.headerData(idx, header.orientation(), Qt.DisplayRole)
        return str(value or "")
    except Exception:  # noqa: BLE001
        return ""


def _show_copy_menu(widget, event, extra: Optional[str] = "") -> bool:
    text = _widget_text(widget)
    link = _link_for(widget)
    if not text and not extra and not link:
        return False
    menu = QMenu(widget)
    if text:
        act = menu.addAction(_COPY_ALL)
        act.triggered.connect(lambda _=False, t=text: _clipboard(t))
    if link:
        act_link = menu.addAction(_COPY_LINK)
        act_link.triggered.connect(lambda _=False, t=link: _clipboard(t))
    if extra:
        act_extra = menu.addAction(extra)
        act_extra.triggered.connect(lambda _=False: _clipboard(extra))
    menu.exec(event.globalPos())
    return True


class TextCopyFilter(QObject):
    """装到 QApplication 上，自动处理所有现有/后续创建的控件。"""

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        etype = event.type()
        if etype == QEvent.Polish:
            if isinstance(obj, QLabel):
                self._prepare_label(obj)
            return False
        if etype == QEvent.KeyPress and event.matches(QKeySequence.Copy):
            if isinstance(obj, QLabel):
                text = obj.selectedText() or _widget_text(obj)
                if text:
                    _clipboard(text)
                    return True
            elif isinstance(obj, (QAbstractButton, QGroupBox, QComboBox)):
                text = _widget_text(obj)
                if text:
                    _clipboard(text)
                    return True
            elif isinstance(obj, (QTableWidget, QListWidget, QTreeWidget)):
                text = _table_text(obj) if isinstance(obj, QTableWidget) else _selected_items_text(obj)
                if text:
                    _clipboard(text)
                    return True
            else:
                view = _view_of(obj)
                if view is not None:
                    text = _table_text(view) if isinstance(view, QTableWidget) else _selected_items_text(view)
                    if text:
                        _clipboard(text)
                        return True
            return False
        if etype == QEvent.ContextMenu:
            if isinstance(obj, QLabel):
                selected = obj.selectedText()
                actions = []
                if selected:
                    actions.append((_COPY_SELECTED, selected))
                actions.append((_COPY_ALL, _widget_text(obj)))
                link = _link_for(obj)
                if link:
                    actions.append((_COPY_LINK, link))
                return self._label_menu(obj, event, actions)
            view = _view_of(obj)
            if view is not None:
                if bool(view.property("ownContextMenu")):
                    # 页面自己有右键菜单（如片库的行操作），交给它处理
                    return False
                return self._view_menu(view, event)
            if isinstance(obj, QHeaderView):
                text = _header_text(obj, event)
                if text:
                    return self._label_menu(obj, event, [("复制表头文字", text)])
                return False
            if isinstance(obj, QStatusBar):
                text = _widget_text(obj)
                return self._label_menu(obj, event, [(_COPY_ALL, text)])
            if isinstance(obj, (QAbstractButton, QGroupBox, QComboBox)):
                return _show_copy_menu(obj, event)
            if not isinstance(obj, QLineEdit):
                link = _link_for(obj)
                if link:
                    return self._label_menu(obj, event, [(_COPY_LINK, link)])
        return False

    @staticmethod
    def _prepare_label(label: QLabel) -> None:
        flags = label.textInteractionFlags()
        if not (flags & Qt.TextSelectableByMouse):
            label.setTextInteractionFlags(
                flags | Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            label.setFocusPolicy(Qt.ClickFocus)
            label.setCursor(Qt.IBeamCursor)

    @staticmethod
    def _label_menu(label, event, actions) -> bool:
        items = [(name, text) for name, text in actions if text]
        if not items:
            return False
        menu = QMenu(label)
        for name, text in items:
            act = menu.addAction(name)
            act.triggered.connect(lambda _=False, t=text: _clipboard(t))
        menu.exec(event.globalPos())
        return True

    @staticmethod
    def _view_menu(view, event) -> bool:
        # 右键位置所在单元格 / 条目
        item_text = ""
        try:
            item = _item_at_event(view, event)
            if item is not None:
                item_text = item.text() if isinstance(view, QTableWidget) else item.text(0)
        except Exception:  # noqa: BLE001
            pass
        selected = _table_text(view) if isinstance(view, QTableWidget) else _selected_items_text(view)
        link = _item_link(view, event)
        menu = QMenu(view)
        if item_text:
            act = menu.addAction("复制当前内容")
            act.triggered.connect(lambda _=False, t=item_text: _clipboard(t))
        if link:
            act_link = menu.addAction(_COPY_LINK)
            act_link.triggered.connect(lambda _=False, t=link: _clipboard(t))
        if selected and selected != item_text:
            act = menu.addAction(_COPY_SELECTED)
            act.triggered.connect(lambda _=False, t=selected: _clipboard(t))
        if not item_text and not selected and not link:
            return False
        menu.exec(event.globalPos())
        return True


def install_text_copy(app) -> TextCopyFilter:
    filt = TextCopyFilter(app)
    app.installEventFilter(filt)
    app._text_copy_filter = filt
    pal = app.palette()
    pal.setColor(QPalette.Highlight, QColor("#4d7cff"))
    pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    app.setPalette(pal)
    return filt
