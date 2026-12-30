"""片源适配器基类与注册表。

新增站点的三种方式（由易到难）：
1. 放一个 `juhe/sites/specs/<id>.json`，由 `SpecAdapter` 直接读取（JSON 接口站，零代码）；
2. 在 `juhe/sites/modules/` 放一个模块，继承 `Adapter` 并用 `@register` 注册（复杂签名/加密站）；
3. 只填「片源管理」页面的地址，走 `GenericAdapter`（HTML 嗅探，兜底）。
"""

from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Type

from ..domain import CatalogItem, CatalogPage, Episode, PlaySpec, Source, TitleDetail
from ..evidence import ensure_classified

APP_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# kind -> 适配器类；host 后缀 -> 适配器类
KINDS: Dict[str, Type["Adapter"]] = {}
DOMAINS: Dict[str, Type["Adapter"]] = {}


def register(cls: Type["Adapter"]) -> Type["Adapter"]:
    """类装饰器：登记 kind 与域名，之后新增片源只需 import 到该模块。"""
    for kind in [cls.kind, *getattr(cls, "aliases", ())]:
        if kind:
            KINDS[str(kind)] = cls
    for host in getattr(cls, "domains", ()):
        if host:
            DOMAINS[str(host).lower()] = cls
    return cls


class Adapter:
    """一个片源一种适配器；catalog 只认这套方法。"""

    kind = "generic"
    aliases: tuple = ()
    domains: tuple = ()
    requires_session = False
    session_hint = ""
    supports_search = True
    supports_discover = True

    # 对外公开的方法：这些方法抛出的异常在边界统一挂 errorClass，分类口径只走 evidence.classify_error。
    _PUBLIC_METHODS = frozenset({
        "discover", "search", "detail", "resolve", "fetch_cover",
        "contract", "probe_keyword",
    })

    def __init__(self, source: Source) -> None:
        self.source = source
        self.settings = None  # 由 CatalogService 注入（可选）

    def __getattribute__(self, name: str):
        attr = object.__getattribute__(self, name)
        if name not in Adapter._PUBLIC_METHODS or not callable(attr):
            return attr

        def _classified(*args, **kwargs):
            try:
                return attr(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 边界统一挂分类后原样抛回
                ensure_classified(exc)
                raise

        return _classified

    # ---- 契约 ----
    def discover(self, sort: str = "updated", page: int = 1) -> CatalogPage:
        raise NotImplementedError

    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        raise NotImplementedError

    def detail(self, url: str) -> TitleDetail:
        raise NotImplementedError

    def resolve(self, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        raise NotImplementedError

    # ---- 可选 ----
    def fetch_cover(self, url: str) -> bytes:
        import requests

        r = requests.get(url, headers=self.headers(), timeout=15)
        r.raise_for_status()
        return r.content

    def headers(self) -> Dict[str, str]:
        return {"User-Agent": UA, "Referer": (self.source.base or "") + "/"}

    def session(self):
        """惰性共享会话（Cookie 复用）；需要自定义请求头的适配器可覆写本方法。"""
        import requests

        existing = getattr(self, "_session_obj", None)
        if existing is None:
            existing = requests.Session()
            existing.headers.update(self.headers())
            self._session_obj = existing
        return existing

    # ---- 工具 ----
    def _item(self, raw: dict) -> CatalogItem:
        return CatalogItem(
            title=str(raw.get("title") or ""),
            url=str(raw.get("url") or ""),
            cover=str(raw.get("cover") or ""),
            sub=str(raw.get("sub") or ""),
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
        )

    def _episode(self, raw: dict, fallback: int) -> Episode:
        return Episode(
            index=int(raw.get("num") or raw.get("index") or fallback),
            name=str(raw.get("name") or raw.get("title") or f"第{fallback}集"),
            url=str(raw.get("url") or ""),
            locked=bool(raw.get("paid") or raw.get("locked")),
        )

    def describe(self) -> Dict[str, str]:
        return {"kind": self.kind, "name": self.source.name, "base": self.source.base}

    def probe_keyword(self, title: str) -> str:
        """体检搜索探针用的关键词；站点分词特殊时可覆写。"""
        return (str(title or "").strip() or "剧")[:6]

    def contract(self) -> Dict[str, object]:
        """片源能力清单：给体检/片源页/后续插件化用，不参与抓取。"""
        return {
            "id": self.source.id,
            "name": self.source.name,
            "kind": self.kind,
            "base": self.source.base,
            "domains": list(self.domains),
            "discover": bool(self.supports_discover),
            "search": bool(self.supports_search),
            "detail": True,
            "resolve": True,
            "paging": True,
            "session_required": bool(self.requires_session),
            "session_hint": self.session_hint,
        }


def normalize_cover(url: str, base: str) -> str:
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return base.rstrip("/") + url
    return url


def to_section_items(raw_items: List[dict]) -> List[CatalogItem]:
    return [CatalogItem(title=str(x.get("title") or ""), url=str(x.get("url") or ""),
                        cover=str(x.get("cover") or ""), sub=str(x.get("sub") or ""))
            for x in raw_items]


def pick_base(source: Source) -> str:
    return (source.base or "").rstrip("/")


def require(ok: bool, msg: str) -> None:
    if not ok:
        raise RuntimeError(msg)


__all__ = ["Adapter", "register", "KINDS", "DOMAINS", "UA", "normalize_cover",
           "to_section_items", "pick_base", "Optional"]
