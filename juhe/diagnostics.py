"""本地诊断快照：只收集路径、计数、状态和错误，不导出 Cookie/播放地址。"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import sqlite3
from typing import Dict

from .config import (APP_DIR, CONTENT_FILE, DATA_DIR, HEALTH_FILE, HISTORY_FILE,
                     JOBS_FILE, SETTINGS_FILE, SOURCES_FILE)
from .health import SourceHealthStore
from .version import VERSION


def _json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def _file_info(path: str) -> dict:
    try:
        st = os.stat(path)
    except OSError:
        return {"exists": False, "size": 0}
    return {"exists": True, "size": int(st.st_size),
            "mtime": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")}


def _sqlite_counts(path: str, queries: Dict[str, str]) -> dict:
    if not os.path.isfile(path):
        return {"exists": False}
    out: Dict[str, object] = {"exists": True}
    try:
        conn = sqlite3.connect(path, timeout=5)
        for name, sql in queries.items():
            try:
                out[name] = int(conn.execute(sql).fetchone()[0])
            except Exception as exc:  # noqa: BLE001
                out[name] = f"error: {exc}"
        conn.close()
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def collect(settings) -> dict:
    sources = settings.load_sources()
    jobs_raw = _json(JOBS_FILE, {})
    jobs = jobs_raw.get("jobs") if isinstance(jobs_raw, dict) else jobs_raw
    if isinstance(jobs, dict):
        jobs = list(jobs.values())
    job_states: Dict[str, int] = {}
    for job in jobs or []:
        if isinstance(job, dict):
            state = str(job.get("state") or "unknown")
            job_states[state] = job_states.get(state, 0) + 1

    health = SourceHealthStore(HEALTH_FILE).load()
    health_rows = []
    for sid, row in health.items():
        health_rows.append({
            "source_id": sid, "name": row.get("name", ""), "ok": bool(row.get("ok")),
            "latency_ms": int(row.get("latency_ms") or 0),
            "stage": row.get("stage", ""), "items": int(row.get("items") or 0),
            "episodes": int(row.get("episodes") or 0),
            "error": str(row.get("error") or "")[:200],
            "checked_at": row.get("checked_at", 0),
        })

    try:
        usage = shutil.disk_usage(DATA_DIR)
        disk = {"total": usage.total, "used": usage.used, "free": usage.free}
    except Exception as exc:  # noqa: BLE001
        disk = {"error": f"{type(exc).__name__}: {exc}"}

    return {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "app_version": VERSION,
        "app_dir": APP_DIR,
        "data_dir": DATA_DIR,
        "files": {
            "settings": _file_info(SETTINGS_FILE),
            "sources": _file_info(SOURCES_FILE),
            "jobs": _file_info(JOBS_FILE),
            "history": _file_info(HISTORY_FILE),
            "content": _file_info(CONTENT_FILE),
            "health": _file_info(HEALTH_FILE),
        },
        "history": _sqlite_counts(HISTORY_FILE, {
            "total": "SELECT COUNT(*) FROM progress",
            "finished": "SELECT COUNT(*) FROM progress WHERE finished=1",
            "in_progress": "SELECT COUNT(*) FROM progress WHERE finished=0 AND position_ms>=3000",
        }),
        "content": _sqlite_counts(CONTENT_FILE, {
            "works": "SELECT COUNT(*) FROM work",
            "seasons": "SELECT COUNT(*) FROM season",
            "episodes": "SELECT COUNT(*) FROM episode",
            "aliases": "SELECT COUNT(*) FROM alias",
            "source_refs": "SELECT COUNT(*) FROM source_ref",
        }),
        "sources": {
            "total": len(sources),
            "enabled": sum(1 for s in sources if s.enabled),
            "ids": [s.id for s in sources],
        },
        "jobs": {"total": sum(job_states.values()), "states": job_states},
        "health": health_rows,
        "disk": disk,
        "session": {
            "youzi_saved": os.path.isfile(os.path.join(DATA_DIR, "juhe", "data", "youzi_session.json")),
        },
    }


def write_report(settings, path: str = "") -> str:
    path = path or os.path.join(DATA_DIR, "juhe_diagnostics.json")
    data = collect(settings)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path
