"""荔枝短剧（Nuxt + /api/v1）适配器。

站点首页/详情由 Nuxt SSR 输出，卡片封面是外部图床的 AES-CBC 密文；
真正可用的目录、搜索、详情、播放地址都在站点自身的 `/api/v1` 接口里：

- 目录：`/api/v1/drama/list?page=&size=`
- 搜索：`/api/v1/search?keyword=&page=`
- 详情：`/api/v1/drama/{id}` + `/api/v1/drama/{id}/episodes`
- 播放：`/api/v1/drama/{id}/ep/{ep}` -> `playbackUrl`（HLS）

封面密钥在页面 `window.__NUXT__.config.public.imageAesKeyHex / imageAesIvHex`，
只用于还原站点自己返回的封面，不涉及登录、付费或 DRM 绕过。
"""

from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

import requests

from ...domain import CatalogItem, CatalogPage, Episode, PlaySpec, Season, Section, Source, TitleDetail
from ..base import Adapter, register


@register
class LitchiAdapter(Adapter):
    kind = "litchi"
    aliases = ("lizhidj", "lizhi")
    domains = ("lizhidj.com", "liz01.com")

    API = "/api/v1"
    PAGE_SIZE = 24

    def __init__(self, source: Source) -> None:
        super().__init__(source)
        self._cover_crypto: Optional[tuple[bytes, bytes]] = None
        self._cover_key_loaded = False

    # ------------------------------------------------------------------ 网络
    def _headers(self, referer: str = "") -> Dict[str, str]:
        return {
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/131.0.0.0 Safari/537.36"),
            "Accept": "application/json, text/plain, */*",
            "Referer": referer or (self.source.base.rstrip("/") + "/"),
            "Origin": self.source.base.rstrip("/"),
        }

    def _api(self, path: str, params: Optional[dict] = None,
             referer: str = "") -> Any:
        url = self.source.base.rstrip("/") + self.API + path
        r = self._get(url, params=params, referer=referer)
        if r.status_code >= 400:
            raise RuntimeError(f"接口 HTTP {r.status_code}：{r.text[:120]}")
        try:
            payload = r.json()
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"接口返回不是 JSON：{exc}") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("接口返回格式异常")
        if not payload.get("success", False):
            msg = str(payload.get("message") or "接口返回失败")
            raise RuntimeError(msg)
        return payload.get("data")

    def _get(self, url: str, params: Optional[dict] = None,
             referer: str = "", attempts: int = 3):
        """带重试的 GET：TLS 被中途掐断（SSL EOF）、连接被重置、5xx 都值得再试一次。

        v4.4.0 起：契约体检里详情环节偶发 `SSLError UNEXPECTED_EOF_WHILE_READING`，
        同一地址手动再打就是 200——纯瞬时问题，不该让整部剧的详情直接判死。
        """
        last: Optional[Exception] = None
        for i in range(max(1, attempts)):
            try:
                r = requests.get(url, params=params, headers=self._headers(referer), timeout=30)
                if r.status_code >= 500 or r.status_code == 429:
                    last = RuntimeError(f"接口 HTTP {r.status_code}")
                    if i + 1 < attempts:
                        time.sleep(0.6 * (i + 1))
                        continue
                    return r
                return r
            except requests.RequestException as exc:
                last = exc
                if i + 1 < attempts:
                    time.sleep(0.6 * (i + 1))
                    continue
        raise RuntimeError(f"接口请求失败（已试 {attempts} 次）：{type(last).__name__}: {last}")

    def _page_items(self, data: Any, page: int) -> tuple[List[dict], int, int]:
        """兼容目录/搜索两种 page 结构，返回 (items, total, size)。"""
        obj = data or {}
        if isinstance(obj.get("page"), dict):
            obj = obj["page"]
        items = obj.get("items") if isinstance(obj, dict) else []
        items = items if isinstance(items, list) else []
        try:
            total = int(obj.get("total") or len(items))
        except Exception:  # noqa: BLE001
            total = len(items)
        try:
            size = int(obj.get("size") or self.PAGE_SIZE)
        except Exception:  # noqa: BLE001
            size = self.PAGE_SIZE
        return items, max(0, total), max(1, size)

    def _item(self, raw: dict) -> CatalogItem:
        title = str(raw.get("title") or "").strip()
        sid = str(raw.get("id") or "").strip()
        slug = str(raw.get("slug") or "").strip()
        if sid and slug:
            url = f"{self.source.base.rstrip('/')}/drama/{sid}-{slug}/"
        elif sid:
            url = f"{self.source.base.rstrip('/')}/drama/{sid}/"
        else:
            url = ""
        total = raw.get("totalEpisodes")
        pub = raw.get("publishedEpisodeCount")
        if raw.get("partial") and pub:
            sub = f"更新至 {pub} 集" + (f" / 共 {total} 集" if total else "")
        elif total:
            sub = f"全 {total} 集"
        else:
            sub = ""
        cover = str(raw.get("coverUrl") or "").strip()
        return CatalogItem(
            title=title, url=url, cover=cover, sub=sub,
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
        )

    # ------------------------------------------------------------------ 契约
    def discover(self, sort: str = "updated", page: int = 1) -> CatalogPage:
        data = self._api("/drama/list", {"page": page, "size": self.PAGE_SIZE},
                         referer=self.source.base.rstrip("/") + "/")
        raw_items, total, size = self._page_items(data, page)
        items = [self._item(x) for x in raw_items if isinstance(x, dict) and x.get("id")]
        pages = max(1, math.ceil(total / size)) if total else 1
        return CatalogPage(
            sections=[Section(self.source.name, items, "站内目录")],
            pages=pages, page=page, total_count=total,
            note=f"全站 {total} 部" if total else "",
        )

    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        data = self._api("/search", {"keyword": keyword, "page": page},
                         referer=self.source.base.rstrip("/") + "/")
        result = (data or {}).get("result") if isinstance(data, dict) else {}
        raw_items, total, size = self._page_items(result, page)
        items = [self._item(x) for x in raw_items if isinstance(x, dict) and x.get("id")]
        pages = max(1, math.ceil(total / size)) if total else 1
        return CatalogPage(
            sections=[Section(f"搜索“{keyword}”", items, f"{total} 条结果")],
            pages=pages, page=page, total_count=total,
        )

    def detail(self, url: str) -> TitleDetail:
        ident = self._drama_id(url)
        if not ident:
            raise RuntimeError("详情地址里没有作品 id")
        data = self._api(f"/drama/{ident}", referer=url)
        if not isinstance(data, dict):
            raise RuntimeError("详情接口返回为空")
        title = str(data.get("title") or "").strip()
        cover = str(data.get("coverUrl") or "").strip()
        desc = str(data.get("description") or "").strip()
        tags = [str(t.get("name") if isinstance(t, dict) else t)
                for t in (data.get("tags") or []) if t]
        raw_eps = self._api(f"/drama/{ident}/episodes", referer=url)
        eps: List[Episode] = []
        for raw in raw_eps if isinstance(raw_eps, list) else []:
            if not isinstance(raw, dict):
                continue
            try:
                no = int(raw.get("epNo") or 0)
            except Exception:  # noqa: BLE001
                no = 0
            if no <= 0:
                continue
            ep_id = raw.get("episodeId")
            try:
                ep_id = int(ep_id or 0)
            except Exception:  # noqa: BLE001
                ep_id = 0
            eps.append(Episode(
                index=no,
                name=str(raw.get("title") or f"第{no}集"),
                url=f"{self.source.base.rstrip('/')}/drama/{ident}/ep-{no}/",
                episode_id=ep_id,
                locked=bool(raw.get("locked")),
                duration=int(raw.get("durationSeconds") or 0),
            ))
        seasons = [Season("全部剧集", eps)] if eps else []
        note = ""
        if any(e.locked for e in eps):
            note = "部分集为站点 App 专享，桌面端只能播放站点公开的集"
        return TitleDetail(
            title=title, cover=cover, desc=desc, tags=tags,
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
            url=url, page_url=url, seasons=seasons, note=note,
        )

    def resolve(self, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        ident = self._drama_id(episode.url)
        ep_no = self._episode_no(episode.url) or int(episode.index or 0)
        if not ident or ep_no <= 0:
            raise RuntimeError("缺少作品 id 或集号")
        data = self._api(f"/drama/{ident}/ep/{ep_no}", referer=episode.url)
        if not isinstance(data, dict):
            raise RuntimeError("播放接口返回为空")
        playback = str(data.get("playbackUrl") or "").strip()
        if not playback:
            raise RuntimeError("该集没有返回播放地址")
        playlist = urljoin(self.source.base.rstrip("/") + "/", playback)
        return PlaySpec(
            kind="hls" if ".m3u8" in playlist.lower() else "direct",
            url=playlist,
            headers=self._headers(episode.url),
            quality=quality,
            note=str(data.get("epTitle") or ""),
            title=episode.name,
        )

    # ------------------------------------------------------------------ 封面
    def fetch_cover(self, url: str) -> bytes:
        if not url:
            return b""
        r = requests.get(url, headers=self._headers(), timeout=20)
        r.raise_for_status()
        data = r.content
        if self._is_image(data):
            return data
        key_iv = self._load_cover_key()
        if not key_iv:
            return data
        from Crypto.Cipher import AES
        from Crypto.Util.Padding import unpad

        key, iv = key_iv
        try:
            plain = AES.new(key, AES.MODE_CBC, iv).decrypt(data)
            plain = unpad(plain, 16)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"封面解密失败：{exc}") from exc
        if not self._is_image(plain):
            raise RuntimeError("封面解密后不是图片")
        return plain

    def _load_cover_key(self) -> Optional[tuple[bytes, bytes]]:
        if self._cover_key_loaded:
            return self._cover_crypto
        self._cover_key_loaded = True
        try:
            r = requests.get(self.source.base.rstrip("/") + "/",
                             headers=self._headers(), timeout=20)
            r.raise_for_status()
            html = r.text
            key = re.search(r'imageAesKeyHex\s*:\s*["\']([0-9a-fA-F]{32})["\']', html)
            iv = re.search(r'imageAesIvHex\s*:\s*["\']([0-9a-fA-F]{32})["\']', html)
            if key and iv:
                self._cover_crypto = (bytes.fromhex(key.group(1)), bytes.fromhex(iv.group(1)))
        except Exception:  # noqa: BLE001
            self._cover_crypto = None
        return self._cover_crypto

    @staticmethod
    def _is_image(data: bytes) -> bool:
        if not data or len(data) < 16:
            return False
        return (data.startswith(b"\xff\xd8") or data.startswith(b"\x89PNG")
                or data.startswith(b"GIF8")
                or (data.startswith(b"RIFF") and data[8:12] == b"WEBP")
                or data[4:12] in (b"ftypavif", b"ftypavis"))

    @staticmethod
    def _drama_id(value: str) -> str:
        m = re.search(r"/drama/(\d+)", str(value or ""))
        return m.group(1) if m else ""

    @staticmethod
    def _episode_no(value: str) -> int:
        m = re.search(r"/ep-(\d+)", str(value or ""))
        if not m:
            m = re.search(r"[?&]ep=(\d+)", str(value or ""))
        try:
            return int(m.group(1)) if m else 0
        except Exception:  # noqa: BLE001
            return 0
