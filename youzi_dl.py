#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
柚子短剧（youzidj.com）视频下载爬虫 —— 仅供个人本地保存，请勿再分发或上传。

命令行用法示例：
    python youzi_dl.py https://youzidj.com/dramas/hypnotized-glasses/season-1/episode-13/
    python youzi_dl.py <单集链接> --jobs 8 --quality 1280
    python youzi_dl.py --series https://youzidj.com/dramas/hypnotized-glasses/ --season 1 --list
    python youzi_dl.py --series https://youzidj.com/dramas/hypnotized-glasses/ --season 1

图形界面见同目录 youzi_gui.py（本模块的 logger / progress_hook / stop_event 供其接管输出）。
只依赖 Python 标准库；合并分片时优先调用 ffmpeg（没有 ffmpeg 也能输出可播放的 mp4）。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import http.client
import http.cookiejar
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

BASE = "https://youzidj.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


# ---------------------------------------------------------------------------
# 与图形界面共用的钩子（命令行模式下保持原有输出行为）
# ---------------------------------------------------------------------------
def _console_log(msg: str = "") -> None:
    print(msg)


logger = _console_log            # callable(str)：所有用户可见文字
progress_hook = None             # callable(done, total, bytes_done, speed, eta, pct)
stop_event = threading.Event()   # 置位后各下载环节尽快退出


def log(msg: str = "") -> None:
    """统一输出口，GUI 可把 logger 换成写入日志面板的函数。"""
    try:
        logger(msg)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# HTTP 会话
# ---------------------------------------------------------------------------
class Http:
    """带 Cookie、重试与浏览器化请求头的极简会话。"""

    def __init__(self, timeout: int = 45, retries: int = 4, proxy: str | None = None):
        self.timeout = timeout
        self.retries = retries
        self.jar = http.cookiejar.CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(self.jar)]
        if proxy:
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        self.opener = urllib.request.build_opener(*handlers)
        self.lock = threading.Lock()

    def _headers(self, referer: str | None, extra: dict | None) -> dict:
        h = {
            "User-Agent": UA,
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": referer or BASE + "/",
            # 站点会校验请求是否来自自家页面；缺 Origin 直接 403「请求来源无效」
            "Origin": BASE,
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Dest": "empty",
        }
        if extra:
            h.update(extra)
        return h

    def cookie_header(self) -> str:
        with self.lock:
            return "; ".join(f"{c.name}={c.value}" for c in self.jar)

    def request(self, url, method="GET", body=None, headers=None, referer=None):
        """返回 (status, bytes, headers dict)；网络类错误按指数退避重试。"""
        h = self._headers(referer, headers)
        data = body.encode("utf-8") if isinstance(body, str) else body
        last_err = None
        for attempt in range(self.retries):
            req = urllib.request.Request(url, data=data, headers=h, method=method)
            try:
                with self.opener.open(req, timeout=self.timeout) as resp:
                    return resp.status, resp.read(), dict(resp.headers)
            except urllib.error.HTTPError as e:
                payload = b""
                try:
                    payload = e.read()
                except Exception:
                    pass
                if e.code == 429 or 500 <= e.code < 600:
                    last_err = RuntimeError(f"HTTP {e.code}")
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return e.code, payload, dict(e.headers)
            except (urllib.error.URLError, ssl.SSLError, socket.timeout,
                    http.client.HTTPException, ConnectionError, OSError) as e:
                last_err = e
                time.sleep(1.0 * (attempt + 1))
                continue
        raise RuntimeError(f"请求失败：{url}（{last_err}）")

    def get_text(self, url, referer=None) -> str:
        st, body, _ = self.request(url, referer=referer)
        if st != 200:
            raise RuntimeError(f"HTTP {st}：{url} {body[:200]!r}")
        return body.decode("utf-8", "replace")


# ---------------------------------------------------------------------------
# 页面解析
# ---------------------------------------------------------------------------
def parse_episode(html: str, url: str) -> dict:
    """从剧集页 HTML 提取视频 id、时长、标题等元信息。"""

    def find(pattern, default=None):
        m = re.search(pattern, html, re.S)
        return m.group(1) if m else default

    meta = {
        "page_url": url,
        "video_id": find(r'data-video="([^"]+)"'),
        "media_version": find(r'data-version="([^"]+)"'),
        "work_id": find(r'data-work="([^"]+)"'),
        "price": find(r'data-price="([^"]+)"', "0"),
        "age_confirmed": find(r'data-age-confirmed="([^"]+)"', "true"),
        "title": find(r'<meta property="og:title" content="([^"]*)"') or find(r"<title>([^<]*)</title>"),
        "poster": find(r'<meta property="og:image" content="([^"]*)"'),
    }
    if not meta["video_id"]:
        raise RuntimeError("页面里没找到视频 id（data-video），可能链接不对或页面结构变了。")

    m = re.search(r"/dramas/([^/]+)/season-(\d+)/episode-(\d+)/?", url)
    if m:
        meta["slug"], meta["season"], meta["episode"] = m.group(1), int(m.group(2)), int(m.group(3))
    else:
        meta.setdefault("season", 1)
        meta.setdefault("episode", 1)

    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            data = json.loads(block)
        except Exception:
            continue
        if data.get("@type") == "TVEpisode":
            series = data.get("partOfSeries") or {}
            meta["series_name"] = series.get("name") or data.get("name")
            meta["episode_number"] = data.get("episodeNumber", meta.get("episode"))
            meta["date_published"] = data.get("datePublished")
            meta["description"] = data.get("description")
        if data.get("@type") == "VideoObject":
            meta["duration_iso"] = data.get("duration")
            content = data.get("contentUrl")
            if content:
                meta["content_url"] = content

    meta.setdefault("series_name", meta.get("slug") or "youzi")
    if not meta.get("episode_number"):
        meta["episode_number"] = meta.get("episode")
    return meta


def iso_duration_to_seconds(iso: str | None) -> int | None:
    if not iso:
        return None
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?", iso)
    if not m:
        return None
    h, mi, s = (float(x) if x else 0.0 for x in m.groups())
    return int(h * 3600 + mi * 60 + s)


# ---------------------------------------------------------------------------
# 播放凭证 / 播放列表
# ---------------------------------------------------------------------------
def bootstrap_account(http: Http) -> dict:
    """创建（或复用）匿名访客账号，服务器用 Set-Cookie 下发 eden_account。"""
    st, body, _ = http.request(BASE + "/api/account/bootstrap", method="POST",
                               body=b"{}", headers={"Content-Type": "application/json"},
                               referer=BASE + "/")
    if st != 200:
        raise RuntimeError(f"账号初始化失败 HTTP {st}: {body[:200]!r}")
    return json.loads(body.decode("utf-8", "replace"))


def get_playback_token(http: Http, video_id: str, page_url: str, retry: bool = True) -> dict:
    """POST /api/playback/<video_id> 换播放凭证（m3u8 路径 + 各档 CDN 地址）。"""
    url = f"{BASE}/api/playback/{video_id}?mode=mse&startup=1"
    st, body, _ = http.request(url, method="POST", body=b"{}",
                               headers={"Content-Type": "application/json"},
                               referer=page_url)
    if st == 402:
        raise RuntimeError("该集需要解锁/付费，无法直接下载。")
    if st in (401, 403) and retry:
        bootstrap_account(http)
        return get_playback_token(http, video_id, page_url, retry=False)
    if st != 200:
        raise RuntimeError(f"获取播放凭证失败 HTTP {st}: {body[:300]!r}")
    data = json.loads(body.decode("utf-8", "replace"))
    if "url" not in data:
        raise RuntimeError(f"播放凭证格式异常：{body[:300]!r}")
    return data


def media_dir_of(token: dict) -> str:
    """取播放列表所在目录（父路径），末尾补 '/'。"""
    path = token["url"]
    return path.rsplit("/", 1)[0] + "/"


def variant_list(token: dict) -> list[tuple[str, str, str]]:
    """返回 [(变体目录键, CDN 前缀, 分辨率)]，按分辨率从高到低。

    变体键有两种形态：`1280/`（根目录，常是预览版）和
    `delivery-v2/<hash>/1280/`（完整交付路径）。同档位优先取后者。
    """
    variants = (token.get("directDelivery") or {}).get("variants") or {}
    raw = []
    for key, cdn in variants.items():
        m = re.search(r"(\d+)/?$", key)
        if m:
            raw.append((key if key.endswith("/") else key + "/", cdn, m.group(1)))
    best: dict[str, tuple[str, str, str]] = {}
    for key, cdn, res in raw:
        cur = best.get(res)
        if cur is None or len(key) > len(cur[0]):
            best[res] = (key, cdn, res)
    return sorted(best.values(), key=lambda x: int(x[2]), reverse=True)


def parse_playlist(text: str, base_url: str) -> tuple[str | None, list[tuple[str, str]]]:
    """返回 (init 分片名, [(分片名, 绝对 url)])。"""
    init = None
    segs: list[tuple[str, str]] = []
    m = re.search(r'#EXT-X-MAP:URI="([^"]+)"', text)
    if m:
        init = m.group(1)
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name = line.rsplit("/", 1)[-1].split("?")[0]
        segs.append((name, urllib.request.urljoin(base_url, line)))
    return init, segs


# ---------------------------------------------------------------------------
# 下载
# ---------------------------------------------------------------------------
def safe_name(text: str, limit: int = 80) -> str:
    text = re.sub(r"[\\/:*?\"<>|\r\n\t]", "_", text or "").strip()
    text = re.sub(r"_+", "_", text)
    return text[:limit] or "untitled"


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}GB"


def download_one(http: Http, url: str, dest: str, referer: str,
                 cookie: str, tries: int = 5) -> int:
    """下载单个分片，已存在的分片直接跳过（断点续传）。"""
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return os.path.getsize(dest)
    if stop_event.is_set():
        raise RuntimeError("已取消下载")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    last_err = None
    for attempt in range(tries):
        if stop_event.is_set():
            raise RuntimeError("已取消下载")
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Accept": "*/*", "Referer": referer, "Cookie": cookie,
            })
            with urllib.request.urlopen(req, timeout=http.timeout) as resp:
                buf = bytearray()
                while True:
                    if stop_event.is_set():
                        raise RuntimeError("已取消下载")
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    buf += chunk
            data = bytes(buf)
            if not data:
                raise RuntimeError("空响应")
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, dest)
            return len(data)
        except Exception as e:  # noqa: BLE001
            if stop_event.is_set():
                raise RuntimeError("已取消下载") from None
            last_err = e
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"分片下载失败：{url}（{last_err}）")


def fetch_segments(http: Http, playlist_url: str, referer: str, parts_dir: str,
                   jobs: int, segments: list, init: str | None, cookie: str) -> None:
    total = len(segments) + (1 if init else 0)
    done = 0
    bytes_done = 0
    t0 = time.time()
    lock = threading.Lock()

    def job(item):
        nonlocal done, bytes_done
        if stop_event.is_set():
            raise RuntimeError("已取消下载")
        name, url = item
        size = download_one(http, url, os.path.join(parts_dir, name), referer, cookie)
        with lock:
            done += 1
            bytes_done += size
            elapsed = max(time.time() - t0, 1e-6)
            speed = bytes_done / elapsed
            eta = (total - done) * (bytes_done / max(done, 1)) / speed if speed > 0 else 0
            pct = done * 100.0 / total
            if progress_hook:
                progress_hook(done, total, bytes_done, speed, eta, pct)
            else:
                sys.stdout.write(
                    f"\r  分片 {done}/{total}  {pct:5.1f}%  {human(bytes_done)}  "
                    f"{human(speed)}/s  剩余≈{int(eta)}s   ")
                sys.stdout.flush()

    tasks = [(s[0], s[1]) for s in segments]
    if init:
        tasks.insert(0, (init, urllib.request.urljoin(playlist_url, init)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futures = [pool.submit(job, t) for t in tasks]
        for f in concurrent.futures.as_completed(futures):
            f.result()  # 任一失败即抛出，已下载分片保留以便续传
    if not progress_hook:
        sys.stdout.write("\n")


def find_ffmpeg() -> str | None:
    for cand in (r"D:\ffmpeg-9.1-full_build\bin\ffmpeg.exe",
                 r"D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe"):
        if os.path.exists(cand):
            return cand
    return shutil.which("ffmpeg")


def merge_parts(parts_dir: str, init: str | None, segments: list, out_path: str) -> str:
    """按顺序拼接 init + 分片，再用 ffmpeg 无损转封装成普通 mp4。"""
    raw = os.path.join(parts_dir, "__raw.mp4")
    with open(raw, "wb") as w:
        if init:
            p = os.path.join(parts_dir, init)
            if os.path.exists(p):
                with open(p, "rb") as r:
                    shutil.copyfileobj(r, w)
        for name, _ in segments:
            p = os.path.join(parts_dir, name)
            if not os.path.exists(p):
                raise RuntimeError(f"缺少分片：{name}")
            with open(p, "rb") as r:
                shutil.copyfileobj(r, w)

    ffmpeg = find_ffmpeg()
    if ffmpeg:
        cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", raw, "-c", "copy",
               "-movflags", "+faststart", "-f", "mp4", out_path]
        # 从 pythonw（无控制台）启动控制台程序会弹出一个黑窗口一闪；CREATE_NO_WINDOW 屏蔽它
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=flags)
        if proc.returncode != 0:
            log(f"  ffmpeg 转封装失败，保留原始 fMP4：{proc.stderr.strip()[:300]}")
            shutil.move(raw, out_path)
        else:
            os.remove(raw)
            return "mp4 (ffmpeg 转封装)"
    else:
        shutil.move(raw, out_path)
        return "fMP4 直拼（未找到 ffmpeg，兼容性略低）"


# ---------------------------------------------------------------------------
# 单集 / 整季
# ---------------------------------------------------------------------------
def episode_output_name(meta: dict) -> str:
    series = safe_name(meta.get("series_name") or "youzi")
    season = int(meta.get("season") or 1)
    ep = int(meta.get("episode_number") or meta.get("episode") or 1)
    return f"{series}-S{season:02d}E{ep:02d}.mp4"


def download_episode(http: Http, page_url: str, out_dir: str, quality: str | None,
                     jobs: int, keep_parts: bool, force: bool) -> str | None:
    log(f"\n=== {page_url}")
    html = http.get_text(page_url)
    meta = parse_episode(html, page_url)
    meta["duration_seconds"] = iso_duration_to_seconds(meta.get("duration_iso"))
    name = episode_output_name(meta)
    out_path = os.path.join(out_dir, name)
    if os.path.exists(out_path) and not force:
        log(f"  已存在，跳过：{name}")
        return out_path
    if meta.get("price") and meta["price"] != "0":
        log(f"  该集标价 {meta['price']}，可能需解锁，先尝试取凭证…")

    token = get_playback_token(http, meta["video_id"], page_url)
    variants = variant_list(token)
    if not variants:
        raise RuntimeError("播放凭证里没有可用清晰度信息。")
    chosen = None
    if quality:
        for v in variants:
            if v[2] == quality:
                chosen = v
                break
        if not chosen:
            log(f"  没有 {quality} 这一档，可选：{[v[2] for v in variants]}，改用最高档。")
    chosen = chosen or variants[0]
    key, label = chosen[0], f"{chosen[2]}p"

    mdir = media_dir_of(token)
    playlist_url = urllib.request.urljoin(BASE, f"{mdir}{key}playlist.m3u8")
    try:
        text = http.get_text(playlist_url, referer=page_url)
    except Exception:
        # 极少数集数用的是 adaptive-cmaf 主列表，退回 master.m3u8 找首个码率
        master = urllib.request.urljoin(BASE, f"{mdir}master.m3u8")
        text = http.get_text(master, referer=page_url)
        first = next(l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#"))
        playlist_url = urllib.request.urljoin(master, first)
        text = http.get_text(playlist_url, referer=page_url)
    if "#EXT-X-STREAM-INF" in text:  # 万一拿到的是多码率主列表
        first = next(l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#"))
        playlist_url = urllib.request.urljoin(playlist_url, first)
        text = http.get_text(playlist_url, referer=page_url)
    init, segments = parse_playlist(text, playlist_url)
    if not segments:
        raise RuntimeError("播放列表里没有分片。")

    parts_dir = os.path.join(out_dir, ".parts", safe_name(os.path.splitext(name)[0]))
    os.makedirs(parts_dir, exist_ok=True)
    log(f"  {meta.get('series_name')} 第{meta.get('season')}季第{meta.get('episode_number')}集 · "
        f"{label} · {len(segments)} 个分片 · 时长≈{meta.get('duration_seconds')}s")

    cookie = http.cookie_header()
    try:
        fetch_segments(http, playlist_url, page_url, parts_dir, jobs, segments, init, cookie)
    except Exception as e:
        log(f"  下载中断：{e}")
        log(f"  已下载分片保留在 {parts_dir}，重新运行会断点续传。")
        raise

    how = merge_parts(parts_dir, init, segments, out_path)
    size = os.path.getsize(out_path)

    if not keep_parts:
        shutil.rmtree(parts_dir, ignore_errors=True)
        parent = os.path.dirname(parts_dir)
        if os.path.isdir(parent) and not os.listdir(parent):
            os.rmdir(parent)
    log(f"  完成：{out_path}（{human(size)}，{how}）")
    return out_path


def list_series_episodes(http: Http, series_url: str, season: int | None) -> list[str]:
    html = http.get_text(series_url)
    links = set(re.findall(r'href="(?:https://youzidj\.com)?(/dramas/[^"/]+/season-\d+/episode-\d+/)"', html))
    urls = [BASE + p for p in links]
    if season is not None:
        urls = [u for u in urls if f"/season-{season}/" in u]

    def key(u):
        m = re.search(r"/season-(\d+)/episode-(\d+)/", u)
        return (int(m.group(1)), int(m.group(2))) if m else (99, 99)

    urls = sorted(set(urls), key=key)
    if not urls:
        raise RuntimeError("没在剧集页里找到任何集数链接，请改用单集链接下载。")
    return urls


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="柚子短剧 youzidj.com 视频下载（个人本地保存用）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("url", nargs="?", help="单集页面链接")
    ap.add_argument("--series", help="剧集合集页链接，配合 --season 下载整季")
    ap.add_argument("--season", type=int, default=None, help="指定季号（配 --series 使用，默认全部季）")
    ap.add_argument("--list", action="store_true", help="只列出集数，不下载")
    ap.add_argument("--quality", default="1280", help="清晰度（m3u8 变体目录号，如 1280；留空取最高档)")
    ap.add_argument("--out", default=None, help="输出目录（默认：脚本同级的 downloads）")
    ap.add_argument("--jobs", type=int, default=8, help="分片并发下载线程数（每条连接约 0.5MB/s，并发越高越快）")
    ap.add_argument("--keep-parts", action="store_true", help="保留下载后的分片文件")
    ap.add_argument("--force", action="store_true", help="已存在同名成品时重新下载")
    ap.add_argument("--proxy", default=None, help="HTTP(S) 代理，如 http://127.0.0.1:7890")
    ap.add_argument("--retries", type=int, default=4, help="单请求重试次数")
    args = ap.parse_args(argv)

    if not args.url and not args.series:
        ap.print_help()
        return 2

    out_dir = (os.path.abspath(args.out) if args.out else
               os.path.join(os.path.dirname(os.path.abspath(__file__)), "downloads"))
    os.makedirs(out_dir, exist_ok=True)
    stop_event.clear()

    http = Http(retries=args.retries, proxy=args.proxy)
    try:
        bootstrap_account(http)
    except Exception as e:  # noqa: BLE001
        log(f"访客账号初始化失败，将继续尝试：{e}")

    try:
        if args.series:
            urls = list_series_episodes(http, args.series, args.season)
            log(f"共 {len(urls)} 集：")
            for u in urls:
                log("  " + u)
            if args.list:
                return 0
            ok, fail = 0, []
            t0 = time.time()
            for i, u in enumerate(urls, 1):
                log(f"\n[{i}/{len(urls)}]")
                try:
                    download_episode(http, u, out_dir, args.quality, args.jobs,
                                     args.keep_parts, args.force)
                    ok += 1
                except Exception as e:  # noqa: BLE001
                    fail.append((u, str(e)))
                    log(f"  失败：{e}")
            log(f"\n整季结束：成功 {ok} 集，失败 {len(fail)} 集，用时 {int(time.time() - t0)}s")
            for u, err in fail:
                log(f"  - {u} → {err}")
            return 0 if not fail else 1

        download_episode(http, args.url, out_dir, args.quality, args.jobs,
                         args.keep_parts, args.force)
        return 0
    except KeyboardInterrupt:
        log("\n已中断（已下载的分片可续传）")
        return 130
    except Exception as e:  # noqa: BLE001
        log(f"\n出错：{e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
