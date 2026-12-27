"""诊断快照的离线回归。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe import diagnostics  # noqa: E402
from juhe.config import Settings  # noqa: E402


class DiagnosticsTest(unittest.TestCase):
    def test_collect_has_no_secret_fields(self) -> None:
        data = diagnostics.collect(Settings())
        text = json.dumps(data, ensure_ascii=False)
        self.assertIn("content", data)
        self.assertIn("history", data)
        self.assertNotIn("cookie", text.lower())
        self.assertNotIn("token", text.lower())

    def test_write_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "diag.json")
            out = diagnostics.write_report(Settings(), path)
            self.assertEqual(out, path)
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.assertIn("generated_at", data)
            self.assertIn("disk", data)


if __name__ == "__main__":
    unittest.main()
