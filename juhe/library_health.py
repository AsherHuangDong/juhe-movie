"""片库健康：只读文件体检、探针缓存与内容护照数据。

这一层不修改、不删除任何媒体文件；它只回答三个问题：
1. 这个文件现在还能不能读？
2. 它的时长/分辨率/音轨是否像它声称的那一集？
3. 同一部剧里有没有明显的重复、缺口或异常版本？
"""

from __future__ import annotations

import concurrent.futures
import csv
import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from .config import LIBRARY_HEALTH_FILE
from .library import parse_filename

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_RANK = {"error": 0, "warn": 1, "info": 2}
_SEV_TEXT = {"error": "错误", "warn": "待确认", "info": "提示"}


def _claimed_height(name: str) -> int:
    """文件名自称的清晰度；只用于判断“标称高清但实际不够”。"""
    low = name.lower()
    if re.search(r"(2160p|4k|8k|uhd)", low):
        return 2160
    if "1080p" in low:
        return 1080
    if "720p" in low:
        return 720
    if "蓝光" in name or "高清" in name:
        return 720
    return 0


def _read_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def ffprobe_path() -> str:
    """与 ffmpeg 同目录优先（9.1），找不到再回退 PATH。"""
    try:
        from .downloads import ffmpeg_path

        ffmpeg = ffmpeg_path()
        if ffmpeg:
            cand = os.path.join(os.path.dirname(ffmpeg), "ffprobe.exe")
            if os.path.isfile(cand):
                return cand
    except Exception:  # noqa: BLE001
        pass
    for cand in (r"D:\ffmpeg-9.1-full_build\bin\ffprobe.exe",
                 r"D:\ffmpeg-8.0.1-full_build\bin\ffprobe.exe"):
        if os.path.isfile(cand):
            return cand
    return shutil.which("ffprobe") or ""


def probe_file(path: str) -> dict:
    """用 ffprobe 读文件头；不启动控制台窗口，不写任何文件。"""
    exe = ffprobe_path()
    if not exe:
        return {"ok": False, "error": "未找到 ffprobe"}
    cmd = [exe, "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams", path]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, timeout=30,
            creationflags=_NO_WINDOW,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"ffprobe 启动失败：{exc}"}
    if proc.returncode != 0:
        tail = (proc.stderr or b"")[-240:].decode("utf-8", "replace").strip()
        return {"ok": False, "error": tail or f"ffprobe 退出码 {proc.returncode}"}
    try:
        data = json.loads((proc.stdout or b"").decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "ffprobe 输出不是合法 JSON"}
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    duration = _float(fmt.get("duration") or video.get("duration"))
    bit_rate = _int(fmt.get("bit_rate") or video.get("bit_rate"))
    return {
        "ok": True,
        "duration": round(duration, 3),
        "width": _int(video.get("width")),
        "height": _int(video.get("height")),
        "bit_rate": bit_rate,
        "video_codec": str(video.get("codec_name") or ""),
        "audio_codec": str(audio.get("codec_name") or ""),
        "audio_channels": _int(audio.get("channels")),
        "has_video": bool(video),
        "has_audio": bool(audio),
        "format_name": str(fmt.get("format_name") or ""),
        "error": "",
    }


class HealthCache:
    """按 路径+mtime+size 缓存探针，避免每次打开健康中心都重跑 ffprobe。"""

    def __init__(self, path: str = LIBRARY_HEALTH_FILE) -> None:
        self.path = path
        self._lock = threading.RLock()
        raw = _read_json(path)
        files = raw.get("files")
        self.files: Dict[str, dict] = files if isinstance(files, dict) else {}
        report = raw.get("last_report")
        self.last_report: dict = report if isinstance(report, dict) else {}

    @staticmethod
    def _key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    def get(self, path: str, stat: os.stat_result) -> Tuple[Optional[dict], bool]:
        key = self._key(path)
        with self._lock:
            entry = self.files.get(key)
            if (isinstance(entry, dict)
                    and _int(entry.get("mtime_ns"), -1) == stat.st_mtime_ns
                    and _int(entry.get("size"), -1) == stat.st_size):
                probe = entry.get("probe")
                if isinstance(probe, dict):
                    return probe, True
        return None, False

    def put(self, path: str, stat: os.stat_result, probe: dict) -> None:
        key = self._key(path)
        with self._lock:
            self.files[key] = {
                "mtime_ns": stat.st_mtime_ns,
                "size": stat.st_size,
                "checked_at": int(time.time()),
                "probe": probe,
            }

    def set_report(self, report: dict) -> None:
        with self._lock:
            self.last_report = report

    def save(self) -> None:
        with self._lock:
            # 只留最近 5000 个文件，避免缓存无限增长。
            if len(self.files) > 5000:
                keep = sorted(self.files.items(),
                              key=lambda kv: int(kv[1].get("checked_at") or 0),
                              reverse=True)[:5000]
                self.files = dict(keep)
            data = {"version": 1, "files": self.files, "last_report": self.last_report}
            tmp = self.path + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp, self.path)
            except OSError:
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    def load_last_report(self) -> dict:
        with self._lock:
            return dict(self.last_report or {})


def _issue(issues: List[dict], severity: str, kind: str, row: dict,
           message: str, evidence: str = "", path: str = "", episode: int = 0) -> None:
    issues.append({
        "id": f"{kind}|{path}|{episode}|{len(issues)}",
        "severity": severity,
        "kind": kind,
        "title": str(row.get("title") or ""),
        "season": int(row.get("season") or 1),
        "episode": int(episode or 0),
        "path": path,
        "message": message,
        "evidence": evidence,
    })


def _probe_entry(path: str, entry: dict, cache: HealthCache) -> dict:
    try:
        st = os.stat(path)
    except OSError as exc:
        return {"path": path, "name": entry.get("name") or os.path.basename(path),
                "episode": int(entry.get("episode") or 0),
                "role": entry.get("role") or "", "size": 0, "cached": False,
                "probe": {"ok": False, "error": str(exc)}}
    probe, cached = cache.get(path, st)
    if not cached:
        probe = probe_file(path)
        cache.put(path, st, probe)
    return {
        "path": path,
        "name": entry.get("name") or os.path.basename(path),
        "episode": int(entry.get("episode") or 0),
        "role": entry.get("role") or "",
        "size": st.st_size,
        "cached": cached,
        "probe": probe,
    }


def _check_file(issues: List[dict], row: dict, item: dict) -> None:
    path = item["path"]
    name = item["name"]
    episode = int(item.get("episode") or 0)
    probe = item["probe"]
    if not probe.get("ok"):
        _issue(issues, "error", "unreadable", row,
               "无法读取这个文件", str(probe.get("error") or "ffprobe 失败"), path, episode)
        return
    duration = _float(probe.get("duration"))
    width = _int(probe.get("width"))
    height = _int(probe.get("height"))
    bit_rate = _int(probe.get("bit_rate"))
    if duration <= 0:
        _issue(issues, "error", "no_duration", row,
               "读不到有效时长", "文件头时长为 0，可能未下载完整或已损坏", path, episode)
    if not probe.get("has_video"):
        _issue(issues, "error", "no_video", row,
               "没有视频流", "ffprobe 未发现视频轨道", path, episode)
        return
    if not probe.get("has_audio"):
        _issue(issues, "warn", "no_audio", row,
               "没有音轨", "ffprobe 未发现音频轨道", path, episode)

    short = min(width, height) if width and height else 0
    long_side = max(width, height) if width and height else 0
    claim = _claimed_height(name)
    fake_hd = bool(claim and short and short < claim * 0.9)
    if long_side and long_side < 720 and not fake_hd:
        _issue(issues, "warn", "low_resolution", row,
               "分辨率偏低", f"{width}×{height}，长边只有 {long_side}p", path, episode)
    if fake_hd:
        _issue(issues, "warn", "fake_hd", row,
               "文件名标称高清，实际分辨率不够",
               f"{width}×{height}，标称 {claim}p，短边 {short}p", path, episode)
    if long_side >= 720 and bit_rate and bit_rate < 600_000:
        _issue(issues, "warn", "low_bitrate", row,
               "分辨率够但码率偏低", f"{bit_rate // 1000} kbps，画面可能发糊", path, episode)

    meta = parse_filename(name)
    parsed_ep = int(meta.get("episode") or 0)
    parsed_end = int(meta.get("end") or parsed_ep or 0)
    if parsed_end and episode and parsed_end != episode:
        span = (f"第 {parsed_ep}-{parsed_end} 集" if parsed_end != parsed_ep
                else f"第 {parsed_ep} 集")
        _issue(issues, "warn", "episode_mismatch", row,
               "文件名集数与片库记录不一致",
               f"文件名{span}，片库记录第 {episode} 集", path, episode)


def _is_range_file(name: str) -> bool:
    meta = parse_filename(name)
    first = int(meta.get("episode") or 0)
    last = int(meta.get("end") or 0)
    return bool(first and last and first != last)


def _duration_outliers(issues: List[dict], row: dict, items: List[dict]) -> None:
    rows = [x for x in items
            if x.get("role") != "merged"
            and not _is_range_file(x.get("name") or "")
            and x["probe"].get("ok")
            and _float(x["probe"].get("duration")) > 0
            and int(x.get("episode") or 0) > 0]
    if len(rows) < 3:
        return
    durations = sorted(_float(x["probe"].get("duration")) for x in rows)
    median = durations[len(durations) // 2]
    if median <= 0:
        return
    for x in rows:
        duration = _float(x["probe"].get("duration"))
        if abs(duration - median) > max(45.0, median * 0.55):
            _issue(issues, "warn", "duration_outlier", row,
                   "时长和同剧其他集差异较大，建议确认是否错集",
                   f"本文件 {duration:.1f}s，同剧中位数 {median:.1f}s",
                   x["path"], int(x.get("episode") or 0))


def _duplicates(issues: List[dict], row: dict, items: List[dict]) -> None:
    groups: Dict[int, List[dict]] = {}
    for x in items:
        if x.get("role") == "merged":
            continue
        ep = int(x.get("episode") or 0)
        if ep > 0:
            groups.setdefault(ep, []).append(x)
    for ep, group in groups.items():
        if len(group) < 2:
            continue
        sizes = {int(x.get("size") or 0) for x in group}
        durations = {round(_float(x["probe"].get("duration")), 1)
                     for x in group if x["probe"].get("ok")}
        if len(sizes) == 1 and len(durations) <= 1:
            msg = f"同一集有 {len(group)} 个重复文件"
            evidence = "大小和时长一致，可保留一个"
        else:
            msg = f"同一集有 {len(group)} 个版本"
            evidence = "版本大小/时长不同，播放或清理时注意选择"
        _issue(issues, "info", "duplicate", row, msg, evidence,
               group[0]["path"], ep)


def _gaps(issues: List[dict], row: dict, items: List[dict]) -> None:
    eps = []
    has_range = False
    for x in items:
        if x.get("role") == "merged":
            continue
        ep = int(x.get("episode") or 0)
        if ep <= 0:
            continue
        eps.append(ep)
        meta = parse_filename(x["name"])
        if (int(meta.get("end") or 0) != int(meta.get("episode") or 0)
                or int(meta.get("end") or 0) > ep):
            has_range = True
    if has_range or len(set(eps)) < 2:
        return
    low, high = min(eps), max(eps)
    if low > 2 or high < 3:
        return
    missing = [n for n in range(1, high + 1) if n not in set(eps)]
    if missing:
        preview = "、".join(str(n) for n in missing[:8])
        if len(missing) > 8:
            preview += "…"
        _issue(issues, "info", "episode_gap", row,
               f"本地集数不连续，缺第 {preview} 集",
               f"现有第 {low}–{high} 集中的 {len(set(eps))} 集", "", 0)


def inspect_row(row: dict, cache: Optional[HealthCache] = None) -> dict:
    """只读体检一行；返回 issues + 每个文件的探针，供健康中心和护照共用。"""
    owns = cache is None
    cache = cache or HealthCache()
    issues: List[dict] = []
    entries = list(row.get("files") or [])
    if not entries and row.get("path"):
        entries = [{"path": row.get("path"), "name": os.path.basename(str(row.get("path"))),
                    "episode": int(row.get("latest_local") or 0), "role": "merged"}]
    items: List[dict] = []
    for entry in entries:
        path = str(entry.get("path") or "")
        if not path:
            continue
        if not os.path.isfile(path):
            _issue(issues, "error", "missing_file", row,
                   "文件不存在或已被移动", path, path,
                   int(entry.get("episode") or 0))
            items.append({"path": path, "name": entry.get("name") or os.path.basename(path),
                          "episode": int(entry.get("episode") or 0),
                          "role": entry.get("role") or "", "size": 0,
                          "cached": False,
                          "probe": {"ok": False, "error": "文件不存在"}})
            continue
        item = _probe_entry(path, entry, cache)
        items.append(item)
        _check_file(issues, row, item)

    _duration_outliers(issues, row, items)
    _duplicates(issues, row, items)
    _gaps(issues, row, items)

    if owns:
        cache.save()
    return {"issues": issues, "files": items}


def scan_library_health(rows: List[dict], cache: Optional[HealthCache] = None,
                        workers: int = 4) -> dict:
    """并发体检整库；文件探针有缓存，重复打开会很快。"""
    started = time.time()
    cache = cache or HealthCache()
    rows = list(rows or [])
    results: List[dict] = []
    if rows:
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=max(1, min(4, int(workers or 4), len(rows)))) as pool:
            results = list(pool.map(lambda r: inspect_row(r, cache), rows))
    issues: List[dict] = []
    checked = cached = 0
    for result in results:
        issues.extend(result["issues"])
        for item in result["files"]:
            if item.get("size"):
                checked += 1
                if item.get("cached"):
                    cached += 1
    issues.sort(key=lambda x: (_RANK.get(str(x.get("severity")), 9),
                               str(x.get("title") or ""),
                               int(x.get("season") or 1),
                               int(x.get("episode") or 0)))
    summary = {
        "error": sum(1 for x in issues if x.get("severity") == "error"),
        "warn": sum(1 for x in issues if x.get("severity") == "warn"),
        "info": sum(1 for x in issues if x.get("severity") == "info"),
        "issues": len(issues),
        "rows": len(rows),
    }
    report = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_ms": int((time.time() - started) * 1000),
        "checked_files": checked,
        "cached_files": cached,
        "summary": summary,
        "issues": issues,
    }
    cache.set_report({k: report[k] for k in
                      ("generated_at", "elapsed_ms", "checked_files",
                       "cached_files", "summary")})
    cache.save()
    return report


def load_last_report() -> dict:
    cache = HealthCache()
    return cache.load_last_report()


_EXPORT_COLUMNS = ("级别", "作品", "季", "集", "问题类型", "问题", "证据", "文件路径")


def issue_export_rows(issues: List[dict]) -> List[dict]:
    """把内部问题对象摊平成适合 CSV/JSON 自查的字段。"""
    rows: List[dict] = []
    for issue in issues:
        episode = _int(issue.get("episode"))
        rows.append({
            "级别": _SEV_TEXT.get(str(issue.get("severity") or ""), str(issue.get("severity") or "")),
            "作品": str(issue.get("title") or ""),
            "季": _int(issue.get("season"), 1),
            "集": episode or "",
            "问题类型": str(issue.get("kind") or ""),
            "问题": str(issue.get("message") or ""),
            "证据": str(issue.get("evidence") or ""),
            "文件路径": str(issue.get("path") or ""),
        })
    return rows


def export_issues(path: str, issues: List[dict], report: Optional[dict] = None) -> str:
    """把当前筛选的问题写到 CSV（UTF-8 BOM）或 JSON；只写用户指定文件。"""
    suffix = os.path.splitext(path)[1].lower()
    if suffix not in (".csv", ".json"):
        raise ValueError("导出格式只支持 .csv 或 .json")
    clean = [dict(x) for x in (issues or []) if isinstance(x, dict)]
    tmp = path + ".tmp"
    try:
        if suffix == ".csv":
            with open(tmp, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(_EXPORT_COLUMNS))
                writer.writeheader()
                writer.writerows(issue_export_rows(clean))
        else:
            meta = dict(report or {})
            payload = {
                "generated_at": str(meta.get("generated_at") or ""),
                "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "summary": meta.get("summary") or {},
                "exported_count": len(clean),
                "issues": clean,
            }
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return path


def severity_text(severity: str) -> str:
    return _SEV_TEXT.get(severity, severity)
