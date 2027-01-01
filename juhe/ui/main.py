"""主窗口：左侧导航 + 栈式页面 + 全局信号编排。"""

from __future__ import annotations

import os
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow,
                               QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from ..catalog import CatalogService
from ..config import APP_DIR, Settings
from ..domain import PlaySpec
from ..downloads import DownloadManager
from ..history import HistoryStore
from ..net import UA
from ..version import VERSION
from .pages import DetailPage, DiscoverPage, DownloadsPage, LibraryPage, SettingsPage, SourcesPage
from .player import PlayerPage
from .async_task import run_async
from .theme import C, QSS

ICON = os.path.join(APP_DIR, "juhe.ico")
ICON_PNG = os.path.join(APP_DIR, "juhe_icon.png")


class Sidebar(QFrame):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(188)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 18, 14, 16)
        lay.setSpacing(6)

        brand = QHBoxLayout()
        brand.setSpacing(10)
        logo = QLabel()
        logo.setFixedSize(34, 34)
        if os.path.exists(ICON_PNG):
            pm = QPixmap(ICON_PNG).scaled(34, 34, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            logo.setPixmap(pm)
        brand.addWidget(logo)
        names = QVBoxLayout()
        names.setSpacing(0)
        t = QLabel("聚合影库")
        t.setObjectName("Brand")
        s = QLabel(f"原生客户端 {VERSION}")
        s.setObjectName("BrandSub")
        names.addWidget(t)
        names.addWidget(s)
        brand.addLayout(names)
        brand.addStretch(1)
        lay.addLayout(brand)
        lay.addSpacing(16)

        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for key, label in (("discover", "发现"), ("downloads", "下载"),
                           ("library", "片库"), ("sources", "片源"), ("settings", "设置")):
            b = QPushButton(label)
            b.setObjectName("NavBtn")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(38)
            self.group.addButton(b)
            self.buttons[key] = b
            lay.addWidget(b)
        lay.addStretch(1)
        tip = QLabel("片源解析走站点公开接口\n播放由本机播放器完成")
        tip.setObjectName("Mute")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        self.buttons["discover"].setChecked(True)


def player_back_target(origin: str, has_detail: bool) -> str:
    """播放器返回哪个页面：从片库播的必须回片库，不能落回上一次的在线详情。"""
    if origin == "library":
        return "library"
    if origin == "detail" and has_detail:
        return "detail"
    return "discover"


class MainWindow(QMainWindow):
    def __init__(self, settings: Optional[Settings] = None) -> None:
        super().__init__()
        self.settings = settings or Settings()
        self.history = HistoryStore()
        self.catalog = CatalogService(self.settings, content=self.history.content)
        self.manager = DownloadManager(self.settings, self.catalog, self)

        self.setWindowTitle("聚合影库")
        if os.path.exists(ICON):
            self.setWindowIcon(QIcon(ICON))
        self.resize(1300, 840)
        self.setMinimumSize(1080, 700)
        self.setStyleSheet(QSS)

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.sidebar = Sidebar()
        root.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.discover = DiscoverPage(self.catalog, self.history)
        self.detail = DetailPage(self.catalog, self.history)
        self.player = PlayerPage(self.catalog, self.history)
        self.downloads = DownloadsPage(self.manager)
        self.library = LibraryPage(self.settings, history=self.history)
        self.sources = SourcesPage(self.settings)
        self.settings_page = SettingsPage(self.settings)
        for page in (self.discover, self.detail, self.player, self.downloads,
                     self.library, self.sources, self.settings_page):
            self.stack.addWidget(page)

        # 导航
        self.sidebar.buttons["discover"].clicked.connect(lambda: self._go(self.discover, "discover"))
        self.sidebar.buttons["downloads"].clicked.connect(lambda: self._go(self.downloads, "downloads"))
        self.sidebar.buttons["library"].clicked.connect(lambda: self._go(self.library, "library"))
        self.sidebar.buttons["sources"].clicked.connect(lambda: self._go(self.sources, "sources"))
        self.sidebar.buttons["settings"].clicked.connect(lambda: self._go(self.settings_page, "settings"))

        # 发现 → 详情
        self.discover.openItem.connect(self._open_detail)
        self.discover.openWork.connect(self._open_work)
        self.discover.playLink.connect(self._play_link)
        self.discover.resumeItem.connect(self._resume_from_history)
        self.detail.backRequested.connect(lambda: self._go(self.discover, "discover"))
        self.detail.playSeries.connect(self._play_series)
        self.detail.playPreview.connect(self._play_preview)
        self.detail.downloadEpisodes.connect(self._add_episodes)
        self.detail.toast.connect(self._toast)
        self.player.backRequested.connect(self._back_from_player)
        self.player.downloadRequested.connect(self._add_single)
        self.player.toast.connect(self._toast)
        self.player.fullscreenRequested.connect(self._set_player_fullscreen)
        self.library.playFile.connect(self._play_file)
        self.library.openDetail.connect(self._open_detail)
        self.library.toast.connect(self._toast)
        self.sources.toast.connect(self._toast)
        self.sources.changed.connect(self._sources_changed)
        self.settings_page.toast.connect(self._toast)
        self.settings_page.saved.connect(self._settings_saved)
        self.downloads.toast.connect(self._toast)
        self.manager.jobFinished.connect(self._on_job_finished)
        self.manager.jobsChanged.connect(lambda _jobs: None)

        self.statusBar().setStyleSheet(
            f"background:{C['bg_soft']}; color:{C['text_dim']}; border-top:1px solid {C['line']};")
        self.statusBar().showMessage("就绪")

        self._current_route = "discover"
        self._player_origin = "discover"
        self._last_detail: Optional[tuple] = None
        QTimer.singleShot(0, lambda: self.discover.reload(1))
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(15000)
        self._refresh_timer.timeout.connect(self.library.reload)
        self._refresh_timer.start()

    # ------------------------------------------------------------- 路由
    def _go(self, page: QWidget, key: str) -> None:
        if key != "player" and self.player.is_fullscreen():
            self._set_player_fullscreen(False)
        if key in self.sidebar.buttons:
            self.sidebar.buttons[key].setChecked(True)
        if self._current_route == "player" and key != "player":
            self.player.stop()
        self._current_route = key
        self.stack.setCurrentWidget(page)
        if key == "discover":
            self.discover.reload_history()
        elif key == "library":
            self.library.reload()

    def _open_detail(self, source_id: str, url: str) -> None:
        self._last_detail = (source_id, url)
        self.detail.open(source_id, url)
        self._go(self.detail, "detail")
        self.sidebar.group.setExclusive(False)
        for b in self.sidebar.buttons.values():
            b.setChecked(False)
        self.sidebar.group.setExclusive(True)

    def _open_work(self, item: object) -> None:
        """发现页作品卡：把已聚合的源一起带到详情页，进去即可选源。"""
        source_id = str(getattr(item, "source_id", "") or "")
        url = str(getattr(item, "url", "") or "")
        if not url:
            return
        self._last_detail = (source_id, url)
        self.detail.open(source_id, url, variants=list(getattr(item, "variants", []) or []),
                         previews=list(getattr(item, "previews", []) or []))
        self._go(self.detail, "detail")
        self.sidebar.group.setExclusive(False)
        for b in self.sidebar.buttons.values():
            b.setChecked(False)
        self.sidebar.group.setExclusive(True)

    def _resume_from_history(self, source_id: str, detail_url: str,
                             episode_index: int, position_ms: int) -> None:
        if not detail_url:
            self._toast("这条记录缺少详情页地址，请从详情页继续")
            return

        def work():
            return self.catalog.detail(source_id, detail_url)

        def ok(detail: object) -> None:
            d = detail  # type: ignore[assignment]
            episodes = getattr(d, "all_episodes", []) or []
            if not episodes:
                self._toast("没有拿到可播放的剧集")
                return
            idx = max(0, min(int(episode_index), len(episodes) - 1))
            self.detail.show_detail(d, source_id, detail_url)  # type: ignore[arg-type]
            self.player.play_series(d, source_id, idx,  # type: ignore[arg-type]
                                    resume_ms=max(0, int(position_ms)) or None)
            self._player_origin = "discover"
            self._go(self.player, "player")

        def bad(msg: str) -> None:
            self._toast(f"继续观看加载失败：{msg}")

        run_async(work, ok, bad)

    def _play_series(self, detail: object, source_id: str, index: int,
                     variants: object = None) -> None:
        self.player.play_series(detail, source_id, index,  # type: ignore[arg-type]
                                variants=list(variants or []))
        self._player_origin = "detail"
        self._go(self.player, "player")

    def _play_preview(self, detail: object, source_id: str, asset: object) -> None:
        self.player.play_preview(detail, source_id, asset)  # type: ignore[arg-type]
        self._player_origin = "detail"
        self._go(self.player, "player")

    def _set_player_fullscreen(self, on: bool) -> None:
        """真全屏：隐藏侧栏/状态栏/选集栏，视频铺满整屏；退出时恢复窗口。"""
        if bool(on) == self.player.is_fullscreen():
            self.player.apply_fullscreen(bool(on))
            return
        if on:
            self._fs_state = (self.sidebar.isVisible(), self.statusBar().isVisible())
            self.sidebar.hide()
            self.statusBar().hide()
            self.showFullScreen()
        else:
            self.showNormal()
            state = getattr(self, "_fs_state", (True, True))
            self.sidebar.setVisible(state[0])
            self.statusBar().setVisible(state[1])
        self.player.apply_fullscreen(bool(on))

    def _back_from_player(self) -> None:
        if self.player.is_fullscreen():
            self._set_player_fullscreen(False)
            return
        origin = self._player_origin
        self.player.stop()
        target = player_back_target(origin, bool(self.detail.detail))
        if target == "library":
            self._go(self.library, "library")  # _go 内会刷新片库
            return
        self.discover.reload_history()
        if target == "detail":
            self.detail.refresh()
            self._go(self.detail, "detail")
        else:
            self._go(self.discover, "discover")

    def _play_file(self, path: str) -> None:
        spec = PlaySpec(kind="direct", url=path, title=os.path.basename(path))
        self.player.play_direct(spec, os.path.basename(path))
        self._player_origin = "library"
        self._go(self.player, "player")

    def _play_link(self, url: str) -> None:
        spec = PlaySpec(kind="hls" if ".m3u8" in url or ".m3u" in url else "direct",
                        url=url, headers={"User-Agent": UA})
        self.player.play_direct(spec, url.rsplit("/", 1)[-1] or "在线视频")
        self._player_origin = "discover"
        self._go(self.player, "player")

    # ------------------------------------------------------------- 下载
    def _add_single(self, spec: object, title: str) -> None:
        if isinstance(spec, PlaySpec):
            self.manager.add(spec, title)
            self.manager.start()
            if self._current_route != "downloads":
                self.statusBar().showMessage(f"已加入下载：{title}", 4000)

    def _add_episodes(self, source_id: str, episodes: object, series_title: str) -> None:
        eps = list(episodes)  # type: ignore[arg-type]
        for ep in eps:
            self.manager.add_episode(source_id, ep, series_title)
        self.manager.start()
        if eps and self._current_route != "downloads":
            self.statusBar().showMessage(f"已加入 {len(eps)} 个下载任务", 5000)

    def _add_batch(self, specs: object) -> None:
        n = 0
        for spec, title in list(specs):  # type: ignore[misc]
            self.manager.add(spec, title)
            n += 1
        self.manager.start()
        self.statusBar().showMessage(f"已加入 {n} 个下载任务", 5000)

    def _on_job_finished(self, jid: int, dest: str, state: str) -> None:
        if state == "done":
            self.statusBar().showMessage(f"下载完成：{os.path.basename(dest)}", 6000)
        elif state == "fail":
            self.statusBar().showMessage("有任务下载失败，可在下载页重试", 6000)

    # ------------------------------------------------------------- 其它
    def _sources_changed(self) -> None:
        self.catalog.refresh()
        self.detail.invalidate_same_cache()
        self.discover.invalidate_cache()
        self.discover.reload(1)

    def _settings_saved(self) -> None:
        self.catalog.refresh()
        self.library.reload()

    def _toast(self, msg: str) -> None:
        self.statusBar().showMessage(msg, 5000)

    def closeEvent(self, ev) -> None:  # noqa: N802
        if self.player.is_fullscreen():
            self._set_player_fullscreen(False)
        self.player.stop()
        self.manager.shutdown(3.0)
        super().closeEvent(ev)
