"""详情页预告入口的离屏回归：正片仍以播放为主，预告只是二级入口。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton

from juhe.domain import CatalogItem, Episode, PreviewAsset, Season, TitleDetail
from juhe.history import HistoryStore
from juhe.ui.pages import DetailPage


class _Catalog:
    def cover_bytes(self, source_id: str, url: str) -> bytes:
        return b""

    def resolve(self, *args, **kwargs):
        raise RuntimeError("no network in UI test")

    def search_all(self, *args, **kwargs):
        return []


class PreviewDetailUITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.db = os.path.join(tempfile.mkdtemp(prefix="juhe-preview-ui-"), "history.db")
        self.page = DetailPage(_Catalog(), HistoryStore(self.db))
        self.page.resize(1100, 760)
        self.page.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.page.deleteLater()
        self.page.history.close()

    def _feature(self, with_preview: bool = True) -> TitleDetail:
        detail = TitleDetail(
            title="SNOS-377 正片", cover="https://m.test/cover-t.jpg", desc="简介", meta="单集 · 2:41:02",
            source_id="missav", source_name="正片源", kind="missav",
            url="https://m.test/snos-377", seasons=[Season("正片", [Episode(1, "第1集", "https://m.test/1")])],
        )
        if with_preview:
            detail.previews = [PreviewAsset(
                title="SNOS-377 预告", url="https://j.test/snos00377",
                source_id="javtrailers-com", source_name="预告源", duration_ms=119_796,
                cover="https://j.test/snos00377ps.w360.webp",
                product_code="SNOS-377")]
        return detail

    def _buttons(self) -> list[QPushButton]:
        return list(self.page.findChildren(QPushButton))

    def test_detail_loading_is_centered_in_content_area(self) -> None:
        with patch("juhe.ui.pages.run_async",
                   side_effect=lambda work, ok, bad: None):
            self.page.open("missav", "https://m.test/snos-377")
        self.app.processEvents()
        self.assertIs(self.page.stack.currentWidget(), self.page.loading)
        self.assertTrue(self.page.loading.alignment() & Qt.AlignCenter)
        self.assertEqual(self.page.stack.size(), self.page.loading.size())
        self.assertEqual("正在汇总片源与画质…", self.page.loading.text())

    def test_feature_keeps_play_primary_and_preview_is_secondary(self) -> None:
        detail = self._feature()
        self.page.show_detail(detail, "missav", previews=detail.previews)
        self.page._render(detail, aggregate=False)
        self.assertIs(self.page.stack.currentWidget(), self.page.scroll)
        self.assertEqual("▶  播放", self.page.btn_play.text())
        preview_buttons = [b for b in self._buttons() if "预告" in b.text()]
        self.assertTrue(preview_buttons, [b.text() for b in self._buttons()])
        self.assertIn("01:59", preview_buttons[0].text())
        # 预告入口与播放同排、紧跟在播放之后，不再单独占一行。
        self.assertEqual(0, self.page.acts_layout.indexOf(self.page.btn_play))
        self.assertEqual(1, self.page.acts_layout.indexOf(self.page.btn_preview))
        # 详情海报优先用预告竖版封面，正片横图只做兜底。
        self.assertEqual("https://j.test/snos00377ps.w360.webp", self.page._poster_url)
        self.assertEqual("javtrailers-com", self.page._poster_source_id)

    def test_long_unbroken_title_does_not_expand_page(self) -> None:
        asset = PreviewAsset(title="SIVR-490 预告", url="https://j.test/sivr00490",
                             source_id="javtrailers-com", source_name="预告源",
                             duration_ms=121_588, product_code="SIVR-490")
        detail = TitleDetail(
            title="SIVR-490 " + "あ" * 180, cover="", desc="简介",
            source_id="javtrailers-com", source_name="预告源", kind="javtrailers",
            url="https://j.test/sivr00490", page_url="https://j.test/sivr00490",
            seasons=[], asset_role="preview", product_code="SIVR-490",
            previews=[asset], preview_only=True,
        )
        self.page.show_detail(detail, "javtrailers-com", previews=[asset])
        self.app.processEvents()
        self.assertEqual(1100, self.page.width())
        self.assertEqual(0, self.page.scroll.horizontalScrollBar().maximum())
        self.assertTrue(self.page.crumb.toolTip().startswith("SIVR-490"))

    def test_preview_only_detail_has_no_download_and_marks_no_feature(self) -> None:
        asset = PreviewAsset(title="SIVR-490 预告", url="https://j.test/sivr00490",
                             source_id="javtrailers-com", source_name="预告源",
                             duration_ms=5_160_000, product_code="SIVR-490")
        detail = TitleDetail(
            title="SIVR-490 预告", cover="", desc="简介", meta="预告 · 正片 1:26:00",
            source_id="javtrailers-com", source_name="预告源", kind="javtrailers",
            url="https://j.test/sivr00490", page_url="https://j.test/sivr00490",
            seasons=[], asset_role="preview", product_code="SIVR-490",
            previews=[asset], preview_only=True,
        )
        self.page.show_detail(detail, "javtrailers-com", previews=[asset])
        self.page._render(detail, aggregate=False)
        self.assertTrue(self.page.btn_play.text().startswith("▶  播放预告"))
        self.assertTrue(self.page.btn_dl.isHidden())
        labels = [x.text() for x in self.page.findChildren(type(self.page.sel_label))]
        self.assertIn("暂无正片", labels)
        self.assertTrue(any("当前片源只有预告" in x for x in labels))

    def test_preview_only_without_public_preview_shows_notice_not_error(self) -> None:
        detail = TitleDetail(
            title="GOJI-124 暂无公开预告", cover="", desc="简介",
            meta="预告 · 正片 3:58:00 · 暂无公开预告",
            source_id="javtrailers-com", source_name="预告源", kind="javtrailers",
            url="https://j.test/goji00124", page_url="https://j.test/goji00124",
            seasons=[], asset_role="preview", product_code="GOJI-124",
            previews=[], preview_only=True, note="该作品没有公开 free preview",
        )
        self.page.show_detail(detail, "javtrailers-com", previews=[])
        self.page._render(detail, aggregate=False)
        self.assertEqual("暂无公开预告", self.page.btn_play.text())
        self.assertFalse(self.page.btn_play.isEnabled())
        labels = [x.text() for x in self.page.findChildren(type(self.page.sel_label))]
        self.assertTrue(any("没有公开预告" in x for x in labels), labels)
        self.assertFalse(any("加载失败" in x for x in labels), labels)


    def test_translated_detail_shows_chinese_title_desc_and_tags(self) -> None:
        detail = TitleDetail(
            title="English title", title_zh="中文标题",
            desc="English description", desc_zh="中文简介",
            tags=["English tag"], tags_zh=["中文标签"],
            source_id="javtrailers-com", source_name="预告源", kind="javtrailers",
            url="https://j.test/english", page_url="https://j.test/english",
            seasons=[], asset_role="preview", product_code="TEST-001",
            preview_only=True, previews=[])
        self.page.show_detail(detail, "javtrailers-com", previews=[])
        self.page._render(detail, aggregate=False)
        self.assertEqual("中文标题", self.page.crumb.text())
        self.assertIn("原文：English title", self.page.crumb.toolTip())
        labels = [x.text() for x in self.page.findChildren(type(self.page.sel_label))]
        self.assertIn("中文标题", labels)
        self.assertIn("中文简介", labels)
        self.assertTrue(any("中文标签" in x for x in labels), labels)


if __name__ == "__main__":
    unittest.main()
