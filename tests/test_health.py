"""片源契约与体检的离线回归。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.domain import Source  # noqa: E402
from juhe.health import SourceHealthStore, health_text, probe_source  # noqa: E402


class HealthTest(unittest.TestCase):
    def test_direct_contract_and_skip(self) -> None:
        row = probe_source(Source("d1", "直链", "", kind="direct"))
        self.assertTrue(row["ok"])
        self.assertEqual(row["stage"], "skipped")
        self.assertIn("不提供发现目录", row["error"])
        self.assertFalse(row["contract"]["search"])

    def test_store_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SourceHealthStore(os.path.join(tmp, "health.json"))
            store.merge({"a": {"ok": True, "latency_ms": 12}})
            self.assertTrue(store.get("a")["ok"])
            self.assertEqual(health_text(store.get("a")), "正常 · 12ms")
            self.assertEqual(health_text({}), "未体检")


if __name__ == "__main__":
    unittest.main()
