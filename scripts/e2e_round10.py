#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第十轮端到端验收：5 条沙箱 fixture + 3 条真实搜索播放 + 2 条真实下载。

运行方式（不启动可见窗口）::

    py -3.12 scripts\\e2e_round10.py --all

证据、截图和 e2e-summary.json 默认写到 C:\\Users\\Public\\e2e-juhe-r10\\。
fixture 组使用独立的 JUHE_DATA_DIR，并由本地 HTTP 夹具站提供搜索/详情/
选集页；真实组复制现有片源配置到另一个独立 JUHE_DATA_DIR，不写入用户
工程目录。真实播放/下载的完整临时鉴权地址会在证据里去掉 query。
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = Path(r"C:\Users\Public\e2e-juhe-r10")
DEFAULT_SAMPLE = ROOT / "_probe" / "play_demo" / "sample-5s.mp4"
FIXTURE_WORKS = [
    {"id": 101, "keyword": "fixture-one", "title": "夹具作品一"},
    {"id": 102, "keyword": "fixture-two", "title": "夹具作品二"},
    {"id": 103, "keyword": "fixture-three", "title": "夹具作品三"},
    {"id": 104, "keyword": "fixture-four", "title": "夹具作品四"},
    {"id": 105, "keyword": "fixture-five", "title": "夹具作品五"},
]
REAL_PLAY_CASES = [
    {"case_id": "real-play-yeguo", "source_id": "yeguo",
     "queries": ["爱情公寓", "闪婚大佬掉马后"], "episode_index": 0},
    {"case_id": "real-play-lizhi", "source_id": "lizhidj-com",
     "queries": ["闪婚大佬掉马后", "爱情公寓"], "episode_index": 0},
    {"case_id": "real-play-youzi", "source_id": "youzi",
     "queries": ["爱情公寓", "闪婚大佬掉马后"], "episode_index": 1},
]
REAL_DOWNLOAD_CASES = [
    {"case_id": "real-download-lizhi-1", "source_id": "lizhidj-com",
     "query": "爱情公寓", "episode_index": 0},
    {"case_id": "real-download-lizhi-2", "source_id": "lizhidj-com",
     "query": "闪婚大佬掉马后", "episode_index": 1},
]
MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------
def _now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _redact_url(url: str) -> str:
    """保留 scheme/host/path，去掉可能过期的鉴权 query。"""
    try:
        p = urllib.parse.urlsplit(str(url or ""))
        return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, "", ""))
    except Exception:
        return str(url or "")


def _atomic_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _ffprobe_duration(path: str) -> float:
    exe = ""
    for cand in (Path(r"D:\ffmpeg-9.1-full_build\bin\ffprobe.exe"),
                 Path(r"D:\ffmpeg-8.0.1-full_build\bin\ffprobe.exe")):
        if cand.exists():
            exe = str(cand)
            break
    exe = exe or shutil.which("ffprobe")
    if not exe:
        return 0.0
    try:
        p = subprocess.run(
            [exe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=30,
        )
        return max(0.0, float((p.stdout or "0").strip() or 0))
    except Exception:
        return 0.0


def _library_rows(out_dir: str) -> List[dict]:
    try:
        from juhe import library

        return library.scan(out_dir)
    except Exception:
        return []


def _fresh_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)


def _set_sandbox_env(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["JUHE_DATA_DIR"] = str(data_dir)
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["QT_QPA_FONTDIR"] = r"C:\Windows\Fonts"


# ---------------------------------------------------------------------------
# 本地 fixture 站
# ---------------------------------------------------------------------------
class _FixtureHandler(BaseHTTPRequestHandler):
    server_version = "juhe-fixture/1.0"
    works: List[dict] = FIXTURE_WORKS
    sample_path = ""
    hls_dir = ""

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        return

    def do_HEAD(self) -> None:  # noqa: N802
        self._route(head=True)

    def do_GET(self) -> None:  # noqa: N802
        self._route(head=False)

    def _send(self, code: int, body: bytes, ctype: str,
              extra: Optional[Dict[str, str]] = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _route(self, head: bool = False) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path == "/search":
            self._search(parsed.query)
            return
        m = re.fullmatch(r"/video/(\d+)(?:/ep-(\d+))?", path)
        if m:
            self._detail(int(m.group(1)), int(m.group(2) or 1))
            return
        if path in ("/hls/index.m3u8", "/media/sample.mp4") or re.fullmatch(
                r"/hls/seg\d+\.ts", path):
            self._media(path)
            return
        self._send(404, b"not found", "text/plain; charset=utf-8")

    def _search(self, query: str) -> None:
        q = (urllib.parse.parse_qs(query).get("q") or [""])[0].strip()
        rows = [w for w in self.works if w["keyword"] == q]
        if not rows:
            rows = []
        links = "\n".join(
            f'<a href="/video/{w["id"]}/"><img alt="{w["title"]}" '
            f'src="/cover/{w["id"]}.jpg"><span>{w["title"]}</span>'
            f'<em>2 集</em></a>' for w in rows)
        html = ("<!doctype html><meta charset=utf-8><title>fixture search</title>"
                f"<h1>搜索 {q}</h1>{links}").encode("utf-8")
        self._send(200, html, "text/html; charset=utf-8")

    def _detail(self, work_id: int, ep: int) -> None:
        work = next((w for w in self.works if int(w["id"]) == int(work_id)), None)
        if work is None:
            self._send(404, b"no work", "text/plain; charset=utf-8")
            return
        ep = max(1, min(2, int(ep)))
        title = work["title"]
        # 第 1 集就是详情页本身；第 2 集是 /video/<id>/ep-2/。
        # generic_detail 会沿同一详情路径的链接收出 2 集。
        html = f"""<!doctype html><html><head><meta charset="utf-8">
<meta property="og:title" content="{title}">
<meta property="og:description" content="本地 fixture 离线回放样本">
<meta property="og:image" content="/cover/{work_id}.jpg">
</head><body>
<h1>{title}</h1>
<a href="/video/{work_id}/">第1集</a>
<a href="/video/{work_id}/ep-2/">第2集</a>
<p>第 {ep} 集 · 本地离线夹具</p>
<video controls poster="/cover/{work_id}.jpg">
  <source src="/hls/index.m3u8?work={work_id}&ep={ep}" type="application/vnd.apple.mpegurl">
</video>
</body></html>""".encode("utf-8")
        self._send(200, html, "text/html; charset=utf-8")

    def _media(self, path: str) -> None:
        if path == "/hls/index.m3u8":
            file_path = Path(self.hls_dir) / "index.m3u8"
            ctype = "application/vnd.apple.mpegurl"
        elif path == "/media/sample.mp4":
            file_path = Path(self.sample_path)
            ctype = "video/mp4"
        else:
            file_path = Path(self.hls_dir) / Path(path).name
            ctype = "video/mp2t"
        if not file_path.exists() or not file_path.is_file():
            self._send(404, b"fixture media missing", "text/plain; charset=utf-8")
            return
        total = file_path.stat().st_size
        start, end = 0, total - 1
        status = 200
        rng = self.headers.get("Range") or ""
        if rng.startswith("bytes="):
            raw = rng.split("=", 1)[1].split(",", 1)[0]
            a, _, b = raw.partition("-")
            try:
                if a:
                    start = int(a)
                if b:
                    end = min(total - 1, int(b))
            except ValueError:
                start, end = 0, total - 1
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total}")
                self.end_headers()
                return
            status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with file_path.open("rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(64 * 1024, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


def _ffmpeg_exe() -> str:
    for cand in (Path(r"D:\ffmpeg-9.1-full_build\bin\ffmpeg.exe"),
                 Path(r"D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe")):
        if cand.exists():
            return str(cand)
    return shutil.which("ffmpeg") or ""


def _make_fixture_hls(sample: Path, dest: Path) -> None:
    """把任意本地 mp4 转成 1 秒分片的 VOD HLS，供 fixture 站回放。"""
    _fresh_dir(dest)
    ffmpeg = _ffmpeg_exe()
    if not ffmpeg:
        raise RuntimeError("缺少 ffmpeg，无法生成 fixture HLS")
    cmd = [
        ffmpeg, "-y", "-i", str(sample), "-c", "copy",
        "-f", "hls", "-hls_time", "1", "-hls_list_size", "0",
        "-hls_playlist_type", "vod",
        "-hls_segment_filename", str(dest / "seg%03d.ts"),
        str(dest / "index.m3u8"),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if p.returncode != 0 or not (dest / "index.m3u8").exists():
        raise RuntimeError(f"ffmpeg 生成 HLS 失败：{(p.stderr or '')[-300:]}")


def _start_fixture_server(sample: Path, hls_dir: Path) -> Tuple[ThreadingHTTPServer, str]:
    _FixtureHandler.sample_path = str(sample)
    _FixtureHandler.hls_dir = str(hls_dir)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


# ---------------------------------------------------------------------------
# 播放/等待
# ---------------------------------------------------------------------------
def _wait_play(page: Any, app: Any, timeout: float = 35.0) -> Dict[str, Any]:
    from PySide6.QtMultimedia import QMediaPlayer

    t0 = time.time()
    pos = 0
    state = ""
    while time.time() - t0 < timeout:
        app.processEvents()
        try:
            pos = int(page.player.position())
            state = str(page.player.playbackState())
        except Exception:
            pos, state = 0, ""
        if pos > 0 and state == str(QMediaPlayer.PlayingState):
            # 位置先到不代表首帧已经画出来；截图前再等最多 2 秒首帧。
            deadline = time.time() + 2.0
            while time.time() < deadline:
                app.processEvents()
                if getattr(getattr(page, "canvas", None), "_image", None) is not None:
                    break
                time.sleep(0.05)
            return {"ok": True, "position_ms": pos, "state": state,
                    "elapsed_s": round(time.time() - t0, 2)}
        if getattr(page, "notice", None) is not None and page.notice.isVisible():
            return {"ok": False, "position_ms": pos, "state": state,
                    "elapsed_s": round(time.time() - t0, 2),
                    "error": "播放失败卡片出现"}
        time.sleep(0.08)
    return {"ok": False, "position_ms": pos, "state": state,
            "elapsed_s": round(time.time() - t0, 2), "error": "等待起播超时"}


def _play_page(page: Any, app: Any, detail: Any, source_id: str,
               ep_index: int, screenshot: Path) -> Dict[str, Any]:
    page.play_series(detail, source_id, start=max(0, int(ep_index)))
    got = _wait_play(page, app)
    # 位置刚过 0 时可能仍是无画面的首帧/开场黑场；让画面再走约 1.8 秒后取证。
    settle_end = time.time() + 1.8
    while time.time() < settle_end:
        app.processEvents()
        time.sleep(0.05)
    try:
        got["position_ms"] = max(int(got.get("position_ms") or 0),
                                 int(page.player.position()))
    except Exception:
        pass
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    shot_ok = bool(page.grab().save(str(screenshot), "PNG"))
    spec = getattr(page, "spec", None)
    out = dict(got)
    out.update({
        "screenshot": str(screenshot) if shot_ok else "",
        "screenshot_size": [page.width(), page.height()],
        "resolved_kind": str(getattr(spec, "kind", "") or ""),
        "resolved_url": _redact_url(str(getattr(spec, "url", "") or "")),
        "notice_visible": bool(getattr(page, "notice", None) and page.notice.isVisible()),
        "title": str(getattr(detail, "title", "") or ""),
        "episode_index": max(0, int(ep_index)) + 1,
        "episode_count": len(getattr(detail, "all_episodes", []) or []),
    })
    try:
        page.player.stop()
    except Exception:
        pass
    if getattr(page, "notice", None) is not None:
        page.notice.hide()
    app.processEvents()
    return out


# ---------------------------------------------------------------------------
# 搜索选择
# ---------------------------------------------------------------------------
def _items(page: Any) -> List[Any]:
    return [i for sec in (getattr(page, "sections", []) or [])
            for i in (getattr(sec, "items", []) or [])]


def _search_groups(catalog: Any, keyword: str) -> Tuple[List[Tuple[Any, Any, str]], List[str]]:
    groups = catalog.search_all(keyword, page=1)
    hits = [src.id for src, pg, _err in groups if _items(pg)]
    return groups, hits


def _pick_source_item(groups: List[Tuple[Any, Any, str]], source_id: str,
                      query: str) -> Tuple[Any, Any]:
    target = next(((src, pg) for src, pg, _ in groups if src.id == source_id),
                  (None, None))
    if target[0] is None:
        return None, None
    items = _items(target[1])
    if not items:
        return None, None
    exact = next((x for x in items if str(x.title or "").strip() == query.strip()), None)
    return target[0], exact or items[0]


# ---------------------------------------------------------------------------
# fixture 组
# ---------------------------------------------------------------------------
def run_fixture(out_dir: Path, sample: Path) -> int:
    _set_sandbox_env(out_dir / "_sandbox_fixture")
    sys.path.insert(0, str(ROOT))
    if not sample.exists():
        print(f"fixture sample missing: {sample}", file=sys.stderr)
        return 2

    from PySide6.QtWidgets import QApplication

    from juhe.catalog import CatalogService
    from juhe.config import settings
    from juhe.history import HistoryStore
    from juhe.ui.player import PlayerPage
    import jy_core

    data_dir = Path(os.environ["JUHE_DATA_DIR"])
    downloads = out_dir / "downloads_fixture"
    downloads.mkdir(parents=True, exist_ok=True)
    settings.update(out=str(downloads), max_tasks=1, jobs=4)
    hls_dir = out_dir / "fixture_hls"
    _make_fixture_hls(sample, hls_dir)

    srv, base = _start_fixture_server(sample, hls_dir)
    try:
        sources = []
        for sid, name in (("fixture-a", "本地夹具A"), ("fixture-b", "本地夹具B")):
            sources.append({
                "id": sid, "name": name, "base": base, "kind": "generic",
                "search_url": base + "/search?q={q}", "enabled": True,
                "note": "e2e 本地离线夹具，不走外网",
            })
        sources_path = data_dir / "jy_sources.json"
        sources_path.write_text(json.dumps(sources, ensure_ascii=False, indent=2),
                                encoding="utf-8")
        # GenericAdapter.search 走 legacy jy_core；把它的源文件指到本沙箱，
        # 这样 fixture 组不会读取/修改用户工程里的真实片源配置。
        jy_core.CONF["sources_file"] = str(sources_path)

        app = QApplication([])
        catalog = CatalogService(settings)
        page = PlayerPage(catalog, HistoryStore())
        page.resize(1280, 800)
        page.show()
        app.processEvents()

        cases: List[dict] = []
        for n, work in enumerate(FIXTURE_WORKS, 1):
            cid = f"fixture-{n}"
            t0 = time.time()
            groups, hits = _search_groups(catalog, work["keyword"])
            src, item = _pick_source_item(groups, "fixture-a", work["title"])
            case: Dict[str, Any] = {
                "case_id": cid, "mode": "fixture_offline", "kind": "play",
                "input": {"keyword": work["keyword"], "title": work["title"],
                          "episode_index": 2},
                "intermediate": {
                    "sources_total": len(groups), "hit_sources": hits,
                    "source_id": "fixture-a", "item_title": getattr(item, "title", ""),
                    "detail_url": _redact_url(getattr(item, "url", "")),
                    "search_elapsed_s": round(time.time() - t0, 2),
                },
                "artifact": {}, "validation": {}, "elapsed_s": 0,
                "passed": False, "failure_reason": "",
            }
            try:
                if src is None or item is None:
                    raise RuntimeError("本地夹具搜索未命中")
                detail = catalog.detail("fixture-a", item.url)
                if len(detail.all_episodes) < 2:
                    raise RuntimeError(f"夹具详情集数不足：{len(detail.all_episodes)}")
                played = _play_page(page, app, detail, "fixture-a", 1,
                                    out_dir / f"{cid}-player.png")
                case["intermediate"]["episode_count"] = len(detail.all_episodes)
                case["intermediate"]["resolved_kind"] = played.get("resolved_kind", "")
                case["intermediate"]["resolved_url"] = played.get("resolved_url", "")
                case["artifact"] = {
                    "type": "playback_position",
                    "position_ms": played.get("position_ms", 0),
                    "screenshot": played.get("screenshot", ""),
                }
                case["validation"] = {
                    "position_positive": int(played.get("position_ms", 0)) > 0,
                    "resolved_kind": played.get("resolved_kind", ""),
                    "resolved_url": played.get("resolved_url", ""),
                    "notice_visible": bool(played.get("notice_visible")),
                }
                case["passed"] = bool(
                    int(played.get("position_ms", 0)) > 0
                    and not played.get("notice_visible")
                )
                if not case["passed"]:
                    case["failure_reason"] = str(played.get("error") or "起播位置为 0")
            except Exception as exc:  # noqa: BLE001
                case["failure_reason"] = f"{type(exc).__name__}: {str(exc)[:240]}"
            case["elapsed_s"] = round(time.time() - t0, 2)
            cases.append(case)

        try:
            page.close()
        except Exception:
            pass
        app.processEvents()
    finally:
        srv.shutdown()
        srv.server_close()

    _atomic_json(out_dir / "fixture-cases.json", {"mode": "fixture", "cases": cases,
                                                   "generated_at": _now_iso()})
    print(json.dumps({"fixture_cases": len(cases),
                      "passed": sum(1 for c in cases if c.get("passed"))},
                     ensure_ascii=False))
    return 0 if all(c.get("passed") for c in cases) else 1


# ---------------------------------------------------------------------------
# 真实组
# ---------------------------------------------------------------------------
def _copy_real_sources(data_dir: Path) -> None:
    src = ROOT / "jy_sources.json"
    if not src.exists():
        raise RuntimeError(f"缺少真实片源配置：{src}")
    shutil.copy2(src, data_dir / "jy_sources.json")


def run_real(out_dir: Path) -> int:
    _set_sandbox_env(out_dir / "_sandbox_real")
    sys.path.insert(0, str(ROOT))

    from PySide6.QtWidgets import QApplication

    from juhe.catalog import CatalogService
    from juhe.config import settings
    from juhe.downloads import DownloadManager
    from juhe.history import HistoryStore
    from juhe.ui.player import PlayerPage
    import jy_core

    data_dir = Path(os.environ["JUHE_DATA_DIR"])
    _copy_real_sources(data_dir)
    jy_core.CONF["sources_file"] = str(data_dir / "jy_sources.json")
    downloads = out_dir / "downloads_real"
    downloads.mkdir(parents=True, exist_ok=True)
    settings.update(out=str(downloads), max_tasks=2, jobs=8)

    app = QApplication([])
    catalog = CatalogService(settings)
    page = PlayerPage(catalog, HistoryStore())
    page.resize(1280, 800)
    page.show()
    app.processEvents()

    cases: List[dict] = []
    for spec in REAL_PLAY_CASES:
        case: Dict[str, Any] = {
            "case_id": spec["case_id"], "mode": "real_network", "kind": "play",
            "input": {"source_id": spec["source_id"], "queries": spec["queries"],
                      "episode_index": int(spec.get("episode_index", 0)) + 1},
            "intermediate": {}, "artifact": {}, "validation": {},
            "elapsed_s": 0, "passed": False, "failure_reason": "",
        }
        t0 = time.time()
        attempts = []
        for query in spec["queries"]:
            groups, hits = _search_groups(catalog, query)
            src, item = _pick_source_item(groups, spec["source_id"], query)
            attempts.append({"query": query, "hit_sources": hits,
                             "source_id": spec["source_id"],
                             "found": bool(item)})
            if src is None or item is None:
                continue
            case["input"]["keyword"] = query
            case["intermediate"].update({
                "sources_total": len(groups), "hit_sources": hits,
                "source_id": spec["source_id"],
                "source_name": getattr(src, "name", ""),
                "item_title": getattr(item, "title", ""),
                "detail_url": _redact_url(getattr(item, "url", "")),
            })
            try:
                detail = catalog.detail(spec["source_id"], item.url)
            except Exception as exc:  # noqa: BLE001
                case["failure_reason"] = f"详情失败 {type(exc).__name__}: {str(exc)[:160]}"
                continue
            if not detail.all_episodes:
                case["failure_reason"] = "详情没有可播放剧集"
                continue
            case["intermediate"]["episode_count"] = len(detail.all_episodes)
            played = _play_page(page, app, detail, spec["source_id"],
                                int(spec.get("episode_index", 0)),
                                out_dir / f"{spec['case_id']}-player.png")
            case["intermediate"]["resolved_kind"] = played.get("resolved_kind", "")
            case["intermediate"]["resolved_url"] = played.get("resolved_url", "")
            case["artifact"] = {"type": "playback_position",
                                "position_ms": played.get("position_ms", 0),
                                "screenshot": played.get("screenshot", "")}
            case["validation"] = {
                "position_positive": int(played.get("position_ms", 0)) > 0,
                "resolved_kind": played.get("resolved_kind", ""),
                "resolved_url": played.get("resolved_url", ""),
                "notice_visible": bool(played.get("notice_visible")),
            }
            case["passed"] = bool(int(played.get("position_ms", 0)) > 0
                                  and not played.get("notice_visible"))
            if case["passed"]:
                case["failure_reason"] = ""
                break
            case["failure_reason"] = str(played.get("error") or "起播位置为 0")
        case["intermediate"]["attempts"] = attempts
        case["elapsed_s"] = round(time.time() - t0, 2)
        if not case["passed"] and not case["failure_reason"]:
            case["failure_reason"] = "候选片源均未命中"
        cases.append(case)

    # 两条真实下载：先入队，再统一启动；只做临时目录。
    dm = DownloadManager(settings, catalog)
    jobs: Dict[str, Dict[str, Any]] = {}
    for spec in REAL_DOWNLOAD_CASES:
        row: Dict[str, Any] = {
            "case_id": spec["case_id"], "mode": "real_network", "kind": "download",
            "input": {"source_id": spec["source_id"], "query": spec["query"],
                      "episode_index": spec["episode_index"] + 1},
            "intermediate": {}, "artifact": {}, "validation": {},
            "elapsed_s": 0, "passed": False, "failure_reason": "",
        }
        t0 = time.time()
        try:
            groups, hits = _search_groups(catalog, spec["query"])
            src, item = _pick_source_item(groups, spec["source_id"], spec["query"])
            if src is None or item is None:
                raise RuntimeError("真实片源搜索未命中")
            detail = catalog.detail(spec["source_id"], item.url)
            ep = detail.all_episodes[spec["episode_index"]]
            jid = dm.add_episode(spec["source_id"], ep, detail.title)
            row["intermediate"] = {
                "sources_total": len(groups), "hit_sources": hits,
                "source_id": spec["source_id"],
                "source_name": getattr(src, "name", ""),
                "item_title": getattr(item, "title", ""),
                "detail_url": _redact_url(getattr(item, "url", "")),
                "episode_count": len(detail.all_episodes),
                "episode_url": _redact_url(ep.url),
                "job_id": jid,
            }
            jobs[spec["case_id"]] = {"job_id": jid, "row": row, "t0": t0,
                                     "sequence": []}
        except Exception as exc:  # noqa: BLE001
            row["failure_reason"] = f"{type(exc).__name__}: {str(exc)[:220]}"
            row["elapsed_s"] = round(time.time() - t0, 2)
            cases.append(row)

    if jobs:
        dm.start()
        deadline = time.time() + 300
        while time.time() < deadline:
            app.processEvents()
            snap = {j["id"]: j for j in dm.snapshot()}
            pending = False
            for cid, info in jobs.items():
                j = snap.get(info["job_id"])
                if j is None:
                    continue
                state = str(j.get("state") or "")
                seq = info["sequence"]
                if not seq or seq[-1] != state:
                    seq.append(state)
                if state not in ("done", "fail", "cancel"):
                    pending = True
            if not pending:
                break
            time.sleep(0.25)
        dm.wait_idle(10)
        snap = {j["id"]: j for j in dm.snapshot()}
        for cid, info in jobs.items():
            row = info["row"]
            j = snap.get(info["job_id"]) or {}
            dest = str(j.get("dest") or "")
            size = os.path.getsize(dest) if dest and os.path.isfile(dest) else 0
            duration = _ffprobe_duration(dest) if dest and size else 0.0
            dir_ok = bool(dest) and os.path.isdir(os.path.dirname(dest))
            row["artifact"] = {
                "type": "file", "path": dest, "size_bytes": size,
                "size_mb": round(size / 1048576, 2) if size else 0,
            }
            row["validation"] = {
                "final_state": str(j.get("state") or ""),
                "pct": round(float(j.get("pct") or 0), 1),
                "file_exists": bool(dest) and os.path.isfile(dest),
                "size_positive": size > 0,
                "size_le_50mb": 0 < size <= MAX_DOWNLOAD_BYTES,
                "ffprobe_duration_s": round(duration, 2),
                "duration_positive": duration > 0,
                "open_dir_ok": dir_ok,
            }
            row["intermediate"]["state_sequence"] = info["sequence"]
            row["intermediate"]["job_title"] = str(j.get("title") or "")
            row["intermediate"]["resolved_kind"] = str(j.get("kind") or "")
            row["intermediate"]["resolved_url"] = _redact_url(str(j.get("url") or ""))
            row["elapsed_s"] = round(time.time() - info["t0"], 2)
            row["passed"] = bool(
                row["validation"]["final_state"] == "done"
                and row["validation"]["file_exists"]
                and row["validation"]["size_positive"]
                and row["validation"]["size_le_50mb"]
                and row["validation"]["duration_positive"]
            )
            if not row["passed"]:
                row["failure_reason"] = (
                    f"state={row['validation']['final_state']} "
                    f"size={size} duration={duration:.2f}")
            cases.append(row)

    # 片库对账：下载完成后必须能在 library.scan 里看到同一路径。
    rows = _library_rows(str(downloads))
    for row in cases:
        if row.get("kind") != "download":
            continue
        path = str((row.get("artifact") or {}).get("path") or "")
        hit = next((r for r in rows if os.path.normcase(str(r.get("path") or ""))
                    == os.path.normcase(path)), None) if path else None
        row.setdefault("validation", {})["library_hit"] = bool(hit)
        row["validation"]["library_path"] = str(hit.get("path") or "") if hit else ""
        row["validation"]["library_episode"] = int(hit.get("episode") or 0) if hit else 0
        if not hit:
            row["passed"] = False
            row["failure_reason"] = (row.get("failure_reason") or "") + "；片库未对账到文件"

    # 片库截图：只显示本沙箱里的两条下载，避免把用户真实追更库带入证据。
    try:
        import juhe.library as _library
        _library.find_updater_dir = lambda: ""

        from juhe.ui.pages import LibraryPage

        lp = LibraryPage(settings)
        lp.resize(1280, 800)
        lp.show()
        app.processEvents()
        try:
            lp.reload()
        except Exception:
            pass
        end = time.time() + 2
        while time.time() < end:
            app.processEvents()
            time.sleep(0.08)
        lp.grab().save(str(out_dir / "downloads-library.png"), "PNG")
        lp.close()
        app.processEvents()
    except Exception as exc:  # noqa: BLE001
        print(f"library screenshot skipped: {type(exc).__name__}: {exc}",
              file=sys.stderr)

    try:
        page.close()
    except Exception:
        pass
    app.processEvents()
    _atomic_json(out_dir / "real-cases.json", {"mode": "real", "cases": cases,
                                                "generated_at": _now_iso()})
    print(json.dumps({
        "real_cases": len(cases),
        "play": sum(1 for c in cases if c.get("kind") == "play" and c.get("passed")),
        "download": sum(1 for c in cases if c.get("kind") == "download" and c.get("passed")),
    }, ensure_ascii=False))
    return 0 if all(c.get("passed") for c in cases) else 1


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
def merge(out_dir: Path) -> int:
    fixture_p = out_dir / "fixture-cases.json"
    real_p = out_dir / "real-cases.json"
    if not fixture_p.exists() or not real_p.exists():
        print("missing fixture/real result json", file=sys.stderr)
        return 2
    fixture = json.loads(fixture_p.read_text(encoding="utf-8")).get("cases", [])
    real = json.loads(real_p.read_text(encoding="utf-8")).get("cases", [])
    cases = list(fixture) + list(real)
    passed = [c for c in cases if c.get("passed")]
    play = [c for c in cases if c.get("kind") == "play"]
    dl = [c for c in cases if c.get("kind") == "download"]
    missing = 0
    for c in dl:
        p = str((c.get("artifact") or {}).get("path") or "")
        if not p or not os.path.isfile(p):
            missing += 1
    residual = sum(1 for c in cases
                   if (c.get("validation") or {}).get("notice_visible")
                   or (c.get("validation") or {}).get("final_state") in ("fail", "cancel"))
    over = sum(1 for c in dl
               if float(((c.get("artifact") or {}).get("size_mb") or 0)) > 50)
    summary = {
        "round": 10,
        "generated_at": _now_iso(),
        "environment": "Windows / PySide6 offscreen / command line",
        "requirements": {
            "fixture_offline": 5,
            "real_search_play": 3,
            "real_download_le_50mb": 2,
        },
        "summary": {
            "total": len(cases),
            "passed": len(passed),
            "sandbox_cases": sum(1 for c in cases if c.get("mode") == "fixture_offline"),
            "real_network_cases": sum(1 for c in cases if c.get("mode") == "real_network"),
            "play_cases": len(play),
            "download_cases": len(dl),
            "files_missing": missing,
            "error_residual": residual,
            "downloads_over_50mb": over,
            "all_usable": len(passed) == 10 and missing == 0 and residual == 0,
        },
        "cases": cases,
    }
    _atomic_json(out_dir / "e2e-summary.json", summary)
    print(json.dumps(summary["summary"], ensure_ascii=False))
    return 0 if summary["summary"]["all_usable"] else 1


def run_all(out_dir: Path, sample: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    _fresh_dir(out_dir / "_sandbox_fixture")
    _fresh_dir(out_dir / "_sandbox_real")
    for name in ("downloads_fixture", "downloads_real"):
        _fresh_dir(out_dir / name)
    env = os.environ.copy()
    for mode, script in (("fixture", "fixture"), ("real", "real")):
        cmd = [sys.executable, str(Path(__file__).resolve()), "--mode", mode,
               "--out", str(out_dir), "--sample", str(sample)]
        p = subprocess.run(cmd, cwd=str(ROOT), env=env, text=True,
                           capture_output=True)
        print(f"[{mode}] rc={p.returncode}", file=sys.stderr)
        if p.stdout.strip():
            print(p.stdout.strip(), file=sys.stderr)
        if p.stderr.strip():
            print(p.stderr.strip(), file=sys.stderr)
        if p.returncode != 0:
            # 仍然汇总，便于看到失败项；最终返回非 0。
            pass
    return merge(out_dir)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["fixture", "real", "all", "merge"], default="all")
    ap.add_argument("--all", action="store_true", help="等价于 --mode all")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--sample", default=str(DEFAULT_SAMPLE))
    args = ap.parse_args()
    if args.all:
        args.mode = "all"
    out_dir = Path(args.out).resolve()
    sample = Path(args.sample).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.mode == "fixture":
        return run_fixture(out_dir, sample)
    if args.mode == "real":
        return run_real(out_dir)
    if args.mode == "merge":
        return merge(out_dir)
    return run_all(out_dir, sample)


if __name__ == "__main__":
    raise SystemExit(main())
