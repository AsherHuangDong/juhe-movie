"""播放器返回路由回归：从片库起的播放必须回片库，不被上一次详情页劫持。"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import unittest

from juhe.ui.main import player_back_target


class BackRoutingTest(unittest.TestCase):
    def test_library_always_returns_library_even_with_stale_detail(self) -> None:
        self.assertEqual(player_back_target("library", True), "library")
        self.assertEqual(player_back_target("library", False), "library")

    def test_detail_returns_detail_only_when_detail_exists(self) -> None:
        self.assertEqual(player_back_target("detail", True), "detail")
        self.assertEqual(player_back_target("detail", False), "discover")

    def test_discover_returns_discover(self) -> None:
        self.assertEqual(player_back_target("discover", True), "discover")


if __name__ == "__main__":
    unittest.main()
