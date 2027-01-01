"""统一内容图谱：作品 / 季 / 集 / 别名。

这一层只回答一件事：两段来自不同片源的标题，是不是同一部剧的同一季/同一集。
所有会写“我看过什么”的模块都必须经过它：
- 播放进度（history.py）
- 本地片库（library.py）
- 详情页跨源（ui/pages.py）
- 追更管家读进来的成片（library.py）

SQLite 表只增不改；别名保留来源和置信度，后续可以人工合并/拆分，不再靠改
`normalize_title` 来“碰运气”。
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Tuple

from .config import CONTENT_FILE
from .domain import TitleDetail

_SCHEMA = """
CREATE TABLE IF NOT EXISTS work (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    key        TEXT NOT NULL UNIQUE,
    title      TEXT NOT NULL,
    created_at REAL DEFAULT 0,
    updated_at REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS season (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id    INTEGER NOT NULL REFERENCES work(id) ON DELETE CASCADE,
    season_no  INTEGER NOT NULL,
    name       TEXT DEFAULT '',
    created_at REAL DEFAULT 0,
    UNIQUE(work_id, season_no)
);
CREATE TABLE IF NOT EXISTS episode (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    season_id  INTEGER NOT NULL REFERENCES season(id) ON DELETE CASCADE,
    episode_no INTEGER NOT NULL,
    name       TEXT DEFAULT '',
    created_at REAL DEFAULT 0,
    UNIQUE(season_id, episode_no)
);
CREATE TABLE IF NOT EXISTS alias (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id    INTEGER NOT NULL REFERENCES work(id) ON DELETE CASCADE,
    alias      TEXT NOT NULL,
    alias_key  TEXT NOT NULL,
    source_id  TEXT DEFAULT '',
    source_url TEXT DEFAULT '',
    confidence REAL DEFAULT 1.0,
    created_at REAL DEFAULT 0,
    UNIQUE(alias_key, work_id)
);
CREATE INDEX IF NOT EXISTS idx_alias_key ON alias(alias_key);
CREATE INDEX IF NOT EXISTS idx_alias_work ON alias(work_id);
CREATE TABLE IF NOT EXISTS source_ref (
    work_id    INTEGER NOT NULL REFERENCES work(id) ON DELETE CASCADE,
    source_id  TEXT NOT NULL,
    source_url TEXT NOT NULL,
    title      TEXT DEFAULT '',
    season_no  INTEGER DEFAULT 1,
    updated_at REAL DEFAULT 0,
    PRIMARY KEY(work_id, source_id, source_url)
);
CREATE TABLE IF NOT EXISTS asset (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id       INTEGER DEFAULT 0,
    parent_work_id INTEGER DEFAULT 0,
    asset_role    TEXT NOT NULL DEFAULT 'preview',
    source_id     TEXT NOT NULL,
    source_url    TEXT NOT NULL,
    title         TEXT DEFAULT '',
    product_code  TEXT DEFAULT '',
    duration_ms   INTEGER DEFAULT 0,
    updated_at    REAL DEFAULT 0,
    UNIQUE(work_id, source_id, source_url, asset_role)
);
CREATE INDEX IF NOT EXISTS idx_asset_work ON asset(work_id);
CREATE INDEX IF NOT EXISTS idx_asset_code ON asset(product_code);
"""

_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z0-9]{2,12})[-_ ](\d{2,6})(?![0-9])")


def product_code(title: str) -> str:
    """从标题里取番号（SNOS-377 / MIRD-281），用于跨源作品身份。

    只认“字母数字前缀-数字”的明确形态；找不到就返回空，绝不猜。
    """
    text = unicodedata.normalize("NFKC", str(title or ""))
    for match in _CODE_RE.finditer(text):
        prefix = match.group(1).upper()
        if prefix.isdigit() or not any(ch.isalpha() for ch in prefix):
            continue
        stripped = prefix.lstrip("0123456789")
        return f"{stripped or prefix}-{match.group(2)}"
    return ""


def product_code_aliases(title: str) -> List[str]:
    """番号的等价写法；DLDSS-670 与 1DLDSS-670 视为同一部作品。"""
    code = product_code(title)
    if not code:
        return []
    out = [code]
    prefix, _, digits = code.partition("-")
    stripped = prefix.lstrip("0123456789")
    if stripped and stripped != prefix:
        out.append(f"{stripped}-{digits}")
    return out


def normalize_title(title: str) -> str:
    """只保留字母数字和汉字，并做 NFKC，避免全半角/标点差异把同一部剧拆开。"""
    text = unicodedata.normalize("NFKC", str(title or "")).lower()
    return "".join(ch for ch in text if ch.isalnum())


def episode_key(work_id: int, season_no: int, episode_no: int) -> str:
    return f"w{int(work_id)}|s{max(1, int(season_no))}|e{max(1, int(episode_no))}"


@dataclass(frozen=True)
class ContentRef:
    work_id: int
    work_title: str
    season_id: int
    season_no: int
    episode_id: int
    episode_no: int

    @property
    def key(self) -> str:
        return episode_key(self.work_id, self.season_no, self.episode_no)


class ContentStore:
    """内容图谱的唯一读写入口；可跨线程调用，内部串行化。"""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or CONTENT_FILE
        if self.path != ":memory:":
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, timeout=15, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------ 基础查询
    def work_title(self, work_id: int) -> str:
        if not work_id:
            return ""
        with self._lock:
            row = self._conn.execute("SELECT title FROM work WHERE id=?", (int(work_id),)).fetchone()
        return str(row["title"] or "") if row else ""

    def work(self, work_id: int) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM work WHERE id=?", (int(work_id),)).fetchone()
        return dict(row) if row else None

    def match_title(self, title: str) -> int:
        """只做确定匹配：规范标题或已有别名；不创建、不猜。"""
        key = normalize_title(title)
        if not key:
            return 0
        with self._lock:
            row = self._conn.execute("SELECT id FROM work WHERE key=?", (key,)).fetchone()
            if row:
                return int(row["id"])
            row = self._conn.execute(
                "SELECT work_id FROM alias WHERE alias_key=? ORDER BY confidence DESC,id ASC LIMIT 1",
                (key,),
            ).fetchone()
        return int(row["work_id"]) if row else 0

    def suggest_title(self, title: str, limit: int = 5, threshold: float = 0.82
                      ) -> List[Tuple[int, str, float]]:
        """给“是否同一部剧”的候选，不自动合并；供跨源卡片/人工确认使用。"""
        key = normalize_title(title)
        if len(key) < 2:
            return []
        with self._lock:
            rows = self._conn.execute("SELECT id,title,key FROM work").fetchall()
        out: List[Tuple[int, str, float]] = []
        for row in rows:
            other = str(row["key"] or "")
            if not other:
                continue
            score = SequenceMatcher(None, key, other).ratio()
            if score >= threshold:
                out.append((int(row["id"]), str(row["title"]), score))
        out.sort(key=lambda x: x[2], reverse=True)
        return out[:limit]

    # ------------------------------------------------------------ 写入
    def _ensure_work(self, title: str, key: str) -> int:
        now = time.time()
        row = self._conn.execute("SELECT id FROM work WHERE key=?", (key,)).fetchone()
        if row:
            return int(row["id"])
        cur = self._conn.execute(
            "INSERT INTO work(key,title,created_at,updated_at) VALUES (?,?,?,?)",
            (key, title.strip() or key, now, now),
        )
        return int(cur.lastrowid)

    def _ensure_alias(self, work_id: int, title: str, source_id: str = "",
                      source_url: str = "", confidence: float = 1.0) -> None:
        key = normalize_title(title)
        if not key:
            return
        now = time.time()
        self._conn.execute(
            """INSERT INTO alias(work_id,alias,alias_key,source_id,source_url,confidence,created_at)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(alias_key,work_id) DO UPDATE SET
                 alias=excluded.alias,
                 source_id=CASE WHEN excluded.source_id<>'' THEN excluded.source_id
                                ELSE alias.source_id END,
                 source_url=CASE WHEN excluded.source_url<>'' THEN excluded.source_url
                                 ELSE alias.source_url END,
                 confidence=MAX(alias.confidence, excluded.confidence)""",
            (work_id, title.strip() or key, key, source_id or "", source_url or "",
             float(confidence), now),
        )

    def resolve_title(self, title: str, source_id: str = "", source_url: str = "",
                      confidence: float = 1.0) -> int:
        """标题 -> work_id；确定匹配优先，找不到才建新作品。"""
        key = normalize_title(title)
        if not key:
            return 0
        with self._lock:
            row = self._conn.execute("SELECT id,title FROM work WHERE key=?", (key,)).fetchone()
            if not row:
                row = self._conn.execute(
                    "SELECT w.id,w.title FROM alias a JOIN work w ON w.id=a.work_id "
                    "WHERE a.alias_key=? ORDER BY a.confidence DESC,a.id ASC LIMIT 1",
                    (key,),
                ).fetchone()
            if row:
                wid = int(row["id"])
                self._ensure_alias(wid, title, source_id, source_url, confidence)
                self._conn.commit()
                return wid
            wid = self._ensure_work(title, key)
            self._ensure_alias(wid, title, source_id, source_url, confidence)
            self._conn.commit()
            return wid

    def bind_title(self, work_id: int, title: str, source_id: str = "",
                   source_url: str = "", confidence: float = 1.0) -> None:
        """把另一个标题绑定到已有作品（跨源出现的新叫法）。"""
        if not work_id:
            return
        with self._lock:
            self._ensure_alias(int(work_id), title, source_id, source_url, confidence)
            self._conn.execute("UPDATE work SET updated_at=? WHERE id=?", (time.time(), int(work_id)))
            self._conn.commit()

    def ensure_season(self, work_id: int, season_no: int, name: str = "") -> int:
        no = max(1, int(season_no or 1))
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM season WHERE work_id=? AND season_no=?", (int(work_id), no)
            ).fetchone()
            if row:
                if name:
                    self._conn.execute("UPDATE season SET name=? WHERE id=? AND name=''",
                                       (name, int(row["id"])))
                    self._conn.commit()
                return int(row["id"])
            cur = self._conn.execute(
                "INSERT INTO season(work_id,season_no,name,created_at) VALUES (?,?,?,?)",
                (int(work_id), no, name or "", time.time()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def ensure_episode(self, season_id: int, episode_no: int, name: str = "") -> int:
        no = max(1, int(episode_no or 1))
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM episode WHERE season_id=? AND episode_no=?", (int(season_id), no)
            ).fetchone()
            if row:
                if name:
                    self._conn.execute("UPDATE episode SET name=? WHERE id=? AND name=''",
                                       (name, int(row["id"])))
                    self._conn.commit()
                return int(row["id"])
            cur = self._conn.execute(
                "INSERT INTO episode(season_id,episode_no,name,created_at) VALUES (?,?,?,?)",
                (int(season_id), no, name or "", time.time()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def link_source(self, work_id: int, source_id: str, source_url: str,
                    title: str = "", season_no: int = 1) -> None:
        if not work_id or not source_id:
            return
        with self._lock:
            self._conn.execute(
                """INSERT INTO source_ref(work_id,source_id,source_url,title,season_no,updated_at)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(work_id,source_id,source_url) DO UPDATE SET
                     title=excluded.title, season_no=excluded.season_no,
                     updated_at=excluded.updated_at""",
                (int(work_id), source_id, source_url or "", title or "",
                 max(1, int(season_no or 1)), time.time()),
            )
            self._conn.commit()

    def bind_detail(self, detail: TitleDetail, source_id: str = "",
                    work_id: int = 0, confidence: float = 1.0) -> int:
        """把一份详情页挂到作品上；work_id=0 时按标题确定匹配/新建。"""
        if not detail or not detail.title:
            return 0
        wid = int(work_id or 0) or self.resolve_title(
            detail.title, source_id, detail.url or detail.page_url, confidence)
        if not wid:
            return 0
        url = detail.url or detail.page_url or ""
        now = time.time()
        with self._lock:
            self._ensure_alias(wid, detail.title, source_id, url, confidence)
            for code in product_code_aliases(detail.title):
                self._ensure_alias(wid, code, source_id, url, 1.0)
            for si, season in enumerate(detail.seasons, 1):
                sno = int(si)
                self._conn.execute(
                    """INSERT INTO season(work_id,season_no,name,created_at) VALUES (?,?,?,?)
                       ON CONFLICT(work_id,season_no) DO UPDATE SET
                         name=CASE WHEN season.name='' THEN excluded.name ELSE season.name END""",
                    (wid, sno, season.name or f"第 {sno} 季", now),
                )
                sid = int(self._conn.execute(
                    "SELECT id FROM season WHERE work_id=? AND season_no=?", (wid, sno)
                ).fetchone()["id"])
                for ei, ep in enumerate(season.episodes, 1):
                    self._conn.execute(
                        """INSERT INTO episode(season_id,episode_no,name,created_at)
                           VALUES (?,?,?,?)
                           ON CONFLICT(season_id,episode_no) DO UPDATE SET
                             name=CASE WHEN episode.name='' THEN excluded.name ELSE episode.name END""",
                        (sid, ei, ep.name or "", now),
                    )
                if season.url:
                    self.link_source(wid, source_id, season.url, detail.title, sno)
            self.link_source(wid, source_id, url, detail.title, 1)
            for preview in list(detail.previews or []):
                self._bind_asset_locked(preview, parent_work_id=wid, now=now)
            self._conn.execute("UPDATE work SET updated_at=? WHERE id=?", (now, wid))
            self._conn.commit()
        return wid

    def _bind_asset_locked(self, asset, parent_work_id: int = 0, now: float = 0.0) -> int:
        """预览/视频简介作为附属资产落库；不建 work，不占集号。"""
        source_id = str(getattr(asset, "source_id", "") or "")
        source_url = str(getattr(asset, "url", "") or "")
        if not source_id or not source_url:
            return 0
        role = str(getattr(asset, "asset_role", "") or "preview")
        code = str(getattr(asset, "product_code", "") or "") or product_code(
            str(getattr(asset, "title", "") or ""))
        cur = self._conn.execute(
            """INSERT INTO asset(work_id,parent_work_id,asset_role,source_id,source_url,
                                 title,product_code,duration_ms,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT(work_id,source_id,source_url,asset_role) DO UPDATE SET
                 parent_work_id=excluded.parent_work_id, title=excluded.title,
                 product_code=excluded.product_code, duration_ms=excluded.duration_ms,
                 updated_at=excluded.updated_at""",
            (int(parent_work_id or 0), int(parent_work_id or 0), role, source_id, source_url,
             str(getattr(asset, "title", "") or ""), code,
             int(getattr(asset, "duration_ms", 0) or 0), now or time.time()),
        )
        return int(cur.lastrowid or 0)

    def bind_preview(self, asset, parent_work_id: int = 0) -> int:
        """公开写入口：把一条预告挂到已有作品；parent_work_id 为 0 时只存资产。"""
        with self._lock:
            aid = self._bind_asset_locked(asset, parent_work_id=parent_work_id)
            self._conn.commit()
        return aid

    def previews_for(self, work_id: int) -> List[dict]:
        if not work_id:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM asset WHERE parent_work_id=? AND asset_role='preview' "
                "ORDER BY updated_at DESC,id DESC",
                (int(work_id),),
            ).fetchall()
        return [dict(r) for r in rows]

    def resolve_episode(self, title: str, season_no: int, episode_no: int,
                        source_id: str = "", source_url: str = "",
                        episode_name: str = "", work_id: int = 0) -> ContentRef:
        wid = int(work_id or 0) or self.resolve_title(title, source_id, source_url)
        if not wid:
            return ContentRef(0, "", 0, max(1, int(season_no)), 0, max(1, int(episode_no)))
        with self._lock:
            sid = self.ensure_season(wid, int(season_no))
            eid = self.ensure_episode(sid, int(episode_no), episode_name)
            if source_id and source_url:
                self.link_source(wid, source_id, source_url, title, int(season_no))
            title_ = self.work_title(wid)
        return ContentRef(wid, title_, sid, max(1, int(season_no)), eid,
                          max(1, int(episode_no)))

    def find_episode(self, title: str, season_no: int, episode_no: int) -> Optional[ContentRef]:
        wid = self.match_title(title)
        if not wid:
            return None
        with self._lock:
            row = self._conn.execute(
                """SELECT s.id AS season_id, e.id AS episode_id
                   FROM season s JOIN episode e ON e.season_id=s.id
                   WHERE s.work_id=? AND s.season_no=? AND e.episode_no=?""",
                (wid, max(1, int(season_no)), max(1, int(episode_no))),
            ).fetchone()
            if not row:
                return None
            return ContentRef(wid, self.work_title(wid), int(row["season_id"]),
                              max(1, int(season_no)), int(row["episode_id"]),
                              max(1, int(episode_no)))

    # ------------------------------------------------------------ 合并 / 拆分
    def aliases(self, work_id: int) -> List[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM alias WHERE work_id=? ORDER BY confidence DESC,id ASC",
                (int(work_id),),
            ).fetchall()
        return [dict(r) for r in rows]

    def merge_works(self, source_id: int, target_id: int) -> int:
        """把 source 作品并入 target；历史进度由调用方按 work_id 迁移。"""
        src, dst = int(source_id), int(target_id)
        if not src or not dst or src == dst:
            return dst
        with self._lock:
            if not self.work(dst) or not self.work(src):
                return dst
            for row in self._conn.execute("SELECT * FROM alias WHERE work_id=?", (src,)).fetchall():
                self._ensure_alias(dst, str(row["alias"]), str(row["source_id"] or ""),
                                   str(row["source_url"] or ""), float(row["confidence"] or 1.0))
            for row in self._conn.execute("SELECT * FROM season WHERE work_id=?", (src,)).fetchall():
                same = self._conn.execute(
                    "SELECT id FROM season WHERE work_id=? AND season_no=?",
                    (dst, int(row["season_no"]))).fetchone()
                if same:
                    for ep in self._conn.execute(
                            "SELECT * FROM episode WHERE season_id=?", (int(row["id"]),)).fetchall():
                        self.ensure_episode(int(same["id"]), int(ep["episode_no"]),
                                            str(ep["name"] or ""))
                    self._conn.execute("DELETE FROM season WHERE id=?", (int(row["id"]),))
                else:
                    self._conn.execute("UPDATE season SET work_id=? WHERE id=?", (dst, int(row["id"])))
            self._conn.execute(
                """INSERT OR IGNORE INTO source_ref(work_id,source_id,source_url,title,season_no,updated_at)
                   SELECT ?,source_id,source_url,title,season_no,? FROM source_ref WHERE work_id=?""",
                (dst, time.time(), src))
            self._conn.execute("DELETE FROM source_ref WHERE work_id=?", (src,))
            self._conn.execute("DELETE FROM alias WHERE work_id=?", (src,))
            self._conn.execute(
                "UPDATE asset SET work_id=?, parent_work_id=? WHERE work_id=? OR parent_work_id=?",
                (dst, dst, src, src))
            self._conn.execute("DELETE FROM work WHERE id=?", (src,))
            self._conn.execute("UPDATE work SET updated_at=? WHERE id=?", (time.time(), dst))
            self._conn.commit()
        return dst

    def stats(self) -> Dict[str, int]:
        with self._lock:
            out = {}
            for name in ("work", "season", "episode", "alias", "source_ref", "asset"):
                out[name] = int(self._conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0])
        return out

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass
