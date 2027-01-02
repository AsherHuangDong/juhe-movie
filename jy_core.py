#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
聚影核心：源配置 / 适配器（direct·youzi·generic）/ 下载引擎 / 进度与取消。

设计约束：
- 只连用户配置的源，不发任何第三方请求；
- 适配层输出统一的条目结构，下载与播放不感知站点差异；
- 不绕过付费墙与 DRM：遇到 401/402/DRM 直接报原因。
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

APP_DIR = os.path.dirname(os.path.abspath(__file__))
YOUZI_DIR = APP_DIR
if YOUZI_DIR not in sys.path:
    sys.path.insert(0, YOUZI_DIR)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

MEDIA_EXT = (".mp4", ".m3u8", ".m3u", ".m4v", ".webm", ".mov", ".ts")
STOP = threading.Event()
CONF = {
    "out": os.path.join(APP_DIR, "downloads"),
    "cache": os.path.join(APP_DIR, "jy_cache"),
    "jobs_file": os.path.join(APP_DIR, "jy_jobs.json"),
    "sources_file": os.path.join(APP_DIR, "jy_sources.json"),
    "state_file": os.path.join(APP_DIR, "jy_state.json"),
    "jobs": 8,          # 单集内分片并发
    "quality": "",      # 空 = 最高档
}


def human(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}GB"


def safe_name(text: str, limit: int = 90) -> str:
    text = re.sub(r"[\\/:*?\"<>|\r\n\t]", "_", text or "").strip()
    text = re.sub(r"_+", "_", text)
    return text[:limit] or "untitled"


def find_ffmpeg() -> str | None:
    for cand in (r"D:\ffmpeg-9.1-full_build\bin\ffmpeg.exe",
                 r"D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe"):
        if os.path.exists(cand):
            return cand
    return shutil.which("ffmpeg")


# ---------------------------------------------------------------------------
# 极简 HTTP（每站点独立 Cookie / Referer）
# ----------------------------------------------------------------------------
class Net:
    def __init__(self, timeout: int = 25):
        self.timeout = timeout

    def get(self, url, referer=None, cookie=None, headers=None,
            method="GET", body=None, retries=3):
        h = {"User-Agent": UA, "Accept": "*/*",
             "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
        if referer:
            h["Referer"] = referer
        if cookie:
            h["Cookie"] = cookie
        if headers:
            h.update(headers)
        data = body.encode("utf-8") if isinstance(body, str) else body
        last = None
        for i in range(max(1, retries)):
            req = urllib.request.Request(url, data=data, headers=h, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return r.status, r.read(), dict(r.headers)
            except urllib.error.HTTPError as e:
                payload = b""
                try:
                    payload = e.read()
                except Exception:
                    pass
                if e.code in (429,) or 500 <= e.code < 600:
                    last = f"HTTP {e.code}"
                    time.sleep(1.2 * (i + 1))
                    continue
                return e.code, payload, dict(e.headers)
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(0.9 * (i + 1))
        raise RuntimeError(f"请求失败：{urllib.parse.urlsplit(url).netloc}（{last}）")

    def text(self, url, referer=None, cookie=None, headers=None) -> str:
        st, body, _ = self.get(url, referer=referer, cookie=cookie, headers=headers)
        if st != 200:
            raise RuntimeError(f"HTTP {st}：{url}")
        return body.decode("utf-8", "replace")


NET = Net()


# ---------------------------------------------------------------------------
# 源配置
# ---------------------------------------------------------------------------
DEFAULT_SOURCES = [
    {"id": "youzi", "name": "柚子短剧", "base": "https://youzidj.com", "kind": "youzi",
     "search_url": "https://youzidj.com/api/catalogue/search?q={q}", "enabled": True,
     "note": "站内接口：目录搜索 + 季集解析"},
    {"id": "yeguo", "name": "野果短剧", "base": "https://yeguodj.com", "kind": "generic",
     "search_url": "https://yeguodj.com/search/?q={q}", "enabled": True,
     "note": "页面探测：搜索页抓条目，详情页嗅探 m3u8/mp4"},
    {"id": "direct", "name": "本机直链", "base": "", "kind": "direct",
     "search_url": "", "enabled": True, "note": "粘贴 mp4/m3u8 地址即用"},
]


def load_sources() -> list[dict]:
    p = CONF["sources_file"]
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                items = json.load(f)
            if isinstance(items, list) and items:
                return items
        except Exception:
            pass
    save_sources(DEFAULT_SOURCES)
    return [dict(x) for x in DEFAULT_SOURCES]


def save_sources(items: list[dict]) -> None:
    tmp = CONF["sources_file"] + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONF["sources_file"])


# ---------------------------------------------------------------------------
# 通用页面嗅探（generic）
# ----------------------------------------------------------------------------
_MEDIA_RE = re.compile(r'(?:https?:)?//[^\s"\'<>\\]+?\.(?:m3u8|mp4|m4v|webm)(?:\?[^\s"\'<>\\]*)?', re.I)
_BARE_RE = re.compile(r'"(/[^\s"\'<>]+?\.(?:m3u8|mp4))"', re.I)


def sniff_media(html: str, base: str) -> list[tuple[str, str]]:
    """返回 [(绝对 url, 'm3u8'|'mp4')]，m3u8 优先。只接受路径真的以媒体扩展名结尾的地址。"""
    found = []
    for m in _MEDIA_RE.finditer(html):
        found.append((urllib.parse.urljoin(base, m.group(0)), m.group(0)))
    for m in _BARE_RE.finditer(html):
        found.append((urllib.parse.urljoin(base, m.group(1)), m.group(1)))
    for m in re.finditer(r'<(?:video|source)[^>]+src="([^"]+)"', html, re.I):
        found.append((urllib.parse.urljoin(base, m.group(1)), m.group(1)))
    for m in re.finditer(r'"contentUrl"\s*:\s*"([^"]+)"', html, re.I):
        found.append((urllib.parse.urljoin(base, m.group(1)), m.group(1)))
    seen, out = set(), []
    for url, raw in found:
        if url in seen or url.startswith("data:"):
            continue
        path = urllib.parse.urlsplit(url).path.lower()
        if not path.endswith((".m3u8", ".m3u", ".mp4", ".m4v", ".webm", ".mov")):
            continue
        seen.add(url)
        kind = "m3u8" if path.endswith((".m3u8", ".m3u")) else "mp4"
        out.append((url, kind))
    out.sort(key=lambda x: 0 if x[1] == "m3u8" else 1)
    return out


_EP_LINK_RE = re.compile(
    r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)


def sniff_episodes(html: str, base: str) -> list[dict]:
    """从页面 a 标签里找「第 N 集 / EP N / E N」形态的选集链接。"""
    hits = []
    for m in _EP_LINK_RE.finditer(html):
        href, label = m.group(1), re.sub(r"<[^>]+>", " ", m.group(2))
        label = re.sub(r"\s+", " ", label).strip()[:60]
        em = re.search(r"第\s*(\d{1,4})\s*集", label) or re.search(r"(?:EP|E)\s*(\d{1,4})", label, re.I)
        if not em:
            continue
        hits.append({"ep": int(em.group(1)), "name": label or f"第{em.group(1)}集",
                     "url": urllib.parse.urljoin(base, href)})
    if len(hits) < 3:
        return []
    seen, out = set(), []
    for h in hits:
        if h["url"] in seen:
            continue
        seen.add(h["url"])
        out.append(h)
    out.sort(key=lambda x: x["ep"])
    return out


def page_meta(html: str, base: str) -> dict:
    def first(p):
        m = re.search(p, html, re.S | re.I)
        return m.group(1).strip() if m else ""
    title = first(r'<meta property="og:title" content="([^"]*)"') or first(r"<title>([^<]*)</title>")
    title = re.sub(r"\s+[-|_]\s+.*$", "", title) if title.count("|") or title.count("_") else title
    cover = first(r'<meta property="og:image" content="([^"]*)"')
    return {"title": title or base, "cover": urllib.parse.urljoin(base, cover) if cover else ""}


# ---------------------------------------------------------------------------
# 解析：一条 URL → 统一条目
# ---------------------------------------------------------------------------
def parse_url(url: str) -> dict:
    """返回 {ok, kind, title, cover, source, note, tags, episodes[], media{}}"""
    url = url.strip()
    if not re.match(r"^https?://", url):
        url = "https://" + url
    low = urllib.parse.urlsplit(url).path.lower()

    # 1) 直链
    if low.endswith(MEDIA_EXT):
        kind = "m3u8" if low.endswith((".m3u8", ".m3u")) else "mp4"
        title = urllib.parse.unquote(os.path.basename(low)) or "直链视频"
        note = ""
        if kind == "mp4":
            try:
                st, _, hd = NET.get(url, method="HEAD", retries=1)
                if st == 200 and hd.get("Content-Length"):
                    note = human(int(hd["Content-Length"]))
            except Exception:
                pass
        return {"ok": True, "kind": kind, "kindLabel": "直链", "title": title,
                "source": "本机直链", "note": note, "tags": [],
                "media": {"url": url, "type": kind}, "episodes": []}

    host = urllib.parse.urlsplit(url).netloc
    # 2) 已配置的站点用它的适配器
    for src in load_sources():
        base_host = urllib.parse.urlsplit(src.get("base") or "").netloc
        if base_host and base_host == host:
            if src["kind"] == "youzi":
                return _parse_youzi(url, src)
            break

    # 3) 通用探测
    return _parse_generic(url, "通用探测")


def _parse_youzi(url: str, src: dict) -> dict:
    import youzi_api as Y
    import youzi_dl as D
    http = _youzi_http(D)
    item = {"ok": True, "kind": "youzi", "kindLabel": "自建站", "source": src["name"],
            "note": "", "tags": [], "episodes": [], "media": {}}
    m = re.search(r"/dramas/([^/]+)/season-(\d+)/episode-(\d+)/", url)
    if m:
        html = http.get_text(url)
        meta = D.parse_episode(html, url)
        item["title"] = meta.get("series_name") or meta.get("title")
        item["cover"] = meta.get("poster") or ""
        name = meta.get("slug") or ""
        page = f"{D.BASE}/dramas/{name}/"
        info = Y.series_info(http, page) if name else {}
        item["tags"] = [t["name"] for t in (info.get("tags") or [])][:6]
        eps = []
        for s in (info.get("seasons") or [{"season": meta.get("season", 1), "url": page + f"season-{meta.get('season',1)}/"}]):
            try:
                for e in Y.season_episodes(http, s["url"]):
                    eps.append({"ep": e["num"], "name": e["name"], "url": e["url"],
                                "paid": e["paid"], "season": s["season"]})
            except Exception:
                continue
        if not eps:
            eps = [{"ep": meta.get("episode", 1), "name": f"第{meta.get('episode',1)}集",
                    "url": url, "paid": False, "season": meta.get("season", 1)}]
        item["episodes"] = eps
        item["note"] = f"第{meta.get('season',1)}季 · 共 {len(eps)} 集"
        return item

    info = Y.series_info(http, url)
    item["title"] = info.get("title") or url
    item["cover"] = info.get("cover") or ""
    item["tags"] = [t["name"] for t in (info.get("tags") or [])][:6]
    eps = []
    for s in info.get("seasons") or []:
        try:
            for e in Y.season_episodes(http, s["url"]):
                eps.append({"ep": e["num"], "name": e["name"], "url": e["url"],
                            "paid": e["paid"], "season": s["season"]})
        except Exception:
            continue
    if not eps and info.get("episodes"):
        eps = [{"ep": e["num"], "name": e["name"], "url": e["url"], "paid": e["paid"],
                "season": 1} for e in info["episodes"]]
    item["episodes"] = eps
    item["note"] = f"共 {len(eps)} 集" if eps else "未找到集数"
    return item


def _youzi_http(D):
    """每个线程一个会话，避免 Cookie 竞争；首次调用顺带初始化访客账号。"""
    tls = threading.local()
    h = getattr(tls, "http", None)
    if h is None:
        h = D.Http()
        try:
            D.bootstrap_account(h)
        except Exception:
            pass
        tls.http = h
    return h


def _parse_generic(url: str, source_name: str) -> dict:
    html = NET.text(url, referer=url)
    meta = page_meta(html, url)
    eps = sniff_episodes(html, url)
    media = sniff_media(html, url)
    item = {"ok": True, "kind": "generic", "kindLabel": "页面探测", "source": source_name,
            "title": meta["title"], "cover": meta["cover"], "tags": [], "note": "",
            "episodes": [], "media": {}}
    if media and not eps:
        u, kind = media[0]
        item["kind"] = "m3u8" if kind == "m3u8" else "mp4"
        item["media"] = {"url": u, "type": kind}
        item["note"] = f"嗅探到 {kind} 直链"
        return item
    if eps:
        item["episodes"] = eps
        item["note"] = f"共 {len(eps)} 集"
        if media:
            item["media"] = {"url": media[0][0], "type": media[0][1]}
        return item
    dynamic = ("/_nuxt/" in html) or ("__NEXT_DATA__" in html) or ("_payload.json" in html)
    reason = "页面里没有识别到 m3u8/mp4 直链，也没有可用的集数链接"
    if dynamic:
        reason += "；该站是动态播放器（流地址由运行时接口下发），P0 不支持，等 P1 的运行时嗅探"
    else:
        reason += "（可能需要登录或被反爬拦截）"
    return {"ok": False, "kind": "unsupported", "source": source_name, "title": meta["title"],
            "reason": reason}


# ---------------------------------------------------------------------------
# 搜索
# ----------------------------------------------------------------------------
def _youzi_search(src: dict, q: str) -> list[dict]:
    import youzi_api as Y
    import youzi_dl as D
    http = _youzi_http(D)
    res = Y.search(http, q)
    out = []
    for c in res.get("items", []):
        sub = " · ".join(x for x in [c.get("episodes"), c.get("updated")] if x)
        out.append({"title": c["title"], "url": c["url"], "cover": c.get("cover", ""),
                    "sub": sub, "source": src["id"]})
    return out


def _generic_search(src: dict, q: str) -> list[dict]:
    tpl = (src.get("search_url") or "").strip()
    base = (src.get("base") or "").strip() or tpl
    if not tpl:
        raise RuntimeError("该源没有配置搜索地址模板")
    url = tpl.replace("{q}", urllib.parse.quote(q))
    html = NET.text(url, referer=base)
    out = []
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
        raw_tag = html[max(0, m.start()):m.start() + 400]
        href = urllib.parse.urljoin(url, m.group(1))
        inner = m.group(2)
        if not re.search(r"/(?:drama|video|detail|series|play|movie|vod|show)/", href):
            continue
        # 详情页一般带数字 id；导航/分类页（/explore/、/rank/）据此排除
        if not re.search(r"/(?:[A-Za-z0-9_-]*\d[A-Za-z0-9_-]*)/?$", href):
            continue
        text = re.sub(r"<[^>]+>", " ", inner)
        text = re.sub(r"\s+", " ", text).strip()
        alt = ""
        im = re.search(r'<img[^>]+(?:alt|data-alt)="([^"]*)"', inner)
        if im:
            alt = im.group(1).strip()
        al = re.search(r'aria-label="(?:查看详情：)?([^"]*)"', raw_tag)
        label = (alt or (al.group(1) if al else "") or text)
        label = re.sub(r"^(TOP\d+|NO\.?\d+|第\d+名)\s*", "", label)
        label = re.sub(r"^\d+(?:\.\d+)?W?播放\s*", "", label, flags=re.I)
        label = re.sub(r"^(完结|更新至\d+集|全\d+集)\s*", "", label)
        # 描述型长标题：截到第一个句读
        label = re.split(r"[，。！？|]", label)[0].strip()
        if len(label) < 2:
            continue
        cover = ""
        cm = re.search(r'<img[^>]+(?:data-src|data-original|src)="([^"]+)"', inner)
        if cm and not cm.group(1).startswith("data:"):
            cover = urllib.parse.urljoin(url, cm.group(1))
        out.append({"title": label[:60], "url": href, "cover": cover, "sub": "", "source": src["id"]})
    seen, uniq = set(), []
    for x in out:
        if x["url"] in seen:
            continue
        seen.add(x["url"])
        uniq.append(x)
    return uniq[:60]
    # 同一作品可能被多个链接重复引用
    seen, uniq = set(), []
    for x in out:
        if x["url"] in seen:
            continue
        seen.add(x["url"])
        uniq.append(x)
    return uniq[:60]


SEARCHERS = {"youzi": _youzi_search, "generic": _generic_search}


def search_all(q: str, only: list[str] | None = None) -> list[dict]:
    q = (q or "").strip()
    if not q:
        return []
    groups = []
    srcs = [s for s in load_sources() if s.get("enabled") and s.get("kind") in SEARCHERS]
    if only:
        srcs = [s for s in srcs if s["id"] in only]
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(6, len(srcs) or 1)))

    def run(s):
        g = {"source": s["id"], "name": s.get("name"), "items": [], "error": None}
        fn = SEARCHERS.get(s.get("kind"))
        if not fn:
            g["error"] = "该源类型支持「链接解析」，不参与关键词搜索"
            return g
        try:
            g["items"] = fn(s, q)
        except Exception as e:  # noqa: BLE001
            g["error"] = str(e)[:200]
        return g

    futs = [pool.submit(run, s) for s in srcs]
    for f in futs:
        try:
            groups.append(f.result(timeout=20))
        except Exception as e:  # noqa: BLE001
            groups.append({"source": "?", "name": "?", "items": [], "error": str(e)[:120]})
    pool.shutdown(wait=False)
    return groups


# ---------------------------------------------------------------------------
# 下载引擎
# ----------------------------------------------------------------------------
def download_http_file(url: str, dest: str, referer: str = "", cookie: str = "",
                       on_progress=None) -> int:
    """直链下载：Range 续传，64KB 分块并检查取消。"""
    part = dest + ".part"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    have = os.path.getsize(part) if os.path.exists(part) else 0
    headers = {"User-Agent": UA, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    if cookie:
        headers["Cookie"] = cookie
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=40) as r:
        total = int(r.headers.get("Content-Length") or 0) + (have if r.status == 206 else 0)
        mode = "ab" if (have and r.status == 206) else "wb"
        if mode == "wb":
            have = 0
        done, t0, last = have, time.time(), 0.0
        with open(part, mode) as f:
            while True:
                if STOP.is_set():
                    raise RuntimeError("已取消下载")
                chunk = r.read(64 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                now = time.time()
                if on_progress and now - last > 0.4:
                    last = now
                    el = max(now - t0, 1e-6)
                    speed = (done - have) / el
                    pct = done * 100.0 / total if total else 0
                    eta = (total - done) / speed if speed > 0 and total else 0
                    on_progress(pct, speed, eta, f"{human(done)} / {human(total)}" if total else human(done))
    os.replace(part, dest)
    return os.path.getsize(dest)


def _playlist(net: Net, url: str, referer: str) -> tuple[str, str | None, list[tuple[str, str]]]:
    text = net.text(url, referer=referer)
    for _ in range(2):  # master → variant
        if "#EXT-X-STREAM-INF" not in text:
            break
        nxt = next(l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#"))
        url = urllib.parse.urljoin(url, nxt)
        text = net.text(url, referer=referer)
    init = None
    m = re.search(r'#EXT-X-MAP:URI="([^"]+)"', text)
    if m:
        init = m.group(1)
    segs = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name = line.rsplit("/", 1)[-1].split("?")[0] or f"seg{len(segs):04d}.ts"
        segs.append((name, urllib.parse.urljoin(url, line)))
    if not segs:
        raise RuntimeError("播放列表里没有分片")
    return url, init, segs


def download_m3u8(url: str, dest: str, referer: str = "", jobs: int = 8,
                  on_progress=None) -> int:
    parts = dest + ".parts"
    os.makedirs(parts, exist_ok=True)
    playlist_url, init, segs = _playlist(NET, url, referer)
    tasks = ([(init, urllib.parse.urljoin(url, init))] if init else []) + segs
    total = len(tasks)
    lock = threading.Lock()
    state = {"done": 0, "bytes": 0}
    t0 = time.time()

    def one(item):
        name, u = item
        p = os.path.join(parts, name)
        if os.path.exists(p) and os.path.getsize(p) > 0:
            size = os.path.getsize(p)
        else:
            if STOP.is_set():
                raise RuntimeError("已取消下载")
            st, body, _ = NET.get(u, referer=referer, retries=4)
            if st != 200 or not body:
                raise RuntimeError(f"分片 {name} 下载失败 HTTP {st}")
            with open(p + ".part", "wb") as f:
                f.write(body)
            os.replace(p + ".part", p)
            size = len(body)
        with lock:
            state["done"] += 1
            state["bytes"] += size
            if on_progress:
                el = max(time.time() - t0, 1e-6)
                speed = state["bytes"] / el
                pct = state["done"] * 100.0 / total
                eta = (total - state["done"]) * (state["bytes"] / max(state["done"], 1)) / speed if speed else 0
                on_progress(pct, speed, eta, f"分片 {state['done']}/{total} · {human(state['bytes'])}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futs = [pool.submit(one, t) for t in tasks]
        for f in concurrent.futures.as_completed(futs):
            f.result()

    raw = os.path.join(parts, "__raw.mp4")
    with open(raw, "wb") as w:
        for name, _ in tasks:
            p = os.path.join(parts, name)
            if not os.path.exists(p):
                raise RuntimeError(f"缺少分片 {name}")
            with open(p, "rb") as r:
                shutil.copyfileobj(r, w)
    ff = find_ffmpeg()
    if ff:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.run([ff, "-y", "-loglevel", "error", "-i", raw, "-c", "copy",
                               "-movflags", "+faststart", "-f", "mp4", dest],
                              capture_output=True, text=True, creationflags=flags)
        if proc.returncode != 0:
            shutil.move(raw, dest)
        else:
            os.remove(raw)
    else:
        shutil.move(raw, dest)
    shutil.rmtree(parts, ignore_errors=True)
    return os.path.getsize(dest)


def resolve_hls(url: str, quality: str = "") -> dict:
    """把 m3u8 直链或柚子集页解析成“可在线播放”的播放列表地址。

    返回 {playlist, referer, cookie, name, quality}；player 侧统一走本机 /hls 代理，
    避免跨域、Referer 校验与 Cookie 缺失导致的 403。
    """
    path = urllib.parse.urlsplit(url).path
    low = path.lower()
    if low.endswith((".m3u8", ".m3u")) or ".m3u8" in url:
        return {"ok": True, "playlist": url, "referer": url, "cookie": "",
                "name": os.path.basename(path) or "在线视频", "quality": "", "type": "hls"}
    if "/dramas/" in path:
        import youzi_dl as D
        http = _youzi_http(D)
        html = http.get_text(url)
        meta = D.parse_episode(html, url)
        token = D.get_playback_token(http, meta["video_id"], url)
        variants = D.variant_list(token)
        if not variants:
            raise RuntimeError("该集没有可用的播放档位")
        chosen = next((v for v in variants if quality and v[2] == str(quality)), variants[0])
        mdir = D.media_dir_of(token)
        playlist = urllib.parse.urljoin(D.BASE, f"{mdir}{chosen[0]}playlist.m3u8")
        series = meta.get("series_name") or meta.get("title") or "在线视频"
        season, ep = meta.get("season") or 1, meta.get("episode") or 1
        name = f"{series} S{int(season):02d}E{int(ep):02d}"
        return {"ok": True, "playlist": playlist, "referer": url,
                "cookie": http.cookie_header() if hasattr(http, "cookie_header") else "",
                "name": name, "quality": chosen[2], "type": "hls"}
    # 通用站：详情/选集页里通常把当前集的 m3u8 放在 data-play-src、videoSrc
    # 或 <source src>；不要只因为 URL 不是 .m3u8 就判定不可播放。
    try:
        html = NET.text(url, referer=url)
        body = html.replace("\\/", "/").replace("\\u0026", "&").replace("&amp;", "&")
        patterns = (
            r'data-play-src="([^"]+\.m3u8[^"]*)"',
            r'<(?:source|video)[^>]+src="([^"]+\.m3u8[^"]*)"',
            r'"videoSrc"\s*:\s*"([^"]+\.m3u8[^"]*)"',
            r'"playlist"\s*:\s*"([^"]+\.m3u8[^"]*)"',
            r'https?://[^"\']+\.m3u8[^"\']*',
        )
        playlist = ""
        for pat in patterns:
            m = re.search(pat, body, re.I)
            if m:
                playlist = urllib.parse.urljoin(url, m.group(1) if m.groups() else m.group(0))
                break
        if playlist:
            return {"ok": True, "playlist": playlist, "referer": url, "cookie": "",
                    "name": os.path.basename(urllib.parse.urlsplit(playlist).path) or "在线视频",
                    "quality": "", "type": "hls"}
        # 少数通用站直接是 mp4 页面
        mp4 = re.search(r'<(?:source|video)[^>]+src="([^"]+\.mp4[^"]*)"', body, re.I)
        if mp4:
            return {"ok": True, "playlist": urllib.parse.urljoin(url, mp4.group(1)),
                    "referer": url, "cookie": "", "name": "在线视频",
                    "quality": "", "type": "direct"}
    except Exception:  # noqa: BLE001
        pass
    raise RuntimeError("这个地址不是 m3u8/剧集页，无法在线播放")


def download_youzi(page_url: str, out_dir: str, jobs: int, quality: str,
                   on_progress=None) -> str:
    import youzi_dl as D
    http = _youzi_http(D)
    prev_log, prev_hook, prev_stop = D.logger, D.progress_hook, D.stop_event

    def hook(done, total, bytes_done, speed, eta, pct):
        if on_progress:
            on_progress(pct, speed, eta, f"分片 {done}/{total} · {human(bytes_done)}")

    D.logger = lambda *a, **k: None
    D.progress_hook = hook
    D.stop_event = STOP
    try:
        return D.download_episode(http, page_url, out_dir, quality or None, jobs, False, False)
    finally:
        D.logger, D.progress_hook, D.stop_event = prev_log, prev_hook, prev_stop


# ---------------------------------------------------------------------------
# 任务队列
# ----------------------------------------------------------------------------
class JobManager:
    def __init__(self):
        self.lock = threading.Lock()
        self.jobs: list[dict] = []
        self.seq = 0
        self.thread = None
        self.stop_one = threading.Event()
        self._load()

    def _load(self):
        """重启后恢复任务队列：跑着的转回排队，历史保留（最新在上）。"""
        try:
            with open(CONF["jobs_file"], encoding="utf-8") as f:
                data = json.load(f)
        except Exception:  # noqa: BLE001
            return
        if not isinstance(data, list):
            return
        for j in data[-120:]:
            if not isinstance(j, dict) or not j.get("url"):
                continue
            if j.get("state") in ("run", "wait"):
                j["state"] = "wait"
                j["speed"] = ""
                j["detail"] = "等待继续"
            self.seq = max(self.seq, int(j.get("id") or 0))
            self.jobs.append(j)

    def _save(self):
        try:
            with self.lock:
                data = [dict(j) for j in self.jobs][-120:]
            tmp = CONF["jobs_file"] + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, CONF["jobs_file"])
        except Exception:  # noqa: BLE001
            pass

    def snapshot(self) -> list[dict]:
        with self.lock:
            return [dict(j) for j in self.jobs]

    def add(self, items: list[dict]) -> list[int]:
        ids = []
        with self.lock:
            for it in items:
                self.seq += 1
                self.jobs.append({"id": self.seq, "url": it["url"], "label": it.get("label") or "视频",
                                  "title": it.get("title") or it.get("label") or "", "series": it.get("series"),
                                  "season": it.get("season"), "ep": it.get("ep"),
                                  "kind": it.get("kind") or "auto", "state": "wait",
                                  "pct": 0.0, "speed": "", "eta": 0, "detail": "", "dest": ""})
                ids.append(self.seq)
        self._save()
        self._ensure()
        return ids

    def _ensure(self):
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while True:
            with self.lock:
                nxt = next((j for j in self.jobs if j["state"] == "wait"), None)
            if not nxt:
                return
            self._run(nxt)

    def _run(self, job):
        STOP.clear()
        job["state"] = "run"
        out_dir = CONF["out"]
        os.makedirs(out_dir, exist_ok=True)

        def prog(pct, speed, eta, detail):
            job["pct"] = min(99.9, max(0.0, pct))
            job["speed"] = f"{human(speed)}/s" if speed else ""
            job["eta"] = eta
            job["detail"] = detail

        try:
            url = job["url"]
            low = urllib.parse.urlsplit(url).path.lower()
            page_like = not low.endswith(MEDIA_EXT)

            # 页面型链接（generic 单集页）先解析出真实媒体地址
            if page_like and "/dramas/" not in url and job.get("kind") != "youzi":
                info = parse_url(url)
                if info.get("media", {}).get("url"):
                    url = info["media"]["url"]
                    low = urllib.parse.urlsplit(url).path.lower()
                    job["detail"] = "已解析出直链"
                elif info.get("episodes"):
                    raise RuntimeError("这是剧集页，请在选集里勾选具体集数")
                else:
                    raise RuntimeError(info.get("reason") or "未识别到可播放地址")

            if job.get("kind") == "youzi" or "/dramas/" in urllib.parse.urlsplit(url).path:
                dest = download_youzi(url, out_dir, CONF["jobs"], CONF["quality"], prog)
            elif low.endswith((".m3u8", ".m3u")):
                name = safe_name(job.get("label") or "视频")
                if job.get("series") and job.get("ep"):
                    name = f"{safe_name(job['series'])}-S{int(job.get('season') or 1):02d}E{int(job['ep']):02d}"
                name += ".mp4"
                dest = os.path.join(out_dir, name)
                if os.path.exists(dest):
                    job.update(state="done", pct=100, detail="已存在，跳过", dest=dest)
                    return
                job["dest"] = dest  # 取消/重试时也能定位分片目录
                download_m3u8(url, dest, referer=url, jobs=CONF["jobs"], on_progress=prog)
            else:
                name = safe_name(job.get("label") or "视频")
                if job.get("series") and job.get("ep"):
                    name = f"{safe_name(job['series'])}-S{int(job.get('season') or 1):02d}E{int(job['ep']):02d}"
                if not name.lower().endswith((".mp4", ".mkv", ".webm", ".mov")):
                    name += ".mp4"
                dest = os.path.join(out_dir, name)
                if os.path.exists(dest):
                    job.update(state="done", pct=100, detail="已存在，跳过", dest=dest)
                    return
                job["dest"] = dest
                download_http_file(url, dest, referer=url, on_progress=prog)
            job.update(state="done", pct=100.0, speed="", eta=0,
                       dest=dest, detail=f"{human(os.path.getsize(dest))}")
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            job["state"] = "cancel" if ("取消" in msg or STOP.is_set()) else "fail"
            job["detail"] = msg[:160]
        finally:
            self._save()

    def cancel(self, ids=None):
        STOP.set()
        self.stop_one.set()
        with self.lock:
            for j in self.jobs:
                if j["state"] == "wait":
                    j["state"] = "cancel"
                    j["detail"] = "已取消"
        self._save()

    def retry(self):
        with self.lock:
            for j in self.jobs:
                if j["state"] in ("fail", "cancel"):
                    keep = "（保留已下载分片，继续续传）" if j.get("dest") else ""
                    j.update(state="wait", pct=0, speed="", eta=0, detail="等待重试" + keep)
        self._save()
        self._ensure()

    def clear(self):
        with self.lock:
            self.jobs = [j for j in self.jobs if j["state"] in ("wait", "run")]
            keep = {self._base(j) for j in self.jobs}
        self._save()
        # 顺手清掉已结束任务遗留的分片临时目录，避免磁盘被“已取消/失败”任务长期占用
        parts_root = os.path.join(CONF["out"], ".parts")
        if os.path.isdir(parts_root):
            for name in os.listdir(parts_root):
                p = os.path.join(parts_root, name)
                if os.path.isdir(p) and name not in keep:
                    shutil.rmtree(p, ignore_errors=True)

    @staticmethod
    def _base(job):
        if job.get("series") and job.get("ep"):
            return f"{safe_name(job['series'])}-S{int(job.get('season') or 1):02d}E{int(job['ep']):02d}"
        return safe_name(job.get("label") or job.get("title") or "视频")


JOBS = JobManager()


# ---------------------------------------------------------------------------
# 本地片库
# ----------------------------------------------------------------------------
_LIB_RE = re.compile(r"^(.*?)-S(\d+)E(\d+)\.mp4$", re.I)


def scan_library() -> list[dict]:
    out = []
    if not os.path.isdir(CONF["out"]):
        return out
    state = load_state()
    for name in sorted(os.listdir(CONF["out"])):
        if not name.lower().endswith((".mp4", ".mkv", ".webm", ".mov")):
            continue
        p = os.path.join(CONF["out"], name)
        try:
            size = os.path.getsize(p)
            mtime = os.path.getmtime(p)
        except OSError:
            continue
        m = _LIB_RE.match(name)
        if m:
            out.append({"series": m.group(1), "season": int(m.group(2)), "episode": int(m.group(3)),
                        "name": name, "path": p, "size": size, "mtime": mtime, "seen": state.get(p, 0)})
        else:
            out.append({"series": os.path.splitext(name)[0], "season": 0, "episode": 0,
                        "name": name, "path": p, "size": size, "mtime": mtime, "seen": state.get(p, 0)})
    out.sort(key=lambda x: (x["series"], x["season"], x["episode"]))
    return out


def load_state() -> dict:
    try:
        with open(CONF["state_file"], "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_state(d: dict) -> None:
    tmp = CONF["state_file"] + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONF["state_file"])


def siblings(path: str) -> list[dict]:
    """同剧同季的文件，按集排序，用于播放器选集。"""
    d = os.path.dirname(path)
    base = os.path.basename(path)
    m = _LIB_RE.match(base)
    out = []
    if not os.path.isdir(d):
        return out
    for name in sorted(os.listdir(d)):
        pm = _LIB_RE.match(name)
        if not pm or not name.lower().endswith(".mp4"):
            continue
        if m and (pm.group(1) != m.group(1) or pm.group(2) != m.group(2)):
            continue
        out.append({"name": name, "path": os.path.join(d, name), "episode": int(pm.group(3))})
    out.sort(key=lambda x: x["episode"])
    return out
