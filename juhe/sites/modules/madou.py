"""2048ai（Vite SPA + 站内 AI 短剧 API）适配器。

`https://2048ai.vip/media` 是站点的 AI 短剧入口，页面由 Vite 动态渲染；
通用 HTML 适配器抓不到卡片。浏览器实测真正的内容链路是：

- 首页：`/api/v1/short-dramas?productId=1&sortBy=heat&page=&size=`
- 搜索：`/api/v1/search?productId=1&q=&contentType=drama&page=&size=&sortBy=relevance`
- 详情：`/api/v1/short-dramas/{id}?productId=1`，返回剧集与每集 `videoUrl`
- 公开页：`https://2048ai.vip/media/short-dramas/{id}`，
  具体某集为 `/media/short-dramas/{id}/episodes/{episodeNo}`
- 封面：`coverUrl` 前 100 字节与 `2020-zq3-888` 循环异或
- 播放：`videoUrl` 的 path 交给站点自己的 m3u8 解码网关

`/api/v1/videos` 是同站普通视频流，不是 `/media` 的 AI 短剧入口，不能拿来
充当本片源目录。以上均为公开接口，不涉及登录、付费墙或 DRM 绕过。
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlsplit

import requests

from ...domain import CatalogItem, CatalogPage, Episode, PlaySpec, Season, Section, Source, TitleDetail
from ..base import Adapter, UA, register

API_BASE = "https://mdaiapi.2346dv1m.work/api/v1"
API_ORIGIN = "https://mdaiapi.2346dv1m.work"
PLAY_GATEWAY = "https://gwbe.jw5cqzrc.work/api/resource-pool/m3u8/decode/by/path"
COVER_KEY = b"2020-zq3-888"
COVER_MASK_LEN = 100
PRODUCT_ID = 1


def _looks_like_image(data: bytes) -> bool:
    if not data or len(data) < 12:
        return False
    return (data.startswith(b"\xff\xd8") or data.startswith(b"\x89PNG")
            or data.startswith(b"GIF8")
            or (data.startswith(b"RIFF") and data[8:12] == b"WEBP")
            or data[4:12] in (b"ftypavif", b"ftypavis"))


def decode_cover(data: bytes) -> bytes:
    """站点封面只混淆前 100 字节；已经是图片的地址原样返回。"""
    if not data or _looks_like_image(data):
        return data
    out = bytearray(data)
    for i in range(min(COVER_MASK_LEN, len(out))):
        out[i] ^= COVER_KEY[i % len(COVER_KEY)]
    return bytes(out)


def playback_url(raw: str) -> str:
    """把详情里的原始 m3u8 换成站点播放器实际使用的解码地址。"""
    raw = str(raw or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except Exception:  # noqa: BLE001
        return raw
    path = parts.path.lstrip("/")
    if not path.lower().endswith((".m3u8", ".m3u")):
        return raw
    if path.startswith("short-drama-preview/"):
        return f"{API_ORIGIN}/api/v1/m3u8/proxy?path={quote(path, safe='')}"
    if parts.path.endswith("/m3u8/decode/by/path"):
        return raw
    low = path.lower()
    # 与原站播放器一致：非 jpg/jpd 路径且自带 query 的地址不再包网关。
    if parts.query and not (low.startswith("jpg/") or low.startswith("jpd/")):
        return raw
    return f"{PLAY_GATEWAY}?path={quote(path, safe='')}"


def _seconds_text(value: Any) -> str:
    try:
        sec = int(value or 0)
    except Exception:  # noqa: BLE001
        sec = 0
    if sec <= 0:
        return ""
    return f"{sec // 60}:{sec % 60:02d}"


@register
class MadouAdapter(Adapter):
    kind = "madou"
    aliases = ("2048ai", "2048")
    domains = ("2048ai.vip",)
    PAGE_SIZE = 24

    def _headers(self, referer: str = "") -> Dict[str, str]:
        base = (self.source.base or "https://2048ai.vip").rstrip("/")
        return {
            "User-Agent": UA,
            "Accept": "application/json, text/plain, */*",
            "Referer": referer or (base + "/"),
            # Origin 只能是 scheme://host，不能带 /media 这类路径。
            "Origin": self._origin(),
        }

    def _origin(self) -> str:
        try:
            parts = urlsplit(self.source.base or "https://2048ai.vip")
            if parts.scheme and parts.netloc:
                return f"{parts.scheme}://{parts.netloc}"
        except Exception:  # noqa: BLE001
            pass
        return "https://2048ai.vip"

    def headers(self) -> Dict[str, str]:
        return self._headers()

    def _api(self, path: str, params: Optional[dict] = None,
             referer: str = "") -> Any:
        url = API_BASE + path
        r = requests.get(url, params=params, headers=self._headers(referer), timeout=30)
        if r.status_code >= 400:
            raise RuntimeError(f"接口 HTTP {r.status_code}：{r.text[:120]}")
        try:
            payload = r.json()
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"接口返回不是 JSON：{exc}") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("接口返回格式异常")
        try:
            code = int(payload.get("code") or 0)
        except Exception:  # noqa: BLE001
            code = 0
        if code not in (0, 200):
            raise RuntimeError(str(payload.get("message") or "接口返回失败"))
        data = payload.get("data")
        if data is None:
            raise RuntimeError(str(payload.get("message") or "接口返回空数据"))
        return data

    @staticmethod
    def _page(data: Any) -> tuple[List[dict], int, int]:
        obj = data if isinstance(data, dict) else {}
        raw_items = obj.get("items")
        if not isinstance(raw_items, list):
            raw_items = obj.get("content") or obj.get("list") or []
        raw_items = [x for x in raw_items if isinstance(x, dict)]
        try:
            total = int(obj.get("total") or len(raw_items))
        except Exception:  # noqa: BLE001
            total = len(raw_items)
        try:
            size = int(obj.get("size") or 24)
        except Exception:  # noqa: BLE001
            size = 24
        return raw_items, max(0, total), max(1, size)

    def _item(self, raw: dict) -> CatalogItem:
        sid = str(raw.get("id") or "").strip()
        base = (self.source.base or "https://2048ai.vip").rstrip("/")
        sub_bits: List[str] = []
        try:
            count = int(raw.get("episodeCount") or 0)
        except Exception:  # noqa: BLE001
            count = 0
        if count:
            sub_bits.append(f"全{count}集")
        if raw.get("completed"):
            sub_bits.append("已完结")
        rating = str(raw.get("rating") or "").strip()
        if rating:
            sub_bits.insert(0, f"★ {rating}")
        return CatalogItem(
            title=str(raw.get("title") or "").strip(),
            url=f"{base}/short-dramas/{sid}" if sid else "",
            cover=str(raw.get("coverUrl") or "").strip(),
            sub=" · ".join(sub_bits),
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
            extra={"episode_count": str(count)} if count else {},
        )

    def discover(self, sort: str = "updated", page: int = 1) -> CatalogPage:
        # 站点只接受 latest / heat；其余排序统一回落到最近更新。
        order = "heat" if str(sort or "").lower() in ("heat", "hot", "rating", "popular") else "latest"
        data = self._api("/short-dramas", {
            "productId": PRODUCT_ID, "sortBy": order,
            "page": page, "size": self.PAGE_SIZE,
        })
        raw_items, total, size = self._page(data)
        items = [self._item(x) for x in raw_items if x.get("id")]
        pages = max(1, math.ceil(total / size)) if total else 1
        note = "热度优先" if order == "heat" else "最近更新"
        return CatalogPage(
            sections=[Section("AI短剧", items, note)],
            pages=pages, page=page, total_count=total,
            note=f"AI短剧 {total} 部" if total else "",
        )

    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        data = self._api("/search", {
            "productId": PRODUCT_ID, "q": keyword, "page": page,
            "size": self.PAGE_SIZE, "contentType": "drama",
            "sortBy": "relevance",
        })
        raw_items, total, size = self._page(data)
        items = [self._item(x) for x in raw_items
                 if x.get("id") and str(x.get("contentType") or "drama") == "drama"]
        pages = max(1, math.ceil(total / size)) if total else 1
        return CatalogPage(
            sections=[Section(f"搜索“{keyword}”", items, f"{total} 部短剧")],
            pages=pages, page=page, total_count=total,
        )

    def detail(self, url: str) -> TitleDetail:
        ident = self._series_id(url)
        if not ident:
            raise RuntimeError("详情地址里没有短剧 id")
        data = self._api(f"/short-dramas/{ident}", {"productId": PRODUCT_ID}, referer=url)
        if not isinstance(data, dict):
            raise RuntimeError("详情接口返回为空")
        title = str(data.get("title") or "").strip()
        if not title:
            raise RuntimeError("详情没有标题")
        base = (self.source.base or "https://2048ai.vip").rstrip("/")
        page_url = f"{base}/short-dramas/{ident}"
        raw_eps = data.get("episodes")
        if not isinstance(raw_eps, list):
            raw_eps = []
        episodes: List[Episode] = []
        for pos, raw in enumerate(raw_eps, start=1):
            if not isinstance(raw, dict):
                continue
            try:
                no = int(raw.get("episodeNo") or pos)
            except Exception:  # noqa: BLE001
                no = pos
            try:
                duration = int(raw.get("durationSec") or 0)
            except Exception:  # noqa: BLE001
                duration = 0
            try:
                video_id = int(raw.get("videoId") or 0)
            except Exception:  # noqa: BLE001
                video_id = 0
            name = str(raw.get("titleOverride") or raw.get("title") or "").strip()
            if not name:
                name = f"第{no}集"
            episodes.append(Episode(
                index=no,
                name=name,
                url=f"{page_url}/episodes/{no}",
                episode_id=video_id,
                duration=duration,
            ))
        if not episodes:
            raise RuntimeError("这部短剧没有可播放的选集")
        episodes.sort(key=lambda e: e.index)

        try:
            count = int(data.get("episodeCount") or len(episodes))
        except Exception:  # noqa: BLE001
            count = len(episodes)
        meta_bits: List[str] = []
        rating = str(data.get("rating") or "").strip()
        if rating:
            meta_bits.append(f"★ {rating}")
        meta_bits.append(f"全{count}集" if count else f"{len(episodes)}集")
        meta_bits.append("已完结" if data.get("completed") else "连载中")
        try:
            heat = int(data.get("heatCount") or 0)
        except Exception:  # noqa: BLE001
            heat = 0
        if heat:
            meta_bits.append(f"热度 {heat / 10000:.1f}万")
        return TitleDetail(
            title=title,
            cover=str(data.get("coverUrl") or "").strip(),
            desc=str(data.get("description") or "").strip(),
            tags=[],
            meta=" · ".join(meta_bits),
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
            url=url, page_url=page_url,
            seasons=[Season("正片", episodes, url=page_url)],
            note="该源为 AI 短剧，按剧集与集数组织",
        )

    def resolve(self, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        ident = self._series_id(episode.url)
        if not ident:
            raise RuntimeError("选集地址里没有短剧 id")
        data = self._api(f"/short-dramas/{ident}", {"productId": PRODUCT_ID},
                         referer=episode.url)
        if not isinstance(data, dict):
            raise RuntimeError("播放接口返回为空")
        rows = data.get("episodes")
        if not isinstance(rows, list):
            rows = []
        target: Dict[str, Any] = {}
        wanted_no = self._episode_no(episode.url) or int(episode.index or 0)
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            try:
                no = int(raw.get("episodeNo") or 0)
            except Exception:  # noqa: BLE001
                no = 0
            try:
                vid = int(raw.get("videoId") or 0)
            except Exception:  # noqa: BLE001
                vid = 0
            if (episode.episode_id and vid == int(episode.episode_id)) or (wanted_no and no == wanted_no):
                target = raw
                break
        raw_url = str(target.get("videoUrl") or "").strip() if target else ""
        if not raw_url:
            raise RuntimeError("该集没有返回播放地址")
        url = playback_url(raw_url)
        title = str(data.get("title") or episode.name).strip()
        try:
            no = int(target.get("episodeNo") or wanted_no or 0)
        except Exception:  # noqa: BLE001
            no = 0
        if no:
            title = f"{title} 第{no}集"
        return PlaySpec(
            kind="hls" if ".m3u8" in url.lower() or ".m3u" in url.lower() else "direct",
            url=url,
            headers=self._headers(episode.url),
            quality=quality,
            note="AI短剧",
            title=title,
        )

    def fetch_cover(self, url: str) -> bytes:
        if not url:
            return b""
        r = requests.get(url, headers=self._headers(), timeout=20)
        r.raise_for_status()
        return decode_cover(r.content)

    def probe_keyword(self, title: str) -> str:
        # 该站搜索按分词匹配，长句整串会返回 0；体检用前 2 字即可验证接口。
        text = str(title or "").strip()
        return text[:2] if len(text) >= 2 else (text or "剧")

    @staticmethod
    def _series_id(value: str) -> str:
        text = str(value or "")
        m = re.search(r"/short-dramas/(\d+)", text)
        if m:
            return m.group(1)
        m = re.search(r"^\s*(\d+)\s*$", text)
        return m.group(1) if m else ""

    @staticmethod
    def _episode_no(value: str) -> int:
        text = str(value or "")
        m = re.search(r"/episodes/(\d+)", text)
        if not m:
            return 0
        try:
            return int(m.group(1))
        except Exception:  # noqa: BLE001
            return 0
