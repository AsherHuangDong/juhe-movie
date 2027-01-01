"""JavTrailers 预告源适配器。

这个站点的详情页是上一站正片的免费预告：页面给出正片时长（如 2:40:00），
真正的播放列表是 `freepv/.../playlist.m3u8` 主列表，主列表下面才是几百 KB
的分片。本站不生产“第二部作品”，只生产挂在正片上的 `preview` 资产：

- 列表/搜索卡带 `asset_role="preview"` 和番号，供目录层挂到同番号正片上；
- 详情返回 `TitleDetail(asset_role="preview", previews=[PreviewAsset])`，
  不塞假剧集，不占集号；
- resolve 必须落到真实清晰度子列表，否则 HLS 缓存进度会挂在主列表上恒为 0。

页面结构是 Nuxt SSR 的静态 HTML，普通 requests 即可；不登录、不绕过任何
付费墙，只用站点公开的 free preview。
"""

from __future__ import annotations

import html as html_lib
import json
import re
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlsplit

import requests

from ...domain import CatalogItem, CatalogPage, Episode, PlaySpec, PreviewAsset, Section, TitleDetail
from ...net import parse_playlist
from ..base import Adapter, UA, register

ORIGIN = "https://javtrailers.com"
VIDEO_PATH = "/videos"
SEARCH_PATH = "/search/{q}"
ALLOWED_MEDIA_HOSTS = ("javtrailers.com", "media.javtrailers.com", "dmm.co.jp")
_DURATION_RE = re.compile(r"^(?:(\d{1,3}):)?(\d{1,2}):(\d{2})\s+")
_DATE_RE = re.compile(r"\s+\d{1,2}\s+[A-Z][a-z]{2}\s+\d{4}\s*$")
_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z0-9]{2,12})[-_ ](\d{2,6})(?![0-9])")
_M3U8_RE = re.compile(r'https?://[^\s"\'<>\\]+?\.m3u8[^\s"\'<>\\]*', re.I)
_PT_RE = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")
NO_PREVIEW_ERROR = "javtrailers 详情页没有公开 free preview 列表"


def _clean(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    return html_lib.unescape(re.sub(r"\s+", " ", text)).strip()


def _code(title: str) -> str:
    text = html_lib.unescape(str(title or ""))
    for match in _CODE_RE.finditer(text):
        prefix = match.group(1).upper()
        if prefix.isdigit() or not any(ch.isalpha() for ch in prefix):
            continue
        stripped = prefix.lstrip("0123456789")
        return f"{stripped or prefix}-{match.group(2)}"
    return ""


def _parse_duration_ms(value: str) -> int:
    match = _PT_RE.fullmatch(str(value or "").strip())
    if not match:
        return 0
    hours, minutes, seconds = (int(x or 0) for x in match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 1000


def _clock(ms: int) -> str:
    sec = max(0, int(ms) // 1000)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _meta(page: str, key: str) -> str:
    for tag in re.findall(r"<meta\b[^>]*>", page or "", re.I):
        if not re.search(rf'(?:property|name)\s*=\s*["\']{re.escape(key)}["\']', tag, re.I):
            continue
        match = re.search(r'content\s*=\s*["\']([^"\']*)', tag, re.I)
        if match:
            return html_lib.unescape(match.group(1)).strip()
    return ""


def _last_page(page: str, current: int = 1) -> int:
    """从站点分页条的 Last 链接读真实总页数；读不到就保守返回当前页。"""
    for tag in re.findall(r"<a\b[^>]*>", page or "", re.I):
        if "Go to last page" not in tag:
            continue
        href = re.search(r'href\s*=\s*["\']([^"\']+)', tag, re.I)
        if not href:
            continue
        query = urlsplit(html_lib.unescape(href.group(1))).query
        for value in re.findall(r"(?:^|&)page=(\d+)", query):
            try:
                return max(int(current), int(value))
            except ValueError:
                continue
    return max(1, int(current))


def _page_title(page: str) -> str:
    raw = ""
    match = re.search(r"<title\b[^>]*>(.*?)</title>", page or "", re.S | re.I)
    if match:
        raw = _clean(match.group(1))
    raw = re.sub(r"\s*-\s*JavTrailers\.com\s*$", "", raw, flags=re.I)
    # 标题里后半段是站点的 SEO 尾巴，保留番号和作品名即可。
    raw = re.split(r"\s+Jav Streaming\b", raw, maxsplit=1, flags=re.I)[0].strip()
    return raw or _clean(_meta(page, "og:description"))


def _work_duration(page: str) -> int:
    match = re.search(r'"duration"\s*:\s*"(PT[^"]+)"', page or "")
    return _parse_duration_ms(match.group(1)) if match else 0


def _poster_cover(page: str) -> str:
    """优先取详情页正文的竖版海报（``...ps.w360.webp``）。

    ``og:image`` 是横版剧照（``...pl.w800.webp``），详情页左侧固定竖版
    封面位用它会被裁得很丑；正文第一张 ``ps`` 图才是站点给的作品海报。
    没有竖版图时再退回 ``og:image``，保证老页面仍能显示封面。
    """
    for match in re.finditer(r"<img\b[^>]*>", page or "", re.I):
        tag = match.group(0)
        src = ""
        for attr in ("data-src", "src"):
            found = re.search(rf'{attr}\s*=\s*["\']([^"\']+)', tag, re.I)
            if found:
                src = html_lib.unescape(found.group(1)).strip()
                break
        if not src or src.startswith("data:") or "logo" in src.lower():
            continue
        if re.search(r"ps(?:\.w\d+)?\.(?:webp|jpe?g)", src, re.I):
            return urljoin(ORIGIN + "/", src)
    return _meta(page, "og:image")


def _hls_urls(page: str) -> List[str]:
    out: List[str] = []
    for match in _M3U8_RE.finditer(page or ""):
        url = html_lib.unescape(match.group(0)).replace("\\/", "/")
        try:
            host = (urlsplit(url).hostname or "").lower()
        except Exception:  # noqa: BLE001
            continue
        if not any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_MEDIA_HOSTS):
            continue
        # cc3001.dmm.co.jp 与 media.javtrailers.com 是同一份 free preview；
        # 优先走站点自己的 media 域名，避免跨域 referer 差异。
        if url not in out:
            out.append(url)
    out.sort(key=lambda u: 0 if "media.javtrailers.com" in u else 1)
    return out


def _nuxt_data(page: str) -> List[object]:
    """读取 Nuxt SSR 的 ``__NUXT_DATA__``，用于新版详情页的 trailer 字段。

    新版站点不再把 free preview 的 m3u8 写进首屏 HTML，而是把视频信息
    序列化在 ``<script id="__NUXT_DATA__">`` 里；``trailer`` 的值是数组下标，
    需要用同一个数组解引用。解析失败只返回空列表，不影响老版 m3u8 路径。
    """
    match = re.search(
        r'<script\b[^>]*id\s*=\s*["\']__NUXT_DATA__["\'][^>]*>(.*?)</script>',
        page or "", re.S | re.I,
    )
    if not match:
        return []
    try:
        data = json.loads(match.group(1))
    except (TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _deref(data: List[object], value: object, depth: int = 0) -> object:
    """解开 devalue 的下标引用；限制深度，避免坏页面造成死循环。"""
    while isinstance(value, int) and not isinstance(value, bool) and depth < 6:
        if value < 0 or value >= len(data):
            return None
        value = data[value]
        depth += 1
    return value


def _trailer_urls(page: str, page_url: str = "") -> List[str]:
    """新版详情页的官方 trailer 直链（mp4）。

    页面主视频对象同时带 ``contentId`` 和 ``trailer``；这里优先用详情 URL
    的 slug 匹配 ``contentId``，只认本作对象，避免把相关推荐或广告的 mp4
    当成本作预告。没有 slug 时才退回“任意带 trailer 的视频对象”。
    主视频优先走 ``media.javtrailers.com``，没有再用 dmm 的备用直链。
    """
    data = _nuxt_data(page)
    try:
        slug = (urlsplit(page_url).path.rstrip("/").rsplit("/", 1)[-1] or "").lower()
    except Exception:  # noqa: BLE001
        slug = ""
    out: List[str] = []
    for entry in data:
        if not isinstance(entry, dict) or "trailer" not in entry:
            continue
        content_id = str(_deref(data, entry.get("contentId")) or "").strip().lower()
        if slug:
            if not content_id or content_id != slug:
                continue
        elif "contentId" not in entry and "dvdId" not in entry:
            continue
        for key in ("trailer", "trailerG"):
            value = _deref(data, entry.get(key))
            if not isinstance(value, str):
                continue
            url = html_lib.unescape(value).replace("\\/", "/").strip()
            if ".mp4" not in url.lower() and ".m3u8" not in url.lower():
                continue
            try:
                host = (urlsplit(url).hostname or "").lower()
            except Exception:  # noqa: BLE001
                continue
            if not any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_MEDIA_HOSTS):
                continue
            if url not in out:
                out.append(url)
    out.sort(key=lambda u: 0 if "media.javtrailers.com" in u else 1)
    return out



def _parse_cards(page: str, page_url: str, limit: int = 24) -> List[dict]:
    """从 SSR HTML 里抽卡片：锚点文本 = 时长 + 番号标题 + 发布日期。"""
    cards: List[dict] = []
    seen = set()
    for match in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page or "", re.S):
        href = urljoin(page_url, html_lib.unescape(match.group(1)))
        parts = urlsplit(href)
        if not re.fullmatch(r"/video/[A-Za-z0-9_-]+", parts.path or ""):
            continue
        text = _clean(match.group(2))
        if not text:
            continue
        duration_match = _DURATION_RE.match(text)
        duration_text = ""
        if duration_match:
            duration_text = duration_match.group(0).strip()
            text = text[duration_match.end():].strip()
        text = _DATE_RE.sub("", text).strip()
        code = _code(text)
        if not code:
            continue
        key = href.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        cover = ""
        # 封面必须在本卡片自己的锚点里找；向外扩会抓到上一张卡的图。
        window = match.group(0)
        for img in re.finditer(r'<img[^>]+(?:data-src|data-original|src)="([^"]+)"', window, re.I):
            src = html_lib.unescape(img.group(1)).strip()
            if not src or src.startswith("data:") or src.endswith(".svg") or "logo" in src.lower():
                continue
            cover = urljoin(href, src)
            break
        cards.append({
            "title": text, "url": href, "cover": cover,
            "duration": duration_text, "code": code,
        })
        if len(cards) >= max(1, int(limit or 24)):
            break
    return cards


@register
class JavTrailersAdapter(Adapter):
    kind = "javtrailers"
    aliases = ("javtrailers-com",)
    domains = ("javtrailers.com",)
    supports_search = True
    asset_role = "preview"

    def _headers(self, referer: str = "") -> Dict[str, str]:
        return {
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": referer or ORIGIN + "/",
        }

    def headers(self) -> Dict[str, str]:
        return self._headers()

    def _get(self, url: str, referer: str = "", playlist: bool = False) -> str:
        last: Optional[BaseException] = None
        for attempt in range(3):
            try:
                response = requests.get(url, headers=self._headers(referer), timeout=30)
            except requests.RequestException as exc:
                last = exc
                if attempt < 2:
                    time.sleep(0.4 * (attempt + 1))
                    continue
                raise RuntimeError(f"javtrailers 网络错误：{url}") from exc
            status = int(getattr(response, "status_code", 0) or 0)
            text = str(getattr(response, "text", "") or "")
            if status in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(0.4 * (attempt + 1))
                continue
            if status >= 400:
                raise RuntimeError(f"javtrailers HTTP {status}：{url}")
            if not text.strip():
                raise RuntimeError(f"javtrailers 返回空页面：{url}")
            if playlist:
                if "#EXTM3U" not in text[:80].upper():
                    raise RuntimeError(f"javtrailers 播放列表不是 m3u8：{url}")
            elif "just a moment" in text[:4000].lower():
                raise RuntimeError("javtrailers 返回 Cloudflare 挑战页，未拿到内容")
            return text
        raise last or RuntimeError(f"javtrailers 请求失败：{url}")

    def _item(self, raw: dict) -> CatalogItem:
        duration = str(raw.get("duration") or "")
        sub = "预告" + (f" · 正片 {duration}" if duration else "")
        return CatalogItem(
            title=str(raw.get("title") or ""),
            url=str(raw.get("url") or ""),
            cover=str(raw.get("cover") or ""),
            sub=sub,
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
            extra={"episode_count": "0", "preview": "1",
                   "work_duration": duration, "product_code": str(raw.get("code") or "")},
            asset_role="preview",
            product_code=str(raw.get("code") or ""),
        )

    def _page(self, url: str, label: str, page_no: int) -> CatalogPage:
        page_no = max(1, int(page_no or 1))
        raw_page = self._get(url, referer=ORIGIN + "/")
        raw = _parse_cards(raw_page, url, 24)
        items = [self._item(x) for x in raw]
        if not items:
            raise RuntimeError("javtrailers 页面没有可识别预告（站点可能改版）")
        # 预告源作为「其他」首页的推荐流时按站点真实页码翻页；作为正片附属
        # 资产被预取时目录层只取第 1 页，不会把这 2 万多页撑进聚合总页数。
        return CatalogPage(
            sections=[Section(label, items, f"预告 · 第 {page_no} 页 · {len(items)} 条")],
            pages=_last_page(raw_page, page_no), page=page_no,
            note=f"javtrailers 预告源 · 第 {page_no} 页 · {len(items)} 条",
        )

    def discover(self, sort: str = "updated", page: int = 1) -> CatalogPage:
        page_no = max(1, int(page or 1))
        return self._page(f"{ORIGIN}{VIDEO_PATH}?page={page_no}", self.source.name, page_no)

    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        keyword = str(keyword or "").strip()
        if not keyword:
            return CatalogPage(sections=[Section("搜索", [], "请输入番号或关键词")],
                               pages=1, page=1, note="请输入番号或关键词")
        page_no = max(1, int(page or 1))
        url = f"{ORIGIN}{SEARCH_PATH.format(q=quote(keyword, safe=''))}?page={page_no}"
        return self._page(url, f"搜索“{keyword}”", page_no)

    def _hls(self, page: str) -> Tuple[List[dict], str]:
        """返回清晰度行和最终落地的子列表；子列表才是缓存键。"""
        urls = _hls_urls(page)
        if not urls:
            raise RuntimeError(NO_PREVIEW_ERROR)
        master = urls[0]
        text = self._get(master, referer=ORIGIN + "/", playlist=True)
        playlist = parse_playlist(text, master)
        if playlist.is_master:
            rows = []
            for variant in playlist.variants:
                attrs = str(variant.get("attrs") or "")
                res = re.search(r"RESOLUTION=(\d{3,4})x(\d{3,4})", attrs, re.I)
                quality = res.group(2) if res else ""
                rows.append({"url": str(variant.get("url") or ""),
                             "quality": quality,
                             "name": f"{quality}p" if quality else "线路"})
            if not rows:
                raise RuntimeError("javtrailers 主列表没有清晰度子列表")
            rows.sort(key=lambda r: int(r.get("quality") or 0), reverse=True)
            return rows, rows[0]["url"]
        return [{"url": master, "quality": "", "name": "自动"}], master

    def _media(self, page: str, page_url: str = "") -> Tuple[str, List[dict], str]:
        """先找旧版 HLS free preview，再找新版 Nuxt 的官方 trailer mp4。

        新版站点把播放器改成 Nuxt 客户端挂载，首屏 HTML 里没有 m3u8，
        但 ``__NUXT_DATA__`` 的 ``trailer`` 字段仍是真实可播的 mp4。
        两条都拿不到才认为该作品没有公开预告。
        """
        try:
            rows, child = self._hls(page)
            return "hls", rows, child
        except RuntimeError as exc:
            if NO_PREVIEW_ERROR not in str(exc):
                raise
        trailers = _trailer_urls(page, page_url)
        if not trailers:
            raise RuntimeError(NO_PREVIEW_ERROR)
        rows = [{"url": url, "quality": "", "name": "官方预告"} for url in trailers]
        return "direct", rows, rows[0]["url"]

    def _preview_duration_ms(self, child_url: str) -> int:
        try:
            text = self._get(child_url, referer=ORIGIN + "/", playlist=True)
            playlist = parse_playlist(text, child_url)
            return int(sum(max(0.0, float(seg.duration or 0.0)) for seg in playlist.segments) * 1000)
        except Exception:  # noqa: BLE001
            return 0

    def detail(self, url: str) -> TitleDetail:
        page_url = urljoin(ORIGIN + "/", url)
        page = self._get(page_url, referer=ORIGIN + "/")
        title = _page_title(page)
        code = _code(title)
        if not title or not code:
            raise RuntimeError("javtrailers 详情页缺少标题或番号")
        cover = _poster_cover(page)
        desc = _meta(page, "og:description") or _meta(page, "description")
        work_ms = _work_duration(page)
        try:
            media_kind, rows, child = self._media(page, page_url)
        except RuntimeError as exc:
            # 站点有些作品（VR/8K 常见）既没有旧版 free preview，也没有新版
            # `__NUXT_DATA__.trailer`。详情页本身仍然有效，不能把这种情况
            # 抛成“加载失败”；返回明确标记暂无预告的 preview-only 详情。
            if NO_PREVIEW_ERROR not in str(exc):
                raise
            media_kind, rows, child = "", [], ""
        preview_ms = self._preview_duration_ms(child) if media_kind == "hls" and child else 0
        meta = "预告"
        if work_ms:
            meta += f" · 正片 {_clock(work_ms)}"
        asset = None
        previews = []
        if child and rows:
            if preview_ms:
                meta += f" · 预告 {_clock(preview_ms)}"
            asset = PreviewAsset(
                title=title, url=page_url, source_id=self.source.id,
                source_name=self.source.name, kind=self.kind, cover=cover,
                duration_ms=preview_ms, desc=desc, product_code=code,
                note=(f"javtrailers 官方预告 · {rows[0].get('name') or '线路'}"
                      if media_kind == "direct" else
                      f"javtrailers free preview · {rows[0].get('name') or '线路'}"),
            )
            previews = [asset]
            note = asset.note
        else:
            meta += " · 暂无公开预告"
            note = "该作品没有公开预告"
        return TitleDetail(
            title=title, cover=cover, desc=desc, meta=meta,
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
            url=page_url, page_url=page_url, seasons=[], note=note,
            asset_role="preview", product_code=code, previews=previews,
            preview_only=True,
        )

    def resolve(self, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        cache = getattr(self, "_resolve_cache", None)
        if cache is None:
            cache = {}
            self._resolve_cache = cache
        key = (str(episode.url), int(line or 0))
        hit = cache.get(key)
        if hit and time.time() - hit[0] < 90:
            return hit[1]
        page_url = urljoin(ORIGIN + "/", episode.url)
        page = self._get(page_url, referer=ORIGIN + "/")
        media_kind, rows, child = self._media(page, page_url)
        chosen = rows[min(max(0, int(line or 0)), len(rows) - 1)]
        spec = PlaySpec(
            kind=media_kind, url=child, headers=self._headers(page_url),
            quality=str(chosen.get("quality") or ""),
            note=("javtrailers 官方预告" if media_kind == "direct" else "javtrailers free preview"),
            lines=[{"name": str(row.get("name") or "线路"), "url": str(row.get("url") or "")}
                   for row in rows],
            title=str(episode.name or "预告"),
        )
        cache[key] = (time.time(), spec)
        return spec

    def fetch_cover(self, url: str) -> bytes:
        if not url:
            return b""
        response = requests.get(url, headers=self._headers(ORIGIN + "/"), timeout=20)
        response.raise_for_status()
        return response.content

    def probe_keyword(self, title: str) -> str:
        return _code(title) or str(title or "").strip()[:6] or "预告"

    def contract(self) -> Dict[str, object]:
        data = dict(super().contract())
        data.update({
            "paging": True,
            "asset_role": "preview",
            "search_mode": "html",
            "search_paging": "site /search/<q>?page=N; real pages from Go to last page",
            "note": "只提供公开 free preview；作为正片附属资产，不建第二部作品；单源首页流可按真实页码翻页",
        })
        return data
