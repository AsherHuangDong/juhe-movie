"""MissAV 公开镜像爬虫适配器。

`missav.ws` 的列表、详情与搜索会被 Cloudflare challenge 拦截，普通请求、
无头浏览器和 CDP 都拿不到稳定页面；因此本适配器不把 `.ws` 当作抓取入口，
而是把公开镜像 `missav.live` 作为请求入口。`.live` 的列表、详情、搜索都能
用普通 `requests` 取到 200，详情页的播放地址不是明文，而在 Dean Edwards
packer 脚本里；这里在本地解码出 `c.surrit.com` 的 HLS 地址，不登录、不绕
付费墙、不把广告跳转地址当播放源。

站点目录 `/dm247/cn` 有两个真实页（第 2 页首条与第 1 页不同；第 3 页会重复
第 1 页，因此只认前两页）；搜索页有站点自己的 `?page=N` 分页，页数写在页码
输入框右侧的 `/ N` 中。适配器按站点真实页码请求，不把同一页伪装成下一页。
列表/搜索卡是单集作品，详情页只产出一个「正片」集；作品聚合、详情、播放、
下载链路复用现有内核。详情页解出的主列表没有分片，`resolve()` 必须落到一条
真实清晰度子列表再交给播放器，否则缓存进度会挂在主列表上永远为 0。
"""

from __future__ import annotations

import html as html_lib
import re
import time
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

import requests

from ...domain import CatalogItem, CatalogPage, Episode, PlaySpec, Season, Section, TitleDetail
from ...net import parse_playlist
from ..base import Adapter, UA, register

MIRROR_ORIGIN = "https://missav.live"
DEFAULT_LIST_PATH = "/dm247/cn"
SEARCH_PATH = "/cn/search/{q}"
# /dm247/cn 的第 2 页有独立内容；第 3 页开始重复第 1 页，不能当真实分页。
LIST_PAGES = 2
ALLOWED_MEDIA_HOSTS = ("c.surrit.com", "surrit.com", "sabtpledge.com")
_TOTAL_PAGES_RE = re.compile(
    r'id=["\']price-currency["\'][^>]*>\s*/\s*(\d+)\s*<', re.I)
_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_M3U8_RE = re.compile(r'https?://[^\s"\'<>\\]+?\.m3u8[^\s"\'<>\\]*', re.I)
_QUALITY_RE = re.compile(r"/(?:[^/]+/)?(\d{3,4})p/", re.I)
_RESOLUTION_RE = re.compile(r"(\d{3,4})x(\d{3,4})", re.I)
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})


def _tokens(value: str) -> List[str]:
    return [t for t in str(value or "").split() if t]


def _clean_text(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    return html_lib.unescape(re.sub(r"\s+", " ", text)).strip()


def _is_detail_url(url: str) -> bool:
    try:
        parts = urlsplit(str(url or ""))
    except Exception:  # noqa: BLE001
        return False
    host = (parts.hostname or "").lower()
    if not (host == "missav.live" or host.endswith(".missav.live")):
        return False
    # 搜索结果的详情链接会带镜像分区前缀（如 /dm18/cn/abp-532），
    # 列表页也有不带前缀的 /cn/foo-one；两种都必须认。
    return bool(re.fullmatch(r"(?:/dm\d+)?/cn/[^/]+/?", parts.path or ""))


def _to_mirror(url: str) -> str:
    """把 `.ws` 详情地址换到 `.live` 镜像；其他地址原样返回。"""
    try:
        parts = urlsplit(str(url or ""))
    except Exception:  # noqa: BLE001
        return str(url or "")
    host = (parts.hostname or "").lower()
    if host == "missav.ws" or host.endswith(".missav.ws"):
        return f"{MIRROR_ORIGIN}{parts.path}" + (f"?{parts.query}" if parts.query else "")
    return str(url or "")


def _with_page(url: str, page: int) -> str:
    """保留原查询参数，替换或追加站点页码参数。"""
    page = max(1, int(page or 1))
    if page == 1:
        return str(url or "")
    try:
        parts = urlsplit(str(url or ""))
    except Exception:  # noqa: BLE001
        return str(url or "")
    kept = [x for x in parts.query.split("&") if x and not x.startswith("page=")]
    kept.append(f"page={page}")
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       "&".join(kept), parts.fragment))


def _total_pages(page: str) -> int:
    """读站点页码输入框右侧的 ``/ N``；没有分页控件时返回 1。"""
    match = _TOTAL_PAGES_RE.search(page or "")
    if not match:
        return 1
    try:
        return max(1, int(match.group(1)))
    except Exception:  # noqa: BLE001
        return 1


def _meta_content(page: str, key: str) -> str:
    key_re = re.escape(key)
    for tag in re.findall(r"<meta\b[^>]*>", page or "", re.I):
        if not re.search(rf'(?:property|name)\s*=\s*["\']{key_re}["\']', tag, re.I):
            continue
        match = re.search(r'content\s*=\s*["\']([^"\']*)', tag, re.I)
        if match:
            return html_lib.unescape(match.group(1)).strip()
    return ""


def _strip_h1(page: str) -> str:
    match = re.search(r"<h1\b[^>]*>(.*?)</h1>", page or "", re.S | re.I)
    return _clean_text(match.group(1)) if match else ""


class _CardParser(HTMLParser):
    """从列表/搜索 HTML 中抽卡片；不依赖 bs4/lxml，避免新增运行时依赖。"""

    def __init__(self, page_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.page_url = page_url
        self.stack: List[str] = []
        self.cards: List[dict] = []
        self.card: Optional[dict] = None
        self.card_depth = 0
        self.title_depth = 0
        self.duration_depth = 0
        self._title: List[str] = []
        self._duration: List[str] = []

    def _absolute(self, value: str) -> str:
        value = html_lib.unescape(str(value or "")).strip()
        if not value or value.startswith("#") or value.lower().startswith(("javascript:", "data:")):
            return ""
        return urljoin(self.page_url, value)

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, str]]) -> None:
        attrs_dict = {str(k).lower(): (v or "") for k, v in attrs}
        classes = _tokens(attrs_dict.get("class", ""))
        if tag.lower() in _VOID_TAGS:
            # <img> 等没有结束标签；不能压栈，否则卡片永远等不到闭合。
            if self.card is not None and tag.lower() == "img":
                src = self._absolute(attrs_dict.get("data-src", "") or attrs_dict.get("src", ""))
                if src and not self.card["cover"]:
                    self.card["cover"] = src
            return
        self.stack.append(tag)
        depth = len(self.stack)

        if self.card is None and tag == "div" and "thumbnail" in classes and "group" in classes:
            self.card = {"href": "", "cover": "", "duration": ""}
            self.card_depth = depth
            self.title_depth = 0
            self.duration_depth = 0
            self._title = []
            self._duration = []
            return
        if self.card is None:
            return

        if tag == "a":
            href = self._absolute(attrs_dict.get("href", ""))
            if href and not self.card["href"] and _is_detail_url(href):
                self.card["href"] = href
        elif tag == "div" and "my-2" in classes and "text-sm" in classes:
            self.title_depth = depth
            self._title = []
        elif tag == "span" and "bottom-1" in classes and "right-1" in classes:
            self.duration_depth = depth
            self._duration = []

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, str]]) -> None:
        """自闭合标签只处理开始；避免把父节点弹掉。"""
        self.handle_starttag(tag, attrs)
        if tag.lower() not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if self.card is None:
            return
        if self.title_depth and len(self.stack) >= self.title_depth:
            self._title.append(data)
        if self.duration_depth and len(self.stack) >= self.duration_depth:
            self._duration.append(data)

    def handle_endtag(self, tag: str) -> None:
        if not self.stack:
            return
        depth = len(self.stack)
        self.stack.pop()
        if self.title_depth and depth <= self.title_depth:
            self.title_depth = 0
        if self.duration_depth and depth <= self.duration_depth:
            self.duration_depth = 0
        if self.card is not None and len(self.stack) < self.card_depth:
            self._finish_card()

    def _finish_card(self) -> None:
        assert self.card is not None
        href = str(self.card.get("href") or "")
        title = _clean_text("".join(self._title))
        duration = _clean_text("".join(self._duration))
        cover = str(self.card.get("cover") or "")
        if href and title and _is_detail_url(href):
            self.cards.append({"title": title, "url": href, "cover": cover, "duration": duration})
        self.card = None
        self.card_depth = 0
        self.title_depth = 0
        self.duration_depth = 0
        self._title = []
        self._duration = []


def _parse_cards(page: str, page_url: str) -> List[dict]:
    parser = _CardParser(page_url)
    parser.feed(page or "")
    parser.close()
    seen = set()
    out: List[dict] = []
    for raw in parser.cards:
        url = str(raw.get("url") or "")
        if url in seen:
            continue
        seen.add(url)
        out.append(raw)
    return out


def _decode_token(value: str, words: List[str]) -> str:
    out: List[str] = []
    for char in str(value or ""):
        index = _ALPHABET.find(char) if char.isalnum() else -1
        out.append(words[index] if 0 <= index < len(words) and words[index] else char)
    return "".join(out)


def decode_packer(page: str) -> Dict[str, str]:
    """解码页面里所有 Dean Edwards packer，返回变量名到字符串的映射。

    详情页同时有广告脚本和播放器脚本，两者的 packer 外形相同；只取第一个
    ``'(`` 会把广告参数当成播放地址，因此这里从每个 ``eval(function(...))``
    的结尾实参开始匹配，并把所有解码出的 http 字符串合并。
    """
    out: Dict[str, str] = {}
    pattern = re.compile(
        r"eval\(function\(p,a,c,k,e,d\)\{.*?\}\('(.*?)',\d+,\d+,'(.*?)'\.split\('\|'\)",
        re.S,
    )
    for match in pattern.finditer(page or ""):
        packed = match.group(1).replace("\\'", "'")
        words = match.group(2).split("|")
        for name, raw in re.findall(r"([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*'([^']+)'", packed):
            decoded = _decode_token(raw, words)
            if decoded.startswith("http"):
                out[name] = decoded
    return out


def _media_urls(page: str) -> List[str]:
    urls: List[str] = []
    for match in _M3U8_RE.finditer(page or ""):
        value = html_lib.unescape(match.group(0)).replace("\\/", "/")
        try:
            host = (urlsplit(value).hostname or "").lower()
        except Exception:  # noqa: BLE001
            continue
        if not any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_MEDIA_HOSTS):
            continue
        if value not in urls:
            urls.append(value)
    return urls


def extract_hls(page: str) -> List[dict]:
    """从详情页解出 HLS 地址；优先用 packer 解码，再用受限直链兜底。"""
    candidates: List[str] = []
    for value in decode_packer(page).values():
        candidates.extend(_media_urls(value))
    if not candidates:
        candidates.extend(_media_urls(page))
    rows: List[dict] = []
    seen = set()
    for url in candidates:
        if url in seen:
            continue
        seen.add(url)
        quality_match = _QUALITY_RE.search(url)
        quality = quality_match.group(1) if quality_match else ""
        resolution = _RESOLUTION_RE.search(url)
        if resolution:
            quality = resolution.group(2)
        is_master = urlsplit(url).path.endswith("/playlist.m3u8")
        name = "自动" if is_master else (f"{quality}p" if quality else "线路")
        rows.append({"url": url, "quality": quality, "name": name, "master": is_master})
    return rows


def choose_hls(rows: List[dict], quality: str = "") -> dict:
    """按清晰度/主播放列表选一条；没有任何候选时返回空字典。"""
    wanted = re.findall(r"\d{3,4}", str(quality or ""))
    if wanted:
        for row in rows:
            if str(row.get("quality")) == wanted[0]:
                return row
    for row in rows:
        if row.get("master"):
            return row
    if rows:
        return max(rows, key=lambda r: int(r.get("quality") or 0))
    return {}


def _master_variants(text: str, base_url: str) -> List[dict]:
    """解析主列表里的清晰度子列表；主列表本身没有分片，不能拿来当缓存键。"""
    playlist = parse_playlist(text, base_url)
    if not playlist.is_master:
        return []
    rows: List[dict] = []
    for variant in playlist.variants:
        url = str(variant.get("url") or "")
        if not url:
            continue
        attrs = str(variant.get("attrs") or "")
        resolution = _RESOLUTION_RE.search(attrs)
        quality = resolution.group(2) if resolution else ""
        rows.append({
            "url": url,
            "quality": quality,
            "name": f"{quality}p" if quality else "线路",
            "master": False,
        })
    return rows


@register
class MissavAdapter(Adapter):
    kind = "missav"
    aliases = ("missav-live", "missavlive")
    domains = ("missav.live", "missav.ws")
    supports_search = True

    def _origin(self) -> str:
        try:
            parts = urlsplit(self.source.base or "")
            host = (parts.hostname or "").lower()
            if host == "missav.live" or host.endswith(".missav.live"):
                return f"https://{host}"
        except Exception:  # noqa: BLE001
            pass
        return MIRROR_ORIGIN

    def _headers(self, referer: str = "") -> Dict[str, str]:
        return {
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
            "Referer": referer or (self._origin() + "/"),
        }

    def headers(self) -> Dict[str, str]:
        return self._headers()

    def _get(self, url: str, referer: str = "") -> str:
        last: Optional[BaseException] = None
        for attempt in range(3):
            try:
                response = requests.get(url, headers=self._headers(referer), timeout=30)
            except requests.RequestException as exc:
                last = exc
                if attempt < 2:
                    time.sleep(0.4 * (attempt + 1))
                    continue
                raise RuntimeError(f"missav 镜像网络错误：{url}") from exc
            status = int(getattr(response, "status_code", 0) or 0)
            text = str(getattr(response, "text", "") or "")
            # 429/5xx 是站点或链路瞬断，重试同一真实页码；4xx/挑战页不重试。
            if status in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(0.4 * (attempt + 1))
                continue
            if status >= 400:
                raise RuntimeError(f"missav 镜像 HTTP {status}：{url}")
            if not text.strip():
                raise RuntimeError(f"missav 镜像返回空页面：{url}")
            low = text[:4000].lower()
            if "just a moment" in low or "cf-chl" in low or "请稍候" in text[:4000]:
                raise RuntimeError("missav 镜像返回 Cloudflare 挑战页，未拿到内容")
            return text
        raise last or RuntimeError(f"missav 镜像请求失败：{url}")

    def _list_url(self, page: int = 1) -> str:
        try:
            path = urlsplit(self.source.base or "").path
        except Exception:  # noqa: BLE001
            path = ""
        if not path.startswith("/dm"):
            path = DEFAULT_LIST_PATH
        return _with_page(self._origin() + path, page)

    def _search_url(self, keyword: str, page: int = 1) -> str:
        template = str(getattr(self.source, "search_url", "") or "").strip() or SEARCH_PATH
        if "{q}" in template:
            url = template.replace("{q}", quote(str(keyword or ""), safe=""))
        else:
            url = template.rstrip("/") + "/" + quote(str(keyword or ""), safe="")
        if not urlsplit(url).scheme:
            url = self._origin() + (url if url.startswith("/") else "/" + url)
        return _with_page(_to_mirror(url), page)

    def _item(self, raw: dict) -> CatalogItem:
        duration = str(raw.get("duration") or "").strip()
        url = str(raw.get("url") or "").strip()
        labels: List[str] = []
        if "uncensored" in url.lower():
            labels.append("無修正")
        sub = " · ".join(labels + ["单集" + (f" · {duration}" if duration else "")])
        return CatalogItem(
            title=str(raw.get("title") or "").strip(),
            url=url,
            cover=str(raw.get("cover") or "").strip(),
            sub=sub,
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
            extra={"episode_count": "1"},
        )

    def discover(self, sort: str = "updated", page: int = 1) -> CatalogPage:
        page_no = max(1, int(page or 1))
        if page_no > LIST_PAGES:
            return CatalogPage(
                sections=[], pages=LIST_PAGES, page=page_no,
                note=f"站点目录只有 {LIST_PAGES} 页，未请求第 {page_no} 页")
        url = self._list_url(page_no)
        items = [self._item(x) for x in _parse_cards(self._get(url), url)]
        if not items:
            if page_no == 1:
                raise RuntimeError("missav 列表页没有可识别条目（站点可能改版或返回广告页）")
            return CatalogPage(
                sections=[], pages=LIST_PAGES, page=page_no,
                note=f"站点目录第 {page_no} 页没有可识别条目")
        return CatalogPage(
            sections=[Section(
                self.source.name, items,
                f"镜像 missav.live · 第 {page_no}/{LIST_PAGES} 页")],
            pages=LIST_PAGES, page=page_no,
            note=f"镜像 missav.live · 第 {page_no}/{LIST_PAGES} 页 · {len(items)} 部",
        )

    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        page_no = max(1, int(page or 1))
        keyword = str(keyword or "").strip()
        if not keyword:
            return CatalogPage(sections=[Section("搜索", [], "请输入关键词")], pages=1, page=1,
                               note="请输入关键词")
        url = self._search_url(keyword, page_no)
        raw_page = self._get(url)
        items = [self._item(x) for x in _parse_cards(raw_page, url)]
        pages = _total_pages(raw_page)
        if not items:
            return CatalogPage(
                sections=[], pages=pages, page=page_no,
                note=f"镜像 missav.live · 第 {page_no}/{pages} 页没有可识别条目")
        return CatalogPage(
            sections=[Section(
                f"搜索“{keyword}”", items,
                f"镜像 missav.live · 第 {page_no}/{pages} 页 · 本页 {len(items)} 条")],
            pages=pages, page=page_no,
            note=f"镜像 missav.live · 第 {page_no}/{pages} 页 · {len(items)} 条结果",
        )

    def detail(self, url: str) -> TitleDetail:
        page_url = _to_mirror(url)
        page = self._get(page_url, referer=self._origin() + "/")
        title = _strip_h1(page) or _meta_content(page, "og:title")
        if not title:
            raise RuntimeError("missav 详情页没有标题（可能改版或返回挑战页）")
        cover = _meta_content(page, "og:image")
        if not cover:
            poster = re.search(r'data-poster\s*=\s*["\']([^"\']+)', page, re.I)
            cover = html_lib.unescape(poster.group(1)).strip() if poster else ""
        description = _meta_content(page, "description") or _meta_content(page, "og:description")
        tags: List[str] = []
        for raw in re.findall(r'<a\b[^>]+href=["\'][^"\']*/cn/genres/[^"\']*["\'][^>]*>(.*?)</a>',
                              page, re.S | re.I):
            tag = _clean_text(raw)
            if tag and tag not in tags:
                tags.append(tag)
        episode = Episode(index=1, name="正片", url=page_url)
        return TitleDetail(
            title=title, cover=cover, desc=description, tags=tags,
            meta="单集作品", source_id=self.source.id, source_name=self.source.name,
            kind=self.kind, url=page_url, page_url=page_url,
            seasons=[Season("正片", [episode], url=page_url)],
            note="镜像 missav.live；单集作品",
        )

    def _playlist(self, url: str) -> str:
        """读取 m3u8 文本；与 HTML 页分开，避免把 m3u8 当挑战页检查。"""
        response = requests.get(url, headers=self._headers(self._origin() + "/"), timeout=25)
        if int(getattr(response, "status_code", 0) or 0) >= 400:
            raise RuntimeError(f"missav 播放列表 HTTP {response.status_code}：{url}")
        text = str(getattr(response, "text", "") or "")
        if "#EXTM3U" not in text[:64].upper():
            raise RuntimeError(f"missav 播放列表不是 m3u8：{url}")
        return text

    def resolve(self, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        cache = getattr(self, "_resolve_cache", None)
        if cache is None:
            cache = {}
            self._resolve_cache = cache
        key = (str(episode.url), str(quality or ""), int(line or 0))
        hit = cache.get(key)
        if hit and time.time() - hit[0] < 90:
            return hit[1]
        page_url = _to_mirror(episode.url)
        last: Optional[BaseException] = None
        for attempt in range(3):
            try:
                page = self._get(page_url, referer=self._origin() + "/")
                rows = extract_hls(page)
                # line 0 走“自动”；line 1/2 对应页面里的清晰度子列表。
                chosen = (rows[line] if 0 < line < len(rows)
                          else choose_hls(rows, quality=quality))
                if not chosen:
                    raise RuntimeError("详情页没有解出可播放的 m3u8（可能改版或广告页）")
                play_url = str(chosen["url"])
                chosen_quality = str(chosen.get("quality") or quality or "")
                note = "镜像 missav.live"
                # 主列表没有分片，缓存进度会一直为 0；直接选一条子列表播放，
                # 同时避免 FFmpeg 为所有清晰度各起一路预取。
                if chosen.get("master"):
                    variants = _master_variants(self._playlist(play_url), play_url)
                    if not variants:
                        raise RuntimeError("主播放列表没有清晰度子列表")
                    selected = max(
                        variants, key=lambda row: int(row.get("quality") or 0))
                    play_url = str(selected["url"])
                    chosen_quality = str(selected.get("quality") or "")
                    note += f" · {selected.get('name') or '线路'}"
                spec = PlaySpec(
                    kind="hls", url=play_url, headers=self._headers(page_url),
                    quality=chosen_quality, note=note, lines=[
                        {"name": str(row.get("name") or "线路"), "url": str(row.get("url") or "")}
                        for row in rows
                    ],
                    title=str(episode.name or "正片"),
                )
                cache[key] = (time.time(), spec)
                return spec
            except Exception as exc:  # noqa: BLE001
                last = exc
                if attempt < 2:
                    time.sleep(0.35 * (attempt + 1))
        raise last or RuntimeError("播放地址解析失败")

    def fetch_cover(self, url: str) -> bytes:
        if not url:
            return b""
        response = requests.get(url, headers=self._headers(self._origin() + "/"), timeout=20)
        response.raise_for_status()
        return response.content

    def probe_keyword(self, title: str) -> str:
        text = str(title or "").strip()
        return text[:2] if len(text) >= 2 else (text or "剧")

    def contract(self) -> Dict[str, object]:
        data = dict(super().contract())
        data.update({
            "paging": True,
            "list_pages": LIST_PAGES,
            "mirror": MIRROR_ORIGIN,
            "search_mode": "html",
            "search_paging": "site query ?page=N, total from / N marker",
            "note": "missav.ws 直连受 Cloudflare 挑战；抓取入口为公开镜像 missav.live",
        })
        return data
