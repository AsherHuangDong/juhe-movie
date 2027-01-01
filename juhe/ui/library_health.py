"""片库健康中心与内容护照：把后台体检结果变成可看、可定位的前台信息。"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import library_health as lh
from ..config import DATA_DIR
from ..net import human_size
from .async_task import run_async
from .file_ops import reveal_in_explorer
from .theme import C
from .widgets import ghost, primary


def _fmt_duration(seconds: float) -> str:
    seconds = max(0, int(seconds or 0))
    if not seconds:
        return "—"
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _fmt_bitrate(bps: int) -> str:
    return f"{max(0, int(bps or 0)) // 1000} kbps" if bps else "—"


def _severity_color(severity: str) -> str:
    return {"error": C["err"], "warn": C["warn"], "info": C["accent_hi"]}.get(
        severity, C["text_dim"])


def _dialog_base(dialog: QDialog, title: str, width: int, height: int) -> QVBoxLayout:
    dialog.setWindowTitle(title)
    dialog.resize(width, height)
    dialog.setMinimumSize(min(width, 760), min(height, 480))
    root = QVBoxLayout(dialog)
    root.setContentsMargins(20, 18, 20, 16)
    root.setSpacing(10)
    return root


class LibraryHealthDialog(QDialog):
    """整库体检：先给结论，再给可定位的证据，不做任何破坏性操作。"""

    def __init__(self, rows: List[dict], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.rows = list(rows or [])
        self.report: Dict[str, object] = {}
        self._alive = True

        root = _dialog_base(self, "片库健康", 940, 600)

        head = QHBoxLayout()
        left = QVBoxLayout()
        left.setSpacing(2)
        title = QLabel("片库健康")
        title.setObjectName("PageTitle")
        self.summary = QLabel("正在读取本地文件…")
        self.summary.setObjectName("PageSub")
        left.addWidget(title)
        left.addWidget(self.summary)
        head.addLayout(left)
        head.addStretch(1)
        self.rescan = ghost("重新体检")
        self.rescan.clicked.connect(self._start_scan)
        head.addWidget(self.rescan)
        root.addLayout(head)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.filter = QComboBox()
        self.filter.addItems(["全部", "错误", "待确认", "提示"])
        self.filter.currentIndexChanged.connect(lambda _=None: self._populate())
        bar.addWidget(self.filter)
        self.note = QLabel("只读检查，不会修改或删除媒体文件")
        self.note.setObjectName("Mute")
        bar.addWidget(self.note)
        bar.addStretch(1)
        root.addLayout(bar)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["级别", "作品", "问题", "证据", "文件"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(True)
        self.table.doubleClicked.connect(lambda _=None: self._locate_file())
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.setSectionResizeMode(4, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 70)
        self.table.setColumnWidth(1, 210)
        self.table.setColumnWidth(3, 260)
        self.table.setColumnWidth(4, 200)
        root.addWidget(self.table, 1)

        self.empty = QLabel("未发现明显问题。")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setStyleSheet(f"color:{C['text_dim']}; padding:28px;")
        self.empty.hide()
        root.addWidget(self.empty)

        bottom = QHBoxLayout()
        self.locate_btn = primary("定位文件")
        self.locate_btn.clicked.connect(self._locate_file)
        self.open_btn = ghost("打开所在文件夹")
        self.open_btn.clicked.connect(self._open_folder)
        self.copy_btn = ghost("复制路径")
        self.copy_btn.clicked.connect(self._copy_path)
        bottom.addWidget(self.locate_btn)
        bottom.addWidget(self.open_btn)
        bottom.addWidget(self.copy_btn)
        self.export_btn = ghost("导出清单")
        self.export_btn.setToolTip("把当前筛选下的体检问题导出为 CSV 或 JSON")
        self.export_btn.clicked.connect(self._export_issues)
        self.export_btn.setEnabled(False)
        bottom.addWidget(self.export_btn)
        bottom.addStretch(1)
        close = primary("关闭")
        close.clicked.connect(self.accept)
        bottom.addWidget(close)
        root.addLayout(bottom)

        self._start_scan()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._alive = False
        super().closeEvent(event)

    def _start_scan(self) -> None:
        self.rescan.setEnabled(False)
        self.summary.setText("正在体检，首次运行需要读取每个文件的头部信息…")
        self.note.setText("只读检查，不会修改或删除媒体文件")
        self.table.setRowCount(0)
        self.empty.hide()
        run_async(lambda: lh.scan_library_health(self.rows),
                  self._on_report, self._on_error)

    def _on_error(self, message: str) -> None:
        if not self._alive:
            return
        self.rescan.setEnabled(True)
        self.summary.setText(f"体检失败：{message}")

    def _on_report(self, report: object) -> None:
        if not self._alive:
            return
        self.report = dict(report or {})
        summary = self.report.get("summary") or {}
        error = int(summary.get("error") or 0)
        warn = int(summary.get("warn") or 0)
        info = int(summary.get("info") or 0)
        checked = int(self.report.get("checked_files") or 0)
        cached = int(self.report.get("cached_files") or 0)
        self.summary.setText(
            f"错误 {error} · 待确认 {warn} · 提示 {info}　"
            f"已检查 {checked} 个文件，缓存命中 {cached} 个")
        self.note.setText(
            f"上次体检 {self.report.get('generated_at') or '—'} · "
            "只读检查，不会修改或删除文件")
        self.rescan.setEnabled(True)
        self._populate()

    def _filtered_issues(self) -> List[dict]:
        issues = list(self.report.get("issues") or [])
        mode = self.filter.currentText()
        if mode == "错误":
            return [x for x in issues if x.get("severity") == "error"]
        if mode == "待确认":
            return [x for x in issues if x.get("severity") == "warn"]
        if mode == "提示":
            return [x for x in issues if x.get("severity") == "info"]
        return issues

    def _populate(self) -> None:
        issues = self._filtered_issues()
        self.table.setRowCount(0)
        for issue in issues:
            r = self.table.rowCount()
            self.table.insertRow(r)
            sev = str(issue.get("severity") or "info")
            level = QTableWidgetItem(lh.severity_text(sev))
            level.setForeground(QColor(_severity_color(sev)))
            level.setData(Qt.UserRole, issue)
            self.table.setItem(r, 0, level)

            title = str(issue.get("title") or "未命名")
            season = int(issue.get("season") or 1)
            episode = int(issue.get("episode") or 0)
            where = f"{title} · 第 {season} 季" + (f" 第 {episode} 集" if episode else "")
            t = QTableWidgetItem(where)
            t.setToolTip(str(issue.get("path") or ""))
            self.table.setItem(r, 1, t)
            self.table.setItem(r, 2, QTableWidgetItem(str(issue.get("message") or "")))
            evidence = QTableWidgetItem(str(issue.get("evidence") or ""))
            evidence.setToolTip(str(issue.get("path") or ""))
            self.table.setItem(r, 3, evidence)
            file_path = str(issue.get("path") or "")
            file_item = QTableWidgetItem(
                os.path.basename(file_path) if file_path else "— 整剧集数缺口")
            file_item.setToolTip(file_path or "该问题针对整部剧的集数连续性，没有单个文件")
            if not file_path:
                file_item.setForeground(QColor(C["text_mute"]))
            self.table.setItem(r, 4, file_item)
        self.table.resizeRowsToContents()
        self.table.setVisible(bool(issues))
        self.empty.setVisible(not issues)
        self.export_btn.setEnabled(bool(issues))
        if not issues:
            mode = self.filter.currentText()
            if mode == "全部" and not (self.report.get("issues") or []):
                self.empty.setText("未发现明显问题。片库文件都能正常读取。")
            else:
                self.empty.setText("当前筛选下没有项目。")

    def _selected_path(self) -> str:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return ""
        item = self.table.item(rows[0].row(), 0)
        issue = item.data(Qt.UserRole) if item else None
        return str((issue or {}).get("path") or "") if isinstance(issue, dict) else ""

    def _locate_file(self) -> None:
        path = self._selected_path()
        if not path:
            self.note.setText("这个问题针对整部剧，没有单个文件可定位。")
            return
        if not reveal_in_explorer(path):
            self.note.setText("文件不存在，或文件管理器无法定位；可先复制路径核对。")

    def _export_issues(self) -> None:
        issues = self._filtered_issues()
        if not issues:
            self.note.setText("当前筛选下没有问题可导出。")
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        default = os.path.join(DATA_DIR, f"juhe-library-health-{stamp}.csv")
        path, _ = QFileDialog.getSaveFileName(
            self, "导出片库体检清单", default,
            "CSV 清单 (*.csv);;JSON 清单 (*.json)")
        if not path:
            return
        if not os.path.splitext(path)[1]:
            path += ".csv"
        if os.path.splitext(path)[1].lower() not in (".csv", ".json"):
            self.note.setText("导出格式只支持 CSV 或 JSON。")
            return
        try:
            lh.export_issues(path, issues, self.report)
        except (OSError, ValueError) as exc:
            self.note.setText(f"导出失败：{exc}")
            return
        self.note.setText(f"已导出 {len(issues)} 项：{os.path.basename(path)}")
        self.note.setToolTip(path)

    def _open_folder(self) -> None:
        path = self._selected_path()
        if not path:
            return
        folder = os.path.dirname(path)
        if os.path.isdir(folder):
            os.startfile(folder)  # noqa: S606

    def _copy_path(self) -> None:
        path = self._selected_path()
        if path:
            QGuiApplication.clipboard().setText(path)


class PassportDialog(QDialog):
    """一部剧的内容护照：文件版本、画质、时长与健康证据。"""

    def __init__(self, row: dict, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.row = dict(row or {})
        self._alive = True

        root = _dialog_base(self, "内容护照", 980, 580)
        head = QHBoxLayout()
        left = QVBoxLayout()
        left.setSpacing(2)
        title = QLabel(str(self.row.get("title") or "未命名作品"))
        title.setObjectName("PageTitle")
        bits = [f"第 {int(self.row.get('season') or 1)} 季"]
        local = int(self.row.get("latest_local") or 0)
        source = int(self.row.get("latest_source") or 0)
        if local:
            bits.append(f"本地第 {local} 集")
        if source:
            bits.append(f"源第 {source} 集")
        sub = QLabel(" · ".join(bits))
        sub.setObjectName("PageSub")
        left.addWidget(title)
        left.addWidget(sub)
        head.addLayout(left)
        head.addStretch(1)
        self.state = QLabel("正在读取文件…")
        self.state.setObjectName("Dim")
        head.addWidget(self.state)
        root.addLayout(head)

        self.issues = QLabel("")
        self.issues.setWordWrap(True)
        self.issues.setStyleSheet(f"color:{C['text_dim']}; background:{C['panel']};"
                                  f"border:1px solid {C['line']}; border-radius:8px;"
                                  "padding:9px 12px;")
        root.addWidget(self.issues)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["集数", "角色", "分辨率", "时长", "码率", "大小", "文件"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.Fixed)
        hdr.setSectionResizeMode(2, QHeaderView.Fixed)
        hdr.setSectionResizeMode(3, QHeaderView.Fixed)
        hdr.setSectionResizeMode(4, QHeaderView.Fixed)
        hdr.setSectionResizeMode(5, QHeaderView.Fixed)
        hdr.setSectionResizeMode(6, QHeaderView.Stretch)
        for i, w in ((0, 70), (1, 70), (2, 105), (3, 80), (4, 100), (5, 92)):
            self.table.setColumnWidth(i, w)
        self.table.doubleClicked.connect(lambda _=None: self._locate_file())
        root.addWidget(self.table, 1)

        bottom = QHBoxLayout()
        self.locate_btn = primary("定位文件")
        self.locate_btn.clicked.connect(self._locate_file)
        self.open_btn = ghost("打开所在文件夹")
        self.open_btn.clicked.connect(self._open_folder)
        self.copy_btn = ghost("复制路径")
        self.copy_btn.clicked.connect(self._copy_path)
        bottom.addWidget(self.locate_btn)
        bottom.addWidget(self.open_btn)
        bottom.addWidget(self.copy_btn)
        bottom.addStretch(1)
        close = primary("关闭")
        close.clicked.connect(self.accept)
        bottom.addWidget(close)
        root.addLayout(bottom)

        run_async(lambda: lh.inspect_row(self.row), self._on_data, self._on_error)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._alive = False
        super().closeEvent(event)

    def _on_error(self, message: str) -> None:
        if self._alive:
            self.state.setText(f"读取失败：{message}")

    def _on_data(self, data: object) -> None:
        if not self._alive:
            return
        data = dict(data or {})
        files = list(data.get("files") or [])
        issues = list(data.get("issues") or [])
        errors = sum(1 for x in issues if x.get("severity") == "error")
        warns = sum(1 for x in issues if x.get("severity") == "warn")
        self.state.setText(f"{len(files)} 个文件 · 错误 {errors} · 待确认 {warns}")
        if issues:
            preview = "；".join(str(x.get("message") or "") for x in issues[:3])
            more = f"；另有 {len(issues) - 3} 项" if len(issues) > 3 else ""
            self.issues.setText(f"体检结论：{preview}{more}")
        else:
            self.issues.setText("体检结论：没有发现明显问题。")

        self.table.setRowCount(0)
        for item in files:
            r = self.table.rowCount()
            self.table.insertRow(r)
            ep = int(item.get("episode") or 0)
            role = {"merged": "成片", "download": "下载"}.get(str(item.get("role") or ""), "文件")
            probe = item.get("probe") or {}
            ok = bool(probe.get("ok"))
            self.table.setItem(r, 0, QTableWidgetItem(f"第 {ep} 集" if ep else "—"))
            self.table.setItem(r, 1, QTableWidgetItem(role))
            res = (f"{int(probe.get('width') or 0)}×{int(probe.get('height') or 0)}"
                   if ok and probe.get("width") and probe.get("height") else "—")
            self.table.setItem(r, 2, QTableWidgetItem(res))
            self.table.setItem(r, 3, QTableWidgetItem(
                _fmt_duration(float(probe.get("duration") or 0)) if ok else "—"))
            self.table.setItem(r, 4, QTableWidgetItem(
                _fmt_bitrate(int(probe.get("bit_rate") or 0)) if ok else "—"))
            self.table.setItem(r, 5, QTableWidgetItem(human_size(float(item.get("size") or 0))))
            name = QTableWidgetItem(str(item.get("name") or os.path.basename(str(item.get("path") or ""))))
            name.setData(Qt.UserRole, str(item.get("path") or ""))
            name.setToolTip(str(item.get("path") or ""))
            if not ok:
                name.setForeground(QColor(C["err"]))
                name.setToolTip(f"{item.get('path') or ''}\n{probe.get('error') or '无法读取'}")
            self.table.setItem(r, 6, name)
        self.table.resizeRowsToContents()

    def _selected_path(self) -> str:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return ""
        item = self.table.item(rows[0].row(), 6)
        if not item:
            return ""
        path = item.data(Qt.UserRole)
        if path:
            return str(path)
        return str(item.toolTip() or "").splitlines()[0] if item.toolTip() else ""

    def _locate_file(self) -> None:
        path = self._selected_path() or str(self.row.get("path") or "")
        if path and not reveal_in_explorer(path):
            self.state.setText("文件不存在，或文件管理器无法定位。")

    def _open_folder(self) -> None:
        path = self._selected_path() or str(self.row.get("path") or "")
        folder = os.path.dirname(path)
        if os.path.isdir(folder):
            os.startfile(folder)  # noqa: S606

    def _copy_path(self) -> None:
        path = self._selected_path() or str(self.row.get("path") or "")
        if path:
            QGuiApplication.clipboard().setText(path)
