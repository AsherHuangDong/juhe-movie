"""片源 JSON 外部编辑后的热加载回归。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import sys
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import juhe.config as config  # noqa: E402
from juhe.catalog import CatalogService  # noqa: E402


def _row(base: str) -> dict:
    return {
        "id": "alpha", "name": "Alpha", "base": base, "kind": "generic",
        "search_url": "", "enabled": True, "category": "drama",
    }


class SourceConfigHotReloadTest(unittest.TestCase):
    def test_external_edit_reloads_before_next_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "jy_sources.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump([_row("https://alpha.example")], fh)
            with mock.patch.object(config, "SOURCES_FILE", path):
                service = CatalogService(config.Settings())
                before = [s for s in service.sources() if s.id == "alpha"]
                self.assertEqual(before[0].base, "https://alpha.example")

                # 模拟用户在编辑器里替换片源地址；不重启、不手动刷新。
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump([_row("https://alpha2.example")], fh)
                self.assertTrue(service.refresh_if_changed())
                after = [s for s in service.sources() if s.id == "alpha"]
                self.assertEqual(after[0].base, "https://alpha2.example")

                # 编辑到一半的坏 JSON 不能把片源表替换成默认源。
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write('{"broken":')
                self.assertFalse(service.refresh_if_changed())
                still = [s for s in service.sources() if s.id == "alpha"]
                self.assertEqual(still[0].base, "https://alpha2.example")

                # 写完整后下一次读取恢复热加载。
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump([_row("https://alpha3.example")], fh)
                self.assertTrue(service.refresh_if_changed())
                final = [s for s in service.sources() if s.id == "alpha"]
                self.assertEqual(final[0].base, "https://alpha3.example")


if __name__ == "__main__":
    unittest.main()
