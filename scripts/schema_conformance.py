#!/usr/bin/env python3
"""体检证据 Schema 自查（只读、回车即跑、不出网）。

按 ``docs/evidence-schema.md`` 声明的状态码枚举 / run metadata 字段 / evidence
必填字段（含 ``errorClass`` 四类枚举），校验本工具实际产出的契约体检 JSON 与
离线回放证据 JSON。

用法：
    python scripts\\schema_conformance.py                 # 默认报告目录 + fixtures 回放
    python scripts\\schema_conformance.py --reports DIR    # 指定契约体检报告目录
    python scripts\\schema_conformance.py --fixtures DIR   # 指定故障样本目录

退出码：0 = 全部检查通过；1 = 存在不合规项。
本脚本只读仓库与本地报告，不写任何文件、不启动 GUI、不联网。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from juhe.evidence import ERROR_CLASSES, load_fixtures, replay_fixtures  # noqa: E402

STAGE_NAMES = ("homepage", "search", "cover", "detail", "resolve", "download")
ROW_STAGES = {"ok", "skipped", "contract", "probe", *STAGE_NAMES}
CONTRACT_REQUIRED = ("checked_at", "deep", "rows", "load_errors", "errorClass_summary")
ROW_REQUIRED = ("source_id", "name", "ok", "partial", "stage", "error",
                 "errorClass", "stages", "contract")
STAGE_REQUIRED = ("ok", "ms", "error", "errorClass")
REPLAY_REQUIRED = ("mode", "sample_count", "results", "errorClass_distribution",
                   "errorClass_summary", "ok")
FIXTURE_REQUIRED = ("schema_version", "id", "stage", "exception_type", "error",
                     "url", "expected")


class Report:
    """逐项收集 pass/fail。"""

    def __init__(self) -> None:
        self.items: List[Tuple[str, bool, str]] = []

    def check(self, code: str, ok: bool, detail: str) -> None:
        self.items.append((code, ok, detail))

    @property
    def total(self) -> int:
        return len(self.items)

    @property
    def passed(self) -> int:
        return sum(1 for _, ok, _ in self.items if ok)

    @property
    def failed(self) -> int:
        return self.total - self.passed

    def render(self) -> str:
        lines = []
        for code, ok, detail in self.items:
            lines.append(f"{'PASS' if ok else 'FAIL'} [{code}] {detail}")
        lines.append(f"--- 总计 {self.total} 项：通过 {self.passed}，失败 {self.failed}")
        return "\n".join(lines)


def _valid_class(value: Any) -> bool:
    return value == "" or value in ERROR_CLASSES


def validate_error_class_summary(payload: dict, rep: Report, prefix: str,
                                 expected: List[Tuple[str, str]] | None = None) -> None:
    """校验四类计数与逐环节失败清单；expected 为 (stage, errorClass) 交叉账。"""
    summary = payload.get("errorClass_summary")
    rep.check(f"{prefix}-summary-shape", isinstance(summary, dict),
              "errorClass_summary 为对象")
    if not isinstance(summary, dict):
        return
    counts = summary.get("counts")
    rep.check(f"{prefix}-summary-counts", isinstance(counts, dict) and
              all(k in counts for k in ERROR_CLASSES),
              "errorClass_summary.counts 含四类计数键")
    if isinstance(counts, dict):
        rep.check(f"{prefix}-summary-counts-int",
                  all(isinstance(counts.get(k), int) and counts.get(k, 0) >= 0
                      for k in ERROR_CLASSES),
                  "四类计数为非负整数")
    failures = summary.get("failures")
    rep.check(f"{prefix}-summary-failures", isinstance(failures, list),
              "errorClass_summary.failures 为数组")
    if not isinstance(failures, list):
        return
    if isinstance(counts, dict):
        rep.check(f"{prefix}-summary-sum",
                  sum(counts.get(k, 0) for k in ERROR_CLASSES) == len(failures),
                  "四类计数之和等于失败环节条数")
    for idx, item in enumerate(failures):
        tag = f"{prefix}-summary-f{idx}"
        rep.check(f"{tag}-shape", isinstance(item, dict), "失败清单项为对象")
        if not isinstance(item, dict):
            continue
        rep.check(f"{tag}-class", item.get("errorClass") in ERROR_CLASSES,
                  f"失败清单分类属于四类（当前 {item.get('errorClass')!r}）")
        rep.check(f"{tag}-stage", bool(item.get("stage")), "失败清单 stage 非空")
        rep.check(f"{tag}-source", bool(item.get("source_id")),
                  "失败清单 source_id 非空")
    if expected is not None:
        actual = [(str(item.get("stage") or ""), str(item.get("errorClass") or ""))
                  for item in failures if isinstance(item, dict)]
        rep.check(f"{prefix}-summary-cross",
                  sorted(actual) == sorted(expected),
                  "汇总失败清单与各环节行逐条一致")


def validate_contract(payload: dict, rep: Report, prefix: str) -> None:
    """校验一份契约体检报告（在线深检 / 离线注册表之外的 rows 结构）。"""
    for key in CONTRACT_REQUIRED:
        rep.check(f"{prefix}-meta-{key}", key in payload,
                  f"顶层 run metadata 字段 {key} 存在")

    rows = payload.get("rows")
    rep.check(f"{prefix}-rows-list", isinstance(rows, list), "rows 为数组")
    if not isinstance(rows, list):
        validate_error_class_summary(payload, rep, prefix, [])
        return

    for idx, row in enumerate(rows):
        tag = f"{prefix}-row{idx}"
        if not isinstance(row, dict):
            rep.check(f"{tag}-shape", False, "片源行是对象")
            continue
        for key in ROW_REQUIRED:
            rep.check(f"{tag}-req-{key}", key in row, f"片源行必填字段 {key}")
        rep.check(f"{tag}-class", _valid_class(row.get("errorClass")),
                  f"errorClass 合法（当前 {row.get('errorClass')!r}）")
        rep.check(f"{tag}-stage", row.get("stage") in ROW_STAGES,
                  f"stage 取值合法（当前 {row.get('stage')!r}）")
        stages = row.get("stages")
        rep.check(f"{tag}-stages", isinstance(stages, dict), "stages 为对象")
        if not isinstance(stages, dict):
            continue
        for sname, info in stages.items():
            stag = f"{tag}-stage-{sname}"
            if not isinstance(info, dict):
                rep.check(f"{stag}-shape", False, "环节行是对象")
                continue
            for key in STAGE_REQUIRED:
                rep.check(f"{stag}-req-{key}", key in info, f"环节必填字段 {key}")
            rep.check(f"{stag}-class", _valid_class(info.get("errorClass")),
                      f"环节 errorClass 合法（当前 {info.get('errorClass')!r}）")
            if not info.get("skipped") and not info.get("ok"):
                rep.check(f"{stag}-fail-class",
                          info.get("errorClass") in ERROR_CLASSES,
                          "失败环节 errorClass 非空且属于四类枚举")
                rep.check(f"{stag}-fail-error", bool(info.get("error")),
                          "失败环节 error 非空")
            elif info.get("ok"):
                rep.check(f"{stag}-ok-class", info.get("errorClass", "") == "",
                          "成功环节 errorClass 为空串")

    expected: List[Tuple[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        found = False
        for sname, info in (row.get("stages") or {}).items():
            if not isinstance(info, dict) or info.get("skipped") or info.get("ok"):
                continue
            found = True
            expected.append((str(sname), str(info.get("errorClass") or "")))
        if not found and row.get("errorClass"):
            expected.append((str(row.get("stage") or "probe"),
                             str(row.get("errorClass") or "")))
    validate_error_class_summary(payload, rep, prefix, expected)


def validate_replay(rep_payload: dict, rep: Report, prefix: str) -> None:
    for key in REPLAY_REQUIRED:
        rep.check(f"{prefix}-meta-{key}", key in rep_payload,
                  f"回放报告必填字段 {key}")
    results = rep_payload.get("results")
    rep.check(f"{prefix}-results-list", isinstance(results, list), "results 为数组")
    if not isinstance(results, list):
        validate_error_class_summary(rep_payload, rep, prefix, [])
        return
    rep.check(f"{prefix}-count", rep_payload.get("sample_count") == len(results),
              f"sample_count={rep_payload.get('sample_count')} 与条目数 {len(results)} 一致")
    expected = [(str(item.get("stage") or ""), str(item.get("errorClass") or ""))
                for item in results if isinstance(item, dict)]
    validate_error_class_summary(rep_payload, rep, prefix, expected)
    dist = rep_payload.get("errorClass_distribution")
    rep.check(f"{prefix}-dist-keys", isinstance(dist, dict) and
              all(k in (dist or {}) for k in ERROR_CLASSES),
              "errorClass_distribution 含四类计数键")
    if isinstance(dist, dict):
        rep.check(f"{prefix}-dist-sum", sum(dist.get(k, 0) for k in ERROR_CLASSES) == len(results),
                  "四类计数之和等于样本数")
    for idx, item in enumerate(results):
        tag = f"{prefix}-result{idx}"
        rep.check(f"{tag}-class", item.get("errorClass") in ERROR_CLASSES,
                  f"回放分类合法（当前 {item.get('errorClass')!r}）")
        expected = item.get("expected")
        rep.check(f"{tag}-expected", expected is None or expected in ERROR_CLASSES,
                  f"expected 合法（当前 {expected!r}）")
        rep.check(f"{tag}-match", item.get("ok") == (item.get("errorClass") == expected),
                  "ok 与分类是否命中期望一致")


def validate_fixture(sample: dict, rep: Report, prefix: str) -> None:
    for key in FIXTURE_REQUIRED:
        rep.check(f"{prefix}-req-{key}", key in sample, f"样本必填字段 {key}")
    expected = (sample.get("expected") or {}).get("errorClass")
    rep.check(f"{prefix}-class", expected in ERROR_CLASSES,
              f"期望 errorClass 属于枚举（当前 {expected!r}）")
    url = str(sample.get("url") or "")
    rep.check(f"{prefix}-url-host", url.startswith("https://example.invalid/"),
              f"URL 使用占位域（当前 {url!r}）")
    rep.check(f"{prefix}-url-query", "?" not in url, "URL 不含隐私查询串")


def collect_reports(reports_dir: Path) -> List[Path]:
    if not reports_dir.is_dir():
        return []
    latest = reports_dir / "latest.json"
    if latest.exists():
        return [latest]
    return sorted(reports_dir.glob("contract-*.json"))


def _ensure_utf8_console() -> None:
    """Windows 控制台/CI 默认 cp1252 时，中文报告会因编码失败中断。

    这里只调整输出流编码，不改变报告内容；已重定向的流（管道/文件）同样
    显式设为 UTF-8，保证 CLI 在 GitHub Actions 等非交互环境退出码稳定。
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def main(argv: List[str] | None = None) -> int:
    _ensure_utf8_console()
    ap = argparse.ArgumentParser(description="体检证据 Schema 自查")
    ap.add_argument("--reports", default=str(ROOT / "scripts" / "contract-reports"),
                    help="契约体检报告目录（默认 scripts\\contract-reports）")
    ap.add_argument("--fixtures", default=str(ROOT / "tests" / "adapter_contract" / "fixtures"),
                    help="故障样本目录（默认 tests\\adapter_contract\\fixtures）")
    args = ap.parse_args(argv)

    rep = Report()

    # 1. 实际产出的契约体检报告（存在才校验，不联网生成）。
    report_paths = collect_reports(Path(args.reports))
    if report_paths:
        for path in report_paths:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                validate_contract(payload, rep, f"contract:{path.name}")
            except Exception as exc:  # noqa: BLE001
                rep.check(f"contract:{path.name}-parse", False, f"JSON 可解析：{exc}")
    else:
        rep.check("contract-present", True, "未发现本地契约体检报告，跳过在线报告校验（不出网生成）")

    # 2. 进程内回放 fixtures 生成的证据报告（离线）。
    replay = replay_fixtures(Path(args.fixtures))
    validate_replay(replay, rep, "replay")

    # 3. 落盘的脱敏故障样本。
    samples = load_fixtures(Path(args.fixtures))
    rep.check("fixture-count", len(samples) == 7, f"故障样本 7 条（当前 {len(samples)}）")
    for sample in samples:
        validate_fixture(sample, rep, f"fixture:{sample.get('id', '?')}")

    print(rep.render())
    return 0 if rep.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
