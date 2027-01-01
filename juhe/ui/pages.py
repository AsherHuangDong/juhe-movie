"""各功能页面：发现 / 详情 / 下载 / 片库 / 片源 / 设置。"""

from __future__ import annotations

import html
import os
import threading
from collections import OrderedDict
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog,
                               QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QProgressBar,
                               QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStackedWidget,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import diagnostics as diag
from .. import library as lib
from .. import library_health as lib_health
from ..categories import (CATEGORY_LABELS, CATEGORY_ORDER, DEFAULT_VIEW_CATEGORY,
                          VIEW_CATEGORY_ORDER, category_label, normalize_category)
from ..config import DATA_DIR, Settings
from ..domain import CatalogItem, Episode, PreviewAsset, TitleDetail
from ..errors import ErrorInfo, humanize_error
from ..history import HistoryEntry, HistoryStore, normalize_title
from ..health import SourceHealthStore, health_text, health_tip, probe_source, probe_sources
from ..net import human_size
from ..source_plan import (episode_at, group_by_source, pick_episode_source,
                           pick_primary, quality_height)
from ..version import version_text
from . import images
from .async_task import run_async
from .error_view import ErrorDialog, incident, log_link_html
from .layout import FlowWidget
from .library_episodes import EpisodeOverviewDialog
from .library_health import LibraryHealthDialog, PassportDialog
from .theme import C
from .widgets import (CoverLabel, DownloadProgressCell, ElidedLabel, PosterCard, SearchEdit,
                      SectionHeader, chip, ghost, link_action, primary)

MAX_CARDS = 24


def _card_item(raw: dict, source_id: str, source_name: str, kind: str = "") -> CatalogItem:
    return CatalogItem(
        title=str(raw.get("title") or ""), url=str(raw.get("url") or ""),
        cover=str(raw.get("cover") or ""), sub=str(raw.get("sub") or ""),
        source_id=source_id, source_name=source_name, kind=kind,
    )


class _ClickableLabel(QLabel):
    clicked = Signal()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


def _page_header(title: str, sub: str) -> Tuple[QWidget, QHBoxLayout]:
    """标题与右侧操作同排，说明文字独占下一行，窄窗口不做三明治挤压。"""
    w = QWidget()
    root = QVBoxLayout(w)
    root.setContentsMargins(0, 0, 0, 0)
    root.setSpacing(2)
    lay = QHBoxLayout()
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(10)
    t = QLabel(title)
    t.setObjectName("PageTitle")
    lay.addWidget(t)
    lay.addStretch(1)
    s = ElidedLabel(sub)
    s.setObjectName("PageSub")
    root.addLayout(lay)
    root.addWidget(s)
    return w, lay


class ContinueCard(QFrame):
    """继续观看卡片：封面 + 剧名 + 集数 + 真实进度。"""

    clicked = Signal(object)

    def __init__(self, entry: HistoryEntry, catalog, parent=None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setObjectName("ContinueCard")
        self.setFixedSize(336, 118)
        self.setCursor(Qt.PointingHandCursor)
        if entry.episode_url:
            self.setProperty("copyLink", entry.episode_url)
        self.setToolTip(f"{entry.title}\n{entry.episode_text}\n{entry.progress_text}"
                        + ("\n右键复制本集链接" if entry.episode_url else ""))

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 10, 12, 10)
        lay.setSpacing(12)

        cover = CoverLabel(66, 88, 8)
        cover.set_text(entry.title)
        loader = (lambda u, sid=entry.source_id: catalog.cover_bytes(sid, u))
        cover.load(entry.cover, loader, referer=entry.detail_url)
        lay.addWidget(cover, 0, Qt.AlignTop)

        right = QVBoxLayout()
        right.setSpacing(6)
        title = QLabel()
        title.setStyleSheet(f"color:{C['text']}; font-size:14px; font-weight:700; background:transparent;")
        title.setText(title.fontMetrics().elidedText(entry.title or "未命名", Qt.ElideRight, 224))
        title.setProperty("copyText", entry.title or "未命名")
        right.addWidget(title)

        ep = QLabel(entry.episode_text)
        ep.setStyleSheet(f"color:{C['text_dim']}; font-size:12px; background:transparent;")
        ep.setProperty("copyText", entry.episode_text)
        fm = ep.fontMetrics()
        ep.setText(fm.elidedText(entry.episode_text, Qt.ElideRight, 224))
        right.addWidget(ep)

        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(max(0, min(100, round(entry.progress * 100))))
        bar.setTextVisible(False)
        bar.setFixedHeight(4)
        bar.setStyleSheet(
            "QProgressBar{background:#232b39;border:none;border-radius:2px;}"
            "QProgressBar::chunk{background:#4d7cff;border-radius:2px;}")
        right.addWidget(bar)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        pct = QLabel(entry.progress_text)
        pct.setStyleSheet(f"color:{C['text_mute']}; font-size:11px; background:transparent;")
        src = QLabel(entry.source_name or "在线")
        src.setStyleSheet(f"color:{C['text_dim']}; font-size:11px; background:transparent;")
        src.setProperty("copyText", entry.source_name or "在线")
        bottom.addWidget(pct)
        bottom.addStretch(1)
        bottom.addWidget(src)
        right.addLayout(bottom)
        right.addStretch(1)
        lay.addLayout(right, 1)

        # 文案允许拖选复制；没有拖选的单击仍然算点整张卡。
        self._text_labels = (title, ep, pct, src)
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
                    self.clicked.emit(self.entry)
                    return True
        return super().eventFilter(obj, ev)

    def _clear_suppress(self) -> None:
        self._suppress_card_click = False

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if ev.button() == Qt.LeftButton:
            self._suppress_card_click = False
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if self._suppress_card_click:
            self._suppress_card_click = False
            return
        if ev.button() == Qt.LeftButton and self.rect().contains(ev.position().toPoint()):
            self.clicked.emit(self.entry)
        super().mouseReleaseEvent(ev)


class DiscoverPage(QWidget):
    openItem = Signal(str, str)         # source_id, url
    openWork = Signal(object)           # 聚合后的 CatalogItem（含 variants）
    playLink = Signal(str)              # 直链播放
    resumeItem = Signal(str, str, int, int)  # source_id, detail_url, episode_index, position_ms
    toast = Signal(str)

    SORTS = [("最新", "updated"), ("最热", "hot"), ("综合", "all")]

    def __init__(self, catalog, history: Optional[HistoryStore] = None, parent=None) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self.history = history or HistoryStore()
        self.category = DEFAULT_VIEW_CATEGORY
        self.page = 1
        self.pages = 1
        self.sort = "updated"
        self.keyword = ""
        self._pages_by_category: Dict[str, int] = {k: 1 for k in VIEW_CATEGORY_ORDER}
        self._keywords_by_category: Dict[str, str] = {k: "" for k in VIEW_CATEGORY_ORDER}
        self._groups: List[QWidget] = []
        self._continue_rows: List[QWidget] = []
        self._discover_cache: "OrderedDict[Tuple[str, str, int, str], object]" = OrderedDict()
        self._sources_rev: Optional[str] = None
        self._req_seq = 0
        self._skipped_sources: set[str] = set()
        self._work_flow = None
        self._history_mode = False
        self._pages_primed = False
        self._loading = False
        self._tail_mode = False
        self._cancel = threading.Event()

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 12)
        root.setSpacing(12)

        head, hlay = _page_header("发现", "一部剧一张卡 · 详情看全集，播放与下载自动选高清源")
        self.page_count_label = QLabel("本页 — 部")
        self.page_count_label.setObjectName("Mute")
        hlay.insertWidget(1, self.page_count_label)
        self.search = SearchEdit()
        self.search.setFixedWidth(360)
        self.search.searchChanged.connect(self._on_search_changed)
        self.btn_link = ghost("直链播放")
        self.btn_link.clicked.connect(self._ask_link)
        self.btn_history = ghost("历史记录")
        self.btn_history.setToolTip("查看看过的剧集和进度")
        self.btn_history.clicked.connect(self._open_history)
        self.sort_group = QButtonGroup(self)
        self.sort_group.setExclusive(True)
        for i, (label, key) in enumerate(self.SORTS):
            b = chip(label)
            b.setProperty("sortKey", key)
            b.setChecked(i == 0)
            self.sort_group.addButton(b)
            hlay.addWidget(b)
        hlay.addWidget(self.search)
        hlay.addWidget(self.btn_link)
        hlay.addWidget(self.btn_history)
        self.sort_group.buttonClicked.connect(self._on_sort)
        root.addWidget(head)

        # 分类切换条独占一行：标题行已有排序/搜索，1080 宽下再塞会挤压。
        cat_bar = QHBoxLayout()
        cat_bar.setContentsMargins(0, 0, 0, 0)
        cat_bar.setSpacing(8)
        cat_tip = QLabel("分类")
        cat_tip.setObjectName("Mute")
        cat_bar.addWidget(cat_tip)
        self.cat_group = QButtonGroup(self)
        self.cat_group.setExclusive(True)
        for i, key in enumerate(VIEW_CATEGORY_ORDER):
            b = chip(CATEGORY_LABELS[key])
            b.setProperty("categoryKey", key)
            b.setChecked(key == DEFAULT_VIEW_CATEGORY)
            self.cat_group.addButton(b)
            cat_bar.addWidget(b)
        cat_bar.addStretch(1)
        self.cat_group.buttonClicked.connect(self._on_category)
        root.addLayout(cat_bar)

        self.stack = QStackedWidget()
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(0, 0, 6, 0)
        self.body_lay.setSpacing(18)
        self.body_lay.addStretch(1)
        self.scroll.setWidget(self.body)
        self.stack.addWidget(self.scroll)

        # 历史记录独立成页，入口在顶部同一行；发现页不再占用首屏
        self.history_page = QWidget()
        hroot = QVBoxLayout(self.history_page)
        hroot.setContentsMargins(0, 0, 6, 0)
        hroot.setSpacing(12)
        hhead = QHBoxLayout()
        hhead.setSpacing(8)
        self.btn_back_history = ghost("← 返回发现")
        self.btn_back_history.clicked.connect(self._close_history)
        htitle = QLabel("历史记录")
        htitle.setObjectName("SectionTitle")
        self.history_note = QLabel("")
        self.history_note.setObjectName("SectionNote")
        hhead.addWidget(self.btn_back_history)
        hhead.addWidget(htitle)
        hhead.addStretch(1)
        hhead.addWidget(self.history_note)
        hroot.addLayout(hhead)

        self.history_scroll = QScrollArea()
        self.history_scroll.setWidgetResizable(True)
        self.history_body = QWidget()
        hbody_lay = QVBoxLayout(self.history_body)
        hbody_lay.setContentsMargins(0, 0, 0, 0)
        hbody_lay.setSpacing(0)
        self.history_flow = FlowWidget(h_spacing=12, v_spacing=12)
        hbody_lay.addWidget(self.history_flow)
        hbody_lay.addStretch(1)
        self.history_scroll.setWidget(self.history_body)
        hroot.addWidget(self.history_scroll, 1)
        self.stack.addWidget(self.history_page)

        self.placeholder = QLabel("正在加载片单…")
        self.placeholder.setAlignment(Qt.AlignCenter)
        self.placeholder.setStyleSheet(f"color:{C['text_mute']}; font-size:13px;")
        self.stack.addWidget(self.placeholder)
        root.addWidget(self.stack, 1)

        self.pager_box = QWidget()
        pager = QHBoxLayout(self.pager_box)
        pager.setContentsMargins(0, 0, 0, 0)
        pager.setSpacing(8)
        self.btn_first = ghost("首页")
        self.btn_prev = ghost("上一页")
        self.btn_next = ghost("下一页")
        self.btn_last = ghost("尾页")
        self.btn_first.clicked.connect(lambda: self._goto_page(1))
        self.btn_prev.clicked.connect(lambda: self._flip(-1))
        self.btn_next.clicked.connect(lambda: self._flip(1))
        self.btn_last.clicked.connect(self._on_last)
        self.page_label = QLabel("第 1 / 1 页")
        self.page_label.setObjectName("Mute")
        self.page_label.setAlignment(Qt.AlignCenter)
        self.page_label.setMinimumWidth(200)
        self.page_jump = QSpinBox()
        self.page_jump.setRange(1, 1)
        self.page_jump.setSuffix(" 页")
        self.page_jump.setFixedWidth(82)
        self.page_jump.setAlignment(Qt.AlignCenter)
        self.page_jump.setToolTip("输入页码后按回车，或点「跳转」")
        self.btn_jump = ghost("跳转")
        self.page_jump.lineEdit().returnPressed.connect(self._jump_to_page)
        self.btn_jump.clicked.connect(self._jump_to_page)
        pager.addStretch(1)
        pager.addWidget(self.btn_first)
        pager.addWidget(self.btn_prev)
        pager.addWidget(self.page_label)
        pager.addWidget(self.btn_next)
        pager.addWidget(self.btn_last)
        pager.addSpacing(6)
        pager.addWidget(self.page_jump)
        pager.addWidget(self.btn_jump)
        pager.addStretch(1)
        root.addWidget(self.pager_box)
        self._set_pager_enabled(False)
        self.reload_history()

    # ---------------------------------------------------------- 历史记录
    def reload_history(self, force: bool = False) -> None:
        """历史记录独立成页：只有打开历史或明确强制刷新时才重建卡片。"""
        if not force and not self._history_mode:
            return
        self.history_flow.clear()
        try:
            entries = self.history.recent(60)
        except Exception:
            entries = []
        for entry in entries:
            card = ContinueCard(entry, self.catalog)
            card.clicked.connect(
                lambda e: self.resumeItem.emit(e.source_id, e.detail_url,
                                                e.episode_index, e.position_ms))
            self.history_flow.add(card)
        self.history_note.setText(
            f"{len(entries)} 部未看完" if entries else "还没有观看记录")
        self._fit_history_flow()

    def _open_history(self) -> None:
        self._history_mode = True
        self.reload_history(force=True)
        self.stack.setCurrentWidget(self.history_page)
        self.pager_box.hide()
        bar = self.history_scroll.verticalScrollBar()
        bar.setValue(bar.minimum())

    def _close_history(self) -> None:
        self._history_mode = False
        self.stack.setCurrentWidget(self.scroll)
        self.pager_box.show()
        self._scroll_top()

    def _fit_history_flow(self) -> None:
        """历史卡片固定 336x118，按列数显式算高，避免只出一行。"""
        count = self.history_flow._flow.count()
        width = self.history_scroll.viewport().width()
        width = width - 8 if width > 200 else 1040
        cols = max(1, int((width + 12) // 348))
        rows = max(1, (count + cols - 1) // cols)
        self.history_flow.setFixedHeight(rows * 118 + max(0, rows - 1) * 12 + 8)


    # ---------------------------------------------------------- 数据加载
    def _category_sources(self, category: Optional[str] = None) -> Optional[List[object]]:
        """真实 CatalogService 有分类查询；测试假 catalog 没有时按“有源”处理。"""
        fn = getattr(self.catalog, "category_sources", None)
        if not callable(fn):
            return None
        try:
            return list(fn(category or self.category))
        except Exception:  # noqa: BLE001
            return None

    def _category_searchable(self) -> bool:
        fn = getattr(self.catalog, "category_searchable", None)
        if not callable(fn):
            return True
        try:
            return bool(fn(self.category))
        except Exception:  # noqa: BLE001
            return True

    def _home_feed_source(self, category: Optional[str] = None) -> Optional[str]:
        """「其他」等分类的最后一个片源若是预告源，就让它成为首页推荐流。

        预告源没有正片选集，混进多源聚合时只会被挂到命中番号的正片上；
        当它是该分类最后新增的片源时，用户希望首页直接看到它，而不是
        回放旧片源的推荐。只对非「全部」分类生效，搜索仍走多源聚合。
        """
        cat = category or self.category
        if cat == "all" or self.keyword:
            return None
        sources = self._category_sources(cat) or []
        if not sources:
            return None
        last = sources[-1]
        role_fn = getattr(self.catalog, "source_asset_role", None)
        if not callable(role_fn):
            return None
        try:
            if str(role_fn(last.id) or "") == "preview":
                return str(last.id)
        except Exception:  # noqa: BLE001
            return None
        return None

    def _sync_sources_revision(self) -> None:
        """外部直接改 jy_sources.json 后，界面缓存也必须失效。"""
        fn = getattr(self.catalog, "revision", None)
        if not callable(fn):
            return
        try:
            rev = str(fn() or "")
        except Exception:  # noqa: BLE001
            return
        if self._sources_rev is not None and rev != self._sources_rev:
            self._discover_cache.clear()
            self._skipped_sources.clear()
            self._pages_primed = False
            invalidate = getattr(self.catalog, "invalidate_works", None)
            if callable(invalidate):
                invalidate()
        self._sources_rev = rev

    def _apply_search_state(self) -> None:
        sources = self._category_sources()
        has_sources = True if sources is None else bool(sources)
        searchable = has_sources and self._category_searchable()
        self.search.setEnabled(searchable)
        if not has_sources:
            self.search.setPlaceholderText("该分类还没有片源")
        elif not searchable:
            self.search.setPlaceholderText("该分类暂不支持站内搜索，可翻页浏览")
        else:
            cat = category_label(self.category)
            scope = "全部片源" if cat == "全部" else f"{cat}片源"
            self.search.setPlaceholderText(f"搜索{scope} / 剧名 / 标签")

    def _save_category_state(self) -> None:
        if not self.keyword:
            self._pages_by_category[self.category] = self.pages
        self._keywords_by_category[self.category] = self.keyword

    def _pager_label_text(self) -> str:
        cat = category_label(self.category)
        scope = "全部" if cat == "全部" else cat
        prefix = f"{scope}搜索" if self.keyword else cat
        if self._tail_mode:
            return f"{prefix} · {'各片源末页' if self._multi_source() else '末页'} / 共 {max(1, self.pages)} 页"
        return f"{prefix} · 第 {self.page} / {max(1, self.pages)} 页"

    def _set_pager_enabled(self, enabled: bool) -> None:
        pages = max(1, int(self.pages or 1))
        page = max(1, min(int(self.page or 1), pages))
        self.btn_first.setEnabled(enabled and page > 1)
        self.btn_prev.setEnabled(enabled and page > 1)
        self.btn_next.setEnabled(enabled and page < pages)
        self.btn_last.setEnabled(enabled and page < pages)
        self.page_jump.setMaximum(pages)
        self.page_jump.setValue(page)
        self.page_jump.setEnabled(enabled and pages > 1 and not self._tail_mode)
        self.btn_jump.setEnabled(enabled and pages > 1 and not self._tail_mode)
        if self._tail_mode:
            # 末页是各源末页的只读合并视图，不是可继续 +1/-1 的顺序页。
            self.btn_first.setEnabled(enabled and pages > 1)
            self.btn_prev.setEnabled(False)
            self.btn_next.setEnabled(False)
            self.btn_last.setEnabled(False)

    def _goto_page(self, target: int) -> None:
        if self._tail_mode:
            if target <= 1:
                self._tail_mode = False
                self.page = 1
                self.reload(1)
            return
        target = max(1, min(int(target or 1), max(1, self.pages)))
        self.page_jump.setValue(target)
        if target >= self.pages:
            self._load_tail()
            return
        if target != self.page:
            self.reload(target)

    def _multi_source(self) -> bool:
        sources = self._category_sources()
        return sources is None or len(sources) > 1

    def _on_last(self) -> None:
        # 末页直达各源最后一页；即使只有一个源也不从头顺序扫。
        self._load_tail()

    def _load_tail(self) -> None:
        """多源末页：只读各片源最后一页，不顺序扫 418 页。"""
        self._cancel.set()
        self._cancel = threading.Event()
        cancel = self._cancel
        self._req_seq += 1
        req = self._req_seq
        self._tail_mode = True
        self._scroll_top()
        self.stack.setCurrentWidget(self.placeholder)
        self.placeholder.setText("正在读取各片源末页…")
        self.page_count_label.setText("本页 — 部")
        self.page_label.setText(self._pager_label_text())
        self._set_pager_enabled(False)
        self._loading = True
        cat, sort = self.category, self.sort
        feed_source = self._home_feed_source()
        skip = sorted(self._skipped_sources)

        def work():
            return self.catalog.discover_tail(
                sort, exclude=skip, category=cat, feed_source=feed_source,
                cancel=cancel)

        def ok(feed: object) -> None:
            if req != self._req_seq or cancel.is_set():
                return
            self._render(feed)  # type: ignore[arg-type]

        def bad(msg: str) -> None:
            if req != self._req_seq or cancel.is_set():
                return
            self._loading = False
            self._tail_mode = False
            self.page_count_label.setText("本页 0 部")
            self.placeholder.setText(f"末页加载失败：{msg}")
            self.stack.setCurrentWidget(self.placeholder)
            self.page_label.setText(self._pager_label_text())
            self._set_pager_enabled(True)

        run_async(work, ok, bad)

    def _jump_to_page(self) -> None:
        if self._tail_mode:
            return
        target = int(self.page_jump.value())
        if not 1 <= target <= max(1, self.pages):
            self.page_jump.setValue(self.page)
            return
        self._goto_page(target)

    def _prime_category_pages(self) -> None:
        """首次取到页数后，把三个分类的总页数一次补齐，切 tab 不再跳。"""
        if self.keyword:
            return
        cats = list(VIEW_CATEGORY_ORDER)
        rev = self._sources_rev
        sort = self.sort
        skipped = sorted(self._skipped_sources)
        feeds = {cat: self._home_feed_source(cat) for cat in cats}
        sources_map = {cat: self._category_sources(cat) for cat in cats}

        def work():
            out: Dict[str, int] = {}
            for cat in cats:
                sources = sources_map.get(cat)
                if sources is not None and not sources:
                    out[cat] = 1
                    continue
                try:
                    feed = self.catalog.discover_works(
                        sort, 1, exclude=skipped, category=cat,
                        feed_source=feeds.get(cat))
                    out[cat] = max(1, int(getattr(feed, "pages", 1) or 1))
                except Exception:  # noqa: BLE001
                    continue
            return out

        def ok(out: object) -> None:
            if self.keyword or sort != self.sort or rev != self._sources_rev or not out:
                return
            for cat, pages in dict(out).items():  # type: ignore[arg-type]
                self._pages_by_category[cat] = max(1, int(pages or 1))
            if self.category in self._pages_by_category:
                self.pages = self._pages_by_category[self.category]
                self.page_label.setText(self._pager_label_text())
                if not self._loading:
                    self._set_pager_enabled(True)

        run_async(work, ok, lambda _msg: None)

    def _show_category_placeholder(self, text: str) -> None:
        self._loading = False
        self.stack.setCurrentWidget(self.placeholder)
        self.placeholder.setText(text)
        self.page_count_label.setText("本页 0 部")
        self.page_label.setText(self._pager_label_text())
        self._set_pager_enabled(False)
        self.pager_box.show()

    def reload(self, page: Optional[int] = None, keyword: Optional[str] = None,
               force: bool = False) -> None:
        self._cancel.set()
        self._cancel = threading.Event()
        cancel = self._cancel
        self._tail_mode = False
        if page is not None:
            self.page = page
        if keyword is not None:
            self.keyword = keyword
        self._req_seq += 1
        req = self._req_seq
        self._scroll_top()
        self._apply_search_state()

        sources = self._category_sources()
        self._sync_sources_revision()
        if sources is not None and not sources:
            hint = ("还没有启用任何片源，去「片源」页启用或新增"
                    if self.category == "all"
                    else "该分类还没有片源，去「片源」页把分类设为「其他」")
            self._show_category_placeholder(hint)
            return
        if self.keyword and not self._category_searchable():
            self._show_category_placeholder("该分类暂不支持站内搜索，可翻页浏览")
            return

        feed_source = self._home_feed_source()

        # 清空搜索时优先恢复当前分类缓存里的发现页，没有输入就不再发请求
        if not self.keyword and not force:
            key = (self.category, self.sort, self.page, feed_source or "")
            cached = self._discover_cache.get(key)
            if cached is not None:
                self._discover_cache.move_to_end(key)
                self._render(cached)  # type: ignore[arg-type]
                return

        self.stack.setCurrentWidget(self.placeholder)
        self.placeholder.setText("正在搜索…" if self.keyword else "正在加载…")
        self.page_count_label.setText("本页 — 部")
        self.page_label.setText(self._pager_label_text())
        self._set_pager_enabled(False)
        self._loading = True

        cat, kw, sort, pg = self.category, self.keyword, self.sort, self.page

        def work():
            skip = sorted(self._skipped_sources)
            if kw:
                # 搜索严格跟随当前分类：短剧只搜短剧源，其他只搜其他源，
                # 「全部」才搜索全部启用片源。
                return self.catalog.search_works(
                    kw, pg, exclude=skip, category=cat, cancel=cancel)
            if feed_source:
                return self.catalog.discover_works(
                    sort, pg, exclude=skip, category=cat, feed_source=feed_source,
                    cancel=cancel)
            return self.catalog.discover_works(
                sort, pg, exclude=skip, category=cat, cancel=cancel)

        def ok(feed: object) -> None:
            if req != self._req_seq or cancel.is_set():
                return
            if not kw:
                self._remember_discover((cat, sort, pg, feed_source or ""), feed)
            self._render(feed)  # type: ignore[arg-type]

        def bad(msg: str) -> None:
            if req != self._req_seq or cancel.is_set():
                return
            self._loading = False
            self.page_count_label.setText("本页 0 部")
            self.placeholder.setText(f"加载失败：{msg}")
            self.stack.setCurrentWidget(self.placeholder)
            self.page_label.setText(self._pager_label_text())
            self._set_pager_enabled(True)

        run_async(work, ok, bad)

    def _remember_discover(self, key: Tuple[str, str, int, str], groups: object) -> None:
        self._discover_cache[key] = groups
        self._discover_cache.move_to_end(key)
        while len(self._discover_cache) > 16:
            self._discover_cache.popitem(last=False)

    def invalidate_cache(self) -> None:
        """片源启用状态变化后丢掉旧缓存。"""
        self._discover_cache.clear()
        self._skipped_sources.clear()
        self.catalog.invalidate_works()

    def _scroll_top(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.minimum())

    def _source_error_card(self, src: object, err: str) -> QWidget:
        """把技术异常收进可折叠详情，第一行只给人话和可执行按钮。"""
        name = str(getattr(src, "name", "片源") or "片源")
        info, path = incident(f"source:{name}", err, context=name)
        panel = QFrame()
        panel.setObjectName("SourceError")
        panel.setStyleSheet(
            "QFrame#SourceError{background:rgba(245,158,11,0.08);"
            "border:1px solid rgba(245,158,11,0.32);border-radius:8px;}")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(7)
        title = QLabel(f"{name} · {info.title}")
        title.setStyleSheet(f"color:{C['warn']}; font-size:13px; font-weight:600;")
        title.setWordWrap(True)
        hint = QLabel(info.hint)
        hint.setStyleSheet(f"color:{C['text_mute']}; font-size:12px;")
        hint.setWordWrap(True)
        row = QHBoxLayout()
        row.setSpacing(8)
        btn_retry = ghost("重试")
        btn_retry.clicked.connect(lambda: self.reload(self.page, force=True))
        btn_skip = ghost("跳过该源")
        btn_skip.clicked.connect(lambda: self._skip_source(str(getattr(src, "id", ""))))
        btn_detail = ghost("详情 / 日志")
        btn_detail.setCheckable(True)
        row.addWidget(btn_retry)
        row.addWidget(btn_skip)
        row.addWidget(btn_detail)
        row.addStretch(1)
        detail = QLabel()
        detail.setWordWrap(True)
        detail.setTextFormat(Qt.RichText)
        detail.setOpenExternalLinks(True)
        detail.setTextInteractionFlags(Qt.TextBrowserInteraction)
        detail.setStyleSheet(f"color:{C['text_dim']}; font-size:11px;")
        detail.setText(f"技术详情：{html.escape(info.detail or '没有更多信息')}<br/>"
                       f"{log_link_html(path)}")
        detail.hide()

        def toggle_detail(checked: bool) -> None:
            detail.setVisible(bool(checked))
            btn_detail.setText("收起详情 / 日志" if checked else "详情 / 日志")

        btn_detail.toggled.connect(toggle_detail)
        lay.addWidget(title)
        lay.addWidget(hint)
        lay.addLayout(row)
        lay.addWidget(detail)
        return panel

    def _skip_source(self, source_id: str) -> None:
        if not source_id:
            return
        self._skipped_sources.add(source_id)
        self.catalog.invalidate_works()
        self._discover_cache.clear()
        self.toast.emit("本次运行已跳过该片源；搜索、排序或刷新后会重新尝试")
        self.reload(self.page, force=True)

    def _render(self, feed) -> None:
        self._loading = False
        self.reload_history()
        self._scroll_top()
        for w in self._groups:
            w.setParent(None)
            w.deleteLater()
        self._groups.clear()
        self._work_flow = None

        sections = list(getattr(feed, "sections", []) or [])
        merged: List[CatalogItem] = []
        seen: set[Tuple[str, str]] = set()
        for sec in sections:
            for raw in list(getattr(sec, "items", []) or []):
                key = (str(getattr(raw, "source_id", "") or ""),
                       str(getattr(raw, "url", "") or ""))
                if key in seen:
                    continue
                seen.add(key)
                merged.append(raw)

        frame = QFrame()
        frame.setObjectName("Panel")
        flay = QVBoxLayout(frame)
        flay.setContentsMargins(14, 12, 14, 14)
        flay.setSpacing(12)

        source_total = int(getattr(feed, "source_total", 0) or 0)
        source_ok = int(getattr(feed, "source_ok", 0) or 0)
        note = str(getattr(feed, "note", "") or "")
        # 本页数量固定放在页头，作品区标题不再重复。
        note = " · ".join(part for part in note.split(" · ")
                          if not part.startswith("本页 "))
        head_note = note
        if source_total:
            head_note = f"{source_ok}/{source_total} 个片源可用 · {note}" if note else f"{source_ok}/{source_total} 个片源可用"
        head = SectionHeader("全部作品", head_note)
        flay.addWidget(head)

        for src, err in list(getattr(feed, "errors", []) or []):
            flay.addWidget(self._source_error_card(src, err))
        if not merged:
            empty = QLabel(f"没有找到“{self.keyword}”相关的作品" if self.keyword
                           else "没有拿到内容，稍后重试或换排序")
            empty.setStyleSheet(f"color:{C['text_mute']}; font-size:12px;")
            flay.addWidget(empty)

        if merged:
            flow = FlowWidget(h_spacing=12, v_spacing=14)
            for raw in merged[:MAX_CARDS]:
                cover_sid = (getattr(raw, "cover_source_id", "") or raw.source_id)
                loader = (lambda u, sid=cover_sid: self.catalog.cover_bytes(sid, u))
                card = PosterCard(raw, cover_bytes=loader)
                card.activated.connect(self._open_work)
                flow.add(card)
            flay.addWidget(flow)
            self._work_flow = flow
            self._fit_work_flow()

        self._groups.append(frame)
        self.body_lay.insertWidget(self.body_lay.count() - 1, frame)
        self.body.adjustSize()
        self.body.updateGeometry()

        pages = max(1, int(getattr(feed, "pages", 1) or 1))
        self.pages = pages
        if getattr(feed, "tail", False):
            self._tail_mode = True
            self.page = pages
        if not self.keyword:
            self._pages_by_category[self.category] = pages
        self.page_count_label.setText(f"本页 {len(merged)} 部")
        self.page_label.setText(self._pager_label_text())
        self._set_pager_enabled(True)
        if not self.keyword and not self._pages_primed:
            self._pages_primed = True
            QTimer.singleShot(0, self._prime_category_pages)

        if self._history_mode:
            return
        if not merged and self.keyword:
            self.placeholder.setText(f"搜索“{self.keyword}”没有结果")
            self.stack.setCurrentWidget(self.placeholder)
            self._scroll_top()
            return

        self.stack.setCurrentWidget(self.scroll)
        self._scroll_top()
        QTimer.singleShot(0, self._scroll_top)

    def _fit_work_flow(self) -> None:
        """作品区按列数显式撑满高度，避免只显示第一行。"""
        flow = getattr(self, "_work_flow", None)
        if flow is None:
            return
        count = flow._flow.count()
        width = self.scroll.viewport().width()
        width = width - 56 if width > 200 else 1040
        cols = max(1, int((width + 12) // 164))
        rows = max(1, (count + cols - 1) // cols)
        card_h = 0
        for i in range(count):
            item = flow._flow.itemAt(i)
            widget = item.widget() if item is not None else None
            if widget is not None:
                card_h = max(card_h, widget.sizeHint().height())
        card_h = card_h or 252
        need = rows * card_h + max(0, rows - 1) * 14 + 4
        flow.setFixedHeight(need)

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self._fit_work_flow()
        if self._history_mode:
            self._fit_history_flow()

    def _open_work(self, item: CatalogItem) -> None:
        """作品卡只带一个入口进详情；其余源作为 variants 一并带过去。"""
        if not getattr(item, "url", ""):
            return
        if getattr(item, "variants", None):
            self.openWork.emit(item)
        else:
            self.openItem.emit(item.source_id, item.url)

    # ---------------------------------------------------------- 交互
    def _on_category(self, btn: QPushButton) -> None:
        key = normalize_category(btn.property("categoryKey"))
        if key == self.category:
            if self._tail_mode:
                self._tail_mode = False
                self.reload(1)
            return
        if self._history_mode:
            self._close_history()
        self._save_category_state()
        self.category = key
        # 按 TM-00 口径：切分类后目标分类回到第 1 页，跳过集合清空；
        # 缓存与搜索关键词按分类保留，但不恢复上次页码。
        # 总页数按首次补齐的结果保留，避免加载时从「1/1」跳到真实页数。
        self.page = 1
        self.pages = max(1, int(self._pages_by_category.get(key, 1) or 1))
        self.keyword = self._keywords_by_category.get(key, "")
        self._skipped_sources.clear()
        # 不搜索的分类不保留不可用的关键词，直接回到可浏览状态。
        if self.keyword and not self._category_searchable():
            self.keyword = ""
            self._keywords_by_category[key] = ""
        self.search.set_text_silently(self.keyword)
        self.reload(1, self.keyword)

    def _flip(self, delta: int) -> None:
        if self._tail_mode:
            if delta < 0:
                self._tail_mode = False
                self.page = 1
                self.reload(1)
            return
        target = self.page + delta
        if 1 <= target <= self.pages:
            self.reload(target)

    def _on_sort(self, btn: QPushButton) -> None:
        if self._history_mode:
            self._close_history()
        self.sort = str(btn.property("sortKey") or "updated")
        self.page = 1
        self._pages_primed = False
        self._skipped_sources.clear()
        self.reload(1)

    def _on_search_changed(self, text: str) -> None:
        text = text.strip()
        if text == self.keyword:
            # 输入清空后仍为空：不重新取数据
            return
        if self._history_mode:
            self._close_history()
        self.page = 1
        self.keyword = text
        self._keywords_by_category[self.category] = text
        self._skipped_sources.clear()
        self.reload(1, text)

    def _ask_link(self) -> None:
        text, ok = QInputDialog.getText(self, "直链播放", "粘贴 m3u8 / mp4 地址：")
        if ok and text.strip():
            self.playLink.emit(text.strip())


class EpisodeButton(QPushButton):
    def __init__(self, ep: Episode, parent=None) -> None:
        label = f"{ep.index:02d}"
        super().__init__(label, parent)
        self.setObjectName("EpBtn")
        self.setCheckable(True)
        self._base_tip = ep.name + ("（需付费）" if ep.locked else "")
        tip = self._base_tip
        if ep.url:
            tip += "\n右键复制本集链接"
        self.setToolTip(tip)
        self.ep = ep
        self._history_note = ""
        self.setFixedSize(62, 32)
        self.setCursor(Qt.PointingHandCursor)

    def mark_history(self, finished: bool, progress: float) -> None:
        note = "已看完" if finished else (f"已看 {round(progress * 100)}%" if progress > 0 else "")
        self._history_note = note
        self.setProperty("watched", bool(finished))
        self.setProperty("inprogress", bool(progress > 0 and not finished))
        tip = self._base_tip
        if note:
            tip += f"\n{note}"
        if self.ep.url:
            tip += "\n右键复制本集链接"
        self.setToolTip(tip)
        self.style().unpolish(self)
        self.style().polish(self)


class SameSourceCard(QFrame):
    """详情页同剧片源卡片：源名、季/集数、上次看到哪里。"""

    clicked = Signal(object)

    def __init__(self, detail: TitleDetail, history: HistoryStore,
                 current: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.detail = detail
        self.setObjectName("SameSource")
        self.setProperty("current", bool(current))
        self.setFixedHeight(62)
        self.setMinimumWidth(212)
        self.setMaximumWidth(300)
        url = detail.url or detail.page_url
        if url:
            self.setProperty("copyLink", url)
        self.setCursor(Qt.ArrowCursor if current else Qt.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(10)
        info = QVBoxLayout()
        info.setSpacing(3)
        name = QLabel(detail.source_name or detail.source_id or "片源")
        name.setStyleSheet(f"color:{C['text']}; font-size:12px; font-weight:700; background:transparent;")
        info.addWidget(name)

        count = len(detail.all_episodes)
        season_count = len(detail.seasons)
        meta = f"{season_count} 季 · {count} 集" if season_count > 1 else f"{count} 集"
        latest = history.latest_for_detail(detail)
        if latest:
            if latest.finished:
                meta += f" · 已看完第 {latest.episode_no} 集"
            else:
                meta += f" · 看到第 {latest.episode_no} 集 {round(latest.progress * 100)}%"
        sub = QLabel(meta)
        sub.setStyleSheet(f"color:{C['text_mute']}; font-size:11px; background:transparent;")
        sub.setToolTip(meta)
        info.addWidget(sub)
        lay.addLayout(info, 1)

        tag = QLabel("当前" if current else "切换 →")
        tag.setStyleSheet(
            f"color:{C['accent_hi'] if current else C['text_dim']}; font-size:11px;"
            "background:transparent;")
        lay.addWidget(tag, 0, Qt.AlignTop)
        self.setToolTip(f"{detail.title}\n{detail.source_name} · {meta}"
                        + ("" if current else "\n点击切到该片源，保持当前季/集"))
        self._labels = (name, sub, tag)
        self._text_press = None
        self._text_drag = False
        self._suppress_click = False
        for lbl in self._labels:
            lbl.installEventFilter(self)

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj in getattr(self, "_labels", ()):
            if ev.type() == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
                self._text_press = ev.position()
                self._text_drag = False
                self._suppress_click = False
            elif ev.type() == QEvent.MouseMove and self._text_press is not None:
                if (ev.position() - self._text_press).manhattanLength() > 4:
                    self._text_drag = True
                    self._suppress_click = True
            elif ev.type() == QEvent.MouseButtonRelease and ev.button() == Qt.LeftButton:
                dragged = self._text_drag
                self._text_press = None
                self._text_drag = False
                if dragged:
                    QTimer.singleShot(0, lambda: setattr(self, "_suppress_click", False))
                elif not obj.hasSelectedText() and not self.property("current"):
                    self.clicked.emit(self.detail)
                    return True
        return super().eventFilter(obj, ev)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if self._suppress_click:
            self._suppress_click = False
            return
        if (not self.property("current") and ev.button() == Qt.LeftButton
                and self.rect().contains(ev.position().toPoint())):
            self.clicked.emit(self.detail)
        super().mouseReleaseEvent(ev)


class SourceChoice(QFrame):
    """详情页播放源选择：一部剧只出现一次，源作为可切换入口。"""

    clicked = Signal(object)

    def __init__(self, item: CatalogItem, current: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.item = item
        self.setObjectName("SameSource")
        self.setProperty("current", bool(current))
        self.setFixedHeight(54)
        self.setMinimumWidth(188)
        self.setMaximumWidth(280)
        if item.url:
            self.setProperty("copyLink", item.url)
        self.setCursor(Qt.ArrowCursor if current else Qt.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(11, 7, 11, 7)
        lay.setSpacing(8)
        info = QVBoxLayout()
        info.setSpacing(2)
        name = QLabel(item.source_name or item.source_id or "片源")
        name.setStyleSheet(f"color:{C['text']}; font-size:12px; font-weight:700; background:transparent;")
        info.addWidget(name)
        meta = item.sub or ("当前播放源" if current else "点击切换")
        sub = QLabel(meta)
        sub.setStyleSheet(f"color:{C['text_mute']}; font-size:11px; background:transparent;")
        sub.setToolTip(meta)
        info.addWidget(sub)
        lay.addLayout(info, 1)
        tag = QLabel("当前" if current else "切换 →")
        tag.setStyleSheet(
            f"color:{C['accent_hi'] if current else C['text_dim']}; font-size:11px; background:transparent;")
        lay.addWidget(tag, 0, Qt.AlignTop)
        self.setToolTip(f"{item.title}\n{item.source_name} · {meta}"
                        + ("" if current else "\n点击切到该片源，保持当前季/集"))
        self._labels = (name, sub, tag)
        self._text_press = None
        self._text_drag = False
        self._suppress_click = False
        for lbl in self._labels:
            lbl.installEventFilter(self)

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj in getattr(self, "_labels", ()):
            if ev.type() == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
                self._text_press = ev.position()
                self._text_drag = False
                self._suppress_click = False
            elif ev.type() == QEvent.MouseMove and self._text_press is not None:
                if (ev.position() - self._text_press).manhattanLength() > 4:
                    self._text_drag = True
                    self._suppress_click = True
            elif ev.type() == QEvent.MouseButtonRelease and ev.button() == Qt.LeftButton:
                dragged = self._text_drag
                self._text_press = None
                self._text_drag = False
                if dragged:
                    QTimer.singleShot(0, lambda: setattr(self, "_suppress_click", False))
                elif not obj.hasSelectedText() and not self.property("current"):
                    self.clicked.emit(self.item)
                    return True
        return super().eventFilter(obj, ev)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if self._suppress_click:
            self._suppress_click = False
            return
        if (not self.property("current") and ev.button() == Qt.LeftButton
                and self.rect().contains(ev.position().toPoint())):
            self.clicked.emit(self.item)
        super().mouseReleaseEvent(ev)



def _clock_ms(ms: int) -> str:
    sec = max(0, int(ms or 0) // 1000)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class DetailPage(QWidget):
    backRequested = Signal()
    playSeries = Signal(object, str, int, object)  # TitleDetail, source_id, index, variants
    playPreview = Signal(object, str, object)  # TitleDetail(正片), source_id, PreviewAsset
    downloadEpisodes = Signal(str, object, str)  # source_id, list[Episode], 剧名
    toast = Signal(str)

    def __init__(self, catalog, history: Optional[HistoryStore] = None, parent=None) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self.history = history or HistoryStore()
        self.detail: Optional[TitleDetail] = None
        self.source_id = ""
        self.url = ""
        self.previews: List[PreviewAsset] = []
        self._seed_previews: List[PreviewAsset] = []
        self.ep_buttons: List[EpisodeButton] = []
        self.season_buttons: List[QPushButton] = []
        self._season_idx = 0
        self._active_ep: Optional[Episode] = None
        self._load_gen = 0
        self._history_map: Dict[Tuple[int, int], dict] = {}
        self._same_cache: Dict[int, List[TitleDetail]] = {}
        self._same_gen = 0
        self._prefer: Optional[Tuple[int, int]] = None
        self.variants: List[CatalogItem] = []
        # 详情页不展示源列表：这里保存同一部剧的全部已加载详情，
        # 展示用集数最多的，播放/下载再按画质挑源。
        self._known: Dict[str, TitleDetail] = {}
        self._quality: Dict[str, int] = {}
        self._quality_cache: Dict[Tuple[str, str], int] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 14, 22, 12)
        root.setSpacing(12)

        top = QHBoxLayout()
        self.btn_back = ghost("← 返回")
        self.btn_back.setFixedHeight(30)
        self.btn_back.clicked.connect(self.backRequested.emit)
        self.crumb = QLabel("")
        self.crumb.setObjectName("Mute")
        # 长标题（尤其日文无空格连写）不能把详情页最小宽度撑到窗口外；
        # 让面包屑吃可用宽度，完整标题放 tooltip。
        self.crumb.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.crumb.setMinimumWidth(0)
        top.addWidget(self.btn_back)
        top.addWidget(self.crumb)
        top.addStretch(1)
        root.addLayout(top)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(0, 0, 8, 0)
        self.body_lay.setSpacing(16)
        self.scroll.setWidget(self.body)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.scroll)
        root.addWidget(self.stack, 1)

        # 详情页加载态与内容同层，在可视区垂直水平居中，不再贴底。
        self.loading = QLabel("正在加载详情…")
        self.loading.setAlignment(Qt.AlignCenter)
        self.loading.setStyleSheet(f"color:{C['text_mute']}; font-size:13px;")
        self.stack.addWidget(self.loading)
        self.stack.setCurrentWidget(self.scroll)

    # ---------------------------------------------------------- 加载
    def open(self, source_id: str, url: str,
             prefer: Optional[Tuple[int, int]] = None,
             variants: Optional[List[CatalogItem]] = None,
             previews: Optional[List[PreviewAsset]] = None) -> None:
        self.source_id = source_id
        self.url = url
        self._prefer = prefer
        if variants is not None:
            self.variants = list(variants)
        else:
            self.variants = []
        self._seed_previews = list(previews or [])
        self.previews = list(self._seed_previews)
        self.setProperty("copyLink", url)
        self.detail = None
        self._known = {}
        self._quality = {}
        self._load_gen += 1
        gen = self._load_gen
        self._clear_body()
        self.loading.setText("正在汇总片源与画质…")
        self.stack.setCurrentWidget(self.loading)

        seeds: List[Tuple[str, str, str]] = []
        seen: set[Tuple[str, str]] = set()
        for item in [CatalogItem(title="", url=url, source_id=source_id)] + list(self.variants):
            sid, link = str(item.source_id or ""), str(item.url or "")
            if not sid or not link or (sid, link) in seen:
                continue
            seen.add((sid, link))
            seeds.append((sid, link, str(item.source_name or "")))

        def work():
            rows: List[TitleDetail] = []
            previews: List[PreviewAsset] = list(self._seed_previews)
            preview_detail: Optional[TitleDetail] = None
            loaded: set[str] = set()

            def add_preview(asset: PreviewAsset) -> None:
                if not asset.url:
                    return
                for i, old in enumerate(previews):
                    if old.url == asset.url and old.source_id == asset.source_id:
                        if int(asset.duration_ms or 0) > int(old.duration_ms or 0):
                            previews[i] = asset
                        return
                previews.append(asset)

            for sid, link, name in seeds:
                if sid in loaded:
                    continue
                try:
                    d = self.catalog.detail(sid, link)
                except Exception:  # noqa: BLE001
                    continue
                for asset in list(getattr(d, "previews", []) or []):
                    add_preview(asset)
                if not d.all_episodes:
                    if getattr(d, "asset_role", "") == "preview" and preview_detail is None:
                        preview_detail = d
                    if getattr(d, "asset_role", "") == "preview" and not d.previews:
                        # 卡片来自预告目录，可能只是“有预告条目”，站点详情
                        # 并没有公开 free preview；清掉封面卡带进来的占位
                        # 资产，避免详情页出现可点但必然解析失败的预告按钮。
                        previews = [a for a in previews
                                    if not (a.source_id == sid and a.url == link)]
                    continue
                if not d.source_id:
                    d.source_id = sid
                if not d.source_name:
                    d.source_name = name or sid
                rows.append(d)
                loaded.add(sid)
            if not rows and preview_detail is None:
                d = self.catalog.detail(source_id, url)
                if not d.source_id:
                    d.source_id = source_id
                for asset in list(getattr(d, "previews", []) or []):
                    add_preview(asset)
                if getattr(d, "asset_role", "") == "preview" or d.previews:
                    preview_detail = d
                else:
                    rows = [d]
            # 从发现页带来的预告只有 URL/封面，时长要进详情页补；继续观看
            # 直接进来时则完全按番号补一次。
            if rows and (not previews or any(not int(a.duration_ms or 0) for a in previews)):
                try:
                    for asset in self.catalog.previews_for(rows[0].title):
                        add_preview(asset)
                except Exception:  # noqa: BLE001
                    pass
            quality = self._probe_qualities(rows) if len(rows) > 1 else {}
            return rows, quality, previews, preview_detail

        def ok(result: object) -> None:
            if gen != self._load_gen:
                return  # 旧详情的异步结果晚到，不能覆盖当前页
            rows, quality, previews, preview_detail = result  # type: ignore[misc]
            self.previews = list(previews or [])
            if not rows and preview_detail is None:
                self.loading.setText("加载失败：没有拿到详情")
                self.stack.setCurrentWidget(self.loading)
                return
            self._known = {str(d.source_id): d for d in rows if d.all_episodes}
            self._quality = dict(quality or {})
            if rows:
                primary = pick_primary(rows, self._quality) or rows[0]
                self._render(primary)  # type: ignore[arg-type]
            else:
                self._render(preview_detail)  # type: ignore[arg-type]

        def bad(msg: str) -> None:
            if gen != self._load_gen:
                return
            self.loading.setText(f"加载失败：{msg}")
            self.stack.setCurrentWidget(self.loading)

        run_async(work, ok, bad)

    def _probe_qualities(self, details: List[TitleDetail]) -> Dict[str, int]:
        """拉一次每个源的首集解析，拿到真实画质；失败就退回详情自带的线索。

        只在后台线程调用。按“作品标题 + 片源”缓存，详情页反复打开不会重复解析。
        """
        out: Dict[str, int] = {}
        for d in details:
            sid = str(d.source_id or "")
            if not sid:
                continue
            key = (normalize_title(d.title), sid)
            hit = self._quality_cache.get(key)
            if hit is None:
                hit = 0
                if d.all_episodes:
                    try:
                        spec = self.catalog.resolve(sid, d.all_episodes[0])
                        hit = quality_height(str(spec.quality or ""))
                    except Exception:  # noqa: BLE001
                        hit = 0
                self._quality_cache[key] = hit
            out[sid] = int(hit or 0)
        return out

    def _clear_body(self) -> None:
        self.ep_buttons = []
        self.season_buttons = []
        while self.body_lay.count():
            self._drop_item(self.body_lay.takeAt(0))

    def _drop_item(self, item) -> None:
        """递归删除布局项：选集区本身是嵌套 QVBoxLayout，不能只删外层 widget。"""
        w = item.widget()
        if w:
            w.setParent(None)
            w.deleteLater()
        lay = item.layout()
        if lay:
            while lay.count():
                self._drop_item(lay.takeAt(0))
            lay.deleteLater()

    def show_detail(self, detail: TitleDetail, source_id: str, url: str = "",
                    variants: Optional[List[CatalogItem]] = None,
                    previews: Optional[List[PreviewAsset]] = None) -> None:
        """用已加载的详情直接渲染，避免从继续观看进入时再请求一次。"""
        self._load_gen += 1
        self._prefer = None
        self.source_id = source_id
        self.url = url or detail.url or detail.page_url
        self.variants = list(variants or [])
        self.previews = list(previews or getattr(detail, "previews", []) or [])
        self._seed_previews = list(self.previews)
        self._known = {}
        if not detail.source_id:
            detail.source_id = source_id
        self._known[str(detail.source_id or source_id)] = detail
        self._quality = {}
        self._render(detail)

    @staticmethod
    def _flat_index(detail: TitleDetail, season_no: int, episode_no: int) -> int:
        """按 1-based 季/集序号找扁平索引，避免不同片源集号错位。"""
        flat = 0
        for si, season in enumerate(detail.seasons, 1):
            for ei, _ep in enumerate(season.episodes, 1):
                if si == season_no and ei == episode_no:
                    return flat
                flat += 1
        return -1

    def _poster_source(self, detail: TitleDetail) -> Tuple[str, str]:
        """详情页封面优先用预告的竖版海报，没有才回退正片封面。

        正片源（尤其 missav）的 cover 是 16:9 横图，塞进 210×286 的竖版
        封面位会裁掉主体；预告源的 ``ps`` 海报本身就是竖版，观感一致。
        """
        assets = list(self.previews or getattr(detail, "previews", []) or [])
        for asset in assets:
            if str(asset.cover or "").strip():
                return str(asset.cover), str(asset.source_id or self.source_id)
        return str(detail.cover or ""), str(self.source_id)

    def _render(self, detail: TitleDetail, aggregate: bool = True) -> None:
        self._clear_body()  # 渲染前再清一次，避免任何迟到的旧布局残留
        self.stack.setCurrentWidget(self.scroll)
        self.detail = detail
        if not self.previews and getattr(detail, "previews", None):
            self.previews = list(detail.previews or [])
        sid = str(detail.source_id or self.source_id)
        if sid:
            detail.source_id = sid
            self.source_id = sid
            self._known[sid] = detail
        self._history_map = self.history.for_detail(detail)
        latest = self.history.latest_for_detail(detail)
        if self.previews and not detail.asset_role == "preview":
            try:
                wid = self.history.content.match_title(detail.title)
                for asset in self.previews:
                    self.history.content.bind_preview(asset, wid)
            except Exception:  # noqa: BLE001
                pass
        self.setProperty("copyLink", detail.url or self.url)
        shown_title = getattr(detail, "display_title", "") or detail.title
        title_tip = detail.title if shown_title == detail.title else f"{shown_title}\n原文：{detail.title}"
        self.crumb.setText(shown_title)
        self.crumb.setToolTip(title_tip)

        info = QHBoxLayout()
        info.setSpacing(18)

        poster_url, poster_sid = self._poster_source(detail)
        poster = CoverLabel(210, 286, 10)
        poster.set_text(shown_title)
        poster.load(poster_url, lambda u, _sid=poster_sid: self.catalog.cover_bytes(_sid, u))
        self.poster = poster
        self._poster_url = poster_url
        self._poster_source_id = poster_sid
        info.addWidget(poster, 0, Qt.AlignTop)

        right = QVBoxLayout()
        right.setSpacing(8)
        title = QLabel(shown_title)
        title.setStyleSheet("font-size:22px; font-weight:700;")
        title.setWordWrap(True)
        # 与面包屑同理：标题可换行，但不得用 sizeHint 把页面撑宽。
        title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
        title.setMinimumWidth(0)
        title.setToolTip(title_tip)
        title.setProperty("copyLink", detail.url or self.url)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title_row.addWidget(title, 1)
        self.btn_copy_link = link_action()
        self.btn_copy_link.setFixedHeight(30)
        self.btn_copy_link.setToolTip("复制当前详情页链接")
        self.btn_copy_link.clicked.connect(self._copy_link)
        title_row.addWidget(self.btn_copy_link, 0, Qt.AlignTop)
        right.addLayout(title_row)

        if detail.meta:
            meta = QLabel(detail.meta)
            meta.setStyleSheet(f"color:{C['text_dim']}; font-size:12px;")
            right.addWidget(meta)

        resume_index = -1
        if latest and not latest.finished:
            resume_index = self._flat_index(detail, latest.season_no, latest.episode_no)
            if resume_index < 0:
                resume_index = max(0, min(latest.episode_index, len(detail.all_episodes) - 1))
            if resume_index >= 0:
                note = QLabel(f"上次看到 {latest.episode_text} · {latest.progress_text}")
                note.setStyleSheet(f"color:{C['accent_hi']}; font-size:12px;")
                right.addWidget(note)

        if detail.display_tags:
            tag_row = QHBoxLayout()
            tag_row.setSpacing(6)
            for t in detail.display_tags[:10]:
                tag = QLabel(f"#{t}")
                tag.setStyleSheet(f"color:{C['accent_hi']}; font-size:11px;")
                tag_row.addWidget(tag)
            tag_row.addStretch(1)
            right.addLayout(tag_row)

        acts = QHBoxLayout()
        acts.setSpacing(10)
        self.acts_layout = acts
        has_resume = resume_index >= 0
        preview_only = bool(detail.asset_role == "preview" or not detail.all_episodes)
        if preview_only:
            asset = self.previews[0] if self.previews else None
            if asset is None:
                self.btn_play = primary("暂无公开预告")
                self.btn_play.setFixedHeight(36)
                self.btn_play.setEnabled(False)
                self.btn_play.setToolTip("站点详情页没有公开 free preview；可以返回换一部")
            else:
                text = "▶  播放预告"
                if asset.duration_ms:
                    text = f"▶  播放预告 {_clock_ms(asset.duration_ms)}"
                self.btn_play = primary(text)
                self.btn_play.setFixedHeight(36)
                self.btn_play.setToolTip("播放当前片源提供的预告/视频简介；不会写正片进度")
                self.btn_play.clicked.connect(lambda: self._play_preview_asset(asset))
            acts.addWidget(self.btn_play)
            self.btn_sel_all = ghost("全选")
            self.btn_sel_none = ghost("清空")
            self.btn_dl = ghost("下载选中")
            self.sel_label = QLabel("暂无正片")
            self.sel_label.setObjectName("Mute")
            for btn in (self.btn_sel_all, self.btn_sel_none, self.btn_dl):
                btn.setFixedHeight(36)
            self.sel_label.setFixedHeight(36)
            self.sel_label.setAlignment(Qt.AlignVCenter)
            self.btn_sel_all.hide()
            self.btn_sel_none.hide()
            self.btn_dl.hide()
            self.sel_label.setToolTip("当前片源只有预告，不提供正片全集下载")
            acts.addWidget(self.sel_label)
            acts.addStretch(1)
            right.addLayout(acts)
            if asset is None:
                warn = QLabel("该作品没有公开预告，可返回换一部。")
                warn.setStyleSheet(f"color:{C['text_dim']}; font-size:12px;")
                warn.setWordWrap(True)
                right.addWidget(warn)
        else:
            self.btn_play = primary("▶  播放")
            self.btn_play.setFixedHeight(36)
            self.btn_play.setToolTip("播放当前选中集；未选择时从第 1 集开始")
            self.btn_play.clicked.connect(self._play_selected_or_first)
            acts.addWidget(self.btn_play)
            if self.previews:
                asset = self.previews[0]
                label = "▶ 预告"
                if asset.duration_ms:
                    label += f" {_clock_ms(asset.duration_ms)}"
                self.btn_preview = ghost(label)
                self.btn_preview.setFixedHeight(36)
                self.btn_preview.setToolTip(
                    f"{asset.source_name or asset.source_id} 提供的预告/视频简介\n"
                    "预览进度独立，不覆盖正片进度")
                self.btn_preview.clicked.connect(
                    lambda _=False, a=asset: self._play_preview_asset(a))
                acts.addWidget(self.btn_preview)
            if has_resume:
                self.btn_resume = ghost("继续观看")
                self.btn_resume.setFixedHeight(36)
                self.btn_resume.setToolTip(f"{latest.episode_text} · {latest.progress_text}")
                self.btn_resume.clicked.connect(
                    lambda: self._play_context(latest.season_no, latest.episode_no))
                acts.addWidget(self.btn_resume)
            self.btn_sel_all = ghost("全选")
            self.btn_sel_none = ghost("清空")
            self.btn_sel_all.clicked.connect(lambda: self._toggle_all(True))
            self.btn_sel_none.clicked.connect(lambda: self._toggle_all(False))
            self.btn_dl = ghost("下载选中")
            self.btn_dl.clicked.connect(self._download_selected)
            self.sel_label = QLabel("已选 0 集")
            self.sel_label.setObjectName("Mute")
            for btn in (self.btn_sel_all, self.btn_sel_none, self.btn_dl):
                btn.setFixedHeight(36)
            self.sel_label.setFixedHeight(36)
            self.sel_label.setAlignment(Qt.AlignVCenter)
            acts.addWidget(self.btn_sel_all)
            acts.addWidget(self.btn_sel_none)
            acts.addWidget(self.btn_dl)
            acts.addWidget(self.sel_label)
            acts.addStretch(1)
            right.addLayout(acts)

        desc_text = getattr(detail, "display_desc", "") or "暂无简介"
        desc = QLabel(desc_text)
        desc.setWordWrap(True)
        desc.setTextInteractionFlags(Qt.TextSelectableByMouse)
        desc.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        if detail.desc_zh and detail.desc_zh != detail.desc:
            desc.setToolTip(f"原文：{detail.desc}")
        desc.setStyleSheet(f"color:{C['text_dim']}; font-size:12px; line-height:160%;")
        right.addWidget(desc)
        right.addStretch(1)
        info.addLayout(right, 1)
        wrap = QWidget()
        wrap.setLayout(info)
        self.body_lay.addWidget(wrap)

        # 选集；预告详情没有集，只显示一条明确的“暂无正片”说明。
        if preview_only:
            eps_head = SectionHeader("预告/视频简介", "当前片源只提供附属资产，不占集号")
            self.body_lay.addWidget(eps_head)
            text = ("当前片源只有预告，暂无正片全集。可在搜索结果里换一个带正片的片源。"
                    if self.previews else
                    "该作品没有公开预告，暂无正片全集；可以返回换一部。")
            note = QLabel(text)
            note.setWordWrap(True)
            note.setStyleSheet(f"color:{C['text_dim']}; font-size:12px;")
            self.body_lay.addWidget(note)
            if self.previews:
                row = QHBoxLayout()
                asset = self.previews[0]
                btn = ghost("▶ 播放当前预告")
                btn.clicked.connect(lambda: self._play_preview_asset(asset))
                row.addWidget(btn)
                src = QLabel(f"{asset.source_name or asset.source_id} · 公开 free preview")
                src.setStyleSheet(f"color:{C['text_dim']}; font-size:11px;")
                row.addWidget(src)
                row.addStretch(1)
                holder = QWidget()
                holder.setLayout(row)
                self.body_lay.addWidget(holder)
            self.body_lay.addStretch(1)
            self._prefer = None
            QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(0))
            return

        eps_head = SectionHeader("选集", f"共 {len(detail.all_episodes)} 集 · 单击播放，Ctrl + 单击多选")
        self.body_lay.addWidget(eps_head)

        if len(detail.seasons) > 1:
            srow = QHBoxLayout()
            srow.setSpacing(8)
            group = QButtonGroup(self)
            group.setExclusive(True)
            for i, season in enumerate(detail.seasons):
                b = chip(season.name or f"第 {i + 1} 季", size=12)
                if i == 0:
                    b.setChecked(True)
                if season.url:
                    b.setProperty("copyLink", season.url)
                    b.setToolTip(f"{season.name}\n右键复制本季链接")
                b.clicked.connect(lambda _=False, idx=i: self._show_season(idx))
                group.addButton(b)
                srow.addWidget(b)
                self.season_buttons.append(b)
            srow.addStretch(1)
            holder = QWidget()
            holder.setLayout(srow)
            self.body_lay.addWidget(holder)

        self.ep_area = QVBoxLayout()
        self.body_lay.addLayout(self.ep_area)
        self.body_lay.addStretch(1)
        prefer = self._prefer
        self._prefer = None
        self._show_season(0)
        if prefer:
            self._apply_prefer(*prefer)
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(0))
        if aggregate:
            self._aggregate_sources(detail)

    def _apply_prefer(self, season_no: int, episode_no: int) -> None:
        """切源后保持相同季/集，只选中不自动播放。"""
        if not self.detail or not self.detail.seasons:
            return
        si = max(0, min(int(season_no) - 1, len(self.detail.seasons) - 1))
        self._show_season(si)
        for i, b in enumerate(self.season_buttons):
            b.setChecked(i == si)
        season = self.detail.seasons[si]
        if not season.episodes:
            return
        ei = max(0, min(int(episode_no) - 1, len(season.episodes) - 1))
        self._active_ep = season.episodes[ei]
        for i, b in enumerate(self.ep_buttons):
            b.setChecked(i == ei)
        if hasattr(self, "btn_copy_link"):
            self.btn_copy_link.setToolTip("复制当前集链接")
        self._update_sel()
        self.toast.emit(f"已切到「{self.detail.source_name}」第 {ei + 1} 集")

    def _switch_context(self) -> Tuple[int, int]:
        """当前上下文（选中集 > 最近未看完 > 当前季第1集）。"""
        if self.detail and self._active_ep is not None:
            flat = 0
            for si, season in enumerate(self.detail.seasons, 1):
                for ei, ep in enumerate(season.episodes, 1):
                    if ep is self._active_ep:
                        return si, ei
                    flat += 1
        if self.detail:
            latest = self.history.latest_for_detail(self.detail)
            if latest and not latest.finished:
                return latest.season_no, latest.episode_no
        return self._season_idx + 1, 1

    def _switch_source(self, detail: TitleDetail) -> None:
        season_no, episode_no = self._switch_context()
        self.open(detail.source_id, detail.url or detail.page_url,
                  prefer=(season_no, episode_no), variants=self.variants,
                  previews=self.previews)

    @staticmethod
    def _detail_variant(detail: TitleDetail) -> CatalogItem:
        count = len(detail.all_episodes)
        sub = f"{len(detail.seasons)} 季 · {count} 集" if len(detail.seasons) > 1 else f"{count} 集"
        return CatalogItem(
            title=detail.title, url=detail.url or detail.page_url, cover=detail.cover,
            sub=sub, source_id=detail.source_id, source_name=detail.source_name,
            kind=detail.kind, extra={"episode_count": str(count)},
            title_zh=getattr(detail, "title_zh", ""),
        )

    def _merge_variants(self, extra: List[CatalogItem]) -> List[CatalogItem]:
        merged: Dict[str, CatalogItem] = {}
        for item in list(self.variants) + list(extra):
            sid = str(item.source_id or "")
            if not sid:
                continue
            old = merged.get(sid)
            if old is None or int(item.extra.get("episode_count") or 0) > int(
                    old.extra.get("episode_count") or 0):
                merged[sid] = item
        current = self.detail.source_id or self.source_id
        rows = list(merged.values())
        rows.sort(key=lambda it: (0 if it.source_id == current else 1,
                                  -int(it.extra.get("episode_count") or 0),
                                  it.source_name))
        self.variants = rows
        return rows

    def _switch_variant(self, item: CatalogItem) -> None:
        if not item.url or item.source_id == (self.detail.source_id if self.detail else ""):
            return
        season_no, episode_no = self._switch_context()
        self.open(item.source_id, item.url, prefer=(season_no, episode_no),
                  variants=self.variants, previews=self.previews)

    def _rebuild_variants(self) -> List[CatalogItem]:
        """播放页源下拉用：按已加载详情重建，不再依赖详情页的源卡片。"""
        rows: Dict[str, CatalogItem] = {}
        for item in self.variants:
            sid = str(item.source_id or "")
            if sid:
                rows[sid] = item
        for sid, d in self._known.items():
            count = len(d.all_episodes)
            if not sid or not count:
                continue
            rows[sid] = CatalogItem(
                title=d.title, url=d.url or d.page_url, cover=d.cover,
                sub=f"{count} 集", source_id=sid, source_name=d.source_name or sid,
                kind=d.kind, extra={"episode_count": str(count)},
                title_zh=getattr(d, "title_zh", ""),
            )
        items = list(rows.values())
        items.sort(key=lambda it: (-int(it.extra.get("episode_count") or 0),
                                   it.source_name or it.source_id))
        self.variants = items
        return items

    def _accept_details(self, rows: List[TitleDetail], quality: Dict[str, int]) -> None:
        for d in rows:
            sid = str(d.source_id or "")
            if sid and d.all_episodes:
                self._known[sid] = d
        self._quality.update({str(k): int(v or 0) for k, v in quality.items()})
        self._rebuild_variants()
        if not self.detail or not self._known:
            return
        primary = pick_primary(list(self._known.values()), self._quality)
        if primary is None:
            return
        if len(primary.all_episodes) <= len(self.detail.all_episodes):
            return
        pos = self.scroll.verticalScrollBar().value()
        self._render(primary, aggregate=False)
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(pos))

    def _aggregate_sources(self, detail: TitleDetail) -> None:
        """后台补齐同剧其它源，只用于集数与画质决策，不再渲染“播放源”卡片。"""
        content = self.history.content
        work_id = content.bind_detail(detail, self.source_id or detail.source_id)
        if work_id:
            for asset in self.previews:
                content.bind_preview(asset, work_id)
        key = normalize_title(detail.title)
        cached = self._same_cache.get(work_id)
        if cached is not None:
            self._same_gen += 1
            gen = self._same_gen
            snap = list(self._known.values())

            def cached_work():
                return self._probe_qualities(snap + list(cached))

            def cached_ok(quality: object) -> None:
                if gen != self._same_gen:
                    return
                self._accept_details(list(cached), dict(quality or {}))  # type: ignore[arg-type]

            run_async(cached_work, cached_ok, lambda _msg: None)
            return
        self._same_gen += 1
        gen = self._same_gen
        title = detail.title
        known_snapshot = list(self._known.values())
        known_ids = {str(d.source_id or "") for d in known_snapshot}

        def same_title(other: str) -> bool:
            if normalize_title(other) == key:
                return True
            if content.match_title(other) == work_id:
                return True
            near = content.suggest_title(other, 1, 0.94)
            return bool(near and near[0][0] == work_id)

        def work():
            rows: List[TitleDetail] = []
            groups = self.catalog.search_all(title, 1)
            for src, page, _err in groups:
                if src.id in known_ids:
                    continue
                match = None
                for sec in getattr(page, "sections", []) or []:
                    for item in list(getattr(sec, "items", []) or []):
                        if same_title(getattr(item, "title", "")):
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
                if not other.all_episodes or not same_title(other.title):
                    continue
                if not other.source_id:
                    other.source_id = src.id
                if not other.source_name:
                    other.source_name = src.name
                confidence = 1.0 if normalize_title(other.title) == key else 0.94
                content.bind_detail(other, src.id, work_id=work_id, confidence=confidence)
                rows.append(other)
            rows.sort(key=lambda d: len(d.all_episodes), reverse=True)
            rows = rows[:8]
            quality = self._probe_qualities(known_snapshot + rows)
            return rows, quality

        def ok(result: object) -> None:
            if gen != self._same_gen or not self.detail:
                return
            if content.match_title(self.detail.title) != work_id:
                return
            rows, quality = result  # type: ignore[misc]
            self._same_cache[work_id] = list(rows)
            self._accept_details(list(rows), dict(quality or {}))

        def bad(_msg: str) -> None:
            # 补齐失败不影响当前详情，播放器里仍然可以手动换源。
            return

        run_async(work, ok, bad)

    def _episode_context(self, ep: Episode) -> Tuple[int, int]:
        if self.detail:
            for si, season in enumerate(self.detail.seasons, 1):
                for ei, item in enumerate(season.episodes, 1):
                    if item is ep:
                        return si, ei
        return self._season_idx + 1, 1

    def _target_for_episode(self, ep: Episode) -> Tuple[TitleDetail, int]:
        rows = list(self._known.values()) or ([self.detail] if self.detail else [])
        season_no, episode_no = self._episode_context(ep)
        hit = pick_episode_source(rows, season_no, episode_no, self._quality)
        if hit is not None:
            return hit
        if not self.detail:
            return self.detail, 0  # type: ignore[return-value]
        idx = self.detail.all_episodes.index(ep) if ep in self.detail.all_episodes else 0
        return self.detail, idx

    def _play_episode(self, ep: Episode) -> None:
        target, idx = self._target_for_episode(ep)
        if not target:
            return
        self._rebuild_variants()
        self.playSeries.emit(target, target.source_id or self.source_id, idx, self.variants)

    def _play_preview_asset(self, asset: PreviewAsset) -> None:
        if not self.detail or not asset:
            return
        parent = self.detail
        sid = str(asset.source_id or self.source_id)
        self.playPreview.emit(parent, sid, asset)

    def _play_context(self, season_no: int, episode_no: int) -> None:
        if not self.detail:
            return
        hit = episode_at(self.detail, season_no, episode_no)
        if hit is not None:
            self._play_episode(hit[0])

    def invalidate_same_cache(self) -> None:
        self._same_cache.clear()
        self._same_gen += 1

    def _copy_link(self) -> None:
        url = ""
        kind = "链接"
        if self._active_ep is not None:
            url = self._active_ep.url
            kind = "本集链接"
        elif self.detail:
            seasons = self.detail.seasons
            if 0 <= self._season_idx < len(seasons):
                season = seasons[self._season_idx]
                url = season.url or ""
                kind = "本季链接" if len(seasons) > 1 else "链接"
            url = url or self.detail.url or self.detail.page_url or self.url
        url = url or self.url
        if not url:
            self.toast.emit("当前页面没有可复制的链接")
            return
        QGuiApplication.clipboard().setText(url)
        self.toast.emit(f"{kind}已复制")

    def refresh(self) -> None:
        """从播放页返回时重读进度标记，保留当前季和滚动位置。"""
        if not self.detail:
            return
        season_idx = self._season_idx
        pos = self.scroll.verticalScrollBar().value()
        self._render(self.detail)
        if season_idx > 0 and season_idx < len(self.detail.seasons):
            self._show_season(season_idx)
            for i, b in enumerate(self.season_buttons):
                b.setChecked(i == season_idx)
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(pos))

    def _show_season(self, idx: int) -> None:
        if not self.detail:
            return
        self._season_idx = idx
        self._active_ep = None
        if hasattr(self, "btn_copy_link"):
            self.btn_copy_link.setToolTip(
                "复制当前季链接" if len(self.detail.seasons) > 1 else "复制详情页链接")
        while self.ep_area.count():
            item = self.ep_area.takeAt(0)
            w = item.widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        self.ep_buttons = []
        seasons = self.detail.seasons
        season = seasons[max(0, min(idx, len(seasons) - 1))] if seasons else None
        flow = FlowWidget(h_spacing=8, v_spacing=8)
        for pos, ep in enumerate((season.episodes if season else []), 1):
            b = EpisodeButton(ep)
            b.setProperty("copyLink", ep.url)
            b.clicked.connect(lambda checked=False, btn=b: self._on_ep_clicked(btn))
            b.setChecked(len(self.ep_buttons) == 0 and idx == 0)
            status = self._history_map.get((idx + 1, pos))
            if status:
                dur = int(status.get("duration_ms") or 0)
                ratio = (int(status.get("position_ms") or 0) / dur) if dur > 0 else 0.0
                b.mark_history(bool(status.get("finished")), max(0.0, min(1.0, ratio)))
            flow.add(b)
            self.ep_buttons.append(b)

        holder = QWidget()
        hlay = QVBoxLayout(holder)
        hlay.setContentsMargins(0, 0, 0, 0)
        hlay.addWidget(flow)
        self.ep_area.addWidget(holder)
        self._update_sel()

    def _on_ep_clicked(self, btn: EpisodeButton) -> None:
        """单击 = 选中并立即播放；Ctrl/Shift + 单击 = 多选（批量下载）。"""
        from PySide6.QtWidgets import QApplication

        mods = QApplication.keyboardModifiers()
        if mods & (Qt.ControlModifier | Qt.ShiftModifier):
            btn.setChecked(not btn.isChecked())
            self._active_ep = btn.ep if btn.isChecked() else None
            if hasattr(self, "btn_copy_link"):
                self.btn_copy_link.setToolTip(
                    "复制当前集链接" if self._active_ep else "复制当前季链接")
            self._update_sel()
            return
        for b in self.ep_buttons:
            b.setChecked(b is btn)
        self._active_ep = btn.ep
        if hasattr(self, "btn_copy_link"):
            self.btn_copy_link.setToolTip("复制当前集链接")
        self._update_sel()
        if self.detail and btn.ep in self.detail.all_episodes:
            self._play_episode(btn.ep)

    def _toggle_all(self, value: bool) -> None:
        for b in self.ep_buttons:
            b.setChecked(value)
        self._update_sel()

    def _update_sel(self) -> None:
        n = sum(1 for b in self.ep_buttons if b.isChecked())
        self.sel_label.setText(f"已选 {n} 集")
        self.btn_dl.setEnabled(n > 0)
        self.btn_play.setEnabled(bool(self.ep_buttons))

    def _selected(self) -> List[EpisodeButton]:
        return [b for b in self.ep_buttons if b.isChecked()]

    def _play_selected_or_first(self) -> None:
        if not self.detail or not self.ep_buttons:
            return
        sel = self._selected()
        target = sel[0] if sel else self.ep_buttons[0]
        self._play_episode(target.ep)

    def _download_selected(self) -> None:
        if not self.detail:
            return
        sel = self._selected()
        if not sel:
            self.toast.emit("先选集再下载")
            return
        targets = [self._episode_context(b.ep) for b in sel]
        groups = group_by_source(list(self._known.values()) or [self.detail],
                                 targets, self._quality)
        if not groups:
            groups = {self.source_id: [b.ep for b in sel]}
        # 不在界面线程解析地址：立即把任务放进下载队列，由下载线程解析。
        # 同一集可能按画质落到不同源，所以按源分组各发一次。
        for sid, eps in groups.items():
            self.downloadEpisodes.emit(sid, eps, self.detail.title)
        self.toast.emit(f"已加入 {len(sel)} 个下载任务")


class DownloadsPage(QWidget):
    toast = Signal(str)

    def __init__(self, manager, parent=None) -> None:
        super().__init__(parent)
        self.manager = manager
        self._rows: List[int] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(10)

        head, hlay = _page_header("下载", "队列、进度与失败重试")
        self.stat = QLabel("暂无任务")
        self.stat.setObjectName("Dim")
        hlay.addWidget(self.stat)
        root.addWidget(head)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.btn_start = primary("开始全部")
        self.btn_start.clicked.connect(manager.start)
        self.btn_cancel = ghost("取消选中")
        self.btn_cancel.clicked.connect(self._cancel_selected)
        self.btn_retry = ghost("重试失败")
        self.btn_retry.clicked.connect(lambda: manager.retry())
        self.btn_clear = ghost("清理已结束")
        self.btn_clear.clicked.connect(manager.clear_finished)
        self.btn_remove = ghost("移除选中")
        self.btn_remove.clicked.connect(self._remove_selected)
        self.btn_dir = ghost("打开下载目录")
        self.btn_dir.clicked.connect(manager.open_dir)
        for w in (self.btn_start, self.btn_cancel, self.btn_retry, self.btn_clear,
                  self.btn_remove, self.btn_dir):
            tools.addWidget(w)
        tools.addStretch(1)
        root.addLayout(tools)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setFixedHeight(8)
        self.bar.setTextVisible(False)
        root.addWidget(self.bar)

        # 失败任务的人话出口：标题 + 一句处置建议 + 详情/日志，不让用户只看到截断单元格。
        self.error_banner = QFrame()
        self.error_banner.setObjectName("DownloadError")
        self.error_banner.setStyleSheet(
            "QFrame#DownloadError{background:rgba(239,95,107,0.08);"
            "border:1px solid rgba(239,95,107,0.34);border-radius:8px;}")
        elay = QHBoxLayout(self.error_banner)
        elay.setContentsMargins(12, 8, 12, 8)
        elay.setSpacing(10)
        self.error_title = QLabel("")
        self.error_title.setStyleSheet(f"color:{C['err']}; font-size:13px; font-weight:600;")
        self.error_hint = ElidedLabel("")
        self.error_hint.setStyleSheet(f"color:{C['text_dim']}; font-size:12px;")
        self.btn_error_detail = ghost("详情 / 日志")
        self.btn_error_detail.clicked.connect(self._show_error_detail)
        elay.addWidget(self.error_title)
        elay.addWidget(self.error_hint, 1)
        elay.addWidget(self.btn_error_detail)
        self.error_banner.hide()
        root.addWidget(self.error_banner)
        self._error_job: Optional[dict] = None

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["名称", "状态", "进度", "速度", "剩余", "文件"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for i, wdt in ((1, 160), (2, 128), (3, 92), (4, 82), (5, 300)):
            self.table.setColumnWidth(i, wdt)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._row_menu)
        self.table.doubleClicked.connect(self._open_selected)
        root.addWidget(self.table, 1)

        manager.jobsChanged.connect(self.refresh)
        QTimer.singleShot(0, lambda: self.refresh(manager.snapshot()))

    def refresh(self, jobs: List[dict]) -> None:
        sel_ids = self._selected_ids()
        self.table.setRowCount(0)
        self._rows = []
        running = done = failed = 0
        total_pct = 0.0
        latest_error: Optional[dict] = None
        for job in jobs:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self._rows.append(int(job["id"]))
            state = str(job["state"])
            if state == "run":
                running += 1
            elif state == "done":
                done += 1
            elif state in ("fail", "cancel"):
                failed += 1
            if state == "fail" and latest_error is None:
                latest_error = job
            label = {"wait": "排队", "run": "下载中", "pause": "已暂停", "done": "已完成",
                     "fail": "失败", "cancel": "已取消"}.get(state, state)
            if state == "fail":
                label = str(job.get("error_title") or job.get("detail") or "下载失败")
            self._set(row, 0, str(job["title"]))
            self._set(row, 1, label)
            self.table.setCellWidget(
                row, 2, DownloadProgressCell(float(job["pct"]), state))
            self._set(row, 3, str(job.get("speed_text") or "—"))
            self._set(row, 4, str(job.get("eta_text") or "—"))
            file_path = str(job.get("dest") or "")
            file_text = file_path or str(job.get("detail") or "")
            self._set(row, 5, file_text, tooltip=file_path or file_text,
                      data=file_path or None)
            if state == "done":
                color = QColor(C["ok"])
            elif state in ("fail", "cancel"):
                color = QColor(C["err"] if state == "fail" else C["text_mute"])
            elif state == "run":
                color = QColor(C["accent_hi"])
            else:
                color = QColor(C["text_dim"])
            self.table.item(row, 1).setForeground(color)
            total_pct += float(job["pct"])
        self.stat.setText(f"共 {len(jobs)} 个任务 · 进行中 {running} · 完成 {done} · 异常 {failed}")
        self._error_job = latest_error
        if latest_error:
            self.error_title.setText(f"{latest_error.get('title') or '下载任务'} · "
                                     f"{latest_error.get('error_title') or '下载失败'}")
            self.error_hint.setText(str(latest_error.get("error_hint") or
                                       "点「详情 / 日志」查看技术原因和本机日志路径。"))
            self.error_banner.show()
        else:
            self.error_banner.hide()
        if jobs:
            self.bar.setValue(int(total_pct / len(jobs) * 10))
        else:
            self.bar.setValue(0)
        for rid in sel_ids:
            if rid in self._rows:
                self.table.selectRow(self._rows.index(rid))

    def _show_error_detail(self) -> None:
        job = self._error_job
        if not job:
            return
        log = str(job.get("log_path") or "")
        if not log:
            info, log = incident("download", RuntimeError(str(job.get("detail") or "下载失败")),
                                 context=str(job.get("title") or ""))
        else:
            info = ErrorInfo(
                errorClass=str(job.get("error_class") or "dependency"),
                title=str(job.get("error_title") or "下载失败"),
                hint=str(job.get("error_hint") or "查看技术详情和日志后重试。"),
                detail=str(job.get("error_text") or job.get("detail") or ""),
            )
        ErrorDialog(self, info, log, str(job.get("title") or "")).exec()

    def _set(self, row: int, col: int, text: str, tooltip: Optional[str] = None,
             data: Optional[str] = None) -> None:
        item = QTableWidgetItem(text)
        item.setToolTip(text if tooltip is None else tooltip)
        if data is not None:
            item.setData(Qt.UserRole, data)
        self.table.setItem(row, col, item)

    def _job_at_row(self, row: int) -> Optional[dict]:
        if not (0 <= row < len(self._rows)):
            return None
        wanted = self._rows[row]
        for job in self.manager.snapshot():
            if int(job.get("id", -1)) == wanted:
                return job
        return None

    def _row_menu(self, pos) -> None:
        """文件列右键：复制完整路径（悬浮也显示全文）。"""
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        row = idx.row()
        job = self._job_at_row(row)
        if job is None:
            return
        self.table.selectRow(row)
        path = str(job.get("dest") or "")
        menu = QMenu(self)
        act_copy = menu.addAction("复制路径")
        act_copy.setEnabled(bool(path))
        act_open = menu.addAction("打开所在文件夹")
        act_open.setEnabled(bool(path and os.path.exists(path)))
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen is act_copy and path:
            QGuiApplication.clipboard().setText(path)
            self.toast.emit("已复制完整路径")
        elif chosen is act_open and path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))

    def _selected_ids(self) -> List[int]:
        ids = []
        for idx in self.table.selectionModel().selectedRows():
            if 0 <= idx.row() < len(self._rows):
                ids.append(self._rows[idx.row()])
        return ids

    def _cancel_selected(self) -> None:
        for jid in self._selected_ids():
            self.manager.cancel(jid)

    def _remove_selected(self) -> None:
        for jid in self._selected_ids():
            self.manager.remove(jid)

    def _open_selected(self) -> None:
        ids = self._selected_ids()
        if not ids:
            return
        for job in self.manager.snapshot():
            if int(job["id"]) == ids[0] and job.get("dest") and os.path.exists(str(job["dest"])):
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(job["dest"])))
                return
        self.toast.emit("该任务还没有生成文件")


class LibraryPage(QWidget):
    playFile = Signal(str)
    openDetail = Signal(str, str)
    toast = Signal(str)

    def __init__(self, settings: Settings, parent=None,
                 history: Optional[HistoryStore] = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.history = history or HistoryStore()
        self.rows: List[dict] = []
        self.view: List[dict] = []
        self.updater_dir = lib.find_updater_dir()
        self._load_gen = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(10)
        sub = "追更管家成片 + 本地下载，按剧集聚合"
        if self.updater_dir:
            sub += " · 已连接追更管家"
        head, hlay = _page_header("片库", sub)
        self.count = QLabel("")
        self.count.setObjectName("Dim")
        hlay.addWidget(self.count)
        self.health_hint = _ClickableLabel("")
        self.health_hint.setObjectName("Mute")
        self.health_hint.setCursor(Qt.PointingHandCursor)
        self.health_hint.setToolTip("打开片库健康中心，可一键定位到具体文件")
        self.health_hint.clicked.connect(self._open_health)
        hlay.addWidget(self.health_hint)
        root.addWidget(head)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search = SearchEdit()
        self.search.setPlaceholderText("搜索片库剧名")
        self.search.setFixedWidth(280)
        self.search.searchChanged.connect(lambda _=None: self._apply_filter())
        tools.addWidget(self.search)
        self.filter = QComboBox()
        self.filter.addItems(["全部", "落后源", "本地领先", "已最新", "仅本地"])
        self.filter.currentIndexChanged.connect(lambda _=None: self._apply_filter())
        tools.addWidget(self.filter)
        self.btn_play = primary("播放")
        self.btn_play.clicked.connect(self._play_selected)
        self.btn_episodes = ghost("剧集总览")
        self.btn_episodes.setToolTip("把选中作品的每一集集中展示，缺集一眼可见")
        self.btn_episodes.clicked.connect(self._open_episodes)
        self.btn_refresh = ghost("刷新")
        self.btn_refresh.clicked.connect(self.reload)
        self.btn_health = ghost("片库健康")
        self.btn_health.clicked.connect(self._open_health)
        self.btn_updater = ghost("打开追更管家")
        self.btn_updater.clicked.connect(self._open_updater)
        for w in (self.btn_play, self.btn_episodes, self.btn_refresh, self.btn_health,
                  self.btn_updater):
            tools.addWidget(w)
        tools.addStretch(1)
        root.addLayout(tools)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["作品", "季", "本地最新", "源最新", "文件 / 大小", "来源", "更新时间", "状态"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.setProperty("ownContextMenu", True)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for i, wdt in ((1, 62), (2, 78), (3, 70), (4, 145), (5, 130), (6, 152), (7, 86)):
            self.table.setColumnWidth(i, wdt)
        self.table.doubleClicked.connect(self._play_selected)
        self.table.cellClicked.connect(self._on_cell_clicked)
        root.addWidget(self.table, 1)
        self.reload()

    def reload(self) -> None:
        out = self.settings.out_dir
        self.updater_dir = lib.find_updater_dir()
        self._load_gen += 1
        gen = self._load_gen
        run_async(lambda: lib.scan_series(out, self.updater_dir, self.history.content),
                  lambda rows: self._fill(rows) if gen == self._load_gen else None,
                  lambda msg: self.toast.emit(msg))

    def _fill(self, rows: object) -> None:
        self.rows = list(rows) if rows else []
        self._update_health_hint()
        self._apply_filter()

    def _update_health_hint(self) -> None:
        report = lib_health.load_last_report()
        summary = report.get("summary") if isinstance(report, dict) else {}
        if not summary:
            self.health_hint.setText("健康：未体检 →")
            self.health_hint.setToolTip("还没体检；点击打开片库健康中心，可定位到具体文件")
            self.health_hint.setStyleSheet(f"color:{C['text_mute']};")
            self.btn_health.setText("片库健康")
            return
        pending = int(summary.get("error") or 0) + int(summary.get("warn") or 0)
        if pending:
            self.health_hint.setText(f"健康：{pending} 项待处理 →")
            self.health_hint.setToolTip("点击打开问题列表；双击问题或点「定位文件」在资源管理器中选中文件")
            self.health_hint.setStyleSheet(f"color:{C['warn']};")
            self.btn_health.setText(f"片库健康 · {pending}")
        else:
            info = int(summary.get("info") or 0)
            self.health_hint.setText("健康：正常" + (f" · {info} 条提示 →" if info else " →"))
            self.health_hint.setToolTip("点击打开片库健康中心")
            self.health_hint.setStyleSheet(f"color:{C['ok']};")
            self.btn_health.setText("片库健康")

    def _open_health(self) -> None:
        LibraryHealthDialog(self.rows, self).exec()
        self._update_health_hint()

    def _open_passport(self) -> None:
        row = self._selected_row()
        if row:
            PassportDialog(row, self).exec()

    def _open_episodes(self, row=None) -> None:
        row = row if isinstance(row, dict) else self._selected_row()
        if not row:
            self.toast.emit("先在片库里选中一部作品")
            return
        dlg = EpisodeOverviewDialog(row, self)
        dlg.playRequested.connect(self.playFile.emit)
        dlg.exec()

    def _local_aligned(self, row: dict, upto: int) -> bool:
        """本地 1..upto 是否连续；合并成片按整季处理。"""
        if upto <= 0:
            return False
        covered: set[int] = set()
        for f in row.get("files") or []:
            ep = int(f.get("episode") or 0)
            if ep <= 0:
                continue
            if f.get("role") == "merged":
                covered.update(range(1, ep + 1))
                continue
            meta = lib.parse_filename(str(f.get("name") or ""))
            start = int(meta.get("episode") or ep)
            end = int(meta.get("end") or ep)
            if start > 0 and end >= start:
                covered.update(range(start, end + 1))
            else:
                covered.add(ep)
        return all(i in covered for i in range(1, upto + 1))

    def _status(self, row: dict) -> Tuple[str, str]:
        local = int(row.get("latest_local") or 0)
        source = int(row.get("latest_source") or 0)
        if not row.get("path"):
            return "无文件", C["text_dim"]
        if not row.get("enabled", True):
            return "已停用", C["text_dim"]
        if source and local > source:
            return f"本地领先 {local - source} 集", C["warn"]
        if source and local < source:
            return f"落后 {source - local} 集", C["err"]
        if source and local == source:
            if self._local_aligned(row, local):
                return "已最新", C["accent_hi"]
            return "缺集", C["warn"]
        return "仅本地", C["text_mute"]

    def _on_cell_clicked(self, index) -> None:
        """点状态列：本地领先直接播最新集，缺集/落后打开剧集总览。"""
        if index.column() != 7 or not 0 <= index.row() < len(self.view):
            return
        row = self.view[index.row()]
        status, _ = self._status(row)
        if status.startswith("本地领先"):
            self._play_latest()
        elif status == "缺集" or status.startswith("落后") or status == "已最新":
            self._open_episodes(row)

    def _apply_filter(self) -> None:
        q = self.search.text().strip().lower()
        mode = self.filter.currentText()
        out = []
        for row in self.rows:
            title = str(row.get("title") or "")
            if q and q not in title.lower():
                continue
            status, _ = self._status(row)
            if mode == "落后源" and not status.startswith("落后"):
                continue
            if mode == "本地领先" and not status.startswith("本地领先"):
                continue
            if mode == "已最新" and status != "已最新":
                continue
            if mode == "仅本地" and status not in ("仅本地", "无文件"):
                continue
            out.append(row)
        self.view = out
        self._fill_table()

    def _fill_table(self) -> None:
        self.table.setRowCount(0)
        for row in self.view:
            r = self.table.rowCount()
            self.table.insertRow(r)
            title = str(row.get("title") or "")
            local = int(row.get("latest_local") or 0)
            source = int(row.get("latest_source") or 0)
            files = row.get("files") or []
            size = human_size(float(row.get("size") or 0))
            name = str(row.get("name") or "")
            item = QTableWidgetItem(title)
            item.setToolTip(f"{title}\n{name}\n{row.get('folder') or ''}")
            item.setData(Qt.UserRole, row)
            self.table.setItem(r, 0, item)
            self.table.setItem(r, 1, QTableWidgetItem(f"第 {int(row.get('season') or 1)} 季"))
            self.table.setItem(r, 2, QTableWidgetItem(f"第 {local} 集" if local else "—"))
            self.table.setItem(r, 3, QTableWidgetItem(f"第 {source} 集" if source else "—"))
            self.table.setItem(r, 4, QTableWidgetItem(f"{len(files)} 个 · {size}"))
            self.table.setItem(r, 5, QTableWidgetItem(str(row.get("origin") or "")))
            self.table.setItem(r, 6, QTableWidgetItem(str(row.get("time_text") or "")))
            status, color = self._status(row)
            st = QTableWidgetItem(status)
            st.setForeground(QColor(color))
            if status.startswith("本地领先"):
                st.setToolTip("本地集数比片源最新还多；点击状态列播放本地最新一集。")
            elif status == "已最新":
                st.setToolTip("本地 1..N 连续，且源最新不少于本地；点击查看剧集总览。")
            elif status == "缺集" or status.startswith("落后"):
                st.setToolTip("本地集数没有覆盖到源最新；点击状态列查看剧集总览，红色方块是缺集。")
            self.table.setItem(r, 7, st)
        total = sum(float(r.get("size") or 0) for r in self.view)
        self.count.setText(f"{len(self.view)} 部 · {human_size(total)}")

    def _open_folder_for(self, row: dict) -> None:
        path = str(row.get("path") or "")
        if not path:
            self.toast.emit("本地文件不存在，可能已被移动或删除")
            return
        folder = os.path.dirname(path)
        if not os.path.isdir(folder):
            self.toast.emit("所在文件夹不存在，可能已被移动或删除")
            return
        os.startfile(folder)  # noqa: S606

    def _selected_row(self) -> Optional[dict]:
        idx = self.table.selectionModel().selectedRows()
        if not idx:
            return None
        r = idx[0].row()
        return self.view[r] if 0 <= r < len(self.view) else None

    def _play_selected(self) -> None:
        row = self._selected_row()
        if not row:
            return
        path = str(row.get("path") or "")
        if not path or not os.path.isfile(path):
            self.toast.emit("本地文件不存在，可能已被移动或删除")
            return
        self.playFile.emit(path)

    def _latest_download(self, row: dict) -> str:
        files = [f for f in (row.get("files") or [])
                 if f.get("role") == "download" and f.get("path")]
        files.sort(key=lambda f: (int(f.get("episode") or 0), float(f.get("mtime") or 0)),
                   reverse=True)
        return str(files[0]["path"]) if files else ""

    def _play_latest(self) -> None:
        row = self._selected_row()
        if not row:
            return
        path = self._latest_download(row) or str(row.get("path") or "")
        if not path or not os.path.isfile(path):
            self.toast.emit("本地文件不存在，可能已被移动或删除")
            return
        self.playFile.emit(path)

    def _open_folder(self) -> None:
        row = self._selected_row()
        if row:
            self._open_folder_for(row)

    def _delete(self) -> None:
        row = self._selected_row()
        if not row or not row.get("path"):
            return
        if row.get("updater"):
            self.toast.emit("追更管家成片请在追更管家里处理，片库不直接删除")
            return
        path = str(row["path"])
        ans = QMessageBox.question(self, "删除文件", f"确定删除 {os.path.basename(path)} ？")
        if ans != QMessageBox.Yes:
            return
        try:
            os.remove(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "删除失败", str(exc))
        self.reload()

    def _open_updater(self) -> None:
        if not self.updater_dir:
            self.toast.emit("没有找到追更管家目录，可设置环境变量 JUHE_UPDATER_DIR")
            return
        app = os.path.join(self.updater_dir, "app.py")
        if not os.path.isfile(app):
            self.toast.emit("追更管家入口 app.py 不存在")
            return
        import sys
        exe = sys.executable
        if exe.lower().endswith("python.exe"):
            exe = exe[:-10] + "pythonw.exe"
        try:
            import subprocess
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen([exe, app], cwd=self.updater_dir, creationflags=flags)
            self.toast.emit("已打开追更管家")
        except Exception as exc:  # noqa: BLE001
            self.toast.emit(f"打开追更管家失败：{exc}")

    def _menu(self, pos) -> None:
        index = self.table.indexAt(pos)
        if not index.isValid() or not 0 <= index.row() < len(self.view):
            return
        self.table.selectRow(index.row())
        row = self.view[index.row()]
        menu = QMenu(self)
        act_play = menu.addAction("播放" + ("成片" if any(
            f.get("role") == "merged" for f in (row.get("files") or [])) else "最新集"))
        act_episodes = menu.addAction("剧集总览")
        act_latest = menu.addAction("播放本地最新下载集")
        act_detail = menu.addAction("查看片源详情")
        act_passport = menu.addAction("内容护照")
        act_folder = menu.addAction("打开所在文件夹")
        act_link = menu.addAction("复制剧集链接")
        act_updater = menu.addAction("打开追更管家")
        act_out = menu.addAction("打开下载目录")
        menu.addSeparator()
        act_del = menu.addAction("删除本地下载文件")
        act_detail.setEnabled(bool(row.get("source_id") and row.get("source_url")))
        act_link.setEnabled(bool(row.get("source_url")))
        act_latest.setEnabled(bool(self._latest_download(row)))
        act_del.setEnabled(not bool(row.get("updater")))
        act = menu.exec(self.table.viewport().mapToGlobal(pos))
        if act == act_play:
            self._play_selected()
        elif act == act_episodes:
            self._open_episodes(row)
        elif act == act_latest:
            self._play_latest()
        elif act == act_detail:
            self.openDetail.emit(str(row.get("source_id") or ""),
                                 str(row.get("source_url") or ""))
        elif act == act_passport:
            self._open_passport()
        elif act == act_folder:
            self._open_folder()
        elif act == act_link:
            QGuiApplication.clipboard().setText(str(row.get("source_url") or ""))
            self.toast.emit("已复制剧集链接")
        elif act == act_updater:
            self._open_updater()
        elif act == act_out:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.settings.out_dir))
        elif act == act_del:
            self._delete()


class SourcesPage(QWidget):
    toast = Signal(str)
    changed = Signal()

    def __init__(self, settings: Settings, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.sources = []
        self.health = SourceHealthStore()
        self.health_rows: Dict[str, dict] = {}
        self._checking = False
        self._editing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(10)
        root.addWidget(_page_header("片源", "契约 + 体检：先看能力，再看现在能不能用")[0])

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["启用", "名称", "地址", "类型", "分类", "体检", "说明"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        for i, wdt in ((0, 60), (1, 120), (3, 80), (4, 72), (5, 110), (6, 210)):
            self.table.setColumnWidth(i, wdt)
        self.table.itemChanged.connect(self._on_item_changed)
        root.addWidget(self.table, 1)

        form = QFrame()
        form.setObjectName("Panel")
        flay = QVBoxLayout(form)
        flay.setContentsMargins(14, 12, 14, 12)
        flay.setSpacing(8)
        row1 = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText("站点首页地址，例如 https://example.com")
        self.name = QLineEdit()
        self.name.setPlaceholderText("显示名称（留空自动取域名）")
        self.name.setFixedWidth(200)
        self.search_tpl = QLineEdit()
        self.search_tpl.setPlaceholderText("搜索地址模板（可选），用 {q} 代表关键词")
        row1.addWidget(QLabel("地址"))
        row1.addWidget(self.url, 2)
        row1.addWidget(QLabel("名称"))
        row1.addWidget(self.name, 1)
        flay.addLayout(row1)
        row2 = QHBoxLayout()
        self.btn_test = ghost("测试解析")
        self.btn_test.clicked.connect(self._test)
        self.btn_add = primary("添加片源")
        self.btn_add.clicked.connect(self._add)
        self.category = QComboBox()
        for key in CATEGORY_ORDER:
            self.category.addItem(CATEGORY_LABELS[key], key)
        row2.addWidget(QLabel("分类"))
        row2.addWidget(self.category)
        row2.addWidget(QLabel("搜索"))
        row2.addWidget(self.search_tpl, 1)
        row2.addWidget(self.btn_test)
        row2.addWidget(self.btn_add)
        flay.addLayout(row2)

        row3 = QHBoxLayout()
        self.btn_edit = ghost("编辑选中")
        self.btn_edit.clicked.connect(self._start_edit)
        self.btn_delete = ghost("删除选中")
        self.btn_delete.clicked.connect(self._delete)
        self.btn_copy_link = link_action()
        self.btn_copy_link.setToolTip("复制选中片源的站点链接")
        self.btn_copy_link.clicked.connect(self._copy_selected_link)
        self.btn_check = ghost("体检片源")
        self.btn_check.clicked.connect(self._check_health)
        self.btn_refresh = ghost("重新抓取数据")
        self.btn_refresh.clicked.connect(self._refresh)
        row3.addWidget(self.btn_edit)
        row3.addWidget(self.btn_delete)
        row3.addWidget(self.btn_copy_link)
        row3.addWidget(self.btn_check)
        row3.addWidget(self.btn_refresh)
        row3.addStretch(1)
        flay.addLayout(row3)
        root.addWidget(form)
        self.reload()
        QTimer.singleShot(600, self._check_health)

    def reload(self) -> None:
        self.sources = self.settings.load_sources()
        self.health_rows = self.health.load()
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for s in self.sources:
            row = self.table.rowCount()
            self.table.insertRow(row)
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if s.enabled else Qt.Unchecked)
            self.table.setItem(row, 0, chk)
            self.table.setItem(row, 1, QTableWidgetItem(s.name))
            url_item = QTableWidgetItem(s.base)
            url_item.setData(Qt.UserRole, s.base)
            url_item.setToolTip(s.base)
            self.table.setItem(row, 2, url_item)
            self.table.setItem(row, 3, QTableWidgetItem(s.kind))
            cat_item = QTableWidgetItem(category_label(s.category))
            cat_item.setToolTip(f"内部分类：{s.category}")
            self.table.setItem(row, 4, cat_item)
            info = self.health_rows.get(s.id) or {}
            hitem = QTableWidgetItem(health_text(info))
            hitem.setToolTip(health_tip(info))
            if info.get("ok"):
                color = C["accent_hi"]
            elif info.get("partial"):
                color = C["warn"]
            else:
                color = C["err"] if info else C["text_mute"]
            hitem.setForeground(QColor(color))
            self.table.setItem(row, 5, hitem)
            self.table.setItem(row, 6, QTableWidgetItem(
                self.settings.source_note(s.id) or ("内置" if s.id in ("youzi", "yeguo") else "")))
        self.table.blockSignals(False)
        self.btn_add.setEnabled(True)
        self.btn_add.setText("保存修改" if self._editing else "添加片源")

    def _selected_index(self) -> Optional[int]:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        row = rows[0].row()
        return row if 0 <= row < len(self.sources) else None

    def _reset_form(self) -> None:
        self._editing = False
        self.url.clear()
        self.name.clear()
        self.search_tpl.clear()
        self.category.setCurrentIndex(0)
        self.btn_add.setText("添加片源")

    def _start_edit(self) -> None:
        idx = self._selected_index()
        if idx is None:
            self.toast.emit("先在列表里选中一个片源")
            return
        s = self.sources[idx]
        self.url.setText(s.base)
        self.name.setText(s.name)
        self.search_tpl.setText(s.search_url or "")
        pos = self.category.findData(normalize_category(s.category))
        self.category.setCurrentIndex(pos if pos >= 0 else 0)
        self._editing = True
        self.btn_add.setText("保存修改")
        self.url.setFocus()

    def _copy_selected_link(self) -> None:
        idx = self._selected_index()
        if idx is None:
            self.toast.emit("先在列表里选中一个片源")
            return
        QGuiApplication.clipboard().setText(self.sources[idx].base)
        self.toast.emit("片源链接已复制")

    def _add(self) -> None:
        url = self.url.text().strip()
        if not url.startswith("http"):
            self.toast.emit("请填写完整的 http(s) 地址")
            return
        if self._editing:
            idx = self._selected_index()
            if idx is None or idx >= len(self.sources):
                self._editing = False
                self.toast.emit("编辑的片源已不存在，请重新选择")
                self._reset_form()
                return
            s = self.sources[idx]
            host = urlsplit(url).netloc
            s.base = url.rstrip("/")
            s.name = self.name.text().strip() or host.split(".")[0]
            from ..sites import kind_for_url

            s.kind = kind_for_url(url)
            s.search_url = self.search_tpl.text().strip()
            s.category = normalize_category(self.category.currentData())
            self.settings.save_sources(self.sources)
            self.reload()
            self._reset_form()
            self.changed.emit()
            self.toast.emit(f"已保存 {s.name}，开始全链路体检")
            QTimer.singleShot(300, self._check_health)
            return
        s = self._make_source(url)
        existing = {x.id for x in self.sources}
        if s.id in existing:
            n = 2
            while f"{s.id}-{n}" in existing:
                n += 1
            s.id = f"{s.id}-{n}"
        self.sources.append(s)
        self.settings.save_sources(self.sources)
        self.reload()
        self._reset_form()
        self.changed.emit()
        self.toast.emit(f"已添加 {s.name}，开始全链路体检")
        QTimer.singleShot(300, self._check_health)

    def _delete(self) -> None:
        idx = self._selected_index()
        if idx is None:
            self.toast.emit("先在列表里选中一个片源")
            return
        s = self.sources[idx]
        if QMessageBox.question(self, "删除片源", f"确定删除片源「{s.name}」？") != QMessageBox.Yes:
            return
        del self.sources[idx]
        self.settings.save_sources(self.sources)
        self.reload()
        self._reset_form()
        self.changed.emit()
        self.toast.emit(f"已删除 {s.name}")

    def _check_health(self) -> None:
        if self._checking:
            return
        sources = self.settings.load_sources()
        if not sources:
            self.toast.emit("还没有片源可体检")
            return
        self._checking = True
        self.btn_check.setEnabled(False)
        self.btn_check.setText("体检中…")

        def done(rows: object) -> None:
            self._checking = False
            self.btn_check.setEnabled(True)
            self.btn_check.setText("体检片源")
            data = rows if isinstance(rows, dict) else {}
            self.health.merge(data)
            self.reload()
            ok = sum(1 for r in data.values()
                     if isinstance(r, dict) and r.get("ok") and r.get("stage") != "skipped")
            partial = sum(1 for r in data.values()
                          if isinstance(r, dict) and r.get("partial"))
            skipped = sum(1 for r in data.values()
                          if isinstance(r, dict) and r.get("stage") == "skipped")
            tail = f"，{partial} 个部分不可用" if partial else ""
            tail += f"，{skipped} 个跳过" if skipped else ""
            self.toast.emit(f"体检完成：{ok} 个正常{tail}")

        def bad(msg: str) -> None:
            self._checking = False
            self.btn_check.setEnabled(True)
            self.btn_check.setText("体检片源")
            self.toast.emit(f"体检失败：{msg}")

        run_async(lambda: probe_sources(sources, deep=True), done, bad)

    def _refresh(self) -> None:
        # 清空发现页内存缓存并重新抓取当前所有片源；封面缓存由发现页重抓时覆盖。
        self.changed.emit()
        self.toast.emit("正在重新抓取片源数据…")

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 0 or item.row() >= len(self.sources):
            return
        self.sources[item.row()].enabled = item.checkState() == Qt.Checked
        self.settings.save_sources(self.sources)
        self.changed.emit()
        self.toast.emit("已更新启用状态")

    def _make_source(self, url: str):
        from urllib.parse import urlsplit

        from ..domain import Source
        from ..sites import kind_for_url

        host = urlsplit(url).netloc
        name = self.name.text().strip() or host.split(".")[0]
        kind = kind_for_url(url)
        sid = host.replace(".", "-")[:32]
        tpl = self.search_tpl.text().strip()
        return Source(id=sid, name=name, base=url.rstrip("/"), kind=kind,
                      search_url=tpl, enabled=True,
                      category=normalize_category(self.category.currentData()))

    def _test(self) -> None:
        url = self.url.text().strip()
        if not url.startswith("http"):
            self.toast.emit("先填地址再测试")
            return
        from urllib.parse import urlsplit

        from ..domain import Source
        from ..sites import kind_for_url

        host = urlsplit(url).netloc
        src = Source(
            id="probe-" + host.replace(".", "-")[:24],
            name=self.name.text().strip() or host.split(".")[0],
            base=url.rstrip("/"), kind=kind_for_url(url),
            search_url=self.search_tpl.text().strip(), enabled=True,
        )
        self.btn_test.setEnabled(False)
        self.btn_test.setText("测试中…")
        self.toast.emit("正在跑目录 / 封面 / 搜索 / 详情 / 播放 / 下载六项…")

        def work():
            return probe_source(src, deep=True)

        def ok(res: object) -> None:
            self.btn_test.setEnabled(True)
            self.btn_test.setText("测试解析")
            row = res if isinstance(res, dict) else {}
            dlg = QMessageBox(self)
            dlg.setWindowTitle("接入检查")
            dlg.setIcon(QMessageBox.Information if row.get("ok") else QMessageBox.Warning)
            dlg.setText(health_text(row))
            dlg.setInformativeText(
                "通过后就可以添加；之后搜索/详情/播放/下载都走这条链路。")
            dlg.setDetailedText(health_tip(row))
            dlg.exec()

        def bad(msg: str) -> None:
            self.btn_test.setEnabled(True)
            self.btn_test.setText("测试解析")
            self.toast.emit(f"探测失败：{msg}")

        run_async(work, ok, bad)


class SettingsPage(QWidget):
    toast = Signal(str)
    saved = Signal()

    QUALITY = ["自动（最高）", "1080p", "720p", "480p"]

    def __init__(self, settings: Settings, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(12)
        root.addWidget(_page_header("设置", "下载与解析参数")[0])

        panel = QFrame()
        panel.setObjectName("Panel")
        grid = QGridLayout(panel)
        grid.setContentsMargins(18, 16, 18, 16)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(12)

        grid.addWidget(QLabel("下载目录"), 0, 0)
        self.out = QLineEdit(self.settings.out_dir)
        self.btn_pick = ghost("选择…")
        self.btn_pick.clicked.connect(self._pick)
        roww = QHBoxLayout()
        roww.addWidget(self.out, 1)
        roww.addWidget(self.btn_pick)
        grid.addLayout(roww, 0, 1, 1, 2)

        grid.addWidget(QLabel("清晰度偏好"), 1, 0)
        self.quality = QComboBox()
        self.quality.addItems(self.QUALITY)
        if self.settings.quality in self.QUALITY:
            self.quality.setCurrentText(self.settings.quality)
        grid.addWidget(self.quality, 1, 1)

        grid.addWidget(QLabel("单任务分片并发（1–16）"), 2, 0)
        self.jobs = QSpinBox()
        self.jobs.setRange(1, 16)
        self.jobs.setValue(self.settings.jobs)
        grid.addWidget(self.jobs, 2, 1)

        grid.addWidget(QLabel("同时下载任务数（1–6）"), 3, 0)
        self.tasks = QSpinBox()
        self.tasks.setRange(1, 6)
        self.tasks.setValue(self.settings.max_tasks)
        grid.addWidget(self.tasks, 3, 1)

        grid.setColumnStretch(1, 1)
        root.addWidget(panel)

        acts = QHBoxLayout()
        self.btn_save = primary("保存设置")
        self.btn_save.clicked.connect(self._save)
        self.btn_diag = ghost("导出诊断")
        self.btn_diag.clicked.connect(self._diagnose)
        self.btn_data = ghost("打开数据目录")
        self.btn_data.clicked.connect(self._open_data)
        acts.addWidget(self.btn_save)
        acts.addWidget(self.btn_diag)
        acts.addWidget(self.btn_data)
        acts.addStretch(1)
        root.addLayout(acts)

        about = QLabel(
            f"{version_text()} · 原生桌面客户端\n"
            "界面与播放器全部自绘（PySide6 + QtMultimedia），不含任何网页容器；\n"
            "片源解析走站点自身接口与直链，不绕过付费墙与 DRM。"
        )
        about.setWordWrap(True)
        about.setStyleSheet(f"color:{C['text_mute']}; font-size:12px; line-height:170%;")
        root.addWidget(about)
        root.addStretch(1)

    def _pick(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择下载目录", self.settings.out_dir)
        if d:
            self.out.setText(d)

    def _save(self) -> None:
        self.settings.update(
            out=self.out.text().strip() or self.settings.out_dir,
            quality=self.quality.currentText(),
            jobs=int(self.jobs.value()),
            max_tasks=int(self.tasks.value()),
        )
        self.toast.emit("设置已保存")
        self.saved.emit()

    def _diagnose(self) -> None:
        try:
            path = diag.write_report(self.settings)
        except Exception as exc:  # noqa: BLE001
            self.toast.emit(f"诊断导出失败：{exc}")
            return
        self.toast.emit(f"诊断已导出：{path}")

    def _open_data(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(DATA_DIR))
