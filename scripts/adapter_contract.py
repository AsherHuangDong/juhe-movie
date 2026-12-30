"""片源适配器契约体检（命令行，会出网）。

对每个启用的片源，按「首页目录 → 搜索 → 封面 → 详情 → 播放解析 → 下载链路」逐项跑一遍，
失败落到具体环节，并写出机器可读的 JSON + 人看的 Markdown。

用法：
    python scripts\\adapter_contract.py                       # 全部启用片源，深检，报告写到 scripts\\contract-reports\\
    python scripts\\adapter_contract.py --source juhe --source lizhi
    python scripts\\adapter_contract.py --no-deep              # 不碰播放/下载（只查目录与详情）
    python scripts\\adapter_contract.py --baseline 上次.json    # 和上一次比对，列出「哪个环节新坏了」
    python scripts\\adapter_contract.py --offline              # 只查注册表契约，不出网

退出码：0 = 全部正常；2 = 有环节失败（报告里能直接看到是哪个源哪个环节）；1 = 运行出错。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from juhe import config  # noqa: E402
from juhe.domain import Source  # noqa: E402
from juhe.evidence import (  # noqa: E402
    ERROR_CLASSES, classify_error, replay_fixtures, summarize_error_classes,
)
from juhe.health import (  # noqa: E402
    STAGE_NAMES, error_class_summary, health_text, probe_source,
)
from juhe.sites import (  # noqa: E402
    active_sources, adapter_for, describe_registry, known_kinds, load_errors, load_all,
)

STAGE_ORDER = ("homepage", "search", "cover", "detail", "resolve", "download")


def failed_stages(row: dict) -> list[str]:
    stages = row.get("stages") or {}
    return [name for name in STAGE_ORDER
            if isinstance(stages.get(name), dict)
            and not stages[name].get("skipped") and not stages[name].get("ok")]


def offline_registry_report() -> dict:
    load_all()
    rows = []
    for kind in known_kinds():
        from juhe.sites import base as sites_base

        cls = sites_base.KINDS[kind]
        adapter = cls(Source(kind, kind, "https://example.com", kind))
        rows.append({"kind": kind, "domains": list(cls.domains), "contract": adapter.contract()})
    import_errors = load_errors()
    summary = summarize_error_classes([
        {"source_id": str(kind), "source_name": str(kind), "stage": "import",
         "errorClass": classify_error(RuntimeError(str(error)))}
        for kind, error in import_errors.items()
    ])
    return {"rows": rows, "load_errors": import_errors,
            "registry": describe_registry(), "errorClass_summary": summary}


def render_md(payload: dict) -> str:
    lines = [f"# 片源适配器契约体检 · {payload['checked_at']}", ""]
    lines.append(f"- 片源数：{len(payload['rows'])}（深检：{'是' if payload['deep'] else '否'}）")
    ok = sum(1 for r in payload["rows"] if r["ok"])
    bad = [r for r in payload["rows"] if not r["ok"]]
    lines.append(f"- 结论：{ok}/{len(payload['rows'])} 正常"
                 + (f"，{len(bad)} 个片源有环节失败" if bad else ""))
    if payload.get("load_errors"):
        lines.append(f"- 适配器导入失败：{payload['load_errors']}")
    lines.append("")
    lines.append("| 片源 | 状态 | 失败环节 | 条目 | 集数 | 耗时 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for r in payload["rows"]:
        bad_names = "/".join(STAGE_NAMES.get(n, n) for n in failed_stages(r)) or "—"
        lines.append(f"| {r['name']}（{r['source_id']}） | {health_text(r)} | {bad_names} "
                     f"| {r['items']} | {r['episodes']} | {r['latency_ms']} ms |")
    summary = payload.get("errorClass_summary") or summarize_error_classes([])
    counts = summary.get("counts") or {}
    lines.append("")
    lines.append("## errorClass 汇总")
    lines.append("")
    lines.append("- " + " / ".join(f"{name} {int(counts.get(name, 0))}"
                                   for name in ERROR_CLASSES))
    failures = summary.get("failures") or []
    if failures:
        for item in failures:
            source = item.get("source_name") or item.get("source_id") or "?"
            stage = STAGE_NAMES.get(item.get("stage"), item.get("stage") or "?")
            lines.append(f"- {source} · {stage} → `{item.get('errorClass')}`")
    else:
        lines.append("- 没有失败环节。")
    lines.append("")
    for r in payload["rows"]:
        lines.append(f"## {r['name']}（{r['source_id']}）")
        lines.append("")
        for name in STAGE_ORDER:
            info = (r.get("stages") or {}).get(name)
            if not isinstance(info, dict):
                continue
            label = STAGE_NAMES.get(name, name)
            if info.get("skipped"):
                lines.append(f"- {label}：跳过（{info.get('note') or '跳过'}）")
            elif info.get("ok"):
                bits = [f"{int(info.get('ms') or 0)}ms"]
                if info.get("items") is not None:
                    bits.append(f"{info.get('items')} 条")
                if info.get("episodes") is not None:
                    bits.append(f"{info.get('episodes')} 集")
                lines.append(f"- {label}：正常（{'，'.join(bits)}）")
            else:
                lines.append(f"- {label}：**失败** [{info.get('errorClass') or '?'}] "
                             f"{str(info.get('error') or '')[:200]}")
        if r.get("error"):
            lines.append(f"- 备注：{r['error'][:300]}")
        lines.append("")
    if payload.get("diff"):
        diff = payload["diff"]
        lines.append("## 与上一次的差异")
        lines.append("")
        if not diff["regressions"] and not diff["fixed"]:
            lines.append("- 每个片源的每个环节结论都没变。")
        for item in diff["regressions"]:
            lines.append(f"- **新坏**：{item['source_id']} 的 {STAGE_NAMES.get(item['stage'], item['stage'])}")
        for item in diff["fixed"]:
            lines.append(f"- 已修好：{item['source_id']} 的 {STAGE_NAMES.get(item['stage'], item['stage'])}")
        for item in diff.get("appeared") or []:
            lines.append(f"- 新出现的片源：{item}")
        lines.append("")
    return "\n".join(lines)


def compare(rows: list[dict], baseline: dict) -> dict:
    old = {r["source_id"]: r for r in baseline.get("rows") or []}
    regressions, fixed, appeared = [], [], []
    for r in rows:
        prev = old.get(r["source_id"])
        if prev is None:
            appeared.append(r["source_id"])
            continue
        now_bad = set(failed_stages(r))
        was_bad = set(prev.get("failed") or failed_stages(prev))
        for stage in sorted(now_bad - was_bad):
            regressions.append({"source_id": r["source_id"], "stage": stage})
        for stage in sorted(was_bad - now_bad):
            fixed.append({"source_id": r["source_id"], "stage": stage})
    return {"regressions": regressions, "fixed": fixed, "appeared": appeared}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="片源适配器契约体检")
    ap.add_argument("--source", action="append", default=[], help="只查这些片源 id（可重复）")
    ap.add_argument("--no-deep", action="store_true", help="不跑播放解析与下载链路")
    ap.add_argument("--offline", action="store_true", help="只查注册表契约，不出网")
    ap.add_argument("--replay", action="store_true",
                    help="离线回放 fixtures 下的脱敏故障样本，不出网")
    ap.add_argument("--fixtures", default="", help="故障样本目录（默认 tests\\adapter_contract\\fixtures）")
    ap.add_argument("--baseline", default="", help="上一次的 contract.json，用来比对环节回归")
    ap.add_argument("--out", default="", help="报告目录（默认 scripts\\contract-reports）")
    args = ap.parse_args(argv)

    if args.replay:
        fixture_dir = (Path(args.fixtures) if args.fixtures
                       else ROOT / "tests" / "adapter_contract" / "fixtures")
        rep = replay_fixtures(fixture_dir)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0 if rep["ok"] else 2

    if args.offline:
        info = offline_registry_report()
        print(json.dumps({"mode": "offline", "kinds": len(info["rows"]),
                          "load_errors": info["load_errors"],
                          "errorClass_summary": info["errorClass_summary"]},
                         ensure_ascii=False, indent=2))
        return 0 if not info["load_errors"] else 2

    settings = config.Settings()
    sources = active_sources(settings)
    if args.source:
        wanted = set(args.source)
        sources = [s for s in sources if s.id in wanted]
        missing = wanted - {s.id for s in sources}
        if missing:
            print(f"[warn] 没找到这些片源：{sorted(missing)}", file=sys.stderr)
    if not sources:
        print("[error] 没有可体检的片源", file=sys.stderr)
        return 1

    rows: list[dict] = []
    for src in sources:
        started = time.time()
        row = probe_source(src, deep=not args.no_deep)
        row["elapsed_ms"] = int((time.time() - started) * 1000)
        row.setdefault("failed", failed_stages(row))
        rows.append(row)
        bad = row.get("failed") or []
        print(f"{row['name']}（{row['source_id']}）：{health_text(row)}"
              + (f"  失败环节={','.join(bad)}" if bad else ""), flush=True)

    payload = {
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "deep": not args.no_deep,
        "rows": rows,
        "load_errors": load_errors(),
        "errorClass_summary": error_class_summary(rows),
    }
    if args.baseline and Path(args.baseline).exists():
        payload["diff"] = compare(rows, json.loads(Path(args.baseline).read_text(encoding="utf-8")))

    out_dir = Path(args.out) if args.out else ROOT / "scripts" / "contract-reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (out_dir / f"contract-{stamp}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / f"contract-{stamp}.md").write_text(render_md(payload), encoding="utf-8")
    (out_dir / "latest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    bad_sources = [r for r in rows if failed_stages(r)]
    if payload.get("diff", {}).get("regressions"):
        print("\n新坏的环节：")
        for item in payload["diff"]["regressions"]:
            print(f"  - {item['source_id']}：{STAGE_NAMES.get(item['stage'], item['stage'])}")
    counts = payload["errorClass_summary"]["counts"]
    print("\nerrorClass 汇总：" + " / ".join(
        f"{name}={counts.get(name, 0)}" for name in ERROR_CLASSES))
    print(f"\n报告已写入：{out_dir / ('contract-' + stamp + '.md')}")
    return 0 if not bad_sources else 2


if __name__ == "__main__":
    sys.exit(main())
