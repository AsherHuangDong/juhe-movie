"""声明式站点：一个 JSON 描述接口、字段映射与解密，新增站点零代码。

示例（`juhe/sites/specs/demo.json`）：
{
  "id": "demo", "name": "示例站", "base": "https://demo.com", "kind": "demo",
  "domains": ["demo.com"],
  "crypto": {"algo": "aes-cbc", "key": "hex", "iv": "hex", "encoding": "base64", "unwrap": "data"},
  "discover": {"url": "/api/list?page={page}", "sections": [{"name": "推荐", "items": "data.list"}],
               "pages": "data.pages"},
  "search":   {"url": "/api/search?q={q}&page={page}", "items": "data.list", "pages": "data.pages"},
  "detail":   {"url": "/api/detail?id={id}", "id_pattern": "(\\d+)", "title": "data.title",
               "cover": "data.cover", "desc": "data.desc", "tags": "data.tags",
               "episodes": "data.episodes",
               "map": {"index": "n", "name": "name", "url": "url", "locked": "paid"}},
  "resolve":  {"url": "/api/play?id={id}", "playlist": "data.url", "kind": "data.kind",
               "lines": "data.lines"},
  "cover_crypto": true
}
"""

from __future__ import annotations

import base64
import json
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urljoin, urlsplit

import requests

from ..domain import CatalogItem, CatalogPage, Episode, PlaySpec, Season, Section, Source, TitleDetail
from ..categories import normalize_category
from .base import UA, Adapter

SPEC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "specs")


# --------------------------------------------------------------------------- 工具
def _read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def list_specs() -> List[dict]:
    out: List[dict] = []
    if not os.path.isdir(SPEC_DIR):
        return out
    for name in sorted(os.listdir(SPEC_DIR)):
        if not name.endswith(".json") or name.startswith("_"):
            continue
        try:
            spec = _read_json(os.path.join(SPEC_DIR, name))
            if isinstance(spec, dict) and spec.get("id"):
                out.append(spec)
        except Exception:  # noqa: BLE001 单个 spec 坏了不影响其它
            continue
    return out


def dig(obj: Any, path: str, default: Any = None) -> Any:
    """点路径取值：`data.list`、`list.0.name`。空路径返回自身。"""
    if not path:
        return obj
    cur = obj
    for part in str(path).split("."):
        if part == "":
            continue
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return default
        else:
            return default
        if cur is None:
            return default
    return cur


def tmpl(text: str, **kw: Any) -> str:
    out = str(text or "")
    for key, val in kw.items():
        out = out.replace("{" + key + "}", quote(str(val), safe="") if key in ("q",) else str(val))
    return out


def _decrypt(cfg: dict, raw: bytes) -> bytes:
    algo = str(cfg.get("algo") or "aes-cbc").lower()
    key = bytes.fromhex(str(cfg.get("key") or "")) if cfg.get("key_hex", True) else str(cfg.get("key")).encode()
    iv = bytes.fromhex(str(cfg.get("iv") or "")) if cfg.get("iv") else b""
    if "cbc" in algo:
        from Crypto.Cipher import AES
        from Crypto.Util.Padding import unpad

        cipher = AES.new(key, AES.MODE_CBC, iv or bytes(16))
        return unpad(cipher.decrypt(raw), 16)
    if "ecb" in algo:
        from Crypto.Cipher import AES
        from Crypto.Util.Padding import unpad

        return unpad(AES.new(key, AES.MODE_ECB).decrypt(raw), 16)
    raise RuntimeError(f"不支持的加密算法：{algo}")


# --------------------------------------------------------------------------- 适配器
class SpecAdapter(Adapter):
    kind = "spec"

    def __init__(self, source: Source, spec: Optional[dict] = None) -> None:
        super().__init__(source)
        self.spec = spec or {}
        self.kind = str(self.spec.get("kind") or self.source.kind or "spec")
        self._session: Optional[requests.Session] = None

    # ---- 匹配 ----
    @classmethod
    def match(cls, source: Source) -> Optional["SpecAdapter"]:
        specs = list_specs()
        host = (urlsplit(source.base).hostname or "").lower() if source.base else ""
        for spec in specs:
            if str(spec.get("id")) == source.id:
                return cls(source, spec)
        for spec in specs:
            kinds = {str(spec.get("kind") or ""), str(spec.get("id") or "")}
            if source.kind and source.kind in kinds:
                return cls(source, spec)
        for spec in specs:
            for dom in spec.get("domains") or []:
                dom = str(dom).lower()
                if host and (host == dom or host.endswith("." + dom)):
                    return cls(source, spec)
        return None

    # ---- 网络 ----
    @property
    def session(self) -> requests.Session:
        if self._session is None:
            s = requests.Session()
            s.headers.update({"User-Agent": UA, "Accept": "*/*",
                              "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})
            for k, v in (self.spec.get("headers") or {}).items():
                s.headers[str(k)] = tmpl(str(v), base=self.source.base)
            self._session = s
        return self._session

    def _call(self, ep: dict, **vars: Any) -> Any:
        """按 endpoint 配置发请求，返回解析后的 JSON/文本。"""
        url = urljoin(self.source.base + "/", tmpl(ep.get("url") or "", base=self.source.base, **vars).lstrip("/"))
        headers = dict(ep.get("headers") or {})
        headers.setdefault("Referer", (self.source.base or "").rstrip("/") + "/")
        method = str(ep.get("method") or "GET").upper()
        params = {k: tmpl(str(v), **vars) for k, v in (ep.get("params") or {}).items()}
        body = ep.get("body")
        r = self.session.request(method, url, params=params or None,
                                 json=body if body is not None else None,
                                 headers=headers, timeout=25)
        if r.status_code >= 400:
            raise RuntimeError(f"{self.source.name} 接口 HTTP {r.status_code}：{r.text[:120]}")
        text = r.text
        crypto = self.spec.get("crypto") or {}
        if crypto:
            raw = base64.b64decode(text.strip().replace(" ", "+")) if str(
                crypto.get("encoding") or "base64") == "base64" else text.encode()
            text = _decrypt(crypto, raw).decode("utf-8", "replace")
        try:
            data = json.loads(text)
        except Exception:  # noqa: BLE001
            return text
        unwrap = ep.get("unwrap") or crypto.get("unwrap")
        return dig(data, str(unwrap)) if unwrap else data

    # ---- 契约 ----
    def discover(self, sort: str = "updated", page: int = 1) -> CatalogPage:
        ep = self.spec.get("discover") or {}
        data = self._call(ep, page=page, sort=sort)
        secs: List[Section] = []
        for sec in ep.get("sections") or []:
            items = self._items(dig(data, sec.get("items") or ""))
            if items:
                secs.append(Section(str(sec.get("name") or self.source.name), items,
                                    str(sec.get("note") or "")))
        if not secs:
            items = self._items(dig(data, ep.get("items") or ""))
            secs = [Section(self.source.name, items, "")]
        pages = int(dig(data, ep.get("pages") or "", 1) or 1)
        return CatalogPage(sections=secs, pages=max(1, pages), page=page)

    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        ep = self.spec.get("search") or {}
        if not ep:
            return CatalogPage(sections=[], pages=1, page=page, note="该片源未配置搜索")
        data = self._call(ep, q=keyword, page=page)
        items = self._items(dig(data, ep.get("items") or ""))
        pages = int(dig(data, ep.get("pages") or "", 1) or 1)
        return CatalogPage(sections=[Section(f"搜索“{keyword}”", items, str(ep.get("note") or ""))],
                           pages=max(1, pages), page=page)

    def detail(self, url: str) -> TitleDetail:
        ep = self.spec.get("detail") or {}
        ident = url
        pat = ep.get("id_pattern")
        if pat:
            m = re.search(str(pat), url)
            ident = m.group(1) if m else url
        data = self._call(ep, id=ident, url=url)
        mapcfg = ep.get("map") or {}
        seasons: List[Season] = []
        raw_seasons = dig(data, ep.get("seasons") or "")
        if isinstance(raw_seasons, list) and raw_seasons:
            for se in raw_seasons:
                eps = [self._ep(x, i + 1, mapcfg) for i, x in enumerate(
                    dig(se, ep.get("episodes_in_season") or "episodes", []) or [])]
                seasons.append(Season(str(dig(se, "name", f"第{i + 1}季")), eps,
                                      url=str(dig(se, "url", "") or "")))
        else:
            eps = [self._ep(x, i + 1, mapcfg) for i, x in enumerate(
                dig(data, ep.get("episodes") or "") or [])]
            if eps:
                seasons = [Season("全部剧集", eps)]
        tags = dig(data, ep.get("tags") or "", []) or []
        tags = [str(t.get("name") if isinstance(t, dict) else t) for t in tags]
        return TitleDetail(
            title=str(dig(data, ep.get("title") or "", "") or ""),
            cover=str(dig(data, ep.get("cover") or "", "") or ""),
            desc=str(dig(data, ep.get("desc") or "", "") or ""),
            tags=tags, source_id=self.source.id, source_name=self.source.name, kind=self.kind,
            url=url, seasons=seasons,
        )

    def resolve(self, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        ep = self.spec.get("resolve") or {}
        data = self._call(ep, url=episode.url, id=episode.url, page=1)
        playlist = str(dig(data, ep.get("playlist") or "url") or "")
        if not playlist:
            raise RuntimeError(str(ep.get("error") or "接口没有返回播放地址"))
        playlist = urljoin(self.source.base + "/", playlist)
        kind = str(dig(data, ep.get("kind") or "", "") or ("hls" if ".m3u8" in playlist else "direct"))
        lines: List[dict] = []
        raw_lines = dig(data, ep.get("lines") or "", []) or []
        for i, ln in enumerate(raw_lines if isinstance(raw_lines, list) else []):
            if isinstance(ln, dict):
                lines.append({"name": str(ln.get("name") or ln.get("title") or f"线路{i + 1}"),
                              "url": str(ln.get("url") or "")})
        return PlaySpec(kind=kind, url=playlist, headers=self.headers(), lines=lines,
                        quality=quality, title=episode.name)

    def fetch_cover(self, url: str) -> bytes:
        if not url:
            return b""
        r = requests.get(url, headers=self.headers(), timeout=15)
        r.raise_for_status()
        data = r.content
        if self.spec.get("cover_crypto") and (self.spec.get("crypto") or {}):
            data = _decrypt(self.spec["crypto"], data)
        return data

    # ---- 内部 ----
    def _items(self, raw: Any) -> List[CatalogItem]:
        out: List[CatalogItem] = []
        for x in raw if isinstance(raw, list) else []:
            if not isinstance(x, dict):
                continue
            out.append(CatalogItem(
                title=str(dig(x, "title") or dig(x, "name") or ""),
                url=str(dig(x, "url") or dig(x, "link") or ""),
                cover=str(dig(x, "cover") or dig(x, "pic") or dig(x, "image") or ""),
                sub=str(dig(x, "sub") or dig(x, "episodes") or ""),
                source_id=self.source.id, source_name=self.source.name, kind=self.kind,
            ))
        return out

    def _ep(self, raw: Any, fallback: int, mapcfg: dict) -> Episode:
        if not isinstance(raw, dict):
            raw = {"url": str(raw)}
        idx = dig(raw, mapcfg.get("index") or "n", fallback) or fallback
        return Episode(
            index=int(idx),
            name=str(dig(raw, mapcfg.get("name") or "name", "") or f"第{fallback}集"),
            url=str(dig(raw, mapcfg.get("url") or "url", "") or ""),
            locked=bool(dig(raw, mapcfg.get("locked") or "paid", False)),
        )


def spec_sources() -> List[dict]:
    """把 spec 文件里的 source 段转成片源配置，供 Settings 自动补全。"""
    out = []
    for spec in list_specs():
        if spec.get("source_enabled") is False:
            continue
        out.append({
            "id": str(spec.get("id")),
            "name": str(spec.get("name") or spec.get("id")),
            "base": str(spec.get("base") or ""),
            "kind": str(spec.get("kind") or spec.get("id")),
            "search_url": str(spec.get("search_url") or ""),
            "enabled": True,
            "category": normalize_category(spec.get("category")),
            "note": str(spec.get("note") or "声明式站点（spec）"),
        })
    return out
