"""schema_conformance 自查脚本的单元校验：合成正/负例 + 真实 fixtures 回放。"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location(
    "schema_conformance", ROOT / "scripts" / "schema_conformance.py")
schema_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(schema_mod)

from juhe.evidence import replay_fixtures  # noqa: E402

FIXTURES = Path(ROOT) / "tests" / "adapter_contract" / "fixtures"


def _contract_row(source_id: str, error_class: str = "", stage: str = "ok") -> dict:
    return {
        "source_id": source_id, "name": source_id, "ok": not error_class,
        "partial": False, "stage": stage, "error": "", "errorClass": error_class,
        "items": 1, "episodes": 2, "latency_ms": 12, "checked_at": 0,
        "stages": {
            "homepage": {"ok": True, "ms": 5, "error": "", "errorClass": ""},
            "detail": {"ok": not error_class, "ms": 6,
                       "error": "boom" if error_class else "", "errorClass": error_class},
        },
        "contract": {},
    }


def _summary(failures=()):
    counts = {name: 0 for name in ("network", "http", "parse", "dependency")}
    rows = []
    for source_id, stage, error_class in failures:
        counts[error_class] = counts.get(error_class, 0) + 1
        rows.append({"source_id": source_id, "source_name": source_id,
                     "stage": stage, "errorClass": error_class})
    return {"counts": counts, "failures": rows}


class SchemaConformanceTest(unittest.TestCase):
    def test_valid_contract_payload_passes(self) -> None:
        payload = {
            "checked_at": "2026-12-31 10:00:00", "deep": True,
            "rows": [_contract_row("youzi"), _contract_row("lizhidj-com")],
            "load_errors": {},
            "errorClass_summary": _summary(),
        }
        rep = schema_mod.Report()
        schema_mod.validate_contract(payload, rep, "contract")
        self.assertEqual(rep.failed, 0, rep.render())

    def test_invalid_error_class_is_flagged(self) -> None:
        payload = {
            "checked_at": "2026-12-31 10:00:00", "deep": True,
            "rows": [_contract_row("bad", error_class="unknown", stage="detail")],
            "load_errors": {},
            "errorClass_summary": _summary([("bad", "detail", "unknown")]),
        }
        rep = schema_mod.Report()
        schema_mod.validate_contract(payload, rep, "contract")
        self.assertGreater(rep.failed, 0)
        codes = [code for code, ok, _ in rep.items if not ok]
        self.assertTrue(any("class" in c for c in codes), codes)

    def test_replay_report_passes(self) -> None:
        rep_payload = replay_fixtures(FIXTURES)
        rep = schema_mod.Report()
        schema_mod.validate_replay(rep_payload, rep, "replay")
        self.assertEqual(rep.failed, 0, rep.render())
        self.assertEqual(rep_payload["sample_count"], 7)

    def test_fixtures_pass_validation(self) -> None:
        samples = __import__("juhe.evidence", fromlist=["load_fixtures"]).load_fixtures(FIXTURES)
        rep = schema_mod.Report()
        for sample in samples:
            schema_mod.validate_fixture(sample, rep, sample["id"])
        self.assertEqual(rep.failed, 0, rep.render())

    def test_main_exit_zero_on_fixtures(self) -> None:
        with tempfile.TemporaryDirectory() as empty_reports:
            code = schema_mod.main(["--fixtures", str(FIXTURES),
                                    "--reports", empty_reports])
        self.assertEqual(code, 0)

    def test_main_reconfigures_cp1252_stdout(self) -> None:
        """GitHub Actions Windows 默认 cp1252，中文报告不能因此变成测试失败。"""
        import io

        raw = io.BytesIO()
        cp1252 = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
        old = sys.stdout
        sys.stdout = cp1252
        try:
            with tempfile.TemporaryDirectory() as empty_reports:
                code = schema_mod.main(["--fixtures", str(FIXTURES),
                                        "--reports", empty_reports])
            cp1252.flush()
        finally:
            sys.stdout = old
            cp1252.detach()
        self.assertEqual(code, 0)
        self.assertIn("通过", raw.getvalue().decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
