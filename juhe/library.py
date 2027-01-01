"""本地片库：扫描下载目录，并把追更管家的成片按剧集聚合。"""

from __future__ import annotations

import datetime
import glob
import json
import os
import re
from typing import Dict, List, Optional

from .config import CONTENT_FILE
from .content import ContentStore, normalize_title

VIDEO_EXT = (".mp4", ".mkv", ".ts", ".mov", ".m4v", ".webm", ".avi")

_SEASON_RE = re.compile(r"(?:第\s*([一二三四五六七八九十\d]+)\s*季|(?<![A-Za-z])S(\d{1,2})(?!\d))", re.I)
_EP_RE = re.compile(r"(?:第\s*(\d{1,4})\s*[集话]|(?:EP|E)\s*(\d{1,4})(?!\d)|[-_\s](\d{1,4})(?=\s*$))", re.I)
_RANGE_RE = re.compile(r"^(?P<title>.+?)[\s._-]*(?:第)?(?P<a>\d{1,4})\s*[-~至]\s*(?P<b>\d{1,4})\s*(?:集|话)?$")
_TAG_RE = re.compile(r"[\[【（(][^\]】）)]*[\]】）)]")
_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _int(text: str) -> int:
    text = (text or "").strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    if text == "十":
        return 10
    if text.startswith("十"):
        return 10 + _CN_NUM.get(text[1:], 0)
    if text.endswith("十"):
        return _CN_NUM.get(text[:-1], 0) * 10
    if "十" in text:
        a, _, b = text.partition("十")
        return _CN_NUM.get(a, 0) * 10 + _CN_NUM.get(b, 0)
    return _CN_NUM.get(text, 0)


def parse_filename(name: str) -> Dict[str, object]:
    """从文件名解析剧名/季/集，解析不出集数时 episode=0。"""
    stem = os.path.splitext(os.path.basename(name))[0]
    stem = _TAG_RE.sub(" ", stem).strip()
    work = stem
    title = stem
    season = 1
    episode = 0
    end = 0

    m = _SEASON_RE.search(work)
    if m:
        season = _int(m.group(1) or m.group(2)) or 1
        work = (work[:m.start()] + " " + work[m.end():]).strip(" -_.")

    r = _RANGE_RE.match(work)
    if r:
        a, b = int(r.group("a")), int(r.group("b"))
        if 0 < a <= b <= 2000:
            title = r.group("title").strip(" -_.")
            episode, end = a, b

    if not episode:
        eps = list(_EP_RE.finditer(work))
        if eps:
            m = eps[-1]
            num = int(m.group(1) or m.group(2) or m.group(3) or 0)
            if 0 < num <= 2000:
                episode = end = num
                title = work[:m.start()].strip(" -_.")
    title = re.sub(r"\s+", " ", title).strip(" -_.")
    return {"title": title or stem, "season": max(1, season), "episode": episode, "end": end}


def episode_inventory(row: dict) -> Dict[str, object]:
    """把一行片库拆成 1..最大集 的集图，供片库剧集总览使用。

    ``merged`` 成片视为整段 1..N 都在；普通下载文件按文件名区间展开
    （如 ``剧-1-20`` 覆盖 1..20）。最大集取本地与源最新的较大值，
    因而“源有 10 集、本地只有 1/3 集”时能直接看出 2、4..10 缺。
    """
    files = [f for f in (row.get("files") or []) if isinstance(f, dict)]
    if not files and row.get("path"):
        files = [{"role": "merged", "episode": int(row.get("latest_local") or 0),
                  "path": str(row.get("path") or ""),
                  "name": os.path.basename(str(row.get("path") or ""))}]
    max_episode = max(int(row.get("latest_local") or 0),
                      int(row.get("latest_source") or 0))
    present: set[int] = set()
    paths: Dict[int, str] = {}

    for item in files:
        path = str(item.get("path") or "")
        episode = int(item.get("episode") or 0)
        meta = parse_filename(str(item.get("name") or ""))
        start = int(meta.get("episode") or episode or 0)
        end = int(meta.get("end") or start or 0)
        if item.get("role") == "merged":
            start, end = 1, max(start, end, episode)
        if start <= 0:
            continue
        for number in range(start, max(start, end) + 1):
            present.add(number)
            if path:
                paths.setdefault(number, path)

    if max_episode <= 0:
        max_episode = max(present or [0])
    present = {n for n in present if 1 <= n <= max_episode}
    missing = [n for n in range(1, max_episode + 1) if n not in present]
    return {
        "max_episode": max_episode,
        "present": sorted(present),
        "missing": missing,
        "present_count": len(present),
        "paths": paths,
    }


def _clean_item_title(title: str, season: int) -> tuple[str, int]:
    """追更清单里的剧名可能带“第二季”，统一剥掉，保证和下载文件能合并。"""
    m = _SEASON_RE.search(title)
    if m:
        parsed = _int(m.group(1) or m.group(2)) or season
        title = (title[:m.start()] + " " + title[m.end():]).strip(" -_.")
        season = parsed
    return re.sub(r"\s+", " ", title).strip(" -_.") or title, max(1, int(season or 1))


def scan(out_dir: str) -> List[Dict[str, object]]:
    rows: List[Dict[str, object]] = []
    if not os.path.isdir(out_dir):
        return rows
    for root, _dirs, files in os.walk(out_dir):
        if ".juhe_parts" in root:
            continue
        for name in files:
            if not name.lower().endswith(VIDEO_EXT):
                continue
            path = os.path.join(root, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            meta = parse_filename(name)
            rows.append({
                "name": name,
                "path": path,
                "size": st.st_size,
                "mtime": st.st_mtime,
                "time_text": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "folder": os.path.basename(root) if root != out_dir else "",
                "title": meta["title"],
                "season": meta["season"],
                "episode": meta["episode"],
                "end": meta["end"],
            })
    rows.sort(key=lambda r: float(r["mtime"] or 0), reverse=True)
    return rows


def find_updater_dir() -> str:
    """找追更管家工程目录；只读它的 watchlist/check_cache，不写。"""
    env = os.environ.get("JUHE_UPDATER_DIR", "").strip()
    cands: List[str] = [env] if env else []
    home = os.path.expanduser("~")
    cands += [
        os.path.join(home, "Doubao", "chats", "*", "*", "视频追更管家"),
        r"D:\tools\video-updater",
        r"D:\tools\视频追更管家",
        r"C:\tools\video-updater",
        r"C:\tools\视频追更管家",
    ]
    seen = set()
    for pattern in cands:
        found = []
        for path in glob.glob(pattern):
            path = os.path.abspath(path)
            if path in seen:
                continue
            seen.add(path)
            if os.path.isfile(os.path.join(path, "watchlist.json")):
                found.append(path)
        if found:
            found.sort(key=lambda p: os.path.getmtime(os.path.join(p, "watchlist.json")),
                       reverse=True)
            return found[0]
    return ""


def _read_json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def _updater_items(root: str) -> tuple[List[dict], Dict[str, dict]]:
    if not root:
        return [], {}
    cfg = _read_json(os.path.join(root, "watchlist.json"), {})
    items = cfg.get("items") if isinstance(cfg, dict) else None
    if isinstance(items, dict):
        items = list(items.values())
    cache = _read_json(os.path.join(root, "check_cache.json"), {})
    cache_map: Dict[str, dict] = {}
    if isinstance(cache, dict):
        for key, val in (cache.get("items") or {}).items():
            if isinstance(val, dict):
                item_id = str(key).split("|", 1)[0]
                cache_map[item_id] = val
    return list(items or []), cache_map


def _add_file(bucket: Dict[tuple, dict], title: str, season: int, path: str,
              episode: int = 0, role: str = "download", content: Optional[ContentStore] = None,
              **extra) -> None:
    wid = content.resolve_title(title) if content is not None else 0
    season_no = max(1, int(season or 1))
    if content is not None and wid:
        content.ensure_season(wid, season_no)
    key = (wid or normalize_title(title), season_no)
    row = bucket.get(key)
    if row is None:
        row = {"key": key, "work_id": wid, "title": title,
               "season": season_no,
               "files": [], "latest_local": 0, "latest_source": 0,
               "source_url": "", "source_id": "", "updater": False,
               "enabled": True, "origin": ""}
        bucket[key] = row
    try:
        st = os.stat(path)
        size, mtime = st.st_size, st.st_mtime
    except OSError:
        size, mtime = int(extra.get("size") or 0), float(extra.get("mtime") or 0)
    entry = {"path": path, "name": os.path.basename(path), "size": size,
             "mtime": mtime, "episode": int(episode or 0), "role": role}
    if not any(f["path"] == path for f in row["files"]):
        row["files"].append(entry)
    row["latest_local"] = max(int(row["latest_local"]), int(episode or 0),
                              int(extra.get("have_upto") or 0))
    row["latest_source"] = max(int(row["latest_source"]), int(extra.get("latest_source") or 0))
    if extra.get("source_url"):
        row["source_url"] = str(extra["source_url"])
    if extra.get("source_id"):
        row["source_id"] = str(extra["source_id"])
    if extra.get("updater"):
        row["updater"] = True
    if extra.get("origin"):
        row["origin"] = str(extra["origin"])
    if extra.get("enabled") is not None:
        row["enabled"] = bool(extra["enabled"])


def scan_series(out_dir: str, updater_dir: str = "",
                content: Optional[ContentStore] = None) -> List[Dict[str, object]]:
    """把下载目录与追更管家成片合并成「一部剧一行」的剧集化片库。"""
    if content is not None:
        return _scan_series(out_dir, updater_dir, content)
    store = ContentStore(CONTENT_FILE)
    try:
        return _scan_series(out_dir, updater_dir, store)
    finally:
        store.close()


def _scan_series(out_dir: str, updater_dir: str,
                 store: ContentStore) -> List[Dict[str, object]]:
    bucket: Dict[tuple, dict] = {}

    # 1) 追更管家清单：成片文件 + 本地/源最新集
    root = updater_dir or find_updater_dir()
    items, cache_map = _updater_items(root)
    for item in items:
        title = str(item.get("name") or "").strip()
        if not title:
            continue
        season = int(item.get("season") or 1)
        title, season = _clean_item_title(title, season)
        merged = str(item.get("merged_file") or "").strip()
        have = int(item.get("have_upto") or 0)
        cache = cache_map.get(str(item.get("id") or ""), {})
        latest = int(cache.get("latest") or 0)
        origin = "追更管家" + ("" if item.get("enabled", True) else "（停用）")
        if merged and os.path.isfile(merged):
            _add_file(bucket, title, season, merged, episode=have, role="merged",
                      have_upto=have, latest_source=latest,
                      source_url=str(item.get("url") or ""),
                      source_id=str(item.get("source_id") or ""),
                      updater=True, origin=origin,
                      enabled=bool(item.get("enabled", True)), content=store)
        else:
            # 没有成片也保留条目，便于看到「有追更但本地没有文件」
            _add_file(bucket, title, season, "", episode=have, role="missing",
                      have_upto=have, latest_source=latest,
                      source_url=str(item.get("url") or ""),
                      source_id=str(item.get("source_id") or ""),
                      updater=True, origin=origin,
                      enabled=bool(item.get("enabled", True)), content=store)

    # 2) 下载目录：按文件名解析剧名/季/集，补到同一部剧
    known_paths = {str(f["path"]) for row in bucket.values() for f in row["files"] if f.get("path")}
    for row in scan(out_dir):
        path = str(row["path"])
        if path in known_paths:
            continue
        title = str(row.get("title") or os.path.splitext(str(row["name"]))[0])
        season = int(row.get("season") or 1)
        episode = int(row.get("end") or row.get("episode") or 0)
        _add_file(bucket, title, season, path, episode=episode, role="download",
                  origin="下载", content=store)

    rows: List[Dict[str, object]] = []
    for row in bucket.values():
        wid = int(row.get("work_id") or 0)
        if wid:
            row["title"] = store.work_title(wid) or row["title"]
        files = [f for f in row["files"] if f.get("path")]
        files.sort(key=lambda f: (int(f.get("episode") or 0), float(f.get("mtime") or 0)), reverse=True)
        merged_files = [f for f in files if f.get("role") == "merged"]
        primary = merged_files[0] if merged_files else (files[0] if files else None)
        row["files"] = files
        row["path"] = primary["path"] if primary else ""
        row["name"] = primary["name"] if primary else ""
        row["folder"] = os.path.dirname(row["path"]) if row.get("path") else ""
        row["size"] = sum(int(f.get("size") or 0) for f in files)
        row["mtime"] = max([float(f.get("mtime") or 0) for f in files] or [0])
        row["time_text"] = (datetime.datetime.fromtimestamp(float(row["mtime"]))
                            .strftime("%Y-%m-%d %H:%M") if row["mtime"] else "")
        if row.get("updater") and any(f.get("role") == "download" for f in files):
            row["origin"] = "追更管家 + 下载"
        rows.append(row)
    rows.sort(key=lambda r: (float(r.get("mtime") or 0), str(r.get("title") or "")), reverse=True)
    return rows
