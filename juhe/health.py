"""片源契约与体检。

契约回答“这个片源支持什么”，体检回答“现在还能不能用”。两者分开：
- 契约来自适配器类，不发网络请求；
- 体检跑 discover + detail，结果落 `juhe_source_health.json`，供片源页和排障用。
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import threading
import time
from typing import Dict, List, Optional

from .config import HEALTH_FILE
from .domain import Source
from .sites import adapter_for


class SourceHealthStore:
    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or HEALTH_FILE
        self._lock = threading.RLock()
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)

    def load(self) -> Dict[str, dict]:
        with self._lock:
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
            except Exception:  # noqa: BLE001
                return {}
        items = raw.get("items") if isinstance(raw, dict) else None
        return {str(k): v for k, v in (items or {}).items() if isinstance(v, dict)}

    def get(self, source_id: str) -> dict:
        return self.load().get(str(source_id), {})

    def merge(self, rows: Dict[str, dict]) -> None:
        if not rows:
            return
        with self._lock:
            data = self.load()
            data.update(rows)
            payload = {"checked_at": time.time(), "items": data}
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)


def probe_source(source: Source, deep: bool = False) -> dict:
    """跑一次目录 + 详情；deep=True 时再解析首集播放地址。"""
    started = time.time()
    adapter = adapter_for(source)
    row: Dict[str, object] = {
        "source_id": source.id,
        "name": source.name,
        "ok": False,
        "checked_at": started,
        "latency_ms": 0,
        "stage": "contract",
        "error": "",
        "items": 0,
        "episodes": 0,
        "contract": {},
    }
    try:
        row["contract"] = adapter.contract()
        if not getattr(adapter, "supports_discover", True):
            row.update(ok=True, stage="skipped", error="该片源不提供发现目录")
            return row
        row["stage"] = "discover"
        page = adapter.discover("updated", 1)
        items = [item for sec in (page.sections or []) for item in (sec.items or [])]
        row["items"] = len(items)
        if not items:
            raise RuntimeError("目录为空")
        row["stage"] = "detail"
        detail = adapter.detail(items[0].url)
        episodes = detail.all_episodes
        row["episodes"] = len(episodes)
        if not episodes:
            raise RuntimeError("详情没有选集")
        if deep and episodes:
            row["stage"] = "resolve"
            adapter.resolve(episodes[0])
        row.update(ok=True, stage="ok", error="")
    except Exception as exc:  # noqa: BLE001
        row["error"] = f"{type(exc).__name__}: {exc}"[:240]
    finally:
        row["latency_ms"] = int((time.time() - started) * 1000)
    return row


def probe_sources(sources: List[Source], deep: bool = False,
                  max_workers: int = 2) -> Dict[str, dict]:
    """并行体检多个片源；单个源失败不影响其他源。"""
    rows: Dict[str, dict] = {}
    if not sources:
        return rows
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(sources))) as pool:
        futures = {pool.submit(probe_source, src, deep): src for src in sources}
        for fut, src in futures.items():
            try:
                rows[src.id] = fut.result(timeout=90)
            except Exception as exc:  # noqa: BLE001
                rows[src.id] = {
                    "source_id": src.id, "name": src.name, "ok": False,
                    "checked_at": time.time(), "latency_ms": 0, "stage": "probe",
                    "error": f"{type(exc).__name__}: {exc}"[:240],
                    "items": 0, "episodes": 0, "contract": {},
                }
    return rows


def health_text(row: dict) -> str:
    if not row:
        return "未体检"
    if str(row.get("stage") or "") == "skipped":
        return "跳过"
    if row.get("ok"):
        return f"正常 · {int(row.get('latency_ms') or 0)}ms"
    stage = str(row.get("stage") or "")
    return f"异常 · {stage}" if stage else "异常"


def health_tip(row: dict) -> str:
    if not row:
        return "还没有体检记录"
    contract = row.get("contract") or {}
    caps = []
    if contract.get("discover"):
        caps.append("目录")
    if contract.get("search"):
        caps.append("搜索")
    if contract.get("detail"):
        caps.append("详情")
    if contract.get("resolve"):
        caps.append("播放")
    lines = [
        f"状态：{health_text(row)}",
        f"条目：{row.get('items', 0)} · 集数：{row.get('episodes', 0)}",
        f"能力：{'/'.join(caps) or '未知'}",
    ]
    if contract.get("session_hint"):
        lines.append(f"会话：{contract['session_hint']}")
    if row.get("error"):
        lines.append(f"原因：{row['error']}")
    return "\n".join(lines)
