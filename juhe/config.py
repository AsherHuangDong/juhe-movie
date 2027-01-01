"""配置与持久化：设置、片源、下载目录。全部使用工程根目录下的 json。"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from typing import Any, Dict, List, Optional, Tuple

from .categories import normalize_category
from .domain import Source

# 源码运行时 APP_DIR 是工程根；打包成 exe 后资源在 PyInstaller 的解包目录，
# 而设置/数据库必须放在 exe 旁边（可写、可备份），不能写进临时解包目录。
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if getattr(sys, "frozen", False):
    DATA_DIR = os.environ.get("JUHE_DATA_DIR") or os.path.dirname(os.path.abspath(sys.executable))
else:
    DATA_DIR = os.environ.get("JUHE_DATA_DIR") or APP_DIR
os.makedirs(DATA_DIR, exist_ok=True)
SETTINGS_FILE = os.path.join(DATA_DIR, "juhe_settings.json")
SOURCES_FILE = os.path.join(DATA_DIR, "jy_sources.json")
JOBS_FILE = os.path.join(DATA_DIR, "juhe_jobs.json")
CONFIG_FILE = os.path.join(DATA_DIR, "juhe_config.json")
HISTORY_FILE = os.path.join(DATA_DIR, "juhe_history.db")
CONTENT_FILE = os.path.join(DATA_DIR, "juhe_content.db")
HEALTH_FILE = os.path.join(DATA_DIR, "juhe_source_health.json")
LIBRARY_HEALTH_FILE = os.path.join(DATA_DIR, "juhe_library_health.json")
PLAYBACK_FILE = os.path.join(DATA_DIR, "juhe_playback.json")
TRANSLATION_FILE = os.path.join(DATA_DIR, "juhe_translations.json")

DEFAULT_SETTINGS: Dict[str, Any] = {
    "out": os.path.join(DATA_DIR, "downloads"),
    "quality": "自动（最高）",
    "jobs": 8,
    "max_tasks": 2,
}

DEFAULT_SOURCES = [
    {
        "id": "youzi", "name": "柚子短剧", "base": "https://youzidj.com", "kind": "youzi",
        "search_url": "https://youzidj.com/api/catalogue/search?q={q}", "enabled": True,
        "note": "站内接口：目录搜索 + 季集解析",
    },
    {
        "id": "yeguo", "name": "野果短剧", "base": "https://yeguodj.com", "kind": "generic",
        "search_url": "https://yeguodj.com/search/?q={q}", "enabled": True,
        "note": "接口直连：详情/选集/播放全部本地解析",
    },
]

_lock = threading.RLock()


def _read_json(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path: str, data: Any) -> None:
    with _lock:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


class Settings:
    """单一读写入口，避免各页面各自缓存。"""

    def __init__(self) -> None:
        raw = _read_json(SETTINGS_FILE, {})
        self._data = dict(DEFAULT_SETTINGS)
        self._data.update({k: v for k, v in raw.items() if k in DEFAULT_SETTINGS})
        try:
            self._data["jobs"] = int(self._data.get("jobs") or 8)
        except Exception:
            self._data["jobs"] = 8
        try:
            self._data["max_tasks"] = max(1, int(self._data.get("max_tasks") or 2))
        except Exception:
            self._data["max_tasks"] = 2
        self._source_notes: Dict[str, str] = {}

    # ---- 属性 ----
    @property
    def out_dir(self) -> str:
        out = os.path.expandvars(str(self._data.get("out") or ""))
        return out or os.path.join(DATA_DIR, "downloads")

    @property
    def quality(self) -> str:
        return str(self._data.get("quality") or "")

    @property
    def jobs(self) -> int:
        return max(1, min(16, int(self._data.get("jobs") or 8)))

    @property
    def max_tasks(self) -> int:
        return max(1, min(6, int(self._data.get("max_tasks") or 2)))

    def update(self, **kw: Any) -> None:
        self._data.update(kw)
        _write_json(SETTINGS_FILE, self._data)

    # ---- 片源 ----
    def sources_revision(self) -> Optional[Tuple[int, int, str]]:
        """片源文件内容版本；文件缺失或不是非空 JSON 数组时返回 None。

        只做只读探测，不创建文件；CatalogService 用它判断外部直接编辑
        ``jy_sources.json`` 后是否需要在下次搜索前热加载。
        """
        try:
            stat = os.stat(SOURCES_FILE)
            raw = _read_json(SOURCES_FILE, None)
        except OSError:
            return None
        if not isinstance(raw, list) or not raw:
            return None
        try:
            digest = hashlib.sha1(
                json.dumps(raw, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
        except (TypeError, ValueError):
            return None
        return (int(stat.st_mtime_ns), int(stat.st_size), digest)

    def load_sources(self) -> List[Source]:
        raw = _read_json(SOURCES_FILE, None)
        if not isinstance(raw, list) or not raw:
            raw = DEFAULT_SOURCES
        out: List[Source] = []
        for item in raw:
            if not isinstance(item, dict) or not item.get("base") and item.get("kind") != "direct":
                continue
            src = Source(
                id=str(item.get("id") or "").strip(),
                name=str(item.get("name") or "").strip(),
                base=str(item.get("base") or "").strip(),
                kind=str(item.get("kind") or "generic").strip(),
                search_url=str(item.get("search_url") or "").strip(),
                enabled=bool(item.get("enabled", True)),
                category=normalize_category(item.get("category")),
            )
            if not src.id:
                continue
            self._source_notes[src.id] = str(item.get("note") or "")
            out.append(src)
        # 声明式站点（juhe/sites/specs/*.json）自动补进片源表，新增站=放一个 json
        try:
            from .sites.spec import spec_sources

            have = {x.id for x in out}
            for row in spec_sources():
                if row["id"] and row["id"] not in have and row.get("base"):
                    out.append(Source(**{k: row[k] for k in
                                         ("id", "name", "base", "kind", "search_url", "enabled",
                                          "category")}))
        except Exception:  # noqa: BLE001
            pass
        return out

    def save_sources(self, sources: List[Source]) -> None:
        raw = [{
            "id": s.id, "name": s.name, "base": s.base, "kind": s.kind,
            "search_url": s.search_url, "enabled": s.enabled,
            "category": normalize_category(getattr(s, "category", "")),
            "note": self._source_notes.get(s.id, ""),
        } for s in sources]
        _write_json(SOURCES_FILE, raw)

    def source_note(self, sid: str) -> str:
        return self._source_notes.get(sid, "")


settings = Settings()
