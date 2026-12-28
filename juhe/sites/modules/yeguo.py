"""野果短剧适配器（sites/modules），：完全本地解析，不依赖浏览器/iframe。

链路（逆向自站点前端 chunk）：
    POST https://www.yeguodj.com/api.php<path>   form 编码公共参数
    -> {data, sign, ...}；data 为 base64(AES-128-CBC 密文)，空格需还原为 '+'
    -> pkcs7 去填充得到明文 JSON
签名：除 sign/_ver 外按键字典序拼 k=v + sign_key，SHA256 后再 MD5。
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import secrets
import threading
import time
import urllib.parse
from typing import Dict, List, Optional

import requests
from Crypto.Cipher import AES

from ...domain import CatalogItem, CatalogPage, Episode, PlaySpec, Season, Section, TitleDetail
from ..base import Adapter, UA, register

API_BASE = "https://www.yeguodj.com/api.php"
PUBLIC = {
    "bundleId": "com.pwa.mater", "version": "1.3.2", "oauth_type": "web",
    "language": "zh", "via": "pwa", "token": "", "host": "yeguodj.com",
}
CRYPT = {
    "mode": "CBC",
    "key": "2acf7e91e9864673",
    "iv": "1c29882d3ddfcfd6",
    "sign_key": "5589d41f92a597d016b037ac37db243d",
}
COVER_BASE = "https://pic.biacea.cn"
MEDIA_KEY = "f5d965df75336270"
MEDIA_IV = "97b60394abc2fbe1"
_IMG_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"RIFF", b"GIF8", b"BM")

_cache: Dict[str, tuple] = {}
_cache_lock = threading.Lock()


def _pkcs7_unpad(data: bytes) -> bytes:
    if not data:
        return data
    n = data[-1]
    return data[:-n] if 0 < n <= 16 else data


def decrypt_payload(b64: str) -> bytes:
    raw = base64.b64decode(b64.replace(" ", "+") + "=" * (-len(b64) % 4))
    cipher = AES.new(CRYPT["key"].encode(), AES.MODE_CBC, CRYPT["iv"].encode())
    return _pkcs7_unpad(cipher.decrypt(raw))


def verify_sign(params: Dict[str, object], sign: str) -> bool:
    if not sign:
        return True
    parts = []
    for key in sorted(k for k in params if k not in ("sign", "_ver")):
        val = params[key]
        if isinstance(val, (dict, list)):
            val = json.dumps(val, ensure_ascii=False, separators=(",", ":"))
        parts.append(f"{key}={str(val).replace(' ', '+')}")
    raw = "&".join(parts) + CRYPT["sign_key"]
    return hashlib.md5(hashlib.sha256(raw.encode()).hexdigest().encode()).hexdigest() == sign


def call(path: str, extra: Optional[Dict[str, object]] = None, ttl: float = 120) -> dict:
    """带内存缓存的接口调用。返回解密后的整包（含 data/status/msg）。"""
    params: Dict[str, object] = dict(PUBLIC)
    oid = secrets.token_hex(16)
    params.update({"oauth_id": oid, "trace_id": oid})
    if extra:
        params.update(extra)
    ck = path + "|" + json.dumps(extra or {}, sort_keys=True, ensure_ascii=False)
    now = time.time()
    with _cache_lock:
        hit = _cache.get(ck)
        if hit and now - hit[0] < ttl:
            return hit[1]

    # data 里可能含中文，requests 用 data=dict 会自动 urlencode
    resp = requests.post(
        API_BASE + path, data={k: (v if not isinstance(v, (dict, list))
                                       else json.dumps(v, ensure_ascii=False)) for k, v in params.items()},
        headers={"User-Agent": UA, "Referer": "https://yeguodj.com/",
                 "Content-Type": "application/x-www-form-urlencoded"},
        timeout=25,
    )
    resp.raise_for_status()
    env = resp.json()
    payload = env.get("data")
    if isinstance(payload, str) and payload:
        text = decrypt_payload(payload)
        body = json.loads(text)
        inner = body
        status = env.get("errcode", env.get("status", 1))
        msg = env.get("msg", "")
        if isinstance(body, dict) and "data" in body:
            inner = body.get("data")
            status = body.get("status", status)
            msg = body.get("msg", msg)
        out = {"data": inner, "status": status, "msg": msg}
    else:
        out = {"data": payload, "status": env.get("status", 1), "msg": env.get("msg", "")}
    with _cache_lock:
        _cache[ck] = (now, out)
    return out


def _data(path: str, extra: Optional[Dict[str, object]] = None, ttl: float = 120) -> object:
    res = call(path, extra, ttl=ttl)
    data = res.get("data")
    if data is None:
        raise RuntimeError(str(res.get("msg") or "接口返回空数据"))
    return data


def decrypt_media(data: bytes) -> bytes:
    """站点封面/媒体资源整体 AES-128-CBC（media_key/media_iv）加密，这里还原成图片字节。"""
    if not data or len(data) % 16:
        return data
    try:
        pt = AES.new(MEDIA_KEY.encode(), AES.MODE_CBC, MEDIA_IV.encode()).decrypt(data)
        pt = _pkcs7_unpad(pt)
    except Exception:  # noqa: BLE001
        return data
    return pt if any(pt.startswith(m) for m in _IMG_MAGIC) else data


def cover_url(url: str) -> str:
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return COVER_BASE + url
    return url


def playlet_id_from_url(url: str) -> int:
    m = re.search(r"/(?:detail|video)/(\d+)", url)
    return int(m.group(1)) if m else 0


def episode_page_url(pid: int, sort: int) -> str:
    """站内可分享的播放页：第 1 集走基础播放页，其余集走 /ep-N/。"""
    base = f"https://yeguodj.com/drama/video/{pid}/"
    return base if int(sort) <= 1 else f"{base}ep-{int(sort)}/"


def _item(raw: dict, source_id: str, source_name: str) -> CatalogItem:
    pid = int(raw.get("video_id") or raw.get("id") or 0)
    title = str(raw.get("title") or raw.get("video_title") or "")
    return CatalogItem(
        title=title,
        url=f"https://yeguodj.com/drama/detail/{pid}/",
        cover=cover_url(str(raw.get("cover") or raw.get("cover_img") or "")),
        sub=str(raw.get("play_count_text") or ""),
        source_id=source_id, source_name=source_name, kind="yeguo",
        extra={"playlet_id": str(pid), "tags": ",".join(str(t) for t in (raw.get("tags") or []))},
    )


@register
class YeguoAdapter(Adapter):
    aliases = ("yeguo",)
    domains = ("yeguodj.com",)
    kind = "yeguo"

    def discover(self, sort: str = "updated", page: int = 1) -> CatalogPage:
        if sort == "all":
            data = _data("/api/theater/exploreList", {"page": page, "page_size": 24})
            items = [_item(x, self.source.id, self.source.name) for x in (data.get("list") or [])]
            total = int(data.get("total") or 0)
            pages = max(1, math.ceil(total / 24)) if total else page
            note = f"共 {total} 部" if total else ""
            return CatalogPage(sections=[Section("全部短剧", items, note)], pages=pages,
                               page=page, note=note, total_count=total)

        if sort == "hot":
            data = _data("/api/search/home", {})
            top = data.get("daily_top") or []
            hot = data.get("hot_recommends") or []
            items = [_item(x, self.source.id, self.source.name) for x in (top + hot)]
            return CatalogPage(sections=[Section("今日热榜", items, "")], pages=1,
                               page=1, note="今日热榜", total_count=len(items))

        data = _data("/api/home/homePage", {})
        sections: List[Section] = []
        top = data.get("top_list") or []
        if top:
            sections.append(Section("今日推荐", [_item(x, self.source.id, self.source.name) for x in top], ""))
        pages = 1
        declared_total = len(top)
        modules = ((data.get("modules") or {}).get("list") or [])
        # 第一页用首页自带条目，翻页走 recommendList，保证各分区页码同步
        for mod in modules:
            code = str(mod.get("code") or "")
            title = str(mod.get("title") or code)
            total = int(mod.get("item_total") or 0)
            if page > 1 and code:
                try:
                    rows = _data("/api/page/recommendList", {"code": code, "page": page})
                    raw_items = rows.get("list") or []
                except Exception:  # noqa: BLE001
                    raw_items = []
            else:
                raw_items = mod.get("items") or []
            items = [_item(x, self.source.id, self.source.name) for x in raw_items]
            if not items:
                continue
            note = f"{total} 部 · 第 {page} 页" if total else ""
            sections.append(Section(title, items, note))
            if total:
                declared_total += total
                pages = max(pages, math.ceil(total / 12))
        return CatalogPage(sections=sections, pages=max(1, pages), page=page,
                           total_count=declared_total)

    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        data = _data("/api/search/result", {"keyword": keyword, "page": page})
        items = [_item(x, self.source.id, self.source.name) for x in (data.get("list") or [])]
        total = int(data.get("total") or 0)
        pages = max(1, math.ceil(total / 10)) if total else page
        return CatalogPage(
            sections=[Section(f"搜索“{keyword}”", items, f"共 {total} 部" if total else "")],
            pages=pages, page=page, total_count=total,
        )

    def detail(self, url: str) -> TitleDetail:
        pid = playlet_id_from_url(url)
        if not pid:
            raise ValueError("无法从地址解析作品 id")
        data = _data("/api/playlet/detail", {"id": pid})
        episodes: List[Episode] = []
        for pos, ep in enumerate(data.get("episodes") or [], 1):
            access = ep.get("access") or {}
            sort = int(ep.get("sort") or pos)
            episodes.append(Episode(
                index=sort,
                name=str(ep.get("title") or f"第{sort}集"),
                url=episode_page_url(pid, sort),
                episode_id=int(ep.get("id") or 0),
                locked=not bool(access.get("can_play", True)),
                duration=int(ep.get("duration") or 0),
            ))
        tags = [str(t) for t in (data.get("tags") or [])]
        meta_bits = []
        if data.get("play_count_text"):
            meta_bits.append(f"{data['play_count_text']} 播放")
        if data.get("episode_count"):
            meta_bits.append(f"共 {data['episode_count']} 集")
        if data.get("resolution"):
            meta_bits.append(str(data["resolution"]))
        if data.get("serialize_status_text"):
            meta_bits.append(str(data["serialize_status_text"]))
        return TitleDetail(
            title=str(data.get("title") or ""),
            cover=cover_url(str(data.get("cover") or "")),
            desc=str(data.get("description") or ""),
            tags=tags,
            meta=" · ".join(meta_bits),
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
            url=url, seasons=[Season("全部剧集", episodes,
                                      url=f"https://yeguodj.com/drama/detail/{pid}/")],
            note=str(data.get("episode_description") or "")[:80],
        )

    def fetch_cover(self, url: str) -> bytes:
        import requests

        r = requests.get(url, headers={"User-Agent": UA}, timeout=15)
        r.raise_for_status()
        return decrypt_media(r.content)

    def resolve(self, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        pid = playlet_id_from_url(episode.url)
        if not pid or not episode.episode_id:
            raise ValueError("缺少作品/剧集 id")
        data = _data("/api/playlet/play", {
            "playlet_id": pid, "video_id": pid, "episode_id": episode.episode_id,
        }, ttl=60)
        access = data.get("access") or {}
        if not access.get("can_play", True):
            raise RuntimeError(str(access.get("reason") or "该集暂不可播放"))
        lines: List[Dict[str, str]] = []
        for row in data.get("episodeAll") or []:
            if int(row.get("id") or 0) != episode.episode_id:
                continue
            for v in row.get("video_lines") or []:
                if v.get("url"):
                    lines.append({"name": str(v.get("name") or "线路"), "url": str(v["url"])})
            if not lines and row.get("video_url"):
                lines.append({"name": "默认线路", "url": str(row["video_url"])})
            break
        if not lines and data.get("video_url"):
            lines.append({"name": "默认线路", "url": str(data["video_url"])})
        if not lines:
            raise RuntimeError("接口未返回可播放地址")
        idx = max(0, min(int(line or 0), len(lines) - 1))
        return PlaySpec(
            kind="hls", url=lines[idx]["url"], headers=self.headers(),
            quality=str(data.get("resolution") or ""), lines=lines,
            title=f"{data.get('drama_name') or ''} {episode.name}".strip(),
        )
