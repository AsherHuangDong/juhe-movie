"""片库剧集总览：把一部剧的所有集集中在一处，缺集用红色空位直接标出。"""

from __future__ import annotations

import os
from typing import Iterable, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ..library import episode_inventory
from .theme import C
from .widgets import ghost, primary


def format_episode_ranges(numbers: Iterable[int], limit: int = 12) -> str:
    """把集号压成“第 2–4、7 集”；超过 limit 段时只报前几段与总数。"""
    values = sorted({int(n) for n in numbers if int(n) > 0})
    if not values:
        return "无"
    parts: List[str] = []
    start = prev = values[0]
    for number in values[1:]:
        if number == prev + 1:
            prev = number
            continue
        parts.append(f"{start}–{prev}" if start != prev else str(start))
        start = prev = number
    parts.append(f"{start}–{prev}" if start != prev else str(start))
    if len(parts) > limit:
        parts = parts[:limit] + [f"等 {len(values)} 集"]
    return "第 " + "、".join(parts) + " 集"


class EpisodeOverviewDialog(QDialog):
    """一部剧的集图：每个方块是一集，红色虚线方块是本地缺集。"""

    playRequested = Signal(str)

    def __init__(self, row: dict, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.row = dict(row or {})
        self.inventory = episode_inventory(self.row)
        self.setWindowTitle(f"剧集总览 · {self.row.get('title') or '未命名作品'}")
        self.resize(820, 560)
        self.setMinimumSize(680, 460)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)

        head = QHBoxLayout()
        left = QVBoxLayout()
        left.setSpacing(2)
        title = QLabel(str(self.row.get("title") or "未命名作品"))
        title.setObjectName("PageTitle")
        title.setWordWrap(True)
        local = int(self.row.get("latest_local") or 0)
        source = int(self.row.get("latest_source") or 0)
        season = int(self.row.get("season") or 1)
        sub = QLabel(f"第 {season} 季 · 本地 {local} 集 · 源最新 {source or '—'} 集")
        sub.setObjectName("PageSub")
        left.addWidget(title)
        left.addWidget(sub)
        head.addLayout(left, 1)
        self.state = QLabel("")
        self.state.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head.addWidget(self.state)
        root.addLayout(head)

        legend = QLabel(
            f'<span style="color:{C["text_dim"]}">图例：</span>'
            f'<span style="color:{C["accent_hi"]}">■ 已有</span>　'
            f'<span style="color:{C["warn"]}">□ 缺集</span>　'
            f'<span style="color:{C["text_mute"]}">点击已有集直接播放</span>')
        legend.setTextFormat(Qt.RichText)
        legend.setObjectName("Mute")
        root.addWidget(legend)

        panel = QFrame()
        panel.setObjectName("Panel")
        panel_lay = QVBoxLayout(panel)
        panel_lay.setContentsMargins(12, 12, 12, 12)
        panel_lay.setSpacing(8)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(4, 4, 4, 4)
        self.grid.setSpacing(7)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.scroll.setWidget(self.grid_host)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        panel_lay.addWidget(self.scroll, 1)
        root.addWidget(panel, 1)

        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.summary)

        bottom = QHBoxLayout()
        self.folder_btn = ghost("打开所在文件夹")
        self.folder_btn.clicked.connect(self._open_folder)
        bottom.addWidget(self.folder_btn)
        bottom.addStretch(1)
        close = primary("关闭")
        close.clicked.connect(self.accept)
        bottom.addWidget(close)
        root.addLayout(bottom)

        self._fill_grid()

    def _fill_grid(self) -> None:
        present = set(self.inventory.get("present") or [])
        paths = self.inventory.get("paths") or {}
        total = int(self.inventory.get("max_episode") or 0)
        missing = list(self.inventory.get("missing") or [])
        if total <= 0:
            empty = QLabel("这一行没有可展开的集数。")
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet(f"color:{C['text_dim']}; padding:30px;")
            self.grid.addWidget(empty, 0, 0, 1, 9)
            self.state.setText("无集数")
            self.state.setStyleSheet(f"color:{C['text_mute']};")
            self.summary.setText("本地和片源都没有给出集数。")
            return

        if missing:
            self.state.setText(f"缺 {len(missing)} 集")
            self.state.setStyleSheet(f"color:{C['warn']}; font-weight:700;")
            self.summary.setText(
                f'<span style="color:{C["warn"]}">缺集：{format_episode_ranges(missing)}</span>'
                f'<span style="color:{C["text_mute"]}">　·　共 {total} 集，本地 {len(present)} 集</span>')
        else:
            self.state.setText("集数完整")
            self.state.setStyleSheet(f"color:{C['ok']}; font-weight:700;")
            self.summary.setText(
                f'<span style="color:{C["ok"]}">无缺集，共 {total} 集</span>')
        self.summary.setTextFormat(Qt.RichText)

        columns = 9
        for number in range(1, total + 1):
            button = QPushButton(str(number))
            button.setObjectName("EpBtn")
            button.setFixedSize(58, 36)
            button.setCursor(Qt.PointingHandCursor)
            if number in present:
                path = str(paths.get(number) or "")
                tip = f"第 {number} 集 · 点击播放"
                if path:
                    tip += f"\n{path}"
                button.setToolTip(tip)
                button.setStyleSheet(
                    f"QPushButton{{background:{C['panel_hi']};border:1px solid {C['accent']};"
                    f"border-radius:7px;color:#fff;font-weight:600;}}"
                    f"QPushButton:hover{{background:{C['accent_soft']};border-color:{C['accent_hi']};}}")
                button.clicked.connect(
                    lambda _=False, n=number: self._play(n))
            else:
                button.setToolTip(f"第 {number} 集 · 本地缺集\n先到详情页或追更管家补齐这一集")
                button.setStyleSheet(
                    f"QPushButton{{background:{C['panel']};border:1px dashed {C['warn']};"
                    f"border-radius:7px;color:{C['warn']};font-weight:600;}}"
                    f"QPushButton:hover{{background:#241d16;border-style:solid;}}")
                button.clicked.connect(
                    lambda _=False, n=number: self._missing(n))
            self.grid.addWidget(button, (number - 1) // columns, (number - 1) % columns)

    def _play(self, number: int) -> None:
        path = str((self.inventory.get("paths") or {}).get(number) or "")
        if not path or not os.path.isfile(path):
            self.summary.setText(
                f'<span style="color:{C["warn"]}">第 {number} 集的本地文件不存在，可能已被移动。</span>')
            return
        self.playRequested.emit(path)
        self.accept()

    def _missing(self, number: int) -> None:
        self.summary.setText(
            f'<span style="color:{C["warn"]}">第 {number} 集本地没有文件；'
            '可到详情页下载，或让追更管家补齐。</span>')

    def _open_folder(self) -> None:
        path = str(self.row.get("path") or "")
        folder = os.path.dirname(path) if path else str(self.row.get("folder") or "")
        if folder and os.path.isdir(folder):
            from .file_ops import reveal_in_explorer
            reveal_in_explorer(path or folder)
