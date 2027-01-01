"""通用站错误出口：403/解析失败不能被包装成 0 部作品。"""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.domain import Source
from juhe.sites.modules.generic import GenericAdapter


class GenericErrorSurfaceTest(unittest.TestCase):
    def _adapter(self) -> GenericAdapter:
        return GenericAdapter(Source("bad", "坏源", "https://bad.test", "generic"))

    def test_http_error_raises_instead_of_empty_success(self) -> None:
        raw = {"id": "bad", "name": "坏源", "items": [], "pages": 1, "page": 1,
               "note": "", "error": "HTTP 403 Client Error: Forbidden"}
        with patch("juhe_discover.one_source", return_value=raw):
            with self.assertRaises(RuntimeError) as ctx:
                self._adapter().discover("updated", 1)
        self.assertIn("403", str(ctx.exception))

    def test_normal_empty_page_is_not_an_error(self) -> None:
        raw = {"id": "bad", "name": "坏源", "items": [], "pages": 1, "page": 1,
               "note": "首页没有条目", "error": None}
        with patch("juhe_discover.one_source", return_value=raw):
            page = self._adapter().discover("updated", 1)
        self.assertEqual(page.page, 1)
        self.assertEqual(page.sections[0].items, [])
        self.assertEqual(page.note, "首页没有条目")


if __name__ == "__main__":
    unittest.main()
