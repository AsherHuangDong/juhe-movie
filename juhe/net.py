"""基础设施：HTTP 会话、HLS 播放列表解析（含 AES-128）、本机流代理。

播放走本地代理的原因：Qt/FFmpeg 后端无法为远端 media 设置自定义头，
而部分站点的分片要求 Referer/UA 校验。代理只做转发与地址重写，
解密仍由 FFmpeg 自带能力完成；下载侧由 hls.py 自己解密。

代理同时承担 HLS 预加载：播放列表里的分片会在后台缓存，命中缓存的分片按
206 Range 直接响应；进度条只显示真实连续缓存到的时长，避免“看起来加载了
一大片、点过去却还要重新下载”的假缓冲。
"""

from __future__ import annotations

import base64
import os
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Optional, Tuple

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

_local = threading.local()


def session() -> requests.Session:
    s = getattr(_local, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": UA})
        _local.s = s
    return s


def get_text(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 15) -> str:
    hdrs = dict(headers or {})
    hdrs.setdefault("User-Agent", UA)
    r = session().get(url, headers=hdrs, timeout=timeout)
    r.raise_for_status()
    if not r.encoding:
        r.encoding = "utf-8"
    return r.text


def get_bytes(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 20) -> bytes:
    hdrs = dict(headers or {})
    hdrs.setdefault("User-Agent", UA)
    r = session().get(url, headers=hdrs, timeout=timeout)
    r.raise_for_status()
    return r.content


def host_of(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url).netloc
    except Exception:
        return ""


def origin_of(url: str) -> str:
    try:
        p = urllib.parse.urlsplit(url)
        return f"{p.scheme}://{p.netloc}/"
    except Exception:
        return ""


# ---------------------------------------------------------------- HLS 解析
@dataclass
class HlsKey:
    method: str = ""
    uri: str = ""
    iv: bytes = b""


@dataclass
class HlsSegment:
    url: str
    duration: float = 0.0
    seq: int = 0
    key: Optional[HlsKey] = None
    byterange: Tuple[int, int] = (0, 0)


@dataclass
class HlsPlaylist:
    is_master: bool = False
    variants: List[Dict[str, object]] = field(default_factory=list)
    segments: List[HlsSegment] = field(default_factory=list)
    map_uri: str = ""
    endlist: bool = False


def _absolutize(base: str, uri: str) -> str:
    return urllib.parse.urljoin(base, uri.strip())


def parse_playlist(text: str, base_url: str) -> HlsPlaylist:
    """解析 m3u8：主列表返回 variants，媒体列表返回 segments（含逐段密钥）。"""
    pl = HlsPlaylist()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    cur_key: Optional[HlsKey] = None
    pending_inf: float = 0.0
    pending_range: Tuple[int, int] = (0, 0)
    seq = 0

    for line in lines:
        if line.startswith("#EXT-X-STREAM-INF"):
            pl.is_master = True
            attrs = line[len("#EXT-X-STREAM-INF:"):]
            pl.variants.append({"attrs": attrs, "url": ""})
            pending_inf = 0.0
            continue
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                seq = int(line.split(":", 1)[1])
            except Exception:
                pass
            continue
        if line.startswith("#EXT-X-KEY:"):
            attrs = line[len("#EXT-X-KEY:"):]
            method, uri, iv = "", "", b""
            for part in attrs.split(","):
                if "=" not in part:
                    continue
                k, v = part.split("=", 1)
                k, v = k.strip().upper(), v.strip().strip('"')
                if k == "METHOD":
                    method = v
                elif k == "URI":
                    uri = _absolutize(base_url, v)
                elif k == "IV":
                    hx = v.lower().replace("0x", "")
                    try:
                        iv = bytes.fromhex(hx.rjust(32, "0"))[:16]
                    except Exception:
                        iv = b""
            cur_key = HlsKey(method=method, uri=uri, iv=iv)
            continue
        if line.startswith("#EXT-X-MAP:"):
            attrs = line[len("#EXT-X-MAP:"):]
            for part in attrs.split(","):
                if part.strip().upper().startswith("URI="):
                    pl.map_uri = _absolutize(base_url, part.split("=", 1)[1].strip().strip('"'))
            continue
        if line.startswith("#EXTINF:"):
            try:
                pending_inf = float(line.split(":", 1)[1].split(",")[0])
            except Exception:
                pending_inf = 0.0
            continue
        if line.startswith("#EXT-X-BYTERANGE:"):
            try:
                rng = line.split(":", 1)[1]
                ln, off = (rng.split("@") + ["0"])[:2]
                pending_range = (int(off), int(ln))
            except Exception:
                pass
            continue
        if line.startswith("#EXT-X-ENDLIST"):
            pl.endlist = True
            continue
        if line.startswith("#"):
            continue
        # 普通行：主列表的子播放列表，或媒体分片
        if pl.is_master and pl.variants and not pl.variants[-1]["url"]:
            pl.variants[-1]["url"] = _absolutize(base_url, line)
            continue
        pl.segments.append(HlsSegment(
            url=_absolutize(base_url, line), duration=pending_inf, seq=seq,
            key=cur_key, byterange=pending_range,
        ))
        seq += 1
        pending_range = (0, 0)
        pending_inf = 0.0
    return pl


def pick_variant(variants: List[Dict[str, object]], quality: str = "") -> str:
    """按“清晰度偏好”挑子列表；默认取带宽最高。"""
    if not variants:
        return ""
    def bw(v: Dict[str, object]) -> int:
        attrs = str(v.get("attrs") or "")
        for part in attrs.split(","):
            if part.strip().upper().startswith("BANDWIDTH="):
                try:
                    return int(part.split("=", 1)[1])
                except Exception:
                    return 0
        return 0
    ordered = sorted(variants, key=bw, reverse=True)
    if not quality:
        return str(ordered[0]["url"])
    want = "".join(ch for ch in quality if ch.isdigit())
    for v in ordered:
        if want and want in str(v.get("attrs") or ""):
            return str(v["url"])
    return str(ordered[0]["url"])


# ---------------------------------------------------------------- 本机流代理
_SEG_EXT = {".ts": ".ts", ".m4s": ".m4s", ".mp4": ".mp4", ".aac": ".aac",
            ".vtt": ".vtt", ".m3u8": ".m3u8", ".key": ".key"}


def _suffix(sid: str, url: str) -> str:
    """FFmpeg 的 hls 解复用器按路径扩展名识别分片类型，代理地址必须带上。"""
    ext = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower()
    if ext not in _SEG_EXT:
        ext = ".ts"
    return f"/m/{sid}{ext}"


class _Registry:
    def __init__(self) -> None:
        self._data: Dict[str, Tuple[str, Dict[str, str]]] = {}
        self._inline: Dict[str, bytes] = {}
        self._inline_order: List[str] = []
        self._seq = 0
        self._lock = threading.Lock()

    def put(self, url: str, headers: Dict[str, str]) -> str:
        with self._lock:
            self._seq += 1
            sid = f"{self._seq:x}"
            self._data[sid] = (url, dict(headers))
            return sid

    def put_inline(self, body: bytes) -> str:
        """登记本地生成的 HLS 播放列表；预览片段不需要再走远端。"""
        with self._lock:
            self._seq += 1
            sid = f"{self._seq:x}"
            self._inline[sid] = body
            self._inline_order.append(sid)
            while len(self._inline_order) > 32:
                old = self._inline_order.pop(0)
                self._inline.pop(old, None)
            return sid

    def get(self, sid: str) -> Optional[Tuple[str, Dict[str, str]]]:
        with self._lock:
            return self._data.get(sid)

    def get_inline(self, sid: str) -> Optional[bytes]:
        with self._lock:
            return self._inline.get(sid)


_registry = _Registry()

# --------------------------------------------------------------- HLS 预加载缓存
# 代理层自己缓存已经下载过的分片，并把“从 0 开始连续缓存的时长”反馈给播放页。
# 这样进度条上的浅色区域是真正已经落进内存的分片，点击该区域时不会重新走外网。
_CACHE_LIMIT = 512 * 1024 * 1024
_cache_lock = threading.RLock()
_segment_cache: Dict[str, Tuple[bytes, str]] = {}
_segment_order: List[str] = []
_cache_bytes = 0
_segment_locks: Dict[str, threading.Lock] = {}
_hls_lock = threading.RLock()
_hls_states: Dict[str, "_HlsState"] = {}
_seg_meta: Dict[str, Tuple[str, int]] = {}
_cache_meta: Dict[str, Tuple[str, int]] = {}
# 主列表（master playlist）本身没有分片，真正预取的是某个清晰度子列表。
# 没有这层映射时，播放页拿主列表地址查缓存永远只能得到 0。
_hls_children: Dict[str, Tuple[str, ...]] = {}
_hls_alias: Dict[str, str] = {}


@dataclass
class _HlsState:
    key: str
    segments: List[HlsSegment]
    headers: Dict[str, str]
    map_uri: str = ""
    cached: List[bool] = field(init=False)
    lock: threading.Lock = field(default_factory=threading.Lock)
    stop: threading.Event = field(default_factory=threading.Event)
    thread: Optional[threading.Thread] = None
    created: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        self.cached = [False] * len(self.segments)

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=_prefetch_hls, args=(self,), daemon=True)
        self.thread.start()

    def mark(self, index: int) -> None:
        if 0 <= index < len(self.cached):
            with self.lock:
                self.cached[index] = True

    def unmark(self, index: int) -> None:
        if 0 <= index < len(self.cached):
            with self.lock:
                self.cached[index] = False

    def is_cached(self, index: int) -> bool:
        with self.lock:
            return 0 <= index < len(self.cached) and self.cached[index]

    def buffered_ms(self) -> int:
        total = 0.0
        with self.lock:
            for i, seg in enumerate(self.segments):
                if not self.cached[i]:
                    break
                total += max(0.0, float(seg.duration or 0.0))
        return int(total * 1000)


def _segment_lock(url: str) -> threading.Lock:
    with _cache_lock:
        lk = _segment_locks.get(url)
        if lk is None:
            lk = threading.Lock()
            _segment_locks[url] = lk
        return lk


def _cache_get(url: str) -> Optional[Tuple[bytes, str]]:
    with _cache_lock:
        return _segment_cache.get(url)


def _cache_put(url: str, body: bytes, ctype: str) -> None:
    global _cache_bytes
    evicted: List[str] = []
    with _cache_lock:
        old = _segment_cache.get(url)
        if old is not None:
            _cache_bytes -= len(old[0])
            try:
                _segment_order.remove(url)
            except ValueError:
                pass
        _segment_cache[url] = (body, ctype)
        _segment_order.append(url)
        _cache_bytes += len(body)
        while _cache_bytes > _CACHE_LIMIT and _segment_order:
            victim = _segment_order.pop(0)
            if victim == url:
                _segment_order.append(victim)
                break
            old = _segment_cache.pop(victim, None)
            if old is not None:
                _cache_bytes -= len(old[0])
                evicted.append(victim)
    # 被淘汰的分片不能再算进“已缓存”，否则进度条会再次变成假的。
    for victim in evicted:
        info = _cache_meta.get(victim)
        if not info or info[1] < 0:
            continue
        with _hls_lock:
            state = _hls_states.get(info[0])
        if state is not None:
            state.unmark(info[1])


def _mark_segment_cached(key: str, index: int) -> None:
    """把当前播放会话里已命中的分片标回缓存位图。

    切集/换线会重建 _HlsState，但内存分片仍然在；命中缓存时必须补标，
    否则进度条会把已经缓存过的分片重新算成 0。
    """
    with _hls_lock:
        state = _hls_states.get(key)
    if state is not None:
        state.mark(index)


def _load_segment(url: str, headers: Dict[str, str], key: str, index: int) -> Tuple[bytes, str]:
    """下载并缓存单个 HLS 分片；同一 URL 的并发请求只下载一次。"""
    got = _cache_get(url)
    if got is not None:
        _mark_segment_cached(key, index)
        return got
    with _segment_lock(url):
        got = _cache_get(url)
        if got is not None:
            _mark_segment_cached(key, index)
            return got
        hdrs = dict(headers)
        hdrs.setdefault("User-Agent", UA)
        r = session().get(url, headers=hdrs, timeout=25)
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code}")
        body = r.content
        ctype = r.headers.get("Content-Type") or "application/octet-stream"
        _cache_put(url, body, ctype)
        _mark_segment_cached(key, index)
        return body, ctype


def _prefetch_worker(state: _HlsState, cursor: List[int], cursor_lock: threading.Lock) -> None:
    while not state.stop.is_set():
        with cursor_lock:
            index = cursor[0]
            if index >= len(state.segments):
                return
            cursor[0] += 1
        if state.is_cached(index):
            continue
        try:
            _load_segment(state.segments[index].url, state.headers, state.key, index)
        except Exception:
            if state.stop.is_set():
                return
            time.sleep(0.25)
            try:
                _load_segment(state.segments[index].url, state.headers, state.key, index)
            except Exception:
                state.stop.set()
                return


def _prefetch_hls(state: _HlsState) -> None:
    """并行预取分片，进度条只表示真正完成的分片，不伪造加载。"""
    time.sleep(0.3)
    cursor = [0]
    cursor_lock = threading.Lock()
    workers = [threading.Thread(target=_prefetch_worker,
                                args=(state, cursor, cursor_lock), daemon=True)
               for _ in range(3)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()


def _bind_hls_child(child: str) -> None:
    """把子列表绑定到包含它的主列表；默认只认第一个实际预取的子列表。"""
    with _hls_lock:
        for master, children in _hls_children.items():
            if child in children:
                _hls_alias.setdefault(master, child)


def _hls_state_for_key(key: str) -> Optional[_HlsState]:
    """按主列表或子列表地址找预取状态；主列表沿 alias 找到真实子列表。"""
    current = str(key or "")
    seen = set()
    with _hls_lock:
        while current and current not in seen:
            seen.add(current)
            state = _hls_states.get(current)
            if state is not None:
                return state
            current = _hls_alias.get(current, "")
        # 极端情况下 alias 还没建立，但主列表的某个子列表已经有状态。
        children = _hls_children.get(str(key or ""))
        if children:
            states = [_hls_states.get(child) for child in children]
            states = [state for state in states if state is not None]
            if states:
                return max(states, key=lambda item: item.buffered_ms())
    return None


def _hls_state_for(key: str, segments: List[HlsSegment], headers: Dict[str, str],
                   map_uri: str = "") -> _HlsState:
    with _hls_lock:
        state = _hls_states.get(key)
        if state is None:
            state = _HlsState(key=key, segments=segments, headers=dict(headers),
                              map_uri=str(map_uri or ""))
            _hls_states[key] = state
        elif map_uri and state.map_uri != map_uri:
            state.map_uri = str(map_uri)
        _bind_hls_child(key)
        return state


def _retain_hls(key: str) -> None:
    with _hls_lock:
        keep = {str(key or "")}
        for master, children in _hls_children.items():
            if master == key or key in children:
                keep.add(master)
                keep.update(children)
        target = _hls_alias.get(str(key or ""))
        if target:
            keep.add(target)
        for old_key, state in list(_hls_states.items()):
            if old_key not in keep:
                state.stop.set()
                _hls_states.pop(old_key, None)
        for master in list(_hls_children):
            if master not in keep:
                _hls_children.pop(master, None)
        for master, child in list(_hls_alias.items()):
            if master not in keep or child not in keep:
                _hls_alias.pop(master, None)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # 静默
        return

    def _fail(self, code: int, msg: str) -> None:
        body = msg.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _fetch(self, url: str, headers: Dict[str, str], rng: str) -> requests.Response:
        hdrs = dict(headers)
        hdrs.setdefault("User-Agent", UA)
        if rng:
            hdrs["Range"] = rng
        return session().get(url, headers=hdrs, timeout=20, stream=True)

    def _send_bytes(self, body: bytes, ctype: str, rng: str = "") -> None:
        """支持 Range 的本地响应；缓存分片被 FFmpeg 请求时按 206 返回。"""
        start, end = 0, len(body) - 1
        partial = False
        spec = (rng or "").strip()
        if spec.lower().startswith("bytes="):
            part = spec[6:].split(",", 1)[0].strip()
            if "-" in part:
                a, b = part.split("-", 1)
                try:
                    if a:
                        start = max(0, int(a))
                        end = min(end, int(b) if b else len(body) - 1)
                    elif b:
                        start = max(0, len(body) - int(b))
                except ValueError:
                    start, end = 0, len(body) - 1
                if start >= len(body):
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{len(body)}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if end >= start:
                    partial = True
        if partial:
            data = body[start:end + 1]
            self.send_response(206)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(body)}")
            self.send_header("Content-Length", str(len(data)))
        else:
            data = body
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Type", ctype)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        if parsed.path.startswith("/m/"):
            sid = parsed.path[3:].split(".")[0]
            inline = _registry.get_inline(sid)
            if inline is not None:
                return self._send_bytes(inline, "application/vnd.apple.mpegurl")
            entry = _registry.get(sid)
            if not entry:
                return self._fail(404, "unknown media")
            url, headers = entry
            rng = self.headers.get("Range", "")

            # 已登记为 HLS 分片：优先从内存缓存返回，拖动到已缓存位置时不再访问外网。
            meta = _seg_meta.get(sid)
            if meta is not None:
                key, index = meta
                try:
                    body, ctype = _load_segment(url, headers, key, index)
                except Exception as exc:  # noqa: BLE001
                    return self._fail(502, f"segment error: {exc}")
                return self._send_bytes(body, ctype, rng)

            try:
                r = self._fetch(url, headers, rng)
            except Exception as exc:
                return self._fail(502, f"upstream error: {exc}")
            if r.status_code >= 400:
                return self._fail(r.status_code, "upstream denied")
            body = r.content
            # 播放列表：把子列表/分片/密钥地址重写到本机代理，并建立预加载会话。
            if url.split("?")[0].endswith((".m3u8", ".m3u")) or b"#EXTM3U" in body[:64]:
                try:
                    text = body.decode("utf-8", "ignore")
                except Exception:
                    text = ""
                playlist = parse_playlist(text, url)
                if playlist.is_master and playlist.variants:
                    children = tuple(
                        str(row.get("url") or "") for row in playlist.variants
                        if row.get("url"))
                    if children:
                        with _hls_lock:
                            _hls_children[url] = children
                state = (_hls_state_for(url, playlist.segments, headers, playlist.map_uri)
                         if playlist.segments else None)
                out_lines = []
                seg_index = 0
                for line in text.splitlines():
                    if (line.startswith("#EXT-X-KEY") or line.startswith("#EXT-X-MAP")) and "URI=" in line:
                        head, rest = line.split("URI=", 1)
                        quote = rest[0] if rest[:1] in "\"'" else ""
                        body_uri = rest[1:] if quote else rest
                        uri, tail = (body_uri.split(quote, 1) if quote and quote in body_uri
                                     else (body_uri.split(",", 1) + [""])[:2])
                        sid2 = _registry.put(_absolutize(url, uri), headers)
                        if state is not None:
                            asset_url = _absolutize(url, uri)
                            _seg_meta[sid2] = (url, -1)
                            _cache_meta[asset_url] = (url, -1)
                        out_lines.append(f'{head}URI="{self._base()}{_suffix(sid2, uri)}"{quote}{tail}')
                    elif line and not line.startswith("#"):
                        seg_url = _absolutize(url, line)
                        sid2 = _registry.put(seg_url, headers)
                        if state is not None and seg_index < len(state.segments):
                            _seg_meta[sid2] = (url, seg_index)
                            _cache_meta[seg_url] = (url, seg_index)
                            seg_index += 1
                        out_lines.append(f"{self._base()}{_suffix(sid2, line)}")
                    else:
                        out_lines.append(line)
                body = "\n".join(out_lines).encode()
                ctype = "application/vnd.apple.mpegurl"
                self._send_bytes(body, ctype)
                if state is not None:
                    state.start()
                return

            ctype = r.headers.get("Content-Type") or "application/octet-stream"
            self._send_bytes(body, ctype)
            return

        return self._fail(404, "not found")

    def _base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"


class StreamServer:
    """单例本机 HTTP，提供 /m/<id> 反向代理。"""

    _inst: Optional["StreamServer"] = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._srv.daemon_threads = True
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    @property
    def port(self) -> int:
        return self._srv.server_port

    @classmethod
    def instance(cls) -> "StreamServer":
        with cls._lock:
            if cls._inst is None:
                cls._inst = StreamServer()
            return cls._inst

    def playable_url(self, url: str, headers: Optional[Dict[str, str]] = None) -> str:
        sid = _registry.put(url, dict(headers or {}))
        return f"http://127.0.0.1:{self.port}{_suffix(sid, url)}"

    def preview_clip(self, playlist_url: str, target_ms: int,
                     span_ms: int = 60000) -> Tuple[str, int, int]:
        """为进度条预览生成一段本地短播放列表。

        直接从整片 VOD 里 seek 到几十分钟后的未缓存位置时，FFmpeg 会打开目标
        分片却拿不到帧；改成只包含目标分片附近的短列表，预览解码器从列表头
        解码，未缓存位置也能出帧。返回 (本地地址, 片段起点毫秒, 片段时长毫秒)。
        """
        state = _hls_state_for_key(str(playlist_url or ""))
        if state is None or not state.segments:
            return "", 0, 0
        target = max(0, int(target_ms or 0))
        starts: List[float] = []
        total = 0.0
        for seg in state.segments:
            starts.append(total)
            total += max(0.0, float(seg.duration or 0.0))
        if target >= int(total * 1000) and state.segments:
            index = len(state.segments) - 1
        else:
            index = 0
            for i, start in enumerate(starts):
                dur = max(0.0, float(state.segments[i].duration or 0.0))
                if start * 1000 <= target < (start + dur) * 1000:
                    index = i
                    break
        clip_start = int(starts[index] * 1000)
        rows: List[Tuple[int, HlsSegment]] = []
        end_ms = target + max(1000, int(span_ms or 60000))
        last = len(state.segments)
        for i in range(index, last):
            rows.append((i, state.segments[i]))
            if starts[i] * 1000 + max(0.0, float(state.segments[i].duration or 0.0)) * 1000 >= end_ms:
                break
        if not rows:
            return "", 0, 0

        base = f"http://127.0.0.1:{self.port}"
        max_dur = max(1.0, max(float(seg.duration or 0.0) for _, seg in rows))
        lines = [
            "#EXTM3U",
            "#EXT-X-VERSION:7",
            f"#EXT-X-TARGETDURATION:{int(max_dur + 0.999)}",
            "#EXT-X-MEDIA-SEQUENCE:0",
            "#EXT-X-PLAYLIST-TYPE:VOD",
        ]
        if state.map_uri:
            sid = _registry.put(state.map_uri, state.headers)
            _seg_meta[sid] = (state.key, -1)
            _cache_meta[state.map_uri] = (state.key, -1)
            lines.append(f'#EXT-X-MAP:URI="{base}{_suffix(sid, state.map_uri)}"')
        lines.append("#EXT-X-DISCONTINUITY")

        last_key: Optional[Tuple[str, str, bytes]] = None
        for index, seg in rows:
            key = seg.key
            if key is not None and str(key.method or "").upper() not in ("", "NONE") and key.uri:
                sig = (str(key.method).upper(), str(key.uri), bytes(key.iv or b""))
                if sig != last_key:
                    sid = _registry.put(key.uri, state.headers)
                    _seg_meta[sid] = (state.key, -1)
                    _cache_meta[key.uri] = (state.key, -1)
                    attrs = f'METHOD={sig[0]},URI="{base}{_suffix(sid, key.uri)}"'
                    if key.iv:
                        attrs += f",IV=0x{bytes(key.iv).hex()}"
                    lines.append(f"#EXT-X-KEY:{attrs}")
                    last_key = sig
            if seg.byterange and seg.byterange[0]:
                lines.append(f"#EXT-X-BYTERANGE:{seg.byterange[0]}@{seg.byterange[1]}")
            sid = _registry.put(seg.url, state.headers)
            _seg_meta[sid] = (state.key, index)
            _cache_meta[seg.url] = (state.key, index)
            lines.append(f"#EXTINF:{max(0.0, float(seg.duration or 0.0)):.3f},")
            lines.append(f"{base}{_suffix(sid, seg.url)}")
        lines.append("#EXT-X-ENDLIST")
        body = ("\n".join(lines) + "\n").encode("utf-8")
        sid = _registry.put_inline(body)
        duration_ms = int(sum(max(0.0, float(seg.duration or 0.0)) for _, seg in rows) * 1000)
        return f"{base}/m/{sid}.m3u8", clip_start, duration_ms

    def preview_index(self, playlist_url: str, target_ms: int) -> Tuple[int, int]:
        """返回目标时间所在分片的下标与该分片起点（毫秒），不发网络请求。"""
        state = _hls_state_for_key(str(playlist_url or ""))
        if state is None or not state.segments:
            return -1, 0
        target = max(0, int(target_ms or 0))
        total = 0.0
        index, start_ms = 0, 0
        for i, seg in enumerate(state.segments):
            start_ms = int(total * 1000)
            duration = max(0.0, float(seg.duration or 0.0))
            if target < (total + duration) * 1000:
                return i, start_ms
            total += duration
        return len(state.segments) - 1, start_ms

    def preview_segment(self, playlist_url: str, target_ms: int) -> Tuple[bytes, int, int, int]:
        """取目标时间所在分片的 init + 分片字节，供预览解码器从分片头解出画面。

        未缓存位置直接从整片 HLS 里 seek 时，Qt/FFmpeg 会打开分片却不送帧；
        把 init 与目标分片拼成一段独立 fMP4 交给 QMediaPlayer，就能稳定解出
        该分片首帧。返回 (字节, 分片下标, 分片起点毫秒, 分片终点毫秒)。
        """
        state = _hls_state_for_key(str(playlist_url or ""))
        if state is None or not state.segments:
            return b"", -1, 0, 0
        index, start_ms = self.preview_index(playlist_url, target_ms)
        if index < 0:
            return b"", -1, 0, 0
        seg = state.segments[index]
        duration_ms = int(max(0.0, float(seg.duration or 0.0)) * 1000)
        init = b""
        if state.map_uri:
            init, _ = _load_segment(state.map_uri, state.headers, state.key, -1)
        body, _ = _load_segment(seg.url, state.headers, state.key, index)
        return init + body, index, start_ms, start_ms + duration_ms

    def hls_buffered_ms(self, playlist_url: str) -> int:

        """返回某条 HLS 播放列表已连续预取到的时长（毫秒）。

        主列表没有分片，按 alias 找到实际播放/预取的子列表；否则进度条会
        对 missav 这类 master playlist 源永远显示 0。
        """
        state = _hls_state_for_key(str(playlist_url or ""))
        return state.buffered_ms() if state is not None else 0

    def retain_hls(self, playlist_url: str) -> None:
        """切换集/线路时停掉旧预取线程，避免旧会话继续占用带宽。"""
        _retain_hls(str(playlist_url or ""))

    def stop(self) -> None:
        try:
            self._srv.shutdown()
        except Exception:
            pass


def human_size(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TB"


def human_speed(bps: float) -> str:
    return human_size(bps) + "/s"


def human_eta(sec: float) -> str:
    if not sec or sec <= 0 or sec > 86400:
        return "—"
    sec = int(sec)
    if sec < 60:
        return f"{sec} 秒"
    if sec < 3600:
        return f"{sec // 60} 分 {sec % 60} 秒"
    return f"{sec // 3600} 时 {(sec % 3600) // 60} 分"


def b64e(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode()


def b64d(s: str) -> str:
    return base64.urlsafe_b64decode(s.encode()).decode()


def now_ms() -> int:
    return int(time.time() * 1000)
