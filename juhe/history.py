"""播放进度与继续观看。

统一内容键 = 规范化剧名 + 季序号 + 季内集序号。在线片源和本地片库后续都挂到
同一个键上，换源/下载不会产生新的观看记录。
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .config import HISTORY_FILE
from .domain import TitleDetail

_SCHEMA = """
CREATE TABLE IF NOT EXISTS progress (
    key TEXT PRIMARY KEY,
    title_key TEXT NOT NULL,
    title TEXT NOT NULL,
    cover TEXT DEFAULT '',
    source_id TEXT DEFAULT '',
    source_name TEXT DEFAULT '',
    detail_url TEXT DEFAULT '',
    episode_url TEXT DEFAULT '',
    season_no INTEGER DEFAULT 1,
    season_name TEXT DEFAULT '',
    episode_no INTEGER DEFAULT 1,
    episode_name TEXT DEFAULT '',
    episode_index INTEGER DEFAULT 0,
    position_ms INTEGER DEFAULT 0,
    duration_ms INTEGER DEFAULT 0,
    finished INTEGER DEFAULT 0,
    updated_at REAL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_progress_updated ON progress(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_progress_title ON progress(title_key);
"""


def normalize_title(title: str) -> str:
    """只保留字母数字和汉字，避免全半角/标点差异把同一部剧拆成两条记录。"""
    return "".join(ch.lower() for ch in (title or "") if ch.isalnum())


def content_key(title: str, season_no: int, episode_no: int) -> str:
    return f"{normalize_title(title)}|{max(1, int(season_no))}|{max(1, int(episode_no))}"


def _fmt_clock(ms: int) -> str:
    sec = max(0, int(ms) // 1000)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def format_clock(ms: int) -> str:
    return _fmt_clock(ms)


@dataclass
class HistoryEntry:
    key: str
    title: str
    cover: str
    source_id: str
    source_name: str
    detail_url: str
    episode_url: str
    season_no: int
    season_name: str
    episode_no: int
    episode_name: str
    episode_index: int
    position_ms: int
    duration_ms: int
    finished: bool
    updated_at: float

    @property
    def progress(self) -> float:
        if self.duration_ms <= 0:
            return 0.0
        return max(0.0, min(1.0, self.position_ms / self.duration_ms))

    @property
    def progress_text(self) -> str:
        if self.duration_ms <= 0:
            return "已看 0%"
        return f"已看 {round(self.progress * 100)}% · {_fmt_clock(self.position_ms)}"

    @property
    def episode_text(self) -> str:
        name = (self.episode_name or "").strip()
        prefix = f"第 {self.episode_no} 集"
        if name and name != prefix and not re.fullmatch(r"第?\s*\d+\s*集?", name):
            return f"{prefix} · {name}"
        return prefix


class HistoryStore:
    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or HISTORY_FILE
        self._lock = threading.RLock()
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _locate(detail: TitleDetail, episode_index: int
                ) -> Tuple[int, int, object, str, str]:
        """把扁平集索引映射成 (季序号, 季内集序号, Episode, 季名, 剧名)。"""
        flat = 0
        for si, season in enumerate(detail.seasons, 1):
            for ei, ep in enumerate(season.episodes, 1):
                if flat == episode_index:
                    return si, ei, ep, season.name or f"第 {si} 季", detail.title
                flat += 1
        episodes = detail.all_episodes
        if not episodes:
            raise ValueError("没有可记录的剧集")
        idx = max(0, min(int(episode_index), len(episodes) - 1))
        flat = 0
        for si, season in enumerate(detail.seasons, 1):
            for ei, ep in enumerate(season.episodes, 1):
                if flat == idx:
                    return si, ei, ep, season.name or f"第 {si} 季", detail.title
                flat += 1
        raise ValueError("集索引超出范围")

    def save(self, detail: TitleDetail, source_id: str, episode_index: int,
             position_ms: int, duration_ms: int) -> Optional[str]:
        if not detail or not detail.title or duration_ms <= 0:
            return None
        try:
            season_no, episode_no, ep, season_name, title = self._locate(detail, episode_index)
        except Exception:
            return None
        pos = max(0, min(int(position_ms), int(duration_ms)))
        finished = 1 if duration_ms > 0 and pos >= duration_ms * 0.95 else 0
        key = content_key(title, season_no, episode_no)
        title_key = normalize_title(title)
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO progress
                   (key,title_key,title,cover,source_id,source_name,detail_url,episode_url,
                    season_no,season_name,episode_no,episode_name,episode_index,
                    position_ms,duration_ms,finished,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(key) DO UPDATE SET
                     title_key=excluded.title_key, title=excluded.title, cover=excluded.cover,
                     source_id=excluded.source_id, source_name=excluded.source_name,
                     detail_url=excluded.detail_url, episode_url=excluded.episode_url,
                     season_no=excluded.season_no, season_name=excluded.season_name,
                     episode_no=excluded.episode_no, episode_name=excluded.episode_name,
                     episode_index=excluded.episode_index, position_ms=excluded.position_ms,
                     duration_ms=excluded.duration_ms, finished=excluded.finished,
                     updated_at=excluded.updated_at
                """,
                (key, title_key, title, detail.cover or "", source_id or detail.source_id,
                 detail.source_name or "", detail.url or detail.page_url or "",
                 ep.url or "", season_no, season_name, episode_no, ep.name or "",
                 int(episode_index), pos, int(duration_ms), finished, now),
            )
            conn.commit()
        return key

    def resume_position(self, detail: TitleDetail, source_id: str,
                        episode_index: int) -> int:
        if not detail:
            return 0
        try:
            season_no, episode_no, _ep, _sn, title = self._locate(detail, episode_index)
        except Exception:
            return 0
        key = content_key(title, season_no, episode_no)
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT position_ms,duration_ms,finished FROM progress WHERE key=?",
                (key,),
            ).fetchone()
        if not row or not row["duration_ms"]:
            return 0
        pos, dur = int(row["position_ms"] or 0), int(row["duration_ms"] or 0)
        if row["finished"] or pos < 3000 or (dur and pos >= dur * 0.95):
            return 0
        return pos

    def for_detail(self, detail: TitleDetail) -> Dict[Tuple[int, int], dict]:
        if not detail:
            return {}
        title_key = normalize_title(detail.title)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT season_no,episode_no,position_ms,duration_ms,finished "
                "FROM progress WHERE title_key=?",
                (title_key,),
            ).fetchall()
        out: Dict[Tuple[int, int], dict] = {}
        for row in rows:
            out[(int(row["season_no"]), int(row["episode_no"]))] = {
                "position_ms": int(row["position_ms"] or 0),
                "duration_ms": int(row["duration_ms"] or 0),
                "finished": bool(row["finished"]),
            }
        return out

    def latest_for_detail(self, detail: TitleDetail) -> Optional[HistoryEntry]:
        """详情页用：优先返回最近一条未看完记录；都看完时返回最后一条。"""
        if not detail:
            return None
        title_key = normalize_title(detail.title)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM progress WHERE title_key=? ORDER BY updated_at DESC",
                (title_key,),
            ).fetchall()
        if not rows:
            return None
        chosen = rows[0]
        for row in rows:
            pos, dur = int(row["position_ms"] or 0), int(row["duration_ms"] or 0)
            if not row["finished"] and dur > 0 and 3000 <= pos < dur * 0.95:
                chosen = row
                break
        return HistoryEntry(
            key=str(chosen["key"]), title=str(chosen["title"]),
            cover=str(chosen["cover"] or ""),
            source_id=str(chosen["source_id"] or ""),
            source_name=str(chosen["source_name"] or ""),
            detail_url=str(chosen["detail_url"] or ""),
            episode_url=str(chosen["episode_url"] or ""),
            season_no=int(chosen["season_no"] or 1),
            season_name=str(chosen["season_name"] or ""),
            episode_no=int(chosen["episode_no"] or 1),
            episode_name=str(chosen["episode_name"] or ""),
            episode_index=int(chosen["episode_index"] or 0),
            position_ms=int(chosen["position_ms"] or 0),
            duration_ms=int(chosen["duration_ms"] or 0),
            finished=bool(chosen["finished"]), updated_at=float(chosen["updated_at"] or 0),
        )

    def recent(self, limit: int = 8) -> List[HistoryEntry]:
        """同一部剧只保留最近一条未看完；已看完的集不进入继续观看。"""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM progress ORDER BY updated_at DESC LIMIT 300"
            ).fetchall()
        seen = set()
        out: List[HistoryEntry] = []
        for row in rows:
            title_key = str(row["title_key"] or "")
            if title_key in seen:
                continue
            pos, dur = int(row["position_ms"] or 0), int(row["duration_ms"] or 0)
            if row["finished"] or dur <= 0 or pos < 3000 or pos >= dur * 0.95:
                continue
            seen.add(title_key)
            out.append(HistoryEntry(
                key=str(row["key"]), title=str(row["title"]), cover=str(row["cover"] or ""),
                source_id=str(row["source_id"] or ""), source_name=str(row["source_name"] or ""),
                detail_url=str(row["detail_url"] or ""), episode_url=str(row["episode_url"] or ""),
                season_no=int(row["season_no"] or 1), season_name=str(row["season_name"] or ""),
                episode_no=int(row["episode_no"] or 1), episode_name=str(row["episode_name"] or ""),
                episode_index=int(row["episode_index"] or 0),
                position_ms=pos, duration_ms=dur, finished=bool(row["finished"]),
                updated_at=float(row["updated_at"] or 0),
            ))
            if len(out) >= limit:
                break
        return out

    def clear(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM progress")
            conn.commit()
