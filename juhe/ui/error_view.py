"""错误展示：人话标题 + 技术详情 + 本机日志路径，详情页/播放器/下载页共用。"""

from __future__ import annotations

import html
from typing import Optional, Tuple

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

from ..applog import log_path, record_exception
from ..errors import ErrorInfo, humanize_error
from .theme import C


def incident(scope: str, error: object, context: str = "") -> Tuple[ErrorInfo, str]:
    """把异常变成界面文案，同时落一条本机日志；两次展示复用同一路径。"""
    info = humanize_error(error)
    path = record_exception(scope, error, context=context)
    return info, path


def log_link_html(path: str) -> str:
    url = QUrl.fromLocalFile(path).toString()
    return (f'<span style="color:{C["text_mute"]}">日志：</span>'
            f'<a href="{html.escape(url, quote=True)}" style="color:{C["accent_hi"]}">'
            f'打开 {html.escape(path)}</a>')


def open_log_file(path: str) -> bool:
    if not path:
        return False
    return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(path)))


class ErrorDialog(QDialog):
    """可复核的错误详情：不弹一句笼统报错，给原文、分类和日志入口。"""

    def __init__(self, parent: Optional[QWidget], info: ErrorInfo, path: str,
                 context: str = "") -> None:
        super().__init__(parent)
        self.info = info
        self.path = path
        self.context = context
        self.setWindowTitle("错误详情")
        self.setMinimumWidth(560)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        title = QLabel(info.title)
        title.setStyleSheet(f"color:{C['warn']}; font-size:16px; font-weight:700;")
        root.addWidget(title)
        hint = QLabel(info.hint)
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{C['text_dim']}; font-size:12px;")
        root.addWidget(hint)

        raw = QPlainTextEdit()
        raw.setReadOnly(True)
        raw.setPlainText(info.detail or "没有更多技术信息")
        raw.setMinimumHeight(130)
        raw.setStyleSheet(
            f"QPlainTextEdit{{background:{C['bg_soft']};color:{C['text_dim']};"
            f"border:1px solid {C['line']};border-radius:8px;padding:8px;"
            f"font-family:Consolas,'Microsoft YaHei UI',monospace;font-size:12px;}}")
        root.addWidget(raw, 1)

        path_label = QLabel()
        path_label.setTextFormat(Qt.RichText)
        path_label.setOpenExternalLinks(True)
        path_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        path_label.setWordWrap(True)
        path_label.setText(log_link_html(path))
        path_label.setStyleSheet(f"color:{C['text_mute']}; font-size:11px;")
        root.addWidget(path_label)

        row = QHBoxLayout()
        row.addStretch(1)
        btn_copy = QPushButton("复制技术详情")
        btn_copy.clicked.connect(
            lambda: self._copy(f"{info.title}\n{info.detail}\n{path}"))
        btn_log = QPushButton("打开日志")
        btn_log.setObjectName("Primary")
        btn_log.clicked.connect(lambda: open_log_file(path))
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_copy)
        row.addWidget(btn_log)
        row.addWidget(btn_close)
        root.addLayout(row)

    def _copy(self, text: str) -> None:
        QApplication.clipboard().setText(text)


def show_error_dialog(parent: Optional[QWidget], scope: str, error: object,
                      context: str = "") -> ErrorDialog:
    info, path = incident(scope, error, context)
    dlg = ErrorDialog(parent, info, path, context)
    dlg.exec()
    return dlg


__all__ = ["ErrorDialog", "incident", "log_link_html", "log_path", "open_log_file",
           "show_error_dialog"]
