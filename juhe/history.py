"""播放进度与继续观看。

进度挂在统一内容图谱的 `work/season/episode` 上，不再只靠标题字符串。
旧版 `juhe_history.db` 会在启动时自动补齐 work_id，并把 key 迁移成
`w<work>|s<season>|e<episode>`，旧记录不会丢。
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .config import CONTENT_FILE, HISTORY_FILE
from .content import ContentStore, episode_key, normalize_title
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
    updated_at REAL DEFAULT 0,
    work_id INTEGER DEFAULT 0,
    season_id INTEGER DEFAULT 0,
    episode_id INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_progress_updated ON progress(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_progress_title ON progress(title_key);
"""


def content_key(title: str, season_no: int, episode_no: int) -> str:
    """兼容旧调用：仅用于展示/迁移，不再作为新记录的稳定主键。"""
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
    work_id: int = 0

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
    def __init__(self, path: Optional[str] = None,
                 content: Optional[ContentStore] = None) -> None:
        self.path = path or HISTORY_FILE
        if self.path != ":memory:":
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        self.content = content or ContentStore(self._content_path(self.path))
        self._lock = threading.RLock()
        with self._db() as conn:
            conn.executescript(_SCHEMA)
            self._migrate(conn)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_progress_work ON progress(work_id)")
            conn.commit()

    def close(self) -> None:
        self.content.close()

    @staticmethod
    def _content_path(history_path: str) -> str:
        if history_path == ":memory:":
            return ":memory:"
        if os.path.abspath(history_path) == os.path.abspath(HISTORY_FILE):
            return CONTENT_FILE
        base, _ext = os.path.splitext(history_path)
        return base + "_content.db"

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    @contextmanager
    def _db(self):
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    def _migrate(self, conn: sqlite3.Connection) -> None:
        """给旧表补列，并把旧 key 迁到内容图谱的 work/season/episode。"""
        cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(progress)").fetchall()}
        for name, ddl in (
            ("work_id", "INTEGER DEFAULT 0"),
            ("season_id", "INTEGER DEFAULT 0"),
            ("episode_id", "INTEGER DEFAULT 0"),
        ):
            if name not in cols:
                conn.execute(f"ALTER TABLE progress ADD COLUMN {name} {ddl}")
        rows = conn.execute("SELECT * FROM progress ORDER BY updated_at ASC").fetchall()
        changed = False
        for row in rows:
            try:
                wid = int(row["work_id"] or 0)
                season_no = max(1, int(row["season_no"] or 1))
                episode_no = max(1, int(row["episode_no"] or 1))
                if not wid:
                    ref = self.content.resolve_episode(
                        str(row["title"] or ""), season_no, episode_no,
                        str(row["source_id"] or ""), str(row["detail_url"] or ""),
                        str(row["episode_name"] or ""),
                    )
                    wid, sid, eid = ref.work_id, ref.season_id, ref.episode_id
                else:
                    ref = self.content.resolve_episode(
                        str(row["title"] or ""), season_no, episode_no,
                        str(row["source_id"] or ""), str(row["detail_url"] or ""),
                        str(row["episode_name"] or ""), work_id=wid,
                    )
                    wid, sid, eid = ref.work_id, ref.season_id, ref.episode_id
                if not wid:
                    continue
                new_key = episode_key(wid, season_no, episode_no)
                old_key = str(row["key"])
                if new_key != old_key:
                    other = conn.execute(
                        "SELECT key,updated_at FROM progress WHERE key=?", (new_key,)
                    ).fetchone()
                    if other is not None:
                        if float(other["updated_at"] or 0) >= float(row["updated_at"] or 0):
                            conn.execute("DELETE FROM progress WHERE key=?", (old_key,))
                            changed = True
                            continue
                        conn.execute("DELETE FROM progress WHERE key=?", (new_key,))
                conn.execute(
                    """UPDATE progress SET key=?,title_key=?,work_id=?,season_id=?,episode_id=?
                       WHERE key=?""",
                    (new_key, normalize_title(str(row["title"] or "")), wid, sid, eid, old_key),
                )
                changed = True
            except Exception:  # noqa: BLE001
                continue
        if changed:
            conn.commit()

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
        sid = source_id or detail.source_id
        url = detail.url or detail.page_url or ""
        try:
            wid = self.content.bind_detail(detail, sid)
            ref = self.content.resolve_episode(
                title, season_no, episode_no, sid, ep.url or url, ep.name or "",
                work_id=wid,
            )
        except Exception:  # noqa: BLE001
            return None
        if not ref.work_id:
            return None
        key = ref.key
        title_key = normalize_title(title)
        now = time.time()
        with self._lock, self._db() as conn:
            conn.execute(
                """INSERT INTO progress
                   (key,title_key,title,cover,source_id,source_name,detail_url,episode_url,
                    season_no,season_name,episode_no,episode_name,episode_index,
                    position_ms,duration_ms,finished,updated_at,work_id,season_id,episode_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(key) DO UPDATE SET
                     title_key=excluded.title_key, title=excluded.title, cover=excluded.cover,
                     source_id=excluded.source_id, source_name=excluded.source_name,
                     detail_url=excluded.detail_url, episode_url=excluded.episode_url,
                     season_no=excluded.season_no, season_name=excluded.season_name,
                     episode_no=excluded.episode_no, episode_name=excluded.episode_name,
                     episode_index=excluded.episode_index, position_ms=excluded.position_ms,
                     duration_ms=excluded.duration_ms, finished=excluded.finished,
                     updated_at=excluded.updated_at, work_id=excluded.work_id,
                     season_id=excluded.season_id, episode_id=excluded.episode_id
                """,
                (key, title_key, title, detail.cover or "", sid,
                 detail.source_name or "", url, ep.url or "", season_no, season_name,
                 episode_no, ep.name or "", int(episode_index), pos, int(duration_ms),
                 finished, now, ref.work_id, ref.season_id, ref.episode_id),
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
        ref = self.content.find_episode(title, season_no, episode_no)
        with self._lock, self._db() as conn:
            row = None
            if ref:
                row = conn.execute(
                    "SELECT position_ms,duration_ms,finished FROM progress "
                    "WHERE work_id=? AND season_no=? AND episode_no=?",
                    (ref.work_id, season_no, episode_no),
                ).fetchone()
            if row is None:
                # 迁移失败/旧库只读时仍按旧 key 兜底，不能把历史记录弄丢。
                row = conn.execute(
                    "SELECT position_ms,duration_ms,finished FROM progress WHERE key=?",
                    (content_key(title, season_no, episode_no),),
                ).fetchone()
        if not row or not row["duration_ms"]:
            return 0
        pos, dur = int(row["position_ms"] or 0), int(row["duration_ms"] or 0)
        if row["finished"] or pos < 3000 or (dur and pos >= dur * 0.95):
            return 0
        return pos

    def _work_for(self, detail: TitleDetail) -> int:
        if not detail:
            return 0
        wid = self.content.match_title(detail.title)
        if wid:
            return wid
        try:
            return self.content.resolve_title(
                detail.title, detail.source_id or "",
                detail.url or detail.page_url or "",
            )
        except Exception:  # noqa: BLE001
            return 0

    def for_detail(self, detail: TitleDetail) -> Dict[Tuple[int, int], dict]:
        if not detail:
            return {}
        wid = self._work_for(detail)
        if not wid:
            return {}
        with self._lock, self._db() as conn:
            rows = conn.execute(
                "SELECT season_no,episode_no,position_ms,duration_ms,finished "
                "FROM progress WHERE work_id=?",
                (wid,),
            ).fetchall()
            if not rows:
                rows = conn.execute(
                    "SELECT season_no,episode_no,position_ms,duration_ms,finished "
                    "FROM progress WHERE title_key=?",
                    (normalize_title(detail.title),),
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
        wid = self._work_for(detail)
        if not wid:
            return None
        with self._lock, self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM progress WHERE work_id=? ORDER BY updated_at DESC",
                (wid,),
            ).fetchall()
            if not rows:
                rows = conn.execute(
                    "SELECT * FROM progress WHERE title_key=? ORDER BY updated_at DESC",
                    (normalize_title(detail.title),),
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
            work_id=int(chosen["work_id"] or 0),
        )

    def recent(self, limit: int = 8) -> List[HistoryEntry]:
        """同一部剧只保留最近一条未看完；已看完的集不进入继续观看。"""
        with self._lock, self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM progress ORDER BY updated_at DESC LIMIT 300"
            ).fetchall()
        seen = set()
        out: List[HistoryEntry] = []
        for row in rows:
            identity = int(row["work_id"] or 0) or str(row["title_key"] or "")
            if identity in seen:
                continue
            pos, dur = int(row["position_ms"] or 0), int(row["duration_ms"] or 0)
            if row["finished"] or dur <= 0 or pos < 3000 or pos >= dur * 0.95:
                continue
            seen.add(identity)
            out.append(HistoryEntry(
                key=str(row["key"]), title=str(row["title"]), cover=str(row["cover"] or ""),
                source_id=str(row["source_id"] or ""), source_name=str(row["source_name"] or ""),
                detail_url=str(row["detail_url"] or ""), episode_url=str(row["episode_url"] or ""),
                season_no=int(row["season_no"] or 1), season_name=str(row["season_name"] or ""),
                episode_no=int(row["episode_no"] or 1), episode_name=str(row["episode_name"] or ""),
                episode_index=int(row["episode_index"] or 0),
                position_ms=pos, duration_ms=dur, finished=bool(row["finished"]),
                updated_at=float(row["updated_at"] or 0), work_id=int(row["work_id"] or 0),
            ))
            if len(out) >= limit:
                break
        return out

    def clear(self) -> None:
        with self._lock, self._db() as conn:
            conn.execute("DELETE FROM progress")
            conn.commit()


__all__ = [
    "ContentStore", "HistoryEntry", "HistoryStore", "content_key", "episode_key",
    "format_clock", "normalize_title",
]


